"""Tabellen ontology_extractions: rå modellutdata per (stam, sida) (migration 15)."""
import pytest

import db
from db import SCHEMA_VERSION, connect, init_schema, schema_version


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "state.db")
    init_schema(c)
    yield c
    c.close()


def _row(**over):
    row = {
        "pdf_stem": "EAE621-00 — PM", "sida": 3, "text_hash": "h1",
        "schemaversion": 1, "profile": "Standard", "model": "m1",
        "raw": '{"observationer": []}', "parsed": {"observationer": []},
        "n_observationer": 0,
    }
    row.update(over)
    return row


def test_fresh_db_has_ontology_extractions(tmp_path):
    c = connect(tmp_path / "fresh.db")
    try:
        init_schema(c)
        assert SCHEMA_VERSION >= 15
        assert schema_version(c) == SCHEMA_VERSION
        assert db.list_ontology_extractions(c) == []
    finally:
        c.close()


def test_migration_from_14_adds_table(tmp_path):
    path = tmp_path / "v14.db"
    c = connect(path)
    init_schema(c)
    c.execute("DROP TABLE ontology_extractions")
    c.execute("DELETE FROM schema_version WHERE version >= 15")
    c.execute("PRAGMA user_version = 14")
    c.commit()
    c.close()
    c = connect(path)
    try:
        init_schema(c)
        assert db.list_ontology_extractions(c) == []
        assert schema_version(c) == SCHEMA_VERSION
    finally:
        c.close()


def test_db_roundtrip_and_overwrite(conn):
    assert db.get_ontology_extraction(conn, "EAE621-00 — PM", 3) is None
    db.upsert_ontology_extraction(conn, _row())
    db.upsert_ontology_extraction(
        conn,
        _row(
            text_hash="h2", model="m2", n_observationer=1,
            parsed={"observationer": [{"utdrag": "å ä ö"}]},
        ),
    )
    rows = db.list_ontology_extractions(conn)
    assert len(rows) == 1
    got = db.get_ontology_extraction(conn, "EAE621-00 — PM", 3)
    assert got == rows[0]
    assert got["text_hash"] == "h2" and got["model"] == "m2"
    assert got["n_observationer"] == 1
    assert got["parsed"] == {"observationer": [{"utdrag": "å ä ö"}]}
    assert got["extracted_at"]


def test_list_is_sorted_by_stem_and_page(conn):
    db.upsert_ontology_extraction(conn, _row(pdf_stem="b", sida=1))
    db.upsert_ontology_extraction(conn, _row(pdf_stem="a", sida=2))
    db.upsert_ontology_extraction(conn, _row(pdf_stem="a", sida=1))
    assert [(r["pdf_stem"], r["sida"]) for r in db.list_ontology_extractions(conn)] == [
        ("a", 1), ("a", 2), ("b", 1),
    ]


def test_migration_18_adds_fingerprint_columns(tmp_path):
    path = tmp_path / "v17.db"
    c = connect(path)
    init_schema(c)
    for tabell in ("ontology_extractions", "ontology_failures"):
        c.execute(f"ALTER TABLE {tabell} DROP COLUMN handelser_fp")
    c.execute("DELETE FROM schema_version WHERE version >= 18")
    c.execute("PRAGMA user_version = 17")
    c.commit()
    c.close()
    c = connect(path)
    try:
        init_schema(c)
        assert schema_version(c) == SCHEMA_VERSION
        for tabell in ("ontology_extractions", "ontology_failures"):
            kolumner = {r[1] for r in c.execute(f"PRAGMA table_info({tabell})")}
            assert "handelser_fp" in kolumner
    finally:
        c.close()


def test_upsert_and_list_keep_fingerprint(conn):
    db.upsert_ontology_extraction(conn, _row(handelser_fp="fp1"))
    assert db.list_ontology_extractions(conn)[0]["handelser_fp"] == "fp1"
    db.upsert_ontology_extraction(conn, _row())
    assert db.list_ontology_extractions(conn)[0]["handelser_fp"] is None


def test_extraktioner_med_handelser_fp_counts(conn):
    db.upsert_ontology_extraction(conn, _row(sida=1, handelser_fp="nytt"))
    db.upsert_ontology_extraction(conn, _row(sida=2, handelser_fp="gammalt"))
    db.upsert_ontology_extraction(conn, _row(sida=3, handelser_fp="gammalt"))
    db.upsert_ontology_extraction(conn, _row(sida=4))  # NULL är redan inaktuell
    assert db.extraktioner_med_handelser_fp(conn, "nytt") == 1
    assert db.extraktioner_med_handelser_fp(conn, "gammalt") == 2
    assert db.extraktioner_med_handelser_fp(conn, "okänt") == 0
