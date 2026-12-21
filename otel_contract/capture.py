"""Observe the telemetry a test run emits by wrapping OpenTelemetry SDK chokepoints.

Wrapping the SDK classes, not installing one provider, means every provider in the process is
seen: the global one, and the throwaway per-test providers some suites build or reset.

Chokepoints (all SDK-internal imports, so the SDK range in pyproject is pinned and the scenario
tests in this repo are the canary for a bump):

* ``Span.end``                                   finished spans
* ``SynchronousMeasurementConsumer.consume_measurement``   synchronous instruments
* ``MetricReaderStorage.consume_measurement``    observable instruments, when a reader collects
* ``*MultiLogRecordProcessor.on_emit``           records that reached the OTel log SDK, i.e. after
                                                 any handler filter has run
"""
import logging
from collections import defaultdict

from opentelemetry.sdk.logs._internal import ConcurrentMultiLogRecordProcessor, SynchronousMultiLogRecordProcessor
from opentelemetry.sdk.metrics._internal.measurement_consumer import SynchronousMeasurementConsumer
from opentelemetry.sdk.metrics._internal.metric_reader_storage import MetricReaderStorage
from opentelemetry.sdk.trace import Span
from opentelemetry.trace import StatusCode

#: Attributes the SDK and handlers add themselves; never part of a contract.
DEFAULT_IGNORED_ATTRIBUTES = ("code.",)
#: The SDK's own warnings, for example from the plugin's own metric collection.
DEFAULT_IGNORED_LOGGERS = ("opentelemetry.",)

_LEVEL_ALIASES = {"WARN": "WARNING", "FATAL": "CRITICAL"}
_OBSERVABLE_KINDS = {"observablecounter": "counter", "observableupdowncounter": "updowncounter",
                     "observablegauge": "gauge"}
_STANDARD_RECORD_ATTRIBUTES = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {
    "message", "asctime", "taskName"}


def _new_span_entry() -> dict:
    return {"kind": set(), "attributes": defaultdict(set)}


def _new_unset_entry() -> dict:
    return {"count": 0, "tests": set()}


def _new_log_entry() -> dict:
    return {"levels": set(), "fields": defaultdict(set)}


class Recorder:
    """Accumulates what the taps see. One instance per pytest session."""

    def __init__(self, log_source: str = "stdlib"):
        self.log_source = log_source
        # Keyed by (instrumentation scope, name), so `ignore.scopes` can drop one library's telemetry later.
        self.metrics: dict = {}
        self.spans: defaultdict = defaultdict(_new_span_entry)
        self.logs: defaultdict = defaultdict(_new_log_entry)
        # Spans that ended with status UNSET, keyed like ``spans``: how often, and in which tests.
        self.unset: defaultdict = defaultdict(_new_unset_entry)
        self.current_test = ""

    def record_log(self, logger: str, level: str, fields: dict) -> None:
        """Note one log record: logger name, level and the structured field keys it carried."""
        entry = self.logs[logger]
        entry["levels"].add(_LEVEL_ALIASES.get(level, level))
        for key, value in fields.items():
            entry["fields"][key].add(str(value))

    def record_measurement(self, measurement) -> None:
        """Note one metric measurement: instrument identity and the label values used."""
        instrument = measurement.instrument
        kind = type(instrument).__name__.lstrip("_").lower()
        scope = instrument.instrumentation_scope.name
        entry = self.metrics.setdefault((scope, instrument.name), {
            "type": _OBSERVABLE_KINDS.get(kind, kind),
            "unit": instrument.unit or "",
            "description": instrument.description or "",
            "labels": defaultdict(set),
        })
        for key, value in (measurement.attributes or {}).items():
            entry["labels"][key].add(str(value))

    def record_span(self, span) -> None:
        """Note one finished span: its name, its kind and the attribute values it carried."""
        entry = self.spans[(span.instrumentation_scope.name, span.name)]
        entry["kind"].add(span.kind.name.lower())
        for key, value in (span.attributes or {}).items():
            entry["attributes"][key].add(str(value))
        if span.status.status_code == StatusCode.UNSET:
            unset = self.unset[(span.instrumentation_scope.name, span.name)]
            unset["count"] += 1
            unset["tests"].add(self.current_test or "(outside a test)")

    def unset_spans(self, ignore: dict) -> dict:
        """Spans that ended UNSET, by name, minus ignored scopes and span-name prefixes."""
        scopes = tuple(ignore.get("scopes", ()))
        names = tuple(ignore.get("spans", ()))
        merged: dict = {}
        for (scope, name), entry in self.unset.items():
            if scope.startswith(scopes) or name.startswith(names):
                continue
            target = merged.setdefault(name, {"count": 0, "tests": set()})
            target["count"] += entry["count"]
            target["tests"] |= entry["tests"]
        return merged

    def observe(self, ignore: dict, normalize: dict) -> dict:
        """The observation, minus ignored names and with logger names normalised."""
        attributes = tuple(ignore.get("attributes", ())) + DEFAULT_IGNORED_ATTRIBUTES
        loggers = tuple(ignore.get("loggers", ())) + DEFAULT_IGNORED_LOGGERS
        scopes = tuple(ignore.get("scopes", ()))
        strip = normalize.get("strip_logger_prefix", "")

        def logger_name(name: str) -> str:
            return name[len(strip):] if strip and name.startswith(strip) else name

        return {
            "metrics": self._merged(self.metrics, scopes, (), attributes, "labels"),
            "spans": self._merged(self.spans, scopes, tuple(ignore.get("spans", ())), attributes, "attributes"),
            "logs": {logger_name(name): {"levels": entry["levels"], "fields": _keep(entry["fields"], attributes)}
                     for name, entry in self.logs.items() if not name.startswith(loggers)},
        }

    @staticmethod
    def _merged(recorded: dict, scopes: tuple, names: tuple, attributes: tuple, section: str) -> dict:
        """Entries keyed (scope, name) folded to name: ignored scopes and names dropped, values unioned.

        ``section`` is the key of the entry's label dict: ``labels`` for metrics, ``attributes`` for spans."""
        merged: dict = {}
        for (scope, name), entry in recorded.items():
            if scope.startswith(scopes) or name.startswith(names):
                continue
            target = merged.setdefault(name, {**entry, section: defaultdict(set)})
            if "kind" in entry:
                target["kind"] = target["kind"] | entry["kind"]
            for label, values in _keep(entry[section], attributes).items():
                target[section][label] |= values
        return merged


