#!/usr/bin/env python3
"""Regression test for the two compute_results() instrument guards
(row-level UNRESOLVED reclassification + dead-engine quarantine flag).

Feeds the 18 archived chudi.dev raw citation runs through the REAL
compute_results() and asserts the guards behave exactly as specified:
only genuinely-empty NOT_CITED rows are pulled out of the denominator,
and only runs where a platform errored on every single attempt get
flagged for quarantine. Run: python3 test_citation_instrument_guards.py
"""
import json
import os

import citation_auto as cit

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _find_raw_files():
    found = []
    for dirpath, dirnames, filenames in os.walk(REPO_ROOT):
        # Skip any directory whose name starts with "." (in place, so os.walk
        # doesn't descend into it at all) — .claude/worktrees holds a
        # duplicate tree that would double-count runs.
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            if fn.startswith("citations_chudi.dev_") and fn.endswith("_raw.json"):
                found.append(os.path.join(dirpath, fn))
    return sorted(found)


def test_exactly_18_raw_files():
    files = _find_raw_files()
    assert len(files) == 18, f"expected 18 raw files, found {len(files)}: {files}"
    print(f"  found {len(files)} raw files")
    return files


def test_runs(files):
    summaries = {}
    for path in files:
        with open(path) as f:
            results = json.load(f)
        summaries[path] = cit.compute_results(results)
    return summaries


def test_quarantine(summaries):
    quarantined = {
        path: s for path, s in summaries.items() if s["quarantined"]
    }
    assert len(quarantined) == 2, (
        f"expected exactly 2 quarantined runs, got {len(quarantined)}: "
        f"{list(quarantined.keys())}"
    )
    dates = sorted(
        os.path.basename(p).split("_")[2] for p in quarantined
    )
    assert dates == ["20260628", "20260706"], f"unexpected quarantine dates: {dates}"
    for path, s in quarantined.items():
        assert s["dead_platforms"] == ["Claude"], (
            f"{path}: expected dead_platforms == ['Claude'], got {s['dead_platforms']}"
        )
    print(f"  quarantined runs: {sorted(os.path.basename(p) for p in quarantined)}")
    print(f"  reasons: {[s['quarantine_reason'] for s in quarantined.values()]}")


def test_unresolved_total(summaries):
    total_unresolved = sum(s["unresolved"] for s in summaries.values())
    assert total_unresolved == 19, f"expected 19 total unresolved rows, got {total_unresolved}"
    print(f"  total unresolved across 18 runs: {total_unresolved}")


def test_accounting_identity(summaries):
    for path, s in summaries.items():
        lhs = s["testable"] + s["errors"] + s["unresolved"]
        assert lhs == s["total_tests"], (
            f"{path}: testable+errors+unresolved={lhs} != total_tests={s['total_tests']}"
        )


def test_rate_bounds(summaries):
    for path, s in summaries.items():
        pct = s["citation_rate_pct"]
        assert 0 <= pct <= 100, f"{path}: citation_rate_pct out of bounds: {pct}"


def test_row_level_regression():
    """A NOT_CITED row WITH cited_urls is a genuine miss and must stay in the
    denominator; only the row with neither urls nor snippet nor error is
    UNRESOLVED. This is the guard that fails loudly if someone "fixes" this
    at engine/platform level instead of row level."""
    results = [
        {
            "platform": "ChatGPT",
            "query": "q1",
            "status": "NOT_CITED",
            "cited_urls": ["https://example.com/other"],
            "response_snippet": "some answer citing someone else",
            "category": "brand",
            "query_id": "1",
        },
        {
            "platform": "ChatGPT",
            "query": "q2",
            "status": "NOT_CITED",
            "cited_urls": [],
            "response_snippet": "",
            "category": "brand",
            "query_id": "2",
        },
    ]
    summary = cit.compute_results(results)
    assert summary["unresolved"] == 1, f"expected unresolved == 1, got {summary['unresolved']}"
    assert summary["testable"] == 1, f"expected testable == 1, got {summary['testable']}"
    print(f"  synthetic regression: unresolved={summary['unresolved']}, testable={summary['testable']}")


if __name__ == "__main__":
    files = test_exactly_18_raw_files()
    summaries = test_runs(files)
    test_quarantine(summaries)
    test_unresolved_total(summaries)
    test_accounting_identity(summaries)
    test_rate_bounds(summaries)
    test_row_level_regression()
    print("\nPASS: citation instrument guards behave correctly across 18 archived runs.")
