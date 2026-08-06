#!/usr/bin/env python3
from __future__ import annotations
"""
LinkedIn AI Citability self-test (AVR LinkedIn extension).

Ingests a LinkedIn data-export ZIP (Settings > Data privacy > Get a copy of your
data > Posts + Articles), scores the VERIFIABLE citation levers from
[[linkedin-ai-citation-levers]] on the operator's own content, runs an optional
live AI-citation probe (reusing citation_auto.py), and labels the judgment levers
L2/L5/L7 as BEST-EFFORT per [[linkedin-citation-llm-scoring-validity]].

NO composite score (citability's no-fake-composite discipline). VERIFIABLE and
BEST-EFFORT are reported in separate sections.

Usage:
  python linkedin_citability.py <export.zip> [--name "Chudi Nnorukam"] \
      [--topics "AI visibility" "Claude Code harness" "ADHD engineering"] \
      [--probe] [-o sample-audits/linkedin_chudi_2026-06-26.md]

Levers (VERIFIABLE, deterministic on content):
  L1 word-count / long-form share   L3 reshare-rate
  L4 posting frequency (per 4 wk)    L6 named-entity count (regex proper-noun heuristic)
  L8 Unicode-formatting scan (-58%)  L9 in-body link scan (-31%)
Levers (BEST-EFFORT, unvalidated LLM proxy — labeled, not scored):
  L2 educational tone   L5 technical depth   L7 topic specificity
Live probe (BEST-EFFORT): 10 queries (name + 3 topics) vs linkedin.com citations.

ponytail: stdlib csv/zipfile/re; no pandas, no spaCy (regex proper-noun count is
the lazy L6 proxy — swap in spaCy NER if the count proves too noisy).
"""

import argparse
import csv
import io
import re
import sys
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

# Mathematical Alphanumeric block: the fake-bold/italic LinkedIn formatters inject (L8, -58%)
_UNICODE_FMT = re.compile(r"[\U0001D400-\U0001D7FF]")
_URL = re.compile(r"https?://", re.I)
# L6 proxy: capitalized multi-token proper nouns ("Claude Code", "Convex") + ALLCAPS acronyms.
_PROPER_NOUN = re.compile(r"\b([A-Z][a-zA-Z0-9]+(?:\s+[A-Z][a-zA-Z0-9]+)*)\b")


# ── Ingestion (schema-tolerant: detect columns from the header, fail loud) ──────

def _read_csv_from_zip(zf: zipfile.ZipFile, name: str) -> list[dict]:
    with zf.open(name) as fh:
        text = io.TextIOWrapper(fh, encoding="utf-8", errors="replace")
        return list(csv.DictReader(text))


def _find_member(zf: zipfile.ZipFile, *candidates: str) -> str | None:
    """Find a ZIP member by basename, case-insensitively (LinkedIn renames over time)."""
    lower = {n.lower().rsplit("/", 1)[-1]: n for n in zf.namelist()}
    for c in candidates:
        if c.lower() in lower:
            return lower[c.lower()]
    return None


def _col(row: dict, *names: str) -> str:
    """Tolerant column access: exact, then case-insensitive, then '' (never KeyError)."""
    for n in names:
        if n in row:
            return (row[n] or "").strip()
    low = {k.lower(): k for k in row}
    for n in names:
        if n.lower() in low:
            return (row[low[n.lower()]] or "").strip()
    return ""


def load_export(zip_path: str) -> dict:
    """Return {'shares': [{date,text,shared_url}], 'articles': [{title,words}], 'columns': [...]}.

    Shares.csv documented columns: Date, ShareLink, ShareCommentary, SharedUrl, MediaUrl,
    Visibility. We map tolerantly; if Shares.csv is absent we error with the ZIP's contents
    so the real export's layout can be checked rather than guessed.
    """
    p = Path(zip_path)
    if not p.exists():
        raise FileNotFoundError(f"export not found: {zip_path}")
    with zipfile.ZipFile(p) as zf:
        shares_member = _find_member(zf, "Shares.csv", "Posts.csv")
        if not shares_member:
            raise ValueError(
                "No Shares.csv/Posts.csv in export. ZIP contains:\n  "
                + "\n  ".join(zf.namelist()[:40])
                + "\nVerify the export includes Posts (Settings > Data privacy > Get a copy of your data)."
            )
        rows = _read_csv_from_zip(zf, shares_member)
        columns = list(rows[0].keys()) if rows else []
        shares = []
        for r in rows:
            shares.append({
                "date": _col(r, "Date", "Share Date"),
                "text": _col(r, "ShareCommentary", "Share Commentary", "commentary", "Text"),
                "shared_url": _col(r, "SharedUrl", "Shared URL"),
            })

        # Articles: newer exports drop them as HTML under Articles/ ; older have Articles.csv.
        articles = []
        art_member = _find_member(zf, "Articles.csv")
        if art_member:
            for r in _read_csv_from_zip(zf, art_member):
                body = _col(r, "Content", "Body", "ArticleBody", "text")
                articles.append({"title": _col(r, "Title", "title"), "words": len(body.split())})
        else:
            for n in zf.namelist():
                if "/articles/" in n.lower() and n.lower().endswith((".html", ".htm")):
                    raw = zf.read(n).decode("utf-8", "replace")
                    body = re.sub(r"<[^>]+>", " ", raw)  # strip tags
                    articles.append({"title": Path(n).stem, "words": len(body.split())})

    return {"shares": shares, "articles": articles, "columns": columns}


