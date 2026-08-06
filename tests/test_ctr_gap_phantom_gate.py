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


# The second AEO page, diagnosed 2026-08-05. Harder than AEO above: 6,073 impressions and
# 8 clicks over 90d, so it clears every "practically zero" eyeball test the first one fails.
PERPLEXITY = "https://chudi.dev/blog/how-to-optimize-for-perplexity-chatgpt-ai-search"
# Positive control. Real 2026-06-24..2026-07-22 totals: 19,072 impressions, 545 clicks,
# CTR 2.86%. A human audience, on the same property, in the same era.
FABLE = "https://chudi.dev/blog/claude-fable-5-vs-opus-4-8"


def test_second_phantom_page_excluded_on_real_20260805_rows():
    """
    Verbatim rows from the 2026-08-05 query-level pull (scripts/gsc-page-diagnose.ts, 90d).
    GSC returned 200 query rows for this page and EVERY ONE had zero clicks; the page's 8
    total clicks live in the anonymized long tail GSC withholds. So the gate sees 0 clicks
    against ~49 expected and excludes the page, which is the correct call: 503 impressions
    in the top 3 across 74 queries produced no clicks at all.
    """
    rows = [
        row(PERPLEXITY, "how do i allow chatgpt, claude, and perplexity to crawl my site", 0, 189, 1.9),
        row(PERPLEXITY, "how do i optimize blog posts so chatgpt and perplexity actually", 0, 62, 3.0),
        row(PERPLEXITY, "what is the best way to get code or content indexed by ai sear", 0, 47, 2.1),
        row(PERPLEXITY, "how do i optimize content to appear in chatgpt and perplexity", 0, 46, 3.6),
        row(PERPLEXITY, "how do i optimize content for perplexity and chatgpt?", 0, 31, 9.7),
        row(PERPLEXITY, "what content structure and formatting helps articles get cited", 0, 20, 7.0),
        row(PERPLEXITY, "get help optimizing for chatgpt and perplexity", 0, 14, 9.0),
        row(PERPLEXITY, "how do i get my website cited by perplexity?", 0, 11, 1.8),
        # The tell: a literal LLM system-prompt fragment ranking as a query at position 2.
        row(PERPLEXITY, "context: location: united states (not for language). do not in", 0, 1, 2.0),
        # Position 11+ rows are correctly ignored by the exposure tally.
        row(PERPLEXITY, "how can i optimize my content to appear in perplexity and clau", 0, 83, 16.8),
        row(PERPLEXITY, "how can i track which content pieces drive citations in chatgp", 0, 78, 52.8),
    ]
    assert PERPLEXITY in ctr_agent.phantom_pages(rows)
    assert ctr_agent.find_ctr_gaps(rows, impression_floor=10) == []


def test_second_phantom_margin_is_documented_not_comfortable():
    """
    Pins the gate's actual margin on this page so nobody loosens PHANTOM_CLICK_RATIO
    without seeing the cost. Expected clicks from the position<11 rows above are ~49, so
    the page is excluded only while its observed clicks stay under 5% of that, i.e. ~2.4.
    The page's true 90d total is 8 clicks. Those 8 sit in the withheld tail today, but if
    GSC ever returned them as rows this page would slip back through. That is a known
    boundary, not a defect to patch blind: raising the ratio to catch it would start
    excluding real low-CTR pages.
    """
    rows = [
        row(PERPLEXITY, "how do i allow chatgpt, claude, and perplexity to crawl my site", 0, 189, 1.9),
        row(PERPLEXITY, "how do i optimize blog posts so chatgpt and perplexity actually", 0, 62, 3.0),
        row(PERPLEXITY, "what is the best way to get code or content indexed by ai sear", 0, 47, 2.1),
        row(PERPLEXITY, "how do i optimize content to appear in chatgpt and perplexity", 0, 46, 3.6),
        row(PERPLEXITY, "how do i get my website cited by perplexity?", 0, 11, 1.8),
    ]
    expected = sum(
        r["impressions"] * ctr_agent.expected_ctr(r["position"])
        for r in rows if r["position"] < 11
    )
    assert 40 < expected < 60, expected
    threshold = ctr_agent.PHANTOM_CLICK_RATIO * expected
    assert threshold < 8, "page's real 8 clicks would clear the bar; margin is thin by design"


def test_positive_control_page_with_a_human_audience_is_never_touched():
    """
    The control that makes the filter falsifiable. Same property, same period, real
    humans: 19,072 impressions and 545 clicks at 2.86% CTR. If the gate ever excluded
    this page it would be suppressing genuine work, so this test failing means the filter
    has become too aggressive, not that the page changed.
    """
    rows = [
        row(FABLE, "claude fable 5 vs opus 4.8", 545, 19072, 8.0),
        # A real gap ON a converting page: kept, because the page proves a human audience.
        row(FABLE, "fable 5 benchmarks", 0, 400, 5.0),
    ]
    assert FABLE not in ctr_agent.phantom_pages(rows)
    kept = [g["query"] for g in ctr_agent.find_ctr_gaps(rows, impression_floor=50)]
    assert "fable 5 benchmarks" in kept


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
    print("all passed")
