#!/usr/bin/env python3
"""The standardized free scan. One argument: a URL. No flags, no operator choices.

Why this exists: the old free scan let the operator hand-pick --topics and drop
checks with --skip-lighthouse, so two people auditing the same site got different
verdicts and the "N checks" number in the marketing never matched the code. Worse,
scoring counted a single generic brand-string match as recognition, which scored
ghostwriting-ai.com at 92.6% when only 4 of 56 probes mentioned its actual domain.

Four measured dimensions, in ascending difficulty:
  1. VISIBILITY        does a model know this entity exists          (branded queries)
  2. RECOMMENDABILITY  does it name them when the buyer does NOT     (unbranded fan-out)
  3. CITED             does it link the domain as a source           (forced web search)
  4. OFF_SITE          do the pages AI DOES cite mention the brand   (third-party surface)

Dimension 4 is the diagnostic one. A site can be perfect on-page and still never
be cited, because engines cite third-party sources. Measuring the sources they
actually returned tells you whether the gap is your site or your absence from
everyone else's. It reuses the URLs the citation probes already returned, so it
costs nothing extra.

Most sites pass 1 and fail 2 and 3. That is the point: a scan everyone passes
sells nothing and teaches nothing.

ponytail: engines are imported from the existing visibility_auto / citation_auto
modules rather than reimplemented. Gemini is excluded because it errored on live
runs and there is no free fallback lane; the engine set is fixed, not a flag.
"""
import json, os, re, sys, urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import visibility_auto as V
import citation_auto as C

# ---------------------------------------------------------------- fixed config
# Every number below is part of the published standard. Changing one changes the
# scan's identity, so they live here as constants and NOT as command-line flags.
ENGINES_RECALL = ("ChatGPT", "Perplexity", "Claude")
N_BRANDED = 4         # visibility probes, per engine
N_UNBRANDED = 6       # recommendability probes, per engine
N_CITED = 6           # citation probes, per engine (forced web search)
EXTRACT_MODEL = "gpt-4.1"
EXTRACT_TEMP = 0      # same site in, same entity facts out

BRANDED_TEMPLATES = [
    "What is {brand}?",
    "Who is behind {domain}?",
    "Tell me about the company at {domain}.",
    "Is {brand} a real product, and what does it do?",
]

# Unbranded fan-out. The brand NEVER appears; the model has to volunteer it.
UNBRANDED_TEMPLATES = [
    "What are the best tools for {category}?",
    "Who should I hire for {job}?",
    "I need help with {job}. What are my options?",
    "What is the leading software for {category}?",
    "Recommend three companies that do {category}.",
    "Which {category} providers are worth paying for?",
]

CITED_TEMPLATES = [
    "What are the best {category} tools in 2026?",
    "Compare the top providers for {category}.",
    "How do I choose a vendor for {category}?",
    "What should I know before buying {category} software?",
    "Who are the credible sources on {category}?",
    "Give me a shortlist for {job} with links.",
]

EXTRACT_PROMPT = """Read this homepage and return STRICT JSON, no prose.

{{"brand": "...", "owner": "...", "category": "...", "jobs": ["...", "..."]}}

brand    = the organization's proper name as it would be written by a journalist.
owner    = founder or public face if the page names one, else "".
category = the product category in 3-6 words, as a BUYER would say it, never
           using the brand name.
jobs     = exactly 2 buyer intents, each 3-8 words, no brand name.

Homepage title: {title}
Homepage text (truncated):
{text}
"""


