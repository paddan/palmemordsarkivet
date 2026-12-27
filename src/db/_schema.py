"""Kärna för state.db: konstanter, schema, migrationer, anslutning och gemensamma hjälpare.

Domänmodulerna i paketet importerar härifrån. Här finns ingen domänlogik
bortsett från de små hjälparna längst ned."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[2]

DEFAULT_DB: Path = Path(os.environ.get("STATE_DB", str(ROOT / "generated" / "db" / "state.db")))

SCHEMA_VERSION: int = 21

LLM_USAGE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS llm_usage (
    profile          TEXT PRIMARY KEY,
    calls            INTEGER NOT NULL DEFAULT 0,
    input_tokens     INTEGER NOT NULL DEFAULT 0,
    output_tokens    INTEGER NOT NULL DEFAULT 0,
    cache_hit_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd         REAL    NOT NULL DEFAULT 0,
    cost_partial     INTEGER NOT NULL DEFAULT 0,
    last_model       TEXT    NOT NULL DEFAULT '',
    updated_at       TEXT    NOT NULL
);
"""

GRAPH_REVIEW_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS graph_review_decisions (
    item_key TEXT PRIMARY KEY,
    source_hash TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('keep', 'exclude', 'replace')),
    target_json TEXT NOT NULL,
    note TEXT NOT NULL CHECK(length(trim(note)) > 0),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS graph_review_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_key TEXT NOT NULL,
    source_hash TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('keep', 'exclude', 'replace', 'reset')),
    target_json TEXT NOT NULL,
    note TEXT NOT NULL CHECK(length(trim(note)) > 0),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS graph_review_suggestions (
    item_key TEXT NOT NULL,
    source_hash TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('keep', 'exclude', 'replace')),
    target_json TEXT NOT NULL,
    note TEXT NOT NULL,
    evidence TEXT NOT NULL,
    profile TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending', 'accepted', 'rejected')),
    PRIMARY KEY(item_key, source_hash)
);
CREATE TABLE IF NOT EXISTS graph_review_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS graph_name_rules (
    typ TEXT NOT NULL CHECK(typ IN ('person', 'plats', 'organisation')),
    source TEXT NOT NULL CHECK(length(trim(source)) > 0),
    source_norm TEXT NOT NULL,
    target TEXT NOT NULL CHECK(length(trim(target)) > 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (typ, source_norm)
);
"""

PAGE_READINGS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS pdf_page_readings (
    id              INTEGER PRIMARY KEY,
    pdf_stem        TEXT NOT NULL,
    page_num        INTEGER NOT NULL,
    engine          TEXT NOT NULL,
    text            TEXT,
    markdown        TEXT,
    layout_json     TEXT,
    engine_identity TEXT,
    score           REAL,
    recorded_at     TEXT NOT NULL,
    reason          TEXT NOT NULL CHECK(reason IN ('rescan', 'restore', 'rejected'))
);
CREATE INDEX IF NOT EXISTS idx_page_readings_page
    ON pdf_page_readings(pdf_stem, page_num)
"""

DOCUMENT_META_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS document_meta (
    pdf_stem          TEXT PRIMARY KEY,
    arkiv             TEXT NOT NULL CHECK(arkiv IN ('palme', 'wpu')),
    nr                TEXT,
    titel             TEXT NOT NULL,
    bestallt          TEXT,
    upplagt           TEXT,
    anmarkning        TEXT,
    antal_sidor       INTEGER,
    dokumentdatum     TEXT,
    uppslag_json      TEXT NOT NULL DEFAULT '[]',
    hanvisningar_json TEXT NOT NULL DEFAULT '[]',
    avkortat          INTEGER NOT NULL DEFAULT 0,
    updated_at        TEXT NOT NULL
)
"""

ONTOLOGY_EXTRACTIONS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS ontology_extractions (
    pdf_stem        TEXT NOT NULL,
    sida            INTEGER NOT NULL,
    text_hash       TEXT NOT NULL,
    schemaversion   INTEGER NOT NULL,
    profile         TEXT NOT NULL,
    model           TEXT NOT NULL,
    raw             TEXT NOT NULL,
    parsed_json     TEXT NOT NULL,
    n_observationer INTEGER NOT NULL,
    extracted_at    TEXT NOT NULL,
    handelser_fp    TEXT,
    PRIMARY KEY (pdf_stem, sida)
)
"""

ONTOLOGY_FAILURES_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS ontology_failures (
    pdf_stem      TEXT NOT NULL,
    sida          INTEGER NOT NULL,
    text_hash     TEXT NOT NULL,
    schemaversion INTEGER NOT NULL,
    model         TEXT NOT NULL,
    reason        TEXT NOT NULL,
    attempts      INTEGER NOT NULL,
    last_at       TEXT NOT NULL,
    handelser_fp  TEXT,
    PRIMARY KEY (pdf_stem, sida)
)
"""

TRANSLATIONS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS translations (
    text_key   TEXT PRIMARY KEY,
    language   TEXT NOT NULL,
    status     TEXT NOT NULL CHECK(status IN ('ok', 'rejected')),
    text       TEXT NOT NULL,
    reason     TEXT,
    profile    TEXT NOT NULL,
    model      TEXT NOT NULL,
    created_at TEXT NOT NULL
)
"""

ONTOLOGY_VERIFICATIONS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS ontology_verifications (
    observation_id           TEXT NOT NULL,
    pdf_stem                 TEXT NOT NULL,
    sida                     INTEGER NOT NULL,
    text_hash                TEXT NOT NULL,
    extraction_schemaversion INTEGER NOT NULL,
    verify_version           INTEGER NOT NULL,
    profile                  TEXT NOT NULL,
    model                    TEXT NOT NULL,
    rules_json               TEXT NOT NULL,
    verdict_json             TEXT NOT NULL,
    outcome                  TEXT NOT NULL,
    reasons                  TEXT NOT NULL,
    cost_usd                 REAL,
    verified_at              TEXT NOT NULL,
    revoked_at               TEXT,
    PRIMARY KEY (observation_id, verify_version)
);
CREATE TABLE IF NOT EXISTS ontology_verification_failures (
    observation_id TEXT NOT NULL,
    verify_version INTEGER NOT NULL,
    model          TEXT NOT NULL,
    reason         TEXT NOT NULL,
    attempts       INTEGER NOT NULL,
    last_at        TEXT NOT NULL,
    PRIMARY KEY (observation_id, verify_version)
);
CREATE TABLE IF NOT EXISTS ontology_verification_samples (
    observation_id TEXT NOT NULL,
    seed           TEXT NOT NULL,
    model          TEXT NOT NULL,
    verify_version INTEGER NOT NULL,
    drawn_at       TEXT NOT NULL,
    PRIMARY KEY (observation_id, seed)
)
"""

UNMASK_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS unmask_targets (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    pdf_stem       TEXT NOT NULL,
    page_num       INTEGER NOT NULL,
    mask_index     INTEGER NOT NULL,
    page_hash      TEXT NOT NULL,
    context_before TEXT NOT NULL DEFAULT '',
    context_after  TEXT NOT NULL DEFAULT '',
    active         INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    UNIQUE(pdf_stem, page_num, mask_index, page_hash)
);
CREATE INDEX IF NOT EXISTS idx_unmask_targets_active
    ON unmask_targets(active, pdf_stem, page_num, mask_index);

CREATE TABLE IF NOT EXISTS unmask_runs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    profile           TEXT NOT NULL,
    model             TEXT NOT NULL,
    prompt_version    INTEGER NOT NULL,
    params_json       TEXT NOT NULL,
    status            TEXT NOT NULL CHECK(status IN ('running', 'succeeded', 'failed', 'cancelled', 'dry_run')),
    started_at        TEXT NOT NULL,
    finished_at       TEXT,
    selected_targets  INTEGER NOT NULL DEFAULT 0,
    processed_targets INTEGER NOT NULL DEFAULT 0,
    suggestions       INTEGER NOT NULL DEFAULT 0,
    errors            INTEGER NOT NULL DEFAULT 0,
    cost_usd          REAL,
    web_searches      INTEGER NOT NULL DEFAULT 0,
    note              TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS unmask_results (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id       INTEGER NOT NULL REFERENCES unmask_runs(id) ON DELETE CASCADE,
    target_id    INTEGER NOT NULL REFERENCES unmask_targets(id) ON DELETE CASCADE,
    fingerprint  TEXT NOT NULL,
    status       TEXT NOT NULL CHECK(status IN ('forslag', 'inga_forslag', 'fel')),
    reason       TEXT NOT NULL DEFAULT '',
    web_searches INTEGER NOT NULL DEFAULT 0,
    cost_usd     REAL,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_unmask_results_target
    ON unmask_results(target_id, fingerprint, status);

CREATE TABLE IF NOT EXISTS unmask_suggestions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    target_id   INTEGER NOT NULL REFERENCES unmask_targets(id) ON DELETE CASCADE,
    run_id      INTEGER NOT NULL REFERENCES unmask_runs(id) ON DELETE CASCADE,
    varde       TEXT NOT NULL,
    kategori    TEXT NOT NULL CHECK(kategori IN ('namn', 'adress', 'telefon', 'personnummer', 'datum', 'organisation', 'annat')),
    sakerhet    TEXT NOT NULL CHECK(sakerhet IN ('hog', 'medel', 'lag')),
    motivering  TEXT NOT NULL,
    status      TEXT NOT NULL CHECK(status IN ('pending', 'accepted', 'rejected', 'superseded')),
    created_at  TEXT NOT NULL,
    reviewed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_unmask_suggestions_target
    ON unmask_suggestions(target_id, status);

CREATE TABLE IF NOT EXISTS unmask_evidence (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    suggestion_id INTEGER NOT NULL REFERENCES unmask_suggestions(id) ON DELETE CASCADE,
    typ           TEXT NOT NULL CHECK(typ IN ('arkiv', 'webb')),
    source        TEXT,
    page          INTEGER,
    citat         TEXT,
    url           TEXT,
    titel         TEXT,
    utdrag        TEXT
);
CREATE INDEX IF NOT EXISTS idx_unmask_evidence_suggestion
    ON unmask_evidence(suggestion_id)
"""

SCHEMA_SQL = (
    GRAPH_REVIEW_SCHEMA_SQL + LLM_USAGE_SCHEMA_SQL + PAGE_READINGS_SCHEMA_SQL
    + ";\n" + DOCUMENT_META_SCHEMA_SQL + ";\n"
    + ONTOLOGY_EXTRACTIONS_SCHEMA_SQL + ";\n"
    + ONTOLOGY_FAILURES_SCHEMA_SQL + ";\n"
    + ONTOLOGY_VERIFICATIONS_SCHEMA_SQL + ";\n"
    + TRANSLATIONS_SCHEMA_SQL + ";\n"
    + UNMASK_SCHEMA_SQL + ";\n"
) + """
CREATE TABLE IF NOT EXISTS schema_version (
    version    INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

-- Obs: SQLite tillåter inte uttryck (COALESCE) i table-level PRIMARY KEY.
-- Vi uttrycker samma unikhetskrav via ett UNIQUE INDEX istället.
CREATE TABLE IF NOT EXISTS downloads (
    source        TEXT NOT NULL,
    drive_id      TEXT,
    url           TEXT,
    filename      TEXT NOT NULL,
    sha1          TEXT,
    bytes         INTEGER,
    downloaded_at TEXT NOT NULL,
    note          TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_downloads_pk
    ON downloads(source, COALESCE(drive_id, url));
CREATE INDEX IF NOT EXISTS idx_downloads_sha1 ON downloads(sha1);

CREATE TABLE IF NOT EXISTS pdf_files (
    pdf_stem                  TEXT PRIMARY KEY,
    source                    TEXT NOT NULL,
    pdf_path                  TEXT NOT NULL,
    redaction_checked_at      TEXT,
    has_redactions            INTEGER,
    merged_at                 TEXT,
    normalized_at             TEXT,
    text_mtime                REAL,
    tesseract_done_at         TEXT,
    tesseract_failed          INTEGER DEFAULT 0,
    tesseract_blacklisted_at  TEXT,
    surya_failed_at           TEXT
);

CREATE TABLE IF NOT EXISTS pdf_pages (
    pdf_stem     TEXT NOT NULL,
    page_num     INTEGER NOT NULL,
    engine       TEXT NOT NULL,
    text         TEXT,
    score        REAL,
    processed_at TEXT NOT NULL,
    markdown        TEXT,
    layout_json     TEXT,
    engine_identity TEXT,
    PRIMARY KEY (pdf_stem, page_num)
);

CREATE TABLE IF NOT EXISTS quality (
    pdf_stem            TEXT PRIMARY KEY,
    score               REAL,
    chars               INTEGER,
    pct_swe             REAL,
    junk_ratio          REAL,
    short_word_ratio    REAL,
    long_word_ratio     REAL,
    digit_in_word_ratio REAL,
    avg_word_len        REAL,
    vowel_ratio         REAL,
    source_type         TEXT,
    text_mtime          REAL,
    scored_at           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quality_pages (
    pdf_stem    TEXT NOT NULL,
    page_num    INTEGER NOT NULL,
    score       REAL,
    chars       INTEGER,
    image_page  INTEGER,
    payload     TEXT,
    scored_at   TEXT NOT NULL,
    PRIMARY KEY (pdf_stem, page_num)
);

CREATE TABLE IF NOT EXISTS ingest (
    pdf_stem    TEXT PRIMARY KEY,
    text_mtime  REAL NOT NULL,
    chunks      INTEGER,
    indexed_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS llm_corrections (
    pdf_stem     TEXT NOT NULL,
    page_num     INTEGER NOT NULL,
    corrected_at TEXT NOT NULL,
    PRIMARY KEY (pdf_stem, page_num)
);

CREATE TABLE IF NOT EXISTS wpu_decisions (
    pdf_stem    TEXT PRIMARY KEY,
    decided_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS doc_entities (
    pdf_stem     TEXT NOT NULL,
    page_num     INTEGER NOT NULL,
    payload      TEXT NOT NULL,
    model        TEXT,
    extracted_at TEXT NOT NULL,
    PRIMARY KEY (pdf_stem, page_num)
);

CREATE TABLE IF NOT EXISTS casebook_entries (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    question      TEXT NOT NULL,
    answer        TEXT NOT NULL,
    mode          TEXT NOT NULL,
    backend       TEXT,
    model         TEXT,
    sources_json  TEXT NOT NULL,
    entities_json TEXT NOT NULL,
    note          TEXT,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_casebook_entries_created
    ON casebook_entries(created_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS source_bookmarks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    source     TEXT NOT NULL,
    page       INTEGER NOT NULL DEFAULT 0,
    nr         TEXT,
    title      TEXT,
    note       TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(source, page)
);
CREATE INDEX IF NOT EXISTS idx_source_bookmarks_updated
    ON source_bookmarks(updated_at DESC, id DESC);

-- Fritextanteckningar (utredarens marginalanteckningar) knutna till en
-- specifik källa/sida. Till skillnad från bokmärken kan en källa/sida ha
-- flera anteckningar, så ingen UNIQUE(source, page) — id är nyckeln.
CREATE TABLE IF NOT EXISTS source_annotations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    source     TEXT NOT NULL,
    page       INTEGER NOT NULL DEFAULT 0,
    nr         TEXT,
    title      TEXT,
    quote      TEXT,
    note       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_source_annotations_source
    ON source_annotations(source, page);
CREATE INDEX IF NOT EXISTS idx_source_annotations_updated
    ON source_annotations(updated_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS map_places (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    lat        REAL NOT NULL,
    lon        REAL NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_map_places_name
    ON map_places(name COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS admin_jobs (
    id                  TEXT PRIMARY KEY,
    operation           TEXT NOT NULL,
    params_json         TEXT NOT NULL,
    status              TEXT NOT NULL,
    active_slot         INTEGER,
    pid                 INTEGER,
    created_at          TEXT NOT NULL,
    started_at          TEXT,
    heartbeat_at        TEXT,
    finished_at         TEXT,
    current_step        TEXT,
    completed_units     INTEGER NOT NULL DEFAULT 0,
    total_units         INTEGER,
    message             TEXT,
    log_path            TEXT NOT NULL,
    exit_code           INTEGER,
    error               TEXT,
    cancel_requested_at TEXT,
    CHECK (active_slot IS NULL OR active_slot = 1),
    CHECK (status IN (
        'queued', 'running', 'cancel_requested',
        'succeeded', 'failed', 'cancelled', 'interrupted'
    ))
);

CREATE UNIQUE INDEX IF NOT EXISTS admin_jobs_one_active
    ON admin_jobs(active_slot)
    WHERE active_slot = 1;

CREATE INDEX IF NOT EXISTS idx_admin_jobs_created
    ON admin_jobs(created_at DESC, id DESC);
"""


def now() -> str:
    """Returnera ISO-timestamp i UTC med sekundprecision."""
    return datetime.now(UTC).replace(microsecond=0).isoformat()


class _Migration(NamedTuple):
    version: int
    name: str
    apply: Callable[[sqlite3.Connection], None]


class ActiveAdminJobError(RuntimeError):
    """Kastas när ett nytt jobb försöker starta medan ett annat är aktivt."""

    def __init__(self, active_job_id: str) -> None:
        super().__init__(f"Ett jobb körs redan: {active_job_id}")
        self.active_job_id = active_job_id


class DuplicateAdminJobError(RuntimeError):
    """Kastas när ett jobb-id redan finns i admin_jobs (PK-kollision)."""

    def __init__(self, job_id: str) -> None:
        super().__init__(f"Ett jobb med id {job_id} finns redan")
        self.job_id = job_id


class InvalidAdminJobTransition(RuntimeError):
    """Kastas när en jobbstatusövergång inte är tillåten."""


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone()
    return row is not None


def _state_tables(conn: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%'"
        )
    }


