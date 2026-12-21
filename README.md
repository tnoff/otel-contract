# otel-contract

A pytest plugin. If a repo sends OpenTelemetry data, it documents what it sends in `telemetry.yaml`, and
its own test run fails when the document is wrong:

- a metric, span, logger, label, attribute or log field that is not documented
- a label value outside its documented enum, or more distinct values than a documented bound
- an unbounded metric label, or an unbounded entry with no reason
- a metric whose type or unit changed

Documented but never observed is a warning, not a failure (tests may not cover everything).

Traces and metrics are the contract. Logs are looser: only logger names, levels and structured
(`extra=`) field keys, never message text.

## Use

```
pip install "otel-contract @ git+https://github.com/tnoff/otel-contract@v0.1.0"   # dev/test dependency; not on PyPI. Loads via a pytest11 entry point
pytest --telemetry-update          # write telemetry.yaml and TELEMETRY.md from what the tests emit
git diff telemetry.yaml            # review it; this is the point
pytest                             # from now on, drift fails the run
```

Review the generated diff by hand. The tests only see a few values, so `--telemetry-update` writes a
label as a bounded enum when it saw 10 or fewer distinct values, even if the real set is open ended
(order ids, user ids). Turn those into `unbounded` with a reason, or `bounded_by`.

## telemetry.yaml

```yaml
metrics:
  orders.placed:
    type: counter            # counter | updowncounter | gauge | histogram
    unit: "{order}"
    description: Orders processed, by outcome
    labels:
      status: {values: [ok, rejected]}                       # bounded enum
      namespace: {bounded_by: ConfigMap queries, max_values: 50}   # values come from config
spans:
  orders.place:
    description: Validate and accept one order
    kind: internal                # internal | server | client | producer | consumer; a list if one name is used as several
    attributes:
      order.id: {unbounded: one per order; span attribute only, never a metric label}
logs:
  app.orders:
    levels: [INFO, WARNING]
    fields:
      order_id: {unbounded: one per order; log content, not a Loki label}
service: hathor-sync         # optional: the service.name this manifest's telemetry is emitted under
component: hathor            # optional: the Backstage component, when it is not the service name
source: observed             # optional: observed (default, the tests check it) | manual (written by hand)
verified_by: ci              # optional: ci (default) | live (checked against the backends) | none
doc: docs/TELEMETRY.md       # optional: where the rendered Markdown goes, relative to this file (default TELEMETRY.md beside it)
ignore:                      # optional
  loggers: [noisy.]          # prefixes; `opentelemetry.` is always ignored
  attributes: [net.]         # prefixes; `code.` is always ignored
  spans: [GET ]              # prefixes
  scopes: [opentelemetry.instrumentation.]   # prefixes of the instrumentation scope (tracer/meter name): drops a library's spans and metrics
normalize:                   # optional
  strip_logger_prefix: "src."   # for suites that import the app as `src.<pkg>` but run it as `<pkg>`
```

`service`, `component`, `source` and `verified_by` say what the manifest describes and how far to trust it. A
repo whose one manifest covers several services (a server, a sync job, a smoke test) writes `services:` instead of
`service:`, listing which of the signals above each one emits; the signals themselves stay in the sections above,
so nothing is written twice:

```yaml
services:
  hathor-sync:
    spans: [hathor.sync, hathor.upload]
    logs: [hathor]
  hathor-server:
    spans: [hathor.serve]
```

A name must exist in the manifest and belongs to one service; a signal no service claims is a warning. A manifest
written by hand (`source: manual`) cannot say `verified_by: ci`. The keys are optional, and `--telemetry-update`
keeps them.

The three label kinds:

| kind | meaning | checked as |
|---|---|---|
| `values: [...]` | closed set | every observed value must be listed |
| `bounded_by: <what>` + `max_values: N` | open set, but limited by something outside the code (config) | at most N distinct values |
| `unbounded: <why>` | open set | a reason is required; **not allowed on metric labels**, since that is what blows up series counts |

Every finished span is recorded, the root of a trace and its children alike: the manifest is keyed by span name, not
by position in a trace, so it does not say which span is a root or who the parents are. `kind` is the OpenTelemetry
span kind and is checked like the rest: a span used with an undocumented kind fails the run.

## How it observes

The plugin wraps the OpenTelemetry SDK itself (span end, metric measurement, log processor emit), so it sees
every provider in the process, including the throwaway per-test providers that some suites build or reset
(hathor does). It also installs a global meter and tracer provider so code that expects "no provider" still
emits recordable spans; `--telemetry-no-global-provider` turns that off.

