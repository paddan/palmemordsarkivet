"""Enkelt webgränssnitt för palmemordsarkivet via Streamlit.

Kör med:
    .venv/bin/python scripts/web.py
"""

from __future__ import annotations

import asyncio
import html as _html
import os
import sys
import time
from pathlib import Path
from typing import Any

import lancedb
import streamlit as st
from sentence_transformers import SentenceTransformer

MCP_SERVER = Path(__file__).resolve().parent / "rag" / "mcp_server.py"

# Reranker-val i RAG-läget: etikett → läge. BGE är standard; Jev är
# experimentellt och kräver nätverk + OPENROUTER_API_KEY (se rag/ask.py).
_RERANKERS = {
    "BGE – lokal": "bge",
    "Jev – OpenRouter, experimentell": "jev",
    "Ingen": "none",
}

# Visningsnamn i rullistan. Nycklarna är mcp_server.WEB_SEARCH_PROVIDERS.
_WEB_SEARCH_LABELS: dict[str, str] = {
    "openrouter": "OpenRouter",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
}


# Startvärden för sökvalen i båda lärna. Widgetnycklarna (reranker_choice, rag_*,
# mcp_*) försvinner när sektionen avmonteras — Streamlit raderar state för
# widgets som inte ritas i körningen — så varje val speglas i "<key>_sparad" via
# on_change och läses tillbaka innan widgeten skapas. Utan speglingen hade
# reranker, top-K/top-N, facetter och fuzzy tyst återställts varje gång man
# växlade läge.
_SOKVAL_DEFAULT: dict[str, Any] = {
    # RAG-läget: en sökning per fråga.
    "reranker_choice": "BGE – lokal",
    # 50 och inte 20: mätningen i docs/jev-reranker-pilot.md visade att topp 6
    # rymde 38 av 60 belägg med 20 kandidater och 44 med 50. top_n styr vad som
    # skickas till modellen, så fler kandidater kostar inga tokens.
    "rag_top_k": 50,
    "rag_top_n": 6,
    # Jämförelsen behöver fler källor att ställa mot varandra än ett vanligt svar.
    "jmf_top_n": 8,
    "rag_facets": [],
    "rag_fuzzy_on": False,
    "rag_fuzzy_threshold": 0.70,
    # MCP-läget: samma tre rattar, men de gäller per verktygsanrop eftersom
    # modellen söker själv och kan göra flera sökningar i samma fråga. 50 och
    # inte 20 — samma mätning gav 37/60 belägg i topp 6 med 20 kandidater mot
    # 47/60 med 50 när första steget är hybridsökning (MCP:s standard).
    "mcp_reranker_choice": "BGE – lokal",
    "mcp_top_k": 50,
    "mcp_top_n": 6,
    # Webbsök är avstängt som standard: det kostar en avgift per anrop hos
    # OpenRouter (~$0,007) och får bara användas när arkivet inte räcker.
    "mcp_web_search": False,
    # Taket för antal verktygsomgångar (modellen kan begära flera anrop per tur)
    # och för antalet betalda webbsökningar per fråga. Utan webbsökstak gjorde en
    # körning 16 sökningar (~$0,12) efter ett faktum som inte fanns på nätet.
    "mcp_max_turns": 15,
    "mcp_web_search_budget": 3,
    # Vilken leverantör som gör själva sökningen. auto följer LLM-profilens
    # endpoint och faller annars på första nyckel som finns.
}

# Gränser för rattarna; samma tal används för att klämma av ett värde som kommer
# in från en sparad session.
# Så många träffar på troliga felstavningar varvas in i RAG-lägets kandidater.
MISSPELLED_HITS = 10
MCP_TURNS_MIN = 3
MCP_TURNS_MAX = 30
MIN_WEB_SEARCH_BUDGET = 1
MAX_WEB_SEARCH_BUDGET = 20  # hålls i synk med mcp_server.WEB_SEARCH_BUDGET_MAX


def _search_key_env(profilnamn: str) -> str:
    """Miljövariabeln med nyckeln för en vald sökprofil ('' = okänd)."""
    profil = (_llm_config.load_all().get("profiles") or {}).get(profilnamn) or {}
    try:
        löst = _llm_config.resolve_runtime_profile(profil, BACKENDS)
    except ValueError:
        return ""
    nyckel_namn: str = str(löst.get("api_key_env") or "")
    if nyckel_namn:
        return nyckel_namn
    provider = _mcp_server_module().provider_from_endpoint(
        löst.get("base_url"), löst.get("kind")
    )
    return str(_mcp_server_module().PROVIDER_KEYS.get(provider or "", ""))


def _mcp_server_module():
    """mcp_server importeras på anrop (tung modul, behövs inte vid sidladdning)."""
    import mcp_server  # noqa: PLC0415

    return mcp_server


def _mcp_limits(search: dict) -> tuple[int, int]:
    """(verktygsomgångar, webbsöksbudget) ur sökinställningarna.

    Klämmer av värden som kommer från en sparad session, så en gammal dict utan
    nycklarna ger standardvärdena i stället för ett fel."""
    import mcp_server  # noqa: PLC0415

    varv = min(max(int(search.get("max_turns") or MAX_MCP_TURNS), MCP_TURNS_MIN), MCP_TURNS_MAX)
    budget = mcp_server.clamp_web_search_budget(search.get("web_search_budget"))
    return varv, budget


def _spara_sokval(key: str) -> None:
    """``on_change``: spegla widgetens värde så det överlever avmontering."""
    st.session_state[f"{key}_sparad"] = st.session_state[key]


def _aterstall_sokval(key: str, standard: Any = None) -> None:
    """Sätt widgetens startvärde ur speglingen innan widgeten skapas.

    ``standard`` gäller nycklar som inte står i _SOKVAL_DEFAULT, t.ex. en sökmodell
    per leverantör.
    """
    if standard is not None and key not in _SOKVAL_DEFAULT:
        st.session_state.setdefault(
            key, st.session_state.setdefault(f"{key}_sparad", standard)
        )
        return
    st.session_state.setdefault(
        key, st.session_state.setdefault(f"{key}_sparad", _SOKVAL_DEFAULT[key])
    )


# Utredning-sidans två lägen, valda med en segmenterad kontroll i stället för
# st.tabs: flikkomponenten kör båda kropparna varje rerun och rapporterar inte
# vilken flik som är aktiv, så sidofältet kan inte veta om RAG-läget är valt.
MODE_RAG = "Fråga arkivet (RAG)"
MODE_MCP = "Utredningsläge (MCP)"
MODE_COMPARE = "Jämför källor"
_MODES = [MODE_RAG, MODE_MCP, MODE_COMPARE]

