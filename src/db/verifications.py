"""Maskinkontroll av ontologiobservationer: kontroller, felräknare och stickprov (migration 18)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from typing import Any

from ._schema import now


def upsert_ontology_verification(conn: sqlite3.Connection, row: Mapping[str, Any]) -> None:
    """Skriv (eller ersätt) en maskinkontroll per (observation, kontrollversion).

    ``rules`` och ``verdict`` (dict) kodas till JSON; ``verified_at`` sätts här
    och ett tidigare återkallat läge (``revoked_at``) nollställs.
    """
    conn.execute(
        """
        INSERT INTO ontology_verifications(
            observation_id, pdf_stem, sida, text_hash, extraction_schemaversion,
            verify_version, profile, model, rules_json, verdict_json, outcome,
            reasons, cost_usd, verified_at, revoked_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
        ON CONFLICT(observation_id, verify_version) DO UPDATE SET
            pdf_stem                 = excluded.pdf_stem,
            sida                     = excluded.sida,
            text_hash                = excluded.text_hash,
            extraction_schemaversion = excluded.extraction_schemaversion,
            profile                  = excluded.profile,
            model                    = excluded.model,
            rules_json               = excluded.rules_json,
            verdict_json             = excluded.verdict_json,
            outcome                  = excluded.outcome,
            reasons                  = excluded.reasons,
            cost_usd                 = excluded.cost_usd,
            verified_at              = excluded.verified_at,
            revoked_at               = NULL
        """,
        (
            row["observation_id"], row["pdf_stem"], row["sida"], row["text_hash"],
            row["extraction_schemaversion"], row["verify_version"], row["profile"],
            row["model"], json.dumps(row["rules"], ensure_ascii=False),
            json.dumps(row["verdict"], ensure_ascii=False), row["outcome"],
            row["reasons"], row.get("cost_usd"), now(),
        ),
    )
    conn.commit()


def _decode_verification(row: sqlite3.Row) -> dict[str, Any]:
    """Avkoda en rad: ``rules_json``/``verdict_json`` blir ``rules``/``verdict``."""
    out = dict(row)
    out["rules"] = json.loads(out.pop("rules_json"))
    out["verdict"] = json.loads(out.pop("verdict_json"))
    return out


def list_ontology_verifications(
    conn: sqlite3.Connection, *, include_revoked: bool = False
) -> list[dict[str, Any]]:
    """Alla kontroller (återkallade bara på begäran), sorterade på observation och version."""
    where = "" if include_revoked else "WHERE revoked_at IS NULL "
    return [
        _decode_verification(row)
        for row in conn.execute(
            f"SELECT * FROM ontology_verifications {where}"
            "ORDER BY observation_id, verify_version"
        )
    ]


def verified_observation_ids(conn: sqlite3.Connection, verify_version: int) -> set[str]:
    """Observationer som har en gällande (ej återkallad) kontroll av versionen."""
    return {
        row[0]
        for row in conn.execute(
            "SELECT observation_id FROM ontology_verifications "
            "WHERE verify_version=? AND revoked_at IS NULL",
            (verify_version,),
        )
    }


def revoke_verifications(conn: sqlite3.Connection, model: str, verify_version: int) -> list[str]:
    """Återkalla en modells gällande kontroller av en version; returnera berörda id:n."""
    ids = [
        row[0]
        for row in conn.execute(
            "SELECT observation_id FROM ontology_verifications "
            "WHERE model=? AND verify_version=? AND revoked_at IS NULL "
            "ORDER BY observation_id",
            (model, verify_version),
        )
    ]
    conn.execute(
        "UPDATE ontology_verifications SET revoked_at=? "
        "WHERE model=? AND verify_version=? AND revoked_at IS NULL",
        (now(), model, verify_version),
    )
    conn.commit()
    return ids


def record_verification_failure(
    conn: sqlite3.Connection, observation_id: str, verify_version: int,
    model: str, reason: str,
) -> int:
    """Räkna upp ett misslyckat kontrollförsök och returnera antalet försök."""
    row = conn.execute(
        "SELECT attempts FROM ontology_verification_failures "
        "WHERE observation_id=? AND verify_version=?",
        (observation_id, verify_version),
    ).fetchone()
    attempts = row["attempts"] + 1 if row is not None else 1
    conn.execute(
        """
        INSERT INTO ontology_verification_failures(
            observation_id, verify_version, model, reason, attempts, last_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(observation_id, verify_version) DO UPDATE SET
            model    = excluded.model,
            reason   = excluded.reason,
            attempts = excluded.attempts,
            last_at  = excluded.last_at
        """,
        (observation_id, verify_version, model, reason, attempts, now()),
    )
    conn.commit()
    return attempts


def clear_verification_failure(
    conn: sqlite3.Connection, observation_id: str, verify_version: int
) -> None:
    """Ta bort felräknaren för en observation (efter ett lyckat försök)."""
    conn.execute(
        "DELETE FROM ontology_verification_failures "
        "WHERE observation_id=? AND verify_version=?",
        (observation_id, verify_version),
    )
    conn.commit()


def list_verification_failures(
    conn: sqlite3.Connection,
) -> dict[tuple[str, int], dict[str, Any]]:
    """Alla felräknare, nycklade på (observation, kontrollversion)."""
    return {
        (row["observation_id"], row["verify_version"]): dict(row)
        for row in conn.execute("SELECT * FROM ontology_verification_failures")
    }


def record_sample_draws(conn: sqlite3.Connection, rows: list[Mapping[str, Any]]) -> None:
    """Spara stickprovsdragningar (observation, frö); en upprepad dragning ersätts."""
    stamp = now()
    conn.executemany(
        """
        INSERT INTO ontology_verification_samples(
            observation_id, seed, model, verify_version, drawn_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(observation_id, seed) DO UPDATE SET
            model          = excluded.model,
            verify_version = excluded.verify_version,
            drawn_at       = excluded.drawn_at
        """,
        [
            (r["observation_id"], str(r["seed"]), r["model"], r["verify_version"], stamp)
            for r in rows
        ],
    )
    conn.commit()


def list_sample_draws(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Alla stickprovsdragningar, sorterade på frö och observation."""
    return [
        dict(row)
        for row in conn.execute(
            "SELECT * FROM ontology_verification_samples ORDER BY seed, observation_id"
        )
    ]
