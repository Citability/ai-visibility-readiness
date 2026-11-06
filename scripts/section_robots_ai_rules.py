#!/usr/bin/env python3
"""
AVR §2.10 AI Rules in robots.txt Audit

Parses robots.txt for AI-specific user-agent directives. Cloudflare Radar
(May 2026): 79% of top domains have AI-specific rules in robots.txt, but
many get them wrong (inconsistent blocking, missing major crawlers).

Three checks:
  R1: robots.txt exists and is parseable
  R2: AI-specific user-agent rules present (any current search, user-fetch
      or training bot from ai_crawlers.py; Claude-Web / anthropic-ai are
      reported as legacy matches only and do not count).
  R3: Rule completeness - all three AI search bots (OAI-SearchBot,
      Claude-SearchBot, PerplexityBot) explicitly addressed, at most one of
      the training bots GPTBot / ClaudeBot / Google-Extended unaddressed, and
      no search-class inconsistency (one AI search bot blocked while another
      is allowed). Blocking training bots while allowing search bots is a
      legitimate policy and is NOT flagged.

Verdict bands:
  AI-RULES-COMPLETE = R1 + R2 + R3 all pass (robots.txt with complete AI coverage)
  AI-RULES-PARTIAL  = R1 + R2 pass, R3 fails (has rules but inconsistent)
  AI-RULES-MISSING  = R1 or R2 fail (no robots.txt or no AI rules)

Cost: $0 (HTTP GET + local parsing).
"""

import argparse
import json
import re
import sys
from typing import Any
from urllib.parse import urlparse

import requests
from ai_crawlers import (
    AI_SEARCH_BOTS, AVR_LABEL, BOT_CLASS, LEGACY_BOTS, SEARCH_BOTS, TRAIN_BOTS, USER_BOTS,
    addressed, named_agents, parse_robots_groups, status_for,
)


USER_AGENT = (
    "AVR-citability/1.1 "
    "(Section-RobotsAIRules audit; https://citability.dev; "
    "contact: chudi@chudi.dev)"
)

REQUEST_TIMEOUT_SEC = 8

# Current AI bots checked by R2 (legacy tokens reported separately).
AI_USER_AGENTS = SEARCH_BOTS + USER_BOTS + TRAIN_BOTS

# R3 completeness targets.
REQUIRED_SEARCH_BOTS = list(AI_SEARCH_BOTS)
MAJOR_TRAINING_BOTS = ["GPTBot", "ClaudeBot", "Google-Extended"]
MAJOR_AI_CRAWLERS = set(REQUIRED_SEARCH_BOTS) | set(MAJOR_TRAINING_BOTS)


def _site_root(url: str) -> str:
    if not url.startswith("http"):
        url = f"https://{url}"
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}"


def _fetch_robots_txt(site_root: str) -> tuple[str | None, str | None, int | None]:
    """Fetch robots.txt. Returns (body, error, status_code)."""
    url = f"{site_root}/robots.txt"
    headers = {"User-Agent": USER_AGENT}
    try:
        resp = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT_SEC, allow_redirects=True)
        if resp.status_code == 404:
            return None, "not_found", 404
        if resp.status_code >= 400:
            return None, f"http_{resp.status_code}", resp.status_code
        return resp.text, None, resp.status_code
    except requests.RequestException as e:
        return None, f"network_error:{type(e).__name__}", None


def _parse_user_agent_blocks(robots_txt: str) -> dict[str, list[str]]:
    """{user-agent token as written: [directive lines]} built from RFC 9309 groups.

    Kept for callers that want the raw view; R2/R3 use parse_robots_groups.
    """
    blocks: dict[str, list[str]] = {}
    for g in parse_robots_groups(robots_txt):
        lines = [("Allow: " if allow else "Disallow: ") + path for allow, path in g["rules"]]
        for agent in g["agents"]:
            blocks.setdefault(agent, []).extend(lines)
    return blocks


