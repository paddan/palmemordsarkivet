"""Omaskning — granska LLM-härledda förslag till innehåll bakom [MASKAD].

Allt här är ett hypoteslager: förslag och godkännanden ändrar aldrig källtexten,
sökindexet, grafen eller MCP/RAG-svaren. Godkända förslag visas även som en
separat ruta i läsvyn.
"""

from __future__ import annotations

import html
import sys
from pathlib import Path
from urllib.parse import urlsplit

import streamlit as st

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import casebook_ui as _casebook_ui  # noqa: E402
import db  # noqa: E402
import redactions as _redactions  # noqa: E402
from citations import reader_params  # noqa: E402
from web_log import get_logger  # noqa: E402

LOG = get_logger("omaskning")
READER = "sidor/10_Läs.py"
MASK = _redactions.MASK_TOKEN
STATUS_LABELS = {
    "all": "Alla",
    "pending": "Att granska",
    "accepted": "Godkända",
    "rejected": "Avvisade",
    "no_suggestion": "Utan förslag",
}
SUGGESTION_STATUS_LABELS = {
    "pending": "att granska",
    "accepted": "Godkänd",
    "rejected": "Avvisad",
    "superseded": "ersatt",
}

st.set_page_config(page_title="Palmemordsarkivet — Omaskning", layout="wide")
_casebook_ui.render_page_header(
    "Omaskning",
    "granska LLM-härledda förslag till innehåll bakom maskeringar — "
    "källtexten ändras aldrig",
)
conn = _casebook_ui.state_conn()
counts = db.unmask_counts(conn)
st.markdown(
    f"**{counts['targets']} maskeringar** · {counts['pending']} att granska · "
    f"{counts['accepted']} godkända · {counts['rejected']} avvisade · "
    f"{counts['no_suggestion']} utan förslag"
)
st.caption(
    "Ett godkännande gäller bara hypoteslagret. Förslaget visas som en märkt hypotes "
    "i den här vyn och i läsvyn — aldrig som källtext eller arkivbelägg."
)

f1, f2, f3 = st.columns([1.4, 1.6, 3])
with f1:
    status_label = st.selectbox(
        "Visa", list(STATUS_LABELS), key="omask_filter_status",
        format_func=lambda value: STATUS_LABELS[value],
    )
all_targets = db.list_unmask_targets(conn)
doc_options = [""] + sorted({str(t["pdf_stem"]) for t in all_targets})
with f2:
    pdf_stem = st.selectbox(
        "Dokument", doc_options, key="omask_filter_doc",
        format_func=lambda value: value or "Alla dokument",
    )
with f3:
    query = st.text_input("Sök i sammanhang och förslag", key="omask_filter_q").strip()

try:
    items = db.list_unmask_review_items(
        conn,
        status="" if status_label == "all" else status_label,
        pdf_stem=pdf_stem,
        query=query,
    )
except ValueError as exc:
    LOG.warning("omaskning: ogiltigt filter %r: %s", status_label, exc)
    items = []
    st.warning("Filtret kunde inte läsas och ignorerades.")

if not items:
    st.info("Inga maskeringar matchar filtret.")
else:
    for item in items:
        stem = str(item["pdf_stem"])
        page = int(item["page_num"])
        mask_index = int(item["mask_index"])
        with st.container(border=True):
            st.markdown(
                f"**{html.escape(stem)}** · Sida {page} · maskering {mask_index}"
            )
            before = html.escape(str(item.get("context_before") or ""))
            after = html.escape(str(item.get("context_after") or ""))
            st.markdown(
                f'<div class="omask-kontext">{before}'
                f'<mark style="padding:0 3px;font-weight:600;">{html.escape(MASK)}</mark>'
                f"{after}</div>",
                unsafe_allow_html=True,
            )
            st.page_link(
                READER, label="Öppna sidan i läsvyn",
                query_params={**reader_params(stem, page), "find": MASK},
            )
            suggestions = item.get("suggestions") or []
            if not suggestions:
                last = item.get("last_result")
                if last:
                    reason = str(last.get("reason") or "").strip()
                    status = str(last.get("status") or "")
                    st.caption(
                        f"Inget förslag sparat ({status})"
                        + (f": {reason}" if reason else "")
                    )
            for suggestion in suggestions:
                sid = int(suggestion["id"])
                status_now = str(suggestion["status"])
                status_text = SUGGESTION_STATUS_LABELS.get(status_now, status_now)
                st.markdown(
                    f"**Förslag ({html.escape(status_text)}):** "
                    f"{html.escape(str(suggestion['varde']))}"
                )
                st.caption(
                    f"{suggestion['kategori']} · säkerhet {suggestion['sakerhet']} · "
                    f"{status_text}"
                )
                st.markdown(html.escape(str(suggestion.get("motivering") or "")))
                for evidence in suggestion.get("evidence") or []:
                    if evidence.get("typ") == "arkiv":
                        source = str(evidence.get("source") or "")
                        ev_page = evidence.get("page")
                        citat = str(evidence.get("citat") or "")
                        st.markdown(
                            "Arkivbelägg: "
                            f"{html.escape(source)}, Sida {ev_page}: "
                            f"”{html.escape(citat)}”"
                        )
                        if source and ev_page:
                            st.page_link(
                                READER,
                                label=f"Visa {source}, sida {ev_page}",
                                query_params=reader_params(source, int(ev_page)),
                            )
                    elif evidence.get("typ") == "webb":
                        url = str(evidence.get("url") or "")
                        titel = str(evidence.get("titel") or "")
                        utdrag = str(evidence.get("utdrag") or "")
                        domain = urlsplit(url).netloc or url
                        st.markdown(
                            f"[webbkälla: {html.escape(domain)}, {html.escape(titel)}]"
                            f"({url}) — internetmaterial, inte arkivbelägg. "
                            f"{html.escape(utdrag)}"
                        )
                c_yes, c_no = st.columns([1, 1])
                with c_yes:
                    if st.button("Godkänn", key=f"omask_accept_{sid}"):
                        db.set_unmask_suggestion_status(conn, sid, "accepted")
                        LOG.debug("omaskning: förslag %s godkänt", sid)
                        st.rerun()
                with c_no:
                    if st.button("Avvisa", key=f"omask_reject_{sid}"):
                        db.set_unmask_suggestion_status(conn, sid, "rejected")
                        LOG.debug("omaskning: förslag %s avvisat", sid)
                        st.rerun()

runs = db.list_unmask_runs(conn, limit=10)
if runs:
    st.markdown("#### Senaste körningar")
    for run in runs:
        st.caption(
            f"#{run['id']} · {run['profile']} ({run['model']}) · {run['status']} · "
            f"{run['selected_targets']} valda · {run['suggestions']} förslag · "
            f"{run['errors']} fel · {run['web_searches']} webbsökningar"
        )