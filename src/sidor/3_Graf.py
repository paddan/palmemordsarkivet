"""Streamlit-sida: utforska kunskapsgrafen som interaktivt ego-nätverk.

Fristående multipage-sida (kräver inga ändringar i Utredning.py). Söker en entitet
i Neo4j och ritar dess nätverk med Cytoscape (st-link-analysis): dubbelklick
på en entitets-, händelse- eller uppslagsnod gör den till center, dubbelklick på
en dokumentnod öppnar PDF:en och på en observation öppnar källsidan.
Degraderar snällt om Neo4j inte är igång.
"""
from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import casebook_ui as _casebook_ui  # noqa: E402
import citations as _citations  # noqa: E402
from graph import viz  # noqa: E402

st.set_page_config(page_title="Palmemordsarkivet — Graf", layout="wide")
_casebook_ui.render_page_header("Kunskapsgraf")
mode = st.radio("Vad vill du göra?", ["Utforska", "Granska och uppdatera"], horizontal=True,
                index=int(st.query_params.get("vy") == "granska"))
if mode == "Granska och uppdatera":
    st.caption("Analysera materialet, granska ett förslag i taget och uppdatera sedan grafen.")
    from graph.review_ui import render_review

    render_review(ROOT)
    st.stop()

st.caption("Sök en person, plats, organisation, händelse, ett dokument eller ett uppslag. "
           "Dubbelklicka på en observation för att öppna källsidan i PDF:en.")

try:
    from st_link_analysis import EdgeStyle, NodeStyle, st_link_analysis
except ImportError:  # pragma: no cover — optional extra
    st.warning("Installera grafstödet med `pip install -e .[graph]`.")
    st.stop()

password = viz.resolve_password()
if not password:
    st.warning(
        "Neo4j-lösenord saknas. Starta grafen med "
        "`.venv/bin/python scripts/neo4j.py` (skapar `neo4j/.password`) och "
        "ladda den med `.venv/bin/python scripts/load_graph.py`."
    )
    st.stop()

@st.cache_resource(show_spinner=False)
def _driver(pw: str):
    """Singleton Neo4j-driver (stabil över reruns). Vid omstart av Neo4j —
    rensa cachen via menyn ⋮ → Clear cache, eller starta om appen."""
    return viz.connect(pw)


try:
    driver = _driver(password)
except Exception as exc:  # noqa: BLE001
    st.error(
        f"Kan inte nå Neo4j på `bolt://localhost:7687`. Starta den med "
        f"`.venv/bin/python scripts/neo4j.py`.\n\n```\n{exc}\n```"
    )
    st.stop()


@st.cache_data(ttl=30, show_spinner=False)
def _search(q: str) -> list[dict]:
    with driver.session() as s:
        rows: list[dict] = viz.search_entities(s, q, limit=25)
        rows += viz.search_documents(s, q, limit=25)
        return rows


@st.cache_data(ttl=30, show_spinner=False)
def _document_layer_loaded() -> bool:
    with driver.session() as s:
        return bool(viz.document_layer_loaded(s))


if not _document_layer_loaded():
    st.info("Dokumentnoderna är inte inlästa — kör Ladda dokumentnoder i Flöden → Kunskapsgraf.")


@st.cache_data(ttl=300, show_spinner=False)
def _coverage() -> tuple[int, int]:
    with driver.session() as s:
        med, totalt = viz.graph_coverage(s)
        return med, totalt


analysed, total_docs = _coverage()
st.caption(f"Grafen bygger på {analysed:,} av {total_docs:,} dokument. ".replace(",", " ")
           + "I de övriga har personer och relationer inte plockats ut än, så att något saknas "
             "här betyder inte att det saknas i arkivet.")
st.page_link("sidor/11_Flöden.py", label="Plocka ut fler personer och relationer",
             icon=":material/account_tree:", query_params={"flode": "graf"})

if "graf_q" not in st.session_state:  # Sök länkar hit med ?q=
    st.session_state["graf_q"] = st.query_params.get("q", "")
query = st.text_input("Sök i grafen", key="graf_q",
                      placeholder="Namn (en del räcker), plats, dokument eller uppslag")

