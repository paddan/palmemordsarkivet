-- Kartdelen av schema 16; övriga tabeller skapas vid init_schema i testerna.
CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
INSERT INTO schema_version VALUES (16, '2026-11-28');
PRAGMA user_version = 16;
CREATE TABLE IF NOT EXISTS map_places (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    lat        REAL NOT NULL,
    lon        REAL NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_map_places_name
    ON map_places(name COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS map_observations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    person      TEXT NOT NULL,
    place_name  TEXT,
    lat         REAL NOT NULL,
    lon         REAL NOT NULL,
    time        TEXT,
    uncertainty TEXT,
    nr          TEXT,
    sida        INTEGER,
    note        TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_map_observations_person_time
    ON map_observations(person COLLATE NOCASE, time, id);
CREATE INDEX IF NOT EXISTS idx_map_observations_source
    ON map_observations(nr, sida);

CREATE TABLE IF NOT EXISTS map_observation_candidates (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    pdf_stem           TEXT NOT NULL,
    page_num           INTEGER NOT NULL,
    person             TEXT NOT NULL,
    raw_place          TEXT NOT NULL,
    place_name         TEXT,
    lat                REAL,
    lon                REAL,
    time               TEXT,
    uncertainty        TEXT,
    nr                 TEXT NOT NULL,
    sida               INTEGER NOT NULL,
    quote              TEXT NOT NULL,
    note               TEXT,
    confidence         TEXT NOT NULL CHECK(confidence IN ('low', 'medium', 'high')),
    place_match        TEXT NOT NULL CHECK(place_match IN ('none', 'fuzzy', 'exact')),
    status             TEXT NOT NULL DEFAULT 'pending'
                           CHECK(status IN ('pending', 'approved', 'rejected')),
    model              TEXT NOT NULL,
    map_observation_id INTEGER REFERENCES map_observations(id) ON DELETE SET NULL,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    reviewed_at        TEXT
);

CREATE INDEX IF NOT EXISTS idx_map_observation_candidates_status
    ON map_observation_candidates(status, updated_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_map_observation_candidates_source
    ON map_observation_candidates(pdf_stem, page_num);
CREATE UNIQUE INDEX IF NOT EXISTS idx_map_observation_candidates_unique
    ON map_observation_candidates(
        pdf_stem,
        page_num,
        person COLLATE NOCASE,
        raw_place COLLATE NOCASE,
        COALESCE(time, ''),
        quote
    );

CREATE TABLE IF NOT EXISTS map_observation_extractions (
    pdf_stem     TEXT NOT NULL,
    page_num     INTEGER NOT NULL,
    model        TEXT NOT NULL,
    observations INTEGER NOT NULL DEFAULT 0,
    extracted_at TEXT NOT NULL,
    PRIMARY KEY (pdf_stem, page_num)
);
CREATE INDEX IF NOT EXISTS idx_map_observation_extractions_extracted
    ON map_observation_extractions(extracted_at DESC);

INSERT INTO map_places(name, lat, lon, created_at) VALUES ('Grand', 59.34, 18.06, '2026-11-28');
