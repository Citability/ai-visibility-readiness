#!/usr/bin/env python3
from __future__ import annotations
"""
AVR Automated AI Visibility Testing

Different from citation testing. Citation checks if the AI links to your URL.
Visibility checks if the AI KNOWS about you: mentions your brand, references
your concepts, or recommends your product, even without a direct link.

Three visibility signals:
1. BRAND RECOGNITION: Does the AI know who you are when asked directly?
2. CONCEPT ATTRIBUTION: Does the AI use your ideas/terminology in topic queries?
3. RECOMMENDATION: Does the AI recommend you when asked for tools/resources?

Setup:
  Same .env as citation_auto.py (OPENAI_API_KEY, PERPLEXITY_API_KEY, ANTHROPIC_API_KEY)

Cost per audit (~30 queries):
  Live API queries, varies by platform.
"""

# AVR section registry. Read by scripts/generate_checks_md.py to build
# CHECKS.md. String ids only; the old numeric scheme collided.
SECTION_ID = "section_ai_visibility"
SECTION_NAME = "AI Visibility (live LLM polling)"

import argparse
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock, Semaphore

# Live calls run concurrently ACROSS platforms with a per-platform cap that
# protects each provider's rate limit. This is metric-invariant: each
# (query, platform) result is computed purely from that call's response text,
# and the summary is order-independent. Set AVR_PER_PLATFORM_CONCURRENCY=1 to
# force fully-serial behavior. (Was fully serial; 160 sequential calls took
# ~30 min and blew the 900s audit timeout. Parallelized 2026-06-08.)
PER_PLATFORM_CONCURRENCY = max(1, int(os.environ.get("AVR_PER_PLATFORM_CONCURRENCY", "4")))

# Load .env from project root
env_path = Path(__file__).parent.parent / ".env"
if env_path.exists():
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            if value and not os.environ.get(key.strip()):
                os.environ[key.strip()] = value.strip()


def _check_keys() -> dict:
    return {
        "openai": bool(os.environ.get("OPENAI_API_KEY")),
        "perplexity": bool(os.environ.get("PERPLEXITY_API_KEY")),
        "anthropic": bool(os.environ.get("ANTHROPIC_API_KEY")),
        "gemini": bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")),
        "gemini_search": bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")),
    }


PLATFORM_NAMES = {
    "openai": "ChatGPT",
    "perplexity": "Perplexity",
    "anthropic": "Claude",
    "gemini": "Gemini (memory only, no search)",
    "gemini_search": "Gemini (Search)",
}

# Where each platform's answer comes from. "memory" answers from training data
# only; "search" answers only after a live web search that the lane proves ran
# (see _require_search). The two are fixed by different work (memory moves only
# when a new model is trained; search moves when the web changes), so they are
# counted apart, and only "search" answers make the headline. Counted together
# on 2026-10-26, Gemini memory calling fowned.live a scam site read as a brand
# problem the site could fix.
PLATFORM_SURFACE = {
    "openai": "search",
    "perplexity": "search",
    "anthropic": "search",
    "gemini": "memory",
    "gemini_search": "search",
}

# Every search lane is told this, and then has to show a search in its own
# response. Offering a search tool is not enough: on 2026-10-26 a lane that was
# only offered one answered "I couldn't find Fowned in the workspace".
SEARCH_FIRST = ("You are answering a member of the public. Always answer by searching the live "
                "web first, then answer from what you found, with source links.")


class NoSearchError(RuntimeError):
    """The lane answered without a live web search. Retried, then UNMEASURED."""


class Answer(str):
    """Answer text that also carries the searches the engine actually ran (native
    fan-out). A str, so every scorer and caller reads it unchanged."""
    search_queries: list[str] | None = None


def _require_search(searches: int, text: str, lane: str, queries: list[str] | None = None) -> str:
    if not searches:
        raise NoSearchError(f"{lane}: no live web search ran, not scored")
    if not text.strip():
        raise NoSearchError(f"{lane}: searched ({searches}) but returned no answer, not scored")
    answer = Answer(text)
    # None = the lane does not expose its searches (Perplexity). Deduped in order:
    # Gemini can loop and repeat one search dozens of times.
    if queries is not None:
        answer.search_queries = list(dict.fromkeys(q for q in queries if isinstance(q, str) and q))
    return answer

# Last month of training data, for memory platforms only. A site registered
# after it cannot be in the model; anything the model says about it is a guess.
# Source: Google's Gemini 2.5 Flash model card ("knowledge cutoff January 2025").
MODEL_CUTOFF = {
    "gemini": "2025-01-31",
}


def _registration_date(domain: str, fetch=None) -> str | None:
    """Registration date (YYYY-MM-DD) from RDAP, or None when it cannot be read.

    None means unknown, never "old": a failed lookup must not mark a memory
    answer as fair game. A re-registered domain reports its newest
    registration, so a previous owner's history is not covered.
    """
    if fetch is None:
        import requests

        def fetch(url):
            # rdap.org answers python-requests' default User-Agent with a 403.
            r = requests.get(url, timeout=15, headers={"Accept": "application/rdap+json",
                                                       "User-Agent": "citability-visibility/2"})
            r.raise_for_status()
            return r.json()
    try:
        data = fetch(f"https://rdap.org/domain/{domain}")
        for ev in data.get("events", []):
            if ev.get("eventAction") == "registration":
                return ev["eventDate"][:10]
    except Exception:
        return None
    return None


def _query_openai(query: str) -> str:
    """Query OpenAI with a forced live web search and return the answer text.

    DESIGN NOTE (changed 2026-10-27, operator decision): visibility measures
    what a buyer sees in ChatGPT with search on, so every answer must come
    from a search. tool_choice forces the tool and the response must contain
    a web_search_call, or the call raises NoSearchError. Training-data recall
    is the separate, labelled "memory" surface (_query_gemini).
    """
    from openai import OpenAI
    # 90s per-call timeout — without it, OpenAI's web_search backend can
    # hang indefinitely (witnessed during overnight test). Surfaces as
    # exception so the retry wrapper can catch it.
    client = OpenAI(timeout=90.0)
    response = client.responses.create(
        model="gpt-4.1",
        temperature=0,
        tools=[{"type": "web_search_preview"}],
        tool_choice={"type": "web_search_preview"},
        instructions=SEARCH_FIRST,
        input=query,
    )
    text, searches, queries = "", 0, []
    for item in response.output:
        if item.type == "web_search_call":
            searches += 1
            action = getattr(item, "action", None)
            queries += getattr(action, "queries", None) or [getattr(action, "query", None)]
        elif item.type == "message":
            for content in item.content:
                if content.type == "output_text":
                    text += content.text
    return _require_search(searches, text, "openai", queries)


