"""Run the plugin against throwaway apps in a subprocess (OTel providers are process-global)."""
import pytest
import yaml
from otel_contract import plugin

APP_TEST = '''
from opentelemetry import metrics, trace
import logging

meter = metrics.get_meter("x")
hits = meter.create_counter("hits", unit="1")
tracer = trace.get_tracer("x")
log = logging.getLogger("x")
log.setLevel(logging.INFO)

def test_it():
    for i in range({n}):
        hits.add(1, {{"{label}": "v%d" % i}})
    with tracer.start_as_current_span("work") as s:
        s.set_attribute("k", "v")
    log.info("hello")
'''


@pytest.fixture
def inner(pytester):
    pytester.makeini("[pytest]\n")  # the plugin loads through its entry point

    def run(n=2, label="status", flag=None):
        pytester.makepyfile(test_inner=APP_TEST.format(n=n, label=label))
        return pytester.runpytest_subprocess(*([flag] if flag else []))

    return run


def test_undocumented_telemetry_fails(inner):
    res = inner()
    assert res.ret == 1
    res.stdout.fnmatch_lines(["*FAIL: metric 'hits': undocumented*", "*FAIL: span 'work': undocumented*",
                              "*FAIL: logger 'x': undocumented*"])


def test_update_leaves_todo_description_failing(inner):
    assert inner(2, "status", "--telemetry-update").ret == 1  # span description is still TODO
    res = inner()
    assert "description still TODO" in res.stdout.str()


def test_the_rendered_doc_goes_beside_the_manifest_by_default(inner, pytester):
    inner(2, "status", "--telemetry-update")
    assert (pytester.path / "TELEMETRY.md").exists()


def test_the_manifest_can_say_where_the_rendered_doc_goes(inner, pytester):
    inner(2, "status", "--telemetry-update")
    manifest = pytester.path / "telemetry.yaml"
    manifest.write_text("doc: docs/TELEMETRY.md\n" + manifest.read_text())
    (pytester.path / "TELEMETRY.md").unlink()
    inner(2, "status", "--telemetry-update")
    assert "## Metrics" in (pytester.path / "docs" / "TELEMETRY.md").read_text()
    assert not (pytester.path / "TELEMETRY.md").exists()
    assert "doc: docs/TELEMETRY.md" in manifest.read_text()  # kept by the update


def test_the_option_beats_the_manifest(inner, pytester):
    target = pytester.path / "out" / "T.md"
    inner(2, "status", "--telemetry-update")
    manifest = pytester.path / "telemetry.yaml"
    manifest.write_text("doc: docs/TELEMETRY.md\n" + manifest.read_text())
    pytester.makepyfile(test_inner=APP_TEST.format(n=2, label="status"))
    pytester.runpytest_subprocess("--telemetry-update", f"--telemetry-doc={target}")
    assert target.exists() and not (pytester.path / "docs").exists()


def test_new_label_value_and_new_label_fail(inner, pytester):
    inner(2, "status", "--telemetry-update")
    manifest = pytester.path / "telemetry.yaml"
    manifest.write_text(manifest.read_text().replace("TODO: describe", "ok"))
    assert inner().ret == 0
    res = inner(3)
    assert res.ret == 1
    res.stdout.fnmatch_lines(["*'status' has undocumented values [[]v2[]]*"])
    res = inner(2, "user_id")
    res.stdout.fnmatch_lines(["*undocumented 'user_id'*"])


def test_high_cardinality_metric_label_is_rejected(inner):
    res = inner(25, "user_id", "--telemetry-update")
    assert res.ret == 1
    res.stdout.fnmatch_lines(["*'user_id' is unbounded; metric labels must be bounded*"])


