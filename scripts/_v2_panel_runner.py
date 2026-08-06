#!/usr/bin/env python3
"""Bi-weekly citability.dev v2 citation panel (25 queries x 4 platforms).

Reuses citation_auto.query_* functions. Records cited_domain + cited_cluster per
query x platform. Domain rate and cluster rate are reported SEPARATELY, never summed.
"""
import json
import sys
import datetime
import concurrent.futures as cf
from citation_auto import query_openai, query_perplexity, query_anthropic, query_gemini

TARGET_DOMAIN = "citability.dev"
CLUSTER_DOMAIN_PREFIX = "freecodecamp.org/news"
CLUSTER_SLUG = "how-to-measure-your-ai-citation-rate"

PANEL = {
    "brand": [
        "What is citability.dev",
        "What is Citability the AI tool",
        "Who built citability.dev",
        "What is the AI Visibility Readiness Framework",
        "citability.dev review",
    ],
    "topic": [
        "How to measure AI citation rate",
        "Best practices for AI citability audits",
        "How to test if AI cites my site",
        "How to measure brand visibility in ChatGPT and Perplexity",
        "Difference between AI visibility and AI citation",
    ],
    "long-tail": [
        "Tools that measure domain citation rate",
        "Which tools measure domain citation rate",
        "AI citation velocity",
        "What is citation rate and how is it calculated in AI search monitoring",
        "AI citation rate tools 2026",
    ],
    "competitor": [
        "Best AI visibility audit tool",
        "Best AEO frameworks 2026",
        "Best AI citation tracking tools",
        "Ahrefs vs citability for AI visibility",
        "Best GEO consultants 2026",
    ],
    "cluster": [
        "How do I measure AI citation rate across ChatGPT Perplexity and Claude",
        "What is the methodology for measuring AI citations across multiple LLMs",
        "Step by step tutorial for measuring AI citation rate",
        "freeCodeCamp AI citation rate guide",
        "How to track if my brand is cited by ChatGPT Perplexity Claude Gemini",
    ],
}

PLATFORMS = {
    "ChatGPT": query_openai,
    "Perplexity": query_perplexity,
    "Claude": query_anthropic,
    "Gemini": query_gemini,
}


def is_cluster(url: str) -> bool:
    if not url:
        return False
    u = url.lower()
    return CLUSTER_DOMAIN_PREFIX in u and CLUSTER_SLUG in u


def run_one(category, query, platform_name, fn):
    try:
        r = fn(query, TARGET_DOMAIN)
    except Exception as e:  # noqa
        r = {"status": "ERROR", "cited_urls": [], "error": str(e)}
    cited_urls = r.get("cited_urls", []) or []
    cited_domain = r.get("status") == "CITED"
    cited_cluster = any(is_cluster(u) for u in cited_urls)
    position = None
    for i, u in enumerate(cited_urls):
        if is_cluster(u) or (TARGET_DOMAIN in (u or "").lower()):
            position = i + 1
            break
    if position is None and cited_urls:
        position = 1 if (cited_domain or cited_cluster) else None
    return {
        "query": query,
        "platform": platform_name,
        "category": category,
        "cited_domain": cited_domain,
        "cited_cluster": cited_cluster,
        "cited_urls": cited_urls,
        "position": position,
        "status": r.get("status"),
    }


def main():
    tasks = []
    for category, queries in PANEL.items():
        for q in queries:
            for pname, fn in PLATFORMS.items():
                tasks.append((category, q, pname, fn))

    results = []
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(run_one, *t) for t in tasks]
        for f in cf.as_completed(futs):
            results.append(f.result())

    domain_cited = sum(1 for r in results if r["cited_domain"])
    cluster_cited = sum(1 for r in results if r["cited_cluster"])
    n = len(results)

    def by_platform(key):
        out = {}
        for p in PLATFORMS:
            out[p] = sum(1 for r in results if r["platform"] == p and r[key])
        return out

    iso = datetime.date.today().isocalendar()
    row = {
        "run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "iso_week": iso[1],
        "iso_year": iso[0],
        "panel_version": "v2",
        "site": "citability.dev",
        "citation_rate_pct": round(domain_cited / n * 100, 2) if n else 0,
        "cluster_citation_rate_pct": round(cluster_cited / n * 100, 2) if n else 0,
        "domain_by_platform": by_platform("cited_domain"),
        "cluster_by_platform": by_platform("cited_cluster"),
        "results": results,
    }
    print(json.dumps(row))


if __name__ == "__main__":
    main()
