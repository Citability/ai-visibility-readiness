"""W1a inventory test, repo B (plan-v10 s1, plan-v11 s1-s2). Frozen in commit 1.

At commit 1 test_no_change_entry_still_matches is RED on purpose: the failure
list is the to-do list. Later commits only rewrite `change` lines until it is
green. Nothing here is edited after commit 1.
"""
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import w1a_inventory as inv  # noqa: E402

CONFIG = inv.load_config()
INVENTORY = inv.read_inventory()
CURRENT = inv.scan()
BY_KEY = defaultdict(list)
for e in INVENTORY:
    BY_KEY[inv.key_of(e)].append(e)


def show(e):
    return f"{e['file']}:{e['line']} [{e['pattern_id']}] {e['line_text'][:110]}"


def test_every_entry_has_a_closed_disposition_and_reason():
    bad = [e for e in INVENTORY if e["disposition"] not in CONFIG["dispositions"] or not e["reason"].strip()]
    assert [show(e) for e in bad] == []


def test_keep_data_reasons_name_a_consumer():
    prefix = CONFIG["keepDataReasonPrefix"]
    bad = [e for e in INVENTORY if e["disposition"] == "keep:data" and not e["reason"].startswith(prefix)]
    assert [show(e) for e in bad] == []


def test_every_change_entry_says_what_the_new_text_is():
    bad = [e for e in INVENTORY if e["disposition"] == "change" and not (e.get("change") or "").strip()]
    assert [show(e) for e in bad] == []


def test_every_current_match_has_an_inventory_entry():
    need = Counter(inv.key_of(e) for e in CURRENT)
    missing = [" | ".join(k)[:140] for k, n in need.items() if len(BY_KEY.get(k, [])) < n]
    assert missing == []


def test_no_change_entry_still_matches_unchanged_the_to_do_list():
    stale = [e for e in CURRENT if any(i["disposition"] == "change" for i in BY_KEY.get(inv.key_of(e), []))]
    assert [show(e) for e in stale] == []


def test_planted_strings_are_caught_by_their_pattern_matcher_self_check():
    compiled = inv.compile_patterns(CONFIG)
    for p in CONFIG["planted"]:
        assert p["pattern_id"] in inv.match_line(p["text"], compiled), p["text"]
