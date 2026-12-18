# Changelog

All notable changes to otel-contract will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
## [0.1.0] - 2026-12-18

### Changed

- Added the `otel_contract` pytest plugin: it records the metrics, spans and logs a test run emits and fails the run when they differ from the repo's `telemetry.yaml`, with `--telemetry-update` to regenerate the file and `--telemetry-export-weaver` to export it as a Weaver registry.

