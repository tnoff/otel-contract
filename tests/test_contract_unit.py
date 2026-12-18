"""The pure comparison, merge and render functions (no telemetry is emitted here)."""
from otel_contract import contract, export


def observed(**sections):
    return {"metrics": {}, "spans": {}, "logs": {}, **sections}


def span(attributes=None, kind="internal"):
    """One observed span: its kind(s) and the attribute values seen."""
    return {"kind": {kind} if isinstance(kind, str) else set(kind), "attributes": attributes or {}}


def test_unbounded_span_attribute_needs_a_reason():
    manifest = {"spans": {"s": {"description": "ok", "kind": "internal", "attributes": {"k": {"unbounded": "TODO: why"}}}}}
    errors, _ = contract.check(manifest, observed(spans={"s": span({"k": {"v"}})}))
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
        "spans": {"s": {"description": "mine", "kind": "internal", "attributes": {
            "free": {"unbounded": "one per order"}, "cfg": {"bounded_by": "config", "max_values": 5}}}},
    }
    seen = observed(spans={"s": span({"free": {"a", "b"}, "cfg": {"x"}})})
    merged = contract.update(manifest, seen, max_values=10)
    assert merged["ignore"] == manifest["ignore"] and merged["normalize"] == manifest["normalize"]
    assert merged["doc"] == "docs/TELEMETRY.md"
    assert merged["spans"]["s"] == manifest["spans"]["s"]


def test_render_shows_config_bounded_labels():
    manifest = {"metrics": {"m": {"type": "counter", "unit": "1", "description": "d",
                                  "labels": {"ns": {"bounded_by": "ConfigMap", "max_values": 50}}}},
                "spans": {}, "logs": {}}
    assert "`ns` (≤ 50 values, bounded by ConfigMap)" in export.render(manifest)


def test_a_span_kind_that_is_not_documented_is_an_error():
    documented = {"spans": {"s": {"description": "ok", "kind": "internal", "attributes": {}}}}
    errors, _ = contract.check(documented, observed(spans={"s": span(kind="server")}))
    assert errors == ["span 's': kind [server] is not documented (documented: [internal])"]
    errors, _ = contract.check({"spans": {"s": {"description": "ok", "attributes": {}}}}, observed(spans={"s": span()}))
    assert errors == ["span 's': kind [internal] is not documented (documented: none)"]


def test_a_list_of_kinds_documents_every_kind_a_name_is_used_with():
    manifest = {"spans": {"s": {"description": "ok", "kind": ["client", "server"], "attributes": {}}}}
    assert contract.check(manifest, observed(spans={"s": span(kind=["client", "server"])})) == ([], [])


def test_update_writes_one_kind_as_a_string_and_several_as_a_list_and_keeps_documented_ones():
    merged = contract.update({}, observed(spans={"a": span(kind="server"), "b": span(kind=["client", "server"])}), 10)
    assert merged["spans"]["a"]["kind"] == "server" and merged["spans"]["b"]["kind"] == ["client", "server"]
    again = contract.update(merged, observed(spans={"a": span(kind="internal")}), 10)
    assert again["spans"]["a"]["kind"] == ["internal", "server"]


def test_render_has_a_kind_column_and_weaver_gets_the_kind():
    manifest = {"metrics": {}, "logs": {}, "spans": {
        "a": {"description": "d", "kind": "server", "attributes": {}},
        "b": {"description": "d", "attributes": {}}}}
    text = export.render(manifest)
    assert "| name | kind | description | attributes |" in text and "| `a` | server | d |" in text and "| `b` | - | d |" in text
    registry = export.to_weaver(manifest)["contract.yaml"]["spans"]
    assert {entry["type"]: entry["kind"] for entry in registry} == {"a": "server", "b": "internal"}