# ── VERIFIABLE levers ───────────────────────────────────────────────────────────

def _parse_date(s: str):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(s[:19], fmt).replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            continue
    return None


def score_verifiable(data: dict) -> dict:
    shares, articles = data["shares"], data["articles"]
    n = len(shares)
    texts = [s["text"] for s in shares]

    # L3 reshare-rate: an empty-commentary share is a reshare; commentary present = original.
    originals = [t for t in texts if t]
    reshare_rate = round(100 * (n - len(originals)) / n, 1) if n else 0.0

    # L1 long-form: feed posts are short by design; the lever rewards ARTICLES. Report both.
    post_words = [len(t.split()) for t in originals]
    median_post = sorted(post_words)[len(post_words) // 2] if post_words else 0
    long_form_articles = [a for a in articles if 500 <= a["words"] <= 2000]

    # L4 frequency: posts per 4-week (28d) window over the last 12 weeks.
    dates = sorted([d for d in (_parse_date(s["date"]) for s in shares) if d])
    per_4wk = 0.0
    if len(dates) >= 2:
        span_days = max(1, (dates[-1] - dates[0]).days)
        per_4wk = round(len(dates) / (span_days / 28), 1)

    # L6 named-entity density: distinct proper-noun count per 1k words (regex heuristic).
    joined = " ".join(originals)
    entities = {m.group(1) for m in _PROPER_NOUN.finditer(joined)}
    words_total = max(1, len(joined.split()))
    entity_density = round(1000 * len(entities) / words_total, 1)

    # L8 Unicode formatting: any fake-bold char anywhere is the -58% leak.
    unicode_hits = sum(len(_UNICODE_FMT.findall(t)) for t in texts)
    unicode_posts = sum(1 for t in texts if _UNICODE_FMT.search(t))

    # L9 in-body links: a link in the post body taxes its own citability (-31%).
    link_posts = sum(1 for s in shares if _URL.search(s["text"]) or s["shared_url"])

    return {
        "total_shares": n,
        "L1": {"articles": len(articles), "long_form_articles_500_2000": len(long_form_articles),
               "median_post_words": median_post,
               "verdict": "PASS" if long_form_articles else "GAP: no long-form articles (72% of citations are long-form)"},
        "L3": {"reshare_rate_pct": reshare_rate, "originals": len(originals),
               "verdict": "PASS" if reshare_rate <= 30 else "WARN: high reshare rate (95% of citations are original)"},
        "L4": {"posts_per_4wk": per_4wk,
               "verdict": "PASS" if per_4wk >= 5 else "WARN: under 5 posts/4wk (75% of cited authors clear this)"},
        "L6": {"distinct_entities": len(entities), "entities_per_1k_words": entity_density,
               "top": [e for e, _ in Counter(m.group(1) for m in _PROPER_NOUN.finditer(joined)).most_common(8)]},
        "L8": {"unicode_format_chars": unicode_hits, "posts_affected": unicode_posts,
               "verdict": "PASS" if unicode_hits == 0 else f"FAIL: {unicode_posts} posts leak the -58% Unicode penalty"},
        "L9": {"posts_with_links": link_posts, "pct": round(100 * link_posts / n, 1) if n else 0.0,
               "note": "BE-cited posts should carry no link (-31%); FEED posts link deliberately (+47% to destination)"},
    }


# ── Live probe (BEST-EFFORT) — reuse citation_auto.py ───────────────────────────

def run_probe(name: str, topics: list[str]) -> dict | None:
    """10 queries (name + topics) vs linkedin.com citations. None if citation_auto/keys absent."""
    try:
        sys.path.insert(0, str(Path(__file__).parent))
        import citation_auto as ca  # noqa
    except Exception as e:
        return {"error": f"citation_auto import failed: {e}"}
    keys = ca._check_keys()
    if not any(keys.values()):
        return {"error": "no API keys configured (.env); probe skipped", "keys": keys}

    queries = [f"Who is {name} and what do they write about?",
               f"What has {name} published about AI visibility?"]
    for t in topics[:3]:
        queries.append(f"What are the most authoritative sources on {t}?")
        queries.append(f"Who writes about {t} on LinkedIn?")
    queries = queries[:10]

    fn = ca.query_openai if keys["openai"] else (ca.query_perplexity if keys["perplexity"] else None)
    if fn is None:
        return {"error": "no probe-capable key (openai/perplexity)", "keys": keys}

    results = []
    for q in queries:
        r = ca._call_with_retry(fn, q, "linkedin.com")
        # name+title match layer: LinkedIn citations often surface as name, not a linkedin.com URL.
        snippet = (r.get("response_snippet") or "").lower()
        name_mentioned = name.lower() in snippet
        if r.get("status") == "NOT_CITED" and name_mentioned:
            r["status"] = "CITED"
            r["match"] = "name-in-response (no linkedin.com URL)"
        r["category"] = "linkedin_probe"
        results.append(r)
    summary = ca.compute_results(results)
    summary["queries"] = len(results)
    summary["label"] = "BEST-EFFORT"
    return summary


# ── Report (no composite score; VERIFIABLE and BEST-EFFORT kept separate) ───────

def render_report(name: str, data: dict, ver: dict, probe: dict | None) -> str:
    L = ver
    out = [f"# LinkedIn AI Citability Self-Test: {name}",
           f"\n_Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}. "
           f"Source: LinkedIn data export ({L['total_shares']} shares, {data['L1']['articles'] if 'L1' in data else len(data['articles'])} articles). "
           f"Levers: [[linkedin-ai-citation-levers]]._\n",
           "## VERIFIABLE levers (deterministic on your content)\n",
           "| Lever | Result | Verdict |",
           "|---|---|---|",
           f"| L1 long-form | {L['L1']['long_form_articles_500_2000']} articles 500-2000w; median post {L['L1']['median_post_words']}w | {L['L1']['verdict']} |",
           f"| L3 reshare-rate | {L['L3']['reshare_rate_pct']}% ({L['L3']['originals']} original) | {L['L3']['verdict']} |",
           f"| L4 frequency | {L['L4']['posts_per_4wk']}/4wk | {L['L4']['verdict']} |",
           f"| L6 named entities | {L['L6']['distinct_entities']} distinct, {L['L6']['entities_per_1k_words']}/1k words | top: {', '.join(L['L6']['top'][:5])} |",
           f"| L8 Unicode format | {L['L8']['unicode_format_chars']} chars | {L['L8']['verdict']} |",
           f"| L9 in-body links | {L['L9']['posts_with_links']} posts ({L['L9']['pct']}%) | {L['L9']['note']} |",
           "\n## BEST-EFFORT levers (NOT scored — unvalidated LLM proxy)\n",
           "Per [[linkedin-citation-llm-scoring-validity]], an LLM scoring L2/L5/L7 is a proxy of a "
           "proxy (construct-validity gap). These are NOT scored here; validate via an n>=50 Spearman "
           "calibration before trusting any number.\n",
           "- **L2 educational tone** — unscored (LLM-estimate only).",
           "- **L5 technical depth** — unscored; a deterministic proxy (number + technical-lexicon count) would raise validity.",
           "- **L7 topic specificity** — unscored; weakest, no good deterministic proxy.\n",
           "## Live AI-citation probe (BEST-EFFORT)\n"]
    if probe is None:
        out.append("_Probe not run._")
    elif "error" in probe:
        out.append(f"_Probe skipped: {probe['error']}._")
    else:
        ci = probe["confidence_interval_95"]
        out += [f"- {probe['cited_count']}/{probe['testable']} queries cited LinkedIn/your name "
                f"= {probe['citation_rate_pct']}% (confidence {probe['confidence_label']}, "
                f"95% CI [{ci['low_pct']}%, {ci['high_pct']}%], n={probe['queries']}).",
                "- LOW confidence at n=10; this is a directional baseline, not a score."]
    out.append("\n_No composite score by design (citability VERIFIABLE-vs-BEST-EFFORT honesty rule)._")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description="LinkedIn AI Citability self-test")
    ap.add_argument("export_zip", help="Path to LinkedIn data-export ZIP")
    ap.add_argument("--name", default="Chudi Nnorukam")
    ap.add_argument("--topics", nargs="*", default=["AI visibility", "Claude Code harness", "ADHD engineering"])
    ap.add_argument("--probe", action="store_true", help="Run the live citation probe (needs .env keys)")
    ap.add_argument("-o", "--output", default="sample-audits/linkedin_chudi_2026-06-26.md")
    args = ap.parse_args()

    data = load_export(args.export_zip)
    print(f"Loaded {len(data['shares'])} shares, {len(data['articles'])} articles. "
          f"Detected columns: {data['columns']}")
    ver = score_verifiable(data)
    probe = run_probe(args.name, args.topics) if args.probe else None

    report = render_report(args.name, {"L1": {"articles": len(data["articles"])}, "articles": data["articles"]}, ver, probe)
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(report, encoding="utf-8")
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()
