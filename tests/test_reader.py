"""Läsvyn: länkparametrar, sökning i dokumentet och sidan ``10_Läs.py``."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import citations
import db
import page_review

PAGES = Path(__file__).resolve().parents[1] / "src" / "sidor"
SIDA = PAGES / "10_Läs.py"
STEM = "2 — Förhör med AA"


def _text(root: Path, stem: str, pages: list[str]) -> None:
    d = root / "generated" / "text"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{stem}.txt").write_text("\f".join(pages), encoding="utf-8")


# --- ren logik ------------------------------------------------------------------
def test_reader_params_strip_txt_and_carry_page():
    assert citations.reader_params("2 — A.txt", 7) == {"doc": "2 — A", "page": "7"}


def test_reader_params_without_page_open_first_page():
    assert citations.reader_params("2 — A.txt") == {"doc": "2 — A", "page": "1"}


def test_reader_anchor_opens_page_in_its_own_tab():
    out = citations.reader_anchor(Path("/x/2 — A & B.pdf"), "[Nr 2]", page=4)
    assert 'href="/L%C3%A4s?doc=2+%E2%80%94+A+%26+B&amp;page=4"' in out
    assert 'target="palme_las"' in out


def test_find_in_document_lists_pages_with_count_and_excerpt(tmp_path):
    _text(tmp_path, STEM, ["inget här", "en Man och en\nman till", "MAN"])
    hits = page_review.find_in_document(tmp_path, STEM, "man")
    assert [(h.page, h.count) for h in hits] == [(2, 2), (3, 1)]
    assert "en Man och en man till" in hits[0].excerpt


def test_find_in_document_matches_across_line_breaks(tmp_path):
    _text(tmp_path, STEM, ["mannen på\n   Tunnelgatan"])
    assert [h.page for h in page_review.find_in_document(tmp_path, STEM, "på tunnelgatan")] == [1]


@pytest.mark.parametrize("query", ["", "  "])
def test_find_in_document_ignores_empty_query(tmp_path, query):
    _text(tmp_path, STEM, ["text"])
    assert page_review.find_in_document(tmp_path, STEM, query) == []


def test_find_in_document_without_text_file(tmp_path):
    assert page_review.find_in_document(tmp_path, STEM, "a") == []


def test_page_text_html_escapes_and_marks():
    out = page_review.page_text_html("<b>A & a</b>", "a")
    assert "<b>" not in out
    assert out.count("<mark>") == 2
    assert "&lt;b&gt;<mark>A</mark> &amp; <mark>a</mark>&lt;/b&gt;" in out


# --- sidan ----------------------------------------------------------------------
@pytest.fixture
def miljo(tmp_path, monkeypatch):
    pymupdf = pytest.importorskip("pymupdf")
    monkeypatch.setattr("page_review.PROJECT_ROOT", tmp_path)
    links: list[tuple[str, dict]] = []
    # Sidan körs ensam i AppTest, så andra sidor är inte registrerade.
    monkeypatch.setattr("streamlit.page_link",
                        lambda page, **kw: links.append((page, kw.get("query_params") or {})))
    pdf = tmp_path / "downloaded" / "files" / f"{STEM}.pdf"
    pdf.parent.mkdir(parents=True)
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page(width=200, height=200)
    doc.save(str(pdf))
    doc.close()
    _text(tmp_path, STEM, ["Sida ett", "Sida två walkie-talkie", "Sida tre"])
    conn = db.connect()
    db.init_schema(conn)
    db.upsert_pdf_file(conn, pdf_stem=STEM, source="palme", pdf_path=str(pdf))
    yield {"root": tmp_path, "conn": conn, "links": links}
    conn.close()


def _kor(**params: str) -> AppTest:
    at = AppTest.from_file(str(SIDA), default_timeout=60)
    for key, value in params.items():
        at.query_params[key] = value
    at.run()
    assert not at.exception, at.exception
    return at


def _innehall(at: AppTest) -> str:
    return "\n".join(m.value for m in at.markdown)


def test_ocr_copy_replaces_missing_pdf(miljo):
    copy = miljo["root"] / "generated" / "ocr" / f"{STEM}.pdf"
    copy.parent.mkdir(parents=True)
    (miljo["root"] / "downloaded" / "files" / f"{STEM}.pdf").rename(copy)
    at = _kor(doc=STEM, page="2")
    assert not any("PDF:en saknas" in i.value for i in at.info)
    assert any("OCR-kopian" in c.value for c in at.caption)


def test_link_opens_document_on_page(miljo):
    at = _kor(doc=STEM, page="2")
    assert "Sida två" in _innehall(at)


def test_without_document_nothing_is_opened(miljo):
    at = _kor()
    assert "Sida ett" not in _innehall(at)
    assert at.info


def test_next_page(miljo):
    at = _kor(doc=STEM, page="1")
    at.button(key="las_next").click().run()
    assert "Sida två" in _innehall(at)
    assert at.query_params["page"] == "2"


def test_new_link_replaces_open_document_page(miljo):
    at = _kor(doc=STEM, page="1")
    at.query_params["page"] = "3"
    at.run()
    assert "Sida tre" in _innehall(at)


def test_search_in_document_jumps_to_page(miljo):
    at = _kor(doc=STEM, page="1")
    at.text_input(key="las_find").set_value("walkie").run()
    at.button(key="las_hit_2").click().run()
    assert "<mark>walkie</mark>" in _innehall(at)


@pytest.mark.parametrize("doc", ["../hemlig", "a/b", "a\\b"])
def test_path_characters_are_rejected(miljo, doc):
    at = _kor(doc=doc)
    assert at.warning
    assert at.selectbox(key="las_doc").value is None


def test_bookmark_carries_page(miljo):
    at = _kor(doc=STEM, page="2")
    at.button(key="las_bookmark").click().run()
    saved = db.list_source_bookmarks(miljo["conn"])
    assert [(b["source"], b["page"]) for b in saved] == [(f"{STEM}.txt", 2)]


def test_annotation_carries_page(miljo):
    at = _kor(doc=STEM, page="3")
    at.text_area(key="las_annot_3_note").set_value("viktigt").run()
    at.button(key="las_annot_3_save").click().run()
    saved = db.list_source_annotations(miljo["conn"])
    assert [(a["note"], a["page"]) for a in saved] == [("viktigt", 3)]


def test_links_to_page_review_for_same_page(miljo):
    _kor(doc=STEM, page="2")
    assert ("sidor/9_Sidgranskning.py", {"doc": STEM, "page": "2"}) in miljo["links"]


def test_link_can_carry_a_search_word(miljo):
    at = _kor(doc=STEM, page="2", find="[MASKAD]")
    assert at.text_input(key="las_find").value == "[MASKAD]"


def test_links_to_graph_for_the_document(miljo):
    import casebook_ui

    _kor(doc=STEM, page="2")
    params = [q for page, q in miljo["links"] if page == "sidor/3_Graf.py"]
    assert casebook_ui.decode_graph_centers_param(params[-1]["centers"]) == [
        {"namn": STEM, "label": "Dokument", "norm": STEM}]


def test_translation_is_shown_marked_beside_the_original(miljo):
    import translate

    db.save_translation(miljo["conn"], text_key=translate.text_key("Sida två walkie-talkie"),
                        language="en", status="ok", text="Svensk $text", reason=None,
                        profile="p", model="m")
    at = _kor(doc=STEM, page="2")
    assert [t.label for t in at.tabs] == ["Svensk översättning", "Original"]
    assert "Svensk &#36;text" in at.tabs[0].markdown[0].value
    assert "engelska" in at.tabs[0].caption[0].value
    assert "Sida två" in at.tabs[1].markdown[0].value


def test_page_without_translation_has_no_tabs(miljo):
    assert not _kor(doc=STEM, page="1").tabs


def test_probable_misspelling_is_marked_but_not_changed(miljo):
    import spelling

    spelling.save_corrections(miljo["root"] / "generated" / "spelling.json", {"walkie": "talkie"})
    text = _innehall(_kor(doc=STEM, page="2"))
    assert 'title="Kan vara: talkie">walkie</span>' not in text  # del av ett sammansatt ord
    spelling.save_corrections(miljo["root"] / "generated" / "spelling.json",
                              {"walkie-talkie": "radio"})
    assert 'title="Kan vara: radio">walkie-talkie</span>' in _innehall(_kor(doc=STEM, page="2"))


def test_accepted_unmask_hypothesis_is_shown_separately(miljo):
    text_path = miljo["root"] / "generated" / "text" / f"{STEM}.txt"
    original = text_path.read_text(encoding="utf-8")
    db.sync_unmask_targets(miljo["conn"], [{
        "pdf_stem": STEM, "page_num": 2, "mask_index": 0, "page_hash": "h",
        "context_before": "Sida ", "context_after": " walkie-talkie",
    }])
    target_id = db.list_unmask_targets(miljo["conn"])[0]["id"]
    run_id = db.create_unmask_run(
        miljo["conn"], profile="Test", model="m", prompt_version=1, params={},
        selected_targets=1,
    )
    ids = db.save_unmask_suggestions(
        miljo["conn"], run_id=run_id, target_id=target_id,
        suggestions=[
            {
                "varde": "Godkänd hypotes", "kategori": "namn", "sakerhet": "hog",
                "motivering": "Belagd i annat dokument.",
                "evidence": [{
                    "typ": "arkiv", "source": "B.txt", "page": 1,
                    "citat": "Godkänd hypotes",
                }],
            },
            {
                "varde": "Väntande förslag", "kategori": "namn", "sakerhet": "lag",
                "motivering": "Inte granskat.",
                "evidence": [{
                    "typ": "arkiv", "source": "B.txt", "page": 1,
                    "citat": "Godkänd hypotes",
                }],
            },
        ],
    )
    db.set_unmask_suggestion_status(miljo["conn"], ids[0], "accepted")

    at = _kor(doc=STEM, page="2")
    content = _innehall(at)
    assert "LLM-hypotes (godkänd), inte källtext" in content
    assert "Godkänd hypotes" in content
    assert "Väntande förslag" not in content
    # Källtexten och sidans vanliga innehåll är orörda.
    assert "Sida två walkie-talkie" in content
    assert text_path.read_text(encoding="utf-8") == original
    assert "LLM-hypotes (godkänd), inte källtext" not in _innehall(_kor(doc=STEM, page="1"))
