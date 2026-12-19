"""Prove the SDK tap against the provider setups found in the audit (each runs in a subprocess)."""
import pytest
import yaml


@pytest.fixture
def run(pytester):
    pytester.makeini("[pytest]\n")  # the plugin loads through its entry point

    def go(source, *args):
        pytester.makepyfile(test_scenario=source)
        res = pytester.runpytest_subprocess("--telemetry-update", *args)
        manifest = yaml.safe_load((pytester.path / "telemetry.yaml").read_text())
        return res, manifest

    return go


# hathor: resets the global provider every test, builds its own, and its handler filter strips fields.
HATHOR_STYLE = '''
import logging
from copy import copy
import pytest
from opentelemetry import trace
from opentelemetry.instrumentation.logging.handler import LoggingHandler
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


class Strip(logging.Filter):
    def filter(self, record):
        masked = copy(record)
        del masked.cookie
        return masked


@pytest.fixture(autouse=True)
def reset_otel():
    trace._TRACER_PROVIDER = None
    trace._TRACER_PROVIDER_SET_ONCE._done = False
    yield


def test_sync():
    tp = TracerProvider()
    tp.add_span_processor(SimpleSpanProcessor(InMemorySpanExporter()))
    with tp.get_tracer("hathor").start_as_current_span("hathor.sync") as span:
        span.set_attribute("stage", "sync")
    lp = LoggerProvider()
    lp.add_log_record_processor(SimpleLogRecordProcessor(InMemoryLogRecordExporter()))
    handler = LoggingHandler(logger_provider=lp)
    handler.addFilter(Strip())
    log = logging.getLogger("hathor.client")
    log.setLevel(logging.INFO)
    log.addHandler(handler)
    log.info("synced", extra={"podcast_id": 1, "cookie": "SECRET"})
'''

# discord-bot: module-level tracer and meter, nothing in the suite sets a provider.
BOT_STYLE = '''
from opentelemetry import metrics, trace

TRACER = trace.get_tracer(__name__)
METER = metrics.get_meter_provider().get_meter(__name__)
BEATS = METER.create_counter("heartbeat", unit="1")


def test_module_level_telemetry():
    BEATS.add(1, {"background_job": "queue"})
    with TRACER.start_as_current_span("broker.entry") as span:
        span.set_attribute("outcome", "ok")
'''

# oke-utilities / oci-exporter: instruments come from a provider passed in, including observable ones.
PROVIDER_ARG_STYLE = '''
from opentelemetry.metrics import Observation


def create_metrics(provider):
    meter = provider.get_meter("exporter")
    polls = meter.create_counter("poll_total", unit="1")
    meter.create_observable_gauge(
        "queue_depth", callbacks=[lambda _o: [Observation(3, {"queue": "main"})]], unit="1")
    return polls


def test_provider_argument(otel_meter_provider):
    create_metrics(otel_meter_provider).add(1, {"outcome": "ok"})
'''


def test_tap_sees_a_provider_the_test_builds_and_resets(run):
    _, m = run(HATHOR_STYLE)
    assert set(m["spans"]["hathor.sync"]["attributes"]) == {"stage"}
    assert "podcast_id" in m["logs"]["hathor.client"]["fields"]


def test_stdlib_log_source_sees_fields_the_handler_later_strips(run):
    _, m = run(HATHOR_STYLE)
    assert set(m["logs"]["hathor.client"]["fields"]) == {"cookie", "podcast_id"}


def test_otel_log_source_sees_only_what_ships(run):
    _, m = run(HATHOR_STYLE, "--telemetry-log-source=otel")
    assert set(m["logs"]["hathor.client"]["fields"]) == {"podcast_id"}
    assert m["logs"]["hathor.client"]["levels"] == ["INFO"]


def test_module_level_tracer_and_meter_are_captured_with_no_app_provider(run):
    _, m = run(BOT_STYLE)
    assert set(m["metrics"]["heartbeat"]["labels"]) == {"background_job"}
    assert set(m["spans"]["broker.entry"]["attributes"]) == {"outcome"}


