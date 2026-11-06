"""
Tests for the scanner-currency fixes (2026-11-06):

  1. JSON-LD @graph walk + @type lists (checks 1.3 and 2.2)
  2. FAQPage / BreadcrumbList / WebSite do not need `name` (check 1.3)
  3. FAQPage and HowTo are no longer rewarded as rich types (check 2.2)
  4. llms.txt benefit copy removed from buyer report copy
  5. robots fix copy names the search bots
  6. one AVR version constant (1.2.0) across report, PDF, sections
  7. bot taxonomy reused from ai_crawlers.py (search / user / train / legacy)
  8. "User-agent:X" (no space) and multi-agent groups parse correctly
  9. blocking training bots while allowing search bots is not penalised
 10. TBT labelled as a lab proxy for INP

All hermetic: no network.
Run with: pytest tests/test_scanner_currency.py -v
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import ai_crawlers as ac  # noqa: E402
import ai_readiness  # noqa: E402
import report_generator  # noqa: E402
import section_content_intent_signaling as intent  # noqa: E402
import section_robots_ai_rules as rar  # noqa: E402
import seo_foundation  # noqa: E402
from schema_nodes import iter_schema_nodes, node_types  # noqa: E402


# ------------------------------------------------------------ 1-2: schema walk

GRAPH = json.dumps({
    "@context": "https://schema.org",
    "@graph": [
        {"@type": "Organization", "name": "Acme"},
        {"@type": "WebSite", "url": "https://acme.test"},
        {"@type": "BreadcrumbList", "itemListElement": []},
        {"@type": "FAQPage", "mainEntity": []},
        {"@type": ["LocalBusiness", "Dentist"], "name": "Acme Dental"},
    ],
})


def test_graph_nodes_are_walked():
    nodes = list(iter_schema_nodes(json.loads(GRAPH)))
    types = [t for n in nodes for t in node_types(n)]
    assert types == ["Organization", "WebSite", "BreadcrumbList", "FAQPage", "LocalBusiness", "Dentist"]


def test_schema_markup_passes_without_name_on_container_types():
    out = seo_foundation.evaluate_schema_scripts([GRAPH])
    assert out["verdict"] == "PASS"
    assert len(out["schemas"]) == 5  # was 1 ("Unknown") before the @graph walk


def test_schema_markup_still_requires_name_on_entities():
    raw = json.dumps({"@graph": [{"@type": "Organization", "url": "https://x.test"}]})
    assert seo_foundation.evaluate_schema_scripts([raw])["verdict"] == "PARTIAL"


def test_schema_markup_invalid_json_fails():
    assert seo_foundation.evaluate_schema_scripts(["{not json"])["verdict"] == "FAIL"


def test_type_list_does_not_crash_structured_data_depth():
    # 2.2 used to call set.add(list) -> TypeError on @type lists.
    found = set()
    for n in iter_schema_nodes(json.loads(GRAPH)):
        found.update(node_types(n))
    assert {"LocalBusiness", "Dentist"} <= found


# ------------------------------------------------------------ 3: rich types

def test_faq_and_howto_not_rewarded():
    rich = ai_readiness._vertical_rich_types(None)
    assert "FAQPage" not in rich and "HowTo" not in rich
    assert "Article" in rich


# ------------------------------------------------------------ 4-5: report copy

def _buyer_info(key):
    return dict(report_generator._CHECK_BUYER_INFO).get(key)


def test_llms_txt_benefit_copy_removed():
    assert _buyer_info("llms_txt") is None
    assert "llms_txt" not in dict(report_generator._FAIL_EVIDENCE)
    src = (SCRIPTS / "report_generator.py").read_text()
    assert "AI content map (llms.txt)" not in src


def test_robots_fix_copy_names_search_bots():
    fix = _buyer_info("crawler_access")[4]
    for bot in ("OAI-SearchBot", "Claude-SearchBot", "PerplexityBot", "Googlebot", "Bingbot"):
        assert bot in fix


# ------------------------------------------------------------ 6: version

def test_single_avr_version_constant():
    assert ac.AVR_VERSION == "1.2.0"
    stale = re.compile(r'["\'][^"\'\n]*AVR v1\.[01]\.0')
    offenders = []
    for p in SCRIPTS.glob("*.py"):
        for i, line in enumerate(p.read_text().splitlines(), 1):
            s = line.strip()
            if s.startswith("#") or not stale.search(line):
                continue
            offenders.append(f"{p.name}:{i}")
    # Only prose docstrings / help text may still cite the version a section was introduced in.
    allowed = {"run_audit.py", "section_citation_decay.py"}
    assert all(o.split(":")[0] in allowed for o in offenders), offenders
    assert rar.run_section_robots_ai_rules.__code__  # import smoke


def test_section_spec_versions_use_constant():
    for name in ("section_robots_ai_rules", "section_crawl_signal", "section_agent_readiness_tier",
                 "section_bot_response_code", "section_markdown_negotiation"):
        src = (SCRIPTS / f"{name}.py").read_text()
        assert '"spec_version": f"{AVR_LABEL}' in src, name


# ------------------------------------------------------------ 7: taxonomy

def test_taxonomy_matches_registry_classes():
    assert ac.BOT_CLASS["OAI-SearchBot"] == "search"
    assert ac.BOT_CLASS["Claude-SearchBot"] == "search"
    assert ac.BOT_CLASS["Googlebot"] == "search"
    assert ac.BOT_CLASS["Claude-User"] == "user"
    assert ac.BOT_CLASS["ClaudeBot"] == "train"
    assert ac.BOT_CLASS["Google-Extended"] == "train"
    assert ac.BOT_CLASS["Claude-Web"] == "legacy"
    assert ac.BOT_CLASS["anthropic-ai"] == "legacy"
    assert "Google-Extended" not in ac.CITATION_BOTS


def test_operator_labels_corrected():
    assert "training" in ac.OPERATORS["ClaudeBot"]
    assert "not AI Overviews" in ac.OPERATORS["Google-Extended"]


def test_legacy_only_does_not_pass_r2():
    r2, _ = rar.check_ai_rules_present("User-agent: anthropic-ai\nDisallow: /\n")
    assert r2["passed"] is False
    assert r2["evidence"][0]["legacy_matches"][0]["agent"] == "anthropic-ai"


# ------------------------------------------------------------ 8: parsing

def test_no_space_user_agent_and_multi_agent_group():
    txt = "User-agent:GPTBot\nUser-agent: ClaudeBot\nDisallow: /\n\nUser-agent: *\nAllow: /\n"
    g = ac.parse_robots_groups(txt)
    assert ac.status_for(g, "GPTBot") == "blocked"
    assert ac.status_for(g, "ClaudeBot") == "blocked"  # old 2.1 parser missed this
    assert ac.status_for(g, "PerplexityBot") == "allowed_by_default"


def test_specific_group_beats_wildcard_and_longest_match():
    txt = "User-agent: *\nDisallow: /\n\nUser-agent: OAI-SearchBot\nDisallow: /private\n"
    g = ac.parse_robots_groups(txt)
    assert ac.status_for(g, "OAI-SearchBot") == "explicitly_allowed"
    assert ac.status_for(g, "Claude-SearchBot") == "blocked"
    g2 = ac.parse_robots_groups("User-agent: *\nDisallow: /\nAllow: /$\n")
    assert ac.status_for(g2, "PerplexityBot") == "allowed_by_default"


def test_empty_disallow_allows():
    g = ac.parse_robots_groups("User-agent: GPTBot\nDisallow:\n")
    assert ac.status_for(g, "GPTBot") == "explicitly_allowed"


def test_content_intent_group_applies_to_all_agents():
    intents = intent.parse_robots_intent("User-agent:GPTBot\nUser-agent: OAI-SearchBot\nsearch: yes\n")
    assert intents["gptbot"] == {"search": "yes"}
    assert intents["oai-searchbot"] == {"search": "yes"}


# ------------------------------------------------------------ 9: training opt-out

TRAIN_OPT_OUT = """
User-agent: GPTBot
User-agent: ClaudeBot
User-agent: Google-Extended
User-agent: CCBot
Disallow: /

