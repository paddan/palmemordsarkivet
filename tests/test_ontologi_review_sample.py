"""Stickprovsurval och återöppning av Mordnattens sparade manifest."""
from __future__ import annotations

import hashlib
import json

from ontologi.review_sample import build_sample, compare_sample, load_rows


def _row(stem, page=1, *, digest="version-1", n=1, **fields):
    return {
        "pdf_stem": stem, "sida": page, "text_hash": "ocr", "extraction_hash": digest,
        "n_observationer": n, "extracted_at": "2026-11-29T12:00:00+00:00",
        "profile": "lokal", "model": "modell", **fields,
    }


def test_same_seed_selects_same_pages_regardless_of_order():
    rows = [_row(stem, page) for stem in ("A", "B", "C") for page in (1, 2, 3)]
    result = build_sample(rows, seed="kväll", random_count=3, risk_count=2)
    assert result == build_sample(rows[::-1], seed="kväll", random_count=3, risk_count=2)
    expected = sorted(rows, key=lambda r: hashlib.sha256(json.dumps(
        ["kväll", r["pdf_stem"], r["sida"]], ensure_ascii=False, separators=(",", ":")
    ).encode()).hexdigest())[:3]
    assert [(r["pdf_stem"], r["sida"]) for r in result["random"]] == [
        (r["pdf_stem"], r["sida"]) for r in expected
    ]


def test_random_exhaustion_keeps_empty_results_without_duplicates():
    row = _row("B", n=0, varningar=["osäker tid"])
    result = build_sample([row, row], seed="x")
    assert [(r["pdf_stem"], r["n_observationer"]) for r in result["random"]] == [("B", 0)]
    assert result["risk"] == []


def test_risk_group_prioritizes_failures_and_keeps_categories_separate():
    rows = [_row("A", attempts=2), _row("B", varningar=["tomt utdrag"]),
            _row("C", quality_score=20), _row("D", quality_score=80)]
    risk = build_sample(rows, seed="x", random_count=0)["risk"]
    assert [row["pdf_stem"] for row in risk] == ["A", "B", "C"]
    result = build_sample(rows, seed="x", random_count=1)
    assert {r["pdf_stem"] for r in result["random"]}.isdisjoint(
        r["pdf_stem"] for r in result["risk"]
    )


def test_saved_sample_flags_new_extraction_and_missing_page():
    rows = [_row("A"), _row("B"), _row("C")]
    result = json.loads(json.dumps(build_sample(rows, seed="x")))
    current = [_row("A", digest="version-2"), _row("C")]
    compared = compare_sample(result, current)["random"]
    assert {row["pdf_stem"]: row["change"] for row in compared} == {
        "A": "ändrad", "B": "saknas", "C": "oförändrad",
    }


def test_load_rows_keeps_failures_and_empty_extractions(tmp_path):
    import db

    with db.connect(tmp_path / "state.db") as conn:
        db.init_schema(conn)
        db.upsert_ontology_extraction(conn, {
            **_row("A", n=0), "schemaversion": 1, "parsed": {"observationer": [], "varningar": []},
            "raw": "{}",
        })
        db.record_ontology_failure(conn, "B", 7, "ocr", 1, "modell", "Avklippt")
        rows = {row["pdf_stem"]: row for row in load_rows(conn)}
    assert rows["A"]["n_observationer"] == 0
    assert rows["B"]["n_observationer"] is None
    assert rows["B"]["attempts"] == 1 and rows["B"]["profile"] is None
    assert rows["B"]["reason"] == "Avklippt"


def test_sample_ui_uses_review_actions_only_for_the_selected_current_observation(monkeypatch):
    from streamlit.testing.v1 import AppTest

    from ontologi import review_sample_ui

    monkeypatch.setattr(review_sample_ui, "state_conn", lambda: None)
    monkeypatch.setattr(review_sample_ui, "load_rows", lambda conn: [
        _row("A", observation_ids=["aktuell", "aktuell-2"]), _row("B", n=0, observation_ids=[]),
    ])
    app = AppTest.from_string('''
import streamlit as st
from ontologi.review_sample_ui import render_sample
render_sample([
    {"id": "gammal", "stem": "A", "sida": 1, "status": "godkänd"},
    {"id": "aktuell", "stem": "A", "sida": 1, "status": "ogranskad"},
    {"id": "aktuell-2", "stem": "A", "sida": 1, "status": "godkänd"},
], render_source=lambda row: st.text(f"PDF {row['stem']}:{row['sida']}"),
   render_observation=lambda row: st.text(f"Åtgärder för {row['id']}"))
''').run()
    assert not app.exception
    app.session_state["mordnatten_sample_manifest"] = build_sample([
        _row("A", observation_ids=["aktuell", "aktuell-2"]), _row("B", n=0, observation_ids=[]),
    ], seed="x")
    app.run()
    assert not app.exception
    assert any("1 bedömda" in el.value for el in app.caption)
    assert any("Sidor utan bedömda observationer · 1" in el.value for el in app.caption)
    app.selectbox(key="mordnatten_sample_page").select(("A", 1)).run()
    assert not app.exception
    assert [el.value for el in app.text if el.value.startswith("PDF ")] == ["PDF A:1"]
    assert [el.value for el in app.text if el.value.startswith("Åtgärder")] == ["Åtgärder för aktuell"]


def _machine_pages():
    rows = [_row("A", observation_ids=["a1", "a2"]), _row("B", observation_ids=["b1"]),
            _row("C", observation_ids=["c1"]), _row("D", observation_ids=["d1"])]
    statuses = {"a1": "maskinkontrollerad", "a2": "ogranskad", "b1": "ogranskad",
                "c1": "godkänd", "d1": "maskinkontrollerad"}
    return rows, statuses


def test_machine_stratum_draws_pages_with_machine_checked():
    from ontologi.review_sample import machine_rows

    rows, statuses = _machine_pages()
    machine = machine_rows(rows, statuses)
    result = build_sample(rows, seed="x", random_count=0, risk_count=0,
                          machine_rows=machine, machine_count=10)
    assert result["version"] == 2
    assert {e["pdf_stem"]: e["observation_ids"] for e in result["machine"]} == {
        "A": ["a1"], "D": ["d1"]}
    # Maskinsidor ingår inte också i slumpurvalet.
    again = build_sample(rows, seed="x", random_count=10, risk_count=0,
                         machine_rows=machine, machine_count=10)
    assert {e["pdf_stem"] for e in again["random"]} == {"B", "C"}


def test_same_seed_same_machine_sample():
    from ontologi.review_sample import machine_rows

    rows = [_row(f"S{i}", observation_ids=[f"o{i}"]) for i in range(12)]
    statuses = {f"o{i}": "maskinkontrollerad" for i in range(12)}
    machine = machine_rows(rows, statuses)
    first = build_sample(rows, seed="s", machine_rows=machine, machine_count=4)
    second = build_sample(rows[::-1], seed="s", machine_rows=machine[::-1], machine_count=4)
    assert first["machine"] == second["machine"] and len(first["machine"]) == 4


def test_v1_manifest_still_loads():
    rows = [_row("A"), _row("B")]
    v1 = json.loads(json.dumps(build_sample(rows, seed="x")))
    v1["version"] = 1
    v1.pop("machine")
    groups = compare_sample(v1, rows)
    assert set(groups) == {"random", "risk"}
