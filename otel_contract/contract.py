"""Compare observed telemetry with the checked-in manifest, and merge observations into it.

Everything here is pure: dicts in, dicts or message lists out. The manifest shape is documented in
the README. An observation is ``{"metrics": ..., "spans": ..., "logs": ...}`` as built by
``otel_contract.capture.Recorder.observe``.
"""

TODO = "TODO"

_SINGULAR = {"metrics": "metric", "spans": "span", "logs": "logger"}


def fmt(values) -> str:
    """Short, sorted rendering of a set of observed values for a message."""
    ordered = sorted(values)
    more = f", ... {len(ordered)} total" if len(ordered) > 5 else ""
    return "[" + ", ".join(ordered[:5]) + more + "]"


def _unbounded_problem(key: str, spec: dict, allow_unbounded: bool) -> str | None:
    reason = str(spec["unbounded"] or "")
    if not allow_unbounded:
        return f"'{key}' is unbounded; metric labels must be bounded"
    if not reason or reason.startswith(TODO):
        return f"'{key}' is unbounded with no reason; justify it"
    return None


def _bounded_by_problem(key: str, spec: dict, seen: set) -> str | None:
    limit = spec.get("max_values")
    if not isinstance(limit, int):
        return f"'{key}' is bounded_by {spec['bounded_by']!r} but sets no integer max_values"
    if len(seen) > limit:
        return f"'{key}' has {len(seen)} distinct values, above max_values {limit} ({spec['bounded_by']})"
    return None


def _enum_problem(key: str, spec: dict, seen: set) -> str | None:
    extra = seen - {str(value) for value in spec.get("values", [])}
    return f"'{key}' has undocumented values {fmt(extra)}" if extra else None


def _label_problem(key: str, spec: dict, seen: set, allow_unbounded: bool) -> str | None:
    """What is wrong with one observed label, attribute or field against its documented spec."""
    if "unbounded" in spec:
        return _unbounded_problem(key, spec, allow_unbounded)
    if "bounded_by" in spec:
        return _bounded_by_problem(key, spec, seen)
    return _enum_problem(key, spec, seen)


def check_keys(where: str, declared: dict, observed: dict, allow_unbounded: bool) -> tuple[list, list]:
    """Check one signal's labels/attributes/fields. Returns (errors, warnings)."""
    errors = []
    for key, seen in observed.items():
        spec = declared.get(key)
        if spec is None:
            problem = f"undocumented '{key}' (seen values: {fmt(seen)})"
        else:
            problem = _label_problem(key, spec, seen, allow_unbounded)
        if problem:
            errors.append(f"{where}: {problem}")
    warnings = [f"{where}: '{key}' documented but not observed" for key in sorted(set(declared) - set(observed))]
    return errors, warnings


def _check_metric(name: str, spec: dict, observed: dict) -> tuple[list, list]:
    errors = [f"metric '{name}': {field} is {observed[field]!r}, documented {spec.get(field)!r}"
              for field in ("type", "unit") if spec.get(field) != observed[field]]
    key_errors, warnings = check_keys(f"metric '{name}'", spec.get("labels", {}), observed["labels"], False)
    return errors + key_errors, warnings


def kinds(spec: dict) -> set:
    """The documented span kinds: ``kind`` is one name, or a list when a span name is used with several."""
    declared = spec.get("kind", [])
    return set([declared] if isinstance(declared, str) else declared)


def _check_span(name: str, spec: dict, observed: dict) -> tuple[list, list]:
    errors = []
    if str(spec.get("description", "")).startswith(TODO):
        errors.append(f"span '{name}': description still TODO")
    if observed["kind"] - kinds(spec):
        errors.append(f"span '{name}': kind {fmt(observed['kind'])} is not documented "
                      f"(documented: {fmt(kinds(spec)) if kinds(spec) else 'none'})")
    key_errors, warnings = check_keys(f"span '{name}'", spec.get("attributes", {}), observed["attributes"], True)
    return errors + key_errors, warnings


def _check_logger(name: str, spec: dict, observed: dict) -> tuple[list, list]:
    errors = []
    new_levels = observed["levels"] - set(spec.get("levels", []))
    if new_levels:
        errors.append(f"logger '{name}': undocumented levels {fmt(new_levels)}")
    key_errors, warnings = check_keys(f"logger '{name}'", spec.get("fields", {}), observed["fields"], True)
    return errors + key_errors, warnings


_CHECKERS = {"metrics": _check_metric, "spans": _check_span, "logs": _check_logger}


def check(manifest: dict, obs: dict) -> tuple[list, list]:
    """Compare an observation with the manifest. Returns (errors, warnings)."""
    errors: list = []
    warnings: list = []
    if not any((obs["metrics"], obs["spans"], obs["logs"])):
        warnings.append("no telemetry observed at all: is the code emitting under a provider?")
    for section, checker in _CHECKERS.items():
        declared = manifest.get(section, {})
        for name, observed in obs[section].items():
            if name not in declared:
                suffix = f" (levels {fmt(observed['levels'])})" if section == "logs" else ""
                errors.append(f"{_SINGULAR[section]} '{name}': undocumented{suffix}")
                continue
            more_errors, more_warnings = checker(name, declared[name], observed)
            errors += more_errors
            warnings += more_warnings
        warnings += [f"{_SINGULAR[section]} '{name}': documented but not observed"
                     for name in sorted(set(declared) - set(obs[section]))]
    return errors, warnings


def _merge_keys(declared: dict, observed: dict, max_values: int) -> dict:
    merged = dict(declared)
    for key, seen in observed.items():
        spec = merged.get(key, {})
        if "unbounded" in spec or "bounded_by" in spec:
            continue
        if len(seen) > max_values:
            merged[key] = {"unbounded": f"{TODO}: {len(seen)} distinct values seen in tests"}
        else:
            merged[key] = {"values": sorted({str(value) for value in spec.get("values", [])} | seen)}
    return merged


def _merge_kind(found: set):
    """One kind is written as a string, several as a sorted list."""
    return next(iter(found)) if len(found) == 1 else sorted(found)


def update(manifest: dict, obs: dict, max_values: int) -> dict:
    """Merge an observation into the manifest, keeping descriptions, reasons and bounds already written."""
    merged: dict = {"metrics": {}, "spans": {}, "logs": {}}
    for section in ("ignore", "normalize", "doc"):
        if manifest.get(section):
            merged[section] = manifest[section]
    for name, observed in obs["metrics"].items():
        old = manifest.get("metrics", {}).get(name, {})
        merged["metrics"][name] = {
            "type": observed["type"],
            "unit": observed["unit"],
            "description": old.get("description") or observed["description"],
            "labels": _merge_keys(old.get("labels", {}), observed["labels"], max_values),
        }
    for name, observed in obs["spans"].items():
        old = manifest.get("spans", {}).get(name, {})
        merged["spans"][name] = {
            "description": old.get("description", f"{TODO}: describe"),
            "kind": _merge_kind(kinds(old) | observed["kind"]),
            "attributes": _merge_keys(old.get("attributes", {}), observed["attributes"], max_values),
        }
    for name, observed in obs["logs"].items():
        old = manifest.get("logs", {}).get(name, {})
        merged["logs"][name] = {
            "levels": sorted(set(old.get("levels", [])) | observed["levels"]),
            "fields": _merge_keys(old.get("fields", {}), observed["fields"], max_values),
        }
    return merged