def check_robots_exists(site_root: str) -> tuple[dict[str, Any], str | None]:
    """Check R1: robots.txt exists and is parseable."""
    result: dict[str, Any] = {
        "id": "robots-txt-exists",
        "label": "VERIFIABLE",
        "passed": False,
        "evidence": [],
        "signal_hierarchy_rank": 8,
    }

    body, err, status = _fetch_robots_txt(site_root)
    if err:
        result["evidence"].append({
            "error": err,
            "status_code": status,
            "url": f"{site_root}/robots.txt",
        })
        return result, None

    line_count = len(body.splitlines()) if body else 0
    result["passed"] = line_count >= 2
    result["evidence"].append({
        "status_code": status,
        "line_count": line_count,
        "size_bytes": len(body.encode()) if body else 0,
        "url": f"{site_root}/robots.txt",
    })
    return result, body


def check_ai_rules_present(robots_txt: str | None) -> tuple[dict[str, Any], list[dict]]:
    """Check R2: AI-specific user-agent rules are present."""
    result: dict[str, Any] = {
        "id": "ai-rules-present",
        "label": "VERIFIABLE",
        "passed": False,
        "evidence": [],
        "signal_hierarchy_rank": 9,
    }

    if not robots_txt:
        result["evidence"].append({"error": "no_robots_txt"})
        return result, []

    groups = parse_robots_groups(robots_txt)
    named = named_agents(groups)

    found_ai_agents = []
    for agent_name in AI_USER_AGENTS:
        if agent_name.lower() in named:
            found_ai_agents.append({
                "agent": agent_name,
                "class": BOT_CLASS[agent_name],
                "status": status_for(groups, agent_name),
            })
    legacy = [{"agent": b, "status": status_for(groups, b)} for b in LEGACY_BOTS if b.lower() in named]

    result["passed"] = len(found_ai_agents) >= 1
    result["evidence"].append({
        "ai_agents_found": len(found_ai_agents),
        "agents": found_ai_agents,
        "legacy_matches": legacy,
        "total_user_agent_groups": len(groups),
        "cloudflare_baseline": "79% of top domains have AI-specific rules (Cloudflare Radar, May 2026)",
    })
    return result, groups


def check_rule_completeness(groups: list[dict]) -> dict[str, Any]:
    """Check R3: AI search bots addressed, training bots mostly addressed, no search-class split."""
    result: dict[str, Any] = {
        "id": "ai-rules-completeness",
        "label": "VERIFIABLE",
        "passed": False,
        "evidence": [],
        "signal_hierarchy_rank": 7,
    }

    if not groups:
        result["evidence"].append({"error": "no_blocks_to_check"})
        return result

    covered = sorted(c for c in MAJOR_AI_CRAWLERS if addressed(groups, c))
    missing_search = [c for c in REQUIRED_SEARCH_BOTS if not addressed(groups, c)]
    missing_training = [c for c in MAJOR_TRAINING_BOTS if not addressed(groups, c)]
    missing = sorted(missing_search + missing_training)
    coverage_rate = len(covered) / len(MAJOR_AI_CRAWLERS)

    search_status = {c: status_for(groups, c) for c in REQUIRED_SEARCH_BOTS}
    training_status = {c: status_for(groups, c) for c in MAJOR_TRAINING_BOTS}
    blocked_search = sorted(c for c, st in search_status.items() if st == "blocked")
    allowed_search = sorted(c for c, st in search_status.items() if st != "blocked")

    inconsistency = []
    if blocked_search and allowed_search:
        inconsistency.append({
            "type": "mixed_search_policy",
            "blocked": blocked_search,
            "allowed": allowed_search,
            "note": "Some AI search bots are blocked while others are allowed; the blocked "
                    "engines cannot cite this site.",
        })

    training_opt_out = sorted(c for c, st in training_status.items() if st == "blocked")

    result["passed"] = not missing_search and len(missing_training) <= 1 and not inconsistency
    result["evidence"].append({
        "major_crawlers_total": len(MAJOR_AI_CRAWLERS),
        "covered": covered,
        "missing": missing,
        "missing_search_bots": missing_search,
        "missing_training_bots": missing_training,
        "coverage_rate": round(coverage_rate, 2),
        "has_wildcard": any("*" in g["agents"] for g in groups),
        "search_bot_status": search_status,
        "training_opt_outs": training_opt_out,
        "inconsistencies": inconsistency,
    })
    if not result["passed"]:
        result["compliance_rate"] = round(coverage_rate, 2)

    return result


