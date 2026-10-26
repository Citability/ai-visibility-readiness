"""visibility_auto scorer, offline. Fixtures are real answers from the
2026-10-26 runs on fowned.live, ottoandsonsco.com and thrulead.com, where the
old scorer marked 100% of Claude and Gemini answers "visible": it counted the
brand the question itself contained, used --topics as concepts and products
(so every topic question matched itself), and never checked accuracy (Gemini
calling fowned.live a scam site scored KNOWN).
"""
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
    import json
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
