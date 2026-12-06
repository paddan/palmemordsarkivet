"""Reproducerbara stickprov ur Mordnattens senaste extraktionsresultat."""
from __future__ import annotations

import hashlib
import json
import sqlite3

import db
from ontologi import status as ostatus
from ontologi.load_graph import extraction_hash, observation_id
from web_log import get_logger

_LOG = get_logger("mordnatten")
_LOW_QUALITY = 30
_FIELDS = ("pdf_stem", "sida", "text_hash", "extraction_hash", "extracted_at",
           "profile", "model", "n_observationer")


def load_rows(conn: sqlite3.Connection) -> list[dict]:
    """Läs extraktioner och fel samt OCR-poäng för provets riskurval."""
    rows = []
    for item in db.list_ontology_extractions(conn):
        digest = extraction_hash(item)
        parsed = item.get("parsed") or {}
        rows.append({
            **{key: item.get(key) for key in _FIELDS},
            "extraction_hash": digest,
            "varningar": parsed.get("varningar") or [],
            "observation_ids": [
                observation_id(item["pdf_stem"], item["sida"], obs["index"], digest)
                for obs in parsed.get("observationer") or []
            ],
        })
    failures = db.list_ontology_failures(conn)
    for item in failures.values():
        # Felräkningen har modell och tid, men lagrar ingen profil.
        rows.append({
            **{key: item.get(key) for key in _FIELDS},
            "extracted_at": item["last_at"], "attempts": item["attempts"],
            "reason": item["reason"],
        })
    result = list(_latest_rows(rows).values())
    for row in result:
        quality = db.get_quality_page(conn, row["pdf_stem"], row["sida"])
        row["quality_score"] = quality["score"] if quality is not None else None
    _LOG.debug("Stickprovsunderlag: %d sidor från %d extraktions- och felrader", len(result), len(rows))
    return result


def _latest_rows(rows: list[dict]) -> dict[tuple[str, int], dict]:
    latest: dict[tuple[str, int], dict] = {}
    for row in rows:
        key = _key(row)
        current = latest.get(key)
        if current is None or _row_order(row) > _row_order(current):
            latest[key] = row
    return latest


def _key(row: dict) -> tuple[str, int]:
    return row["pdf_stem"], row["sida"]


def _row_order(row: dict) -> tuple[str, bool, str]:
    return str(row.get("extracted_at") or ""), bool(row.get("extraction_hash")), str(
        row.get("extraction_hash") or row.get("text_hash") or ""
    )


def _risk(row: dict) -> tuple[str, ...]:
    reasons = []
    if row.get("attempts", 0):
        reasons.append("Misslyckad extraktion")
    if row.get("varningar"):
        reasons.append("Extraktionsvarning")
    score = row.get("quality_score")
    if score is not None and score < _LOW_QUALITY:
        reasons.append("Låg OCR-kvalitet")
    return tuple(reasons)


def machine_rows(rows: list[dict], statuses: dict[str, str]) -> list[dict]:
    """Sidor med minst en maskinkontrollerad observation; `observation_ids` begränsas till dem.

    `statuses` är grafens status per observations-id (samma rader som granskningsvyn har).
    """
    result = []
    for row in _latest_rows(rows).values():
        ids = [oid for oid in row.get("observation_ids") or []
               if statuses.get(oid) == ostatus.MASKINKONTROLLERAD]
        if ids:
            result.append({**row, "observation_ids": ids})
    return result


def _entry(row: dict, *, random: bool = False, machine: bool = False) -> dict:
    entry = {
        **{key: row.get(key) for key in _FIELDS},
        "reasons": ["Slumpurval"] if random else list(_risk(row)),
    }
    if machine:
        entry["reasons"] = ["Maskinkontrollerad"]
        entry["observation_ids"] = list(row.get("observation_ids") or [])
    return entry


