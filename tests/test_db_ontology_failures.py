"""Tabellen ontology_failures: misslyckade extraktionsförsök per (stam, sida) (migration 16)."""
import db
from db import SCHEMA_VERSION, connect, init_schema, schema_version


def _conn(tmp_path):
    c = connect(tmp_path / "s.db")
    init_schema(c)
    return c


def test_fresh_db_has_current_schema(tmp_path):
    c = _conn(tmp_path)
    try:
        assert schema_version(c) == SCHEMA_VERSION
        assert db.list_ontology_failures(c) == {}
    finally:
        c.close()


def test_attempts_count_up_for_same_text_and_version(tmp_path):
    c = _conn(tmp_path)
    try:
        assert db.record_ontology_failure(c, "A", 6, "h1", 1, "m", "LLM-svaret avklippt (length)") == 1
        assert db.record_ontology_failure(c, "A", 6, "h1", 1, "m", "LLM-svaret avklippt (length)") == 2
        rad = db.list_ontology_failures(c)[("A", 6)]
        assert rad["attempts"] == 2 and rad["text_hash"] == "h1" and rad["schemaversion"] == 1
    finally:
        c.close()


def test_new_text_or_version_restarts_count(tmp_path):
    c = _conn(tmp_path)
    try:
        db.record_ontology_failure(c, "A", 6, "h1", 1, "m", "x")
        db.record_ontology_failure(c, "A", 6, "h1", 1, "m", "x")
        assert db.record_ontology_failure(c, "A", 6, "h2", 1, "m", "x") == 1
        assert db.record_ontology_failure(c, "A", 6, "h2", 2, "m", "x") == 1
    finally:
        c.close()


def test_clear_removes_row(tmp_path):
    c = _conn(tmp_path)
    try:
        db.record_ontology_failure(c, "A", 6, "h1", 1, "m", "x")
        db.clear_ontology_failure(c, "A", 6)
        db.clear_ontology_failure(c, "B", 1)  # saknas — inget fel
        assert db.list_ontology_failures(c) == {}
    finally:
        c.close()


def test_migration_from_15_adds_table(tmp_path):
    path = tmp_path / "v15.db"
    c = connect(path)
    init_schema(c)
    c.execute("DROP TABLE ontology_failures")
    c.execute("DELETE FROM schema_version WHERE version > 15")
    c.execute("PRAGMA user_version = 15")
    c.commit()
    c.close()
    c = connect(path)
    try:
        init_schema(c)
        assert db.list_ontology_failures(c) == {}
        assert schema_version(c) == SCHEMA_VERSION
    finally:
        c.close()


def test_failure_resets_on_fingerprint_change(tmp_path):
    c = _conn(tmp_path)
    try:
        db.record_ontology_failure(c, "A", 6, "h1", 1, "m", "x", handelser_fp="f1")
        assert db.record_ontology_failure(c, "A", 6, "h1", 1, "m", "x", handelser_fp="f1") == 2
        assert db.list_ontology_failures(c)[("A", 6)]["handelser_fp"] == "f1"
        assert db.record_ontology_failure(c, "A", 6, "h1", 1, "m", "x", handelser_fp="f2") == 1
    finally:
        c.close()
