"""Mordnattens kontroller för att skapa, spara och återöppna stickprov."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime

import streamlit as st

import db
from casebook_ui import state_conn
from ontologi.review_sample import build_sample, compare_sample, load_rows, machine_rows
from ontologi.status import INAKTUELL, MANSKLIGT_GRANSKADE
from web_log import get_logger

_LOG = get_logger("mordnatten")
_STATE_KEY = "mordnatten_sample_manifest"
_GROUPS = (("machine", "Maskinkontrollerade"), ("random", "Slumpurval"), ("risk", "Riskurval"))
_BEDOMDA = MANSKLIGT_GRANSKADE


def _time(value: str) -> datetime:
    time = datetime.fromisoformat(value)
    return time if time.tzinfo else time.replace(tzinfo=UTC)


def _in_window(row: dict, start: datetime | None, end: datetime | None) -> bool:
    if start is None and end is None:
        return True
    if not row.get("extracted_at"):
        return False
    at = _time(row["extracted_at"])
    return (start is None or start <= at) and (end is None or at < end)


def _choose_sample(rows: list[dict], graph_rows: list[dict]) -> None:
    with st.form("mordnatten_sample_definition"):
        profile_col, model_col = st.columns(2)
        profile = profile_col.selectbox("Profil", ["", *sorted({r["profile"] for r in rows if r.get("profile")})],
                                        format_func=lambda value: value or "Alla profiler")
        model = model_col.selectbox("Modell", ["", *sorted({r["model"] for r in rows if r.get("model")})],
                                    format_func=lambda value: value or "Alla modeller")
        start_col, end_col = st.columns(2)
        start = start_col.text_input("Från och med (UTC)", placeholder="2026-11-29T12:00:00")
        end = end_col.text_input("Före (UTC)", placeholder="2026-11-29T13:00:00")
        st.caption("Välj alla profiler och en modell för att få med misslyckade försök. Felräkningen saknar profil.")
        seed_col, machine_col, random_col, risk_col = st.columns(4)
        seed = seed_col.text_input("Frö", value="mordnatten")
        machine_count = machine_col.number_input("Maskinkontrollerade", min_value=0, max_value=100, value=10)
        random_count = random_col.number_input("Slumpurval", min_value=0, max_value=100, value=20)
        risk_count = risk_col.number_input("Riskurval", min_value=0, max_value=100, value=10)
        submit = st.form_submit_button("Ta stickprov")
    if not submit:
        return
    try:
        start_at = _time(start.strip()) if start.strip() else None
        end_at = _time(end.strip()) if end.strip() else None
        if start_at is not None and end_at is not None and start_at >= end_at:
            raise ValueError("Starttiden måste ligga före sluttiden.")
        picked = [row for row in rows if (not profile or row.get("profile") == profile)
                  and (not model or row.get("model") == model) and _in_window(row, start_at, end_at)]
        statuses = {row["id"]: row["status"] for row in graph_rows}
        sample = build_sample(picked, seed=seed, random_count=int(random_count), risk_count=int(risk_count),
                              machine_rows=machine_rows(picked, statuses), machine_count=int(machine_count))
    except ValueError:
        st.error("Ange ett giltigt ISO-tidsintervall där start ligger före slut, eller lämna fälten tomma.")
        return
    sample["criteria"] = {"profile": profile, "model": model, "start": start, "end": end}
    st.session_state[_STATE_KEY] = sample
    _record_draws(sample)


def _record_draws(sample: dict) -> None:
    """Spara de dragna maskinkontrollerade observationerna med modell och kontrollversion.

    Modell och version hämtas ur observationens gällande (ej återkallade) kontroll;
    id:n utan kontroll hoppas över. Anslutningen öppnas och stängs här.
    """
    ids = [oid for entry in sample.get("machine") or [] for oid in entry.get("observation_ids") or []]
    if not ids:
        return
    try:
        conn = db.connect()
    except sqlite3.Error as exc:
        _LOG.warning("Stickprovsdragningar sparades inte: state.db kunde inte öppnas (%s)", type(exc).__name__)
        return
    try:
        db.init_schema(conn)
        latest = {}
        for item in db.list_ontology_verifications(conn):  # sorterade på version: den senaste vinner
            latest[item["observation_id"]] = item
        draws = [{"observation_id": oid, "seed": sample["seed"], "model": latest[oid]["model"],
                  "verify_version": latest[oid]["verify_version"], "drawn_at": None}
                 for oid in ids if oid in latest]
        skipped = len(ids) - len(draws)
        if draws:
            db.record_sample_draws(conn, draws)
        _LOG.debug("Stickprovsdragningar: frö=%s sparade=%d utan kontroll=%d", sample["seed"],
                   len(draws), skipped)
    except sqlite3.Error as exc:
        _LOG.warning("Stickprovsdragningar sparades inte: feltyp=%s", type(exc).__name__)
    finally:
        conn.close()


def _open_sample(rows: list[dict]) -> None:
    upload = st.file_uploader("Sparad urvalsfil", type="json", key="mordnatten_sample_upload")
    if not st.button("Öppna urvalsfil", disabled=upload is None) or upload is None:
        return
    if upload.size > 256_000:
        st.error("Urvalsfilen får vara högst 256 kB.")
        return
    try:
        sample = json.loads(upload.getvalue())
        compare_sample(sample, rows)
    except (UnicodeError, ValueError) as exc:
        _LOG.debug("Urvalsfil avvisad: %s", type(exc).__name__)
        st.error("Kunde inte läsa filen som ett sparat stickprov.")
        return
    st.session_state[_STATE_KEY] = sample
    _record_draws(sample)


def _source_status(entry: dict) -> str:
    if entry["change"] != "oförändrad":
        return str(entry["change"])
    current = entry["current"]
    if current.get("attempts"):
        return "misslyckad extraktion"
    return "utan observationer" if current.get("n_observationer") == 0 else "extraherad"


def _sample_observations(entry: dict, rows_by_id: dict) -> list[dict]:
    if entry["change"] != "oförändrad":
        return []
    ids = entry["current"].get("observation_ids") or []
    if "observation_ids" in entry:  # maskinstratumet: bara de dragna id:na
        ids = [oid for oid in ids if oid in set(entry["observation_ids"])]
    return [rows_by_id[oid] for oid in ids if oid in rows_by_id and rows_by_id[oid]["status"] != INAKTUELL]


def _render_results(groups: dict[str, list[dict]], graph_rows: list[dict],
                    render_source: Callable[[dict], None],
                    render_observation: Callable[[dict], None] | None) -> None:
    rows_by_id = {row["id"]: row for row in graph_rows}
    pages: dict[tuple[str, int], tuple[str, dict, list[dict]]] = {}
    for group, label in _GROUPS:
        if group not in groups:  # version 1 saknar maskinstratumet
            continue
        entries = groups[group]
        st.markdown(f"**{label}**")
        n_reviewed = 0
        n_without_review = 0
        for entry in entries:
            observations = _sample_observations(entry, rows_by_id)
            reviewed = sum(row["status"] in _BEDOMDA for row in observations)
            n_reviewed += reviewed
            n_without_review += reviewed == 0
            pages[(entry["pdf_stem"], entry["sida"])] = label, entry, observations
        st.caption(f"Sidor i urvalet · {len(entries)}. Observationer · {n_reviewed} bedömda.")
        st.caption(f"Sidor utan bedömda observationer · {n_without_review}")
    if not pages:
        st.info("Inga sidor matchade urvalet.")
        return

    def page_label(key: tuple[str, int]) -> str:
        origin, entry, _ = pages[key]
        return f"{origin} · {key[0]} · sida {key[1]} · {_source_status(entry)}"

    selected = st.selectbox("Sida i stickprovet", list(pages), format_func=page_label, key="mordnatten_sample_page")
    if selected is None:
        return
    _, entry, observations = pages[selected]
    render_source({"stem": selected[0], "sida": selected[1], "status": _source_status(entry),
                   "nr": None, "utdrag": None})
    if entry["change"] == "ändrad":
        st.warning("Extraktionen har ändrats sedan urvalet sparades.")
    elif entry["change"] == "saknas":
        st.warning("Sidan saknas i det aktuella extraktionsunderlaget.")
    else:
        current = entry["current"]
        if current.get("attempts"):
            st.caption(f"Misslyckade försök · {current['attempts']}")
            st.text(str(current["reason"]))
        elif current.get("n_observationer") and not observations:
            st.info("Observationerna från den här versionen finns ännu inte i grafen.")
        if current.get("varningar"):
            st.caption(f"Extraktionsvarningar · {len(current['varningar'])}")
        if current.get("quality_score") is not None:
            st.caption(f"OCR-poäng · {current['quality_score']}")
    if observations:
        selected_id = st.selectbox("Observation på sidan", [row["id"] for row in observations],
                                   format_func=lambda oid: f"{rows_by_id[oid]['status']} · "
                                   f"{(rows_by_id[oid].get('utdrag') or oid)[:70]}",
                                   key="mordnatten_sample_observation")
        if selected_id is not None:
            row = rows_by_id[selected_id]
            (render_observation or render_source)(row)


def render_sample(rows: list[dict], *, render_source: Callable[[dict], None],
                  render_observation: Callable[[dict], None] | None = None) -> None:
    """Visa ett reproducerbart sidurval och beslut för aktuell version."""
    st.subheader("Stickprov")
    try:
        source_rows = load_rows(state_conn())
    except sqlite3.Error as exc:
        _LOG.error("Stickprovsunderlag kunde inte läsas: %s", type(exc).__name__)
        st.error("Kunde inte läsa extraktionsunderlaget.")
        return
    _choose_sample(source_rows, rows)
    _open_sample(source_rows)
    sample = st.session_state.get(_STATE_KEY)
    if sample is None:
        return
    groups = compare_sample(sample, source_rows)
    criteria = sample.get("criteria")
    if isinstance(criteria, dict):
        profile = criteria.get("profile") or "alla profiler"
        model = criteria.get("model") or "alla modeller"
        start = criteria.get("start") or "början"
        end = criteria.get("end") or "nu"
        st.text(f"Urval · {profile} · {model} · från {start} till före {end}")
    st.download_button("Ladda ner urvalsfil", json.dumps(sample, ensure_ascii=False, indent=2),
                       file_name="mordnatten-stickprov.json", mime="application/json")
    _render_results(groups, rows, render_source, render_observation)