def build_sample(rows: list[dict], *, seed: str, random_count: int = 20,
                 risk_count: int = 10, machine_rows: list[dict] | None = None,
                 machine_count: int = 10) -> dict:
    """Dra först det maskinkontrollerade stratumet, sedan slumpurvalet och risksidorna.

    `machine_rows` är sidor (se `machine_rows()` ovan) vars `observation_ids` bara är
    maskinkontrollerade id:n; stratumet är sidbaserat och dras med samma frö-hash.
    """
    if random_count < 0 or risk_count < 0 or machine_count < 0:
        raise ValueError("Stickprovsstorlek får inte vara negativ.")
    latest = _latest_rows(rows)

    def shuffle_key(key: tuple[str, int]) -> tuple[str, tuple[str, int]]:
        data = json.dumps([seed, *key], ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(data.encode()).hexdigest(), key

    machine_pages = {_key(row): row for row in machine_rows or []
                     if _key(row) in latest and row.get("observation_ids")}
    machine_keys = sorted(machine_pages, key=shuffle_key)[:machine_count]
    pool = {key: row for key, row in latest.items() if key not in machine_keys}
    random_keys = sorted(pool, key=shuffle_key)[:random_count]
    remainder = pool.keys() - set(random_keys)
    risk_rows = [latest[key] for key in remainder if _risk(latest[key])]
    risk_rows.sort(key=lambda row: (
        -bool(row.get("attempts")), -bool(row.get("varningar")),
        row.get("quality_score") if row.get("quality_score") is not None else 100,
        _key(row),
    ))
    result: dict = {
        "version": 2, "seed": seed, "population": len(latest),
        "random": [_entry(latest[key], random=True) for key in random_keys],
        "risk": [_entry(row) for row in risk_rows[:risk_count]],
        "machine": [_entry({**latest[key], "observation_ids": machine_pages[key]["observation_ids"]},
                           machine=True) for key in machine_keys],
    }
    _LOG.debug("Stickprov ur %d sidor: %d maskin (av %d), %d slump, %d risk av %d kandidater",
               len(latest), len(machine_keys), len(machine_pages), len(result["random"]),
               len(result["risk"]), len(risk_rows))
    return result


def _same_revision(saved: dict, current: dict) -> bool:
    if any(saved.get(key) != current.get(key) for key in ("text_hash", "extraction_hash")):
        return False
    return bool(saved.get("extraction_hash")) or _row_order(saved) == _row_order(current)


def compare_sample(sample: dict, rows: list[dict]) -> dict[str, list[dict]]:
    """Jämför sparade sidversioner med aktuellt underlag, oberoende av filter."""
    if not isinstance(sample, dict) or sample.get("version") not in (1, 2):
        raise ValueError("Urvalsfilen måste vara ett stickprovsmanifest i version 1 eller 2.")
    current = _latest_rows(rows)
    groups: dict[str, list[dict]] = {}
    seen: set[tuple[str, int]] = set()
    # Version 1 saknar det maskinkontrollerade stratumet.
    labels = ("random", "risk") if sample["version"] == 1 else ("random", "risk", "machine")
    for label in labels:
        entries = sample.get(label)
        if not isinstance(entries, list) or len(entries) > 100:
            raise ValueError("Urvalsfilen innehåller en ogiltig stickprovsgrupp.")
        groups[label] = []
        for saved in entries:
            if (not isinstance(saved, dict) or not isinstance(saved.get("pdf_stem"), str)
                    or not saved["pdf_stem"] or type(saved.get("sida")) is not int
                    or saved["sida"] < 1 or _key(saved) in seen):
                raise ValueError("Urvalsfilen innehåller en ogiltig eller upprepad sida.")
            ids = saved.get("observation_ids")
            if label == "machine" and (not isinstance(ids, list) or len(ids) > 500
                                       or not all(isinstance(i, str) for i in ids)):
                raise ValueError("Urvalsfilen innehåller ogiltiga observations-id:n.")
            key = _key(saved)
            seen.add(key)
            live = current.get(key)
            change = "saknas" if live is None else (
                "oförändrad" if _same_revision(saved, live) else "ändrad"
            )
            groups[label].append({**saved, "change": change, "current": live})
    _LOG.debug("Kontrollerade %d sparade stickprovssidor mot aktuellt underlag", len(seen))
    return groups