def _keep(keyed: dict, ignored_attributes: tuple) -> dict:
    return {key: value for key, value in keyed.items() if not key.startswith(ignored_attributes)}


class StdlibLogHandler(logging.Handler):
    """Log source ``stdlib``: what the app logs, before any handler filter strips fields."""

    def __init__(self, recorder: Recorder):
        super().__init__(level=logging.NOTSET)
        self.recorder = recorder

    def emit(self, record: logging.LogRecord) -> None:
        fields = {key: value for key, value in record.__dict__.items() if key not in _STANDARD_RECORD_ATTRIBUTES}
        self.recorder.record_log(record.name, record.levelname, fields)


def install_taps(recorder: Recorder) -> list:
    """Wrap the SDK chokepoints. Returns (owner, name, original) triples for ``remove_taps``."""
    originals = []

    def wrap(owner, name, observe):
        original = getattr(owner, name)

        def wrapper(self, *args, **kwargs):
            result = original(self, *args, **kwargs)
            try:
                observe(self, *args, **kwargs)
            except (AttributeError, KeyError, TypeError):  # a tap bug must not break the app under test
                logging.getLogger(__name__).exception("telemetry tap failed")
            return result

        setattr(owner, name, wrapper)
        originals.append((owner, name, original))

    def on_span_end(span, *_args, **_kwargs):
        recorder.record_span(span)

    def on_measurement(_owner, measurement, *_args, **_kwargs):
        recorder.record_measurement(measurement)

    def on_log(_processor, log_record, *_args, **_kwargs):
        if recorder.log_source == "otel":
            record = log_record.log_record
            recorder.record_log(log_record.instrumentation_scope.name, record.severity_text or "UNSET",
                                dict(record.attributes or {}))

    wrap(Span, "end", on_span_end)
    wrap(SynchronousMeasurementConsumer, "consume_measurement", on_measurement)
    wrap(MetricReaderStorage, "consume_measurement", on_measurement)
    wrap(SynchronousMultiLogRecordProcessor, "on_emit", on_log)
    wrap(ConcurrentMultiLogRecordProcessor, "on_emit", on_log)
    return originals


def remove_taps(originals: list) -> None:
    """Restore everything ``install_taps`` wrapped."""
    for owner, name, original in reversed(originals):
        setattr(owner, name, original)
