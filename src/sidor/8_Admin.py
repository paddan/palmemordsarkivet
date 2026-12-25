"""Driften: jobb, logg, grafdatabas, LLM-profiler och inställningar.

Allt som bearbetar eller granskar materialet ligger på sidan Flöden (``workflows.py``).
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

import casebook_ui as _casebook_ui
import db
from admin_ui import (
    NEO4J_OPERATION_IDS,
    format_job_status,
    job_failure_text,
    render_job_panel,
    render_llm_settings,
    render_log_tab,
    render_neo4j_section,
    render_operation,
    render_settings_tab,
)
from operations.registry import get_registry
from workflows import ADMIN_OPERATIONS

st.set_page_config(page_title="Admin", page_icon="⚙️", layout="wide")

_casebook_ui.render_page_header("Admin", "jobb, databas och inställningar")

busy = render_job_panel()

tab_names = ["Jobbhistorik", "Logg", "Databas", "LLM-profiler", "Inställningar"]

conn = db.connect()
db.init_schema(conn)
recent_jobs = [dict(job) for job in db.list_admin_jobs(conn, limit=20)]
conn.close()


# Vald flik sparas på servern (nyckel + on_change). Utan nyckel räknas
# flikarnas identitet ur positionen, och när toppen byts (resultatruta ↔
# jobbpanel vid start/avslut) blev de ett nytt element som hoppade till den första.
# Valet speglas dessutom till admin_tab_sparad och blir default, eftersom
# widgetstate kan tappas i en omkörning som inte bär det (samma skäl som
# sökvalens spegling i Utredning). Länkar från andra sidor väljer flik med ?flik=.
def _spara_flik() -> None:
    st.session_state["admin_tab_sparad"] = st.session_state.get("admin_tab")


if (linked_tab := st.query_params.get("flik")) in tab_names:
    st.session_state["admin_tab_sparad"] = linked_tab
    del st.query_params["flik"]
saved_tab = st.session_state.get("admin_tab_sparad")
tabs = st.tabs(
    tab_names, key="admin_tab", on_change=_spara_flik,
    default=saved_tab if saved_tab in tab_names else None,
)
for tab, tab_name in zip(tabs, tab_names, strict=True):
    with tab:
        if tab_name == "Inställningar":
            render_settings_tab()
        elif tab_name == "LLM-profiler":
            render_llm_settings()
        elif tab_name == "Logg":
            render_log_tab(recent_jobs)
        elif tab_name == "Jobbhistorik":
            if not recent_jobs:
                st.caption("Inga jobb ännu.")
            else:
                for job in recent_jobs:
                    status = format_job_status(str(job["status"]))
                    col1, col2 = st.columns([5, 1])
                    col1.markdown(
                        f"**{job['operation']}** — {status} · `{job['id'][:8]}` · {job['created_at']}"
                    )
                    deletable = job["active_slot"] is None
                    if col2.button("Ta bort", key=f"delete_{job['id']}", disabled=not deletable):
                        conn = db.connect()
                        db.init_schema(conn)
                        db.delete_admin_job(conn, job["id"])
                        conn.close()
                        log_path = job.get("log_path")
                        if log_path:
                            Path(log_path).unlink(missing_ok=True)
                        st.rerun(scope="app")
                    if job.get("error"):
                        st.caption(f"Fel: {job_failure_text(job)}")
                    if job.get("message"):
                        st.caption(f"Meddelande: {job['message']}")
        else:
            # Neo4j-kortet först: kopiorna kräver en startad databas.
            render_neo4j_section(disabled=busy)
            for operation_id in ADMIN_OPERATIONS:
                if operation_id not in NEO4J_OPERATION_IDS:
                    render_operation(get_registry().get(operation_id), disabled=busy)