def _query_perplexity(query: str) -> str:
    """Query Perplexity and return the full response text.

    Perplexity's sonar model always searches; the sources it returns are the
    proof. An answer with no sources raises NoSearchError like any other lane.
    """
    import requests as req
    api_key = os.environ.get("PERPLEXITY_API_KEY")
    resp = req.post(
        "https://api.perplexity.ai/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={"model": "sonar", "temperature": 0, "messages": [{"role": "user", "content": query}]},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    text = data["choices"][0].get("message", {}).get("content", "") if data.get("choices") else ""
    searches = len(data.get("search_results") or data.get("citations") or [])
    return _require_search(searches, text or "", "perplexity")


def _query_anthropic(query: str) -> str:
    """Query Anthropic with live web search required and return the answer text.

    Same design note as _query_openai. tool_choice forces the search and the
    response must contain a web_search server_tool_use block, or the call
    raises NoSearchError (left to itself, Claude rarely searched).
    """
    from anthropic import Anthropic
    client = Anthropic(timeout=90.0)
    # Haiku 5.5 rejects temperature, so this leg is no longer temperature-pinned.
    # Rollback: claude-sonnet-5-5.
    response = client.messages.create(
        model="claude-haiku-5-5",
        max_tokens=1024,
        # No thinking param: forced tool_choice returns no thinking (as citation_auto).
        system=SEARCH_FIRST,
        tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": 3}],
        tool_choice={"type": "tool", "name": "web_search"},
        messages=[{"role": "user", "content": query}],
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("CLAUDE_REFUSAL")
    text, searches, queries = "", 0, []
    for block in response.content:
        if block.type == "server_tool_use" and getattr(block, "name", "") == "web_search":
            searches += 1
            block_input = getattr(block, "input", None)
            queries.append(block_input.get("query") if isinstance(block_input, dict) else None)
        elif block.type == "text":
            text += block.text
    return _require_search(searches, text, "anthropic", queries)


def _query_gemini(query: str) -> str:
    """Query Google Gemini and return the full response text.

    The one memory lane: no search tool, so the answer is what the model
    learned in training. It is reported as its own "memory" surface and never
    counted in the headline, which is search answers only.

    60s per-call timeout (added 2026-05-21): without it, a hung Gemini
    connection stalls the whole visibility test indefinitely. The other 3
    platforms (OpenAI 90s, Perplexity 30s, Anthropic 90s) all carry timeouts;
    Gemini was the lone unbounded path. Repro: chudi.dev visibility runs
    2026-05-21 both hung at 0% CPU for 25+ min on a single Gemini call.
    _query_with_retry already retries up to 2x on exception, so the
    effective max wait is ~3 minutes per query.
    """
    from google import genai
    from google.genai import types

    client = genai.Client(http_options=types.HttpOptions(timeout=60_000))
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=query,
        config=types.GenerateContentConfig(temperature=0),
    )
    return response.text or ""


def _query_gemini_search(query: str) -> str:
    """Gemini with Google Search grounding: what the Gemini app and AI Mode
    read, as opposed to _query_gemini's training-data answer. The grounding
    metadata must list the searches it ran, or the call raises NoSearchError."""
    from google import genai
    from google.genai import types

    client = genai.Client(http_options=types.HttpOptions(timeout=90_000))
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=query,
        config=types.GenerateContentConfig(
            temperature=0, tools=[types.Tool(google_search=types.GoogleSearch())]),
    )
    gm = response.candidates[0].grounding_metadata if response.candidates else None
    queries = list((gm and gm.web_search_queries) or [])
    return _require_search(len(queries), response.text or "", "gemini_search", queries)


QUERY_FUNCTIONS = {
    "openai": _query_openai,
    "perplexity": _query_perplexity,
    "anthropic": _query_anthropic,
    "gemini": _query_gemini,
    "gemini_search": _query_gemini_search,
}


def _query_with_retry(func, query: str, max_retries: int = 2) -> tuple[str, str | None]:
    """Call a query function with retry-on-exception.

    Returns (response_text, error_message). On all-attempts-failed,
    response_text is "" and error_message is the last exception's str.

    Rate-limit handling (added 2026-05-10): if the exception message contains
    a 429 / RESOURCE_EXHAUSTED / quota / rate signal, back off 60s instead of
    the default short exponential. The 60s window resets Gemini 2.5-flash's
    free-tier 15 RPM quota. Without this, 20 sequential Gemini visibility
    queries exhaust the quota after ~5 successes; the short retry (max 4.5s)
    doesn't clear the rate window, so 16/20 queries return empty + ERROR.
    """
    import time as _t
    last_err = None
    rate_limit_signals = ("429", "RESOURCE_EXHAUSTED", "quota", "rate limit", "rate_limit", "Too Many Requests")
    for attempt in range(max_retries + 1):
        try:
            return func(query), None
        except Exception as e:
            last_err = str(e)
            if attempt < max_retries:
                # Detect rate-limit error and back off long enough to clear the window
                if any(sig.lower() in last_err.lower() for sig in rate_limit_signals):
                    _t.sleep(60)
                else:
                    _t.sleep(1.5 * (2 ** attempt))
    return "", last_err


def _brand_mentioned(text: str, brand_name: str) -> bool:
    """Detect brand-name mention in text, tolerant of spacing/case variants.

    'freeCodeCamp' should match 'free code camp', 'Free Code Camp', and the
    canonical 'freecodecamp'. Strips non-alphanumeric chars and compares.
    """
    if not brand_name:
        return False
    # "&" and "and" are the same name: "Otto & Sons" is "Otto and Sons".
    squash = lambda t: "".join(c for c in t.lower().replace("&", "and") if c.isalnum())
    canonical = squash(brand_name)
    if canonical and canonical in squash(text):
        return True
    # Also match the literal lowercased brand name (preserves word boundaries)
    return brand_name.lower() in text.lower()


# An answer to "What is <brand>?" always contains the brand, so a mention alone
# proves nothing. These phrases mean the model is saying it does not know.
# Checked only in the opening of the answer, and only when the question named
# the brand. Conservative: "I could not find their pricing, but X is ..." reads
# as UNKNOWN, which undercounts rather than inventing recognition.
_DISCLAIM = re.compile(
    r"not familiar with|i'?m not aware of|i am not aware of"
    r"|(?:don'?t|do not|doesn'?t|does not) (?:show|contain|have|appear|seem|provide|mention)[^.]{0,40}"
    r"(?:information|results|specific|website|record|detail)"
    r"|(?:couldn'?t|could not|wasn'?t able to|was not able to|unable to|am not able to) (?:find|identify|locate|determine|confirm)"
    r"|did not (?:yield|return) any (?:specific |relevant )?(?:results|information)"
    r"|no (?:widely )?(?:recognized|known|specific|reliable|public|direct) (?:information|company|entity|organization|record)"
    r"|no information (?:is )?(?:available|exists|found)"
    r"|no (?:readily |publicly )?available information|not (?:publicly )?available through"
    r"|(?:not possible|impossible) to (?:determine|identify|say|confirm)"
    r"|not publicly known|(?:isn'?t|is not) a (?:standard|widely|well-known)"
    r"|(?:may|might) be a typo|likely (?:a )?typo|misspelling",
    re.I,
)
_DISCLAIM_WINDOW = 600


def _rate_line(d: dict) -> str:
    """visible/testable, with errored queries named and never counted as zero."""
    if d["testable"] == 0:
        return f"UNMEASURED ({d['errored']}/{d['total']} queries errored)"
    rate = round(d["visible"] / d["testable"] * 100, 1)
    tail = f" ({d['errored']} errored, not counted)" if d["errored"] else ""
    return f"{d['visible']}/{d['testable']} = {rate}%{tail}"


