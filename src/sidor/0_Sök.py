"""Sök — en sökruta för hela arkivet: dokumenttitlar och text, utan LLM.

Textsökningen är hybrid (betydelse + ord) med omrankning, och kopior slås ihop.
Titel- och textträffar vägs ihop till en lista där varje dokument står en gång.
Varje träff öppnas på sin sida i läsvyn. Frågan ligger i adressen (``?q=``).
"""

from __future__ import annotations

import sys
from pathlib import Path

import lancedb
import streamlit as st
from sentence_transformers import SentenceTransformer

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "rag"))

from ask import EMBED_MODEL, TABLE, rerank, search, search_hybrid  # noqa: E402
from ingest import _table_exists  # noqa: E402

import casebook_ui as _casebook_ui  # noqa: E402
import db  # noqa: E402
import page_review as _page_review  # noqa: E402
import redactions as _redactions  # noqa: E402
import spelling as _spelling  # noqa: E402
from citations import reader_params  # noqa: E402
from duplicates import collapse_duplicates  # noqa: E402
from search_workbench import (  # noqa: E402
    group_by_document,
    marked_excerpt,
    match_reason,
    spelling_variants,
    title_matches,
)
from web_log import get_logger  # noqa: E402

LOG = get_logger("sok")
READER = "sidor/10_Läs.py"
HITS_PER_DOC = 3
LIST_LENGTH = 50
MASKED_WHERE = f"text LIKE '%{_redactions.MASK_TOKEN}%'"

st.set_page_config(page_title="Palmemordsarkivet — Sök", layout="wide")
_casebook_ui.render_page_header("Sök", "titlar och text i hela arkivet")
root: Path = _page_review.PROJECT_ROOT
conn = _casebook_ui.state_conn()


@st.cache_resource(show_spinner="Laddar sökindex och embedding-modell…")
def _load_index():
    """LanceDB-tabellen och embedding-modellen, en gång per process."""
    index = lancedb.connect(str(ROOT / "generated" / "lancedb"))
    return index.open_table(TABLE), SentenceTransformer(EMBED_MODEL)


@st.cache_data(ttl=60, show_spinner=False)
def _labels(root: Path) -> dict[str, str]:
    conn = db.connect()
    try:
        labels: dict[str, str] = _page_review.document_labels(conn, root)
    finally:
        conn.close()
    return labels


@st.cache_data(ttl=300, show_spinner="Räknar maskeringar…")
def _most_redacted(root: Path) -> list[dict]:
    conn = db.connect()
    try:
        rows: list[dict] = _redactions.documents_by_redaction(conn)
    finally:
        conn.close()
    return rows


def _reader_link(source: str, label: str, page: int | None = None, find: str = "") -> None:
    st.page_link(READER, label=label.replace("$", "\\$"), icon=":material/menu_book:",
                 query_params={**reader_params(source, page), **({"find": find} if find else {})})


# --- Sökrutan ---------------------------------------------------------------------
# Streamlit glömmer widgetvärden vid sidbyte; det senaste sökvalet speglas därför.
saved = st.session_state.setdefault(
    "sok_sparad", {"q": "", "mask": False, "hybrid": True, "rerank": True, "k": 50, "n": 10})
if "sok_q" not in st.session_state:
    st.session_state["sok_q"] = st.query_params.get("q") or saved["q"]
for name in ("mask", "hybrid", "rerank", "k", "n"):
    st.session_state.setdefault(f"sok_{name}", saved[name])

c_query, c_mask = st.columns([5, 1.4], vertical_alignment="bottom")
query = c_query.text_input("Sök i arkivet", key="sok_q",
                           placeholder="Namn, plats, händelse eller dokumentnummer").strip()
masked = c_mask.toggle("Bara maskerat", key="sok_mask",
                       help="Bara textavsnitt där något är svärtat. Utan sökord visas "
                            "dokumenten med flest maskeringar.")
with st.expander("Avancerat"):
    c1, c2, c3, c4 = st.columns(4, vertical_alignment="bottom")
    hybrid = c1.toggle("Sök även på exakta ord", key="sok_hybrid")
    do_rerank = c2.toggle("Omranka träffarna", key="sok_rerank")
    top_k = c3.slider("Kandidater", 10, 100, key="sok_k")
    top_n = c4.slider("Dokument att visa", 5, 30, key="sok_n")
st.session_state["sok_sparad"] = {"q": query, "mask": masked, "hybrid": hybrid,
                                  "rerank": do_rerank, "k": top_k, "n": top_n}
if query:
    st.query_params["q"] = query
else:
    st.query_params.clear()

labels = _labels(root)

