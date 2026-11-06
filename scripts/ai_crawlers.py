#!/usr/bin/env python3
"""
Shared AI-crawler taxonomy, RFC 9309 robots.txt evaluator and the AVR
version constant.

Mirrors the bot classes in citability-dev lib/crawler-registry.ts so the
scanner and the web app agree on which bot does what:

  SEARCH  - builds the index an AI answer engine cites from. Blocking these
            removes the site from that engine's answers. Googlebot governs
            Google AI Overviews / AI Mode; Bingbot feeds Copilot and ChatGPT
            search partners.
  USER    - fetches a page because a person asked an assistant right now.
  TRAIN   - collects training data. Blocking these is a legitimate content
            choice and does NOT remove a site from AI search answers.
            Google-Extended only governs Gemini training/grounding, not AI
            Overviews.
  LEGACY  - retired tokens (Claude-Web, anthropic-ai). A rule for them counts
            as a legacy match only, never as coverage of a current bot.
"""

from __future__ import annotations

import re

# One version for every artefact the scanner emits (report header, PDF,
# section spec_version strings, CLI labels).
AVR_VERSION = "1.2.0"
AVR_LABEL = f"AVR v{AVR_VERSION}"

SEARCH_BOTS = ["OAI-SearchBot", "Claude-SearchBot", "PerplexityBot", "Googlebot", "Bingbot"]
# The three AI-native search indexes; Googlebot/Bingbot are classic search
# bots almost every site already serves.
AI_SEARCH_BOTS = ["OAI-SearchBot", "Claude-SearchBot", "PerplexityBot"]
USER_BOTS = [
    "ChatGPT-User", "Claude-User", "Perplexity-User", "DuckAssistBot",
    "MistralAI-User", "Amzn-User", "Meta-ExternalFetcher", "Google-Agent",
]
TRAIN_BOTS = ["GPTBot", "ClaudeBot", "Google-Extended", "Applebot-Extended", "CCBot", "Meta-ExternalAgent"]
LEGACY_BOTS = ["Claude-Web", "anthropic-ai"]

OPERATORS = {
    "OAI-SearchBot": "OpenAI (ChatGPT search index)",
    "Claude-SearchBot": "Anthropic (Claude search index)",
    "PerplexityBot": "Perplexity (search index)",
    "Googlebot": "Google (Search, AI Overviews, AI Mode)",
    "Bingbot": "Microsoft (Bing, Copilot)",
    "ChatGPT-User": "OpenAI (user-triggered fetch)",
    "Claude-User": "Anthropic (user-triggered fetch)",
    "Perplexity-User": "Perplexity (user-triggered fetch)",
    "DuckAssistBot": "DuckDuckGo (DuckAssist fetch)",
    "MistralAI-User": "Mistral (Le Chat user fetch)",
    "Amzn-User": "Amazon (Alexa/Rufus user fetch)",
    "Meta-ExternalFetcher": "Meta (user-triggered fetch)",
    "Google-Agent": "Google (user-triggered agent)",
    "GPTBot": "OpenAI (model training)",
    "ClaudeBot": "Anthropic (model training)",
    "Google-Extended": "Google (Gemini training only; not AI Overviews)",
    "Applebot-Extended": "Apple (Apple Intelligence training)",
    "CCBot": "Common Crawl (open dataset used for training)",
    "Meta-ExternalAgent": "Meta (model training)",
    "Claude-Web": "Anthropic (legacy token, retired)",
    "anthropic-ai": "Anthropic (legacy token, retired)",
}

BOT_CLASS = {
    **{b: "search" for b in SEARCH_BOTS},
    **{b: "user" for b in USER_BOTS},
    **{b: "train" for b in TRAIN_BOTS},
    **{b: "legacy" for b in LEGACY_BOTS},
}

ALL_AI_BOTS = SEARCH_BOTS + USER_BOTS + TRAIN_BOTS + LEGACY_BOTS
# Bots whose access decides whether a site can be cited (search + user).
CITATION_BOTS = SEARCH_BOTS + USER_BOTS


