"""Mordnattens guidade granskning i Streamlit: ① Förbered, ② Granska, ③ Kontrollera kvalitet.

Sidan (`sidor/7_Mordnatten.py`) skickar in sina egna ritare och beslutsfunktion;
den här modulen äger flödet, filtren och jobbstarten. All SQL ligger i `db`.
Källan ritas alltid av sidans `_source` (`source_view.render_source`: citatet i
sitt sammanhang, hela sidan hopfälld och PDF-länk med markering).
"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import streamlit as st

import config as _llm_config
import db
from backends import BACKENDS
from ontologi import status as ostatus
from ontologi import verify_llm, verify_quality
from ontologi.review_flow import Summary, next_entry, next_step, summarize
from ontologi.review_queue import CITED_PAGES_KEY, REASON_ORDER, build_queue, resolve_cited_rows
from operations import job_service
from operations.exceptions import OperationFailed
from web_log import get_logger

LOG = get_logger("mordnatten")

OPERATION = "verify-mordnatten"
STEP_KEY = "mordnatten_flow_step"
CURRENT_KEY = "mordnatten_flow_current"
SKIPPED_KEY = "mordnatten_flow_skipped"
CORRECTING_KEY = "mordnatten_flow_correcting"
STEPS = {"förbered": "① Förbered", "granska": "② Granska", "kvalitet": "③ Kontrollera kvalitet"}
STEP_MARK = {"förbered": "①", "granska": "②", "kvalitet": "③", "klart": "klart"}
ICONS = {"stämmer": "✓", "stämmer_inte": "✗", "kan_inte_avgöra": "?"}
FIELD_LABELS = {"tid": "tid", "handelse": "händelse", "plats": "plats"}
TERMINAL = {"succeeded", "failed", "cancelled", "interrupted"}

Decide = Callable[..., None]


# --- Underlag ------------------------------------------------------------------

def _load_state() -> tuple[list[dict], list[dict], list[dict]]:
    """Kontroller, stickprovsdragningar och extraktioner ur state.db (egen anslutning)."""
    try:
        conn = db.connect()
    except sqlite3.Error as exc:
        LOG.warning("state.db kunde inte öppnas: feltyp=%s", type(exc).__name__)
        return [], [], []
    try:
        db.init_schema(conn)
        return (db.list_ontology_verifications(conn), db.list_sample_draws(conn),
                db.list_ontology_extractions(conn))
    except sqlite3.Error as exc:
        LOG.warning("kontrollunderlaget kunde inte läsas: feltyp=%s", type(exc).__name__)
        return [], [], []
    finally:
        conn.close()


def verify_profiles(extraction_models: list[str]) -> list[str]:
    """Profiler vars modell skiljer sig från de flesta extraktionsmodellerna."""
    catalog = _llm_config.load_all()
    profiles: dict[str, dict] = catalog["profiles"]
    names = sorted(profiles, key=lambda n: n != catalog.get("default"))
    out: list[str] = []
    for name in names:
        try:
            model = str(_llm_config.resolve_runtime_profile(
                profiles[name], BACKENDS, environ={}).get("model") or "")
        except ValueError:
            model = str(profiles[name].get("model") or "")
        same = sum(1 for m in extraction_models if verify_llm.same_model(m, model))
        if extraction_models and same * 2 > len(extraction_models):
            LOG.debug("profilen %s döljs: modellen %r är extraktionsmodellen för %d av %d",
                      name, model, same, len(extraction_models))
            continue
        out.append(name)
    return out


# --- Statusrad -----------------------------------------------------------------

def _status_row(s: Summary, step: str) -> None:
    spar = "av" if not s.sparrade else ", ".join(sorted({m for m, _v in s.sparrade}))
    st.caption(f"Ogranskade: {s.ogranskade} · Maskinkontrollerade: {s.maskinkontrollerade}"
               f" · I kön: {s.i_ko} · Spärr: {spar} · Nästa steg: {STEP_MARK[step]}")


# --- Jobb ----------------------------------------------------------------------

def _start(params: dict[str, object], what: str) -> None:
    LOG.debug("startar %s (%s): %s", OPERATION, what,
              {k: v for k, v in params.items() if k != "uri"})
    try:
        started = job_service.start_job(OPERATION, params)
    except db.ActiveAdminJobError as exc:
        LOG.debug("%s startades inte, annat jobb aktivt: %s", OPERATION, exc)
        st.error("Ett annat jobb körs redan — vänta tills det är klart och försök igen.")
        return
    except (OperationFailed, ValueError, RuntimeError, OSError) as exc:
        LOG.debug("%s kunde inte startas: %s", OPERATION, exc)
        st.error(f"Jobbet kunde inte startas: {exc}")
        return
    LOG.debug("%s startat som jobb %s", OPERATION, started.get("id"))
    st.session_state["mordnatten_notice"] = f"Jobbet startades: {what}"
    st.rerun()


def _job_panel(job: dict | None) -> None:
    """Pågående jobb med statusrad och loggslut."""
    if job is None or job.get("status") in TERMINAL:
        return
    st.info(f"Ett jobb körs: {job.get('operation')} ({job.get('status')}).")
    log_path = Path(job.get("log_path") or "")
    if log_path.name:
        st.code(job_service.read_log_tail(log_path, lines=8) or "(ingen loggrad ännu)",
                language=None)


def _blocked_panel(blocked: set, rates: dict, verifs: list[dict], busy: bool) -> None:
    for model, version in sorted(blocked):
        rate = rates[(model, version)]
        affected = sum(1 for v in verifs if v["model"] == model
                       and v.get("outcome") == ostatus.MASKINKONTROLLERAD
                       and int(v["verify_version"]) == int(version))
        st.warning(f"Spärr: {model} (kontrollversion {version}) — felandel "
                   f"{rate['andel']:.0%}, {rate['bedomda']} bedömda, {affected} kontroller berörda.")
        ok = st.checkbox(f"Jag vill återkalla {affected} kontroller från {model}",
                         key=f"mordnatten_revert_{model}_{version}_{affected}")
        if st.button("Återkalla alla från den här modellen", disabled=busy or not ok,
                     key=f"mordnatten_revert_btn_{model}_{version}"):
            _start({"revert": True, "model": model, "verify_version": int(version)},
                   f"återkallar {affected} kontroller från {model}")


# --- Steg ① --------------------------------------------------------------------

def _render_prepare(s: Summary, blocked: set, rates: dict, verifs: list[dict],
                    extractions: list[dict]) -> None:
    st.subheader("① Förbered")
    st.write(f"{s.ogranskade} ogranskade, varav {s.okontrollerade} okontrollerade · "
             f"{s.maskinkontrollerade} maskinkontrollerade · {s.i_ko} till granskning.")
    job = job_service.reconcile_active_job()
    busy = job is not None and job.get("status") not in TERMINAL
    _job_panel(job)
    choices = verify_profiles([str(e.get("model") or "") for e in extractions])
    if not choices:
        st.warning("Ingen LLM-profil med en annan modell än extraktionens finns. Skapa en "
                   "under Admin → LLM-profiler.")
    profile = st.selectbox("LLM-profil för maskinkontroll", choices, key="mordnatten_flow_profile",
                           disabled=not choices)
    st.caption("Bara profiler vars modell skiljer sig från extraktionsmodellen visas: samma "
               "modell skulle granska sina egna misstag.")
    limit = int(st.number_input("Max antal observationer", min_value=0, value=200, step=50,
                                key="mordnatten_flow_max"))
    base: dict[str, object] = {"profile": profile or "", "max_observations": limit}
    c1, c2 = st.columns(2)
    if c1.button("Uppskatta kostnad", disabled=busy or not profile):
        _start({**base, "dry_run": True}, "uppskattar kostnad")
    if c2.button("Kör maskinkontroll", type="primary", disabled=busy or not profile):
        _start(base, "kör maskinkontroll")
    _blocked_panel(blocked, rates, verifs, busy)


# --- Steg ② --------------------------------------------------------------------

def _mirrored_select(label: str, options: list, key: str, **kw):
    """Selectbox vars val överlever vybyten (Streamlit rensar state för ej ritade widgets)."""
    saved = f"{key}_sparad"
    if key not in st.session_state and st.session_state.get(saved) in options:
        st.session_state[key] = st.session_state[saved]
    value = st.selectbox(label, options, index=None, key=key, **kw)
    st.session_state[saved] = value
    return value


def _verdict_lines(verification: dict | None) -> dict[str, str]:
    """Förslag per fält (tid, handelse, plats) ur maskinens utlåtande."""
    verdict = (verification or {}).get("verdict") or {}
    forslag = dict(verdict.get("forslag") or {})
    for name, f in (verdict.get("falt") or {}).items():
        if isinstance(f, dict) and f.get("forslag"):
            forslag.setdefault(name, f["forslag"])
    return {k: v for k, v in forslag.items() if k in FIELD_LABELS and v}


def _render_verdict(verification: dict | None, row_status: str | None = None) -> None:
    if not verification:
        return
    verdict = verification.get("verdict") or {}
    st.markdown("**Maskinens utfall**")
    if row_status == ostatus.MASKINKONTROLLERAD:
        st.caption("Maskinkontrollerad – inte mänskligt granskad")
    st.caption(f"{verification.get('model')} · utfall {verification.get('outcome')}")
    for name, f in (verdict.get("falt") or {}).items():
        line = f"{ICONS.get(f.get('utfall'), '?')} **{name}** — {f.get('motivering') or ''}"
        if f.get("forslag"):
            line += f" · förslag: {f['forslag']}"
        st.markdown(line.replace("$", "\\$"))


def _advance(decide: Decide, visible: list[dict], oid: str, skipped: set[str],
             button: str, op: Callable | None, *args, **kwargs) -> None:
    """Gå till nästa post före beslutet; ett lyckat beslut gör `st.rerun()`."""
    LOG.debug("beslut: observation=%s knapp=%s", oid, button)
    st.session_state[CURRENT_KEY] = next_entry(visible, oid, skipped)
    if op is None:
        st.rerun()
    decide(op, oid, *args, **kwargs)
    # Hit kommer vi bara vid ett fel: beslutet sparades inte, stanna på posten.
    st.session_state[CURRENT_KEY] = oid


def _render_counterparts(entry: dict, by_id: dict, decide: Decide, render_source) -> None:
    from ontologi import review

    for other in entry["counterpart_ids"][:3]:
        if other not in by_id:
            continue
        pair = next((p for p in entry["contradictions"] if other in (p["a"], p["b"])), None)
        st.markdown(f"**Motsägelse** ({pair['slag']}) — {pair['skal']}" if pair
                    else "**Motsägelse**")
        a, b = st.columns(2)
        with a:
            st.caption("A · den här posten")
            render_source(by_id[entry["observation_id"]])
        with b:
            st.caption("B · motparten")
            render_source(by_id[other])
            if st.button("Godkänn motparten", key=f"flow_approve_other_{other}"):
                LOG.debug("beslut: observation=%s knapp=godkänn motparten", other)
                decide(review.set_status, other, ostatus.GODKAND)
            if st.button("Avvisa motparten", key=f"flow_reject_other_{other}"):
                LOG.debug("beslut: observation=%s knapp=avvisa motparten", other)
                decide(review.set_status, other, ostatus.AVVISAD)


def _suggestion_kwargs(row: dict, forslag: dict[str, str]) -> dict:
    """Argument till ``review.correct_observation`` med maskinens förslag.

    Ett föreslaget klockslag gör tiden till typen ``klockslag``; utan tidsförslag
    behålls observationens tidstyp, tider och relation som de är.
    """
    tid = forslag.get("tid")
    relation = row.get("relation") or None
    tid_typ: str
    fran: str | None
    till: str | None
    if tid:
        tid_typ, fran, till, relation = "klockslag", tid, tid, None
    else:
        tid_typ = row.get("tid_typ") or ("klockslag" if row.get("tid_fran") else "saknas")
        fran, till = row.get("tid_fran"), row.get("tid_till")
    return {"tid_typ": tid_typ, "tid_fran": fran, "tid_till": till,
            "relation": relation if tid_typ == "relativ" else None,
            "handelse_id": forslag.get("handelse") or (row.get("handelse") or {}).get("id"),
            "kartplats_id": forslag.get("plats") or (row.get("plats") or {}).get("id")}


def _render_card(entry: dict, by_id: dict, visible: list[dict], position: int,
                 skipped: set[str], decide: Decide, render_source, render_details) -> None:
    from ontologi import review

    oid = entry["observation_id"]
    row = by_id[oid]
    st.markdown(f"**Post {position} av {len(visible)}** · {', '.join(entry['reasons'])}")
    st.markdown(f"**Status:** {ostatus.etikett(row.get('status'))}")
    with st.container(border=True):
        if entry["counterpart_ids"] and any(o in by_id for o in entry["counterpart_ids"]):
            _render_counterparts(entry, by_id, decide, render_source)
        else:
            render_source(row)
        _render_verdict(entry.get("verification"), row.get("status"))
        forslag = _verdict_lines(entry.get("verification"))
        approve, suggest, fix, reject, skip = st.columns(5)
        if approve.button("Godkänn", key=f"flow_approve_{oid}"):
            _advance(decide, visible, oid, skipped, "godkänn", review.set_status, ostatus.GODKAND)
        if forslag and suggest.button("Godkänn förslaget", key=f"flow_suggest_{oid}"):
            _advance(decide, visible, oid, skipped, "godkänn förslaget",
                     review.correct_observation, **_suggestion_kwargs(row, forslag))
        if fix.button("Rätta…", key=f"flow_fix_{oid}"):
            st.session_state[CORRECTING_KEY] = oid
        if reject.button("Avvisa", key=f"flow_reject_{oid}"):
            _advance(decide, visible, oid, skipped, "avvisa", review.set_status, ostatus.AVVISAD)
        if skip.button("Hoppa över", key=f"flow_skip_{oid}"):
            skipped.add(oid)
            st.session_state[SKIPPED_KEY] = skipped
            _advance(decide, visible, oid, skipped, "hoppa över", None)
    if st.session_state.get(CORRECTING_KEY) == oid:
        render_details(row)


def _render_review_step(rows: list[dict], queue: list[dict], cfg, decide: Decide,
                        render_source, render_details) -> None:
    st.subheader("② Granska")
    by_id = {r["id"]: r for r in rows}
    events = {h.id: h.namn for h in cfg.handelser}
    with st.expander("Filter"):
        event = _mirrored_select("Händelse", list(events), "mordnatten_flow_event",
                                 format_func=events.__getitem__)
        reason = _mirrored_select("Anledning", list(REASON_ORDER), "mordnatten_flow_reason")
    in_filter = [e for e in queue
                 if (event is None or ((by_id[e["observation_id"]].get("handelse") or {})
                                       .get("id") == event))
                 and (reason is None or reason in e["reasons"])]
    todo = sum(1 for e in in_filter if not e["klar"])
    done = len(in_filter) - todo
    show_done = st.toggle(f"Visa även granskade ({done})", key="mordnatten_flow_show_done")
    if st.session_state.get("mordnatten_flow_filters") != (event, reason, show_done):
        # Ändrade filter: börja om, så en gammal "sista posten" inte ligger kvar.
        st.session_state.pop(CURRENT_KEY, None)
        st.session_state["mordnatten_flow_filters"] = (event, reason, show_done)
    visible = [e for e in in_filter if show_done or not e["klar"]]
    st.caption(f"{todo} att granska · {done} klara i urvalet")
    if in_filter:
        st.progress(done / len(in_filter))
    LOG.debug("granska: att granska=%d klara=%d visade=%d händelse=%s skäl=%s",
              todo, done, len(visible), event, reason)
    if not visible:
        if done:
            st.success("Alla observationer i urvalet är granskade.")
        else:
            st.info("Inga observationer väntar på granskning med de här filtren.")
        return
    skipped: set[str] = st.session_state.setdefault(SKIPPED_KEY, set())
    ids = [e["observation_id"] for e in visible]
    current = st.session_state.get(CURRENT_KEY, "")
    if current is None:
        st.success("Det var den sista posten i kön.")
        if st.button("Visa överhoppade poster igen"):
            st.session_state[SKIPPED_KEY] = set()
            st.session_state.pop(CURRENT_KEY, None)
            st.rerun()
        return
    if current not in ids:
        current = next_entry(visible, None, skipped) or ids[0]
        st.session_state[CURRENT_KEY] = current
    entry = visible[ids.index(current)]
    _render_card(entry, by_id, visible, ids.index(current) + 1, skipped, decide,
                 render_source, render_details)


# --- Steg ③ --------------------------------------------------------------------

def _render_quality_table(rates: dict, blocked: set) -> None:
    """Felandel per (modell, kontrollversion) ur människans stickprov, med spärrgränsen."""
    st.subheader("③ Kontrollera kvalitet")
    st.caption(f"Spärr: felandel ≥ {verify_quality.MAX_ERROR_RATE:.0%} med minst "
               f"{verify_quality.MIN_JUDGED} bedömda. Bara stickprovet räknas.")
    if not rates:
        st.info("Inga bedömda stickprov ännu. Ta ett stickprov nedan och granska det.")
        return
    st.table([{"Modell": model, "Kontrollversion": version, "Bedömda": r["bedomda"],
               "Fel": r["fel"], "Felandel": f"{r['andel']:.0%}",
               "Spärrad": "ja" if (model, version) in blocked else "nej"}
              for (model, version), r in sorted(rates.items())])


# --- Ingång --------------------------------------------------------------------

def render_review(session, rows: list[dict], places: list[dict], cfg, *,
                  render_source: Callable[[dict], None], render_details: Callable[[dict], None],
                  decide: Decide) -> None:
    """Rita statusrad och de tre stegen i den guidade granskningen."""
    from ontologi import queries

    verifs_all, draws, extractions = _load_state()
    verifs: dict[str, dict] = {}
    for v in verifs_all:  # sorterade på version: den senaste vinner
        verifs[v["observation_id"]] = v
    active = [r for r in rows if r.get("status") in ostatus.AKTIVA]
    # Avvisade ligger utanför de aktiva men visas som klara när växeln är på.
    with_rejected = active + [r for r in rows if r.get("status") == ostatus.AVVISAD]
    cited_ids, cited_groups = resolve_cited_rows(active, st.session_state.get(CITED_PAGES_KEY, set()))
    # Flera kandidater på en citerad sida: granskaren avgör, så alla ingår i kön.
    cited_ids |= {oid for ids in cited_groups.values() for oid in ids}
    queue = build_queue(with_rejected, queries.find_contradictions(active, cfg), cited_ids=cited_ids,
                        verifications=verifs, include_reviewed=True)
    open_queue = [e for e in queue if not e["klar"]]
    statuses = {r["id"]: r["status"] for r in rows}
    rates = verify_quality.error_rates(draws, statuses)
    blocked = verify_quality.blocked(rates)
    summary = summarize(rows, verifs, open_queue, draws, blocked, cfg.verify_version)
    suggested = next_step(summary)
    LOG.debug("granskningsflöde: %s kö=%d (öppna %d) spärrade=%s förslag=%s", summary,
              len(queue), len(open_queue),
              sorted(blocked), suggested)

    labels = list(STEPS.values())
    default_key = suggested if suggested in STEPS else "kvalitet"
    saved = f"{STEP_KEY}_sparad"
    if STEP_KEY not in st.session_state and st.session_state.get(saved) in labels:
        st.session_state[STEP_KEY] = st.session_state[saved]
    default = None if STEP_KEY in st.session_state else STEPS[default_key]
    chosen = st.segmented_control("Steg", labels, key=STEP_KEY, label_visibility="collapsed",
                                  default=default)
    if chosen is not None:
        st.session_state[saved] = chosen
    step = next((k for k, v in STEPS.items() if v == chosen), default_key)
    _status_row(summary, suggested)
    if step == "förbered":
        _render_prepare(summary, blocked, rates, verifs_all, extractions)
    elif step == "granska":
        _render_review_step(with_rejected, queue, cfg, decide, render_source, render_details)
    else:
        from ontologi.review_sample_ui import render_sample

        _render_quality_table(rates, blocked)

        render_sample(rows, render_source=render_source, render_observation=render_details)