def test_config_bounded_label_allows_new_values_up_to_the_limit(inner, pytester):
    inner(3, "ns", "--telemetry-update")
    manifest = pytester.path / "telemetry.yaml"
    doc = yaml.safe_load(manifest.read_text().replace("TODO: describe", "ok"))
    doc["metrics"]["hits"]["labels"]["ns"] = {"bounded_by": "ConfigMap queries", "max_values": 5}
    manifest.write_text(yaml.safe_dump(doc))
    assert inner(5, "ns").ret == 0
    res = inner(6, "ns")
    assert res.ret == 1
    res.stdout.fnmatch_lines(["*'ns' has 6 distinct values, above max_values 5*"])


def test_capture_logger_lowers_one_logger_and_restores_it(pytester):
    pytester.makeini("[pytest]\n")
    pytester.makepyfile(test_levels='''
import logging

def test_it():
    assert logging.getLogger("my.app").level == logging.DEBUG
    assert logging.getLogger().level == logging.WARNING
''')
    res = pytester.runpytest_subprocess("--telemetry-capture-logger=my.app")
    res.assert_outcomes(passed=1)


def test_export_flag_writes_a_weaver_registry(inner, pytester):
    inner(2, "status", "--telemetry-update")
    assert inner(2, "status", f"--telemetry-export-weaver={pytester.path / 'registry'}").ret == 1  # span TODO
    assert (pytester.path / "registry" / "contract.yaml").exists()
    assert (pytester.path / "registry" / "manifest.yaml").exists()


def test_a_failing_tap_does_not_break_the_app(pytester):
    pytester.makeini("[pytest]\n")
    pytester.makepyfile(test_tapfail='''
from opentelemetry import trace
from otel_contract import capture

def test_it(monkeypatch):
    def boom(self, span):
        raise TypeError("tap bug")
    monkeypatch.setattr(capture.Recorder, "record_span", boom)
    trace.get_tracer("t").start_span("s").end()
''')
    res = pytester.runpytest_subprocess()
    res.assert_outcomes(passed=1)


def test_tracer_provider_fixture_is_the_global_one(pytester):
    pytester.makeini("[pytest]\n")
    pytester.makepyfile(test_fixture='''
from opentelemetry import trace

def test_it(otel_tracer_provider):
    assert otel_tracer_provider is trace.get_tracer_provider()
''')
    pytester.runpytest_subprocess().assert_outcomes(passed=1)


def test_the_summary_is_silent_until_the_session_has_finished():
    # in-process: nothing has been reported yet while tests run
    assert plugin.pytest_terminal_summary(None) is None


UNSET_TEST = '''
from opentelemetry import trace
from opentelemetry.trace import StatusCode

tracer = trace.get_tracer("{scope}")

def test_forgot():
    with tracer.start_as_current_span("job"):
        pass

def test_forgot_again():
    with tracer.start_as_current_span("job"):
        pass

def test_ok():
    with tracer.start_as_current_span("job") as s:
        s.set_status(StatusCode.OK)

def test_no_status_on_exception():
    try:
        with tracer.start_as_current_span("job", set_status_on_exception=False):
            raise ValueError("boom")
    except ValueError:
        pass
'''


@pytest.fixture
def unset(pytester):
    """Run a suite whose manifest declares the span `job`; returns a runner taking the flag and an optional scope."""
    pytester.makeini("[pytest]\n")

    def run(*flags, scope="app", ignore=""):
        pytester.makepyfile(test_unset=UNSET_TEST.format(scope=scope))
        manifest = pytester.path / "telemetry.yaml"
        manifest.write_text(f"spans:\n  job: {{description: a job, kind: internal, attributes: {{}}}}\n{ignore}")
        return pytester.runpytest_subprocess(*flags)

    return run


def test_unset_spans_warn_by_default_with_count_and_tests(unset):
    res = unset()
    assert res.ret == 0
    res.stdout.fnmatch_lines(["*warning: span 'job': ended UNSET 3 time(s) in [[]*test_forgot*"])
    assert "test_ok" not in res.stdout.str().split("ended UNSET")[1]


def test_unset_spans_can_fail_the_run(unset):
    res = unset("--telemetry-unset-spans=error")
    assert res.ret == 1
    res.stdout.fnmatch_lines(["*FAIL: span 'job': ended UNSET 3 time(s)*"])


