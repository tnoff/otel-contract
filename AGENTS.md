# AGENTS.md

Guidance for AI coding agents working in this repository. For usage see [README.md](README.md); for setup,
tests and linting see [DEVELOPMENT.md](DEVELOPMENT.md).

## Every change ships a changelog fragment, and a code change bumps `VERSION`

Add `changelog.d/<short-slug>.md` to the PR: one paragraph in the past tense about what changed for someone
using the plugin. On release the workflow folds the fragments into `CHANGELOG.md` and deletes them, so never
edit `CHANGELOG.md` by hand. Also bump `VERSION` in the same PR when the change touches `otel_contract/` or
dependencies: a patch for a `fix:`, a minor for a `feat:`. Merging a bump to `main` is what cuts the release.
Docs, tests and CI-only changes get a fragment and no bump. Renovate branches named `renovate/dev-*` get both
from CI.

## Layout

The package is `otel_contract/`, loaded by pytest through the `pytest11` entry point `otel_contract.plugin`.

| Module | Holds |
|---|---|
| `plugin.py` | the pytest hooks, the options, the fixtures and the end-of-run report; `_Session` groups the per-run state |
| `capture.py` | `Recorder` (what was seen), the taps on the OpenTelemetry SDK, and `StdlibLogHandler` |
| `contract.py` | pure functions over a manifest and a recording: `check`, `update`, `check_keys`, `fmt`. No pytest, no OpenTelemetry |
| `export.py` | `to_weaver`/`write_weaver`: the manifest as a Weaver v2 registry |

`telemetry.yaml` (root) and `docs/TELEMETRY.md` document the sample app under `tests/sample_app/`, and are the
plugin's own dogfood: `tests/test_orders.py` fails when they drift.

## Rules that are easy to break

- **Tests run plugin behaviour in `pytester` subprocesses**, because OpenTelemetry providers are one per
  process. Coverage therefore comes from `coverage run -m pytest` with subprocess patching (see `tox.ini` and
  `[tool.coverage.*]`), not `pytest --cov`, which reads about 25% for the plugin. The gate is 100% line and branch.
- **The SDK taps wrap private modules** (`opentelemetry.sdk.*._internal`). The dependencies are pinned exactly, the SDK on
  purpose; widen it only after the scenario tests in `tests/test_tap_scenarios.py` pass on the new SDK.
- **No pylint suppressions**, and above all not `duplicate-code`. Split the function or group the state instead.
  Judge pylint by its exit code, not its score.
- **Never raise the root logger level** in the plugin to capture logs: an OTLP logging handler on the root
  logger turns the exporter's own log lines into more logs and the suite hangs. Capture named loggers
  (`--telemetry-capture-logger`).
- The Weaver check test skips unless `WEAVER_BIN` points at a weaver binary. It does not run in CI.
