"""Arbetsflöden: läsa in, granska, skanna om och bearbeta materialet steg för steg."""

from __future__ import annotations

import streamlit as st

import casebook_ui as _casebook_ui
from admin_ui import render_job_panel, render_operation
from operations.registry import get_registry
from web_log import get_logger
from workflows import FLOWS, Flow, flow_by_id

LOG = get_logger("floden")


def _spegla_val() -> None:
    """Adressen bär valet, så att det överlever sidbyten och går att länka till."""
    if st.session_state.get("flode"):
        st.session_state["flode_sparat"] = st.session_state["flode"]
        st.query_params["flode"] = st.session_state["flode"]


def _valj_flode() -> Flow:
    if not st.session_state.get("flode"):
        sparat = st.query_params.get("flode") or st.session_state.get("flode_sparat")
        st.session_state["flode"] = flow_by_id(sparat).id
    titles = {flow.id: flow.title for flow in FLOWS}
    chosen = st.segmented_control(
        "Flöde", list(titles), format_func=titles.__getitem__, key="flode",
        on_change=_spegla_val, label_visibility="collapsed",
    )
    LOG.debug("Valt flöde: %s", chosen)
    return flow_by_id(chosen or st.session_state.get("flode_sparat"))


def _render_flow(flow: Flow, *, disabled: bool) -> None:
    registry = get_registry()
    st.caption(flow.intro)
    if flow.needs_graph:
        st.page_link("sidor/8_Admin.py", label="Kräver att grafdatabasen är igång. Starta den i Admin",
                     icon=":material/database:", query_params={"flik": "Databas"})
    for number, step in enumerate(flow.steps, 1):
        heading = f"{number}. {step.title}"
        if step.operation:
            render_operation(registry.get(step.operation), disabled=disabled, heading=heading)
            continue
        with st.container(border=True):
            st.subheader(heading)
            st.caption(step.text)
            st.page_link(step.page, label=step.link, icon=":material/arrow_forward:",
                         query_params=dict(step.params))
    if flow.extra and st.toggle("Visa enskilda delsteg", key=f"extra_{flow.id}",
                                help="Delsteg som normalt körs av stegen ovan, "
                                     "för den som vill köra dem var för sig."):
        for operation_id in flow.extra:
            render_operation(registry.get(operation_id), disabled=disabled)


st.set_page_config(page_title="Palmemordsarkivet — Flöden", layout="wide")
_casebook_ui.render_page_header("Flöden", "läs in, granska och bearbeta materialet steg för steg")
busy = render_job_panel()
_render_flow(_valj_flode(), disabled=busy)