def _ensure_schema_version_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_version (
            version    INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL
        )
        """
    )


def schema_version(conn: sqlite3.Connection) -> int:
    """Returnera högsta tillämpade schema-version, eller 0 för omarkerad db."""
    if not _table_exists(conn, "schema_version"):
        return 0
    row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    return int(row[0] or 0)


def _record_schema_version(conn: sqlite3.Connection, version: int) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO schema_version(version, applied_at) VALUES (?, ?)",
        (version, now()),
    )


def _set_sqlite_user_version(conn: sqlite3.Connection, version: int) -> None:
    conn.execute(f"PRAGMA user_version = {int(version)}")


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _add_column_if_missing(
    conn: sqlite3.Connection, table: str, column: str, typedef: str
) -> None:
    if column not in _column_names(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {typedef}")


def _migration_006_pdf_file_ocr_status(conn: sqlite3.Connection) -> None:
    """Lägg till OCR-felstatus som tidigare låg i ad hoc-ALTER."""
    for col, typedef in [
        ("tesseract_done_at", "TEXT"),
        ("tesseract_failed", "INTEGER DEFAULT 0"),
        ("tesseract_blacklisted_at", "TEXT"),
        ("surya_failed_at", "TEXT"),
    ]:
        _add_column_if_missing(conn, "pdf_files", col, typedef)


def _migration_007_admin_jobs(conn: sqlite3.Connection) -> None:
    """Skapa jobbtabellen för bakgrundsjobb (idempotent)."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS admin_jobs (
            id                  TEXT PRIMARY KEY,
            operation           TEXT NOT NULL,
            params_json         TEXT NOT NULL,
            status              TEXT NOT NULL,
            active_slot         INTEGER,
            pid                 INTEGER,
            created_at          TEXT NOT NULL,
            started_at          TEXT,
            heartbeat_at        TEXT,
            finished_at         TEXT,
            current_step        TEXT,
            completed_units     INTEGER NOT NULL DEFAULT 0,
            total_units         INTEGER,
            message             TEXT,
            log_path            TEXT NOT NULL,
            exit_code           INTEGER,
            error               TEXT,
            cancel_requested_at TEXT,
            CHECK (active_slot IS NULL OR active_slot = 1),
            CHECK (status IN (
                'queued', 'running', 'cancel_requested',
                'succeeded', 'failed', 'cancelled', 'interrupted'
            ))
        )
        """
    )
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS admin_jobs_one_active
            ON admin_jobs(active_slot)
            WHERE active_slot = 1
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_admin_jobs_created
            ON admin_jobs(created_at DESC, id DESC)
        """
    )