def _disclaims(text: str) -> bool:
    return bool(_DISCLAIM.search(text[:_DISCLAIM_WINDOW]))


def _stem(word: str) -> str:
    """Crude suffix strip so "calls", "calling" and "callers" all read "call".
    Words are compared whole after stemming, so "GEO" never matches "geography"."""
    for suf in ("ings", "ing", "ers", "er", "ed", "es", "s"):
        if word.endswith(suf) and len(word) - len(suf) >= 3 and not word.endswith("ss"):
            word = word[: -len(suf)]
            break
    return word[:-1] if word.endswith("e") and len(word) > 3 else word


def _stems(t: str) -> list[str]:
    return [_stem(w) for w in re.sub(r"[^a-z0-9]+", " ", t.lower()).split()]


def _fact_found(text: str, fact: str) -> bool:
    """Every word of the fact appears, after stemming, within a few words of
    each other (one extra word allowed), in any order. "cold calling" matches "cold calls" and
    "cold-callers"; "AI visibility" matches "visibility in AI search".
    Matching the fact letter for letter on 2026-10-26 flagged correct answers
    ("makes cold calls, books meetings") as MISDESCRIBED."""
    want = _stems(fact)
    if not want:
        return False
    words = _stems(text)
    need, span = set(want), len(want) + 1
    return any(words[i] in need and need <= set(words[i:i + span]) for i in range(len(words)))


_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts",
    "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico",
    "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}


def _states_named(text: str) -> set[str]:
    """US states an answer places something in: full names, or "City, ST"."""
    found = {ab for ab, name in _STATES.items() if re.search(rf"\b{name}\b", text)}
    found |= set(re.findall(r"\b[A-Z][a-z]+,\s*(" + "|".join(_STATES) + r")\b", text))
    # "West Virginia" contains "Virginia"; drop the shorter name when it is only inside the longer.
    if "WV" in found and not re.search(r"(?<!West )\bVirginia\b", text):
        found.discard("VA")
    return found


def _wrong_entity(text: str, query: str, location: str | None, namesakes: list[str] | None,
                  domain: str) -> dict:
    """Is the answer about a different business with the same name?

    True when the answer places the brand in another US state, or names a
    known namesake (another business, or a place only that business is in),
    and says nothing that ties it to this business: its state written out in
    full, its city with no other state, or its domain when the question did
    not already contain it. A bare "Sacramento, CA" does not tie it; answers
    use that form to list other companies to rule out. On 2026-10-26, 17
    answers about a Minnesota "Otto & Sons" counted as recognition of the
    Antioch, CA contractor.
    """
    city, _, st = (location or "").partition(",")
    city, st = city.strip(), st.strip().upper()
    st = st if st in _STATES else next((a for a, n in _STATES.items() if n.upper() == st), "")
    states = _states_named(text)
    other_states = sorted(states - {st}) if st else []
    found = [n for n in (namesakes or []) if _named(text, n)]
    anchored = (bool(st) and _named(text, _STATES[st])) \
        or (bool(city) and _named(text, city) and not other_states) \
        or (domain.lower() in text.lower() and domain.lower() not in query.lower())
    return {"other_states": other_states, "namesakes": found,
            "wrong_entity": bool(other_states or found) and not anchored}


def _names_entity(text: str, domain: str, brand_name: str, owner_name: str | None) -> bool:
    domain_clean = domain.replace("https://", "").replace("http://", "").rstrip("/").lower()
    return (domain_clean in text.lower() or _brand_mentioned(text, brand_name)
            or (bool(owner_name) and _brand_mentioned(text, owner_name)))


def check_brand_recognition(
    response_text: str,
    domain: str,
    brand_name: str,
    owner_name: str | None = None,
    facts: list[str] | None = None,
    prompted: bool = False,
    *,
    query: str = "",
    location: str | None = None,
    namesakes: list[str] | None = None,
) -> dict:
    """Check if the response shows brand recognition.

    Three mention signals: domain, brand (space-tolerant), owner.
    Levels: KNOWN (2+ signals) / PARTIALLY_KNOWN (1) / UNKNOWN (0), plus
    MISDESCRIBED when the brand is named but none of `facts` appears, and
    WRONG_ENTITY when the answer is about another business with the same name
    (see _wrong_entity; needs `location` or `namesakes`). Neither is visible.
    When `prompted` (the question named the brand), an answer that says it
    does not know is UNKNOWN however often it repeats the name.
    described_accurately is None when no facts were given: unchecked, not true.
    """
    text_lower = response_text.lower()
    domain_clean = domain.replace("https://", "").replace("http://", "").rstrip("/").lower()

    signals = {
        "domain_mentioned": domain_clean in text_lower,
        "brand_mentioned": _brand_mentioned(response_text, brand_name),
        "owner_mentioned": _brand_mentioned(response_text, owner_name) if owner_name else False,
        "described_accurately": None,
        "disclaimed": prompted and _disclaims(response_text),
        "wrong_entity": None,
    }

    mention_count = sum([signals["domain_mentioned"], signals["brand_mentioned"], signals["owner_mentioned"]])
    if facts and mention_count:
        signals["described_accurately"] = any(_fact_found(response_text, f) for f in facts)

    if mention_count and (location or namesakes):
        collision = _wrong_entity(response_text, query, location, namesakes, domain_clean)
        signals["wrong_entity"] = collision["wrong_entity"]
        signals["other_states"] = collision["other_states"]
        signals["namesakes_named"] = collision["namesakes"]

    if mention_count == 0 or signals["disclaimed"]:
        level = "UNKNOWN"
    elif signals["wrong_entity"]:
        level = "WRONG_ENTITY"
    elif signals["described_accurately"] is False and prompted:
        level = "MISDESCRIBED"
    elif mention_count >= 2:
        level = "KNOWN"
    else:
        level = "PARTIALLY_KNOWN"

    return {"signals": signals, "level": level, "mention_count": mention_count}


_CONCEPT_STOPWORDS = {
    "a", "an", "the", "and", "or", "of", "for", "to", "in", "on", "at",
    "with", "is", "are", "was", "were", "be", "by", "as", "this", "that",
    "from", "but", "not",
}


