"""pytest plugin, loaded through the ``pytest11`` entry point: no conftest or ``-p`` needed.

Compares the telemetry a test run emits with ``telemetry.yaml`` (see the README). Options:

  --telemetry-update               rewrite the manifest and TELEMETRY.md from what was observed
  --telemetry-manifest PATH        manifest path (default <rootdir>/telemetry.yaml)
  --telemetry-doc PATH             where --telemetry-update writes the rendered Markdown (default: the manifest's
                                   `doc:` key, else TELEMETRY.md next to the manifest)
  --telemetry-max-values N         labels with more distinct values than N are written as unbounded
  --telemetry-export-weaver DIR    also write the manifest as a Weaver registry
  --telemetry-log-source           stdlib (default) or otel (what reaches the OTel log SDK)
  --telemetry-capture-logger NAME  set NAME to DEBUG while testing (repeatable)
  --telemetry-unset-spans MODE     off, warn (default) or error: flag declared spans that end with status UNSET
  --telemetry-multi-kind-spans MODE  off (default), warn or error: flag a span name used with several kinds
  --telemetry-no-global-provider   do not install global providers
"""
import logging
from dataclasses import dataclass, field
from pathlib import Path

import pytest
import yaml
from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider

from otel_contract import capture, contract, export


@dataclass
class _Providers:
    reader: InMemoryMetricReader = field(default_factory=InMemoryMetricReader)
    meter: MeterProvider | None = None
    tracer: TracerProvider | None = None


@dataclass
class _LogState:
    handler: capture.StdlibLogHandler | None = None
    levels: dict = field(default_factory=dict)


@dataclass
class _Report:
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    done: bool = False


@dataclass
class _Session:
    """Everything the plugin holds for one pytest session."""

    recorder: capture.Recorder = field(default_factory=capture.Recorder)
    providers: _Providers = field(default_factory=_Providers)
    logs: _LogState = field(default_factory=_LogState)
    report: _Report = field(default_factory=_Report)
    taps: list = field(default_factory=list)


_SESSION = _Session()


def pytest_addoption(parser):
    """Register the --telemetry-* options."""
    group = parser.getgroup("telemetry")
    group.addoption("--telemetry-update", action="store_true",
                    help="rewrite telemetry.yaml and TELEMETRY.md from observed telemetry")
    group.addoption("--telemetry-manifest", default=None, help="manifest path (default: <rootdir>/telemetry.yaml)")
    group.addoption("--telemetry-doc", default=None,
                    help="rendered Markdown path (default: the manifest's `doc:`, else TELEMETRY.md beside it)")
    group.addoption("--telemetry-max-values", type=int, default=10,
                    help="labels with more distinct values than this are written as unbounded")
    group.addoption("--telemetry-export-weaver", default=None, metavar="DIR",
                    help="write the manifest as a Weaver registry to DIR (metrics and spans only)")
    group.addoption("--telemetry-log-source", choices=["stdlib", "otel"], default="stdlib",
                    help="stdlib: what the app logs. otel: what reaches the OTel log SDK, after handler filters")
    group.addoption("--telemetry-capture-logger", action="append", default=[], metavar="NAME",
                    help="set this logger to DEBUG while testing so its INFO/DEBUG lines are seen (repeatable). "
                         "Deliberately not the root logger: a real OTLP log handler left on root by a test feeds "
                         "back on its own exporter's log lines and hangs the run")
    group.addoption("--telemetry-collect-each-test", action="store_true",
                    help="also read observable gauges after every test body, while what they read is still alive "
                         "(by default they are read once, when the session ends)")
    group.addoption("--telemetry-unset-spans", choices=["off", "warn", "error"], default="warn",
                    help="flag spans declared in the manifest that end with status UNSET (default: warn)")
    group.addoption("--telemetry-multi-kind-spans", choices=["off", "warn", "error"], default="off",
                    help="flag a span name used with more than one kind, observed or documented (default: off)")
    group.addoption("--telemetry-no-global-provider", action="store_true",
                    help="do not install global providers (code with no provider then emits non-recording spans)")


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    """Install the taps and providers before any app module creates an instrument or a tracer."""
    log_source = config.getoption("telemetry_log_source")
    _SESSION.recorder = capture.Recorder(log_source)
    _SESSION.taps = capture.install_taps(_SESSION.recorder)
    if not config.getoption("telemetry_no_global_provider"):
        _SESSION.providers.meter = MeterProvider(metric_readers=[_SESSION.providers.reader])
        metrics.set_meter_provider(_SESSION.providers.meter)
        _SESSION.providers.tracer = TracerProvider()
        trace.set_tracer_provider(_SESSION.providers.tracer)
    if log_source == "stdlib":
        _SESSION.logs.handler = capture.StdlibLogHandler(_SESSION.recorder)
        logging.getLogger().addHandler(_SESSION.logs.handler)
        for name in config.getoption("telemetry_capture_logger"):
            _SESSION.logs.levels[name] = logging.getLogger(name).level
            logging.getLogger(name).setLevel(logging.DEBUG)


