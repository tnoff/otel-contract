# Changelog

All notable changes to otel-contract will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
## [0.8.0] - 2026-12-21

### Changed

- Added `--telemetry-multi-kind-spans=off|warn|error` (default `off`), which flags a span name used with more than one kind, whether seen in the run or written as a `kind:` list in `telemetry.yaml`. One name used as both `server` and `client` is usually two code paths or libraries reusing a name; with `error` it fails the run. The check is opt-in, so existing suites are unchanged.

## [0.7.0] - 2026-12-21

### Changed

- Added `--telemetry-unset-spans=off|warn|error` (default `warn`), which flags spans declared in `telemetry.yaml` that end with status `UNSET`, so a success path that never sets a status is caught in tests instead of showing up as `STATUS_CODE_UNSET` in span metrics. It reports the span name, how many times it ended `UNSET` and the tests that produced it, includes spans whose exception was recorded with `set_status_on_exception=False`, and skips undeclared and ignored spans (HTTP client instrumentation and similar). A suite that was clean now prints warnings; move it to `error` once its tests set an explicit status, or turn the check `off`.

## [0.6.0] - 2026-12-20

### Changed

- A manifest can now say which service it describes and how far to trust it: `service`, `component`, `source` (`observed` or `manual`) and `verified_by` (`ci`, `live` or `none`), or a `services:` map that assigns the manifest's spans, metrics and loggers to several services. The values are checked on every run and `--telemetry-update` keeps them. All the keys are optional, so existing manifests are unchanged.

## [0.5.0] - 2026-12-19

### Changed

- Added `--telemetry-collect-each-test`, which also reads observable gauges after every test body, while the fixtures and objects their callbacks read are still alive. By default they are read once when the session ends, so a gauge over state a test tears down (a loop heartbeat, which phase a pod is in) was never observed.

## [0.4.0] - 2026-12-18

### Changed

- Added the span kind to the manifest: each span in `telemetry.yaml` now has a `kind` (`internal`, `server`, `client`, `producer` or `consumer`; a list when one span name is used with several), recorded by `--telemetry-update`, checked on every run, shown as a column in the rendered page and passed to the Weaver export instead of a fixed `internal`. **A manifest without `kind` on its spans now fails until `pytest --telemetry-update` fills it in.**

## [0.3.1] - 2026-12-18

### Changed

- Pinned the runtime dependencies exactly (`pytest==9.2.0`, `PyYAML==6.0.5`, `opentelemetry-sdk==1.46.2`) instead of ranges, so what the plugin is tested against is what a consumer installs. A consumer that declares one of them itself must now keep it equal to the pin, or pip will not resolve.

## [0.3.0] - 2026-12-18

### Changed

- Added `ignore.scopes` to `telemetry.yaml`: a list of instrumentation-scope prefixes (the tracer or meter name) whose spans and metrics are left out of the manifest, so a repo can ignore what `opentelemetry-instrumentation-requests` or `-sqlalchemy` emit, or a test's own throwaway tracer, without listing every span name. Spans and metrics of the same name from different scopes are still merged when neither is ignored.

## [0.2.0] - 2026-12-18

### Changed

- Added a `doc:` key to `telemetry.yaml` and a `--telemetry-doc` option that choose where `--telemetry-update` writes the rendered Markdown, relative to the manifest, so a repo can keep `telemetry.yaml` at the root and the rendered page in `docs/`. The default is unchanged: `TELEMETRY.md` beside the manifest. `--telemetry-update` also creates the directory if it is missing and keeps the `doc:` key.

## [0.1.0] - 2026-12-18

### Changed

- Added the `otel_contract` pytest plugin: it records the metrics, spans and logs a test run emits and fails the run when they differ from the repo's `telemetry.yaml`, with `--telemetry-update` to regenerate the file and `--telemetry-export-weaver` to export it as a Weaver registry.