def run_section_robots_ai_rules(url: str) -> dict[str, Any]:
    """Run the full §2.10 AI Rules in robots.txt section."""
    site_root = _site_root(url)

    r1, robots_body = check_robots_exists(site_root)
    r2, groups = check_ai_rules_present(robots_body)
    r3 = check_rule_completeness(groups)

    checks = [r1, r2, r3]
    pass_count = sum(1 for c in checks if c["passed"])

    if pass_count == 3:
        verdict = "AI-RULES-COMPLETE"
    elif r1["passed"] and r2["passed"]:
        verdict = "AI-RULES-PARTIAL"
    else:
        verdict = "AI-RULES-MISSING"

    recommendations = []
    if not r1["passed"]:
        recommendations.append({
            "id": "rec-create-robots-txt",
            "priority": 1,
            "action": "Create a robots.txt file. 83% of top domains have one (Cloudflare Radar, May 2026).",
        })
    if not r2["passed"] and r1["passed"]:
        recommendations.append({
            "id": "rec-add-ai-rules",
            "priority": 1,
            "action": (
                "Add AI-specific user-agent rules to robots.txt. 79% of top domains "
                "have them. At minimum, explicitly allow the search bots OAI-SearchBot, "
                "Claude-SearchBot, PerplexityBot, Googlebot and Bingbot, then decide on "
                "the training bots GPTBot, ClaudeBot and Google-Extended."
            ),
        })
    if not r3["passed"] and r2["passed"]:
        ev = r3["evidence"][0] if r3["evidence"] else {}
        missing = ev.get("missing", [])
        inconsistencies = ev.get("inconsistencies", [])
        if missing:
            recommendations.append({
                "id": "rec-complete-ai-rules",
                "priority": 2,
                "action": f"Add robots.txt rules for missing AI crawlers: {', '.join(missing)}.",
            })
        if inconsistencies:
            recommendations.append({
                "id": "rec-fix-inconsistent-rules",
                "priority": 1,
                "action": (
                    "Fix inconsistent AI search bot policy: some AI search bots are blocked "
                    "while others are allowed, so the blocked engines cannot cite you. "
                    "Blocking training bots is fine and is not flagged."
                ),
            })

    return {
        "section_id": "section_robots_ai_rules",
        "section_name": "AI Rules in robots.txt",
        "url_audited": url,
        "checks": checks,
        "section_verdict": verdict,
        "pass_count": pass_count,
        "total_checks": len(checks),
        "recommendations": recommendations,
        "spec_version": f"{AVR_LABEL} §2.10 (Cloudflare Radar robots.txt AI rules data, May 2026)",
        "cost_usd": 0.0,
        "label": "VERIFIABLE",
        "cloudflare_baseline": {
            "data_window": "May 17-23, 2026",
            "robots_txt_adoption": "83%",
            "ai_rules_adoption": "79%",
        },
    }


def main():
    parser = argparse.ArgumentParser(
        description="AVR §2.10 AI Rules in robots.txt Audit",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Cost: $0 (HTTP GET + local parsing).",
    )
    parser.add_argument("url", help="URL to audit")
    parser.add_argument("-o", "--output", help="Write JSON result to file")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    if not args.quiet:
        print(f"[section-robots-ai] auditing {args.url} ...", file=sys.stderr)
    result = run_section_robots_ai_rules(args.url)
    if not args.quiet:
        print(f"[section-robots-ai] verdict: {result['section_verdict']}", file=sys.stderr)

    if args.output:
        with open(args.output, "w") as f:
            json.dump(result, f, indent=2)
    else:
        print(json.dumps(result, indent=2))

    code_map = {"AI-RULES-COMPLETE": 0, "AI-RULES-PARTIAL": 1, "AI-RULES-MISSING": 2}
    sys.exit(code_map.get(result["section_verdict"], 2))


if __name__ == "__main__":
    main()