def _migration_008_graph_review(conn: sqlite3.Connection) -> None:
    """Skapa separat granskningsstate utan att ändra originalextraktionerna."""
    for statement in GRAPH_REVIEW_SCHEMA_SQL.split(";"):
        if statement.strip():
            conn.execute(statement)


def _migration_009_graph_name_rules(conn: sqlite3.Connection) -> None:
    """Skapa beständiga, typbundna namnregler för grafprojektionen."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS graph_name_rules (
            typ TEXT NOT NULL CHECK(typ IN ('person', 'plats', 'organisation')),
            source TEXT NOT NULL CHECK(length(trim(source)) > 0),
            source_norm TEXT NOT NULL,
            target TEXT NOT NULL CHECK(length(trim(target)) > 0),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (typ, source_norm)
        )"""
    )


def _migration_010_llm_usage(conn: sqlite3.Connection) -> None:
    """Skapa räknartabellen för token och kostnad per LLM-profil."""
    for statement in LLM_USAGE_SCHEMA_SQL.split(";"):
        if statement.strip():
            conn.execute(statement)


def _migration_011_page_layout(conn: sqlite3.Connection) -> None:
    """Lägg till Markdown, layout-JSON och motoridentitet per OCR-sida."""
    for col in ("markdown", "layout_json", "engine_identity"):
        _add_column_if_missing(conn, "pdf_pages", col, "TEXT")


