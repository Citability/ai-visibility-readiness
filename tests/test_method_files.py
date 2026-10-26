"""Pins for METHOD.md and method.json (W1a, plan-v9 s1). Frozen in commit 1."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
METHOD_MD = (ROOT / "METHOD.md").read_text(encoding="utf8")
METHOD_JSON = ROOT / "method.json"
# sha256 of the byte-identical copy vendored by citability.dev at lib/method/method.json
METHOD_JSON_SHA256 = "bd19e1bd53cf1538558056e29433abb45ce7d6343381d7a7e9d4ba5b6dffd71b"
RECEIPT_LINE = (
    "A citation receipt's SHA-256 is computed over JSON.stringify of these ten fields in this order: "
    "tenant, receiptId, runId, query, model, answer, verdict, prevSha256, capturedAt, publicUrl. "
    "citedPaths is not hashed."
)


def test_method_json_bytes_are_pinned():
    assert hashlib.sha256(METHOD_JSON.read_bytes()).hexdigest() == METHOD_JSON_SHA256


def test_receipt_bytes_line_is_present_and_matches_the_json():
    assert RECEIPT_LINE in METHOD_MD
    fields = json.loads(METHOD_JSON.read_text(encoding="utf8"))["receiptSignedFields"]
    assert ", ".join(fields) in RECEIPT_LINE


def test_v1_is_the_method_in_use_and_counts_llms_txt_and_schema_in_tier_2():
    assert "v1 still counts llms_txt and schema inside Tier 2" in METHOD_MD
    tiers = json.loads(METHOD_JSON.read_text(encoding="utf8"))["tierMap"]
    assert tiers["llms_txt"] == 2 and tiers["schema"] == 2


def test_the_seven_gates_appear_only_under_planned_not_in_use():
    head, _, tail = METHOD_MD.partition("## Planned, not in use")
    assert "Seven readiness gates" in tail
    assert "Seven readiness gates" not in head
    assert "server-rendered text" not in head
