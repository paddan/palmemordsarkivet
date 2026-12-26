"""Beteendetester för granskningssidan Omaskning."""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

import db

ROOT = Path(__file__).resolve().parents[1]
SIDA = ROOT / "src" / "sidor" / "12_Omaskning.py"


def _seed_target(stem: str = "A", page: int = 1, index: int = 0, page_hash: str = "h1") -> int:
    conn = db.connect()
    try:
        db.init_schema(conn)
        db.sync_unmask_targets(conn, [{
            "pdf_stem": stem, "page_num": page, "mask_index": index,
            "page_hash": page_hash, "context_before": "namn ", "context_after": " datum",
        }])
        return int(db.list_unmask_targets(conn, pdf_stem=stem)[index]["id"])
    finally:
        conn.close()


def _add_suggestion(target_id: int, value: str, *, web: bool = False) -> int:
    conn = db.connect()
    try:
        db.init_schema(conn)
        run_id = db.create_unmask_run(
            conn, profile="Test", model="m", prompt_version=1, params={}, selected_targets=1,
        )
        evidence = [{
            "typ": "arkiv", "source": "B.txt", "page": 2,
            "citat": "Per Lindqvist var ordförande",
        }]
        if web:
            evidence.append({
                "typ": "webb", "url": "https://example.se/a",
                "titel": "Titel", "utdrag": "Utdrag från nätet",
            })
        return db.save_unmask_suggestions(
            conn, run_id=run_id, target_id=target_id,
            suggestions=[{
                "varde": value, "kategori": "namn", "sakerhet": "hog",
                "motivering": "Står i annat dokument.", "evidence": evidence,
            }],
        )[0]
    finally:
        conn.close()


def _kor() -> AppTest:
    at = AppTest.from_file(str(SIDA), default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    return at


def _innehall(at: AppTest) -> str:
    pieces: list[str] = []
    for attr in ("markdown", "caption", "text", "info", "warning", "subheader"):
        for element in getattr(at, attr, []) or []:
            value = getattr(element, "value", "")
            if value:
                pieces.append(str(value))
    return "\n".join(pieces)


def _links(monkeypatch) -> list[tuple[str, dict]]:
    links: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        "streamlit.page_link",
        lambda page, **kw: links.append((page, kw.get("query_params") or {})),
    )
    return links


def test_page_lists_target_context_suggestion_and_evidence(monkeypatch):
    links = _links(monkeypatch)
    target_id = _seed_target()
    _add_suggestion(target_id, "Per Lindqvist", web=True)
    at = _kor()
    text = _innehall(at)
    assert "[MASKAD]" in text
    assert "Per Lindqvist" in text
    assert "Står i annat dokument." in text
    assert "B.txt" in text and "Sida 2" in text
    assert "Per Lindqvist var ordförande" in text
    assert "https://example.se/a" in text
    assert "webbkälla" in text
    assert any(page == "sidor/10_Läs.py" and params.get("doc") == "A"
               and params.get("page") == "1" and params.get("find") == "[MASKAD]"
               for page, params in links)
    assert any(page == "sidor/10_Läs.py" and params.get("doc") == "B"
               and params.get("page") == "2" for page, params in links)


def test_accept_and_reject_buttons_update_status(monkeypatch):
    _links(monkeypatch)
    target_id = _seed_target()
    first = _add_suggestion(target_id, "Per Lindqvist")
    second = _add_suggestion(target_id, "Anna Svensson")
    at = _kor()
    at.button(key=f"omask_accept_{first}").click().run()
    assert not at.exception
    conn = db.connect()
    try:
        statuses = {
            s["id"]: s["status"]
            for item in db.list_unmask_review_items(conn)
            for s in item["suggestions"]
        }
        assert statuses[first] == "accepted"
        assert statuses[second] == "pending"
    finally:
        conn.close()
    at = _kor()
    at.button(key=f"omask_reject_{second}").click().run()
    assert not at.exception
    conn = db.connect()
    try:
        statuses = {
            s["id"]: s
            for item in db.list_unmask_review_items(conn)
            for s in item["suggestions"]
        }
        assert statuses[second]["status"] == "rejected"
        assert statuses[second]["reviewed_at"] is not None
    finally:
        conn.close()


def test_filters_and_counts_only_show_matching_items(monkeypatch):
    _links(monkeypatch)
    conn = db.connect()
    try:
        db.init_schema(conn)
        db.sync_unmask_targets(conn, [
            {"pdf_stem": "A", "page_num": 1, "mask_index": 0, "page_hash": "h1",
             "context_before": "namn ", "context_after": " datum"},
            {"pdf_stem": "A", "page_num": 1, "mask_index": 1, "page_hash": "h1",
             "context_before": "mitt ", "context_after": " slut"},
            {"pdf_stem": "B", "page_num": 2, "mask_index": 0, "page_hash": "h2",
             "context_before": "b ", "context_after": " text"},
            {"pdf_stem": "C", "page_num": 1, "mask_index": 0, "page_hash": "h3",
             "context_before": "c ", "context_after": " text"},
        ])
        ids = {
            (t["pdf_stem"], t["mask_index"]): t["id"]
            for t in db.list_unmask_targets(conn)
        }
    finally:
        conn.close()
    a1, a2, b1 = ids[("A", 0)], ids[("A", 1)], ids[("B", 0)]
    pending_id = _add_suggestion(a1, "Per Lindqvist")
    conn = db.connect()
    try:
        run_id = db.create_unmask_run(
            conn, profile="Test", model="m", prompt_version=1, params={}, selected_targets=1,
        )
        rejected_id = db.save_unmask_suggestions(
            conn, run_id=run_id, target_id=b1,
            suggestions=[{
                "varde": "Fel namn", "kategori": "namn", "sakerhet": "lag",
                "motivering": "Svagt.", "evidence": [{
                    "typ": "arkiv", "source": "B.txt", "page": 1, "citat": "citat",
                }],
            }],
        )[0]
        db.set_unmask_suggestion_status(conn, rejected_id, "rejected")
    finally:
        conn.close()
    at = _kor()
    text = _innehall(at)
    assert "4 maskeringar" in text
    assert "1 att granska" in text
    assert "1 avvisade" in text
    assert "2 utan förslag" in text
    assert "Per Lindqvist" in text and "Fel namn" in text

    at.selectbox(key="omask_filter_status").set_value("accepted").run()
    assert not at.exception
    assert "Per Lindqvist" not in _innehall(at)
    assert "Fel namn" not in _innehall(at)

    at = _kor()
    at.selectbox(key="omask_filter_doc").set_value("B").run()
    assert not at.exception
    assert "Fel namn" in _innehall(at)
    assert "Per Lindqvist" not in _innehall(at)

    at = _kor()
    at.text_input(key="omask_filter_q").set_value("finns-inte").run()
    assert not at.exception
    assert at.info
    assert "Per Lindqvist" not in _innehall(at)

    # pending hela vägen: en knapp finns för att godkänna förslaget.
    at = _kor()
    assert any(b.key == f"omask_accept_{pending_id}" for b in at.button)
    assert a2  # målet utan förslag räknas också i totalen