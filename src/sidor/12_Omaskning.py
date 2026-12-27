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
# Arkivet har över 170 000 maskeringar. Ritas alla blir körningen aldrig klar, och då
# når varken klick eller filterbyten fram.
PAGE_SIZE = 20
STATUS_LABELS = {
    "pending": "Att granska",
    "accepted": "Godkända",
    "rejected": "Avvisade",
    "no_suggestion": "Utan förslag",
    "all": "Alla",
}
SUGGESTION_STATUS_LABELS = {
    "pending": "att granska",
    "accepted": "Godkänd",
    "rejected": "Avvisad",
    "superseded": "ersatt",
}


def _first_page() -> None:
    st.session_state["omask_page"] = 1


def _go_to(page: int) -> None:
    st.session_state["omask_page"] = page


def _review(suggestion_id: int, status: str) -> None:
    """Spara beslutet före omritningen, så att räknare och lista stämmer direkt.

    Egen anslutning: återanropet kan köras i en annan tråd än den som ritade sidan.
    """
    own_conn = _casebook_ui.state_conn()
    try:
        found = db.set_unmask_suggestion_status(own_conn, suggestion_id, status)
    finally:
        own_conn.close()
    LOG.debug("omaskning: förslag %s → %s (raden fanns: %s)", suggestion_id, status, found)
    if found:
        st.toast("Förslaget är godkänt." if status == "accepted" else "Förslaget är avvisat.")
    else:
        st.toast("Förslaget finns inte längre — inget sparades.")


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
        on_change=_first_page,
        format_func=lambda value: STATUS_LABELS[value],
    )
doc_options = ["", *db.list_unmask_target_stems(conn)]
with f2:
    pdf_stem = st.selectbox(
        "Dokument", doc_options, key="omask_filter_doc",
        on_change=_first_page,
        format_func=lambda value: value or "Alla dokument",
    )
with f3:
    query = st.text_input(
        "Sök i sammanhang och förslag", key="omask_filter_q", on_change=_first_page
    ).strip()

status_filter = "" if status_label == "all" else status_label
matching = db.count_unmask_review_items(
    conn, status=status_filter, pdf_stem=pdf_stem, query=query
)
total_pages = max(1, -(-matching // PAGE_SIZE))
# Listan krymper när förslag granskas, så den valda sidan kan ha försvunnit.
page_no = min(int(st.session_state.get("omask_page", 1)), total_pages)
st.session_state["omask_page"] = page_no
if total_pages > 1:
    p_info, p_page, p_prev, p_next = st.columns(
        [4, 1.5, 1.5, 1.5], vertical_alignment="bottom"
    )
    first = (page_no - 1) * PAGE_SIZE + 1
    p_info.caption(
        f"Visar {first}–{min(first + PAGE_SIZE - 1, matching)} av {matching} maskeringar"
    )
    p_page.number_input(
        f"Sida (av {total_pages})", min_value=1, max_value=total_pages, step=1,
        key="omask_page",
    )
    p_prev.button("← Föregående", key="omask_prev", disabled=page_no <= 1,
                  on_click=_go_to, args=(page_no - 1,), width="stretch")
    p_next.button("Nästa →", key="omask_next", disabled=page_no >= total_pages,
                  on_click=_go_to, args=(page_no + 1,), width="stretch")
items = db.list_unmask_review_items(
    conn, status=status_filter, pdf_stem=pdf_stem, query=query,
    limit=PAGE_SIZE, offset=(page_no - 1) * PAGE_SIZE,
)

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
                c_yes.button("Godkänn", key=f"omask_accept_{sid}",
                             on_click=_review, args=(sid, "accepted"))
                c_no.button("Avvisa", key=f"omask_reject_{sid}",
                            on_click=_review, args=(sid, "rejected"))

runs = db.list_unmask_runs(conn, limit=10)
if runs:
    st.markdown("#### Senaste körningar")
    for run in runs:
        st.caption(
            f"#{run['id']} · {run['profile']} ({run['model']}) · {run['status']} · "
            f"{run['selected_targets']} valda · {run['suggestions']} förslag · "
            f"{run['errors']} fel · {run['web_searches']} webbsökningar"
        )