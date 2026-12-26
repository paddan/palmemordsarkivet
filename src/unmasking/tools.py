"""Verktygsscheman och in-process-körning för omaskningens LLM-agent."""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import web_log

TOOL_NAMES = ("search_archive", "get_page", "web_search")

# Samma tre scheman som Utredningsläget har för dessa verktyg (OpenAI-vägen har
# ingen MCP-klient); jämförs mot mcp_server och Utredning i tests.
OPENAI_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_archive",
            "description": (
                "Sök i Palmemordsarkivet och returnera relevanta textutdrag med källhänvisningar. "
                "Anropa flera gånger med olika söktermer för att täcka ett ämne från flera vinklar."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Sökfrågan på svenska"},
                    "top_k": {
                        "type": "integer",
                        "description": "Antal kandidater att hämta (5–50)",
                        "default": 50,
                    },
                    "top_n": {
                        "type": "integer",
                        "description": "Antal att behålla efter reranking (1–15)",
                        "default": 6,
                    },
                    "hybrid": {
                        "type": "boolean",
                        "description": "Kombinera vektor- och BM25-sökning",
                        "default": True,
                    },
                    "rerank": {
                        "type": "boolean",
                        "description": "Omranka med cross-encoder för bättre precision",
                        "default": True,
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_page",
            "description": (
                "Hämta råtexten från en specifik sida i ett arkivdokument. "
                "Använd för att läsa mer kontext kring en träff från search_archive."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {
                        "type": "string",
                        "description": "Filnamn från söktträff, t.ex. '281 — Titel….txt'",
                    },
                    "page": {"type": "integer", "description": "Sidnummer (1-baserat)"},
                },
                "required": ["source", "page"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Sök på nätet efter information utanför Palmemordsarkivet. Använd när "
                "materialet innehåller något du inte kan tolka ur arkivet: en förkortning "
                "eller ett begrepp du inte känner igen, ett namn eller en plats som är "
                "tvetydig eller ser OCR-skadad ut, en samtida företeelse (ett företag, ett "
                "vapenmärke, en tidningsannons, en adress) eller [MASKAD]-markeringar vars "
                "sammanhang är otydligt. Gissa aldrig i stället. Använd det också för att "
                "kontrollera sådant som går att belägga utanför arkivet — ett företag, en "
                "adress, ett vapenmärke, en tidningsannons — även när arkivet svarar. "
                "Osäkerhet är alltid ett skäl att söka: tvekar du, eller ger materialet "
                "inget entydigt svar, sök innan du svarar. Gäller frågan nuläget — vad som "
                "gäller i dag eller numera, allt efter det arkivet kan svara på i tid — "
                "sök alltid, och datera webbuppgiften. "
                "Uppgifterna kommer från internet, inte från arkivet, och ska märkas i svaret "
                "som [webbkälla: domän, titel](url)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Sökfrågan på svenska"},
                    "max_results": {
                        "type": "integer",
                        "description": "Antal webbsidor att hämta (3–10)",
                        "default": 5,
                    },
                },
                "required": ["query"],
            },
        },
    },
]

_WEB_SOURCE_RE = re.compile(r"\[webbkälla:[^\]]*\]\((https?://[^)\s]+)\)")
_log = web_log.get_logger("omaskning.tools")


def _ensure_rag_path() -> None:
    rag_dir = str(Path(__file__).resolve().parents[1] / "rag")
    if sys.path[:1] != [rag_dir]:
        sys.path.insert(0, rag_dir)


def active_tools(web_search: bool) -> list[dict[str, Any]]:
    """Verktygsscheman som modellen får se; web_search bara när den är på."""
    if web_search:
        return list(OPENAI_TOOLS)
    return [t for t in OPENAI_TOOLS if t["function"]["name"] != "web_search"]


def web_urls_from_text(text: str) -> set[str]:
    """URL:er ur webbkällraderna (markdown-länkar) i ett web_search-svar."""
    return set(_WEB_SOURCE_RE.findall(text or ""))


def run_tool(
    name: str,
    arguments: Mapping[str, object],
    *,
    web_search: bool,
    urls: set[str] | None = None,
) -> tuple[str, float | None]:
    """Kör ett verktyg in-process; returnerar ``(text till modellen, kostnad)``."""
    _ensure_rag_path()
    import mcp_server  # noqa: PLC0415

    try:
        if name == "search_archive":
            query = str(arguments.get("query") or "")
            if not query.strip():
                return "Ogiltig sökförfrågan: query saknas.", None
            result: str = mcp_server.search_with_settings(
                query,
                hybrid=bool(arguments.get("hybrid", True)),
                reranker="bge" if bool(arguments.get("rerank", True)) else "none",
                top_k=50,
                top_n=6,
            )
            return result, None
        if name == "get_page":
            source = str(arguments.get("source") or "")
            page_raw = arguments.get("page")
            if isinstance(page_raw, bool) or not isinstance(page_raw, (int, str)):
                raise ValueError("ogiltigt sidnummer")
            page = int(page_raw)
            return str(mcp_server.get_page(source, page)), None
        if name == "web_search":
            if not web_search:
                return "Webbsökning är avstängd i omaskningen.", None
            query = str(arguments.get("query") or "")
            text, cost = mcp_server.search_web(
                query, arguments.get("max_results", mcp_server.MAX_RESULTS_DEFAULT)
            )
            if urls is not None:
                urls.update(web_urls_from_text(text))
            return text, cost
        return f"Okänt verktyg: {name}", None
    except Exception as exc:  # verktygsfel ska bli text till modellen, inte döda loopen
        _log.warning("omaskningens verktyg %s misslyckades: %s", name, type(exc).__name__)
        return f"Verktygsfel ({name}): {exc}", None


def ensure_search_backend(db_dir: Path | None = None) -> None:
    """Kontrollera att LanceDB-tabellen ``chunks`` går att öppna före betalda anrop."""
    path = Path(db_dir) if db_dir is not None else Path(
        os.environ.get("DB_DIR", str(Path(__file__).resolve().parents[2]
                                       / "generated" / "lancedb"))
    )
    try:
        import lancedb  # noqa: PLC0415

        lancedb.connect(str(path)).open_table("chunks")
    except Exception as exc:
        raise RuntimeError(
            f"LanceDB-tabellen 'chunks' kunde inte öppnas i {path} ({type(exc).__name__}). "
            "Kör LanceDB-ingest innan omaskningen."
        ) from exc