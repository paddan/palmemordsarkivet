"""Tester för omaskningens verktygsscheman och in-process-körning."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

import mcp_server
import pytest

from unmasking import tools

UTREDNING = Path(__file__).resolve().parents[1] / "src" / "Utredning.py"


def test_openai_tools_match_mcp_server_and_utredning_subset():
    tree = ast.parse(UTREDNING.read_text(encoding="utf-8"))
    scheman = next(
        node.value for node in tree.body
        if isinstance(node, ast.AnnAssign)
        and getattr(node.target, "id", "") == "OPENAI_TOOLS"
    )
    utredning = {post["function"]["name"]: post for post in ast.literal_eval(scheman)}
    assert [utredning[name] for name in tools.TOOL_NAMES] == tools.OPENAI_TOOLS

    mcp_tools = {
        t.name: t.inputSchema for t in asyncio.run(mcp_server.mcp.list_tools())
    }
    assert set(tools.TOOL_NAMES) <= set(mcp_tools)
    by_name = {post["function"]["name"]: post["function"] for post in tools.OPENAI_TOOLS}
    for name in tools.TOOL_NAMES:
        assert by_name[name]["parameters"]["properties"].keys() == mcp_tools[name][
            "properties"
        ].keys()
        assert by_name[name]["parameters"].get("required", []) == mcp_tools[name].get(
            "required", []
        )


def test_active_tools_hides_web_search_when_disabled():
    assert [t["function"]["name"] for t in tools.active_tools(False)] == [
        "search_archive", "get_page",
    ]
    assert [t["function"]["name"] for t in tools.active_tools(True)] == [
        "search_archive", "get_page", "web_search",
    ]


def test_run_tool_search_get_page_web_budget_and_unknown(monkeypatch):
    calls: list[tuple] = []

    def fake_search(query, **kwargs):
        calls.append(("search", query, kwargs))
        return "Sökträffar"

    def fake_page(source, page):
        calls.append(("page", source, page))
        return "Sidtext"

    def fake_web(query, max_results=mcp_server.MAX_RESULTS_DEFAULT):
        calls.append(("web", query, max_results))
        return "[webbkälla: example.se, Titel](https://example.se/a)\nUtdrag", 0.02

    monkeypatch.setattr(mcp_server, "search_with_settings", fake_search)
    monkeypatch.setattr(mcp_server, "get_page", fake_page)
    monkeypatch.setattr(mcp_server, "search_web", fake_web)

    text, cost = tools.run_tool(
        "search_archive", {"query": "klubben", "rerank": False},
        web_search=False,
    )
    assert (text, cost) == ("Sökträffar", None)
    assert calls[-1] == (
        "search", "klubben",
        {"hybrid": True, "reranker": "none", "top_k": 50, "top_n": 6},
    )
    text, cost = tools.run_tool(
        "search_archive", {"query": "klubben"},
        web_search=False,
    )
    assert (text, cost) == ("Sökträffar", None)
    assert calls[-1][2]["reranker"] == "bge"

    assert tools.run_tool("get_page", {"source": "a.txt", "page": 2},
                          web_search=False) == ("Sidtext", None)

    urls: set[str] = set()
    text, cost = tools.run_tool("web_search", {"query": "ordförande", "max_results": 3},
                                web_search=True, urls=urls)
    assert text.startswith("[webbkälla:")
    assert cost == 0.02
    assert urls == {"https://example.se/a"}
    assert calls[-1] == ("web", "ordförande", 3)

    before = len(calls)
    text, cost = tools.run_tool("web_search", {"query": "x"}, web_search=False)
    assert "avstängd" in text
    assert cost is None
    assert len(calls) == before

    text, cost = tools.run_tool("okänt", {}, web_search=False)
    assert "Okänt verktyg" in text
    assert cost is None

    def boom(*args, **kwargs):
        raise RuntimeError("index saknas")

    monkeypatch.setattr(mcp_server, "get_page", boom)
    text, _ = tools.run_tool("get_page", {"source": "a.txt", "page": 1},
                             web_search=False)
    assert "Verktygsfel" in text


def test_web_urls_from_text_extracts_markdown_links_only():
    text = (
        "Webbsökning: 'x' → 2 träffar.\n"
        "[webbkälla: example.se, Titel](https://example.se/a)\nUtdrag\n"
        "[webbkälla: annan.se, Två](https://annan.se/b?x=1) mer text\n"
        "bara en naken url https://naken.se/c ska inte räknas\n"
        "samma igen [webbkälla: example.se, Titel](https://example.se/a)"
    )
    assert tools.web_urls_from_text(text) == {
        "https://example.se/a", "https://annan.se/b?x=1",
    }
    assert tools.web_urls_from_text("inget här") == set()


def test_ensure_search_backend_raises_clear_error_when_table_missing(tmp_path):
    with pytest.raises(RuntimeError, match="chunks"):
        tools.ensure_search_backend(tmp_path / "tom")