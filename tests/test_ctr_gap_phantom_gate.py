"""
Guards the two exclusions in gsc-ctr-pr-agent.find_ctr_gaps.

Without them, ctr=0 satisfies `ctr < 0.5 * expected_ctr` for ANY expected CTR, so
click-dead rows score BEST: the click signal is inverted, not merely absent. Cases are
built from the real 2026-07-23 GSC numbers that exposed it.
"""
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "ctr_agent", Path(__file__).resolve().parent.parent / "scripts" / "gsc-ctr-pr-agent.py"
)
ctr_agent = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ctr_agent)

AEO = "https://chudi.dev/blog/aeo-answer-engine-optimization-explained"
ADHD = "https://chudi.dev/blog/claude-code-skills-adhd-developers"
NEW = "https://chudi.dev/blog/just-published"


def row(page, query, clicks, impressions, position):
    return {
        "page": page,
        "query": query,
        "clicks": clicks,
        "impressions": impressions,
        "ctr": clicks / impressions if impressions else 0.0,
        "position": position,
        "engine": "google",
    }


def test_phantom_page_excluded_despite_having_one_click():
    # The real page: 4,028 impressions, 1 click. A `clicks == 0` gate would MISS it.
    rows = [row(AEO, "how do answer engines decide which sources to cite?", 0, 1167, 8.5),
            row(AEO, "what's the minimum viable aeo program?", 1, 900, 1.0),
            row(AEO, "why citations matter for aeo", 0, 800, 1.8)]
    assert AEO in ctr_agent.phantom_pages(rows)
    assert ctr_agent.find_ctr_gaps(rows, impression_floor=50) == []


def test_converting_page_kept_even_where_one_query_takes_no_clicks():
    # A real gap: the page takes clicks elsewhere, so this query is worth fixing.
    rows = [row(ADHD, "claude adhd skill", 11, 621, 6.4),
            row(ADHD, "adhd developer tools", 0, 300, 7.0)]
    assert ADHD not in ctr_agent.phantom_pages(rows)
    assert "adhd developer tools" in [
        g["query"] for g in ctr_agent.find_ctr_gaps(rows, impression_floor=50)
    ]


def test_new_riser_kept_below_the_exposure_floor():
    # Zero clicks on a page that has barely been visible is a small sample, not a phantom.
    rows = [row(NEW, "brand new query", 0, 117, 14.0),
            row(NEW, "another new query", 0, 60, 12.0)]
    assert ctr_agent.phantom_pages(rows) == set()
    assert len(ctr_agent.find_ctr_gaps(rows, impression_floor=50)) == 2


def test_anchor_rows_dropped_and_never_counted_toward_the_parent():
    # Anchors RESTATE the parent. Counting them laundered ADHD into three 0-click "gaps".
    rows = [row(ADHD, "claude adhd skill", 11, 621, 6.4),
            row(ADHD + "#the-skill", "claude adhd skill", 0, 239, 6.4),
            row(ADHD + "#setup", "claude adhd skill", 0, 239, 6.4)]
    gaps = ctr_agent.find_ctr_gaps(rows, impression_floor=50)
    # The parent survives on its own merit (1.77% actual vs 4% expected at position 6.4)
    # but exactly ONCE, not once per anchor, and never with the anchors' 0% CTR.
    assert [g["page"] for g in gaps] == [ADHD]
    assert gaps[0]["clicks"] == 11


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
    print("all passed")