def _migration_012_page_readings(conn: sqlite3.Connection) -> None:
    """Skapa historiktabellen för tidigare läsningar av en sida."""
    for statement in PAGE_READINGS_SCHEMA_SQL.split(";"):
        if statement.strip():
            conn.execute(statement)


def _migration_013_rejected_reason(conn: sqlite3.Connection) -> None:
    """Tillåt historikskälet ``rejected`` (underkänd vid jämförelse).

    SQLite kan inte ändra en CHECK-regel, så tabellen byggs om med bevarade id:n.
    """
    conn.execute("ALTER TABLE pdf_page_readings RENAME TO pdf_page_readings_old")
    conn.execute("DROP INDEX IF EXISTS idx_page_readings_page")
    for statement in PAGE_READINGS_SCHEMA_SQL.split(";"):
        if statement.strip():
            conn.execute(statement)
    conn.execute(
        """
        INSERT INTO pdf_page_readings(id, pdf_stem, page_num, engine, text, markdown,
                                      layout_json, engine_identity, score,
                                      recorded_at, reason)
        SELECT id, pdf_stem, page_num, engine, text, markdown,
               layout_json, engine_identity, score, recorded_at, reason
        FROM pdf_page_readings_old
        """
    )
    conn.execute("DROP TABLE pdf_page_readings_old")