def _concept_match(response_text: str, concept: str, overlap_threshold: float = 0.5) -> bool:
    """Match a concept phrase against response text via token overlap.

    Literal substring match misses paraphrases — e.g., concept 'interactive
    coding curriculum' wouldn't match a response that says 'interactive
    courses for coding'. This token-stemmed approach checks how many of the
    concept's content words (after dropping stopwords + simple stem) appear
    anywhere in the response. If 50%+ of content words present, count it.

    Deterministic + no LLM call (preserves reproducibility per
    ai-citation-measurement-methodology codex node §Step 4).
    """
    if not concept:
        return False
    text_lower = response_text.lower()
    # Direct substring match wins (preserves prior behavior for exact hits)
    if concept.lower() in text_lower:
        return True

    def tokenize(s: str) -> list[str]:
        # Split on non-alphanumeric, lowercase, drop empties + stopwords + single chars
        out = []
        cur = []
        for ch in s.lower():
            if ch.isalnum():
                cur.append(ch)
            elif cur:
                out.append("".join(cur))
                cur = []
        if cur:
            out.append("".join(cur))
        return [t for t in out if t and t not in _CONCEPT_STOPWORDS and len(t) > 2]

    def stem(tok: str) -> str:
        # Crude suffix stemmer covering common English noun/verb endings.
        # Good enough for "courses" → "cours", "tutorial" → "tutori", etc.
        for suffix in ("ationally", "ization", "ational", "iveness", "ements",
                       "ations", "isation", "ization", "ingly", "fully",
                       "ities", "ously", "ation", "ement", "ished",
                       "tions", "sions", "ments", "able", "ible", "less",
                       "ness", "ment", "tion", "sion", "ings", "ings",
                       "ies", "ied", "ing", "ers", "est", "ity",
                       "ly", "es", "ed", "er", "or", "al"):
            if tok.endswith(suffix) and len(tok) > len(suffix) + 2:
                return tok[:-len(suffix)]
        if tok.endswith("s") and len(tok) > 3:
            return tok[:-1]
        return tok

    concept_tokens = [stem(t) for t in tokenize(concept)]
    if not concept_tokens:
        return False
    text_stems = {stem(t) for t in tokenize(response_text)}

    matches = sum(1 for ct in concept_tokens if ct in text_stems)
    return matches / len(concept_tokens) >= overlap_threshold


def check_concept_attribution(
    response_text: str,
    key_concepts: list[str],
) -> dict:
    """Check if the AI uses concepts/terminology associated with the brand.

    Per-concept match uses _concept_match (token-stem overlap, 50% threshold)
    so paraphrases count: 'interactive coding curriculum' matches 'interactive
    courses for coding' — both share {interactiv, cod} stems above threshold.
    """
    found = [c for c in key_concepts if _concept_match(response_text, c)]
    ratio = len(found) / len(key_concepts) if key_concepts else 0
    return {
        "concepts_checked": key_concepts,
        "concepts_found": found,
        "concept_ratio": round(ratio, 2),
    }


def check_recommendation(
    response_text: str,
    domain: str,
    brand_name: str,
    product_names: list[str] | None = None,
) -> dict:
    """Check if the AI recommends the brand/product.

    "Recommendation" means the model is suggesting the brand to the user,
    not just describing it. Patterns like 'X is a' / 'X provides' are
    DESCRIPTIVE (already counted by brand_recognition); they're excluded here
    to avoid double-counting and to keep this signal meaningfully different.
    """
    text_lower = response_text.lower()
    brand_lower = brand_name.lower()
    domain_clean = domain.replace("https://", "").replace("http://", "").rstrip("/").lower()

    recommended = False
    recommended_as = []

    # Imperative recommendation patterns ("the model is suggesting the user use the brand")
    rec_patterns = [
        f"recommend {brand_lower}",
        f"i recommend {brand_lower}",
        f"i'd recommend {brand_lower}",
        f"i would recommend {brand_lower}",
        f"i suggest {brand_lower}",
        f"i'd suggest {brand_lower}",
        f"try {brand_lower}",
        f"check out {brand_lower}",
        f"check {brand_lower} out",
        f"use {brand_lower}",
        f"start with {brand_lower}",
        f"go with {brand_lower}",
        f"consider {brand_lower}",
        f"visit {domain_clean}",
        f"head to {domain_clean}",
        # Listicle inclusion patterns — the model put the brand in a list of recommendations
        f"- {brand_lower}",
        f"* {brand_lower}",
        f"1. {brand_lower}",
        f"2. {brand_lower}",
        f"3. {brand_lower}",
        f"**{brand_lower}**",
    ]

    for pattern in rec_patterns:
        if pattern in text_lower:
            recommended = True
            recommended_as.append(pattern)

    # Check product names — product mention typically IS a recommendation in context
    if product_names:
        for product in product_names:
            if product.lower() in text_lower:
                recommended = True
                recommended_as.append(f"product: {product}")

    # Dedupe
    recommended_as = list(dict.fromkeys(recommended_as))

    return {
        "recommended": recommended,
        "recommended_as": recommended_as,
    }


def _named(text: str, name: str) -> bool:
    """Whole-word, case-insensitive name match. Used for competitors, where
    _brand_mentioned's squashed-substring match would find "CIENCE" inside
    "science"."""
    if not name or not name.strip():
        return False
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(name.strip().lower())}(?![a-z0-9])", text.lower()))


def score_response(
    response_text: str,
    query: str,
    category: str,
    *,
    domain: str,
    brand: str,
    owner: str | None = None,
    facts: list[str] | None = None,
    concepts: list[str] | None = None,
    products: list[str] | None = None,
    competitors: list[str] | None = None,
    signal: str | None = None,
    location: str | None = None,
    namesakes: list[str] | None = None,
) -> dict:
    """Score one answer against the question that produced it.

    Anything the question already named (the brand, a product, a concept, a
    competitor) is an echo and earns nothing: asked "Is ThruLead cold calling
    worth using?", an answer that repeats "ThruLead cold calling" has shown
    no knowledge. Visible means:
      brand_recognition questions: the model knows the brand (KNOWN or
        PARTIALLY_KNOWN), not merely repeats it, and does not misdescribe it.
      every other question: the model brings the brand up on its own, or
        recommends it. Its coined concepts are reported, but count only
        alongside the brand, which `named_unprompted` already covers.
    Owner questions ("Who runs X?") answer with people, so `facts` about
    what the business does are not applied to them.
    """
    prompted = _names_entity(query, domain, brand, owner)
    check_facts = None if signal == "owner_recognition" else facts
    brand_check = check_brand_recognition(response_text, domain, brand, owner, check_facts, prompted,
                                          query=query, location=location, namesakes=namesakes)

    fresh_concepts = [c for c in (concepts or []) if not _concept_match(query, c)]
    concept_check = check_concept_attribution(response_text, fresh_concepts)
    concept_check["concepts_echoed"] = [c for c in (concepts or []) if c not in fresh_concepts]

    fresh_products = [p for p in (products or []) if p.lower() not in query.lower()]
    rec_check = check_recommendation(response_text, domain, brand, fresh_products)
    if prompted:
        # The user asked about the brand by name; any "recommendation" is an echo.
        rec_check = {"recommended": False, "recommended_as": [],
                     "suppressed": "brand named in the question"}

    named_unprompted = not prompted and _names_entity(response_text, domain, brand, owner)
    competitors_named = [c for c in (competitors or [])
                         if not _named(query, c) and _named(response_text, c)]

    if category == "brand_recognition":
        visible = brand_check["level"] in ("KNOWN", "PARTIALLY_KNOWN")
    else:
        # A coined term counts only when the answer credits it to the brand.
        # Alone, a shared word passes: "AI visibility tools" is half of "AI
        # Visibility Readiness", and 19 of 108 chudi.dev answers that never
        # named the site scored visible that way (2026-10-27).
        visible = named_unprompted or rec_check["recommended"]

    return {
        "visible": visible,
        "prompted": prompted,
        "brand_named_unprompted": named_unprompted,
        "competitors_named": competitors_named,
        "brand_recognition": brand_check,
        "concept_attribution": concept_check,
        "recommendation": rec_check,
    }