def robots_fix_copy() -> str:
    """Plain-language fix line naming the bots that decide AI citation."""
    return (
        "In your robots.txt file, confirm that no Disallow rule blocks the search bots "
        "OAI-SearchBot, Claude-SearchBot, PerplexityBot, Googlebot, or Bingbot. "
        "Blocking training bots such as GPTBot or ClaudeBot is optional and does not "
        "remove you from AI search answers."
    )


# ---------------------------------------------------------------- robots.txt

_LINE_RE = re.compile(r"^\s*([A-Za-z-]+)\s*:\s*(.*?)\s*$")


def parse_robots_groups(robots_txt: str) -> list[dict]:
    """Parse robots.txt into RFC 9309 groups.

    Each group is {"agents": [lower-case tokens], "rules": [(allow: bool, path)]}.
    Consecutive user-agent lines share one group; a user-agent line after a
    rule starts a new group. Tolerates "User-agent:X" with no space, comments,
    CRLF and stray whitespace.
    """
    groups: list[dict] = []
    current: dict | None = None
    last_was_agent = False
    for raw in robots_txt.splitlines():
        line = raw.split("#", 1)[0]
        m = _LINE_RE.match(line)
        if not m:
            continue
        key, value = m.group(1).lower(), m.group(2)
        if key == "user-agent":
            if current is None or not last_was_agent:
                current = {"agents": [], "rules": []}
                groups.append(current)
            current["agents"].append(value.strip().lower())
            last_was_agent = True
        elif key in ("allow", "disallow"):
            last_was_agent = False
            if current is None:
                continue
            if key == "disallow" and value == "":
                continue  # "Disallow:" with no path allows everything
            current["rules"].append((key == "allow", value))
        else:
            # sitemap, crawl-delay etc. do not end the user-agent run per RFC,
            # but they are not rules either.
            pass
    return groups


def _group_for(groups: list[dict], agent: str) -> tuple[list[tuple[bool, str]] | None, bool]:
    """Rules that apply to `agent`, and whether they came from a named group.

    RFC 9309: a group naming the product token beats `*`; several groups that
    name the same token are merged.
    """
    token = agent.lower()
    named = [g for g in groups if token in g["agents"]]
    if named:
        return [r for g in named for r in g["rules"]], True
    star = [g for g in groups if "*" in g["agents"]]
    if star:
        return [r for g in star for r in g["rules"]], False
    return None, False


def _path_match(pattern: str, path: str) -> int:
    """Length of the match of `pattern` against `path`, or -1 if none."""
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = "".join(".*" if ch == "*" else re.escape(ch) for ch in body)
    regex = "^" + regex + ("$" if anchored else "")
    return len(pattern) if re.match(regex, path) else -1


def is_allowed(rules: list[tuple[bool, str]], path: str = "/") -> tuple[bool, bool]:
    """(allowed, matched_any_rule) for `path`: longest match wins, Allow wins ties."""
    best_len, best_allow = -1, True
    for allow, pattern in rules:
        n = _path_match(pattern, path)
        if n > best_len or (n == best_len and n >= 0 and allow):
            best_len, best_allow = n, allow
    return best_allow, best_len >= 0


def status_for(groups: list[dict], agent: str, path: str = "/") -> str:
    """blocked | explicitly_allowed | allowed_by_default for `agent` at `path`."""
    rules, named = _group_for(groups, agent)
    if rules is None:
        return "allowed_by_default"
    allowed, matched = is_allowed(rules, path)
    if not allowed:
        return "blocked"
    if named:
        return "explicitly_allowed"
    return "allowed_by_default"


def named_agents(groups: list[dict]) -> set[str]:
    """Every user-agent token named in any group (lower-case)."""
    return {a for g in groups for a in g["agents"]}


def addressed(groups: list[dict], agent: str) -> bool:
    return agent.lower() in named_agents(groups)