def _migration_014_document_meta(conn: sqlite3.Connection) -> None:
    """Skapa tabellen med dokumentmetadata tolkad ur filnamnen."""
    for statement in DOCUMENT_META_SCHEMA_SQL.split(";"):
        if statement.strip():
            conn.execute(statement)


def _migration_015_ontology_extractions(conn: sqlite3.Connection) -> None:
    """Skapa tabellen med rå ontologi-extraktion per sida."""
    for statement in ONTOLOGY_EXTRACTIONS_SCHEMA_SQL.split(";"):
        if statement.strip():
            conn.execute(statement)


def _migration_016_ontology_failures(conn: sqlite3.Connection) -> None:
    """Skapa tabellen med misslyckade extraktionsförsök per sida."""
    for statement in ONTOLOGY_FAILURES_SCHEMA_SQL.split(";"):
        if statement.strip():
            conn.execute(statement)


def _migration_017_remove_old_map_tables(conn: sqlite3.Connection) -> None:
    """Ta bara bort den gamla kartmodellen när samtliga tabeller är tomma."""
    from web_log import get_logger

    tables = (
        "map_observation_candidates",
        "map_observation_extractions",
        "map_observations",
    )
    counts = {
        table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in tables if _table_exists(conn, table)
    }
    details = ", ".join(f"{table}={count}" for table, count in counts.items())
    get_logger("db.schema").debug("Migration 17: kontrollerar karttabellerna (%s)", details)
    if any(counts.values()):
        raise RuntimeError(
            f"Karttabellerna innehåller data ({details}) — "
            "exportera eller töm dem innan uppgraderingen."
        )
    for table in tables:
        conn.execute(f"DROP TABLE IF EXISTS {table}")


