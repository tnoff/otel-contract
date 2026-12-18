"""The Weaver registry exported from telemetry.yaml: mapping rules, and validity per `weaver registry check`."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from otel_contract import export as tc

ROOT = Path(__file__).resolve().parent.parent
WEAVER = os.environ.get("WEAVER_BIN") or shutil.which("weaver")

MANIFEST = {
    "metrics": {
        "orders.placed": {"type": "counter", "unit": "{order}", "description": "Orders",
                          "labels": {"status": {"values": ["ok", "rejected"]}, "region": {"values": ["eu", "us"]}}},
        "orders.pending": {"type": "updowncounter", "unit": "{order}", "description": "Pending",
                           "labels": {"region": {"values": ["other", "us"]}}},
    },
    "spans": {
        "orders.place": {"description": "Place", "attributes": {
            "order.id": {"unbounded": "one per order"}, "region": {"unbounded": "raw caller input"}}},
    },
    "logs": {"app.orders": {"levels": ["INFO"], "fields": {"order_id": {"unbounded": "x"}}}},
}


def definition(doc, key):
    return next(a for a in doc["contract.yaml"]["attributes"] if a["key"] == key)


def test_a_key_used_with_different_value_sets_exports_as_their_union():
    # region is [eu, us] on one metric and [other, us] on another; an unbounded use elsewhere widens it to string
    docs = tc.to_weaver({**MANIFEST, "spans": {}})
    assert [m["value"] for m in definition(docs, "region")["type"]["members"]] == ["eu", "other", "us"]


def test_any_unbounded_use_makes_the_attribute_a_string_and_keeps_the_reason():
    docs = tc.to_weaver(MANIFEST)
    region = definition(docs, "region")
    assert region["type"] == "string" and region["brief"] == "raw caller input"
    assert definition(docs, "order.id")["brief"] == "one per order"


def test_signals_resource_attributes_and_log_exclusion():
    doc = tc.to_weaver(MANIFEST)["contract.yaml"]
    assert doc["file_format"] == "definition/2"
    assert {m["name"]: m["instrument"] for m in doc["metrics"]} == {"orders.placed": "counter", "orders.pending": "updowncounter"}
    assert doc["spans"][0]["type"] == "orders.place" and doc["spans"][0]["name"]["templates"] == ["orders.place"]
    assert {"service.name", "telemetry.sdk.name"} <= {a["key"] for a in doc["attributes"]}
    assert "order_id" not in {a["key"] for a in doc["attributes"]}      # logs are not exported


def test_enum_member_ids_are_sanitised_but_values_kept():
    docs = tc.to_weaver({"metrics": {"m": {"type": "counter", "unit": "1", "labels": {"k": {"values": ["o-1", "2xx", "A b"]}}}}})
    members = definition(docs, "k")["type"]["members"]
    assert [(m["id"], m["value"]) for m in members] == [("v_2xx", "2xx"), ("a_b", "A b"), ("o_1", "o-1")]


@pytest.mark.skipif(not WEAVER, reason="weaver binary not found (put it on PATH or set WEAVER_BIN)")
def test_exported_registry_passes_weaver_registry_check(tmp_path):
    tc.write_weaver(yaml.safe_load((ROOT / "telemetry.yaml").read_text()), tmp_path)
    done = subprocess.run([WEAVER, "registry", "check", "-r", str(tmp_path)], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout + done.stderr


def test_config_bounded_label_exports_as_a_string_with_its_reason():
    docs = tc.to_weaver({"metrics": {"m": {"type": "counter", "unit": "1",
                                           "labels": {"ns": {"bounded_by": "ConfigMap queries", "max_values": 50}}}}})
    ns = definition(docs, "ns")
    assert ns["type"] == "string" and ns["brief"] == "ConfigMap queries"
