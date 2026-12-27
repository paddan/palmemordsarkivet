"""Läs — ett dokument i taget: PDF-sidan bredvid texten, med bokmärke och anteckning.

Ren läsning; omskanning, layout och historik ligger kvar i Sidgranskning. All logik
som inte är Streamlit bor i ``src/page_review.py``. Query-parametrarna
``doc=<pdf_stem>&page=<n>`` öppnar en sida direkt (``citations.reader_params``).
"""

from __future__ import annotations

import html
import io
import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import casebook_ui as _casebook_ui  # noqa: E402
import db  # noqa: E402
import page_review as _page_review  # noqa: E402
import spelling as _spelling  # noqa: E402
import translate as _translate  # noqa: E402
from citations import reader_params  # noqa: E402
from page_quality import LANGUAGE_NAMES  # noqa: E402
from web_log import get_logger  # noqa: E402

LOG = get_logger("las")
VIEW_DPI = 130
MAX_HITS = 30

st.set_page_config(page_title="Palmemordsarkivet — Läs", layout="wide")
_casebook_ui.render_page_header("Läs", "PDF-sidan bredvid texten")
st.markdown(
    "<style>.palme-sida{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.55;"
    "font-size:.95rem}.palme-stavning{text-decoration:underline dotted;cursor:help}</style>",
    unsafe_allow_html=True,
)

root: Path = _page_review.PROJECT_ROOT
conn = _casebook_ui.state_conn()


def _show_text(text: str, query: str, corrections: dict[str, str] | None = None) -> None:
    # Radbrytningar som entiteter: en tomrad hade annars avslutat HTML-blocket i Markdown.
    body = _page_review.page_text_html(text, query, corrections)
    body = body.replace("\n", "&#10;").replace("$", "&#36;")
    st.markdown(f'<div class="palme-sida">{body}</div>', unsafe_allow_html=True)


@st.cache_data(ttl=60, show_spinner=False)
def _documents(root: Path) -> dict[str, str]:
    """Stam → läsbar titel för alla dokument med läsbar text."""
    conn = db.connect()
    try:
        labels: dict[str, str] = _page_review.document_labels(conn, root)
    finally:
        conn.close()
    return labels


@st.cache_data(show_spinner=False, max_entries=64)
def _page_png(pdf_path: str, page: int, dpi: int, mtime: float) -> bytes:
    """Sidbilden som PNG; ``mtime`` ingår i nyckeln så en ny PDF ritas om."""
    buf = io.BytesIO()
    _page_review.render_page_image(Path(pdf_path), page, dpi).save(buf, format="PNG")
    return buf.getvalue()


def _first_page() -> None:
    st.session_state["las_page"] = 1


def _go_to(page: int) -> None:
    st.session_state["las_page"] = page


# --- Dokument och sida ----------------------------------------------------------
labels = dict(_documents(root))
qp_doc = st.query_params.get("doc", "")
if any(part in qp_doc for part in ("/", "\\", "..")):
    # Stammen blir en sökväg under downloaded/ och generated/text — inga katalogsteg.
    LOG.debug("ogiltigt doc-värde i länken avvisat: %r", qp_doc)
    st.warning("Länkens dokumentnamn är ogiltigt och används inte.")
    qp_doc = ""
if qp_doc:
    labels.setdefault(qp_doc, qp_doc)

# En ny länk vinner över det som redan är öppet; annars äger widgetarna valet.
link = (qp_doc, st.query_params.get("page", "1"))
if qp_doc and (link != st.session_state.get("las_link") or "las_doc" not in st.session_state):
    st.session_state["las_doc"] = qp_doc
    st.session_state["las_page"] = _casebook_ui.resolve_pdf_query_page(link[1]) or 1
    st.session_state["las_find"] = st.query_params.get("find", "")

val_doc, val_page, val_prev, val_next = st.columns([5, 1.5, 1.5, 1.5], vertical_alignment="bottom")
with val_doc:
    stem = st.selectbox("Dokument", list(labels), index=None, key="las_doc",
                        format_func=lambda s: labels.get(s, s), on_change=_first_page,
                        placeholder="Skriv nummer eller titel")
if not stem:
    st.info("Välj ett dokument, eller öppna ett från Sök.")
    st.stop()

wanted = int(st.session_state.setdefault("las_page", 1))
view = _page_review.load_page_view(conn, root, stem, wanted)
total = max(view.page_count, 1)
if wanted > total:
    LOG.debug("sida %s finns inte i %s (%s sidor), visar sista sidan", wanted, stem, total)
    st.session_state["las_page"] = total
    view = _page_review.load_page_view(conn, root, stem, total)
with val_page:
    page = int(st.number_input(f"Sida (av {total})", min_value=1, max_value=total, step=1,
                               key="las_page"))
with val_prev:
    st.button("← Föregående", key="las_prev", disabled=page <= 1,
              on_click=_go_to, args=(page - 1,), width="stretch")
