"""Tester för omaskningens LLM-agent (OpenAI-väg och Claude-väg)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from unmasking import agent


class _HttpError(Exception):
    def __init__(self, status: int, message: str = "fel") -> None:
        super().__init__(message)
        self.status_code = status


def _usage(prompt: int = 10, completion: int = 5, cost: float | None = None):
    return SimpleNamespace(prompt_tokens=prompt, completion_tokens=completion, cost=cost)


def _tool_call(name: str, arguments: dict, call_id: str = "call_1"):
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=json.dumps(arguments)),
    )


def _response(content=None, tool_calls=None, finish_reason="stop", usage=None):
    return SimpleNamespace(
        choices=[SimpleNamespace(
            message=SimpleNamespace(content=content, tool_calls=tool_calls),
            finish_reason=finish_reason,
        )],
        usage=usage,
    )


def _fake_openai(monkeypatch, responses):
    requests: list[dict] = []
    queue = list(responses)

    class _Completions:
        async def create(self, **kwargs):
            requests.append(kwargs)
            item = queue.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item

    class _FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.chat = SimpleNamespace(completions=_Completions())

    monkeypatch.setattr(agent, "AsyncOpenAI", _FakeAsyncOpenAI)
    return requests


def _call(cfg: dict | None = None, **overrides):
    kwargs = dict(
        target={
            "pdf_stem": "A", "page_num": 1, "mask_index": 0, "page_hash": "h",
            "context_before": "namn ", "context_after": " datum",
        },
        page_text="namn [MASKAD] datum",
        meta={"titel": "Förhör"},
        cfg=cfg or {"kind": "openai", "model": "m", "base_url": "http://x", "prices": {}},
        web_search=False,
        web_search_profile="",
        max_web_searches=2,
        max_turns=3,
        text_dir=None,
    )
    kwargs.update(overrides)
    return asyncio.run(agent.run_agent(**kwargs))


def test_openai_agent_runs_tool_then_returns_json_and_records_usage(monkeypatch):
    calls: list[tuple] = []

    def fake_tool(name, arguments, *, web_search, urls=None):
        calls.append((name, arguments))
        return "Sökträffar", None

    monkeypatch.setattr(agent, "run_tool", fake_tool)
    requests = _fake_openai(monkeypatch, [
        _response(tool_calls=[_tool_call("search_archive", {"query": "klubben"})],
                  finish_reason="tool_calls", usage=_usage(10, 5, cost=0.25)),
        _response(content='{"forslag": []}', finish_reason="stop",
                  usage=_usage(20, 4, cost=0.50)),
    ])

    outcome = _call()

    assert outcome.text == '{"forslag": []}'
    assert calls == [("search_archive", {"query": "klubben"})]
    assert outcome.tool_calls == 1
    assert outcome.web_searches == 0
    assert outcome.web_urls == set()
    assert outcome.usage["input"] == 30
    assert outcome.usage["output"] == 9
    assert outcome.cost_usd == pytest.approx(0.75)
    names = [t["function"]["name"] for t in requests[0]["tools"]]
    assert "search_archive" in names and "get_page" in names
    assert "web_search" not in names
    tool_message = requests[1]["messages"][-1]
    assert tool_message["role"] == "tool"
    assert tool_message["content"] == "Sökträffar"


def test_openai_agent_collects_web_urls_and_hides_tool_at_budget(monkeypatch):
    def fake_tool(name, arguments, *, web_search, urls=None):
        assert web_search is True
        return "[webbkälla: example.se, Titel](https://example.se/a)\nUtdrag", 0.02

    monkeypatch.setattr(agent, "run_tool", fake_tool)
    requests = _fake_openai(monkeypatch, [
        _response(tool_calls=[_tool_call("web_search", {"query": "ordförande"})],
                  finish_reason="tool_calls", usage=_usage(10, 5)),
        _response(content='{"forslag": []}', finish_reason="stop", usage=_usage(10, 5)),
    ])

    outcome = _call(web_search=True, max_web_searches=1)

    assert outcome.web_searches == 1
    assert outcome.web_urls == {"https://example.se/a"}
    assert any(t["function"]["name"] == "web_search" for t in requests[0]["tools"])
    assert all(t["function"]["name"] != "web_search" for t in requests[1]["tools"])
    assert outcome.cost_usd == pytest.approx(0.02)


def test_openai_agent_forces_final_answer_after_max_turns(monkeypatch):
    def fake_tool(name, arguments, *, web_search, urls=None):
        return "Sökträffar", None

    monkeypatch.setattr(agent, "run_tool", fake_tool)
    requests = _fake_openai(monkeypatch, [
        _response(tool_calls=[_tool_call("search_archive", {"query": "x"})],
                  finish_reason="tool_calls", usage=_usage()),
        _response(content='{"forslag": []}', finish_reason="stop", usage=_usage()),
    ])

    outcome = _call(max_turns=1)

    assert outcome.text == '{"forslag": []}'
    assert len(requests) == 2
    assert requests[1].get("tool_choice") == "none"
    assert "tools" not in requests[1]
    assert "tursgräns" in requests[1]["messages"][-1]["content"].lower()


def test_openai_agent_retries_429_fatal_401_and_truncated(monkeypatch):
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(agent, "_sleep", fake_sleep)
    _fake_openai(monkeypatch, [
        _HttpError(429), _response(content='{"forslag": []}', finish_reason="stop",
                                   usage=_usage()),
    ])
    outcome = _call()
    assert outcome.text == '{"forslag": []}'
    assert slept == [2]

    requests = _fake_openai(monkeypatch, [_HttpError(401)])
    with pytest.raises(agent.AgentFatal):
        _call()
    assert len(requests) == 1

    _fake_openai(monkeypatch, [_response(content="halv", finish_reason="length",
                                         usage=_usage())])
    with pytest.raises(agent.AgentError):
        _call()


def _claude_message_factory():
    from claude_agent_sdk import (
        AssistantMessage,
        ResultMessage,
        TextBlock,
        ToolResultBlock,
        ToolUseBlock,
        UserMessage,
    )
    return (
        AssistantMessage, ResultMessage, TextBlock, ToolResultBlock, ToolUseBlock, UserMessage,
    )


def test_claude_agent_builds_mcp_options_and_collects_web_urls(monkeypatch):
    import mcp_server

    (
        AssistantMessage, ResultMessage, TextBlock, ToolResultBlock, ToolUseBlock, UserMessage,
    ) = _claude_message_factory()
    seen: list = []

    async def fake_query(prompt, options):
        seen.append(options)
        yield AssistantMessage(
            [ToolUseBlock(id="toolu_1", name="mcp__arkiv__web_search",
                          input={"query": "ordförande"})],
            model="m",
        )
        yield UserMessage([
            ToolResultBlock(
                tool_use_id="toolu_1",
                content="[webbkälla: example.se, Titel](https://example.se/a)\nUtdrag",
            )
        ])
        yield AssistantMessage([TextBlock('{"forslag": []}')], model="m")
        yield ResultMessage(
            subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
            num_turns=2, session_id="ses-1", stop_reason="end_turn",
            usage={"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 2},
            total_cost_usd=0.4,
        )

    monkeypatch.setattr(agent, "query", fake_query)
    outcome = _call(
        cfg={"kind": "claude", "model": "claude-x", "prices": {}},
        web_search=True, web_search_profile="Sök", max_web_searches=2, max_turns=3,
    )

    assert outcome.text == '{"forslag": []}'
    assert outcome.web_urls == {"https://example.se/a"}
    assert outcome.web_searches == 1
    assert outcome.usage["input"] == 12
    assert outcome.usage["output"] == 5
    assert outcome.cost_usd == pytest.approx(0.4)
    options = seen[0]
    assert options.allowed_tools == [
        "mcp__arkiv__search_archive", "mcp__arkiv__get_page", "mcp__arkiv__web_search",
    ]
    assert options.max_turns == 3
    env = options.mcp_servers["arkiv"]["env"]
    assert env[mcp_server.ENV_WEB_SEARCH_BUDGET] == "2"
    assert env[mcp_server.ENV_WEB_SEARCH_PROFILE] == "Sök"

    async def fake_query_no_web(prompt, options):
        seen.append(options)
        yield AssistantMessage([TextBlock('{"forslag": []}')], model="m")
        yield ResultMessage(
            subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
            num_turns=1, session_id="ses-2", stop_reason="end_turn",
        )

    seen.clear()
    monkeypatch.setattr(agent, "query", fake_query_no_web)
    _call(cfg={"kind": "claude", "model": "claude-x", "prices": {}})
    assert "mcp__arkiv__web_search" not in seen[0].allowed_tools


def test_claude_agent_max_turns_gets_final_json_without_tools(monkeypatch):
    (
        AssistantMessage, ResultMessage, TextBlock, _ToolResultBlock, _ToolUseBlock, _UserMessage,
    ) = _claude_message_factory()
    calls: list[tuple[str, object]] = []

    async def fake_query(prompt, options):
        calls.append((prompt, options))
        if options.allowed_tools:
            yield ResultMessage(
                subtype="max_turns", duration_ms=1, duration_api_ms=1, is_error=True,
                num_turns=3, session_id="ses-1", stop_reason=None,
                usage={"input_tokens": 5, "output_tokens": 1},
            )
            return
        yield AssistantMessage([TextBlock('{"forslag": []}')], model="m")
        yield ResultMessage(
            subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
            num_turns=1, session_id="ses-1", stop_reason="end_turn",
            usage={"input_tokens": 3, "output_tokens": 2}, total_cost_usd=0.1,
        )

    monkeypatch.setattr(agent, "query", fake_query)
    outcome = _call(cfg={"kind": "claude", "model": "claude-x", "prices": {}},
                    max_turns=2)

    assert outcome.text == '{"forslag": []}'
    assert len(calls) == 2
    second_options = calls[1][1]
    assert second_options.allowed_tools == []
    assert second_options.resume == "ses-1"
    assert outcome.usage["input"] == 8
    assert outcome.cost_usd == pytest.approx(0.1)

def test_openai_agent_asks_once_more_when_the_format_is_wrong(monkeypatch):
    requests = _fake_openai(monkeypatch, [
        _response(content='{"svar": "Per"}', usage=_usage(10, 5, cost=0.25)),
        _response(content='{"forslag": []}', usage=_usage(20, 4, cost=0.50)),
    ])

    outcome = _call()

    assert outcome.text == '{"forslag": []}'
    assert outcome.rejected_text == '{"svar": "Per"}'
    assert outcome.usage["input"] == 30
    assert outcome.cost_usd == pytest.approx(0.75)
    assert requests[1]["tool_choice"] == "none"
    answer, correction = requests[1]["messages"][-2:]
    assert answer == {"role": "assistant", "content": '{"svar": "Per"}'}
    assert correction["role"] == "user"
    assert "svaret saknar listan forslag" in correction["content"]


def test_openai_agent_returns_the_second_answer_even_if_it_is_wrong_too(monkeypatch):
    requests = _fake_openai(monkeypatch, [
        _response(content="", usage=_usage()), _response(content="fel igen", usage=_usage()),
    ])

    outcome = _call()

    assert (outcome.text, outcome.rejected_text) == ("fel igen", "")
    assert len(requests) == 2
    # Tomt assistentinnehåll avvisas av vissa leverantörer.
    assert requests[1]["messages"][-2]["content"]


def test_openai_agent_keeps_a_correct_answer_without_asking_again(monkeypatch):
    requests = _fake_openai(monkeypatch, [_response(content='{"forslag": []}', usage=_usage())])
    assert _call().rejected_text is None
    assert len(requests) == 1


def test_claude_agent_asks_once_more_in_the_same_session(monkeypatch):
    AssistantMessage, ResultMessage, TextBlock, *_ = _claude_message_factory()
    calls: list[tuple[str, object]] = []

    async def fake_query(prompt, options):
        calls.append((prompt, options))
        text = '{"forslag": []}' if options.resume else "Jag hittade inget."
        yield AssistantMessage([TextBlock(text)], model="m")
        yield ResultMessage(
            subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
            num_turns=1, session_id="ses-1", stop_reason="end_turn", total_cost_usd=0.1,
        )

    monkeypatch.setattr(agent, "query", fake_query)
    outcome = _call(cfg={"kind": "claude", "model": "claude-x", "prices": {}})

    assert (outcome.text, outcome.rejected_text) == ('{"forslag": []}', "Jag hittade inget.")
    assert len(calls) == 2
    prompt, options = calls[1]
    assert "svaret innehåller inget JSON-objekt" in prompt
    assert (options.resume, options.allowed_tools) == ("ses-1", [])
    assert outcome.cost_usd == pytest.approx(0.2)


def test_openai_agent_sends_the_schema_with_every_call(monkeypatch):
    monkeypatch.setattr(agent, "run_tool", lambda *a, **kw: ("Sökträffar", None))
    requests = _fake_openai(monkeypatch, [
        _response(tool_calls=[_tool_call("search_archive", {"query": "x"})],
                  finish_reason="tool_calls", usage=_usage()),
        _response(content="fel", usage=_usage()),
        _response(content='{"forslag": []}', usage=_usage()),
    ])
    _call()
    assert len(requests) == 3
    for request in requests:
        schema = request["response_format"]["json_schema"]["schema"]
        assert "forslag" in schema["required"]


def test_server_without_schema_support_is_only_asked_once(monkeypatch):
    monkeypatch.setattr(agent, "_UTAN_SCHEMA", set())
    ok = _response(content='{"forslag": []}', usage=_usage())
    requests = _fake_openai(monkeypatch, [_HttpError(400), ok, ok])
    assert _call().text == '{"forslag": []}'
    _call()
    assert ["response_format" in r for r in requests] == [True, False, False]


def test_bad_request_for_another_reason_does_not_turn_off_the_schema(monkeypatch):
    monkeypatch.setattr(agent, "_UTAN_SCHEMA", set())
    _fake_openai(monkeypatch, [_HttpError(400), _HttpError(400)])
    with pytest.raises(agent.AgentError):
        _call()
    assert not agent._UTAN_SCHEMA
