"""Mocked request-shape tests for the Anthropic legs after the claude-haiku-5-5 migration.

No network: a fake `anthropic` module captures messages.create kwargs.
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import citation_auto  # noqa: E402
import visibility_auto  # noqa: E402

SAMPLING = ("temperature", "top_p", "top_k")


def _fake_anthropic(monkeypatch, response):
    calls: list[dict] = []

    class _Messages:
        def create(self, **kwargs):
            calls.append(kwargs)
            return response

    class Anthropic:
        def __init__(self, *a, **k):
            self.messages = _Messages()

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=Anthropic))
    return calls


def _resp(*blocks, stop_reason="end_turn", category=None):
    details = types.SimpleNamespace(category=category) if category else None
    return types.SimpleNamespace(content=list(blocks), stop_reason=stop_reason, stop_details=details)


THINKING = types.SimpleNamespace(type="thinking", thinking="...")


def _text(t, citations=None):
    return types.SimpleNamespace(type="text", text=t, citations=citations or [])


def _assert_shape(call):
    assert call["model"] == "claude-haiku-5-5"
    for k in SAMPLING:
        assert k not in call
    assert "budget_tokens" not in str(call.get("thinking", ""))
    assert call["messages"][-1]["role"] == "user"


def test_citation_query_anthropic_shape_and_text(monkeypatch):
    cit = {"url": "https://chudi.dev/x"}
    calls = _fake_anthropic(monkeypatch, _resp(THINKING, _text("see ", [cit])))
    r = citation_auto.query_anthropic("q", "chudi.dev")
    _assert_shape(calls[0])
    assert calls[0]["tool_choice"] == {"type": "tool", "name": "web_search"}
    assert "thinking" not in calls[0]  # forced tool_choice path
    assert r["status"] == "CITED" and r["response_snippet"] == "see "


def test_citation_query_anthropic_refusal(monkeypatch):
    _fake_anthropic(monkeypatch, _resp(stop_reason="refusal", category="cyber"))
    r = citation_auto.query_anthropic("q", "chudi.dev")
    assert r["status"] == "ERROR" and r["error"] == "CLAUDE_REFUSAL: cyber"


def test_fan_out_shape_and_refusal(monkeypatch, tmp_path):
    calls = _fake_anthropic(
        monkeypatch, _resp(THINKING, _text('{"query_type": "how-to", "sub_queries": ["a", "b"]}'))
    )
    panel = citation_auto.generate_fan_out_panel("seed", "chudi.dev", n=2, output_dir=str(tmp_path))
    _assert_shape(calls[0])
    assert calls[0]["thinking"] == {"type": "disabled"}
    assert [p["query"] for p in panel] == ["a", "b"]

    _fake_anthropic(monkeypatch, _resp(stop_reason="refusal"))
    with pytest.raises(ValueError):
        citation_auto.generate_fan_out_panel("seed2", "chudi.dev", n=2, output_dir=str(tmp_path))


def test_fan_out_cache_is_keyed_by_prompt_version(monkeypatch, tmp_path):
    old = citation_auto._fan_out_cache_path(str(tmp_path), "chudi.dev", "seed")
    monkeypatch.setattr(citation_auto, "FAN_OUT_PROMPT_VERSION", "next")
    assert citation_auto._fan_out_cache_path(str(tmp_path), "chudi.dev", "seed") != old


def test_visibility_query_anthropic_shape_text_and_refusal(monkeypatch):
    search = types.SimpleNamespace(type="server_tool_use", name="web_search")
    calls = _fake_anthropic(monkeypatch, _resp(search, _text("hello")))
    assert visibility_auto._query_anthropic("q") == "hello"
    _assert_shape(calls[0])
    assert calls[0]["tool_choice"] == {"type": "tool", "name": "web_search"}
    assert "thinking" not in calls[0]  # forced tool_choice path

    _fake_anthropic(monkeypatch, _resp(stop_reason="refusal"))
    with pytest.raises(RuntimeError):
        visibility_auto._query_anthropic("q")