if not query:
    if masked:
        for doc in _most_redacted(root)[:LIST_LENGTH]:
            c_doc, c_count = st.columns([5, 1.4], vertical_alignment="center")
            with c_doc:
                _reader_link(doc["pdf_stem"], labels.get(doc["pdf_stem"], doc["pdf_stem"]),
                             find=_redactions.MASK_TOKEN)
            c_count.caption(f"{doc['redactions']} maskeringar")
    st.stop()

# Arkivet stavar samma namn olika (Jeppson/Jeppsson): sök på alla stavningar.
variants = spelling_variants(query, [f"{label} {stem}" for stem, label in labels.items()])
full_query = " ".join([query, *variants])
if variants:
    st.caption(f"Söker även på: {', '.join(variants)}")

# --- Sökningen --------------------------------------------------------------------------
_casebook_ui.stop_without_index(
    _table_exists(lancedb.connect(str(ROOT / "generated" / "lancedb")), TABLE), "sok")
settings = (full_query, masked, hybrid, do_rerank, top_k, top_n)
if st.session_state.get("sok_settings") != settings:
    table, model = _load_index()
    _casebook_ui.show_empty_index_notice(table.count_rows(), "sok")
    with st.spinner("Söker i arkivet…"):
        where = MASKED_WHERE if masked else None
        # Öppnas varje gång: tabellen byggs om helt vid indexering.
        corrected = _spelling.open_table(
            lancedb.connect(str(ROOT / "generated" / "lancedb"))) if hybrid else None
        found = (search_hybrid if hybrid else search)(
            table, model, full_query, top_k, where=where,
            **({"corrected": corrected} if corrected is not None else {}))
        if do_rerank and found:
            found = rerank(full_query, found, len(found))
        hits = collapse_duplicates(found, len(found))
    LOG.debug("sökning: hybrid=%s rerank=%s maskerat=%s kandidater=%d träffar=%d",
              hybrid, do_rerank, masked, len(found), len(hits))
    st.session_state["sok_hits"] = hits
    st.session_state["sok_settings"] = settings

# --- Träffarna: varje dokument en gång, med sina textavsnitt ------------------------------
titles = [] if masked else title_matches(query, labels)
docs = group_by_document(st.session_state["sok_hits"], titles)
c_count, c_graph = st.columns([5, 1.4], vertical_alignment="center")
c_count.markdown(f"**{len(docs)} dokument**" if docs else "Inga träffar.")
with c_graph:
    st.page_link("sidor/3_Graf.py", label="Sök i grafen", icon=":material/hub:",
                 query_params={"q": query})


def _render_document(doc: dict, number: int) -> None:
    stem = doc["stem"]
    title = labels.get(stem, stem)
    with st.container(border=True):
        c_title, c_mark = st.columns([6, 1], vertical_alignment="center")
        first: dict = doc["hits"][0] if doc["hits"] else {"source": f"{stem}.txt", "page": 1}
        with c_title:
            page = f", sida {first['page']}" if doc["hits"] else ""
            _reader_link(stem, f"{title}{page}", first["page"])
        with c_mark:
            _casebook_ui.bookmark_source_button(
                conn, {**first, "titel": title}, f"sok_mark_{number}")
        st.caption(match_reason(doc, full_query))
        for i, hit in enumerate(doc["hits"][:HITS_PER_DOC]):
            if i:
                _reader_link(stem, f"Sida {hit['page']}", hit["page"])
            # Escapad arkivtext i ett HTML-block, så att Markdown inte tolkas;
            # $ som entitet, annars läser Streamlit LaTeX.
            excerpt = marked_excerpt(hit, full_query).replace("$", "&#36;")
            st.markdown(f"<div>{excerpt}</div>", unsafe_allow_html=True)
        if len(doc["hits"]) > HITS_PER_DOC:
            st.caption(f"Ytterligare {len(doc['hits']) - HITS_PER_DOC} sidor i dokumentet.")
        copies = {(c["source"], c["page"]): c
                  for hit in doc["hits"][:HITS_PER_DOC] for c in hit.get("also_in") or []}
        if copies:
            with st.popover(f"Finns även på {len(copies)} andra ställen" if len(copies) > 1
                            else "Finns även på ett annat ställe"):
                for copy in copies.values():
                    other = str(copy["source"]).removesuffix(".txt")
                    note = " (annan maskering)" if copy.get("other_masking") else ""
                    _reader_link(other, f"{labels.get(other, other)}, sida {copy['page']}{note}",
                                 copy["page"])


for number, doc in enumerate(docs[:top_n]):
    _render_document(doc, number)
if len(docs) > top_n:
    with st.expander(f"Visa {min(len(docs), LIST_LENGTH) - top_n} dokument till"):
        for number, doc in enumerate(docs[top_n:LIST_LENGTH], start=top_n):
            _render_document(doc, number)
