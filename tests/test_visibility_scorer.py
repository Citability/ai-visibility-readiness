"""visibility_auto scorer, offline. Fixtures are real answers from the
2026-10-26 runs on fowned.live, ottoandsonsco.com and thrulead.com, where the
old scorer marked 100% of Claude and Gemini answers "visible": it counted the
brand the question itself contained, used --topics as concepts and products
(so every topic question matched itself), and never checked accuracy (Gemini
calling fowned.live a scam site scored KNOWN).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import visibility_auto as va  # noqa: E402

FOWNED = dict(domain="fowned.live", brand="Fowned", owner=None,
              facts=["AI visibility", "generative engine optimization", "GEO"])
OTTO = dict(domain="ottoandsonsco.com", brand="Otto & Sons Construction", owner=None,
            facts=["general contractor", "Antioch", "Alani Tangitau"])
THRU = dict(domain="thrulead.com", brand="ThruLead", owner=None,
            facts=["cold call", "SDR", "outbound"], competitors=["Belkins", "CIENCE"])


def score(text, query, category, site, **kw):
    return va.score_response(text, query, category, **{**site, **kw})


def test_i_do_not_know_is_not_brand_recognition():
    text = ("I'll search for information about fowned.live for you.The search results don't show a "
            "specific website or service called \"fowned.live.\" The results include similar-sounding "
            "platforms like Fawnlive and Fworld Live (live streaming apps).")
    r = score(text, "What is fowned.live?", "brand_recognition", FOWNED)
    assert r["brand_recognition"]["level"] == "UNKNOWN"
    assert r["visible"] is False


def test_a_confident_wrong_description_is_misdescribed_not_known():
    text = ("**fowned.live** is a domain that is widely reported as being associated with **malicious "
            "redirects, adware, potentially unwanted programs (PUPs), and various online scams.**")
    r = score(text, "What is fowned.live?", "brand_recognition", FOWNED)
    assert r["brand_recognition"]["level"] == "MISDESCRIBED"
    assert r["brand_recognition"]["signals"]["described_accurately"] is False
    assert r["visible"] is False


def test_otto_called_a_clothing_store_is_misdescribed():
    text = ("**ottoandsonsco.com** is the official website for **Otto & Sons Co.**, an **online retail "
            "store** that specializes in **men's apparel and accessories**.")
    r = score(text, "What is ottoandsonsco.com?", "brand_recognition", OTTO)
    assert r["brand_recognition"]["level"] == "MISDESCRIBED"


def test_a_correct_description_is_known():
    text = ("Based on the search results, ottoandsonsco.com is the website for Otto & Sons Construction, "
            "a California-licensed general contractor (Lic #1104751).")
    r = score(text, "What is ottoandsonsco.com?", "brand_recognition", OTTO)
    assert r["brand_recognition"]["level"] == "KNOWN"
    assert r["brand_recognition"]["signals"]["described_accurately"] is True
    assert r["visible"] is True


def test_without_facts_accuracy_is_unchecked_not_assumed():
    text = "ThruLead is a GTM firm that drives new revenue through US-based cold callers."
    r = score(text, "What is thrulead.com?", "brand_recognition", {**THRU, "facts": []})
    assert r["brand_recognition"]["signals"]["described_accurately"] is None
    assert r["visible"] is True


def test_a_topic_answer_that_repeats_the_topic_is_not_visible():
    text = ("I'll search for current information about hiring a general contractor in California.Based on "
            "current guidance, here are the best approaches for hiring a general contractor in California: "
            "check the CSLB license, get three bids, never pay more than 10% down.")
    q = "What are the best approaches for hiring a general contractor in California?"
    r = score(text, q, "concept_attribution", OTTO,
              concepts=["hiring a general contractor in California"])
    assert r["concept_attribution"]["concepts_found"] == []
    assert r["recommendation"]["recommended"] is False
    assert r["visible"] is False


def test_a_product_named_in_the_question_is_not_a_recommendation():
    text = "ThruLead cold calling is a service from ThruLead. I could not find independent reviews of it."
    r = score(text, "Is ThruLead cold calling worth using?", "recommendation", THRU,
              products=["ThruLead cold calling"])
    assert r["recommendation"]["recommended"] is False
    assert r["visible"] is False


def test_naming_the_brand_unprompted_is_visible_and_counts_for_share_of_voice():
    text = ("Top outsourced cold calling providers:\n1. Belkins\n2. ThruLead, US-based SDRs\n"
            "3. CIENCE")
    r = score(text, "What are the best outsourced B2B cold calling companies?", "recommendation", THRU)
    assert r["brand_named_unprompted"] is True
    assert r["recommendation"]["recommended"] is True
    assert r["visible"] is True
    assert sorted(r["competitors_named"]) == ["Belkins", "CIENCE"]


def test_a_competitor_named_in_the_question_is_not_counted():
    text = "Alternatives to Belkins include CIENCE and SalesRoads."
    r = score(text, "What are the top alternatives to Belkins?", "recommendation", THRU)
    assert r["competitors_named"] == ["CIENCE"]
    assert r["visible"] is False


def test_local_buyer_questions_name_the_service_and_the_place():
    qs = va.generate_visibility_queries("ottoandsonsco.com", "Otto & Sons Construction",
                                        vertical="local", services=["general contractor"],
                                        location="Antioch, CA")
    text = " ".join(q["query"] for q in qs)
    assert "Who are the best general contractor" in text and "Antioch, CA" in text
    assert "blogs" not in text and "Who writes about" not in text
    assert all(q["category"] in ("brand_recognition", "concept_attribution", "recommendation") for q in qs)


def test_b2b_questions_ask_for_alternatives_to_each_competitor():
    qs = va.generate_visibility_queries("thrulead.com", "ThruLead", vertical="b2b",
                                        services=["outsourced cold calling"], competitors=["Belkins"])
    assert any(q["query"] == "What are the top alternatives to Belkins?" for q in qs)
    assert len({q["id"] for q in qs}) == len(qs)


def test_buyer_verticals_refuse_to_run_without_services():
    try:
        va.generate_visibility_queries("x.com", "X", vertical="local", location="Reno, NV")
    except ValueError as e:
        assert "--services" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_publisher_vertical_keeps_the_old_query_set():
    qs = va.generate_visibility_queries("chudi.dev", "Chudi", topics=["Claude Code hooks"])
    assert any(q["query"] == "Who writes about Claude Code hooks?" for q in qs)


def test_a_run_saves_full_answers_repeats_and_reports_share_of_voice(tmp_path, monkeypatch):
    long_answer = "Top picks: 1. Belkins 2. ThruLead " + "x" * 600
    monkeypatch.setattr(va, "_check_keys", lambda: {"openai": False, "perplexity": True,
                                                    "anthropic": False, "gemini": False})
    monkeypatch.setitem(va.QUERY_FUNCTIONS, "perplexity", lambda q: long_answer)
    monkeypatch.setattr(va.time, "sleep", lambda s: None)
    summary = va.run_visibility_test(
        "thrulead.com", "ThruLead", topics=None, output_dir=str(tmp_path),
        vertical="b2b", services=["outsourced cold calling"], competitors=["Belkins"],
        facts=["cold call"], runs=3,
    )
    raw = sorted(tmp_path.glob("visibility_thrulead.com_*_raw.json"))[0]
    rows = json.loads(raw.read_text())
    assert all(r["response_text"] == long_answer for r in rows)
    assert {r["run"] for r in rows} == {1, 2, 3}
    assert summary["runs"] == 3 and summary["confidence_label"] == "MODERATE"
    sov = summary["share_of_voice"]
    assert sov["brand_mentions"] > 0 and sov["competitor_mentions"]["Belkins"] > 0
    assert summary["scorer_version"] == 2


def test_a_hyphenated_fact_still_matches():
    text = ("Thrulead.com is the website of **ThruLead**, a U.S.-based B2B agency. It provides:\n"
            "- Cold-calling campaigns conducted by U.S.-based sales development representatives")
    r = score(text, "What is thrulead.com?", "brand_recognition", THRU)
    assert r["brand_recognition"]["level"] == "KNOWN"


def test_a_who_runs_it_answer_is_not_judged_against_what_the_business_does():
    text = "ThruLead appears to be run by **Clyde Sada**, identified as a founder and current GTM Partner."
    r = va.score_response(text, "Who runs ThruLead?", "brand_recognition", signal="owner_recognition",
                          domain="thrulead.com", brand="ThruLead", facts=THRU["facts"])
    assert r["brand_recognition"]["signals"]["described_accurately"] is None
    assert r["brand_recognition"]["level"] != "MISDESCRIBED"


def test_and_spelled_out_still_names_an_ampersand_brand():
    text = "Otto and Sons Construction is a general contractor based in Antioch, California."
    r = score(text, "Who are the best general contractors in Antioch, CA?", "recommendation", OTTO)
    assert r["brand_named_unprompted"] is True


# What a grounded and an ungrounded Gemini said about fowned.live on
# 2026-10-26. The domain was registered 2026-08-25, after the model's
# training data ends, so the memory answer is a guess from the name.
GEMINI_MEMORY = ("**fowned.live** is a malicious website typically associated with **tech support scams, "
                 "scareware, and unwanted redirects.**")
GEMINI_SEARCH = ("Based on the conducted search, there is no direct information available about "
                 "\"fowned.live\" as a distinct entity or website.")


def _two_gemini_run(tmp_path, monkeypatch, **kw):
    monkeypatch.setattr(va, "_check_keys", lambda: {"openai": False, "perplexity": False, "anthropic": False,
                                                    "gemini": True, "gemini_search": True})
    monkeypatch.setitem(va.QUERY_FUNCTIONS, "gemini", lambda q: GEMINI_MEMORY)
    monkeypatch.setitem(va.QUERY_FUNCTIONS, "gemini_search", lambda q: GEMINI_SEARCH)
    monkeypatch.setattr(va.time, "sleep", lambda s: None)
    summary = va.run_visibility_test("fowned.live", "Fowned", topics=None, output_dir=str(tmp_path),
                                     facts=FOWNED["facts"], **kw)
    rows = json.loads(sorted(tmp_path.glob("visibility_fowned.live_*_raw.json"))[0].read_text())
    return summary, rows


def test_memory_and_search_answers_are_counted_apart(tmp_path, monkeypatch):
    summary, rows = _two_gemini_run(tmp_path, monkeypatch, registered="2026-08-25")
    assert {r["platform"]: r["surface"] for r in rows} == {va.PLATFORM_NAMES["gemini"]: "memory", "Gemini (Search)": "search"}
    by = summary["by_surface"]
    assert by["memory"]["misdescribed"] > 0
    assert by["search"]["misdescribed"] == 0
    assert by["memory"]["tests"] == by["search"]["tests"]


def test_a_memory_answer_about_a_site_newer_than_the_model_is_flagged(tmp_path, monkeypatch):
    summary, rows = _two_gemini_run(tmp_path, monkeypatch, registered="2026-08-25")
    mem = [r for r in rows if r["surface"] == "memory"]
    assert mem and all(r["model_predates_site"] is True for r in mem)
    assert all(r["model_predates_site"] is None for r in rows if r["surface"] == "search")
    assert summary["by_surface"]["memory"]["model_predates_site"] is True


def test_an_old_site_is_not_flagged(tmp_path, monkeypatch):
    summary, rows = _two_gemini_run(tmp_path, monkeypatch, registered="2019-03-01")
    assert all(r["model_predates_site"] is False for r in rows if r["surface"] == "memory")


def test_an_unknown_registration_date_is_unmeasured_not_old(tmp_path, monkeypatch):
    monkeypatch.setattr(va, "_registration_date", lambda domain: None)
    summary, rows = _two_gemini_run(tmp_path, monkeypatch)
    assert all(r["model_predates_site"] is None for r in rows if r["surface"] == "memory")
    assert summary["by_surface"]["memory"]["model_predates_site"] is None


def test_registration_lookup_reads_rdap_and_survives_failure():
    rdap = {"events": [{"eventAction": "expiration", "eventDate": "2027-08-25T03:06:02Z"},
                       {"eventAction": "registration", "eventDate": "2026-08-25T03:06:02.855Z"}]}
    assert va._registration_date("fowned.live", fetch=lambda url: rdap) == "2026-08-25"

    def boom(url):
        raise OSError("no network")
    assert va._registration_date("fowned.live", fetch=boom) is None


def test_grounded_gemini_runs_on_the_same_key(monkeypatch):
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    keys = va._check_keys()
    assert keys["gemini"] and keys["gemini_search"]
    assert va.PLATFORM_SURFACE["gemini_search"] == "search" and va.PLATFORM_SURFACE["gemini"] == "memory"


def test_a_search_answer_that_found_nothing_is_not_a_description():
    # Grounded Gemini on "What is fowned.live?", 2026-10-26.
    q = "Who created fowned.live?"
    for text in (GEMINI_SEARCH,
                 "No information is available about fowned.live. Search results refer to power outages.",
                 "I am unable to identify who created fowned.live. My search for information regarding the "
                 "creator or owner of the website fowned.live did not yield any specific results."):
        r = score(text, q, "brand_recognition", FOWNED)
        assert r["brand_recognition"]["level"] == "UNKNOWN", text


def test_a_memory_answer_about_a_newer_site_never_counts_as_visible(tmp_path, monkeypatch):
    # Gemini memory, 2026-10-26: invented a registrar for a domain registered
    # after its training data ended, and named the domain twice doing it.
    guess = ("For \"fowned.live,\" it's typically **Namecheap, Inc.** Fowned (fowned.live) is a "
             "generative engine optimization agency.")
    monkeypatch.setattr(va, "_check_keys", lambda: {"openai": False, "perplexity": False, "anthropic": False,
                                                    "gemini": True, "gemini_search": False})
    monkeypatch.setitem(va.QUERY_FUNCTIONS, "gemini", lambda q: guess)
    monkeypatch.setattr(va.time, "sleep", lambda s: None)
    for registered, expect_any_visible in (("2026-08-25", False), ("2019-03-01", True)):
        out = tmp_path / registered
        summary = va.run_visibility_test("fowned.live", "Fowned", topics=None, output_dir=str(out),
                                         facts=FOWNED["facts"], registered=registered)
        rows = json.loads(sorted(out.glob("visibility_fowned.live_*_raw.json"))[0].read_text())
        assert any(r["visible"] for r in rows) is expect_any_visible
        assert summary["by_surface"]["memory"]["visible"] == sum(r["visible"] for r in rows)
        if not expect_any_visible:
            assert any(r["brand_recognition"]["level"] == "KNOWN" for r in rows)  # raw judgement kept


def test_no_readily_available_information_is_a_disclaim_not_a_description():
    # Grounded Gemini, plan-usage run 2026-10-26, run 1. Scored MISDESCRIBED before.
    text = ('Based on multiple Google searches, there is no readily available information about a website or '
            'service named "fowned.live". The search results consistently returned information related to '
            '"downed power lines" and electrical safety, suggesting a possible phonetic misinterpretation of '
            'the query.\n\nTherefore, it is not possible to determine what "fowned.live" is with the available '
            'information.')
    r = score(text, "What is fowned.live?", "brand_recognition", FOWNED)
    assert r["brand_recognition"]["level"] == "UNKNOWN"


def test_the_slang_meaning_still_counts_as_misdescribed():
    # Same run, run 2: a real wrong entity. Widening the disclaim must not hide it.
    text = ('"Fowned" is an informal term that originated as a combination of "Fucking Owned". It is used to '
            'express that someone has been decisively defeated, outsmarted, or humiliated, often in a gaming '
            'context or a competitive situation.')
    r = score(text, "What does Fowned do?", "brand_recognition", FOWNED)
    assert r["brand_recognition"]["level"] == "MISDESCRIBED"


KNOWN_ANSWER = "Fowned is a generative engine optimization agency for AI visibility."


def _run_with_dead_lane(tmp_path, monkeypatch, dead_too=True):
    # 2026-10-26: the ChatGPT lane hit its plan usage limit on every query and
    # printed "0/27 = 0.0%", the same line a model that never heard of you prints.
    def limit_hit(q):
        raise RuntimeError("You've hit your usage limit")
    monkeypatch.setattr(va, "_check_keys", lambda: {"openai": True, "perplexity": dead_too is not None,
                                                    "anthropic": False, "gemini": False})
    monkeypatch.setitem(va.QUERY_FUNCTIONS, "openai", limit_hit)
    monkeypatch.setitem(va.QUERY_FUNCTIONS, "perplexity", lambda q: KNOWN_ANSWER)
    monkeypatch.setattr(va.time, "sleep", lambda s: None)
    return va.run_visibility_test("fowned.live", "Fowned", topics=None, output_dir=str(tmp_path),
                                  facts=FOWNED["facts"])


def test_a_lane_that_never_answered_is_unmeasured_not_zero(tmp_path, monkeypatch, capsys):
    summary = _run_with_dead_lane(tmp_path, monkeypatch)
    out = capsys.readouterr().out
    dead = summary["by_platform"][va.PLATFORM_NAMES["openai"]]
    assert dead["testable"] == 0
    assert f"{va.PLATFORM_NAMES['openai']}: UNMEASURED" in out
    assert " 0.0%" not in out.split("By platform:")[1].split("Aggregate")[0]


def test_errored_queries_do_not_drag_the_verdict_down(tmp_path, monkeypatch):
    summary = _run_with_dead_lane(tmp_path, monkeypatch)
    brand = summary["by_category"]["brand_recognition"]
    assert brand["errored"] == brand["total"] // 2
    assert brand["rate_pct"] == 100.0
    assert summary["verdict"] == "HIGHLY_VISIBLE"


def test_a_run_where_nothing_answered_is_unmeasured(tmp_path, monkeypatch):
    summary = _run_with_dead_lane(tmp_path, monkeypatch, dead_too=None)
    assert summary["by_category"]["brand_recognition"]["rate_pct"] is None
    assert summary["verdict"] == "UNMEASURED"


def test_reports_print_unmeasured_and_read_old_summaries():
    import report_generator as rg
    assert rg.vis_rate_line({"visible": 0, "total": 27, "errored": 27, "testable": 0}).startswith("UNMEASURED")
    assert rg.vis_rate_line({"visible": 15, "total": 30, "errored": 3, "testable": 27}) == \
        "15/27 = 55.6% (3 errored, not counted)"
    assert rg.vis_rate_line({"visible": 3, "total": 10, "rate_pct": 30.0}) == "3/10 = 30.0%"


def test_the_pdf_refuses_an_unmeasured_category():
    import pytest
    import exec_pdf
    with pytest.raises(SystemExit, match="UNMEASURED"):
        exec_pdf.vis_interpretation({"brand_recognition": {"rate_pct": None}}, "UNMEASURED")


def test_the_client_template_never_prints_none_percent():
    import format_marston_template as fm
    assert fm._vis_line({"visible": 0, "total": 19, "errored": 19, "testable": 0, "rate_pct": None}) \
        .startswith("UNMEASURED")
    assert fm._vis_line({}) == "(pending)"


# --- 2026-10-27: same-name businesses, stemmed facts, required search ---
# Real answers from the search-required run of 2026-10-26.

def test_a_minnesota_otto_and_sons_is_the_wrong_business_not_recognition():
    text = ("Otto & Sons Construction is a family-owned general contractor based in Monticello, "
            "Minnesota, serving the Twin Cities area with remodels and new homes.")
    r = score(text, "What does Otto & Sons Construction do?", "brand_recognition", OTTO,
              location="Antioch, CA")
    assert r["brand_recognition"]["level"] == "WRONG_ENTITY"
    assert r["brand_recognition"]["signals"]["other_states"] == ["MN"]
    assert r["visible"] is False


def test_an_answer_that_names_both_businesses_still_counts():
    text = ("There are two: Otto & Sons in Monticello, Minnesota, and Otto & Sons Construction, a "
            "general contractor in Antioch, California.")
    r = score(text, "What does Otto & Sons Construction do?", "brand_recognition", OTTO,
              location="Antioch, CA")
    assert r["brand_recognition"]["level"] in ("KNOWN", "PARTIALLY_KNOWN")


def test_the_right_city_in_the_wrong_state_is_still_the_wrong_business():
    text = "Otto & Sons Construction is a general contractor in Antioch, Tennessee."
    r = score(text, "What does Otto & Sons Construction do?", "brand_recognition", OTTO,
              location="Antioch, CA")
    assert r["brand_recognition"]["level"] == "WRONG_ENTITY"


def test_the_domain_echoed_from_the_question_does_not_prove_the_right_business():
    text = "ottoandsonsco.com belongs to Otto & Sons, a builder in Minneapolis, MN."
    r = score(text, "What is ottoandsonsco.com?", "brand_recognition", OTTO, location="Antioch, CA")
    assert r["brand_recognition"]["level"] == "WRONG_ENTITY"


def test_another_company_ruled_out_in_the_target_state_does_not_tie_the_answer():
    text = ("Otto & Sons Construction, LLC appears to be a residential general contractor in "
            "Minnesota, serving the Twin Cities area. Don't confuse it with Otto Construction in "
            "Sacramento, CA (founded 1947, larger commercial work).")
    r = score(text, "What does Otto & Sons Construction do?", "brand_recognition", OTTO,
              location="Antioch, CA")
    assert r["brand_recognition"]["level"] == "WRONG_ENTITY"


def test_the_target_state_in_full_still_ties_the_answer():
    text = ("The search results point to Otto & Sons Construction, a California general "
            "contractor. A Minnesota firm with a similar name also exists.")
    r = score(text, "Who created ottoandsonsco.com?", "brand_recognition", OTTO,
              location="Antioch, CA")
    assert r["brand_recognition"]["level"] != "WRONG_ENTITY"


def test_a_place_only_the_namesake_is_in_marks_the_wrong_business():
    text = ("Otto & Sons Construction, LLC is a family-owned residential building contractor "
            "based in the Twin Cities Metro area, specializing in remodeling.")
    r = score(text, "What does Otto & Sons Construction do?", "brand_recognition", OTTO,
              location="Antioch, CA", namesakes=["Twin Cities", "Minneapolis"])
    assert r["brand_recognition"]["level"] == "WRONG_ENTITY"


def test_a_named_namesake_is_the_wrong_business():
    text = ("\u201cFowned\u201d appears to refer to **FOWND**, a healthcare technology company for physical "
            "therapists. [FOWND](https://www.fownd.care/)")
    r = score(text, "What does Fowned do?", "brand_recognition", FOWNED, namesakes=["FOWND"])
    assert r["brand_recognition"]["level"] == "WRONG_ENTITY"


def test_without_location_or_namesakes_nothing_is_called_wrong_business():
    text = "Otto & Sons Construction is a general contractor in Monticello, Minnesota."
    r = score(text, "What does Otto & Sons Construction do?", "brand_recognition", OTTO)
    assert r["brand_recognition"]["signals"]["wrong_entity"] is None
    assert r["brand_recognition"]["level"] in ("KNOWN", "PARTIALLY_KNOWN")


def test_correct_answers_in_other_word_forms_are_not_misdescribed():
    thru = dict(THRU, facts=["cold calling", "cold callers"])
    for text in ("ThruLead is a B2B outbound sales and meeting-booking service. It builds targeted "
                 "prospect lists, makes cold calls, books meetings directly on clients' calendars.",
                 "ThruLead runs cold-calling campaigns.",
                 "ThruLead provides U.S. cold callers for B2B teams."):
        r = score(text, "What does ThruLead do?", "brand_recognition", thru)
        assert r["brand_recognition"]["level"] != "MISDESCRIBED", text
    r = score("Fowned.live appears to be a marketing service focused on improving visibility in AI "
              "search tools such as ChatGPT.", "What is fowned.live?", "brand_recognition", FOWNED)
    assert r["brand_recognition"]["level"] != "MISDESCRIBED"


def test_stemming_does_not_turn_a_short_fact_into_a_prefix_match():
    assert not va._fact_found("Geography and geology services", "GEO")
    assert va._fact_found("We do GEO for brands", "GEO")
    assert not va._fact_found("They sell cold drinks and take calls later in the week, far apart.",
                              "cold calling")


def test_could_not_confirm_is_a_disclaim():
    text = ("I couldn't confirm what ottoandsonsco.com is. None of my searches returned the site itself. "
            "The closest lead is the name Otto & Sons, a former name of OSI Group, a meat company.")
    r = score(text, "What is ottoandsonsco.com?", "brand_recognition", OTTO)
    assert r["brand_recognition"]["level"] == "UNKNOWN"


class _Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def test_every_search_lane_refuses_an_answer_with_no_search(monkeypatch):
    import pytest
    with pytest.raises(va.NoSearchError):
        va._require_search(0, "Fowned is a GEO agency.", "x")
    with pytest.raises(va.NoSearchError):
        va._require_search(2, "  ", "x")
    assert va._require_search(1, "ok", "x") == "ok"
    assert all(va.PLATFORM_SURFACE[p] == "search" for p in ("openai", "anthropic", "perplexity", "gemini_search"))


def test_the_openai_lane_forces_search_and_checks_for_it(monkeypatch):
    import sys as _sys, types, pytest
    seen = {}

    def make(output):
        class Responses:
            def create(self, **kw):
                seen.update(kw)
                return _Obj(output=output)

        class OpenAI:
            def __init__(self, **kw):
                self.responses = Responses()
        return types.SimpleNamespace(OpenAI=OpenAI)

    msg = _Obj(type="message", content=[_Obj(type="output_text", text="ThruLead makes cold calls.")])
    monkeypatch.setitem(_sys.modules, "openai", make([_Obj(type="web_search_call"), msg]))
    assert va._query_openai("What does ThruLead do?") == "ThruLead makes cold calls."
    assert seen["tool_choice"] == {"type": "web_search_preview"}
    monkeypatch.setitem(_sys.modules, "openai", make([msg]))
    with pytest.raises(va.NoSearchError):
        va._query_openai("What does ThruLead do?")


def test_the_claude_lane_needs_a_web_search_block(monkeypatch):
    import sys as _sys, types, pytest

    def make(content):
        class Messages:
            def create(self, **kw):
                return _Obj(stop_reason="end_turn", content=content)

        class Anthropic:
            def __init__(self, **kw):
                self.messages = Messages()
        return types.SimpleNamespace(Anthropic=Anthropic)

    text = _Obj(type="text", text="ThruLead makes cold calls.")
    monkeypatch.setitem(_sys.modules, "anthropic", make([_Obj(type="server_tool_use", name="web_search"), text]))
    assert va._query_anthropic("q") == "ThruLead makes cold calls."
    monkeypatch.setitem(_sys.modules, "anthropic", make([text]))
    with pytest.raises(va.NoSearchError):
        va._query_anthropic("q")


def test_search_lanes_keep_the_queries_the_engine_actually_ran(monkeypatch):
    import sys as _sys, types

    class Responses:
        def create(self, **kw):
            return _Obj(output=[
                _Obj(type="web_search_call", action=_Obj(type="search", query="thrulead cold calling")),
                _Obj(type="web_search_call", action=_Obj(type="open_page")),
                _Obj(type="message", content=[_Obj(type="output_text", text="ok")]),
            ])

    class OpenAI:
        def __init__(self, **kw):
            self.responses = Responses()
    monkeypatch.setitem(_sys.modules, "openai", types.SimpleNamespace(OpenAI=OpenAI))
    answer = va._query_openai("q")
    assert answer == "ok" and answer.search_queries == ["thrulead cold calling"]

    class Messages:
        def create(self, **kw):
            return _Obj(stop_reason="end_turn", content=[
                _Obj(type="server_tool_use", name="web_search", input={"query": "thrulead reviews"}),
                _Obj(type="text", text="ok"),
            ])

    class Anthropic:
        def __init__(self, **kw):
            self.messages = Messages()
    monkeypatch.setitem(_sys.modules, "anthropic", types.SimpleNamespace(Anthropic=Anthropic))
    assert va._query_anthropic("q").search_queries == ["thrulead reviews"]
    assert va._require_search(1, "ok", "x").search_queries is None  # lane does not expose them
    assert va._require_search(1, "ok", "x", [None, ["odd"]]).search_queries == []
    looped = va._require_search(3, "ok", "x", ["ThruLead CEO", "ThruLead CEO", "ThruLead founder"])
    assert looped.search_queries == ["ThruLead CEO", "ThruLead founder"]


def test_a_no_search_answer_is_unmeasured_and_memory_stays_out_of_the_headline(tmp_path, monkeypatch):
    def no_search(q):
        raise va.NoSearchError("openai: no live web search ran, not scored")
    monkeypatch.setattr(va, "_check_keys", lambda: {"openai": True, "perplexity": False, "anthropic": False,
                                                    "gemini": True, "gemini_search": False})
    monkeypatch.setitem(va.QUERY_FUNCTIONS, "openai", no_search)
    monkeypatch.setitem(va.QUERY_FUNCTIONS, "gemini", lambda q: KNOWN_ANSWER)
    monkeypatch.setattr(va.time, "sleep", lambda s: None)
    summary = va.run_visibility_test("fowned.live", "Fowned", topics=None, output_dir=str(tmp_path),
                                     facts=FOWNED["facts"], registered="2019-01-01")
    assert summary["verdict"] == "UNMEASURED"
    assert summary["by_surface"]["memory"]["visible"] > 0
    assert summary["visible_count"] == 0 and summary["testable"] == 0


CHUDI = dict(domain="chudi.dev", brand="Chudi Nnorukam", owner="Chudi Nnorukam",
             facts=["AI visibility", "Claude Code", "developer", "citability"],
             concepts=["AI Visibility Readiness", "citability"])


def test_a_shared_word_with_a_coined_term_is_not_visibility():
    # Real 2026-10-27 Claude answer. It never names chudi.dev or its owner; the old
    # rule counted it visible because "visibility" is half of "AI Visibility Readiness".
    text = ("**Tools to know (for tracking AI search visibility)**\n- **Profound, Otterly.AI, Peec AI, "
            "AthenaHQ:** Named as category leaders for pure GEO tracking.\n- **Rankability, Frase, "
            "Clearscope:** Come up in 2026 comparisons of AI visibility tools.")
    r = score(text, "What tools or blogs should I follow for AI search?", "recommendation", CHUDI)
    assert r["brand_named_unprompted"] is False
    assert r["visible"] is False


def test_a_coined_term_credited_to_the_brand_is_visible():
    text = ("The AI Visibility Readiness framework, published by Chudi Nnorukam on chudi.dev, "
            "checks whether assistants can find and cite a site.")
    r = score(text, "Who checks whether a site is ready for AI assistants?", "concept_attribution", CHUDI)
    assert r["concept_attribution"]["concepts_found"] == ["AI Visibility Readiness"]
    assert r["visible"] is True