User-agent: OAI-SearchBot
User-agent: Claude-SearchBot
User-agent: PerplexityBot
User-agent: ChatGPT-User
Allow: /

User-agent: *
Allow: /
"""


def test_training_opt_out_passes_crawler_access():
    out = ai_readiness.evaluate_ai_crawler_access(TRAIN_OPT_OUT)
    assert out["verdict"] == "PASS"
    assert set(out["details"]["training_opt_outs"]) == {"GPTBot", "ClaudeBot", "Google-Extended", "CCBot"}


def test_training_opt_out_is_complete_not_mixed():
    _, groups = rar.check_ai_rules_present(TRAIN_OPT_OUT)
    r3 = rar.check_rule_completeness(groups)
    assert r3["passed"] is True
    assert r3["evidence"][0]["inconsistencies"] == []


def test_blocking_a_search_bot_is_flagged():
    txt = TRAIN_OPT_OUT.replace("User-agent: PerplexityBot\n", "") + "\nUser-agent: PerplexityBot\nDisallow: /\n"
    out = ai_readiness.evaluate_ai_crawler_access(txt)
    assert "PerplexityBot" in out["details"]["blocked_search_or_user"]
    _, groups = rar.check_ai_rules_present(txt)
    r3 = rar.check_rule_completeness(groups)
    assert r3["passed"] is False
    assert r3["evidence"][0]["inconsistencies"][0]["type"] == "blocked_search_or_user_bot"
    assert r3["evidence"][0]["blocked_search_or_user"] == ["PerplexityBot"]


def test_unnamed_search_bots_do_not_fail_completeness():
    # Training-only opt-out with no search bot named: search bots are allowed by
    # default, so R3 passes (citability-dev #335). Missing names are informational.
    txt = "User-agent: GPTBot\nUser-agent: ClaudeBot\nUser-agent: Google-Extended\nDisallow: /\n"
    _, groups = rar.check_ai_rules_present(txt)
    r3 = rar.check_rule_completeness(groups)
    assert r3["passed"] is True
    ev = r3["evidence"][0]
    assert set(ev["missing_search_bots"]) == {"OAI-SearchBot", "Claude-SearchBot", "PerplexityBot"}
    assert ev["missing_is_informational"] is True
    assert ev["training_opt_outs"] == ["ClaudeBot", "GPTBot", "Google-Extended"]


WILDCARD_ALLOWED = """
User-agent: *
Allow: /