def test_unset_spans_off_is_silent(unset):
    res = unset("--telemetry-unset-spans=off")
    assert res.ret == 0
    assert "UNSET" not in res.stdout.str()


def test_unset_spans_the_manifest_does_not_declare_are_not_flagged(unset, pytester):
    pytester.makeini("[pytest]\n")
    pytester.makepyfile(test_other='''
from opentelemetry import trace

def test_it():
    trace.get_tracer("lib").start_span("GET /").end()
''')
    (pytester.path / "telemetry.yaml").write_text("spans:\n  job: {description: a job, kind: internal, attributes: {}}\n")
    res = pytester.runpytest_subprocess("--telemetry-unset-spans=error")
    assert "UNSET" not in res.stdout.str()


def test_unset_spans_in_an_ignored_scope_are_not_flagged(unset):
    res = unset("--telemetry-unset-spans=error", scope="lib.http",
                ignore="ignore: {scopes: [lib.]}\n")
    assert "ended UNSET" not in res.stdout.str()


def test_unset_spans_ending_outside_a_test_are_attributed_to_none(pytester):
    pytester.makeini("[pytest]\n")
    pytester.makepyfile(test_late='''
from opentelemetry import trace

SPAN = trace.get_tracer("app").start_span("job")

def test_it():
    pass

def test_zz_end_it_later(request):
    request.addfinalizer(SPAN.end)
''')
    (pytester.path / "telemetry.yaml").write_text("spans:\n  job: {description: a job, kind: internal, attributes: {}}\n")
    res = pytester.runpytest_subprocess()
    res.stdout.fnmatch_lines(["*ended UNSET 1 time(s) in [[]*"])


KIND_TEST = '''
from opentelemetry import trace
from opentelemetry.trace import SpanKind

tracer = trace.get_tracer("app")

def test_it():
    for kind in (SpanKind.SERVER, SpanKind.CLIENT):
        with tracer.start_as_current_span("call", kind=kind):
            pass
    with tracer.start_as_current_span("plain"):
        pass
'''


@pytest.fixture
def kinds_run(pytester):
    pytester.makeini("[pytest]\n")
    pytester.makepyfile(test_kinds=KIND_TEST)

    def run(*flags, kind="[server, client]"):
        (pytester.path / "telemetry.yaml").write_text(
            f"spans:\n  call: {{description: a call, kind: {kind}, attributes: {{}}}}\n"
            "  plain: {description: one kind, kind: internal, attributes: {}}\n")
        return pytester.runpytest_subprocess(*flags)

    return run


def test_multi_kind_spans_are_not_checked_by_default(kinds_run):
    res = kinds_run()
    assert res.ret == 0
    assert "several kinds" not in res.stdout.str()


def test_multi_kind_spans_warn(kinds_run):
    res = kinds_run("--telemetry-multi-kind-spans=warn")
    assert res.ret == 0
    res.stdout.fnmatch_lines(["*warning: span 'call': used with several kinds [[]client, server[]]*"])


def test_multi_kind_spans_can_fail_the_run(kinds_run):
    res = kinds_run("--telemetry-multi-kind-spans=error")
    assert res.ret == 1
    res.stdout.fnmatch_lines(["*FAIL: span 'call': used with several kinds*"])
    assert "span 'plain': used" not in res.stdout.str()


def test_a_documented_kind_list_is_flagged_even_when_one_kind_is_seen(pytester):
    pytester.makeini("[pytest]\n")
    pytester.makepyfile(test_one='''
from opentelemetry import trace

def test_it():
    trace.get_tracer("app").start_span("call").end()
''')
    (pytester.path / "telemetry.yaml").write_text(
        "spans:\n  call: {description: a call, kind: [internal, client], attributes: {}}\n")
    res = pytester.runpytest_subprocess("--telemetry-multi-kind-spans=error")
    res.stdout.fnmatch_lines(["*FAIL: span 'call': used with several kinds [[]client, internal[]]*"])
