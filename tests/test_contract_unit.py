"""The pure comparison, merge and render functions (no telemetry is emitted here)."""
from otel_contract import contract, export


def observed(**sections):
    return {"metrics": {}, "spans": {}, "logs": {}, **sections}


def test_unbounded_span_attribute_needs_a_reason():
    manifest = {"spans": {"s": {"description": "ok", "attributes": {"k": {"unbounded": "TODO: why"}}}}}
    errors, _ = contract.check(manifest, observed(spans={"s": {"k": {"v"}}}))
    assert errors == ["span 's': 'k' is unbounded with no reason; justify it"]


def test_bounded_by_needs_an_integer_limit():
    manifest = {"metrics": {"m": {"type": "counter", "unit": "1", "labels": {"k": {"bounded_by": "config"}}}}}
    metric = {"m": {"type": "counter", "unit": "1", "description": "", "labels": {"k": {"v"}}}}
    errors, _ = contract.check(manifest, observed(metrics=metric))
    assert errors == ["metric 'm': 'k' is bounded_by 'config' but sets no integer max_values"]


def test_a_new_log_level_is_an_error():
    manifest = {"logs": {"app": {"levels": ["INFO"], "fields": {}}}}
    errors, _ = contract.check(manifest, observed(logs={"app": {"levels": {"INFO", "ERROR"}, "fields": {}}}))
    assert errors == ["logger 'app': undocumented levels [ERROR]"]


def test_update_keeps_reasons_bounds_and_the_ignore_normalize_and_doc_sections():
    manifest = {
        "doc": "docs/TELEMETRY.md",
        "ignore": {"loggers": ["noisy."]},
        "normalize": {"strip_logger_prefix": "src."},
        "spans": {"s": {"description": "mine", "attributes": {
            "free": {"unbounded": "one per order"}, "cfg": {"bounded_by": "config", "max_values": 5}}}},
    }
    seen = observed(spans={"s": {"free": {"a", "b"}, "cfg": {"x"}}})
    merged = contract.update(manifest, seen, max_values=10)
    assert merged["ignore"] == manifest["ignore"] and merged["normalize"] == manifest["normalize"]
    assert merged["doc"] == "docs/TELEMETRY.md"
    assert merged["spans"]["s"] == manifest["spans"]["s"]


def test_render_shows_config_bounded_labels():
    manifest = {"metrics": {"m": {"type": "counter", "unit": "1", "description": "d",
                                  "labels": {"ns": {"bounded_by": "ConfigMap", "max_values": 50}}}},
                "spans": {}, "logs": {}}
    assert "`ns` (≤ 50 values, bounded by ConfigMap)" in export.render(manifest)