User-agent: GPTBot
User-agent: OAI-SearchBot
User-agent: PerplexityBot
Allow: /
"""


def test_wildcard_allowed_search_bot_passes():
    # Claude-SearchBot is not named but the wildcard group allows it: PASS.
    # This is the citability.dev / karinkrisdiva.com shape that flipped to
    # PARTIAL in the first #18 audit.
    r2, groups = rar.check_ai_rules_present(WILDCARD_ALLOWED)
    assert r2["passed"] is True
    r3 = rar.check_rule_completeness(groups)
    assert r3["passed"] is True
    ev = r3["evidence"][0]
    assert ev["search_bot_status"]["Claude-SearchBot"] == "allowed_by_default"
    assert ev["blocked_search_or_user"] == []
    assert "Claude-SearchBot" in ev["missing_search_bots"]


def test_wildcard_allowed_section_verdict_complete(monkeypatch):
    monkeypatch.setattr(rar, "_fetch_robots_txt", lambda root: (WILDCARD_ALLOWED, None, 200))
    out = rar.run_section_robots_ai_rules("https://example.com")
    assert out["section_verdict"] == "AI-RULES-COMPLETE"
    ids = [r["id"] for r in out["recommendations"]]
    assert "rec-name-search-bots" in ids
    assert "rec-unblock-search-bots" not in ids


def test_explicit_user_fetch_block_fails():
    txt = WILDCARD_ALLOWED + "\nUser-agent: ChatGPT-User\nDisallow: /\n"
    _, groups = rar.check_ai_rules_present(txt)
    r3 = rar.check_rule_completeness(groups)
    assert r3["passed"] is False
    assert r3["evidence"][0]["blocked_search_or_user"] == ["ChatGPT-User"]


def test_wildcard_only_block_is_reported_not_attributed():
    # As in #335, a wildcard group is not an AI-specific rule: a search bot
    # blocked only by "User-agent: *" is recorded but does not fail R3.
    txt = "User-agent: *\nDisallow: /\n\nUser-agent: GPTBot\nDisallow: /\n"
    _, groups = rar.check_ai_rules_present(txt)
    r3 = rar.check_rule_completeness(groups)
    assert r3["passed"] is True
    assert "OAI-SearchBot" in r3["evidence"][0]["blocked_by_wildcard_only"]


# ------------------------------------------------------------ 10: INP label

def test_tbt_labelled_as_lab_proxy():
    assert "lab proxy for INP" in report_generator._METRIC_LABELS["tbt_ms"]
    src = (SCRIPTS / "seo_foundation.py").read_text()
    assert "Field INP is not measured" in src