def _migration_018_handelser_fp(conn: sqlite3.Connection) -> None:
    """Lägg till händelselistans fingeravtryck på extraktioner och felräkningar."""
    for tabell in ("ontology_extractions", "ontology_failures"):
        _add_column_if_missing(conn, tabell, "handelser_fp", "TEXT")


def _migration_019_ontology_verifications(conn: sqlite3.Connection) -> None:
    """Skapa tabellerna för maskinkontroll av mordnattens observationer."""
    for statement in ONTOLOGY_VERIFICATIONS_SCHEMA_SQL.split(";"):
        if statement.strip():
            conn.execute(statement)


def _migration_020_translations(conn: sqlite3.Connection) -> None:
    """Skapa tabellen med svenska översättningar av sidtexter."""
    conn.execute(TRANSLATIONS_SCHEMA_SQL)


def _migration_021_unmasking(conn: sqlite3.Connection) -> None:
    """Skapa tabellerna för LLM-härledd omaskning (hypoteslager)."""
    for statement in UNMASK_SCHEMA_SQL.split(";"):
        if statement.strip():
            conn.execute(statement)


MIGRATIONS: tuple[_Migration, ...] = (
    _Migration(6, "pdf_files OCR-felstatus", _migration_006_pdf_file_ocr_status),
    _Migration(7, "admin_jobs jobbmodell", _migration_007_admin_jobs),
    _Migration(8, "grafgranskning", _migration_008_graph_review),
    _Migration(9, "globala grafnamnregler", _migration_009_graph_name_rules),
    _Migration(10, "LLM-räknare per profil", _migration_010_llm_usage),
    _Migration(11, "Markdown och layout per sida", _migration_011_page_layout),
    _Migration(12, "läsningshistorik per sida", _migration_012_page_readings),
    _Migration(13, "historikskälet rejected", _migration_013_rejected_reason),
    _Migration(14, "dokumentmetadata ur filnamn", _migration_014_document_meta),
    _Migration(15, "rå ontologi-extraktion per sida", _migration_015_ontology_extractions),
    _Migration(16, "misslyckade ontologi-försök per sida", _migration_016_ontology_failures),
    _Migration(17, "ta bort den gamla kartmodellen", _migration_017_remove_old_map_tables),
    _Migration(18, "händelselistans fingeravtryck", _migration_018_handelser_fp),
    _Migration(19, "maskinkontroll av ontologiobservationer", _migration_019_ontology_verifications),
    _Migration(20, "översättningar av sidtexter", _migration_020_translations),
    _Migration(21, "LLM-omaskning", _migration_021_unmasking),
)