with st.sidebar:
    st.header("Visning")
    max_nodes = st.slider("Max grannar", 10, 150, 80,
                          help="Tak på antal relationsrader som hämtas runt entiteten.")
    graph_height = st.slider("Grafhöjd (px)", 400, 1400, 660, step=20,
                             help="Justera graffönstrets höjd.")

linked_centers = _casebook_ui.decode_graph_centers_param(
    st.query_params.get("centers")
)
use_linked_centers = bool(linked_centers) and not query.strip()

if not query.strip() and not use_linked_centers:
    st.info("Skriv ett namn för att rita nätverket.")
    st.stop()

if use_linked_centers:
    seed_centers = linked_centers
    seed_key = tuple(sorted((c["label"], c["norm"]) for c in seed_centers))
    st.caption(
        "Visar: "
        + ", ".join(f"{c['namn']} ({c['label']})" for c in seed_centers)
    )
else:
    hits = _search(query.strip())
    if not hits:
        st.info(f"Inga entiteter, dokument eller uppslag matchar “{query}”.")
        st.stop()

    labels = [f'{h["namn"]}  ·  {h["label"]}' for h in hits]
    idx = st.selectbox("Träffar", range(len(hits)), format_func=lambda i: labels[i])
    seed = hits[idx]
    seed_centers = [seed]
    seed_key = (seed["label"], seed["norm"])

# Ackumulera utfällda noder. Byter man frö nollställs utfällningen.
if st.session_state.get("graph_seed") != seed_key:
    st.session_state["graph_seed"] = seed_key
    st.session_state["graph_centers"] = list(seed_centers)
centers = st.session_state["graph_centers"]

# Det senast valda centret styr vyn: ett dokument eller uppslag visar
# dokumentlagret, annars den vanliga entitetsvyn (dokument/uppslag bland
# centren lämnas då utanför).
newest = centers[-1]
doc_view = newest["label"] in ("Dokument", "Uppslag", "Händelse")
doc_props: dict | None = None
all_docs: list[dict] = []
if doc_view:
    with driver.session() as s:
        if newest["label"] == "Dokument":
            doc_props, doc_rows = viz.fetch_document_ego(
                s, newest["norm"], limit=max_nodes)
            doc_center = (
                {"stem": newest["norm"], **doc_props} if doc_props
                else {"stem": newest["norm"]})
        elif newest["label"] == "Uppslag":
            doc_rows = viz.fetch_uppslag_ego(s, newest["norm"], limit=max_nodes)
            doc_center = {"kod": newest["norm"]}
        else:
            doc_rows = viz.fetch_event_ego(s, newest["norm"], limit=max_nodes)
            doc_center = {"event_id": newest["norm"], "namn": newest["namn"]}
    nodes, edges = viz.assemble_document_graph(doc_center, doc_rows)
    view_centers = [newest]
else:
    # Växeln gör något bara i entitetsvyn, så den ritas först här.
    with st.sidebar:
        show_docs = st.toggle("Visa dokument som nämner entiteten", value=True)
    # Hämta och slå ihop ego-nätverken för alla utfällda entitetscenter.
    view_centers = [c for c in centers if c["label"] in viz.LABELS]
    all_rels: list[dict] = []
    with driver.session() as s:
        for c in view_centers:
            rels, docs_ = viz.fetch_ego(s, c["norm"], c["label"], limit=max_nodes)
            all_rels.extend(rels)
            for d in docs_:
                all_docs.append({**d, "center_norm": c["norm"]})
    all_rels = viz.dedup_rels(all_rels)
    if not show_docs:
        all_docs = []
    nodes, edges = viz.assemble_graph(view_centers, all_rels, all_docs)
docs = all_docs

with st.sidebar:
    st.divider()
    st.subheader("Expandera")
    st.caption(f"Utfällda noder: {len(centers)} — dubbelklicka en nod i grafen "
               "för att fälla ut den.")
    reset_label = (
        "Återställ till länkad graf"
        if use_linked_centers
        else "Återställ till sökt nod"
    )
    if len(centers) > len(seed_centers) and st.button(
        reset_label,
        use_container_width=True,
    ):
        st.session_state["graph_centers"] = list(seed_centers)
        st.rerun()