Observable gauges are only read when a reader collects, which by default is once, when the session ends. A gauge whose
callback reads state that a test sets up and tears down (a loop's health, which phase a pod is in) has nothing to report
by then, so it is never seen. `--telemetry-collect-each-test` also collects after each test body, while its fixtures
are still alive. It costs one collection per test and runs every gauge callback each time, so leave it off for suites
whose callbacks are slow or have side effects.

Two fixtures for code that takes a provider as an argument: `otel_meter_provider`, `otel_tracer_provider`.

Logs have two sources:

- `--telemetry-log-source=stdlib` (default): what the app logs through `logging`, before any handler filter.
- `--telemetry-log-source=otel`: what reaches the OTel log SDK, i.e. after handler filters. Use this where a
  filter strips fields before export (the hathor service's `MaskingFilter`).

Loggers whose INFO/DEBUG lines a test run would otherwise miss: `--telemetry-capture-logger NAME` (repeatable)
sets just that logger to DEBUG. **Do not raise the root logger.** A test that leaves a real OTLP log handler
on the root logger will feed its own exporter's log lines back into itself and hang the run.

## Options

| option | |
|---|---|
| `--telemetry-update` | rewrite `telemetry.yaml` and `TELEMETRY.md`, keeping descriptions, reasons and bounds |
| `--telemetry-manifest PATH` | manifest path (default `<rootdir>/telemetry.yaml`); one per service in a monorepo |
| `--telemetry-doc PATH` | where `--telemetry-update` writes the rendered Markdown; beats the manifest's `doc:` key |
| `--telemetry-max-values N` | labels with more distinct values are written as `unbounded: TODO` (default 10) |
| `--telemetry-export-weaver DIR` | also write the manifest as a Weaver registry |
| `--telemetry-log-source` | `stdlib` or `otel` |
| `--telemetry-capture-logger NAME` | repeatable |
| `--telemetry-collect-each-test` | also read observable gauges after every test body (see below) |
| `--telemetry-unset-spans off\|warn\|error` | flag declared spans that end with status `UNSET` (default `warn`; see below) |
| `--telemetry-multi-kind-spans off\|warn\|error` | flag a span name used with more than one kind (default `off`; see below) |
| `--telemetry-no-global-provider` | |

A `TODO` anywhere (a generated unbounded reason, a span description) fails the run until someone fills it in.

## Spans that end UNSET

A span that finishes cleanly but never sets a status ends `UNSET`, so a success cannot be told from a span that never
recorded a result, and alert rules end up matching `status_code!="STATUS_CODE_ERROR"` instead of `OK`.
`--telemetry-unset-spans` checks the final status of every span when it ends: `warn` (the default) reports it,
`error` fails the run, `off` skips the check. Only spans declared in `telemetry.yaml` are checked, so instrumentation
spans that legitimately stay `UNSET` on a 2xx (and anything under `ignore:`) are not noise. A span whose exception was
recorded with `set_status_on_exception=False` counts, since the code is then expected to set the status itself.
The report gives the span name, how many times it ended `UNSET` and the tests that produced it. Only spans the tests
exercise are seen; production's `STATUS_CODE_UNSET` series is the backstop. Test helpers that open a bare wrapper span
with a declared name should set `OK` on it.

## Span names with several kinds

The manifest allows a list for a span's `kind`, but a name used as both `server` and `client`, or `internal` and
`producer`, is usually a bug: two code paths or libraries reusing a name for different things, which also blurs the
span metrics. `--telemetry-multi-kind-spans` flags it: `warn` reports it, `error` fails the run, `off` (the default)
skips the check. It looks at the kinds seen in the run and at a `kind:` list already in the manifest, so a list written
to bless the mix is flagged too. Spans in `ignore:` are not checked.

## Weaver

`--telemetry-export-weaver DIR` writes metrics and spans as an [OpenTelemetry Weaver](https://github.com/open-telemetry/weaver)
v2 registry. `weaver registry check -r DIR` validates it (do not pass `--future`: v2 is flagged as not yet stable).
For `weaver registry live-check` use `--v2 --search-all-attributes`. Weaver on its own does not flag an undocumented
span name, reports an out-of-enum value only at "information" level, and has no cardinality concept, which is why
this manifest, and not the Weaver registry, is the source of truth. Logs are not exported.

## Caveats

- The tap imports `opentelemetry.sdk.metrics._internal.*` and `opentelemetry.sdk.logs._internal`. The SDK version in
  `pyproject.toml` is pinned exactly (`==1.46.2`), like `pytest` and `PyYAML`; a consumer that declares them itself must
  match. Move the SDK only after the scenario tests pass.
- Installing a global provider makes spans recording in suites that assumed they were not. Assertions on span status
  may notice.
- It cannot see what is not exercised. A metric only emitted in a code path no test reaches is not in the manifest.

## Development

```
python3.13 -m venv .venv && .venv/bin/pip install -e '.[test]'
tox                      # py313, py314, py315: tests at 100% coverage, then pylint and bandit on 3.15
```

Plugin behavior runs in subprocesses (OTel providers are process-global, one per process), so coverage uses
`coverage run -m pytest` with subprocess patching rather than `pytest --cov`. The Weaver check test needs the
`weaver` binary on `PATH` or in `WEAVER_BIN`; it is skipped otherwise.
