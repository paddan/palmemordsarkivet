"""Streamlit-sida: manuell sökverkstad för att granska träffar utan LLM-anrop."""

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
from search_workbench import hit_excerpt, hit_key, hit_title  # noqa: E402
from web_log import get_logger  # noqa: E402

LOG = get_logger("sokverkstad")

st.set_page_config(page_title="Palmemordsarkivet — Sökverkstad", layout="wide")
_casebook_ui.render_page_header("Sökverkstad", "Granska träffar innan du låter AI formulera ett svar")
_casebook_ui.render_pdf_opener(ROOT)


@st.cache_resource(show_spinner="Laddar sökindex och embedding-modell…")
def load_index():
    """Ladda LanceDB-tabellen och embedding-modellen en gång per process."""
    db = lancedb.connect(str(ROOT / "generated" / "lancedb"))
    return db.open_table(TABLE), SentenceTransformer(EMBED_MODEL)


casebook_conn = _casebook_ui.state_conn()

with st.sidebar:
    st.header("Sök")
    query = st.text_input("Sökfråga")
    do_hybrid = st.toggle("Hybrid/BM25", value=True)
    do_rerank = st.toggle("Reranka", value=True)
    top_k = st.slider("Top-K", 5, 50, 20)
    top_n = st.slider("Top-N", 1, 15, 8)
    run_search = st.button("Sök", type="primary", use_container_width=True)

_casebook_ui.stop_without_index(
    _table_exists(lancedb.connect(str(ROOT / "generated" / "lancedb")), TABLE), "sokverkstad"
)
table, embed_model = load_index()
rows = table.count_rows()
_casebook_ui.show_empty_index_notice(rows, "sokverkstad")
st.caption(f"Index: {rows:,} chunks".replace(",", " "))

if run_search:
    clean_query = query.strip()
    if not clean_query:
        st.warning("Skriv en sökfråga först.")
    else:
        with st.spinner("Söker i arkivet…"):
            hits = (search_hybrid(table, embed_model, clean_query, top_k) if do_hybrid
                    else search(table, embed_model, clean_query, top_k))
            hits = rerank(clean_query, hits, top_n) if do_rerank else hits[:top_n]
        LOG.debug("Sökverkstad: hybrid=%s rerank=%s top_k=%d top_n=%d träffar=%d",
                  do_hybrid, do_rerank, top_k, top_n, len(hits))
        st.session_state["search_workbench_hits"] = hits
        st.session_state["search_workbench_query"] = clean_query

hits = st.session_state.get("search_workbench_hits", [])
saved_query = st.session_state.get("search_workbench_query", "")

if not hits:
    st.info("Kör en sökning i sidofältet för att granska träffarna.")
else:
    st.subheader(f"Träffar för: {saved_query}")
    for i, hit in enumerate(hits):
        with st.container(border=True):
            st.markdown(f"**{hit_title(hit)}**".replace("$", "\\$"))
            # Arkivtext: ren text, så att Markdown och $ i OCR:en aldrig tolkas.
            st.text(hit_excerpt(hit))
            _casebook_ui.render_source_cards(
                ROOT,
                [hit],
                casebook_conn,
                key_prefix=f"workbench_{i}_{hit_key(hit)}",
            )
