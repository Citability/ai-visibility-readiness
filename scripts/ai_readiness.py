#!/usr/bin/env python3
"""
AVR Section 2: AI Infrastructure Readiness Checks
Checks AI crawler access, structured data depth, content structure, content ratio, semantic HTML.

Note: llms.txt and ai.txt are deliberately excluded. No major AI company (Google, OpenAI,
Anthropic, Meta) confirms reading them. Including them would inflate scores without improving
actual AI visibility. See citability.dev/methodology for rationale.
"""

import json
import re
import sys
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
import warnings

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)


from schema_nodes import iter_schema_nodes, node_types
from ai_crawlers import (
    CITATION_BOTS, LEGACY_BOTS, OPERATORS, TRAIN_BOTS, BOT_CLASS,
    parse_robots_groups, status_for,
)

# Bots reported by check 2.1. Verdict is decided by CITATION_BOTS (search +
# user-fetch) only; training opt-outs are reported but never penalised.
AI_CRAWLERS = {b: OPERATORS[b] for b in CITATION_BOTS + TRAIN_BOTS}


def check_ai_crawler_access(url: str) -> dict:
    """Check 2.1: AI Crawler Access Directives (RFC 9309 group semantics)."""
    parsed = urlparse(url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    result = {
        "check": "2.1_ai_crawler_access",
        "tier": "VERIFIABLE",
        "crawlers": {},
        "verdict": "FAIL",
    }

    try:
        resp = requests.get(f"{base}/robots.txt", timeout=10)
        if resp.status_code != 200:
            result["details"] = {"error": f"robots.txt returned {resp.status_code}"}
            # No robots.txt means all crawlers allowed by default
            for crawler in AI_CRAWLERS:
                result["crawlers"][crawler] = {
                    "status": "allowed_by_default",
                    "operator": AI_CRAWLERS[crawler],
                    "class": BOT_CLASS[crawler],
                }
            result["verdict"] = "PASS"
            return result
        result.update(evaluate_ai_crawler_access(resp.text))
    except requests.RequestException as e:
        result["details"] = {"error": str(e)}

    return result


def evaluate_ai_crawler_access(robots_txt: str) -> dict:
    """Pure part of check 2.1: crawler statuses + verdict from robots.txt text."""
    groups = parse_robots_groups(robots_txt)
    crawlers = {}
    for crawler, operator in AI_CRAWLERS.items():
        crawlers[crawler] = {
            "status": status_for(groups, crawler),
            "operator": operator,
            "class": BOT_CLASS[crawler],
        }
    legacy = {b: status_for(groups, b) for b in LEGACY_BOTS
              if b.lower() in {a for g in groups for a in g["agents"]}}

    citation = [c for c in CITATION_BOTS]
    allowed = sum(1 for c in citation if crawlers[c]["status"] != "blocked")
    total = len(citation)
    if allowed == total:
        verdict = "PASS"
    elif allowed >= total / 2:
        verdict = "PARTIAL"
    else:
        verdict = "FAIL"
    return {
        "crawlers": crawlers,
        "verdict": verdict,
        "details": {
            "verdict_basis": "search + user-fetch bots; training opt-outs not penalised",
            "citation_bots_allowed": allowed,
            "citation_bots_total": total,
            "blocked_search_or_user": sorted(c for c in citation if crawlers[c]["status"] == "blocked"),
            "training_opt_outs": sorted(c for c in TRAIN_BOTS if crawlers[c]["status"] == "blocked"),
            "legacy_matches": legacy,
        },
    }


def _vertical_rich_types(vertical: str | None) -> set[str]:
    """Pick the 'rich' schema-type set for the chosen vertical.

    Returns the publisher-biased default set when no vertical is provided
    (preserves prior behavior). When a vertical is provided, returns that
    vertical's schema_types from verticals.py so e.g. local-healthcare
    weights LocalBusiness/MedicalBusiness/Dentist instead of FAQPage/Article.
    """
    # FAQPage and HowTo are not rewarded: Google ended HowTo rich results in
    # 2023 and FAQ rich results in May 2026.
    default_rich = {"Article", "BlogPosting", "Recipe", "Product", "Review"}
    if not vertical:
        return default_rich
    try:
        from verticals import get_vertical
        return set(get_vertical(vertical).schema_types)
    except Exception:
        # Unknown vertical or import error — fall back to publisher default
        return default_rich


def check_structured_data_depth(url: str, vertical: str | None = None) -> dict:
    """Check 2.2: Structured Data Depth.

    When `vertical` is set, the 'rich types' check uses that vertical's
    weighted schema_types from verticals.py (e.g. local-healthcare weights
    LocalBusiness/MedicalBusiness/Dentist). When vertical is None, falls back
    to the publisher-biased default set for backwards compatibility.
    """
    parsed = urlparse(url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    result = {
        "check": "2.2_structured_data_depth",
        "tier": "VERIFIABLE",
        "details": {},
        "verdict": "FAIL",
    }

    # Get sitemap pages
    pages = []
    try:
        sitemap_resp = requests.get(f"{base}/sitemap.xml", timeout=10)
        if sitemap_resp.status_code == 200:
            page_urls = re.findall(r"<loc>(.*?)</loc>", sitemap_resp.text)
            pages = page_urls[:20]  # Sample up to 20 pages
    except requests.RequestException:
        pass

    if not pages:
        pages = [url]  # At minimum, check the provided URL

    schema_types_found = set()
    pages_with_schema = 0
    pages_checked = 0

    for page_url in pages:
        try:
            resp = requests.get(page_url, timeout=10, headers={"User-Agent": "AVR-Auditor/1.0"})
            pages_checked += 1
            soup = BeautifulSoup(resp.text, "lxml")
            ld_scripts = soup.find_all("script", type="application/ld+json")

            if ld_scripts:
                pages_with_schema += 1
                for script in ld_scripts:
                    try:
                        data = json.loads(script.string or "")
                        for node in iter_schema_nodes(data):
                            schema_types_found.update(node_types(node))
                    except (json.JSONDecodeError, AttributeError, TypeError):
                        pass
        except requests.RequestException:
            pass

    coverage = pages_with_schema / pages_checked if pages_checked > 0 else 0
    rich_types = _vertical_rich_types(vertical)
    has_rich_types = bool(schema_types_found & rich_types)
    matched_rich = sorted(schema_types_found & rich_types)

    result["details"] = {
        "pages_checked": pages_checked,
        "pages_with_schema": pages_with_schema,
        "coverage_pct": round(coverage * 100, 1),
        "schema_types": sorted(schema_types_found),
        "unique_type_count": len(schema_types_found),
        "has_rich_result_types": has_rich_types,
        "vertical": vertical,
        "rich_types_expected": sorted(rich_types),
        "rich_types_matched": matched_rich,
    }

    # Vertical-aware verdict: if a vertical is set, MISSING the vertical's
    # rich types is a stronger signal than schema-type count alone. A local
    # ortho without LocalBusiness/MedicalBusiness fails the 'rich' check
    # even if it has 5 generic Article schemas.
    if vertical and not has_rich_types:
        result["verdict"] = "FAIL"
    elif coverage > 0.8 and len(schema_types_found) >= 3:
        result["verdict"] = "PASS"
    elif coverage > 0.5 or len(schema_types_found) >= 1:
        result["verdict"] = "PARTIAL"
    else:
        result["verdict"] = "FAIL"

    return result


def check_content_structure(url: str) -> dict:
    """Check 2.3: Content Structure Quality."""
    result = {
        "check": "2.3_content_structure",
        "tier": "VERIFIABLE",
        "details": {},
        "verdict": "FAIL",
    }

    try:
        resp = requests.get(url, timeout=15, headers={"User-Agent": "AVR-Auditor/1.0"})
        soup = BeautifulSoup(resp.text, "lxml")

        # Heading analysis
        headings = []
        for level in range(1, 7):
            for tag in soup.find_all(f"h{level}"):
                text = tag.get_text(strip=True)
                if text:
                    headings.append({"level": level, "text": text[:80]})

        h1_count = sum(1 for h in headings if h["level"] == 1)
        levels_used = sorted(set(h["level"] for h in headings))

        # Check hierarchy (no skipping)
        hierarchy_ok = True
        for i in range(len(levels_used) - 1):
            if levels_used[i + 1] - levels_used[i] > 1:
                hierarchy_ok = False
                break

        # Paragraph analysis
        paragraphs = soup.find_all("p")
        p_word_counts = []
        for p in paragraphs:
            text = p.get_text(strip=True)
            if text:
                p_word_counts.append(len(text.split()))

        avg_p_words = sum(p_word_counts) / len(p_word_counts) if p_word_counts else 0

        # FAQ detection
        has_faq = bool(soup.find_all("details")) or bool(
            re.search(r'<script[^>]*type="application/ld\+json"[^>]*>.*?"FAQPage"', resp.text, re.DOTALL)
        )

        result["details"] = {
            "h1_count": h1_count,
            "total_headings": len(headings),
            "heading_levels_used": levels_used,
            "hierarchy_clean": hierarchy_ok,
            "section_count": max(len(headings) - 1, 0),
            "paragraph_count": len(p_word_counts),
            "avg_paragraph_words": round(avg_p_words, 0),
            "has_faq_pattern": has_faq,
            "headings_sample": headings[:10],
        }

        single_h1 = h1_count == 1
        good_sections = len(headings) >= 4
        readable_paragraphs = avg_p_words < 150

        if single_h1 and hierarchy_ok and good_sections and readable_paragraphs:
            result["verdict"] = "PASS"
        elif good_sections:
            result["verdict"] = "PARTIAL"
        else:
            result["verdict"] = "FAIL"

    except requests.RequestException as e:
        result["error"] = str(e)

    return result


def check_content_ratio(url: str) -> dict:
    """Check 2.4: Machine-Readable Content Ratio."""
    result = {
        "check": "2.4_content_ratio",
        "tier": "VERIFIABLE",
        "details": {},
        "verdict": "FAIL",
    }

    try:
        resp = requests.get(url, timeout=15, headers={"User-Agent": "AVR-Auditor/1.0"})
        html = resp.text
        total_bytes = len(html)

        # Strip scripts, styles, tags
        text = re.sub(r"<script[^>]*>.*?</script>", "", html, flags=re.DOTALL)
        text = re.sub(r"<style[^>]*>.*?</style>", "", text, flags=re.DOTALL)
        text = re.sub(r"<[^>]+>", "", text)
        text = re.sub(r"\s+", " ", text).strip()
        content_bytes = len(text)

        ratio = content_bytes / total_bytes if total_bytes > 0 else 0

        # Content-sufficient override: if raw text is large enough, low ratio
        # just means framework overhead (SSR hydration, CSS-in-JS), not thin content
        content_sufficient = content_bytes > 3000

        result["details"] = {
            "total_html_bytes": total_bytes,
            "text_content_bytes": content_bytes,
            "content_ratio_pct": round(ratio * 100, 1),
            "content_sufficient_override": content_sufficient,
        }

        if ratio > 0.25 and content_bytes > 1000:
            result["verdict"] = "PASS"
        elif content_sufficient:
            result["verdict"] = "PASS"
            result["details"]["note"] = "Low ratio due to framework overhead, but content volume is sufficient"
        elif ratio > 0.10 and content_bytes > 500:
            result["verdict"] = "PARTIAL"
        else:
            result["verdict"] = "FAIL"

    except requests.RequestException as e:
        result["error"] = str(e)

    return result


def check_semantic_html(url: str) -> dict:
    """Check 2.5: Semantic HTML and Accessibility."""
    result = {
        "check": "2.5_semantic_html",
        "tier": "VERIFIABLE",
        "details": {},
        "verdict": "FAIL",
    }

    try:
        resp = requests.get(url, timeout=15, headers={"User-Agent": "AVR-Auditor/1.0"})
        soup = BeautifulSoup(resp.text, "lxml")

        elements = {
            "article": len(soup.find_all("article")),
            "main": len(soup.find_all("main")),
            "nav": len(soup.find_all("nav")),
            "section": len(soup.find_all("section")),
            "aside": len(soup.find_all("aside")),
            "figure": len(soup.find_all("figure")),
            "time": len(soup.find_all("time")),
        }

        imgs = soup.find_all("img")
        imgs_with_alt = sum(1 for img in imgs if img.get("alt", "").strip())
        total_imgs = len(imgs)
        alt_coverage = imgs_with_alt / total_imgs if total_imgs > 0 else 1.0

        result["details"] = {
            "semantic_elements": elements,
            "images_total": total_imgs,
            "images_with_alt": imgs_with_alt,
            "alt_text_coverage_pct": round(alt_coverage * 100, 1),
        }

        has_content_element = elements["article"] > 0 or elements["main"] > 0
        has_nav = elements["nav"] > 0
        good_alt_coverage = alt_coverage >= 0.8

        if has_content_element and has_nav and good_alt_coverage:
            result["verdict"] = "PASS"
        elif has_content_element or good_alt_coverage:
            result["verdict"] = "PARTIAL"
        else:
            result["verdict"] = "FAIL"

    except requests.RequestException as e:
        result["error"] = str(e)

    return result


def run_ai_readiness(url: str, vertical: str | None = None) -> dict:
    """Run all AI Infrastructure Readiness checks for a URL.

    Args:
        url: target URL
        vertical: optional vertical profile name from verticals.py
            ('local-healthcare', 'saas-tool', 'personal-brand', 'tech-publisher').
            When set, structured-data check weights vertical-appropriate
            schema types (e.g. LocalBusiness/MedicalBusiness for local-healthcare)
            instead of the publisher-biased default.
    """
    results = {
        "section": "2_ai_infrastructure_readiness",
        "url": url,
        "vertical": vertical,
        "checks": [],
        "section_verdict": "FAIL",
    }

    results["checks"].append(check_ai_crawler_access(url))
    results["checks"].append(check_structured_data_depth(url, vertical=vertical))
    results["checks"].append(check_content_structure(url))
    results["checks"].append(check_content_ratio(url))
    results["checks"].append(check_semantic_html(url))

    verdicts = [c["verdict"] for c in results["checks"]]
    if all(v == "PASS" for v in verdicts):
        results["section_verdict"] = "PASS"
    elif any(v == "FAIL" for v in verdicts):
        results["section_verdict"] = "FAIL" if verdicts.count("FAIL") > len(verdicts) / 2 else "PARTIAL"
    else:
        results["section_verdict"] = "PARTIAL"

    return results


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python ai_readiness.py <URL>")
        sys.exit(1)

    target_url = sys.argv[1]
    if not target_url.startswith("http"):
        target_url = f"https://{target_url}"

    output = run_ai_readiness(target_url)
    print(json.dumps(output, indent=2))