def test_without_a_global_provider_nothing_is_seen_and_it_says_so(run):
    res, _ = run(BOT_STYLE, "--telemetry-no-global-provider")
    res.stdout.fnmatch_lines(["*no telemetry observed at all*"])


def test_provider_passed_as_an_argument_including_observable_gauges(run):
    _, m = run(PROVIDER_ARG_STYLE)
    assert m["metrics"]["poll_total"]["labels"]["outcome"]["values"] == ["ok"]
    assert m["metrics"]["queue_depth"]["type"] == "gauge"
    assert m["metrics"]["queue_depth"]["labels"]["queue"]["values"] == ["main"]


SCOPES = '''
from opentelemetry import metrics, trace


def test_two_libraries():
    for scope in ("app", "opentelemetry.instrumentation.requests"):
        with trace.get_tracer(scope).start_as_current_span("work") as span:
            span.set_attribute("from", scope)
        metrics.get_meter(scope).create_counter("hits").add(1, {"from": scope})
    with trace.get_tracer("opentelemetry.instrumentation.requests").start_as_current_span("GET"):
        pass
'''


def test_ignored_scopes_drop_the_libraries_spans_and_metrics_but_not_the_apps(run, pytester):
    (pytester.path / "telemetry.yaml").write_text("ignore:\n  scopes: [opentelemetry.instrumentation.]\n")
    _, manifest = run(SCOPES)
    assert set(manifest["spans"]) == {"work"}
    assert set(manifest["spans"]["work"]["attributes"]["from"]["values"]) == {"app"}
    assert manifest["metrics"]["hits"]["labels"]["from"]["values"] == ["app"]
    assert manifest["ignore"] == {"scopes": ["opentelemetry.instrumentation."]}


def test_without_ignored_scopes_both_libraries_are_seen_and_merge_by_name(run):
    _, manifest = run(SCOPES)
    assert set(manifest["spans"]) == {"work", "GET"}
    assert manifest["spans"]["work"]["attributes"]["from"]["values"] == ["app", "opentelemetry.instrumentation.requests"]


KINDS = '''
from opentelemetry import trace
from opentelemetry.trace import SpanKind


def test_kinds():
    tracer = trace.get_tracer("app")
    with tracer.start_as_current_span("handle", kind=SpanKind.SERVER):
        with tracer.start_as_current_span("fetch", kind=SpanKind.CLIENT):
            pass
        with tracer.start_as_current_span("local"):
            pass
'''


def test_the_span_kind_is_recorded_for_root_and_child_spans_alike(run):
    _, manifest = run(KINDS)
    assert {name: spec["kind"] for name, spec in manifest["spans"].items()} == {
        "handle": "server", "fetch": "client", "local": "internal"}


# A gauge that reads state the test sets up and tears down: read at the end of the session it reports nothing.
STATE_BOUND_GAUGE = '''
import pytest
from opentelemetry import metrics
from opentelemetry.metrics import Observation

RUNNING = []


@pytest.fixture
def worker():
    RUNNING.append("sync")
    yield
    RUNNING.clear()


def test_worker(worker):
    metrics.get_meter("app").create_observable_gauge(
        "heartbeat", unit="1", callbacks=[lambda _o: [Observation(1, {"background_job": job}) for job in RUNNING]])
'''


def test_a_gauge_over_torn_down_state_is_not_seen_by_default(run):
    _, m = run(STATE_BOUND_GAUGE)
    assert "heartbeat" not in m["metrics"]


def test_collect_each_test_sees_a_gauge_over_state_that_is_gone_by_the_end(run):
    _, m = run(STATE_BOUND_GAUGE, "--telemetry-collect-each-test")
    assert m["metrics"]["heartbeat"]["labels"]["background_job"]["values"] == ["sync"]


def test_collect_each_test_with_no_global_provider_does_nothing_and_says_so(run):
    res, _ = run(STATE_BOUND_GAUGE, "--telemetry-collect-each-test", "--telemetry-no-global-provider")
    res.stdout.fnmatch_lines(["*no telemetry observed at all*"])