# Token & kostnad ska ligga fäst i botten av sidofältet, inte bara sist i
# innehållet, och inte flytta sig när sökvalen expanderas/minimeras. Panelen
# ligger därför absolut mot stSidebarContent (position:relative), medan
# innehållet ovanför scrollar i _sidebar_scroll.
#
# Höjden måste begränsas hela vägen ned till scrollcontainern, annars blir den
# så hög som innehållet och inget kan scrolla. Streamlit lägger flera nivåer
# mellan stSidebarUserContent och vår container (en otaggad div, en
# stVerticalBlock och en stLayoutWrapper), så varje nivå får display:flex +
# flex:1 1 auto + min-height:0. De mellanliggande nivåerna får INTE
# overflow:hidden — då klipps innehållet i stället för att scrolla, och
# scrollcontainerns scrollHeight blir lika med dess egen höjd.
_SIDEBAR_BOTTOM_CSS = (
    "<style>"
    'section[data-testid="stSidebar"] div[data-testid="stSidebarContent"]{'
    "display:flex;flex-direction:column;overflow:hidden;position:relative;}"
    'section[data-testid="stSidebar"] div[data-testid="stSidebarUserContent"]{'
    "display:flex;flex-direction:column;flex:1 1 auto;min-height:0;"
    "height:auto;overflow:visible;}"
    'section[data-testid="stSidebar"] div[data-testid="stSidebarUserContent"] '
    '> div{'
    "display:flex;flex-direction:column;flex:1 1 auto;min-height:0;"
    "height:auto;overflow:visible;}"
    'section[data-testid="stSidebar"] div[data-testid="stSidebarUserContent"] '
    '> div > div[data-testid="stVerticalBlock"]{'
    "display:flex;flex-direction:column;flex:1 1 auto;min-height:0;"
    "height:auto;overflow:visible;}"
    'section[data-testid="stSidebar"] div[data-testid="stSidebarUserContent"] '
    'div[data-testid="stLayoutWrapper"]{'
    "display:flex;flex-direction:column;flex:1 1 auto;min-height:0;"
    "height:auto;overflow:visible;}"
    'section[data-testid="stSidebar"] .st-key-sidebar_scroll{'
    "flex:1 1 auto;min-height:0;height:auto;overflow-y:auto;overflow-x:hidden;"
    "padding-bottom:6rem;}"
    'section[data-testid="stSidebar"] .st-key-palme_usage_slot{'
    "position:absolute;left:0;right:0;bottom:1.25rem;z-index:5;"
    "box-sizing:border-box;height:auto!important;min-height:0!important;"
    "max-height:none!important;overflow:visible!important;"
    "padding:0.5rem 1rem 0.75rem;color:inherit;}"
    'section[data-testid="stSidebar"] .st-key-palme_usage_slot '
    '[data-testid="stVerticalBlock"]{'
    "height:auto!important;min-height:0!important;max-height:none!important;"
    "overflow:visible!important;}"
    "</style>"
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backends as _backends  # noqa: E402
import casebook_ui as _casebook_ui  # noqa: E402
import citations as _citations  # noqa: E402
import compare as _compare  # noqa: E402
import config as _llm_config  # noqa: E402
import db as _state_db  # noqa: E402
import facets as _facets  # noqa: E402
import llm_usage as _llm_usage  # noqa: E402
import search_fuzzy as _search_fuzzy  # noqa: E402
import spelling as _spelling  # noqa: E402
import utredningsspar as _utredningsspar  # noqa: E402
import web_log  # noqa: E402
from errors_log import log_error  # noqa: E402
from graph import answer_entities as _answer_entities  # noqa: E402
from graph import viz as _viz  # noqa: E402
from prompts import mcp_prompt, rag_prompt  # noqa: E402

try:
    from st_link_analysis import EdgeStyle, NodeStyle, st_link_analysis
    _HAS_LINK_ANALYSIS = True
except ImportError:  # pragma: no cover — ingår i extran .[graph]
    _HAS_LINK_ANALYSIS = False

# importera funktioner ur rag/ask.py utan att köra dess main()
sys.path.insert(0, str(Path(__file__).resolve().parent / "rag"))
from ask import (  # noqa: E402
    CLAUDE_MODEL,
    EMBED_MODEL,
    RERANK_MODEL,
    TABLE,
    format_context,
    format_rerank_metrics,
    rerank,
    rerank_jev,
    search,
    search_misspelled,
    stop_notice,
)
from claude_agent_sdk import (  # noqa: E402
    AssistantMessage,
    ClaudeAgentOptions,
    ResultMessage,
    TextBlock,
    ThinkingConfigAdaptive,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    query,
)
from ingest import _table_exists  # noqa: E402

import live_answer as _live_answer  # noqa: E402
from duplicates import collapse_duplicates, hit_sources  # noqa: E402

_log = web_log.get_logger("utredning")

ROOT = Path(__file__).resolve().parents[1]

st.set_page_config(page_title="Palmemordsarkivet", layout="wide")


@st.cache_resource(show_spinner="Laddar embedding-modell…")
def load():
    db = lancedb.connect(str(ROOT / "generated" / "lancedb"))
    table = db.open_table(TABLE)
    embed = SentenceTransformer(EMBED_MODEL)
    return table, embed


@st.cache_resource(show_spinner=False)
def build_nr_to_pdf() -> dict[str, Path]:
    """Cachad nr → PDF-mapping (logiken bor i citations.build_nr_to_pdf)."""
    mapping: dict[str, Path] = _citations.build_nr_to_pdf(ROOT)
    return mapping


casebook_conn = _casebook_ui.state_conn()


@st.cache_data(show_spinner=False)
def _load_facets() -> dict:
    """Entitetsfacetter ur kunskapsgrafen (doc_entities). Cachas processvitt
    (delat mellan samtidiga Streamlit-sessioner)."""
    facets: dict = _facets.entity_facets(_casebook_ui.state_conn())
    return facets


@st.cache_data(show_spinner=False)
def _load_facet_index() -> dict:
    """Cachat ``casefold(namn) -> {pdf_stem}`` så doc_entities inte parsas om
    per vald facett och sökning."""
    index: dict = _facets.entity_stem_index(_casebook_ui.state_conn())
    return index


@st.cache_resource(show_spinner="Bygger fuzzy-index (engångskostnad ~30 s)…")
def _load_fuzzy_corpus():
    """Hela chunk-korpusen + token-index för OCR-tolerant fuzzy-sökning.

    Tungt (~100 MB text) men byggs bara en gång och bara om användaren slår på
    fuzzy-sökningen. Vi projicerar kolumnerna i sökningen i stället för
    ``to_pandas()`` så vektorkolumnen (~660 MB) aldrig materialiseras."""
    cols = ["text", "source", "page", "chunk_idx", "nr", "titel"]
    rows = table.search().select(cols).limit(table.count_rows()).to_list()
    return rows, _search_fuzzy.build_index(rows)


def _interleave_hits(primary: list[dict], extra: list[dict]) -> list[dict]:
    """Varva två träfflistor (round-robin), dedupa på (source, page, chunk_idx).

    Round-robin (i stället för append) så fuzzy-träffarna får plats bland
    topp-N även utan reranker — annars tar ``hits[:top_n]`` bara vektorträffar."""
    import itertools  # noqa: PLC0415

    seen: set = set()
    out: list[dict] = []
    for h in itertools.chain.from_iterable(itertools.zip_longest(primary, extra)):
        if h is None:
            continue
        key = (h.get("source"), h.get("page"), h.get("chunk_idx"))
        if key not in seen:
            seen.add(key)
            out.append(h)
    return out


def _render_ontologifilter(prefix: str) -> dict[str, str]:
    from ontologi.config import load_config

    events = {h.id: h.namn for h in load_config().handelser}
    event_key = f"{prefix}_handelse"
    uppslag_key = f"{prefix}_uppslag"
    _aterstall_sokval(event_key, "")
    handelse = st.selectbox(
        "Ankarhändelse", ["", *events], format_func=lambda key: events.get(key, "Alla händelser"),
        key=event_key, on_change=_spara_sokval, args=(event_key,),
        help="Begränsa arkivsökningen till dokument med observationer av händelsen.",
    )
    _aterstall_sokval(uppslag_key, "")
    uppslag = st.text_input(
        "Uppslag", key=uppslag_key, placeholder="D-4991",
        on_change=_spara_sokval, args=(uppslag_key,),
        help="Begränsa arkivsökningen till dokument i uppslaget.",
    )
    return {"handelse": handelse, "uppslag": uppslag.strip()}


def _render_rag_settings(top_n_key: str = "rag_top_n") -> dict[str, Any]:
    """RAG-lägets sökinställningar (reranker, top-K/N, sökfilter) i sidofältet.

    Anropas bara när RAG-läget är valt. Returnerar valen så att
    :func:`_render_rag_tab` slipper äga widgetsarna."""
    _facet_to_name: dict[str, str] = {}
    # Widgetnycklarna är stabila (rag_*) eftersom sektionen avmonteras när MCP-
    # läget väljs: utan nycklar hade top-K/top-N, facetter och fuzzy tyst
    # återställts till default varje gång man växlade tillbaka till RAG.
    with st.expander("Sökinställningar", expanded=False):
        _aterstall_sokval("reranker_choice")
        reranker_label = st.selectbox(
            "Reranker",
            list(_RERANKERS),
            key="reranker_choice",
            on_change=_spara_sokval,
            args=("reranker_choice",),
            help=(
                "En reranker bedömer och sorterar om de hämtade kandidatutdragen efter "
                "hur relevanta de är för din fråga, så att bättre källor skickas till AI:n. "
                "BGE körs lokalt och är standard. Jev är ett experimentellt OpenRouter-läge "
                "som kräver nätverk och OPENROUTER_API_KEY och debiterar API-krediter. "
                "Ingen hoppar över omrankningen och behåller sökordningen."
            ),
        )
        reranker_mode = _RERANKERS[reranker_label]
        if reranker_mode == "jev" and not os.environ.get("OPENROUTER_API_KEY"):
            st.warning("Jev kräver att OPENROUTER_API_KEY är satt i miljön.")
        _aterstall_sokval("rag_top_k")
        top_k = st.slider(
            "Hämta top-K kandidater",
            5,
            100,
            key="rag_top_k",
            on_change=_spara_sokval,
            args=("rag_top_k",),
            help="Antal chunks som vektorsökningen plockar fram ur indexet i första "
            "steget. Högre K → fler alternativ för vald reranker att välja bland "
            "(bättre täckning) men långsammare. Utan reranker används bara de "
            "första top-N av dessa.",
        )
        _aterstall_sokval(top_n_key)
        top_n = st.slider(
            "Skicka top-N till AI",
            1,
            30,
            key=top_n_key,
            on_change=_spara_sokval,
            args=(top_n_key,),
            help="Antal chunks (efter ev. reranking) som faktiskt skickas som "
            "kontext till språkmodellen. Högre N → mer underlag men längre "
            "prompt, högre kostnad och risk att modellen tappar fokus.",
        )

        # Sökfilter (RAG-läget): facetter ur kunskapsgrafen + OCR-tolerant fuzzy.
        st.subheader("Sökfilter")
        ontologifilter = _render_ontologifilter("rag")
        _facet_data = _load_facets()
        _facet_options: list[str] = []
        for _typ in _facets.FACET_TYPES:
            for _namn, _cnt in _facet_data.get(_typ, [])[:50]:
                _label = f"{_typ}: {_namn} ({_cnt})"
                _facet_options.append(_label)
                _facet_to_name[_label] = _namn
        _aterstall_sokval("rag_facets")
        selected_facets = st.multiselect(
            "Begränsa till entiteter",
            _facet_options,
            key="rag_facets",
            on_change=_spara_sokval,
            args=("rag_facets",),
            help="Visa bara träffar ur dokument som nämner valda personer/platser/"
            "organisationer (ur kunskapsgrafen). Tomt = ingen begränsning.",
        )
        _aterstall_sokval("rag_fuzzy_on")
        fuzzy_on = st.toggle(
            "OCR-tolerant fuzzy-sökning",
            key="rag_fuzzy_on",
            on_change=_spara_sokval,
            args=("rag_fuzzy_on",),
            help="Lägg till träffar där söktermer förekommer felstavade av OCR "
            "(t.ex. 'Engstrcm' för 'Engström'). Första körningen bygger ett index "
            "(~30 s, ~100 MB minne).",
        )
        _aterstall_sokval("rag_fuzzy_threshold")
        fuzzy_threshold = st.slider(
            "Fuzzy-likhet (tröskel)",
            0.50, 0.95, step=0.05,
            key="rag_fuzzy_threshold",
            on_change=_spara_sokval,
            args=("rag_fuzzy_threshold",),
            help="Lägre = fångar fler felstavningar men mer brus. Korta namn med "
            "ett OCR-fel (t.ex. 'Palme'→'Paine') kräver ~0.6; längre ord klarar "
            "högre tröskel. Påverkar bara när fuzzy-sökning är på.",
            disabled=not fuzzy_on,
        )

    return {
        "reranker_mode": reranker_mode,
        "top_k": top_k,
        "top_n": top_n,
        "selected_facets": selected_facets,
        "facet_to_name": _facet_to_name,
        "fuzzy_on": fuzzy_on,
        "fuzzy_threshold": fuzzy_threshold,
        **ontologifilter,
    }


def _render_mcp_rerank() -> tuple[str, int, int]:
    """Rita rerankerväljaren och top-K/top-N-rattarna; returnerar valen.

    Valen gäller per verktygsanrop och går före modellens egna argument.
    """
    _aterstall_sokval("mcp_reranker_choice")
    reranker_label = st.selectbox(
        "Reranker",
        list(_RERANKERS),
        key="mcp_reranker_choice",
        on_change=_spara_sokval,
        args=("mcp_reranker_choice",),
        help=(
            "En reranker sorterar om kandidaterna i **varje** sökning modellen gör. "
            "BGE körs lokalt och är standard. Jev är ett experimentellt "
            "OpenRouter-läge som kräver nätverk och OPENROUTER_API_KEY, debiterar "
            "per anrop och tar ~5 s per sökning vid 50 kandidater. Ingen behåller "
            "sökordningen. Modellens egna argument för reranker, top-K och top-N "
            "ignoreras när du väljer här."
        ),
    )
    reranker_mode = _RERANKERS[reranker_label]
    if reranker_mode == "jev" and not os.environ.get("OPENROUTER_API_KEY"):
        st.warning("Jev kräver att OPENROUTER_API_KEY är satt i miljön.")
    _aterstall_sokval("mcp_top_k")
    top_k = st.slider(
        "Hämta top-K kandidater",
        5,
        50,
        key="mcp_top_k",
        on_change=_spara_sokval,
        args=("mcp_top_k",),
        help="Antal kandidater per sökning som vald reranker får välja bland. "
        "Taket är 50 eftersom verktyget search_archive annonserar 5–50 för "
        "modellen.",
    )
    _aterstall_sokval("mcp_top_n")
    top_n = st.slider(
        "Skicka top-N till AI",
        1,
        15,
        key="mcp_top_n",
        on_change=_spara_sokval,
        args=("mcp_top_n",),
        help="Antal utdrag per sökning som går till modellen. Modellen kan göra "
        "flera sökningar i samma fråga, så håll N lågt — varje sökning lägger "
        "sina utdrag till modellens kontext.",
    )
    return reranker_mode, top_k, top_n


def _render_mcp_sokmodell(profiles: dict | None, web_search: bool) -> str:
    """Rita väljaren för sökmodell bland operatörens LLM-profiler och returnera profilens namn.

    Förstahandsvalet står först och är förvalt. Saknas sökbara profiler visas en
    inaktiverad ruta och ett tomt namn returneras.
    """
    import mcp_server  # noqa: PLC0415
    # Ett val: bland operatörens egna LLM-profiler. Profilens leverantör
    # bestämmer sök-API:et och profilens modell gör sök-anropet, så man slipper
    # välja både API och modell. DeepSeek och custom-endpoints har
    # ingen sök-API och listas därför inte.
    valbara_profiler = mcp_server.search_profiles(profiles or {}, BACKENDS)
    standard_profil = _llm_config.load_search_default()
    if not any(val["name"] == standard_profil for val in valbara_profiler):
        # Inget (eller ett dött) förstahandsval: standardkonfigurationen om den
        # kan söka, annars första sökbara profilen. Ingen "auto" — valet ska
        # vara ett namn man känner igen.
        standard_konfig = str(_llm_config.load_all().get("default") or "")
        standard_profil = next(
            (val["name"] for val in valbara_profiler if val["name"] == standard_konfig),
            valbara_profiler[0]["name"] if valbara_profiler else "",
        )
    # Förstahandsvalet står först och är förvalt.
    ordning = sorted(valbara_profiler, key=lambda val: (val["name"] != standard_profil,))
    profil_etikett: dict[str, str] = {}
    sokmodell_etiketter: list[str] = []
    for val in ordning:
        etikett = f"{val['name']} — {_WEB_SEARCH_LABELS[val['provider']]}, {val['model']}"
        if not os.environ.get(val["key_env"]):
            etikett += f" ({val['key_env']} saknas)"
        profil_etikett[etikett] = val["name"]
        sokmodell_etiketter.append(etikett)
    if sokmodell_etiketter:
        _aterstall_sokval("mcp_web_search_profile", sokmodell_etiketter[0])
        if st.session_state["mcp_web_search_profile"] not in sokmodell_etiketter:
            st.session_state["mcp_web_search_profile"] = sokmodell_etiketter[0]
        sokmodell_etikett = st.selectbox(
            "Sökmodell",
            sokmodell_etiketter,
            key="mcp_web_search_profile",
            on_change=_spara_sokval,
            args=("mcp_web_search_profile",),
            disabled=not web_search,
            help=(
                "Vilken av dina konfigurerade LLM-profiler som gör sökningen. "
                "Profilens leverantör avgör sök-API:et (OpenRouter använder sitt "
                "`web`-plugin, OpenAI sitt `web_search`-verktyg i Responses-API:et, "
                "Anthropic `web_search` i Messages-API:et) och profilens modell "
                "gör själva anropet. En billig profil räcker: sökträffarna kommer "
                "från sökmotorn, inte från modellen. Förstahandsvalet ställs in i "
                "**Admin → LLM-profiler**."
            ),
        )
        vald_profil = profil_etikett.get(sokmodell_etikett, "")
        vald_nyckel = next(
            (val["key_env"] for val in valbara_profiler if val["name"] == vald_profil), ""
        )
        if web_search and vald_nyckel and not os.environ.get(vald_nyckel):
            # Annars blir ett påslaget webbsök tyst dött: verktyget svarar med en
            # feltext som modellen kan välja att inte nämna.
            st.warning(
                f"Webbsök via **{vald_profil}** kräver att `{vald_nyckel}` är satt "
                "i miljön. Modellen får verktyget, men varje anrop svarar att "
                "nyckeln saknas."
            )
    else:
        st.selectbox(
            "Sökmodell",
            ["Ingen konfigurerad LLM kan söka"],
            disabled=True,
            help=(
                "Webbsök kräver en LLM-konfiguration vars leverantör har en "
                "sök-API (OpenRouter, OpenAI eller Anthropic). Lägg till en sådan "
                "i Admin → LLM-profiler."
            ),
        )
        vald_profil = ""
    return vald_profil


def _render_mcp_webbsok(profiles: dict | None) -> tuple[bool, str, int]:
    """Rita påslagningen för webbsök, sökmodellen och budgeten; returnerar valen."""
    _aterstall_sokval("mcp_web_search")
    web_search = st.toggle(
        "Tillåt webbsök",
        key="mcp_web_search",
        on_change=_spara_sokval,
        args=("mcp_web_search",),
        help=(
            "Ger modellen verktyget **web_search**, som söker utanför arkivet. "
            "Avstängt som standard. Det används när modellen är osäker eller "
            "materialet inte ger ett entydigt svar, för att kontrollera firmor, "
            "adresser och samtida företeelser även när arkivet svarar, och för "
            "nulägesfrågor (\"i dag\", \"numera\") som ligger efter materialets "
            "tid. Modellen ska märka varje sådan uppgift som "
            "**[webbkälla: domän, titel](url)** i stället för [Nr X, sida Y]. "
            "Sökningen görs av sökmodellen nedan och kostar en sökavgift per "
            "anrop; kostnaden bokförs i tokenräknaren när leverantören "
            "rapporterar den."
        ),
    )
    vald_profil = _render_mcp_sokmodell(profiles, web_search)
    _aterstall_sokval("mcp_web_search_budget")
    web_search_budget = st.slider(
        "Högst antal webbsökningar per fråga",
        MIN_WEB_SEARCH_BUDGET,
        MAX_WEB_SEARCH_BUDGET,
        key="mcp_web_search_budget",
        on_change=_spara_sokval,
        args=("mcp_web_search_budget",),
        disabled=not web_search,
        help=(
            "Tak för antalet **betalda** webbsökningar i en fråga (~$0,007 per "
            "sökning hos OpenRouter). Nås taket tas verktyget bort för resten av "
            "frågan — modellen sammanfattar då med det underlag den har. Sättet "
            "att bara begränsa kostnaden; arkivsökningarna är gratis och styrs av "
            "verktygsomgångarna i stället."
        ),
    )
    return web_search, vald_profil, web_search_budget


def _render_mcp_settings(profiles: dict | None = None) -> dict[str, Any]:
    """Utredningslägets sökval (reranker, top-K/N, webbsök, budget) i sidofältet.

    ``profiles`` är operatörens LLM-profiler; de bygger sökmodellslistan.

    Samma tre rattar som RAG-läget, men de gäller **per verktygsanrop**:
    modellen söker själv och kan göra flera sökningar i samma fråga.
    Inställningarna går före modellens egna argument — se
    :func:`mcp_server.resolve_search_policy`.
    """
    with st.expander("Sökinställningar", expanded=False):
        reranker_mode, top_k, top_n = _render_mcp_rerank()
        ontologifilter = _render_ontologifilter("mcp")
        web_search, vald_profil, web_search_budget = _render_mcp_webbsok(profiles)
        _aterstall_sokval("mcp_max_turns")
        max_turns = st.slider(
            "Verktygsomgångar (max)",
            MCP_TURNS_MIN,
            MCP_TURNS_MAX,
            key="mcp_max_turns",
            on_change=_spara_sokval,
            args=("mcp_max_turns",),
            help=(
                "Antal omgångar modellen får använda verktyg i. En omgång kan "
                "innehålla **flera** anrop — 15 omgångar blev 29 anrop i en körning — "
                "så taket räknar turer, inte sökningar. Nås taket tvingas ett svar "
                "fram på det som redan hämtats, i stället för en ofullständig rad."
            ),
        )
    return {
        "reranker_mode": reranker_mode,
        "top_k": top_k,
        "top_n": top_n,
        "web_search": web_search,
        "web_search_profile": vald_profil,
        "web_search_budget": web_search_budget,
        "max_turns": max_turns,
        **ontologifilter,
    }


def extract_cited_sources(answer: str, known_sources: set[str] | None = None) -> list[dict]:
    """Bygg källlistan ur svarets unika Nr-citat."""
    sources: list[dict] = _citations.extract_cited_sources(
        answer, build_nr_to_pdf(), known_sources=known_sources
    )
    return sources


def _record_cited_pages(answer: str, known_sources: set[str]) -> None:
    """Gör entydigt citerade källsidor tillgängliga för Mordnattens granskningskö."""
    from ontologi.review_queue import CITED_PAGES_KEY

    pages: set[tuple[str, int]] = _citations.extract_cited_pages(
        answer, build_nr_to_pdf(), known_sources=known_sources,
    )
    if pages:
        previous = st.session_state.get(CITED_PAGES_KEY, set())
        st.session_state[CITED_PAGES_KEY] = previous | pages
        _log.debug("Granskningskö: %d nya citerade sidor i sessionen", len(pages - previous))


def _tool_result_text(content: Any) -> str:
    """Texten i ett ToolResultBlock (sträng eller lista av text-delar)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(c.get("text", "")) for c in content if isinstance(c, dict)
        )
    return ""


def _tool_sources_from_messages(messages: list[Any]) -> set[str]:
    """Källfilnamnen i samtalets verktygssvar (OpenAI-vägens messages)."""
    sources: set[str] = set()
    for msg in messages:
        if isinstance(msg, dict) and msg.get("role") == "tool":
            sources |= _citations.sources_from_tool_output(str(msg.get("content") or ""))
    return sources


def linkify_citations(text: str, known_sources: set[str] | None = None) -> str:
    """Förvandla "Nr X, sida Y" till inline-knappar — se citations.linkify_citations."""
    linked: str = _citations.linkify_citations(
        text, build_nr_to_pdf(), known_sources=known_sources
    )
    return linked


_index_ready = _table_exists(lancedb.connect(str(ROOT / "generated" / "lancedb")), TABLE)
if not _index_ready:
    _casebook_ui.render_page_header("Fråga", "svar ur arkivet med källhänvisningar")
_casebook_ui.stop_without_index(_index_ready, "utredning")
table, embed_model = load()
# Kompakt sidhuvud (delas med övriga sidor via casebook_ui); indexstorleken
# står i metadelen i stället för på en egen rad.
_casebook_ui.render_page_header(
    "Fråga",
    f"svar ur arkivet med källhänvisningar · index: {table.count_rows():,} chunks",
)
_casebook_ui.show_empty_index_notice(table.count_rows(), "utredning")

_casebook_ui.render_pdf_opener(ROOT)

# Lägesväljaren ritas medvetet före sidofältet i koden: sidofältet nedan måste
# kunna läsa valet i samma körning för att bara visa RAG-lägets sökinställningar.
# Kontrollen går att avmarkera och ger då None; det tolkas som RAG-läget här, så
# sidan alltid har ett läge att visa (session_state behåller dock None, eftersom
# en widgetnyckel inte får skrivas om i samma körning — kontrollen kan därför se
# tom ut medan RAG-läget körs).
# Streamlit glömmer widgetvärden vid sidbyte; ``valt_lage`` minns läget, annars
# hamnar man i RAG-läget med ett pågående utredningssvar dolt.
st.session_state.setdefault("main_mode", st.session_state.get("valt_lage", MODE_RAG))
mode = st.segmented_control(
    "Läge",
    _MODES,
    key="main_mode",
    label_visibility="collapsed",
) or MODE_RAG
st.session_state["valt_lage"] = mode

st.markdown(_SIDEBAR_BOTTOM_CSS, unsafe_allow_html=True)

# Backend-katalogen bor i src/backends.py (delas med llm_config_cli). Claude-
# defaulten knyts lokalt till ask.CLAUDE_MODEL så Utredning-sidans val följer den modell
# RAG-svaren faktiskt körs med, även om katalogens default skulle divergera.
# Värdena sammanfaller idag; override:n görs utan att mutera den delade dicten.
BACKENDS = {
    **_backends.BACKENDS,
    "Claude": {**_backends.BACKENDS["Claude"], "model": CLAUDE_MODEL},
}

_BACKEND_KEYS = list(BACKENDS.keys())

# Verktygsscheman för OpenAI-kompatibla backends. Any-typade eftersom SDK:ns
# TypedDicts är omständliga att matcha exakt för JSON-schema-liknande strukturer.
OPENAI_TOOLS: list[Any] = [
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
    {
        "type": "function",
        "function": {
            "name": "timeline",
            "description": "Hämta observationer om ett tidsförlopp. Härledda tider (ur relativa uppgifter) märks som härledda och namnets källa anges när namnet kommer ur sidans OCR-text. Läs källsidan med get_page före citat.",
            "parameters": {
                "type": "object",
                "properties": {
                    "handelse": {"type": "string", "default": "", "description": "Ankarhändelsens id."},
                    "vittne": {"type": "string", "default": "", "description": "Vittnets namn."},
                    "nyckelperson": {"type": "string", "default": "", "description": "Nyckelpersonens id."},
                    "fran": {"type": "string", "default": "", "description": "Början som HH:MM."},
                    "till": {"type": "string", "default": "", "description": "Slutet som HH:MM."},
                    "bara_granskade": {"type": "boolean", "default": False,
                                       "description": "Visa endast mänskligt granskade (godkända och rättade) observationer; maskinkontrollerade ingår inte."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_contradictions",
            "description": "Hitta motstridiga uppgifter. Tider jämförs bara mellan uttalade klockslag, aldrig härledda tider. Platser jämförs bara för samma vittne. Läs båda källsidorna med get_page före citat.",
            "parameters": {
                "type": "object",
                "properties": {
                    "handelse": {"type": "string", "default": "", "description": "Ankarhändelsens id."},
                    "slag": {"type": "string", "default": "", "description": "tid, plats eller signalement."},
                    "bara_granskade": {"type": "boolean", "default": False,
                                       "description": "Jämför endast mänskligt granskade (godkända och rättade) observationer; maskinkontrollerade ingår inte."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "document_context",
            "description": "Hämta uppslag, hänvisningar, delar och observationsöversikt. Läs källsidan med get_page före citat.",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": "Exakt source-värde från search_archive (inklusive .txt)."},
                },
                "required": ["source"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_leads",
            "description": (
                "Föreslå belagda utredningsspår och en eventuell motfråga baserat på "
                "hämtat material. Anropa högst en gång per svar, som sista åtgärd efter "
                "att svaret är skrivet. Föreslå 0–4 spår; ställ en motfråga bara när "
                "svaret beror på operatörens avsikt."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "leads": {
                        "type": "array",
                        "description": "Spår med titel, skäl, fråga och belägg",
                        "maxItems": 4,
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string", "description": "Spårets rubrik"},
                                "why": {"type": "string", "description": "Kort motivering"},
                                "question": {"type": "string", "description": "Frågan som spåret ska svara på"},
                                "sources": {
                                    "type": "array",
                                    "description": "Belägg från sökträffens source-rad och sidnummer",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "source": {"type": "string", "description": "Filnamnet från sökträffens source"},
                                            "page": {"type": "integer", "description": "Sidnummer (1-baserat)"},
                                        },
                                        "required": ["source", "page"],
                                    },
                                },
                            },
                            "required": ["title", "question"],
                        },
                    },
                    "counter_question": {
                        "type": "string",
                        "description": "Operatörens hypotes, tidsram eller uteslutna alternativ",
                    },
                },
                "required": ["leads"],
            },
        },
    },
]

# Verktyget får bara annonseras när operatören slagit på webbsök: modellen ska
# inte kunna be om ett verktyg som är avstängt, och listan modellen ser ska vara
# densamma som den faktiskt får använda.
WEB_SEARCH_TOOL = "web_search"
LEADS_TOOL = "propose_leads"
# Claude-vägen ser verktygsnamnet med serverns prefix (MCP-subprocessen heter
# "arkiv"); OpenAI-vägen använder det korta namnet.
LEADS_TOOL_FULL = f"mcp__arkiv__{LEADS_TOOL}"


def active_tools(web_search: bool) -> list[Any]:
    """Verktygsscheman för ett anrop — web_search bara när den är påslagen."""
    return [
        verktyg
        for verktyg in OPENAI_TOOLS
        if web_search or verktyg["function"]["name"] != WEB_SEARCH_TOOL
    ]


def _record_usage(
    cfg: dict, usage: dict | None, cost: float | None = None, profile: str | None = None,
) -> None:
    """Bokför ett avslutat LLM-anrop i sessionens räknare och i state.db.

    Kostnaden används som leverantören rapporterar den när den finns (Claude
    Agent SDK:s ``total_cost_usd``), annars räknas den ur profilens priser.
    Saknas båda bokförs token ändå, och raden märks då som ofullständig.

    Inuti ett bakgrundssvar finns varken session eller sidofält: då läggs anropet
    i svarets ``usage`` och bokförs av ``_follow_answer`` med startprofilen."""
    live = _live_answer.current()
    if live is not None:
        live.usage.append((cfg, usage, cost))
        return
    # Även ett anrop helt utan rapporterad usage bokförs: en endpoint som inte
    # skickar usage ska räknas som ett anrop, inte döljas som "0 anrop". Utan
    # token blir kostnaden okänd i stället för noll.
    if cost is None and usage:
        cost = _llm_usage.cost_usd(usage, cfg.get("prices") or {})
    # st.session_state nås direkt: sidofältets panel (och därmed den här
    # funktionens anrop) körs innan modulens ``ss``-alias finns.
    _llm_usage.add_usage(
        st.session_state.setdefault("llm_usage_session", {}), usage, cost
    )
    profile = profile or str(st.session_state.get("llm_profile") or "")
    if not profile:
        # Utan profilnamn finns ingen räknare att spara mot.
        return
    try:
        _state_db.add_llm_usage(
            _casebook_ui.state_conn(),
            profile=profile,
            model=str(cfg.get("model") or ""),
            input_tokens=int((usage or {}).get("input", 0)),
            output_tokens=int((usage or {}).get("output", 0)),
            cache_hit_tokens=int((usage or {}).get("cache_hit", 0)),
            cost=cost,
        )
    except Exception as exc:  # pragma: no cover - räknaren får aldrig fälla svaret
        log_error("llm_usage", profile, f"kunde inte spara räknaren: {exc}")
    # Ritas efter bokföringen så även profiltotalen (state.db) är färsk.
    _render_usage_panel(cfg)


def _render_usage_panel(cfg: dict) -> None:
    """Rita token- och kostnadsräknaren i sidofältets platshållare.

    Anropas både när sidan ritas och när ett anrop bokförts — då skrivs samma
    yta (``st.empty()``) om, så siffrorna tickar utan omladdning. Totalen
    kommer ur state.db (ackumulerat över sessioner, per profil), sessionens
    andel ur ``st.session_state``."""
    if _usage_slot is None:  # sidofältet har inte ritats än
        return
    profile = str(st.session_state.get("llm_profile") or "")
    totals = _state_db.get_llm_usage(_casebook_ui.state_conn(), profile)
    rader = [
        "<span class='palme-usage-titel'>Token & kostnad</span>",
        "Session: "
        f"{_llm_usage.format_summary(st.session_state.get('llm_usage_session') or {})}",
        f"Totalt: {_llm_usage.format_summary(_llm_usage.totals_from_row(totals))}",
    ]
    if cfg.get("kind") != "claude" and not (cfg.get("prices") or {}):
        # Bara när något faktiskt saknar kostnad: OpenRouter rapporterar hela
        # anropets kostnad (inklusive sökavgiften), och då behövs inga priser.
        summa = _llm_usage.totals_from_row(totals)
        if not summa["calls"] or summa["cost_partial"]:
            rader.append("Priser saknas — sätt dem i Admin → LLM-profiler.")
    # Två $ i samma markdown-block blir LaTeX-matte hos Streamlit. Här ritas
    # panelen som HTML (för den mindre stilen), och där gäller inte markdowns
    # backslash-escape — dollartecknet skrivs som HTML-entitet i stället.
    _usage_slot.markdown(
        "<div class='palme-usage'>"
        + "<br>".join(rader).replace("$", "&#36;")
        + "</div>",
        unsafe_allow_html=True,
    )


st.session_state.setdefault("rerank_metrics", None)

# Räknarens plats fäst i botten av sidofältet (se _SIDEBAR_BOTTOM_CSS). Ett
# st.empty() i en keyad container så att samma yta kan skrivas om när ett anrop
# bokförts — sidofältet ritas före frågan och skulle annars visa förra anropets
# siffror — och så att platsen får CSS-klassen st-key-palme_usage_slot.
_usage_slot = None

with st.sidebar:
    with st.container(key="sidebar_scroll"):
        st.header("Inställningar")
        _all_llm = _llm_config.load_all()
        _profile_names = list(_all_llm["profiles"].keys())
        if "llm_profile" not in st.session_state or st.session_state["llm_profile"] not in _profile_names:
            st.session_state["llm_profile"] = _all_llm["default"]
        _profile_name = st.selectbox("LLM-profil", _profile_names, key="llm_profile")
        _profile = _all_llm["profiles"][_profile_name]
        try:
            backend = _llm_config.resolve_runtime_profile(_profile, BACKENDS)
        except ValueError as exc:
            st.error(f"LLM-profilen {_profile_name!r} kan inte användas: {exc}")
            st.stop()
        backend_name = backend["backend_name"]
        _profile_runtime_key = _llm_config.profile_cache_key(_profile_name, _profile)
        st.caption("Hantera profiler i **Admin → LLM-profiler**.")
        show_graph = st.toggle(
            "Visa kunskapsgraf",
            value=True,
            key="show_graph",
            help="Visar en hopfällbar grafsektion under svaret. Själva grafen "
            "(entitetsextraktion med vald LLM-backend + Neo4j) byggs först när du "
            "öppnar den — inte automatiskt efter varje svar. "
            "Kräver att Neo4j är igång (.venv/bin/python scripts/neo4j.py).",
        )
        # Sökvalen ritas bara för det valda läget, och den valda kroppen får
        # tillbaka samma dict. `mode` är normaliserat till RAG (kontrollen kan
        # avmarkeras), så det finns alltid ett komplett set att skicka in.
        sokval: dict[str, Any] = (
            _render_mcp_settings(_all_llm["profiles"]) if mode == MODE_MCP
            else _render_rag_settings("jmf_top_n" if mode == MODE_COMPARE else "rag_top_n")
        )
    # Token & kostnad är ett syskon till den scrollbar innehållscontainern.
    # Den skapas sist, men CSS gör bottenplatsen fysisk i stället för bara
    # sista positionen i den växande sökinställningssektionen.
    with st.container(key="palme_usage_slot"):
        _usage_slot = st.empty()

_render_usage_panel(backend)


if backend["kind"] == "claude":
    if not (
        os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") or os.environ.get("ANTHROPIC_API_KEY")
    ):
        st.error("Sätt `CLAUDE_CODE_OAUTH_TOKEN` eller `ANTHROPIC_API_KEY` i miljön.")
        st.stop()
elif backend.get("env") and not os.environ.get(backend["env"]):
    st.error(f"Sätt `{backend['env']}` i miljön för att använda {backend_name}.")
    st.stop()

# Cacha senaste sökning + svar i session_state så att klick på "Öppna PDF"
# (som triggar streamlit-rerun) inte tvingar fram en ny Claude-anrop.
ss = st.session_state
ss.setdefault("question", "")
ss.setdefault("hits", None)
# Pågående svar per läge (se _start_answer); None när inget skrivs.
ss.setdefault("rag_live", None)
ss.setdefault("mcp_live", None)
ss.setdefault("answer", "")
# Profilen/modellen som faktiskt genererade `answer` — skilt från sidofältets
# nuvarande `llm_profile`-val, som kan ha bytts sedan svaret skapades.
ss.setdefault("answer_backend_name", "")
ss.setdefault("answer_model", "")
# MCP-chatt: history-lista med {"role", "text", "sources"} och resume-id för Claude.
ss.setdefault("chat_history", [])
ss.setdefault("mcp_session_id", None)
ss.setdefault("openai_chat_messages", [])
ss.setdefault("openai_turn_starts", [])
ss.setdefault("answer_centers", [])
# Konversationens spårlista. ``leads`` ägs av sessionen och muteras av
# utredningsspar.register_leads/mark_dug; ``lead_sources`` är alla källnamn som
# setts i verktygssvar (beläggskontrollen), och ``pending_question`` bär
# Gräv-frågan mellan klicket och nästa körning — st.chat_input kan inte
# förifyllas, så knappen måste gå via session_state och en rerun.
ss.setdefault("leads", [])
ss.setdefault("lead_sources", set())
ss.setdefault("pending_question", None)
# Spåret vars fråga ligger i pending_question. Det markeras grävt först när
# svaret kommit utan fel — annars låste ett misslyckat anrop spåret för gott.
ss.setdefault("pending_lead_id", None)

def _mcp_tool_label(name: str, inp: dict) -> str:
    """Människoläsbar etikett för ett MCP-verktygsanrop (namnet är prefixat
    ``mcp__arkiv__``)."""
    short = name.rsplit("__", 1)[-1]
    if short == "search_archive":
        return f'🔍 Söker: "{inp.get("query", "")}"'
    if short == "get_page":
        return f'📄 Läser: {inp.get("source", "")}, sida {inp.get("page", "")}'
    if short == "web_search":
        return f'🌐 Söker på nätet: "{inp.get("query", "")}"'
    if short == LEADS_TOOL:
        return "🧭 Föreslår utredningsspår"
    return f"🔧 {short}"


# Tak för antal verktygsomgångar i utredningsläget. 15 och inte 10: med webbsök
# påslaget går tio turer lätt åt till att söka, och modellen hann aldrig svara.
# Nås taket tvingas ändå ett svar fram (se _answer_without_tools).
MAX_MCP_TURNS = 15

# propose_leads tar en verktygstur plus en avslutande texttur. Tursgränsen höjs
# därför med två internt, så att operatörens tak (mcp_max_turns) fortfarande
# gäller för sökarbetet och spåren inte stjäl en sökomgång.
LEADS_EXTRA_TURNS = 2


def _append_part(parts: list[str], text: str) -> None:
    """Lägg en textdel till svaret, med blankrad mot föregående del.

    Svaret byggs av flera delar (text före spåren, slutturen, notiser), och utan
    avgränsare blev skarven "…Nr 12.Spåren visas…"."""
    if text and any(parts):
        parts.append(f"\n\n{text}")
    else:
        parts.append(text)


def _leads_only_tools() -> list[Any]:
    """Verktygsscheman för de reserverade spårturerna: bara ``propose_leads``."""
    return [t for t in OPENAI_TOOLS if t["function"]["name"] == LEADS_TOOL]


def _tool_status_label(count: int) -> str:
    """Etikett för statusraden i utredningsläget: "N sökningar gjorda".

    Räknaren är antalet arkivsökningar — ``propose_leads`` räknas inte, för
    spåren är inget sökarbete (tursgränsnotisen räknar däremot alla anrop)."""
    suffix = "ar" if count != 1 else ""
    done = "a" if count != 1 else ""
    return f"{count} sökning{suffix} gjord{done}"



def _truncated_notice(reason: str | None, component: str, model: str) -> str | None:
    """Avklippt-svar-varning + fellogg när leverantören stoppat mitt i texten.

    Loggas som fel (inte debug) eftersom ett avklippt svar är en avvikelse som
    ska gå att hitta i errors.log i efterhand — annars syns den bara som en
    oförklarlig halv mening i gränssnittet."""
    notice: str | None = stop_notice(reason)
    if notice:
        log_error(component, f"finish_reason={reason}", f"avklippt svar från {model}")
    return notice


async def stream_mcp(
    q: str, status_box, text_placeholder, parts: list[str], resume_id: str | None,
    cfg: dict, search: dict, tool_sources: set[str] | None = None,
    proposal: dict | None = None,
) -> tuple[str | None, int]:
    """Utredningsläge: Claude anropar search_archive/get_page autonomt.

    Verktygen körs i en subprocess, så sökvalen går dit via miljön (samma kanal
    som DB_DIR och EMBED_MODEL redan använder). Jev kräver att
    OPENROUTER_API_KEY följer med — annars faller rerankningen på saknad nyckel.

    Skriver varje verktygsanrop till ``status_box`` så användaren ser att
    sökningarna faktiskt körs (kan ta 1–3 min). Ett ``propose_leads``-anrop som
    når hit är redan kört i servern (det är ett riktigt MCP-verktyg); här fångas
    bara argumenten i ``proposal``, som anroparen äger och ritar ur. Returnerar
    Claudes session_id (så nästa fråga kan resume:a samma konversation) och
    antalet sökningar — spåren räknas inte som sökningar i statusraden."""
    import mcp_server  # noqa: PLC0415

    db_dir = ROOT / "generated" / "lancedb"
    env = {
        "DB_DIR": str(db_dir),
        mcp_server.ENV_RERANKER: str(search["reranker_mode"]),
        mcp_server.ENV_TOP_K: str(search["top_k"]),
        mcp_server.ENV_TOP_N: str(search["top_n"]),
        mcp_server.ENV_FILTER_HANDELSE: str(search.get("handelse") or ""),
        mcp_server.ENV_FILTER_UPPSLAG: str(search.get("uppslag") or ""),
        **{
            k: v
            for k, v in os.environ.items()
            if k
            in (
                "CLAUDE_CODE_OAUTH_TOKEN",
                "ANTHROPIC_API_KEY",
                "PATH",
                "HOME",
                "VIRTUAL_ENV",
                "NEO4J_URI",
                "NEO4J_USER",
                "EMBED_MODEL",
            )
        },
    }
    if search["reranker_mode"] == "jev" and os.environ.get("OPENROUTER_API_KEY"):
        env["OPENROUTER_API_KEY"] = os.environ["OPENROUTER_API_KEY"]
    # Webbsök går via OpenRouters web-plugin och behöver samma nyckel. Saknas den
    # svarar verktyget med ett begripligt fel i stället för en tom sökning.
    web_search_on = bool(search.get("web_search"))
    if web_search_on and os.environ.get("OPENROUTER_API_KEY"):
        env["OPENROUTER_API_KEY"] = os.environ["OPENROUTER_API_KEY"]
    max_turns, web_search_budget = _mcp_limits(search)
    provider = str(search.get("web_search_profile") or "")
    # Taket för betalda sökningar följer med till servern, som räknar per process
    # (servern startas per fråga) och svarar att budgeten är slut.
    if web_search_on:
        env[mcp_server.ENV_WEB_SEARCH_BUDGET] = str(web_search_budget)
        if search.get("web_search_profile"):
            # Servern löser profilens leverantör och modell själv; bara nyckeln
            # behöver följa med in i den avskärmade subprocessmiljön.
            env[mcp_server.ENV_WEB_SEARCH_PROFILE] = str(search["web_search_profile"])
            nyckel_namn = _search_key_env(str(search["web_search_profile"]))
            if nyckel_namn and os.environ.get(nyckel_namn):
                env[nyckel_namn] = os.environ[nyckel_namn]
        else:
            env[mcp_server.WEB_SEARCH_PROVIDER_ENV] = provider
    options = ClaudeAgentOptions(
        system_prompt=mcp_prompt(),
        model=cfg["model"],
        mcp_servers={
            "arkiv": {"command": sys.executable, "args": [str(MCP_SERVER)], "env": env}
        },
        allowed_tools=[
            "mcp__arkiv__search_archive",
            "mcp__arkiv__get_page",
            "mcp__arkiv__timeline",
            "mcp__arkiv__find_contradictions",
            "mcp__arkiv__document_context",
            LEADS_TOOL_FULL,
            *(["mcp__arkiv__web_search"] if web_search_on else []),
        ],
        thinking=ThinkingConfigAdaptive(type="adaptive"),
        effort="high",
        # + LEADS_EXTRA_TURNS: spåren får inte tränga ut en sökomgång.
        max_turns=max_turns + LEADS_EXTRA_TURNS,
        setting_sources=[],
        resume=resume_id,
    )
    new_session_id: str | None = None
    # Statusraden räknar arkivsökningar; spåren (propose_leads) är inget
    # sökarbete och räknas inte.
    search_count = 0
    leads_sett = False
    async for message in query(prompt=q, options=options):
        if isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, TextBlock):
                    _append_part(parts, block.text)
                    text_placeholder.markdown("".join(parts))
                elif isinstance(block, ToolUseBlock):
                    inp = block.input or {}
                    if block.name == LEADS_TOOL_FULL:
                        # Flaggan (inte innehållet) avgör om detta är ett
                        # över-skrivande anrop: ett första anrop kan ha
                        # normaliserats till noll spår.
                        if leads_sett:
                            _log.debug(
                                "utredningsläget: flera propose_leads-anrop i "
                                "samma svar — det sista gäller"
                            )
                        leads_sett = True
                        if proposal is not None:
                            proposal.clear()
                            proposal.update(
                                mcp_server.normalize_leads(
                                    inp.get("leads"), inp.get("counter_question")
                                )
                            )
                    else:
                        search_count += 1
                    status_box.write(_mcp_tool_label(block.name, inp))
        elif isinstance(message, UserMessage) and tool_sources is not None:
            # Verktygssvarens source-rader särskiljer avkortade id i svaret.
            for block in message.content if isinstance(message.content, list) else []:
                if isinstance(block, ToolResultBlock):
                    tool_sources |= _citations.sources_from_tool_output(
                        _tool_result_text(block.content)
                    )
        elif isinstance(message, ResultMessage):
            new_session_id = message.session_id
            _record_usage(cfg, _llm_usage.usage_from_claude(message.usage), message.total_cost_usd)
            # Claude Code kan avsluta mitt i en mening: dels vid max_tokens
            # (stop_reason), dels vid max_turns/andra fel (is_error + subtype).
            reason = message.subtype if message.is_error else message.stop_reason
            notice = _truncated_notice(reason, "ask.claude", cfg["model"])
            if notice:
                parts.append(f"\n\n{notice}")
                text_placeholder.markdown("".join(parts))
    if proposal is not None:
        _log.debug(
            "utredningsläget: %d spår föreslagna, motfråga=%s",
            len(proposal.get("leads") or []),
            proposal.get("counter_question"),
        )
    # Antalet sökningar (inte alla verktygsanrop): statusraden ska inte räkna
    # spåren som sökarbete.
    return new_session_id, search_count


def _single_answer_prompt(cfg: dict) -> str:
    """Systemprompten för ett svar utan verktyg: RAG eller jämförelsen."""
    prompt: str = _compare.COMPARE_SYSTEM_PROMPT if cfg.get("compare") else rag_prompt()
    return prompt


async def stream_claude(user_msg: str, placeholder, parts: list[str], cfg: dict) -> None:
    options = ClaudeAgentOptions(
        system_prompt=_single_answer_prompt(cfg),
        model=cfg["model"],
        allowed_tools=[],
        thinking=ThinkingConfigAdaptive(type="adaptive"),
        effort="high",
        max_turns=1,
        setting_sources=[],
    )
    async for message in query(prompt=user_msg, options=options):
        if isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, TextBlock):
                    parts.append(block.text)
                    placeholder.markdown("".join(parts))
        elif isinstance(message, ResultMessage):
            _record_usage(cfg, _llm_usage.usage_from_claude(message.usage), message.total_cost_usd)
            reason = message.subtype if message.is_error else message.stop_reason
            notice = _truncated_notice(reason, "ask.claude", cfg["model"])
            if notice:
                parts.append(f"\n\n{notice}")
                placeholder.markdown("".join(parts))


async def stream_openai(user_msg: str, placeholder, parts: list[str], cfg) -> None:
    from openai import AsyncOpenAI, NotFoundError  # noqa: PLC0415

    # Samma nyckeluppslagning som MCP-läget: sidofältets fält vinner över env.
    api_key = cfg.get("api_key") or "ollama"
    base_url = cfg["base_url"]
    model = cfg["model"]
    reason: str | None = None
    usage = None
    async with AsyncOpenAI(api_key=api_key or "ollama", base_url=base_url) as client:
        try:
            stream = await client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": _single_answer_prompt(cfg)},
                    {"role": "user", "content": user_msg},
                ],
                stream=True,
                # Be om tokenräkningen i ett eget slut-chunk (stöds av
                # OpenAI-kompatibla servrar).
                stream_options={"include_usage": True},
                # Profilens modellinställningar (Admin → LLM-profiler).
                **_llm_config.sampling_kwargs(cfg),
            )
        except NotFoundError as exc:
            hint = ""
            if "page not found" in str(exc).lower() or "404" in str(exc):
                hint = f"\n\n**Tips:** Kontrollera att endpoint-URL:en är rätt (`{base_url}`)."
            elif "not found" in str(exc).lower():
                hint = f"\n\n**Tips:** Modellen `{model}` finns inte. Välj ett annat modellnamn."
            # Som text, inte st.error: anropet körs i en egen tråd utan sida.
            parts.append(f"*404 från {base_url}: {exc}*{hint}")
            placeholder.markdown("".join(parts))
            return
        async for chunk in stream:
            # Usage kommer i ett sista chunk som saknar choices — läs den innan
            # vi hoppar över tomma val.
            if chunk.usage is not None:
                usage = chunk.usage
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta.content
            if delta is not None:
                parts.append(delta)
                placeholder.markdown("".join(parts))
            # finish_reason kommer ofta i en chunk utan innehåll — spara den
            # och bedöm efter strömmen så även andra stopporsaker än "length"
            # (t.ex. DeepSeek-resursbrist) syns i svaret.
            reason = chunk.choices[0].finish_reason or reason
        _record_usage(
            cfg,
            _llm_usage.usage_from_openai(usage),
            _llm_usage.provider_cost(usage),
        )
        notice = _truncated_notice(reason, "ask.openai", model)
        if notice:
            parts.append(f"\n\n{notice}")
            placeholder.markdown("".join(parts))


async def stream_to_string(hits, q, cfg, placeholder) -> str:
    """RAG-svarets råtext; ``_finish_answer`` länkar citaten när det är klart."""
    user_msg = (_compare.build_compare_prompt(q, hits) if cfg.get("compare") else
                f"Utdrag ur arkivet:\n\n{format_context(hits)}\n\n---\n\nFråga: {q}")
    parts: list[str] = []
    if cfg["kind"] == "claude":
        await stream_claude(user_msg, placeholder, parts, cfg)
    else:
        await stream_openai(user_msg, placeholder, parts, cfg)
    return "".join(parts)


def _finish_answer(raw: str, known: set[str]) -> str:
    """Kom ihåg de citerade sidorna och gör citaten till länkar."""
    _record_cited_pages(raw, known)
    return linkify_citations(raw, known_sources=known or None)


def _start_answer(work: Any, **info: Any) -> dict[str, Any]:
    """Starta ``work(live)`` i bakgrunden; svaret överlever sidbyte och klick."""
    return {"live": _live_answer.LiveAnswer.start(work),
            "profile": str(ss.get("llm_profile") or ""), **info}


def _cancel_answer(key: str) -> None:
    """Avbryt ett pågående svar som ingen längre väntar på.

    Anrop som redan är klara har kostat pengar och bokförs. Det avbrutna anropet har
    ingen tokenräkning, för den skickas sist."""
    pending = ss.get(key)
    ss[key] = None
    if pending:
        live = pending["live"]
        live.cancel()
        live.wait(1)
        _record_live_usage(pending)
        _log.debug("%s: pågående svar avbrutet, %d klara anrop bokförda", key, len(live.usage))


def _record_live_usage(pending: dict[str, Any]) -> None:
    """Bokför bakgrundssvarets avslutade LLM-anrop med profilen det startades med."""
    for cfg, usage, cost in list(pending["live"].usage):
        _record_usage(cfg, usage, cost, profile=pending["profile"])


def _follow_answer(key: str, placeholder: Any, status_box: Any = None) -> dict[str, Any]:
    """Visa svaret medan det skrivs och vänta in det. Nollställer ``key`` när det är klart.

    Byter användaren sida avbryts bara den här väntan: Streamlit stoppar skriptet
    vid nästa ``ss``-läsning, svaret fortsätter och nästa körning tar vid."""
    pending: dict[str, Any] = ss[key]
    live = pending["live"]
    shown = ""
    steps = 0
    finished = False
    while not finished:
        finished = live.wait(0.15)
        ss.get(key)  # avbrottspunkt även när modellen är tyst
        if live.text != shown:
            shown = live.text
            placeholder.markdown(shown)
        for step in live.steps[steps:]:
            steps += 1
            if status_box is not None:
                status_box.write(step)
    ss[key] = None
    _record_live_usage(pending)
    if status_box is not None and live.label:
        status_box.update(label=live.label, state=live.state, expanded=False)
    return pending


async def stream_mcp_to_string(
    q: str, resume_id: str | None, cfg: dict, search: dict, live: Any,
) -> tuple[str, str | None, dict, set[str], bool]:
    """Råtext, session_id, föreslagna spår, källorna i verktygssvaren och om anropet
    lyckades.

    ``proposal`` har alltid spårformen (även när verktyget inte anropades eller
    anropet föll), så anroparen slipper skilja på tomt och saknat. ``ok`` är
    falskt när anropet föll — då markeras ett Gräv-spår inte som grävt."""
    parts: list[str] = []
    tool_sources: set[str] = set()
    proposal: dict = {"leads": [], "counter_question": None}
    try:
        new_id, search_count = await stream_mcp(
            q, live, live, parts, resume_id, cfg, search,
            tool_sources=tool_sources, proposal=proposal,
        )
    except Exception as exc:
        err_str = str(exc)
        if any(k in err_str.lower() for k in ("authenticate", "403", "exit code 1", "unauthorized")):
            msg = (
                "*Fel: Claude Code är inte inloggad. "
                "Kör `claude auth login` i terminalen och starta om webgränssnittet.*"
            )
        else:
            msg = f"*Fel i utredningsläget: {exc}*"
        live.update(label="Fel i utredningsläget", state="error", expanded=False)
        live.markdown(msg)
        return msg, None, {"leads": [], "counter_question": None}, tool_sources, False
    _log.debug("utredningsläget (Claude): %d källor i verktygssvaren", len(tool_sources))
    raw_answer = "".join(parts)
    live.update(
        label=_tool_status_label(search_count),
        state="complete",
        expanded=False,
    )
    return raw_answer, new_id, proposal, tool_sources, True


def _run_tool(name: str, arguments: dict, search: dict) -> tuple[str, float | None]:
    """Kör ett MCP-verktygsanrop in-process (OpenAI-kompatibla backends).

    Sökvalen från sidofältet skickas in direkt i stället för via miljön, och de
    går före modellens argument för reranker, top-K och top-N.

    Returnerar (text till modellen, verktygets egen kostnad i USD). Bara
    webbsök kostar: sökavgiften hos OpenRouter syns inte i modellens tokenusage,
    så den måste bokföras separat för att räknaren ska stämma."""
    import mcp_server  # noqa: PLC0415

    mcp_server._table = table
    mcp_server._model = embed_model
    if name == "search_archive":
        args = dict(arguments)
        top_k, top_n = mcp_server.clamp_result_limits(search["top_k"], search["top_n"])
        where, notice = mcp_server.archive_filter(
            handelse=str(search.get("handelse") or ""), uppslag=str(search.get("uppslag") or ""),
        )
        svar: str = mcp_server.search_with_settings(
            args.get("query", ""),
            hybrid=bool(args.get("hybrid", True)),
            reranker=str(search["reranker_mode"]),
            top_k=top_k,
            top_n=top_n,
            **({"where": where} if where is not None else {}),
        )
        return notice + svar, None
    if name == "get_page":
        page: str = mcp_server.get_page(**arguments)
        return page, None
    if name == "timeline":
        return mcp_server.timeline(**arguments), None
    if name == "find_contradictions":
        return mcp_server.find_contradictions(**arguments), None
    if name == "document_context":
        return mcp_server.document_context(**arguments), None
    if name == WEB_SEARCH_TOOL:
        if not search.get("web_search"):
            # Schemat filtreras bort när valet är av, så hit når bara en modell
            # som hittat verktygsnamnet på annat håll (t.ex. via injicerad text).
            return "Webbsökning är avstängd i sökinställningarna.", None
        web_svar: tuple[str, float | None] = mcp_server.search_web(
            str(arguments.get("query", "")),
            arguments.get("max_results", mcp_server.MAX_RESULTS_DEFAULT),
        )
        return web_svar
    return f"Okänt verktyg: {name}", None


async def _answer_without_tools(client: Any, cfg: dict, messages: list[Any]) -> str:
    """Hämta ett svar när tursgränsen är nådd, utan att fler verktyg får anropas.

    Utan detta blev resultatet av en lång sökrunda enbart notisen "Svar avklippt —
    modellen nådde gränsen för antal verktygsanrop": allt arbete kastades bort i
    stället för att sammanfattas. ``tool_choice="none"`` stöds av OpenAI,
    DeepSeek och OpenRouter; svarar endpointen inte på det får felet gå tillbaka
    till anroparen, som redan fångar undantag kring hela loopen."""
    response = await client.chat.completions.create(
        model=cfg["model"],
        messages=[
            *messages,
            {
                "role": "user",
                "content": (
                    "Svara nu på frågan med det underlag du redan har hämtat. "
                    "Gör inga fler verktygsanrop. Redovisa vad som är arkivmaterial "
                    "och vad som kommer från nätet, och vad som fortfarande är osäkert."
                ),
            },
        ],
        tool_choice="none",
        **_llm_config.sampling_kwargs(cfg),
    )
    return response.choices[0].message.content or ""


async def stream_openai_mcp(
    status_box,
    text_placeholder,
    parts: list[str],
    cfg: dict,
    messages: list[Any],
    search: dict,
    proposal: dict | None = None,
) -> bool:
    """Utredningsläge för OpenAI-kompatibla backends. Returnerar om anropet
    lyckades (falskt när ett undantag fångades och felet visades som text).

    messages innehåller redan user-meddelandet. Assistentens svar och
    tool-resultat appendas direkt till messages (konversationshistorik).

    ``propose_leads`` körs in-process före ``_run_tool``: argumenten normaliseras
    och skrivs in i ``proposal`` (som anroparen äger och ritar ur), och modellen
    får kvittensen som verktygssvar så loopen kan avsluta som vanligt.

    De sista ``LEADS_EXTRA_TURNS`` turerna är reserverade för spåren: där får
    modellen bara ``propose_leads``, så operatörens tak för verktygsomgångar
    gäller för sökarbetet."""
    import json  # noqa: PLC0415

    import mcp_server  # noqa: PLC0415
    from openai import AsyncOpenAI  # noqa: PLC0415
    from openai.types.chat import ChatCompletionMessageFunctionToolCall  # noqa: PLC0415

    api_key = cfg.get("api_key") or "ollama"
    # tool_count räknar alla verktygsanrop (tursgränsnotisen); search_count bara
    # arkivsökningar (statusraden) — spåren är inget sökarbete.
    tool_count = 0
    search_count = 0
    leads_sett = False
    turns_usage: dict = {}
    # Taket för betalda sökningar ligger i serverns räknare (samma modul, den här
    # processen), och nollställs här så budgeten gäller per fråga. Modellen ser
    # inte verktyget när taket är nått.
    max_turns, web_search_budget = _mcp_limits(search)
    web_search_on = bool(search.get("web_search"))
    mcp_server.set_web_search_budget(web_search_budget)
    mcp_server.set_web_search_profile(search.get("web_search_profile"))
    web_searches = 0
    # Leverantörens rapporterade kostnad (OpenRouter) summeras för sig: den
    # innehåller webbsökningens avgift, som inte syns i några token.
    verktygs_och_provider_kostnad: float | None = None
    ok = True
    try:
        async with AsyncOpenAI(api_key=api_key or "ollama", base_url=cfg["base_url"]) as client:
            # + LEADS_EXTRA_TURNS: spåren får inte tränga ut en sökomgång, och
            # turerna efter operatörens tak bär bara spårverktyget.
            for _turn in range(max_turns + LEADS_EXTRA_TURNS):
                reserverad = _turn >= max_turns
                if reserverad and _turn == max_turns:
                    _log.debug(
                        "utredningsläget: taket %d verktygsomgångar nått — bara "
                        "propose_leads i de %d reserverade turerna",
                        max_turns,
                        LEADS_EXTRA_TURNS,
                    )
                response = await client.chat.completions.create(
                    model=cfg["model"],
                    messages=messages,
                    tools=_leads_only_tools()
                    if reserverad
                    else active_tools(web_search_on and web_searches < web_search_budget),
                    **_llm_config.sampling_kwargs(cfg),
                )
                # Icke-strömmande svar: usage per tur, summeras över turerna.
                _llm_usage.add_usage(
                    turns_usage, _llm_usage.usage_from_openai(response.usage), None
                )
                tur_kostnad = _llm_usage.provider_cost(response.usage)
                if tur_kostnad is not None:
                    verktygs_och_provider_kostnad = (
                        verktygs_och_provider_kostnad or 0.0
                    ) + tur_kostnad
                choice = response.choices[0]
                msg = choice.message

                if choice.finish_reason == "tool_calls" and msg.tool_calls:
                    messages.append(
                        {
                            "role": "assistant",
                            "content": msg.content,
                            "tool_calls": [tc.model_dump() for tc in msg.tool_calls],
                        }
                    )
                    # Text modellen skrev före spåren ska synas (Task 4 ritar
                    # spårkorten efter svaret). Den försvinner annars när turen
                    # bara bär verktygsanrop — men bara spårturen får visa text,
                    # andra verktygsturer lämnas som förut.
                    if msg.content and any(
                        isinstance(tc, ChatCompletionMessageFunctionToolCall)
                        and tc.function.name == LEADS_TOOL
                        for tc in msg.tool_calls
                    ):
                        _append_part(parts, msg.content)
                        text_placeholder.markdown("".join(parts))
                    for tc in msg.tool_calls:
                        # Vi definierar bara function-verktyg; custom tool calls
                        # (serverdefinierade) har inget .function-attribut.
                        if not isinstance(tc, ChatCompletionMessageFunctionToolCall):
                            continue
                        args = json.loads(tc.function.arguments)
                        if reserverad and tc.function.name != LEADS_TOOL:
                            # Schemat erbjöd bara spårverktyget; en modell som ändå
                            # ber om en sökning får ett svar i stället för en körning.
                            _log.debug(
                                "utredningsläget: %s avvisat i reserverad spårtur",
                                tc.function.name,
                            )
                            messages.append(
                                {
                                    "role": "tool",
                                    "content": (
                                        "Taket för verktygsomgångar är nått; bara "
                                        "propose_leads är tillgängligt. Svara med det "
                                        "underlag du har."
                                    ),
                                    "tool_call_id": tc.id,
                                }
                            )
                            continue
                        tool_count += 1
                        if tc.function.name == WEB_SEARCH_TOOL:
                            web_searches += 1
                        if tc.function.name != LEADS_TOOL:
                            search_count += 1
                        status_box.write(_mcp_tool_label(tc.function.name, args))
                        if tc.function.name == LEADS_TOOL:
                            # Spåren är data till sidan, inte ett verktygssvar:
                            # modellen får bara kvittensen tillbaka.
                            normaliserade = mcp_server.normalize_leads(
                                args.get("leads"), args.get("counter_question")
                            )
                            # Flaggan (inte innehållet) avgör om detta är ett
                            # överskrivande anrop: det första kan ha normaliserats
                            # till noll spår.
                            if leads_sett:
                                _log.debug(
                                    "utredningsläget: flera propose_leads-anrop "
                                    "i samma svar — det sista gäller"
                                )
                            leads_sett = True
                            if proposal is None:
                                _log.debug(
                                    "utredningsläget: propose_leads utan mottagare "
                                    "— spåren kastas"
                                )
                            else:
                                proposal.clear()
                                proposal.update(normaliserade)
                            result = mcp_server.leads_receipt(normaliserade)
                            verktygskostnad = None
                        else:
                            result, verktygskostnad = _run_tool(
                                tc.function.name, args, search
                            )
                        if verktygskostnad is not None:
                            verktygs_och_provider_kostnad = (
                                verktygs_och_provider_kostnad or 0.0
                            ) + verktygskostnad
                        messages.append(
                            {
                                "role": "tool",
                                "content": result,
                                "tool_call_id": tc.id,
                            }
                        )
                else:
                    final = msg.content or ""
                    # Endast finish_reason "stop" betyder ett färdigt svar.
                    # "length" och DeepSeeks "insufficient_system_resource"
                    # ger en halv mening som annars visas som komplett.
                    notice = _truncated_notice(
                        choice.finish_reason, "ask.openai-mcp", cfg["model"]
                    )
                    if notice:
                        final = f"{final}\n\n{notice}" if final else notice
                    _append_part(parts, final)
                    # Hela svaret ritas (inte bara slutturen), så text som
                    # skrevs före spåren inte skrivs över.
                    text_placeholder.markdown("".join(parts))
                    messages.append({"role": "assistant", "content": final})
                    break
            else:
                # Tursgränsen är nådd. Med webbsök påslaget går tio turer lätt åt
                # till att söka, och att då bara visa en avklippt-notis vore att
                # kasta bort hela arbetet. En sista tur utan verktyg tvingar fram
                # ett svar på det underlag som redan hämtats.
                final = await _answer_without_tools(client, cfg, messages)
                notice = (
                    f"*[Svaret gavs efter {tool_count} verktygsanrop — gränsen för "
                    "antal verktygsomgångar nåddes, så fler sökningar gjordes inte.]*"
                )
                final = f"{final}\n\n{notice}" if final else notice
                _append_part(parts, final)
                text_placeholder.markdown("".join(parts))
                messages.append({"role": "assistant", "content": final})
    except Exception as exc:
        ok = False
        error_msg = f"*Fel vid anrop till {cfg['model']}: {exc}*"
        _append_part(parts, error_msg)
        text_placeholder.markdown("".join(parts))

    status_box.update(
        label=_tool_status_label(search_count),
        state="complete",
        expanded=False,
    )
    if proposal is not None:
        _log.debug(
            "utredningsläget: %d spår föreslagna, motfråga=%s",
            len(proposal.get("leads") or []),
            proposal.get("counter_question"),
        )
    # Kostnaden kommer från leverantören när den finns (OpenRouter rapporterar
    # hela anropets kostnad inklusive verktygsavgifter), annars ur profilens priser.
    _record_usage(
        cfg,
        turns_usage,
        verktygs_och_provider_kostnad
        if verktygs_och_provider_kostnad is not None
        else (_llm_usage.cost_usd(turns_usage, cfg.get("prices") or {}) if turns_usage else None),
    )
    return ok


async def stream_openai_mcp_to_string(
    cfg: dict, messages: list[Any], search: dict, live: Any,
) -> tuple[str, None, dict, set[str], bool]:
    """Som ``stream_mcp_to_string``, utan session_id: minnet är ``messages``."""
    parts: list[str] = []
    proposal: dict = {"leads": [], "counter_question": None}
    ok = await stream_openai_mcp(live, live, parts, cfg, messages, search, proposal=proposal)
    known = _tool_sources_from_messages(messages)
    _log.debug("utredningsläget (OpenAI): %d källor i verktygssvaren", len(known))
    return "".join(parts), None, proposal, known, ok


# CSS-animerad "tänker"-indikator: pulsande stjärna + roterande ord.
# Injiceras via unsafe_allow_html i st.empty()-platshållare och skrivs
# automatiskt över av den strömmande texten så fort modellen börjar svara.
_THINKING_HTML = (
    '<div style="display:flex;align-items:center;gap:10px;padding:6px 0;">'
    '<span style="display:inline-block;animation:_ps 1.4s ease-in-out infinite;'
    'color:#a855f7;font-size:1.2em;line-height:1;">✦</span>'
    '<span style="position:relative;display:inline-block;min-width:130px;height:1.4em;">'
    '<span style="position:absolute;top:0;left:0;opacity:0;'
    'animation:_pw 4.8s 0s infinite;font-style:italic;">Söker…</span>'
    '<span style="position:absolute;top:0;left:0;opacity:0;'
    'animation:_pw 4.8s 1.2s infinite;font-style:italic;">Läser dokument…</span>'
    '<span style="position:absolute;top:0;left:0;opacity:0;'
    'animation:_pw 4.8s 2.4s infinite;font-style:italic;">Analyserar…</span>'
    '<span style="position:absolute;top:0;left:0;opacity:0;'
    'animation:_pw 4.8s 3.6s infinite;font-style:italic;">Sammanställer…</span>'
    '</span>'
    '</div>'
    '<style>'
    '@keyframes _ps{0%,100%{opacity:1;transform:scale(1)}'
    '50%{opacity:.15;transform:scale(.45)}}'
    '@keyframes _pw{0%{opacity:0}5%{opacity:.8}20%{opacity:.8}25%,100%{opacity:0}}'
    '</style>'
)


GRAPH_HEIGHT = 620


@st.cache_resource(show_spinner=False)
def _connect_graph(pw: str):
    """Cachad Neo4j-uppkoppling (stabil över reruns). Exceptions cachas inte
    av st.cache_resource, så en nere-Neo4j provas om vid nästa rerun."""
    return _viz.connect(pw)


def _graph_driver():
    """Neo4j-driver för inline-grafen, eller None om grafen är otillgänglig.

    Misslyckade anslutningar cachas inte — startar användaren Neo4j senare
    plockas den upp vid nästa rerun utan cache-rensning."""
    pw = _viz.resolve_password()
    if not pw:
        return None
    try:
        return _connect_graph(pw)
    except Exception:  # noqa: BLE001 — grafen är frivillig, svaret får aldrig falla
        return None


def _compute_answer_centers(answer: str, profile: dict) -> list[dict]:
    """Svar → LLM-entitetslista → center-noder i grafen. Fel → tom lista."""
    driver = _graph_driver()
    if driver is None or not answer.strip():
        return []
    cfg = _answer_entities.resolve_entity_cfg(profile)
    if cfg is None:
        return []
    try:
        names = asyncio.run(_answer_entities.extract_answer_entities(answer, cfg))
        if not names:
            return []
        with driver.session() as s:
            centers: list[dict] = _viz.lookup_centers(s, names)
            return centers
    except Exception as exc:  # noqa: BLE001
        log_error("utredning.graph", answer[:60], str(exc))
        return []


def _render_graph_panel(nodes: list[dict], state_key: str,
                        extra_key: str) -> int:
    """Sidopanelen i grafsektionen: höjdreglage, legend, återställning av
    utfällda noder och PDF-länkar för dokumentnoderna. Returnerar vald
    grafhöjd i px. (Utfällning sker via dubbelklick direkt i grafen.)"""
    import html as _html  # noqa: PLC0415

    height = st.slider("Höjd (px)", 400, 1200, GRAPH_HEIGHT, step=50,
                       key=f"{state_key}_h")

    st.caption("Noder")
    present = {n["type"] for n in nodes}
    legend = [
        f'<span style="color:{_viz.NODE_COLORS[typ]};">'
        f'{"■" if typ == "Dokument" else "●"}</span> {typ}'
        for typ in ("Person", "Plats", "Organisation", "Dokument")
        if typ in present
    ]
    legend.append("<small>★ = svarets entitet / utfälld nod</small>")
    st.markdown("<br>".join(legend), unsafe_allow_html=True)

    if ss[extra_key] and st.button("Återställ", key=f"{state_key}_reset",
                                   use_container_width=True):
        ss[extra_key] = []
        st.rerun()

    # Dokumentnoder som länkar till läsvyn, som citatlänkarna i svaret.
    doc_nodes = sorted((n for n in nodes if n["type"] == "Dokument"),
                       key=lambda n: n["namn"])
    if doc_nodes:
        st.caption("Dokument")
        links = []
        for n in doc_nodes:
            pdf = _casebook_ui.find_pdf(ROOT, n["stem"])
            label = _html.escape(str(n["namn"]))
            links.append(_citations.reader_anchor(pdf, label, title=n["stem"])
                         if pdf else label)
        st.markdown("<br>".join(links), unsafe_allow_html=True)
    return height


def _render_cytoscape_graph(nodes: list[dict], edges: list[dict],
                            expanded_norms: set[str], height: int,
                            state_key: str, extra_key: str) -> None:
    """Interaktiv Cytoscape-graf (st-link-analysis).

    Dubbelklick på en entitetsnod fäller ut dess grannskap; dubbelklick på en
    dokumentnod öppnar PDF:en i ny webbläsarflik. Expand-händelser dedupas på
    timestamp eftersom komponentens returvärde består över reruns."""
    elements = _viz.to_cytoscape_elements(nodes, edges)
    node_styles = [
        NodeStyle(typ, _viz.NODE_COLORS[typ], "name", _viz.NODE_ICONS[typ])
        for typ in ("Person", "Plats", "Organisation", "Dokument")
    ]
    # labeled=None kringgår en biblioteksbugg: deprecation-varningen triggar
    # på "is not None" så även defaultvärdet False varnar.
    edge_styles = [EdgeStyle("REL", caption="name", labeled=None,
                             directed=True)]
    # Höjden bakas in i nyckeln — komponenten läser height bara vid mount.
    ret = st_link_analysis(
        elements, layout="cose",
        node_styles=node_styles, edge_styles=edge_styles,
        height=height, key=f"{state_key}_cy_{height}",
        node_actions=["expand"],
    )
    st.caption("Dubbelklick: visa entitetsnods grannskap · öppna dokumentnod")

    if not ret or ret.get("action") != "expand":
        return
    ts = ret.get("timestamp")
    if ts == ss.get(f"{state_key}_last_evt"):
        return
    ss[f"{state_key}_last_evt"] = ts
    by_id = {n["id"]: n for n in nodes}
    changed = False
    for nid in ret.get("data", {}).get("node_ids", []):
        n = by_id.get(nid)
        if n is None:
            continue
        if n["type"] == "Dokument":
            pdf = _casebook_ui.find_pdf(ROOT, n.get("stem") or "")
            if pdf:
                _casebook_ui.open_pdf_in_browser(pdf)
        elif nid not in expanded_norms:
            ss[extra_key].append({"norm": nid, "namn": n["namn"],
                                  "label": n["type"]})
            changed = True
    if changed:
        st.rerun()


def _render_cited_documents(answer: str, state_key: str, driver: Any,
                            known_sources: set[str] | None) -> None:
    """Visa uppslag, observationer och händelser för källorna som svaret citerar."""
    sources = extract_cited_sources(answer, known_sources)
    stems = [source["source"].removesuffix(".txt") for source in sources]
    if not stems:
        st.caption("Svaret innehåller inga identifierbara arkivcitat.")
        return
    try:
        if driver is None:
            st.caption("Kunskapsgrafen svarar inte. Dokumenten kan inte visas.")
            return
        with driver.session() as session:
            nodes, edges = _viz.cited_documents_graph(session, stems)
    except Exception as exc:  # noqa: BLE001 — grafen får inte avbryta svaret
        _log.warning("Dokumentgrafen kunde inte läsas för %d källor: %s", len(stems), type(exc).__name__)
        st.caption("Kunskapsgrafen svarar inte. Dokumenten kan inte visas.")
        return
    _log.debug("Dokumentgraf: %d citerade dokument, %d noder och %d kanter",
               len(stems), len(nodes), len(edges))
    if not nodes:
        st.caption("Inget citerat dokument återfanns i kunskapsgrafen.")
        return
    st_link_analysis(
        _viz.to_cytoscape_elements(nodes, edges), layout="cose", height=460,
        node_styles=[
            NodeStyle(typ, _viz.NODE_COLORS[typ], "name", _viz.NODE_ICONS[typ])
            for typ in ("Dokument", "Uppslag", "Observation", "Händelse")
        ],
        edge_styles=[EdgeStyle("REL", caption="name", labeled=None, directed=True)],
        key=f"{state_key}_cited_documents",
    )


def _render_answer_graph(answer: str, state_key: str, *,
                         known_sources: set[str] | None = None) -> list[dict] | None:
    """Visa svarets entiteter och citerade dokument. Returnera center-noder för pärmen."""
    if not _HAS_LINK_ANALYSIS:
        st.caption("Kunskapsgraf otillgänglig — installera grafextran: "
                   "`pip install -e .[graph]`.")
        return []
    if not answer.strip():
        return []

    cache_identity = (answer, _profile_runtime_key)
    saved: list[dict] = []
    if ss.get(f"{state_key}_answer") == cache_identity:
        saved = ss.get(f"{state_key}_centers", [])
    if not st.toggle("🕸 Visa kunskapsgraf", key=f"{state_key}_open",
                     help="Visar svarets entiteter och citerade dokument ur kunskapsgrafen. "
                     "Byggs först när du öppnar den."):
        return saved

    # Cytoscape måste monteras i en synlig flik för att få rätt storlek.
    entities, documents = st.tabs(["Entiteter", "Dokument i svaret"],
                                  key=f"{state_key}_graph_tab", on_change="rerun")
    driver = _graph_driver()
    if documents.open:
        with documents:
            _render_cited_documents(answer, state_key, driver, known_sources)
        return saved
    with entities:
        if driver is None:
            st.caption("Kunskapsgraf otillgänglig — starta Neo4j med "
                       "`.venv/bin/python scripts/neo4j.py`.")
            return []
        return _render_answer_entities(answer, state_key, driver, cache_identity)


def _render_answer_entities(answer: str, state_key: str, driver: Any,
                            cache_identity: tuple) -> list[dict] | None:
    """Rita entitetsgrafen, med grannskap för de noder användaren fällt ut."""
    centers_key = f"{state_key}_centers"
    answer_key = f"{state_key}_answer"
    extra_key = f"{state_key}_extra"

    # Lat beräkning: kör entitetsextraktionen en gång per svar och cacha den.
    # Nytt svar nollställer även utfällda noder.
    if ss.get(answer_key) != cache_identity:
        with st.spinner("Bygger kunskapsgraf…"):
            ss[centers_key] = _compute_answer_centers(answer, backend)
        ss[answer_key] = cache_identity
        ss[extra_key] = []
    centers: list[dict] = ss.get(centers_key, [])
    ss.setdefault(extra_key, [])

    if not centers:
        st.caption("Inga entiteter ur svaret återfanns i grafen.")
        return centers

    # Utfällda noder kan vara både svars-entiteter och grannar; dedupa
    # hämtningslistan men behåll utfälld-status separat.
    base_ids = {(c["label"], c["norm"]) for c in centers}
    expanded_norms = {c["norm"] for c in ss[extra_key]}
    fetch_centers = centers + [c for c in ss[extra_key]
                               if (c["label"], c["norm"]) not in base_ids]

    all_rels: list[dict] = []
    all_docs: list[dict] = []
    try:
        with driver.session() as s:
            for c in fetch_centers:
                rels, docs = _viz.fetch_ego(s, c["norm"], c["label"], limit=40)
                all_rels.extend(rels)
                for d in docs:
                    all_docs.append({**d, "center_norm": c["norm"]})
    except Exception as exc:  # noqa: BLE001
        log_error("utredning.graph", centers[0]["namn"], str(exc))
        st.caption("Kunskapsgraf otillgänglig — starta Neo4j med "
                   "`.venv/bin/python scripts/neo4j.py`.")
        return None

    # Visa bara det svaret nämner: relationer mellan svarets entiteter.
    # Grannskap (alla relationer + dokument) bara för utfällda noder.
    visible = {c["norm"] for c in fetch_centers}
    all_rels = [r for r in all_rels
                if (r["s_norm"] in visible and r["e_norm"] in visible)
                or r["s_norm"] in expanded_norms
                or r["e_norm"] in expanded_norms]
    all_docs = [d for d in all_docs if d.get("center_norm") in expanded_norms]

    nodes, edges = _viz.assemble_graph(fetch_centers, _viz.dedup_rels(all_rels),
                                       all_docs)
    graph_col, panel_col = st.columns([4, 1])
    with panel_col:
        height = _render_graph_panel(nodes, state_key, extra_key)
    with graph_col:
        _render_cytoscape_graph(nodes, edges, expanded_norms, height,
                                state_key, extra_key)
    return centers


def _render_rag_sources(hits: list, key_prefix: str) -> None:
    with st.expander(f"Källor ({len(hits)})", expanded=False):
        _casebook_ui.render_source_cards(
            ROOT,
            hits,
            casebook_conn,
            key_prefix=f"{key_prefix}_source",
        )


def _render_chat_sources(srcs: list, key_prefix: str) -> None:
    with st.expander(f"Källor ({len(srcs)})", expanded=False):
        _casebook_ui.render_source_cards(
            ROOT,
            srcs,
            casebook_conn,
            key_prefix=f"{key_prefix}_source",
        )


def _escape_markdown(text: str) -> str:
    """Escapa ``$`` i modellskriven text.

    Två dollartecken i samma markdown-block blir annars LaTeX-matte hos
    Streamlit — samma gotcha som sidofältets kostnadsräknare."""
    return text.replace("$", "\\$")


def _lead_source_markdown(belagg: dict) -> str:
    """Ett belägg som länk till läsvyn när filen kan lösas, annars som text.

    Källnamnet kommer från modellen och escapas innan det går in i HTML:en
    (``reader_anchor`` kräver en HTML-säker etikett). En källa som inte kan lösas
    förblir text — aldrig en gissad länk, samma regel som citaten."""
    source = str(belagg.get("source") or "")
    sida = belagg.get("page")
    etikett = f"[{source}, sida {sida}]" if sida else f"[{source}]"
    pdf = _casebook_ui.find_pdf(ROOT, source)
    if pdf is None:
        _log.debug("spårbelägg utan PDF: %s — visas som text", source)
        return _html.escape(etikett)
    lank: str = _citations.reader_anchor(
        pdf,
        _html.escape(etikett, quote=False),
        title=f"Läs {source}",
        page=int(sida) if sida else None,
    )
    return lank


def _grav_spar(lead_id: int) -> None:
    """``on_click`` för Gräv: köa spårets fråga.

    Frågan läggs i ``session_state["pending_question"]`` eftersom
    ``st.chat_input`` inte kan förifyllas; nästa körning skickar den som en
    vanlig fråga. Spåret markeras grävt först när svaret kommit utan fel
    (``pending_lead_id``), så ett misslyckat anrop inte låser spåret."""
    spar = _utredningsspar.get_lead(ss.leads, lead_id)
    if spar is None:
        _log.debug("gräv: spåret %s finns inte i spårlistan", lead_id)
        return
    fraga = str(spar.get("question") or "").strip()
    if not fraga:
        _log.debug("gräv: spåret %s saknar fråga — inget skickas", lead_id)
        return
    ss.pending_question = fraga
    ss.pending_lead_id = lead_id


def _render_lead_card(spar: dict, turn_idx: int) -> None:
    """Ett spårkort: rubrik, varför, belägg och Gräv-knappen."""
    lead_id = int(spar.get("id") or 0)
    with st.container(border=True):
        st.markdown(f"**{_escape_markdown(str(spar.get('title') or ''))}**")
        skal = str(spar.get("why") or "").strip()
        if skal:
            st.markdown(_escape_markdown(skal))
        belagg = spar.get("sources") or []
        if belagg:
            st.markdown(
                " · ".join(_lead_source_markdown(b) for b in belagg),
                unsafe_allow_html=True,
            )
        knapp_nyckel = f"lead_{lead_id}_{turn_idx}"
        if spar.get("status") == _utredningsspar.STATUS_GRAVD:
            st.button("Grävt", key=knapp_nyckel, disabled=True)
        elif lead_id in (ss.get("pending_lead_id"), (ss.get("mcp_live") or {}).get("grav_id")):
            # Frågan körs i den här körningen; en andra klickning skulle avbryta den.
            st.button("Gräver…", key=knapp_nyckel, disabled=True)
        else:
            st.button("Gräv", key=knapp_nyckel, on_click=_grav_spar, args=(lead_id,))


def _render_leads(turn: dict, turn_idx: int) -> None:
    """Rita turens spårkort och motfråga.

    Spåren slås upp med turnens ``lead_ids`` men statusen läses ur
    ``session_state["leads"]`` — status bor bara där, så en knapp aldrig visar
    inaktuell status."""
    spar_lista: list[dict] = []
    for lead_id in turn.get("lead_ids") or []:
        spar = _utredningsspar.get_lead(ss.leads, int(lead_id))
        if spar is not None:
            spar_lista.append(spar)
    motfraga = turn.get("counter_question")
    if not spar_lista and not motfraga:
        return
    if spar_lista:
        st.markdown("**Spår att gräva vidare i**")
        for spar in spar_lista:
            _render_lead_card(spar, turn_idx)
    if motfraga:
        st.info(
            f"**Motfråga:** {_escape_markdown(str(motfraga))}  \n"
            "Svara i chattrutan nedan."
        )


def _render_chat_turn(turn: dict, turn_idx: int) -> None:
    """Rendera en historiktur; assistentturer med centers får grafexpander
    mellan svaret och källorna."""
    with st.chat_message(turn["role"]):
        st.markdown(turn["text"], unsafe_allow_html=True)
        centers = turn.get("centers") or []
        if turn["role"] == "assistant" and show_graph:
            # Lat: grafen (och entitetsextraktionen) byggs först vid öppning.
            known_sources = {source["source"] for source in turn.get("sources") or []}
            centers = _render_answer_graph(
                turn["text"], f"turn_{turn_idx}", known_sources=known_sources
            )
        if turn["role"] == "assistant":
            # Spåren hör till svaret och ritas före pärm/källor. Statusen läses
            # ur session_state, så ett Gräv-klick syns i alla turer där spåret
            # förekommer.
            _render_leads(turn, turn_idx)
            prev_q = ""
            if turn_idx > 0 and ss.chat_history[turn_idx - 1]["role"] == "user":
                prev_q = ss.chat_history[turn_idx - 1]["text"]
            _casebook_ui.render_casebook_save(
                casebook_conn,
                question=prev_q,
                answer=turn["text"],
                mode="mcp",
                backend_name=turn.get("backend_name") or backend_name,
                model=turn.get("model") or backend["model"],
                sources=turn.get("sources") or [],
                centers=centers,
                key=f"chat_casebook_{turn_idx}",
            )
        srcs = turn.get("sources") or []
        if srcs:
            _render_chat_sources(srcs, f"chat_pdf_{turn_idx}")


MAX_OPENAI_HISTORY_TURNS = 20


def _trim_openai_chat_history(ss) -> None:
    """Håll ss.openai_chat_messages begränsad till systempromten plus de
    senaste MAX_OPENAI_HISTORY_TURNS turerna.

    Utan detta växer meddelandelistan (och kostnaden) obegränsat för
    OpenAI-kompatibla backends, som saknar Claude-vägens serverside
    `resume`-kompaktering — en lång utredningssession skulle till sist nå
    modellens kontextgräns. Trunkeringen sker alltid vid en tur-gräns (där en
    ny `role: user`-rad börjar), aldrig mitt i en assistant/tool-sekvens, så
    OpenAI:s krav på att varje `tool`-meddelande följer sin
    `assistant(tool_calls)`-rad aldrig bryts.
    """
    starts = ss.openai_turn_starts
    if len(starts) <= MAX_OPENAI_HISTORY_TURNS:
        return
    cutoff = starts[-MAX_OPENAI_HISTORY_TURNS]
    system_msg = ss.openai_chat_messages[0]
    ss.openai_chat_messages = [system_msg] + ss.openai_chat_messages[cutoff:]
    removed = cutoff - 1
    ss.openai_turn_starts = [s - removed for s in starts[-MAX_OPENAI_HISTORY_TURNS:]]


def _log_registrerade_spar(proposal: dict, lead_ids: list[int]) -> None:
    """Debugrad: föreslagna mot registrerade spår och vad som filtrerades bort.

    ``register_leads`` tar bort spår vars belägg aldrig setts i ett verktygssvar;
    orsaken skrivs ut så en tom spårlista går att förklara i efterhand."""
    foreslagna = proposal.get("leads") or []
    registrerade: set[str] = set()
    for lead_id in lead_ids:
        spar = _utredningsspar.get_lead(ss.leads, lead_id)
        registrerade.add(
            _utredningsspar.title_key(str((spar or {}).get("title") or ""))
        )
    bortfiltrerade = [
        str(spar.get("title") or "")
        for spar in foreslagna
        if _utredningsspar.title_key(str(spar.get("title") or "")) not in registrerade
    ]
    _log.debug(
        "utredningsläget: %d spår föreslagna, %d registrerade; bortfiltrerade "
        "(belägg som inte setts i verktygssvaren): %s",
        len(foreslagna),
        len(lead_ids),
        ", ".join(bortfiltrerade) or "inga",
    )


def _render_mcp_tab(settings: dict[str, Any]) -> None:
    """Utredningsläget: modellen söker autonomt med MCP-verktygen och minns
    tidigare frågor i konversationen (Claude via ``resume``, OpenAI-kompatibla
    via meddelandehistoriken). Sökvalen kommer från sidofältet.

    Historiken, frågerutan och turens appendning är gemensamma för båda
    backendvägarna; bara själva anropet skiljer sig. Det håller Gräv-frågan
    (``pending_question``) och spårregistreringen på ett enda ställe."""
    _info, _new = st.columns([4, 1])
    with _info:
        st.caption(
            "Modellen söker själv i arkivet och minns tidigare frågor i "
            "konversationen."
        )
    with _new:
        if st.button("Ny konversation", use_container_width=True):
            _cancel_answer("mcp_live")
            st.session_state.chat_history = []
            st.session_state.mcp_session_id = None
            st.session_state.openai_chat_messages = []
            st.session_state.openai_turn_starts = []
            # Spåren och de kända källorna hör till konversationen: annars läcker
            # gamla spår in i nästa utredning, och en väntande Gräv-fråga skickas
            # som första fråga i den nya.
            st.session_state.leads = []
            st.session_state.lead_sources = set()
            st.session_state.pending_question = None
            st.session_state.pending_lead_id = None
            # Rensa graf-state per tur så en ny konversations tur N inte ärver
            # utfällda noder från den gamla.
            for k in [k for k in st.session_state if k.startswith("turn_")]:
                del st.session_state[k]
            st.rerun()

    # Chatt-läge: rendera historiken först, sedan st.chat_input nederst.
    for turn_idx, turn in enumerate(ss.chat_history):
        _render_chat_turn(turn, turn_idx)

    chat_q = st.chat_input("Ställ en fråga till utredningsassistenten…",
                           disabled=bool(ss.mcp_live))
    if ss.mcp_live:
        with st.chat_message("assistant"):
            _finish_mcp_turn()
        st.rerun()
    grav_id: int | None = None
    if chat_q and chat_q.strip():
        # En skriven fråga går före en köad Gräv-fråga, som då släpps.
        ss.pending_question = None
        ss.pending_lead_id = None
    else:
        # Gräv-klicket: st.chat_input kan inte förifyllas, så frågan köades i
        # session_state. Den tas bort *före* anropet — annars skickar nästa
        # rerun samma fråga en gång till. Nyckeln läggs tillbaka som None så
        # session_state alltid har en tydlig "inget väntar"-markör.
        chat_q = ss.pop("pending_question", None)
        ss.pending_question = None
        grav_id = ss.pop("pending_lead_id", None)
        ss.pending_lead_id = None
    if not (chat_q and chat_q.strip()):
        return
    chat_q = chat_q.strip()

    ss.chat_history.append({"role": "user", "text": chat_q, "sources": []})
    # Spårsammanfattningen går med till modellen (så grävda spår inte föreslås
    # igen och öppna spår kan återknytas) men visas aldrig i chatten:
    # chat_history bär bara operatörens egen text.
    # Spåret som grävs nu står som grävt i sammanfattningen, annars föreslår
    # modellen det igen i samma svar.
    sammanfattning = _utredningsspar.summary(
        [
            dict(spar, status=_utredningsspar.STATUS_GRAVD)
            if grav_id is not None and spar.get("id") == grav_id
            else spar
            for spar in ss.leads
        ]
    )
    modellfraga = f"{sammanfattning}\n\n{chat_q}" if sammanfattning else chat_q
    info: dict[str, Any] = {"grav_id": grav_id, "kind": backend["kind"],
                            "backend_name": backend_name, "model": backend["model"]}
    if backend["kind"] == "claude":
        resume_id = ss.mcp_session_id
        ss.mcp_live = _start_answer(
            lambda live: stream_mcp_to_string(modellfraga, resume_id, backend, settings, live),
            **info)
    else:
        if not ss.openai_chat_messages:
            ss.openai_chat_messages.append({"role": "system", "content": mcp_prompt()})
        messages = ss.openai_chat_messages
        ss.openai_turn_starts.append(len(messages))
        messages.append({"role": "user", "content": modellfraga})
        ss.mcp_live = _start_answer(
            lambda live: stream_openai_mcp_to_string(backend, messages, settings, live), **info)
    st.rerun()


def _finish_mcp_turn() -> None:
    """Vänta in det pågående utredningssvaret och lägg det i historiken."""
    status_box = st.status("Söker i arkivet…", expanded=True)
    pending = _follow_answer("mcp_live", st.empty(), status_box)
    grav_id = pending["grav_id"]
    try:
        raw, new_id, proposal, tool_sources, ok = pending["live"].result()
    except Exception as exc:  # noqa: BLE001 — frågan ska få ett svar i historiken
        log_error("ask.mcp", pending["model"], str(exc))
        raw, new_id, ok = f"*Fel i utredningsläget: {exc}*", None, False
        proposal, tool_sources = {"leads": [], "counter_question": None}, set()
    answer = _finish_answer(raw, tool_sources) if ok else _html.escape(raw, quote=False)
    if pending["kind"] == "claude":
        ss.mcp_session_id = new_id

    # Beläggen kontrolleras mot alla källor som setts i verktygssvar under
    # konversationen. Ett återanvänt spår behåller sina första belägg — de slås
    # inte ihop med senare förekomsters.
    ss.lead_sources |= tool_sources
    if grav_id is not None:
        if ok:
            _utredningsspar.mark_dug(ss.leads, grav_id)
        else:
            _log.debug(
                "gräv: anropet för spåret %s misslyckades — spåret lämnas föreslaget",
                grav_id,
            )
    turn_index = len(ss.chat_history)
    lead_ids = _utredningsspar.register_leads(
        ss.leads,
        proposal.get("leads") or [],
        turn=turn_index,
        known_sources=ss.lead_sources,
    )
    _log_registrerade_spar(proposal, lead_ids)
    ss.chat_history.append(
        {
            "role": "assistant",
            "text": answer,
            "sources": extract_cited_sources(answer, tool_sources),
            "centers": [],
            "backend_name": pending["backend_name"],
            "model": pending["model"],
            "lead_ids": lead_ids,
            "counter_question": proposal.get("counter_question"),
        }
    )
    if pending["kind"] != "claude":
        _trim_openai_chat_history(ss)


class _AnswerState:
    """Ett läges fråga, träffar och svar i ``session_state``, med eget prefix.

    RAG och jämförelsen delar kropp men inte svar: byter man läge ligger det
    andra lägets svar kvar."""

    def __init__(self, prefix: str) -> None:
        object.__setattr__(self, "prefix", prefix)
        for name, value in (("question", ""), ("hits", None), ("answer", ""),
                            ("answer_centers", []), ("answer_backend_name", ""),
                            ("answer_model", ""), ("rerank_metrics", None), ("rag_live", None)):
            ss.setdefault(prefix + name, value)

    def __getattr__(self, name: str) -> Any:
        return ss[self.prefix + name]

    def __setattr__(self, name: str, value: Any) -> None:
        ss[self.prefix + name] = value


def _render_rag_tab(settings: dict[str, Any], *, compare: bool = False) -> None:
    """RAG-läget: en fråga, fast pipeline, ett svar. Jämförelsen (``compare``)
    är samma flöde med en instruktion som letar motstridiga uppgifter.

    Sökinställningarna ritas i sidofältet (bara när det här läget är valt) och
    kommer in färdiga via ``settings``."""
    reranker_mode: str = settings["reranker_mode"]
    top_k: int = settings["top_k"]
    top_n: int = settings["top_n"]
    selected_facets: list[str] = settings["selected_facets"]
    facet_to_name: dict[str, str] = settings["facet_to_name"]
    fuzzy_on: bool = settings["fuzzy_on"]
    fuzzy_threshold: float = settings["fuzzy_threshold"]

    prefix = "jmf_" if compare else ""
    state = _AnswerState(prefix)
    live_key = f"{prefix}rag_live"
    if compare:
        st.caption("AI:n ställer källorna mot varandra och visar var de säger emot varandra.")
    with st.form(f"{prefix}ask"):
        q = st.text_input(
            "Ämne att jämföra källorna kring" if compare else "Din fråga",
            placeholder="Vart sprang gärningsmannen efter skotten?" if compare
            else "Vem är Stig Engström?")
        submitted = st.form_submit_button("Jämför" if compare else "Fråga", type="primary")

    if submitted and q.strip():
        _cancel_answer(live_key)
        state.question = q
        with st.status("Söker i indexet…", expanded=False) as status:
            # Facetter prefiltrerar vektorsökningen så dokument utanför ofiltrerade
            # topp-K ändå kan ytas; samla valda entiteters stems först.
            facet_stems: set[str] = set()
            if selected_facets:
                facet_index = _load_facet_index()
                for _label in selected_facets:
                    facet_stems |= facet_index.get(
                        facet_to_name[_label].casefold(), set()
                    )
                status.update(label="Söker bland valda entiteters dokument…")
            handelse = settings.get("handelse", "")
            uppslag = settings.get("uppslag", "")
            if handelse or uppslag:
                from ontologi.graph_tools import GraphUnavailable, stems_for_filter

                try:
                    ontologi_stems = stems_for_filter(handelse=handelse, uppslag=uppslag)
                except GraphUnavailable:
                    _log.warning("RAG: grafen svarade inte för händelse=%r uppslag=%r", handelse, uppslag)
                    st.warning("Filtret kunde inte användas (kunskapsgrafen svarar inte).")
                else:
                    if ontologi_stems is not None:
                        facet_stems = (facet_stems & ontologi_stems
                                       if selected_facets else ontologi_stems)
                        _log.debug("RAG: händelse=%r uppslag=%r ger %d dokument efter facetter",
                                   handelse, uppslag, len(facet_stems))
                        if not facet_stems:
                            status.update(
                                label="Inga dokument matchar filtret — ta bort händelse- eller uppslagsfiltret.",
                                state="error",
                            )
                            state.hits, state.answer, state.rerank_metrics = None, "", None
                            return
                        status.update(label="Söker bland dokument som matchar filtret…")
            where = _facets.sources_where_clause(facet_stems)
            hits = search(table, embed_model, q, top_k, where=where)
            corrected = _spelling.open_table(
                lancedb.connect(str(ROOT / "generated" / "lancedb")))
            if corrected is not None:
                hits = _interleave_hits(hits, search_misspelled(
                    corrected, q, MISSPELLED_HITS, where=where))
            if fuzzy_on:
                status.update(label="Lägger till OCR-toleranta träffar…")
                rows, index = _load_fuzzy_corpus()
                fuzzy_hits = _search_fuzzy.fuzzy_search(
                    rows, q, index=index, top_k=top_k, threshold=fuzzy_threshold
                )
                if facet_stems:
                    fuzzy_hits = _facets.filter_hits_by_stems(fuzzy_hits, facet_stems)
                hits = _interleave_hits(hits, fuzzy_hits)
            if not hits:
                if selected_facets:
                    status.update(
                        label="Inga träffar bland de valda entiteterna — ta bort "
                        "en facett eller höj top-K",
                        state="error",
                    )
                else:
                    status.update(label="Inga träffar", state="error")
                state.hits, state.answer, state.rerank_metrics = None, "", None
                return  # avbryt bara den här fliken, inte chatten
            state.rerank_metrics = None
            if reranker_mode == "bge":
                status.update(label="Omrankar med BGE…")
                started = time.perf_counter()
                hits = rerank(q, hits, len(hits))
                state.rerank_metrics = {
                    "name": "BGE",
                    "model": RERANK_MODEL,
                    "seconds": time.perf_counter() - started,
                    "local": True,
                }
            elif reranker_mode == "jev":
                status.update(label="Omrankar med Jev via OpenRouter…")
                try:
                    hits, state.rerank_metrics = rerank_jev(q, hits, len(hits))
                except (RuntimeError, ValueError) as exc:
                    log_error("ask.rerank_jev", q[:80], str(exc))
                    status.update(label=f"Jev-rerankingen misslyckades: {exc}", state="error")
                    state.hits, state.answer, state.rerank_metrics = None, "", None
                    return
            else:
                state.rerank_metrics = {"name": "Ingen"}
            found = len(hits)
            hits = collapse_duplicates(hits, top_n)
            _log.debug("RAG: %d träffar blev %d olika texter, %d kopior hänvisas", found,
                       len(hits), sum(len(h["also_in"]) for h in hits))
            status.update(
                label=f"Hittade {len(hits)} relevanta chunks", state="complete"
            )
        state.hits, state.answer, state.answer_centers = hits, "", []
        state.answer_backend_name = backend_name
        state.answer_model = backend["model"]
        cfg = {**backend, "compare": compare}
        state.rag_live = _start_answer(lambda live: stream_to_string(hits, q, cfg, live))

    if not state.hits:
        return
    st.markdown(f"**{_escape_markdown(state.question)}**")
    if state.rerank_metrics:
        st.caption(format_rerank_metrics(state.rerank_metrics))
    if state.rag_live:
        stream_slot = st.empty()
        stream_slot.markdown(_THINKING_HTML, unsafe_allow_html=True)
        _render_rag_sources(state.hits, f"{prefix}sub")
        pending = _follow_answer(live_key, stream_slot)
        try:
            state.answer = _finish_answer(pending["live"].result(), hit_sources(state.hits))
        except Exception as exc:  # noqa: BLE001 — källorna ska synas även utan svar
            log_error("ask.rag", state.answer_model, str(exc))
            state.answer = f"*Fel vid anrop till {state.answer_model}: {_html.escape(str(exc))}*"
        st.rerun()

    st.markdown(state.answer, unsafe_allow_html=True)
    if show_graph:
        # Lat: entitetsextraktionen körs först när användaren öppnar grafen.
        state.answer_centers = _render_answer_graph(
            state.answer, f"{prefix}rag", known_sources=hit_sources(state.hits)
        )
    _casebook_ui.render_casebook_save(
        casebook_conn,
        question=f"Jämförelse: {state.question}" if compare else state.question,
        answer=state.answer,
        mode="jämförelse" if compare else "rag",
        backend_name=state.answer_backend_name,
        model=state.answer_model,
        sources=state.hits,
        centers=state.answer_centers,
        key=f"{prefix}rag_cached",
    )
    _render_rag_sources(state.hits, f"{prefix}cached")


# Bara den valda lägeskroppen ritas (lägesväljaren högst upp sparar valet).
# Sökvalen följer med in i kroppen — de ägs av sidofältet.
if mode == MODE_MCP:
    _render_mcp_tab(sokval)
else:
    _render_rag_tab(sokval, compare=mode == MODE_COMPARE)
