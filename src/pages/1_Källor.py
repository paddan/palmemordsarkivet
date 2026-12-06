"""Streamlit-sida för att bläddra, söka och bokmärka källdokument."""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import archive_browser as _archive_browser  # noqa: E402
import casebook_ui as _casebook_ui  # noqa: E402
from web_log import get_logger  # noqa: E402

LOG = get_logger("kallor")


@st.cache_data(ttl=30, show_spinner=False)
def _load_documents(root: Path) -> list[_archive_browser.DocumentRecord]:
    documents: list[_archive_browser.DocumentRecord] = _archive_browser.iter_documents(root)
    return documents


st.set_page_config(page_title="Palmemordsarkivet — Källor", layout="wide")
_casebook_ui.render_page_header("Källor", "Bläddra, sök och bokmärk dokument utan att fråga AI först")
_casebook_ui.render_pdf_opener(ROOT)

conn = _casebook_ui.state_conn()
documents = _load_documents(ROOT)

query = st.text_input("Sök dokument", placeholder="Nr, titel eller filnamn")
limit = st.slider("Antal träffar", 10, 200, 50, step=10)
filtered = _archive_browser.filter_documents(documents, query)
LOG.debug("Källor: dokument=%d träffar=%d sökning=%r", len(documents), len(filtered), query)
st.caption(f"Visar {min(len(filtered), limit)} av {len(filtered)} träffar "
           f"({len(documents)} dokument totalt)")

if not documents:
    st.info("Inga OCR-textdokument hittades i generated/text.")
elif not filtered:
    st.info("Inga dokument matchar sökningen.")
else:
    for i, record in enumerate(filtered[:limit]):
        with st.container(border=True):
            st.subheader(record.title)
            st.caption(record.source)
            preview = _archive_browser.read_preview(record.text_path)
            if preview:
                # Arkivtext: ren text, så att Markdown och $ i OCR:en aldrig tolkas.
                st.text(preview)
            else:
                st.caption("Ingen textförhandsvisning finns.")

            _casebook_ui.render_source_cards(
                ROOT,
                [{
                    "source": record.source,
                    "page": None,
                    "nr": record.nr,
                    "title": record.title,
                }],
                conn,
                key_prefix=f"kallor_{i}",
            )
