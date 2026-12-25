"""Tabellerna för maskinkontroll av ontologiobservationer (migration 18)."""
import db
from db import connect, init_schema, schema_version

NYA_TABELLER = {
    "ontology_verifications",
    "ontology_verification_failures",
    "ontology_verification_samples",
}


def _conn(tmp_path):
    c = connect(tmp_path / "s.db")
    init_schema(c)
    return c


def _row(**over):
    row = {
        "observation_id": "o1", "pdf_stem": "A", "sida": 3, "text_hash": "h",
        "extraction_schemaversion": 1, "verify_version": 1, "profile": "p",
        "model": "m", "rules": {"a": 1}, "verdict": {"ok": True, "n": [1, 2]},
        "outcome": "bekräftad", "reasons": "stämmer", "cost_usd": 0.01,
    }
    row.update(over)
    return row


def _tables(c):
    return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_migration_19_creates_tables(tmp_path):
    c = _conn(tmp_path)
    try:
        # Gör om databasen till version 18 och uppgradera den.
        for t in NYA_TABELLER:
            c.execute(f"DROP TABLE {t}")
        c.execute("DELETE FROM schema_version")
        c.execute("INSERT INTO schema_version(version, applied_at) VALUES (18, 'x')")
        c.execute("PRAGMA user_version=18")
        c.commit()
        assert schema_version(c) == 18
        init_schema(c)
        assert schema_version(c) == db.SCHEMA_VERSION
        assert c.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert _tables(c) >= NYA_TABELLER
    finally:
        c.close()


def test_upsert_and_list_roundtrip(tmp_path):
    c = _conn(tmp_path)
    try:
        db.upsert_ontology_verification(c, _row())
        [r] = db.list_ontology_verifications(c)
        assert r["rules"] == {"a": 1} and r["verdict"] == {"ok": True, "n": [1, 2]}
        assert r["outcome"] == "bekräftad" and r["revoked_at"] is None and r["verified_at"]
        assert db.verified_observation_ids(c, 1) == {"o1"}
        assert db.verified_observation_ids(c, 2) == set()
    finally:
        c.close()


def test_failure_counter_increments(tmp_path):
    c = _conn(tmp_path)
    try:
        assert db.record_verification_failure(c, "o1", 1, "m", "avklippt") == 1
        assert db.record_verification_failure(c, "o1", 1, "m", "avklippt") == 2
        assert db.list_verification_failures(c)[("o1", 1)]["attempts"] == 2
        db.clear_verification_failure(c, "o1", 1)
        assert db.list_verification_failures(c) == {}
    finally:
        c.close()


def test_revoke_marks_and_hides(tmp_path):
    c = _conn(tmp_path)
    try:
        db.upsert_ontology_verification(c, _row())
        db.upsert_ontology_verification(c, _row(observation_id="o2", model="annan"))
        assert db.revoke_verifications(c, "m", 1) == ["o1"]
        assert [r["observation_id"] for r in db.list_ontology_verifications(c)] == ["o2"]
        alla = db.list_ontology_verifications(c, include_revoked=True)
        assert [r["observation_id"] for r in alla] == ["o1", "o2"]
        assert alla[0]["revoked_at"]
        assert db.verified_observation_ids(c, 1) == {"o2"}
    finally:
        c.close()


def test_sample_draws_roundtrip(tmp_path):
    c = _conn(tmp_path)
    try:
        rows = [{"observation_id": "o1", "seed": "7", "model": "m", "verify_version": 1}]
        db.record_sample_draws(c, rows)
        db.record_sample_draws(c, rows)
        [d] = db.list_sample_draws(c)
        assert d["observation_id"] == "o1" and d["seed"] == "7"
    finally:
        c.close()