def connect(path: Path | None = None) -> sqlite3.Connection:
    """Öppna SQLite-anslutning med WAL, foreign keys och rimliga defaults.

    Skapar förälder-katalog vid behov. Om ``path`` är ``None`` läses
    ``STATE_DB`` från miljön vid anropstillfället (faller annars tillbaka
    på ``DEFAULT_DB``) — det gör att tester kan monkeypatcha env-variabeln
    efter att modulen importerats.
    """
    if path is None:
        path = Path(os.environ.get("STATE_DB") or DEFAULT_DB)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    # NORMAL är säkert under WAL och ~10x snabbare än FULL vid många commits.
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    """Idempotent schema-init och versionsstyrda uppgraderingar."""
    # SAVEPOINT startar en riktig transaktion även för DDL. executescript
    # skulle göra en implicit commit och lämna kvar tabeller efter ett fel.
    # Ta skrivlåset före läsningen: parallella arbetare får annars en gammal
    # WAL-snapshot som inte går att uppgradera till skrivning (SQLITE_BUSY).
    started_transaction = not conn.in_transaction
    if started_transaction:
        conn.execute("BEGIN IMMEDIATE")
    conn.execute("SAVEPOINT init_schema")
    try:
        current = schema_version(conn)
        if current > SCHEMA_VERSION:
            raise RuntimeError(
                f"state.db har nyare schema-version {current} än koden stödjer "
                f"({SCHEMA_VERSION})"
            )
        existing_tables = _state_tables(conn) - {"schema_version"}
        for statement in SCHEMA_SQL.split(";"):
            if statement.strip():
                conn.execute(statement)

        if current == 0 and not existing_tables:
            _record_schema_version(conn, SCHEMA_VERSION)
        else:
            for migration in MIGRATIONS:
                if migration.version > current:
                    migration.apply(conn)
                    _record_schema_version(conn, migration.version)

        _set_sqlite_user_version(conn, schema_version(conn))
    except BaseException:
        conn.execute("ROLLBACK TO SAVEPOINT init_schema")
        conn.execute("RELEASE SAVEPOINT init_schema")
        if started_transaction:
            conn.rollback()
        raise
    conn.execute("RELEASE SAVEPOINT init_schema")
    conn.commit()


# --- helpers ----------------------------------------------------------

def is_ocr_copy(path: Path | str) -> bool:
    """Sant för en PDF i ``generated/ocr``: OCR-kopian, inte det nedladdade originalet."""
    return Path(path).parent.parts[-2:] == ("generated", "ocr")


def source_for_path(path: Path | str, root: Path | None = None) -> str:
    """Bestäm 'files'/'wpu' baserat på var motsvarande artifact ligger.

    - Om path innehåller komponenten ``wpu_files`` → ``'wpu'``.
    - Om path är en ``.txt``-fil och ``root`` anges, leta efter motsvarande PDF i
      ``root/downloaded/wpu_files/<stem>.pdf``; om den finns → ``'wpu'``.
    - Default: ``'files'``.

    Detta är mer robust än ``"wpu" in str(path)`` som matchar t.ex. ``Wpunkt.pdf``.
    """
    p = Path(path)
    try:
        parts = p.resolve().parts
    except OSError:
        parts = p.parts
    if "wpu_files" in parts:
        return "wpu"
    if p.suffix == ".txt" and root is not None:
        wpu_pdf = Path(root) / "downloaded" / "wpu_files" / f"{p.stem}.pdf"
        if wpu_pdf.exists():
            return "wpu"
    return "files"