def pytest_unconfigure():
    """Put the loggers and the SDK back as they were."""
    if _SESSION.logs.handler is not None:
        logging.getLogger().removeHandler(_SESSION.logs.handler)
    for name, level in _SESSION.logs.levels.items():
        logging.getLogger(name).setLevel(level)
    capture.remove_taps(_SESSION.taps)


@pytest.fixture
def otel_meter_provider():
    """A real MeterProvider for code that takes the provider as an argument."""
    return _SESSION.providers.meter or MeterProvider(metric_readers=[_SESSION.providers.reader])


@pytest.fixture
def otel_tracer_provider():
    """A real TracerProvider for code that takes the provider as an argument."""
    return _SESSION.providers.tracer or TracerProvider()


def _manifest_path(config) -> Path:
    given = config.getoption("telemetry_manifest")
    return Path(given) if given else Path(config.rootpath) / "telemetry.yaml"


def _doc_path(config, manifest_path: Path, manifest: dict) -> Path:
    """The rendered Markdown: the option, else the manifest's `doc:` (relative to the manifest), else beside it."""
    given = config.getoption("telemetry_doc")
    if given:
        return Path(given)
    return manifest_path.parent / manifest.get("doc", "TELEMETRY.md")


def pytest_runtest_logstart(nodeid):
    """Remember which test is running, so an UNSET span can be traced back to it."""
    _SESSION.recorder.current_test = nodeid


def pytest_runtest_logfinish():
    """No test is running any more."""
    _SESSION.recorder.current_test = ""


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    """Optionally read the observable gauges once the test body has run, before its fixtures are torn down."""
    try:
        return (yield)
    finally:
        if item.config.getoption("telemetry_collect_each_test") and _SESSION.providers.meter is not None:
            _SESSION.providers.reader.get_metrics_data()


def pytest_sessionfinish(session):
    """Compare what was observed with the manifest, and fail the run on drift."""
    config = session.config
    path = _manifest_path(config)
    manifest = (yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None) or {}
    if _SESSION.providers.meter is not None:  # observable instruments only report when a reader collects
        _SESSION.providers.reader.get_metrics_data()
    observed = _SESSION.recorder.observe(manifest.get("ignore", {}), manifest.get("normalize", {}))
    notes = []
    if config.getoption("telemetry_update"):
        manifest = contract.update(manifest, observed, config.getoption("telemetry_max_values"))
        path.write_text(yaml.safe_dump(manifest, sort_keys=True), encoding="utf-8")
        doc = _doc_path(config, path, manifest)
        doc.parent.mkdir(parents=True, exist_ok=True)
        doc.write_text(export.render(manifest), encoding="utf-8")
        notes.append(f"manifest updated: {path}, rendered to {doc}")
    export_dir = config.getoption("telemetry_export_weaver")
    if export_dir and manifest:
        export.write_weaver(manifest, Path(export_dir))
    errors, warnings = contract.check(manifest, observed)
    unset_errors, unset_warnings = contract.check_unset(
        manifest, _SESSION.recorder.unset_spans(manifest.get("ignore", {})), config.getoption("telemetry_unset_spans"))
    kind_errors, kind_warnings = contract.check_multi_kind(
        manifest, observed["spans"], config.getoption("telemetry_multi_kind_spans"))
    errors, warnings = errors + unset_errors + kind_errors, warnings + unset_warnings + kind_warnings
    _SESSION.report = _Report(errors, warnings + notes, True)
    if errors and session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_terminal_summary(terminalreporter):
    """Print the contract result after the test summary."""
    report = _SESSION.report
    if not report.done:
        return
    terminalreporter.section("telemetry contract")
    for warning in report.warnings:
        terminalreporter.write_line(f"warning: {warning}", yellow=True)
    for error in report.errors:
        terminalreporter.write_line(f"FAIL: {error}", red=True)
    if not report.errors:
        terminalreporter.write_line("telemetry matches telemetry.yaml", green=True)