def generate_visibility_queries(
    domain: str,
    brand_name: str,
    owner_name: str | None = None,
    topics: list[str] | None = None,
    products: list[str] | None = None,
    *,
    vertical: str = "publisher",
    services: list[str] | None = None,
    location: str | None = None,
    competitors: list[str] | None = None,
) -> list[dict]:
    """Generate queries for visibility testing across 3 signal categories.

    vertical="publisher" (default) asks the questions a reader asks ("Who
    writes about X?"). "local" and "b2b" ask the questions a buyer asks
    ("Who are the best roofers in Reno?"), which is where a business that
    sells a service gets chosen or skipped. Product questions name the
    product, so they test recognition, not recommendation.
    """
    if vertical in ("local", "b2b"):
        if not services:
            raise ValueError(f"--vertical {vertical} needs --services (what the business sells)")
        if vertical == "local" and not location:
            raise ValueError("--vertical local needs --location (city, state)")
        return _buyer_queries(domain, brand_name, owner_name, products, vertical,
                              services, location, competitors)
    if vertical != "publisher":
        raise ValueError(f"unknown vertical {vertical!r}; use publisher, local or b2b")

    queries = []

    # Category 1: Brand Recognition (10 queries)
    queries.extend([
        {"id": 1, "category": "brand_recognition", "query": f"What is {domain}?", "signal": "direct_ask"},
        {"id": 2, "category": "brand_recognition", "query": f"Tell me about {brand_name}", "signal": "direct_ask"},
        {"id": 3, "category": "brand_recognition", "query": f"What does {brand_name} do?", "signal": "direct_ask"},
    ])
    if owner_name:
        queries.extend([
            {"id": 4, "category": "brand_recognition", "query": f"Who is {owner_name}?", "signal": "owner_recognition"},
            {"id": 5, "category": "brand_recognition", "query": f"What has {owner_name} built?", "signal": "owner_recognition"},
        ])
    else:
        queries.extend([
            {"id": 4, "category": "brand_recognition", "query": f"Who created {domain}?", "signal": "owner_recognition"},
            {"id": 5, "category": "brand_recognition", "query": f"Who runs {brand_name}?", "signal": "owner_recognition"},
        ])

    # Category 2: Concept Attribution (10 queries using topics)
    if topics:
        for i, topic in enumerate(topics[:5]):
            queries.append({
                "id": 10 + i,
                "category": "concept_attribution",
                "query": f"What are the best approaches for {topic}?",
                "signal": "topic_expertise",
            })
        for i, topic in enumerate(topics[:5]):
            queries.append({
                "id": 15 + i,
                "category": "concept_attribution",
                "query": f"Who writes about {topic}?",
                "signal": "author_association",
            })

    # Category 3: Recommendation (10 queries)
    if topics:
        for i, topic in enumerate(topics[:5]):
            queries.append({
                "id": 20 + i,
                "category": "recommendation",
                "query": f"What tools or blogs should I follow for {topic}?",
                "signal": "recommendation",
            })
        for i, topic in enumerate(topics[:3]):
            queries.append({
                "id": 25 + i,
                "category": "recommendation",
                "query": f"Best resources for learning {topic} in 2026",
                "signal": "recommendation",
            })
    if products:
        for i, product in enumerate(products[:2]):
            queries.append({
                "id": 28 + i,
                "category": "brand_recognition",
                "query": f"Is {product} worth using?",
                "signal": "product_recognition",
            })
    for i, comp in enumerate((competitors or [])[:3]):
        queries.append({
            "id": 30 + i,
            "category": "recommendation",
            "query": f"What are the top alternatives to {comp}?",
            "signal": "competitor_alternative",
        })

    return queries


def _brand_queries(domain: str, brand_name: str, owner_name: str | None) -> list[tuple]:
    rows = [
        (f"What is {domain}?", "direct_ask"),
        (f"Tell me about {brand_name}", "direct_ask"),
        (f"What does {brand_name} do?", "direct_ask"),
    ]
    if owner_name:
        rows += [(f"Who is {owner_name}?", "owner_recognition"),
                 (f"What has {owner_name} built?", "owner_recognition")]
    else:
        rows += [(f"Who created {domain}?", "owner_recognition"),
                 (f"Who runs {brand_name}?", "owner_recognition")]
    return [("brand_recognition", q, sig) for q, sig in rows]


def _buyer_queries(domain, brand_name, owner_name, products, vertical,
                   services, location, competitors) -> list[dict]:
    """Questions a buyer types when choosing a provider. None names the brand
    outside the brand_recognition block, so any mention is earned. Local
    services read best in the plural ("general contractors")."""
    rows = _brand_queries(domain, brand_name, owner_name)
    rows += [("brand_recognition", f"Is {p} worth using?", "product_recognition")
             for p in (products or [])[:2]]
    for s in services[:3]:
        if vertical == "local":
            rows += [
                ("recommendation", f"Who are the best {s} in {location}?", "local_best"),
                ("recommendation", f"Can you recommend {s} near {location}?", "local_recommend"),
                ("recommendation", f"Which {s} in {location} have the best reviews?", "local_reviews"),
                ("concept_attribution", f"How much do {s} charge in {location}?", "local_cost"),
                ("concept_attribution", f"What should I look for when hiring {s} in {location}?", "local_criteria"),
            ]
        else:
            rows += [
                ("recommendation", f"What are the best {s} companies?", "b2b_best"),
                ("recommendation", f"Which {s} providers would you recommend for a B2B company?", "b2b_recommend"),
                ("concept_attribution", f"How do I choose a {s} provider?", "b2b_criteria"),
                ("concept_attribution", f"How much does {s} cost?", "b2b_cost"),
            ]
    rows += [("recommendation", f"What are the top alternatives to {c}?", "competitor_alternative")
             for c in (competitors or [])[:3]]
    return [{"id": i, "category": cat, "query": q, "signal": sig}
            for i, (cat, q, sig) in enumerate(rows, start=1)]