with val_next:
    st.button("Nästa →", key="las_next", disabled=page >= total,
              on_click=_go_to, args=(page + 1,), width="stretch")

params = reader_params(stem, page)
st.session_state["las_link"] = (params["doc"], params["page"])
for key, value in params.items():
    st.query_params[key] = value

# --- Sök i dokumentet -----------------------------------------------------------
query = st.text_input("Sök i dokumentet", key="las_find", placeholder="Ord eller fras")
if query.strip():
    hits = _page_review.find_in_document(root, stem, query)
    LOG.debug("sökning i %s: %d sidor med träff", stem, len(hits))
    if not hits:
        st.caption("Inga träffar i dokumentet.")
    else:
        st.caption(f"Träffar på {len(hits)} sidor")
        # Egen rullning vid många träffar, så att sidan nedanför ändå syns.
        with st.container(border=True, height=220 if len(hits) > 4 else "content"):
            for hit in hits[:MAX_HITS]:
                c_go, c_text = st.columns([1, 6], vertical_alignment="center")
                c_go.button(f"Sida {hit.page} ({hit.count})", key=f"las_hit_{hit.page}",
                            on_click=_go_to, args=(hit.page,), width="stretch")
                # Arkivtext: ren text, så att Markdown och $ i OCR:en aldrig tolkas.
                c_text.text(hit.excerpt)
            if len(hits) > MAX_HITS:
                st.caption(f"Visar de första {MAX_HITS} sidorna.")

# --- Sidan ------------------------------------------------------------------------
pdf_path = _page_review.find_pdf(root, stem)
vanster, hoger = st.columns(2)
with vanster:
    if not view.pdf_available or pdf_path is None:
        st.info("PDF:en saknas — bara texten visas.")
    else:
        if db.is_ocr_copy(pdf_path):
            st.caption(_page_review.OCR_COPY_NOTE)
        try:
            st.image(_page_png(str(pdf_path), page, VIEW_DPI, pdf_path.stat().st_mtime),
                     width="stretch")
        except (ValueError, OSError) as exc:
            LOG.debug("sidbild för %s s.%s gick inte att rendera: %s", stem, page, exc)
            st.warning(f"Sidbilden kunde inte ritas: {exc}")
with hoger:
    source = {"source": f"{stem}.txt", "page": page, "title": labels[stem]}
    c_mark, c_pdf, c_review, c_graph = st.columns(4, vertical_alignment="center")
    with c_mark:
        _casebook_ui.bookmark_source_button(conn, source, "las_bookmark")
    with c_pdf:
        if pdf_path is not None and st.button("Öppna PDF", key="las_pdf", width="stretch"):
            _casebook_ui.open_pdf_in_browser(pdf_path, page=page)
    with c_review:
        st.page_link("sidor/9_Sidgranskning.py", label="Skanna om sidan", query_params=params)
    with c_graph:
        st.page_link("sidor/3_Graf.py", label="Visa i grafen",
                     query_params=_casebook_ui.graph_centers_query_params(
                         [{"namn": stem, "label": "Dokument", "norm": stem}]))
    _casebook_ui.render_annotation_widget(conn, source, f"las_annot_{page}")
    if view.current_text is None or not view.current_text.strip():
        st.info("Sidan har ingen text.")
    elif (translation := _translate.page_translation(conn, view.current_text)) is None:
        # Troliga felstavningar visas bara som tips; texten är alltid den lästa.
        _show_text(view.current_text, query, _spelling.corrections_for(
            view.current_text,
            _spelling.load_corrections(root / "generated" / "spelling.json")))
    else:
        swedish, original = st.tabs(["Svensk översättning", "Original"])
        with swedish:
            st.caption(f"Maskinöversatt från {LANGUAGE_NAMES[translation['language']]}. "
                       "Citera alltid originalet.")
            _show_text(translation["text"], query)
        with original:
            _show_text(view.current_text, query)

    accepted = db.list_accepted_unmask_suggestions(conn, stem, page)
    if accepted:
        with st.container(border=True):
            st.markdown("**LLM-hypotes (godkänd), inte källtext**")
            for item in accepted:
                st.markdown(
                    f"**Maskering {item['mask_index']}:** "
                    f"{html.escape(str(item['varde']))}"
                )
                st.caption(
                    f"{item['kategori']} · säkerhet {item['sakerhet']} · "
                    f"{html.escape(str(item.get('motivering') or ''))}"
                )
                for evidence in item.get("evidence") or []:
                    if evidence.get("typ") == "arkiv":
                        st.caption(
                            f"Arkivbelägg: {evidence.get('source')}, "
                            f"Sida {evidence.get('page')}: {evidence.get('citat')}"
                        )
                    elif evidence.get("typ") == "webb":
                        st.markdown(
                            f"[webbkälla: {html.escape(str(evidence.get('titel') or ''))}]"
                            f"({evidence.get('url')}) — {html.escape(str(evidence.get('utdrag') or ''))}"
                        )
