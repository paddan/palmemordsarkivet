"""Den gemensamma söksidan ``0_Sök.py`` (headless AppTest)."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest
from test_utredning_ui import _FakeDB, _FakeModel

import db

SIDA = Path(__file__).resolve().parents[1] / "src" / "sidor" / "0_Sök.py"
STEM = "12 — Förhör om walkie-talkie"


def _hit(stem: str, page: int, text: str) -> dict:
    return {"source": f"{stem}.txt", "page": page, "chunk_idx": 0, "nr": stem.split(" — ")[0],
            "titel": stem, "text": text}


@pytest.fixture
def miljo(tmp_path, monkeypatch):
    monkeypatch.setattr("page_review.PROJECT_ROOT", tmp_path)
    monkeypatch.setattr("lancedb.connect", lambda *a, **k: _FakeDB())
    monkeypatch.setattr("sentence_transformers.SentenceTransformer", lambda *a, **k: _FakeModel())
    links: list[tuple[str, dict]] = []
    monkeypatch.setattr("streamlit.page_link",
                        lambda page, **kw: links.append((page, kw.get("query_params") or {})))
    calls: list[dict] = []

    def fake(table, model, q, top_k, where=None):
        calls.append({"q": q, "where": where})
        return [_hit(STEM, 3, "en man med walkie-talkie"), _hit("9 — Annat", 1, "helt annan text")]

    monkeypatch.setattr("ask.search_hybrid", fake)
    monkeypatch.setattr("ask.rerank", lambda q, hits, n: hits[:n])
    text = tmp_path / "generated" / "text"
    text.mkdir(parents=True)
    conn = db.connect()
    db.init_schema(conn)
    for stem in (STEM, "9 — Annat"):
        (text / f"{stem}.txt").write_text("text", encoding="utf-8")
        db.upsert_pdf_file(conn, pdf_stem=stem, source="palme", pdf_path="x.pdf")
    yield {"conn": conn, "links": links, "calls": calls}
    conn.close()


def test_search_can_continue_in_the_graph(miljo):
    _sok(_kor(), "walkie")
    assert ("sidor/3_Graf.py", {"q": "walkie"}) in miljo["links"]


def test_saved_pages_are_marked(miljo):
    at = _sok(_kor(), "walkie")
    next(b for b in at.button if b.key == "sok_mark_0").click().run()
    assert next(b for b in at.button if b.key == "sok_mark_0").label == "✓ I pärmen"
    assert next(b for b in at.button if b.key == "sok_mark_1").label != "✓ I pärmen"
    assert len(db.list_source_bookmarks(miljo["conn"])) == 1


def _kor(**params: str) -> AppTest:
    at = AppTest.from_file(str(SIDA), default_timeout=60)
    for key, value in params.items():
        at.query_params[key] = value
    at.run()
    assert not at.exception, at.exception
    return at


def _sok(at: AppTest, query: str) -> AppTest:
    at.text_input(key="sok_q").set_value(query).run()
    assert not at.exception, at.exception
    return at


def test_empty_page_does_not_search(miljo):
    _kor()
    assert miljo["calls"] == []


def test_search_shows_text_hits_linked_to_their_page(miljo):
    at = _sok(_kor(), "walkie-talkie")
    assert "<mark>walkie-talkie</mark>" in "\n".join(m.value for m in at.markdown)
    assert ("sidor/10_Läs.py", {"doc": STEM, "page": "3"}) in miljo["links"]


def test_search_also_finds_document_titles(miljo, monkeypatch):
    monkeypatch.setattr("ask.search_hybrid", lambda *a, **k: [])
    _sok(_kor(), "walkie-talkie förhör")
    assert ("sidor/10_Läs.py", {"doc": STEM, "page": "1"}) in miljo["links"]


def test_query_is_kept_in_the_address(miljo):
    at = _sok(_kor(), "walkie-talkie")
    assert at.query_params["q"] == "walkie-talkie"
    miljo["calls"].clear()
    _kor(q="walkie-talkie")
    assert [c["q"] for c in miljo["calls"]] == ["walkie-talkie"]


def test_unchanged_search_is_not_repeated_on_rerun(miljo):
    at = _sok(_kor(), "walkie-talkie")
    at.run()
    assert len(miljo["calls"]) == 1


def test_masked_filter_limits_the_search(miljo):
    at = _sok(_kor(), "walkie-talkie")
    at.toggle(key="sok_mask").set_value(True).run()
    assert "[MASKAD]" in miljo["calls"][-1]["where"]


def test_masked_filter_without_query_lists_most_redacted_documents(miljo, monkeypatch):
    monkeypatch.setattr("redactions.documents_by_redaction", lambda conn: [
        {"pdf_stem": STEM, "redactions": 9, "pages_with_redactions": 2}])
    at = _kor()
    at.toggle(key="sok_mask").set_value(True).run()
    assert ("sidor/10_Läs.py", {"doc": STEM, "page": "1", "find": "[MASKAD]"}) in miljo["links"]
    assert miljo["calls"] == []


def test_bookmark_hit(miljo):
    at = _sok(_kor(), "walkie-talkie")
    at.button(key="sok_mark_0").click().run()
    saved = db.list_source_bookmarks(miljo["conn"])
    assert [(b["source"], b["page"]) for b in saved] == [(f"{STEM}.txt", 3)]


def test_document_with_title_and_text_match_is_listed_once(miljo):
    at = _sok(_kor(), "walkie-talkie")
    assert [link for link in miljo["links"][-3:] if link[1].get("doc") == STEM] == [
        ("sidor/10_Läs.py", {"doc": STEM, "page": "3"})]
    captions = [c.value for c in at.caption]
    assert "Träff i titel och text" in captions
    assert "Liknande innehåll, sökordet finns inte i avsnittet" in captions


def test_other_spelling_is_searched_and_told(miljo):
    db.upsert_pdf_file(miljo["conn"], pdf_stem="Arne Hillsson", source="palme", pdf_path="x.pdf")
    root = __import__("page_review").PROJECT_ROOT
    (root / "generated" / "text" / "Arne Hillsson.txt").write_text("text", encoding="utf-8")
    at = _sok(_kor(), "hillson")
    assert miljo["calls"][-1]["q"] == "hillson hillsson"
    assert any("hillsson" in c.value for c in at.caption)
    assert ("sidor/10_Läs.py", {"doc": "Arne Hillsson", "page": "1"}) in miljo["links"]


def test_copies_are_gathered_in_one_place_per_document(miljo, monkeypatch):
    copy = {"source": "9 — Annat.txt", "page": 5}
    monkeypatch.setattr("ask.search_hybrid", lambda *a, **k: [_hit(STEM, 3, "x"), _hit(STEM, 4, "y")])
    monkeypatch.setattr("duplicates.collapse_duplicates",
                        lambda hits, n: [{**h, "also_in": [copy]} for h in hits])
    _sok(_kor(), "walkie-talkie")
    assert miljo["links"].count(("sidor/10_Läs.py", {"doc": "9 — Annat", "page": "5"})) == 1


def test_misspelled_words_are_searched_too(miljo, monkeypatch):
    seen = []
    hit = _hit(STEM, 3, "en polissannen") | {"misspelled": {"polissannen": "polismannen"}}
    monkeypatch.setattr("spelling.open_table", lambda base: "rättad")
    monkeypatch.setattr("ask.search_hybrid", lambda *a, **k: seen.append(k["corrected"]) or [hit])
    at = _sok(_kor(), "polismannen")
    assert seen == ["rättad"]
    assert any("felstavning: polissannen" in c.value for c in at.caption)