center_names = ", ".join(f"{c['namn']} ({c['label']})" for c in view_centers)
st.caption(f"**{center_names}** — {len(nodes)} noder, {len(edges)} kanter"
           + (f" · nämns i {'minst ' if len(all_docs) >= max_nodes else ''}{len(all_docs)} dokument"
              if all_docs else ""))

if doc_view and newest["label"] == "Dokument":
    if doc_props is None:
        st.warning("Dokumentet finns inte i dokumentlagret — kör Ladda dokumentnoder i Flöden → Kunskapsgraf.")
    else:
        with st.container(border=True):
            for etikett, varde in viz.document_meta_rows(doc_props):
                st.markdown(f"**{etikett}:** {varde}")
            doc_pdf = _casebook_ui.find_pdf(ROOT, newest["norm"])
            if doc_pdf and st.button("Öppna PDF", key="doc_open_pdf"):
                _casebook_ui.open_pdf_in_browser(doc_pdf)

if len(nodes) <= 1 and not edges:
    st.info("Noden har inga registrerade relationer eller dokument i grafen ännu.")
else:
    elements = viz.to_cytoscape_elements(nodes, edges)
    node_styles = [
        NodeStyle(typ, viz.NODE_COLORS[typ], "name", viz.NODE_ICONS[typ])
        for typ in ("Person", "Plats", "Organisation", "Dokument", "Uppslag",
                    "Observation", "Händelse")
    ]
    # labeled=None kringgår en biblioteksbugg: deprecation-varningen triggar
    # på "is not None" så även defaultvärdet False varnar.
    edge_styles = [EdgeStyle("REL", caption="name", labeled=None, directed=True)]
    # Höjden bakas in i nyckeln — komponenten läser height bara vid mount.
    ret = st_link_analysis(
        elements, layout="cose",
        node_styles=node_styles, edge_styles=edge_styles,
        height=graph_height, key=f"graf_cy_{graph_height}",
        node_actions=["expand"],
    )
    # Expand-händelser dedupas på timestamp — komponentens returvärde
    # består över reruns och skulle annars återutföras varje gång.
    if ret and ret.get("action") == "expand":
        ts = ret.get("timestamp")
        if ts != st.session_state.get("graf_last_evt"):
            st.session_state["graf_last_evt"] = ts
            by_id = {n["id"]: n for n in nodes}
            center_ids = {n["id"] for n in nodes if n.get("center")}
            changed = False
            for nid in ret.get("data", {}).get("node_ids", []):
                n = by_id.get(nid)
                if n is None:
                    continue
                if n["type"] == "Dokument":
                    pdf = _casebook_ui.find_pdf(ROOT, n.get("stem") or "")
                    if pdf:
                        _casebook_ui.open_pdf_in_browser(pdf)
                elif n["type"] == "Observation":
                    pdf = _casebook_ui.find_pdf(ROOT, n.get("stem") or "")
                    if pdf:
                        _casebook_ui.open_pdf_in_browser(pdf, page=n.get("page"))
                elif nid not in center_ids:
                    norm = (nid[len("upp:"):] if n["type"] == "Uppslag" else
                            n.get("event_id") if n["type"] == "Händelse" else nid)
                    st.session_state["graph_centers"].append(
                        {"norm": norm, "namn": n["namn"], "label": n["type"]})
                    changed = True
            if changed:
                st.rerun()

# Källdokument med PDF-knappar (återanvänder citations-uppslaget mot filsystemet).
if docs:
    st.subheader(f"Källdokument ({len(docs)})")
    nr_to_pdf = _citations.build_nr_to_pdf(ROOT)
    for i, d in enumerate(docs):
        nr = (d.get("nr") or "").strip()
        cands = _citations.resolve_nr_all(nr, nr_to_pdf) if nr else []
        with st.container(border=True):
            cols = st.columns([6, 2])
            with cols[0]:
                st.markdown(f"**{d.get('nr', '')}** — {d.get('titel', '') or d['stem']}")
            with cols[1]:
                if cands and st.button("Öppna PDF", key=f"pdf_{i}",
                                       use_container_width=True):
                    _casebook_ui.open_pdf_in_browser(cands[0])