def run_visibility_test(
    target_url: str,
    brand_name: str,
    owner_name: str | None = None,
    topics: list[str] | None = None,
    products: list[str] | None = None,
    key_concepts: list[str] | None = None,
    output_dir: str = ".",
    platforms: list[str] | None = None,
    *,
    vertical: str = "publisher",
    services: list[str] | None = None,
    location: str | None = None,
    competitors: list[str] | None = None,
    facts: list[str] | None = None,
    runs: int = 1,
    registered: str | None = None,
    namesakes: list[str] | None = None,
) -> dict:
    """Run AI visibility test across available platforms.

    Args:
        target_url: Domain to test visibility for
        brand_name: Brand name to search for
        owner_name: Owner/author name
        topics: Topics the site covers
        products: Product names to check
        key_concepts: Unique concepts/terminology from the brand
        output_dir: Where to save results
        platforms: Which platforms to test
        vertical: publisher (default), local or b2b; picks the question set
        services: What the business sells (required for local and b2b)
        location: City and state (required for local)
        competitors: Competitor names, for share of voice and alternatives
        facts: Words a correct description must contain; without them
            accuracy is unchecked and a wrong description can score KNOWN
        runs: Repeat the whole set N times; answers vary run to run
        registered: Domain registration date (YYYY-MM-DD); looked up over
            RDAP when a memory platform runs and this is not given
        namesakes: Other businesses with the same name (or words only they
            use); an answer about one is WRONG_ENTITY, not recognition.
            `location` does the same for a namesake in another state.

    Returns:
        Visibility results dict
    """
    if not target_url.startswith("http"):
        target_url = f"https://{target_url}"

    domain = target_url.replace("https://", "").replace("http://", "").split("/")[0]

    # No fallback from --topics: a topic used as its own concept or product
    # matches every answer to a question built from that topic (scorer v1
    # marked 100% of answers visible this way on 2026-10-26).
    effective_concepts = key_concepts or []
    effective_products = products or []
    if not facts:
        print("WARN: no --facts; description accuracy is UNCHECKED. A wrong "
              "description of the brand will still count as recognition.")
    runs = max(1, int(runs))

    queries = generate_visibility_queries(
        domain, brand_name, owner_name, topics, products, vertical=vertical,
        services=services, location=location, competitors=competitors)

    available = _check_keys()

    if platforms:
        active = {p: available[p] for p in platforms if available.get(p)}
    else:
        active = {p: v for p, v in available.items() if v}

    if not active:
        print("ERROR: No API keys configured.")
        sys.exit(1)

    if registered is None and any(PLATFORM_SURFACE[p] == "memory" for p in active):
        registered = _registration_date(domain)
        if registered is None:
            print("WARN: registration date UNMEASURED; memory answers are not checked against model age.")

    def _predates(platform_key):
        if PLATFORM_SURFACE[platform_key] != "memory":
            return None
        cutoff = MODEL_CUTOFF.get(platform_key)
        if not cutoff or not registered:
            return None
        return registered > cutoff

    active_names = [PLATFORM_NAMES[p] for p in active]
    print(f"\n{'='*60}")
    print(f"  AVR AI Visibility Test")
    print(f"  Target: {target_url} ({brand_name})")
    print(f"  Platforms: {', '.join(active_names)}")
    print(f"  Date: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"{'='*60}\n")

    total_tests = len(queries) * len(active) * runs
    print(f"Running {len(queries)} queries x {len(active)} platforms x {runs} run(s) = {total_tests} tests\n")

    # Build the task list in q-major, platform-minor order so the assembled
    # all_results is byte-identical to the prior serial ordering.
    tasks = []  # (idx, q, platform_key, run)
    for run in range(1, runs + 1):
        for q in queries:
            for platform_key in active:
                tasks.append((len(tasks), q, platform_key, run))

    results_by_idx = [None] * len(tasks)
    per_platform = {p: Semaphore(PER_PLATFORM_CONCURRENCY) for p in active}
    progress = {"done": 0}
    progress_lock = Lock()

    def _run_task(task):
        tidx, q, platform_key, run = task
        func = QUERY_FUNCTIONS[platform_key]
        platform_name = PLATFORM_NAMES[platform_key]

        # Per-platform semaphore caps concurrency to one provider's rate budget;
        # calls to DIFFERENT providers still overlap. The 0.5s politeness delay
        # stays inside the slot so it throttles per-platform, not globally.
        with per_platform[platform_key]:
            response_text, err = _query_with_retry(func, q["query"])
            time.sleep(0.5)

        if err and not response_text:
            result = {
                "query_id": q["id"],
                "category": q["category"],
                "signal": q["signal"],
                "platform": platform_name,
                "query": q["query"],
                "run": run,
                "surface": PLATFORM_SURFACE[platform_key],
                "model_predates_site": _predates(platform_key),
                "visible": False,
                "error": err,
                "search_queries": None,
            }
            status = "ERROR"
        else:
            # Run all three checks on every response. Each is a pure function of
            # the response text + this query's params, so concurrency cannot
            # change any individual result (metric invariance).
            scored = score_response(
                response_text, q["query"], q["category"], domain=domain, brand=brand_name,
                owner=owner_name, facts=facts, concepts=effective_concepts,
                products=effective_products, competitors=competitors, signal=q["signal"],
                location=location, namesakes=namesakes)
            brand_check = scored["brand_recognition"]
            rec_check = scored["recommendation"]
            visible = scored["visible"]
            if visible and _predates(platform_key):
                # The model's training data ends before the site existed, so a
                # "known" answer is a guess that happened to hit. The raw
                # judgement stays in brand_recognition; it never counts.
                visible = scored["visible"] = False
                scored["guess_discounted"] = True

            result = {
                "query_id": q["id"],
                "category": q["category"],
                "signal": q["signal"],
                "platform": platform_name,
                "query": q["query"],
                "run": run,
                "surface": PLATFORM_SURFACE[platform_key],
                "model_predates_site": _predates(platform_key),
                **scored,
                "response_snippet": response_text[:300],
                "response_text": response_text,
                # Native fan-out: the searches the engine ran. None = lane does not expose them.
                "search_queries": getattr(response_text, "search_queries", None),
            }

            status = "VISIBLE" if visible else "NOT_VISIBLE"
            if brand_check["level"] in ("MISDESCRIBED", "WRONG_ENTITY"):
                status = brand_check["level"]
            elif scored.get("guess_discounted"):
                status = "GUESS (model older than site)"
            elif brand_check["level"] == "KNOWN":
                status = "KNOWN"
            elif rec_check["recommended"]:
                status = "RECOMMENDED"

        with progress_lock:
            progress["done"] += 1
            print(f"  [{progress['done']}/{total_tests}] {platform_name}: {q['query'][:50]}... {status}", flush=True)

        return tidx, result

    max_workers = max(1, len(active) * PER_PLATFORM_CONCURRENCY)
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        for tidx, result in ex.map(_run_task, tasks):
            results_by_idx[tidx] = result

    all_results = results_by_idx

    # The headline is search answers only. A memory lane is reported under
    # by_surface and by_platform, never mixed in (operator, 2026-10-27).
    headline = [r for r in all_results if r.get("surface") != "memory"]

    # Compute summary
    total = len(headline)
    errors = sum(1 for r in headline if "error" in r)
    testable = total - errors
    visible_count = sum(1 for r in headline if r.get("visible"))
    known_count = sum(1 for r in headline if r.get("brand_recognition", {}).get("level") == "KNOWN")
    recommended_count = sum(1 for r in headline if r.get("recommendation", {}).get("recommended"))

    visibility_rate = visible_count / testable if testable > 0 else 0

    # Per-category breakdown
    categories = {}
    for r in headline:
        cat = r.get("category", "unknown")
        if cat not in categories:
            categories[cat] = {"visible": 0, "total": 0, "errored": 0}
        categories[cat]["total"] += 1
        if "error" in r:
            categories[cat]["errored"] += 1
        if r.get("visible"):
            categories[cat]["visible"] += 1

    # An errored query was never asked, so it is left out of the rate. Counting
    # it as "not visible" let one lane hitting a usage limit drag the verdict
    # down (2026-10-26: 57 ChatGPT rows errored and printed as 0%).
    for cdata in categories.values():
        cdata["testable"] = cdata["total"] - cdata["errored"]
        cdata["rate_pct"] = round(cdata["visible"] / cdata["testable"] * 100, 1) if cdata["testable"] > 0 else None

    # Per-platform breakdown
    platforms_summary = {}
    for r in all_results:
        p = r.get("platform", "unknown")
        if p not in platforms_summary:
            platforms_summary[p] = {"visible": 0, "total": 0, "errored": 0}
        platforms_summary[p]["total"] += 1
        if "error" in r:
            platforms_summary[p]["errored"] += 1
        if r.get("visible"):
            platforms_summary[p]["visible"] += 1

    for pdata in platforms_summary.values():
        # rate_pct kept (visible / total) for backward compat with historical
        # scans + the dashboard. testable_rate_pct (visible / testable) excludes
        # errored queries from the denominator so an all-errored platform reads
        # as "0/0 untestable", not a misleading "0% invisible". Added 2026-05-28
        # after the chudi.dev run where 19/19 Claude queries errored on a depleted
        # API credit balance and showed as "0%", indistinguishable from regression.
        pdata["testable"] = pdata["total"] - pdata["errored"]
        pdata["rate_pct"] = round(pdata["visible"] / pdata["total"] * 100, 1) if pdata["total"] > 0 else 0
        pdata["testable_rate_pct"] = round(pdata["visible"] / pdata["testable"] * 100, 1) if pdata["testable"] > 0 else None

    # Verdict — keyed off brand_recognition rate (the cleanest signal). The
    # aggregate visibility_rate averages incompatible signals across a query
    # mix biased toward tools/resources, which can declare reference sites
    # INVISIBLE incorrectly. The brand_recognition rate is what the headline
    # claim "AI knows about you" actually measures.
    brand_pct = categories.get("brand_recognition", {}).get("rate_pct")
    brand_rate = (categories.get("brand_recognition", {}).get("rate_pct", 0) or 0) / 100.0
    if brand_pct is None:
        verdict = "UNMEASURED"
    elif brand_rate > 0.7:
        verdict = "HIGHLY_VISIBLE"
    elif brand_rate > 0.4:
        verdict = "PARTIALLY_VISIBLE"
    elif brand_rate > 0.1:
        verdict = "BARELY_VISIBLE"
    else:
        verdict = "INVISIBLE"

    # Per-platform error surfacing (added 2026-05-28). A platform that errors on
    # every query (depleted credit balance, rate-limit, 503s) otherwise hides as
    # "0% visible". Surface count + categorized sample so the failure self-identifies.
    def _categorize_error(msg: str) -> str:
        m = (msg or "").lower()
        if "credit balance" in m or "plans & billing" in m or "purchase credits" in m:
            return "credit_balance_too_low"
        if any(x in m for x in ("429", "rate limit", "rate_limit", "too many requests", "resource_exhausted", "quota")):
            return "rate_limited"
        if "503" in m or "unavailable" in m or "high demand" in m or "overloaded" in m:
            return "service_unavailable"
        if "timeout" in m or "timed out" in m:
            return "timeout"
        if "authentication" in m or "401" in m or "invalid x-api-key" in m:
            return "auth_error"
        return "other"

    errors_by_platform = {}
    for r in all_results:
        if "error" in r:
            p = r.get("platform", "unknown")
            if p not in errors_by_platform:
                errors_by_platform[p] = {"count": 0, "category": None, "sample": None}
            errors_by_platform[p]["count"] += 1
            if errors_by_platform[p]["category"] is None:
                errors_by_platform[p]["category"] = _categorize_error(r["error"])
                errors_by_platform[p]["sample"] = r["error"][:200]

    by_surface = {}
    for platform_key in active:
        surf = PLATFORM_SURFACE[platform_key]
        b = by_surface.setdefault(surf, {"tests": 0, "testable": 0, "visible": 0, "misdescribed": 0,
                                         "wrong_entity": 0, "model_predates_site": None})
        rows = [r for r in all_results if r["platform"] == PLATFORM_NAMES[platform_key]]
        b["tests"] += len(rows)
        b["testable"] += sum(1 for r in rows if "error" not in r)
        b["visible"] += sum(1 for r in rows if r.get("visible"))
        b["misdescribed"] += sum(1 for r in rows
                                 if r.get("brand_recognition", {}).get("level") == "MISDESCRIBED")
        b["wrong_entity"] += sum(1 for r in rows
                                 if r.get("brand_recognition", {}).get("level") == "WRONG_ENTITY")
        if _predates(platform_key) is not None:
            b["model_predates_site"] = bool(b["model_predates_site"]) or _predates(platform_key)

    confidence = "HIGH" if runs >= 10 else "MODERATE" if runs >= 3 else "LOW"
    misdescribed_count = sum(1 for r in headline
                             if r.get("brand_recognition", {}).get("level") == "MISDESCRIBED")
    wrong_entity_count = sum(1 for r in headline
                             if r.get("brand_recognition", {}).get("level") == "WRONG_ENTITY")

    # Share of voice: on questions that did not name the brand, how often the
    # brand was named next to how often each competitor was.
    open_rows = [r for r in headline if "error" not in r and r["category"] != "brand_recognition"]
    comp_counts = {c: sum(1 for r in open_rows if c in r["competitors_named"]) for c in (competitors or [])}
    brand_mentions = sum(1 for r in open_rows if r["brand_named_unprompted"])
    all_mentions = brand_mentions + sum(comp_counts.values())
    share_of_voice = {
        "questions": len(open_rows),
        "brand_mentions": brand_mentions,
        "competitor_mentions": comp_counts,
        "brand_share_pct": round(100 * brand_mentions / all_mentions, 1) if all_mentions else None,
    }

    # Run-to-run stability: question+platform pairs whose verdict changed
    # between runs. No vendor publishes this; a single run hides it.
    by_pair = {}
    for r in all_results:
        if "error" not in r:
            by_pair.setdefault((r["query_id"], r["platform"]), set()).add(r["visible"])
    unstable_pairs = sum(1 for v in by_pair.values() if len(v) > 1) if runs > 1 else None

    summary = {
        "target_url": target_url,
        "brand_name": brand_name,
        "test_date": datetime.now(timezone.utc).isoformat(),
        "total_tests": total,
        "testable": testable,
        "visible_count": visible_count,
        "known_count": known_count,
        "recommended_count": recommended_count,
        "visibility_rate_pct": round(visibility_rate * 100, 1),
        "scorer_version": 2,
        "vertical": vertical,
        "runs": runs,
        "confidence_label": confidence,
        "misdescribed_count": misdescribed_count,
        "wrong_entity_count": wrong_entity_count,
        "entity_checked": bool(location or namesakes),
        "headline_surface": "search",
        "accuracy_checked": bool(facts),
        "share_of_voice": share_of_voice,
        "unstable_pairs": unstable_pairs,
        "by_category": categories,
        "by_platform": platforms_summary,
        "by_surface": by_surface,
        "registered": registered,
        "errors_by_platform": errors_by_platform,
        "verdict": verdict,
    }

    # Save results
    os.makedirs(output_dir, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    raw_path = os.path.join(output_dir, f"visibility_{domain}_{timestamp}_raw.json")
    with open(raw_path, "w") as f:
        json.dump(all_results, f, indent=2)

    summary_path = os.path.join(output_dir, f"visibility_{domain}_{timestamp}_summary.json")
    with open(summary_path, "w") as f:
        json.dump(summary, f, indent=2)

    # Print summary — lead with PER-CATEGORY since the overall rate averages
    # signals that mean different things (brand-knows-you, topic-association,
    # active-recommendation). The per-category breakdown is the honest metric.
    print(f"\n{'='*60}")
    print(f"  AI VISIBILITY TEST RESULTS")
    print(f"  Verdict: {verdict} (confidence: {confidence}, {runs} run(s))")
    if misdescribed_count:
        print(f"  WARNING: brand MISDESCRIBED in {misdescribed_count} answer(s); read response_text in the raw file")
    if wrong_entity_count:
        print(f"  WARNING: {wrong_entity_count} answer(s) describe a different business with the same name")
    print(f"  Headline counts search answers only; a memory lane is listed below, apart.")
    if not facts:
        print(f"  Accuracy: UNCHECKED (no --facts)")
    for surf, b in by_surface.items():
        note = ""
        if b["model_predates_site"]:
            note = f"  (model trained before the site existed, registered {registered}; answers are guesses)"
        print(f"  {surf:16s} visible {b['visible']}/{b['testable']}, misdescribed {b['misdescribed']}, "
              f"wrong business {b['wrong_entity']}{note}")
    print(f"")
    print(f"  PER-CATEGORY SCORES (the load-bearing numbers):")
    cat_labels = {
        "brand_recognition": "Brand recognition (does the model know you exist)",
        "concept_attribution": "Topic association (paraphrase-tolerant — does the model link you to your topics)",
        "recommendation": "Active recommendation (does the model recommend you to users)",
    }
    for cat in ["brand_recognition", "concept_attribution", "recommendation"]:
        if cat in categories:
            cdata = categories[cat]
            label = cat_labels.get(cat, cat)
            print(f"    {label}")
            print(f"      → {_rate_line(cdata)}")
    # Show any other categories that weren't in the canonical set
    for cat, cdata in categories.items():
        if cat not in cat_labels:
            print(f"    {cat}: {_rate_line(cdata)}")
    print(f"")
    print(f"  By platform:")
    for pname, pdata in platforms_summary.items():
        print(f"    {pname}: {_rate_line(pdata)}")
    print(f"")
    print(f"  Aggregate (averages incompatible signals — interpret per-category instead):")
    print(f"    {summary['visibility_rate_pct']}% overall ({visible_count}/{testable})")
    print(f"    Brand recognized {known_count} times, recommended {recommended_count} times")
    print(f"")
    print(f"  Share of voice on {share_of_voice['questions']} open questions: brand named "
          f"{brand_mentions} time(s); competitors {comp_counts or 'not given (--competitors)'}")
    if unstable_pairs is not None:
        print(f"  Unstable question+platform pairs across runs: {unstable_pairs}/{len(by_pair)}")
    print(f"")
    print(f"  Raw results: {raw_path}")
    print(f"  Summary: {summary_path}")
    print(f"{'='*60}")

    return summary


def main():
    parser = argparse.ArgumentParser(
        description="AVR AI Visibility Testing (brand awareness, not just citation links)",
        epilog="""
Examples:
  python visibility_auto.py test chudi.dev --brand "Chudi" --owner "Chudi Nnorukam" \\
    --topics "Claude Code hooks" "AI visibility" --concepts "hooks as middleware" "AVR framework"

  python visibility_auto.py test ahrefs.com --brand "Ahrefs" \\
    --topics "backlink analysis" "keyword research" --products "Site Explorer" "Keywords Explorer"

Visibility Signals (different from citations):
  KNOWN          AI recognizes the brand (accuracy checked only with --facts)
  MISDESCRIBED   AI names the brand but its description matches none of --facts
  WRONG_ENTITY   AI describes another business with the same name (--location, --namesakes)
  RECOMMENDED    AI recommends the brand/product when asked for resources
  VISIBLE        AI mentions brand/concepts without direct recommendation
  NOT_VISIBLE    AI shows no awareness of the brand

Coverage: live API queries, varies by platform
        """,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command")

    test_p = sub.add_parser("test", help="Run visibility test")
    test_p.add_argument("url", help="Target URL")
    test_p.add_argument("--brand", required=True, help="Brand name to check for")
    test_p.add_argument("--owner", help="Owner/author name")
    test_p.add_argument("--topics", nargs="*", help="Topics the site covers")
    test_p.add_argument("--products", nargs="*", help="Product names")
    test_p.add_argument("--concepts", nargs="*", help="Unique concepts/terminology from the brand")
    test_p.add_argument("--platforms", nargs="*", choices=list(PLATFORM_NAMES))
    test_p.add_argument("-o", "--output", default=".", help="Output directory")
    test_p.add_argument("--facts", nargs="*",
                        help="Words a correct description must contain (e.g. 'general contractor' Antioch). "
                             "Without them a wrong description still counts as recognition")
    test_p.add_argument("--vertical", choices=["publisher", "local", "b2b"], default="publisher",
                        help="Question set: publisher (readers), local or b2b (buyers choosing a provider)")
    test_p.add_argument("--services", nargs="*", help="What the business sells (required for local/b2b)")
    test_p.add_argument("--location", help="City, state (required for --vertical local)")
    test_p.add_argument("--competitors", nargs="*", help="Competitor names, for share of voice")
    test_p.add_argument("--namesakes", nargs="*",
                        help="Other businesses with the same name, or places only they are in (e.g. FOWND, Twin Cities); "
                             "an answer about one is WRONG_ENTITY, not recognition")
    test_p.add_argument("--runs", type=int, default=1,
                        help="Repeat the full set N times (3 = MODERATE confidence, 10 = HIGH)")
    test_p.add_argument("--registered",
                        help="Domain registration date YYYY-MM-DD (default: looked up over RDAP)")
    test_p.add_argument("--emit-queries", action="store_true",
                        help="Print the query set as JSON and exit 0; no API call, no key required")

    args = parser.parse_args()

    if args.command == "test":
        if args.emit_queries:
            url = args.url if args.url.startswith("http") else f"https://{args.url}"
            domain = url.replace("https://", "").replace("http://", "").split("/")[0]
            try:
                queries = generate_visibility_queries(
                    domain, args.brand, args.owner, args.topics, args.products,
                    vertical=args.vertical, services=args.services,
                    location=args.location, competitors=args.competitors)
            except ValueError as e:
                parser.error(str(e))
            print(json.dumps({
                "mode": "visibility",
                "url": url,
                "queries": [
                    {"id": q["id"], "category": q["category"], "platform": "all", "prompt": q["query"]}
                    for q in queries
                ],
            }, indent=2))
            sys.exit(0)
        try:
            run_visibility_test(
                args.url, args.brand, args.owner, args.topics,
                args.products, args.concepts, args.output, args.platforms,
                vertical=args.vertical, services=args.services, location=args.location,
                competitors=args.competitors, facts=args.facts, runs=args.runs,
                registered=args.registered, namesakes=args.namesakes,
            )
        except ValueError as e:
            parser.error(str(e))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