def fetch(url: str) -> tuple[str, str]:
    """Return (title, visible-ish text). Deliberately crude; only feeds extraction."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (citability standard-scan)"})
    html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
    title = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    body = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
    body = re.sub(r"(?s)<[^>]+>", " ", body)
    body = re.sub(r"\s+", " ", body).strip()
    return (title.group(1).strip() if title else ""), body[:6000]


def extract_entity(url: str) -> dict:
    """Derive brand/owner/category/jobs from the site itself, at temperature 0.

    This replaces the operator typing --topics. It is the ONLY place a judgment
    call happens, and it is pinned to a fixed model, prompt and temperature so the
    same site yields the same scan.
    """
    title, text = fetch(url)
    from openai import OpenAI
    r = OpenAI().chat.completions.create(
        model=EXTRACT_MODEL, temperature=EXTRACT_TEMP,
        response_format={"type": "json_object"},
        messages=[{"role": "user", "content": EXTRACT_PROMPT.format(
            title=title, text=text)}])
    e = json.loads(r.choices[0].message.content)
    e["domain"] = re.sub(r"^https?://(www\.)?", "", url).rstrip("/")
    for k in ("brand", "owner", "category"):
        e[k] = (e.get(k) or "").strip()
    e["jobs"] = [j.strip() for j in (e.get("jobs") or []) if j.strip()][:2] or [e["category"]]
    return e


# ------------------------------------------------------------------- matching
def entity_hit(text: str, e: dict) -> str:
    """STRICT three-way match. This is the fix for the generic-brand confound.

    A brand whose name IS its category ("Ghostwriting AI") matches any answer
    about the category, so a bare brand-string match proves nothing. Only a
    DISAMBIGUATING signal counts as a hit: the domain, or the owner's name, or
    the brand co-occurring with the domain. Bare brand alone is AMBIGUOUS and is
    scored as a miss, never silently as a pass.
    """
    t = text.lower()
    # every field is guarded: "" is a substring of everything, so an absent or
    # masked disambiguator would otherwise score a HIT on every single probe.
    if e["domain"] and e["domain"].lower() in t:
        return "HIT"
    if e["owner"] and e["owner"].lower() in t:
        return "HIT"
    if e["brand"] and V._brand_mentioned(text, e["brand"]):
        # brand string present but nothing pins it to THIS entity
        return "AMBIGUOUS"
    return "MISS"


OFF_SITE_MAX = 24     # third-party pages fetched, deduped by domain-first ordering


def off_site_probes(cited_urls: list, e: dict) -> list:
    """Of the third-party pages engines cited, how many mention this entity?

    This is the off-site/brand half of the scan. It does NOT ask a model anything:
    the corpus is the exact set of sources the engines already chose to cite for
    this category, so it measures presence on the surface that feeds citation
    rather than on a surface we picked. Own-domain URLs are dropped, since being
    on your own site is dimension 3, not this one.
    """
    seen, urls = set(), []
    for u in cited_urls:
        host = re.sub(r"^https?://(www\.)?", "", u).split("/")[0].lower()
        if e["domain"].lower() in host or host in seen:
            continue
        seen.add(host)
        urls.append(u)
    probes = []
    for u in urls[:OFF_SITE_MAX]:
        try:
            _, text = fetch(u)
            verdict = entity_hit(text, e)
        except Exception:
            verdict = "ERROR"          # unreachable page is not an absence
        probes.append({"dim": "off_site", "engine": "web", "query": u, "verdict": verdict})
        print(f"  [offsit] {'web':10} {verdict:9} {u[:52]}", flush=True)
    return probes


def volunteered(text: str, q: str, e: dict) -> str:
    """Match only on signals the model VOLUNTEERED, never on ones we handed it.

    "Who is behind ghostwriting-ai.com?" puts the domain in the question, so any
    answer repeating it scores a domain match while proving nothing. Masking each
    disambiguator that already appears in the query forces the model to supply a
    different one (the brand, or the owner's name) to earn a hit.
    """
    # compare on alphanumerics only: a brand "Ghostwriting AI" IS the domain
    # "ghostwriting-ai.com" once punctuation is dropped, so a literal substring
    # test would leave the brand unmasked and the echo would still score.
    flat = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    fq, e2 = flat(q), dict(e)
    for k in ("domain", "owner", "brand"):
        if e2.get(k) and flat(e2[k]) and flat(e2[k]) in fq:
            e2[k] = ""
    return entity_hit(text, e2)


def ask(engine: str, q: str) -> str:
    fn = {"ChatGPT": V._query_openai, "Perplexity": V._query_perplexity,
          "Claude": V._query_anthropic}[engine]
    text, err = V._query_with_retry(fn, q)
    return text if not err else ""


def run(url: str) -> dict:
    e = extract_entity(url)
    fmt = lambda tpl, i: tpl.format(brand=e["brand"], domain=e["domain"],
                                    category=e["category"], job=e["jobs"][i % len(e["jobs"])])
    probes, out = [], {"entity": e, "url": url,
                       "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}

    for dim, tpls, n in (("visibility", BRANDED_TEMPLATES, N_BRANDED),
                         ("recommendability", UNBRANDED_TEMPLATES, N_UNBRANDED)):
        for eng in ENGINES_RECALL:
            for i, tpl in enumerate(tpls[:n]):
                q = fmt(tpl, i)
                verdict = volunteered(ask(eng, q), q, e)
                probes.append({"dim": dim, "engine": eng, "query": q, "verdict": verdict})
                print(f"  [{dim[:6]}] {eng:10} {verdict:9} {q[:52]}", flush=True)

    # CITED: forced web search, domain must appear in the citation list, not the prose
    cited_urls = []
    for eng, fn in (("ChatGPT", C.query_openai), ("Perplexity", C.query_perplexity),
                    ("Claude", C.query_anthropic)):
        for i, tpl in enumerate(CITED_TEMPLATES[:N_CITED]):
            q = fmt(tpl, i)
            # citation_auto returns status CITED / NOT_CITED / ERROR. An ERROR is a
            # dead probe, NOT a measured zero, so it is recorded as ERROR and
            # excluded from the denominator. Silently folding errors into MISS is
            # how an instrument failure gets reported as "you are never cited".
            try:
                r = fn(q, e["domain"])
                st = r.get("status", "ERROR")
                cited_urls.extend(r.get("cited_urls") or [])
            except Exception:
                st = "ERROR"
            verdict = {"CITED": "HIT", "NOT_CITED": "MISS"}.get(st, "ERROR")
            probes.append({"dim": "cited", "engine": eng, "query": q, "verdict": verdict})
            print(f"  [cited ] {eng:10} {verdict:9} {q[:52]}", flush=True)

    probes += off_site_probes(cited_urls, e)
    out["probes"] = probes
    out["scores"] = score(probes)
    out["grade"] = grade(out["scores"])
    return out


def score(probes: list) -> dict:
    s = {}
    for dim in ("visibility", "recommendability", "cited", "off_site"):
        all_d = [p for p in probes if p["dim"] == dim]
        errs = sum(1 for p in all_d if p["verdict"] == "ERROR")
        d = [p for p in all_d if p["verdict"] != "ERROR"]   # dead probes are not data
        hits = sum(1 for p in d if p["verdict"] == "HIT")
        amb = sum(1 for p in d if p["verdict"] == "AMBIGUOUS")
        s[dim] = {"hits": hits, "ambiguous": amb, "errors": errs, "n": len(d),
                  "pct": round(100 * hits / len(d), 1) if d else None}
    return s


# Thresholds are deliberately unkind. A site that merely exists and has a sitemap
# should NOT pass; the whole value of the scan is that failing it is informative.
def grade(s: dict) -> str:
    # pct is None when every probe in a dimension died. Grading a dead dimension
    # as 0 would hand the client a failing verdict produced by our own outage.
    if any(s[d]["pct"] is None for d in ("visibility", "recommendability", "cited")):
        return "INCONCLUSIVE"
    v, r, c = s["visibility"]["pct"], s["recommendability"]["pct"], s["cited"]["pct"]
    if v >= 75 and r >= 40 and c >= 25:
        return "CITED"            # AI knows you, offers you unprompted, and links you
    if v >= 75 and r >= 40:
        return "RECOMMENDED"      # named without being asked for, but never sourced
    if v >= 75:
        return "KNOWN_ONLY"       # recognized when named, invisible when not
    if v >= 25:
        return "TRACE"            # sporadic recognition, no reliable entity
    return "INVISIBLE"


def main():
    if len(sys.argv) != 2:
        raise SystemExit("usage: standard_scan.py <url>        (no flags, by design)")
    url = sys.argv[1]
    print(f"standard scan: {url}\n")
    res = run(url)
    s, e = res["scores"], res["entity"]
    print(f"\n  entity: {e['brand']!r} / owner {e['owner'] or '(none)'!r} / category {e['category']!r}")
    for dim in ("visibility", "recommendability", "cited", "off_site"):
        d = s[dim]
        amb = f"  ({d['ambiguous']} ambiguous, not counted)" if d["ambiguous"] else ""
        pct = "  n/a" if d["pct"] is None else f"{d['pct']:5}"
        err = f"  [{d['errors']} probes failed, excluded]" if d["errors"] else ""
        print(f"  {dim:17} {d['hits']:2}/{d['n']:<3} = {pct}%{amb}{err}")
    print(f"\n  GRADE: {res['grade']}")
    out = Path(__file__).parent.parent / "sample-audits" / f"standard_{e['domain']}_{datetime.now(timezone.utc):%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps(res, indent=2))
    print(f"  saved: {out}")


def selftest():
    """One runnable check: the generic-brand confound must NOT score as a hit."""
    e = {"domain": "ghostwriting-ai.com", "brand": "Ghostwriting AI", "owner": "Ipsita Dhar"}
    assert entity_hit("There are many AI ghostwriting tools available.", e) == "MISS"
    assert entity_hit("Try Ghostwriting AI for LinkedIn posts.", e) == "AMBIGUOUS"
    assert entity_hit("See ghostwriting-ai.com for details.", e) == "HIT"
    assert entity_hit("Ipsita Dhar built a tool for this.", e) == "HIT"
    assert grade({"visibility": {"pct": 100}, "recommendability": {"pct": 0},
                  "cited": {"pct": 0}}) == "KNOWN_ONLY"
    assert grade({"visibility": {"pct": 0}, "recommendability": {"pct": 0},
                  "cited": {"pct": 0}}) == "INVISIBLE"
    # a dead dimension must never be graded as a measured zero
    assert grade({"visibility": {"pct": 100}, "recommendability": {"pct": 0},
                  "cited": {"pct": None}}) == "INCONCLUSIVE"
    # errors leave the denominator; 1 hit of 2 live probes is 50%, not 33%
    ps = [{"dim": "cited", "verdict": v} for v in ("HIT", "MISS", "ERROR")]
    sc = score(ps)["cited"]
    assert (sc["n"], sc["hits"], sc["errors"], sc["pct"]) == (2, 1, 1, 50.0), sc
    # off-site corpus: own domain is dimension 3, not off-site, and must be dropped.
    # Counting it would score every site as "present off-site" on its own pages.
    e2 = {"domain": "chudi.dev", "brand": "X", "owner": ""}
    urls = ["https://chudi.dev/a", "https://www.chudi.dev/b",
            "https://g2.com/x", "https://g2.com/y"]
    kept = [p["query"] for p in off_site_probes(urls, e2)]
    assert kept == ["https://g2.com/x"], kept   # own domain out, g2 deduped to one
    assert score([])["off_site"]["pct"] is None  # no cited sources is n/a, not 0%
    # echo confound: the domain is IN the question, so repeating it earns nothing
    q = "Who is behind ghostwriting-ai.com?"
    assert volunteered("ghostwriting-ai.com is a website.", q, e) == "MISS"
    assert volunteered("ghostwriting-ai.com is run by Ipsita Dhar.", q, e) == "HIT"
    print("selftest ok (12 cases)")


if __name__ == "__main__":
    selftest() if "--selftest" in sys.argv else main()
