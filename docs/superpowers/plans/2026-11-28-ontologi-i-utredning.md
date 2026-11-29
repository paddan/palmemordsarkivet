# Ontologi i Utredning — implementationsplan

> **För agentiska arbetare:** KRÄVD UNDER-SKILL: använd superpowers:subagent-driven-development (rekommenderas) eller superpowers:executing-plans för att genomföra planen uppgift för uppgift. Stegen använder kryssrutor (`- [ ]`).

**Mål:** Modellen i utredningsläget kan fråga ontologin efter tidslinjer, motsägelser och dokumentkontext, sökningen kan avgränsas till en ankarhändelse eller ett uppslag i båda lägena, och svarsgrafen visar de citerade dokumentens uppslag och observationer.

**Arkitektur:** Tre nya MCP-verktyg i `src/rag/mcp_server.py` (Claude-vägen, subprocess) med samma scheman i `Utredning.OPENAI_TOOLS` och `_run_tool` (OpenAI-vägen, i processen). Verktygstexten byggs av rena formatterare i `src/ontologi/tool_text.py` ur läsmodulen `ontologi.queries` från delprojekt 3. Filtren löses till dokumentstammar i grafen och blir ett LanceDB-`where` på samma sätt som facetterna i dag.

**Teknik:** Python 3.11+, MCP (`FastMCP`), Neo4j 5, LanceDB, Streamlit, pytest.

**Spec:** `docs/superpowers/specs/2026-11-27-ontologi-mordnatten-design.md` — delprojekt 4 (avsnittet Utredning). **Kräver delprojekt 3** (`docs/superpowers/plans/2026-11-28-ontologi-vyn-mordnatten.md`), som ger `src/ontologi/queries.py`.

## Globala villkor

- Kommentarer, docstrings, verktygsbeskrivningar, UI-text och dokumentation på svenska.
- Ingen `git commit`/`git push` av agenter.
- **Samma verktygsmängd i båda vägarna:** varje nytt verktyg finns i `mcp_server.py`, i `Utredning.OPENAI_TOOLS`, i `_run_tool` och i Claude-vägens `allowed_tools` (`Utredning.py` och `src/rag/ask.py`); `tests/test_mcp_server.py::test_openai_verktygsscheman_matchar_mcp_verktygen` bevakar mängden.
- **Grafen är inte belägg:** varje verktygssvar börjar med raden `Kunskapsgrafen pekar ut var uppgifter står — läs sidan med get_page innan du citerar.` och varje uppgift har en `source:`-rad i exakt samma format som `search_archive` (`format_context(include_source=True)`: `source: "<stam>.txt"` som JSON-sträng) plus `sida:` och sin status.
- **Status syns alltid**, och verktygen tar `bara_granskade` (standard `false`).
- **Maskning:** en maskad uppgift skrivs `maskat vittne (<kategori>)`, aldrig med namn; inget verktyg returnerar `SAMMA_PERSON` för maskade.
- **Neo4j nere:** verktyget svarar `Kunskapsgrafen svarar inte — verktyget är otillgängligt. Använd search_archive.` (ingen exception till modellen), loggar med `level="warning"`, och den vanliga sökningen fungerar.
- Lösenordet till Neo4j loggas aldrig och skickas inte i argument; subprocessen läser det som Graf-sidan gör (`graph.viz.resolve_password`).
- Promptens verktygsreferens (`prompts.MCP_SYSTEM_PROMPT`) och skrivhjälpen (`admin_ui.PROMPT_WRITING_HELP`) uppdateras i samma ändring som verktygen (AGENTS.md kräver att de stämmer).
- Verifiering: `.venv/bin/python scripts/test.py --static` grönt efter varje uppgift.

## Fokus vid granskning

1. **Modellen anropar `document_context` med ett gissat filnamn eller en titel** — svaret säger att källan inte finns och föreslår `search_archive`, inget undantag. Test i uppgift 2.
2. **Ett filter (händelse/uppslag) som ger noll dokument** — RAG-sökningen säger det i statusraden (som facetterna gör) i stället för att tyst söka i hela arkivet. Test i uppgift 4.
3. **Verktyget får hundratals observationer** — svaret begränsas (`MAX_RADER = 40`) med en rad om hur många som utelämnades, så kontexten inte sprängs. Test i uppgift 1.
4. **Byte mellan RAG- och utredningsläget** — filtervalen ligger kvar (speglas med `_spara_sokval`/`_aterstall_sokval` som övriga sökval). Test i uppgift 4.
5. **En `source:`-rad i verktygssvaret med `—` och citattecken i stammen** — citatlänken i svaret löses till rätt PDF. Test i uppgift 2.

---

### Task 1: Rena formatterare för verktygssvaren

**Filer:**
- Skapa: `src/ontologi/tool_text.py`
- Test: `tests/test_ontologi_tool_text.py`

**Gränssnitt:**
- Konsumerar: radformen från `ontologi.queries.fetch_observations` och motsägelseformen från `ontologi.queries.find_contradictions` (delprojekt 3, uppgift 1).
- Producerar:
  - `GRAF_INLEDNING = "Kunskapsgrafen pekar ut var uppgifter står — läs sidan med get_page innan du citerar."`
  - `MAX_RADER = 40`
  - `format_timeline(rows: list[dict], *, rubrik: str) -> str` — inledningen, rubriken, sedan per observation: `tid` (`tid_fran–tid_till` eller `tid_text`), händelse, vittne (namn, `maskat vittne (<kategori>)` eller `okänt vittne`), plats, status, utdrag (högst 300 tecken), `source:`-raden och `sida:`; högst `MAX_RADER` med en avslutande rad `… och N observationer till (förfina med händelse eller tidsintervall).`.
  - `format_contradictions(pairs: list[dict], rows_by_id: dict[str, dict]) -> str` — per par: slag, `skal`, och båda observationerna i samma format som ovan.
  - `format_document_context(ctx: dict) -> str` — dokumentets nr, titel, uppslag (med antal andra dokument i uppslaget), hänvisningar ut och in, förälder och delar, antal observationer per status; varje refererat dokument med `source:`.
  - Källraden byggs med samma funktion som `search_archive` använder för sin `source:`-rad (återanvänd, kopiera inte).

- [ ] **Steg 1: Skriv de fallerande testerna**

```python
def test_timeline_text_has_intro_source_and_status(): ...
    # två rader → texten börjar med GRAF_INLEDNING, innehåller 'source: "A — T.txt"', 'sida: 3', 'ogranskad'
def test_masked_witness_never_named():
    rad = _rad(vittne={"typ": "maskad", "namn": None, "kategori": "namn", "roll": "granne"})
    assert "maskat vittne (namn)" in format_timeline([rad], rubrik="x")
def test_timeline_is_capped(): ...            # 45 rader → 40 skrivs, raden '… och 5 observationer till'
def test_source_line_matches_search_archive_format(): ...
    # stam med citattecken och tankstreck → samma rad som search_archive skulle ge för samma källa
def test_contradiction_text_shows_both_sides(): ...
def test_document_context_text(): ...
```

- [ ] **Steg 2: Kör och se dem falla.**
- [ ] **Steg 3: Implementera.**
- [ ] **Steg 4: Kör testerna** → PASS; `scripts/test.py --static` utan fel.

---

### Task 2: De tre verktygen i MCP-servern och i OpenAI-vägen

**Filer:**
- Ändra: `src/rag/mcp_server.py`, `src/Utredning.py` (`OPENAI_TOOLS`, `_run_tool`, `allowed_tools`), `src/rag/ask.py` (`allowed_tools`)
- Skapa: `src/ontologi/graph_tools.py` (gemensam kärna som båda vägarna anropar)
- Test: `tests/test_ontologi_graph_tools.py`, `tests/test_mcp_server.py`

**Gränssnitt:**
- Konsumerar: `fetch_observations`, `timeline`, `find_contradictions` (delprojekt 3), `graph.viz.fetch_document_ego` och `graph.viz.resolve_password` (befintliga), formatterarna (uppgift 1).
- Producerar (`graph_tools.py`):
  - `class GraphUnavailable(Exception)`.
  - `open_session()` — kontexthanterare; drivrutinen cachas per process (`NEO4J_URI` i miljön, standard `bolt://localhost:7687`, användare `NEO4J_USER` eller `neo4j`, lösenord via `resolve_password`); anslutningsfel → `GraphUnavailable`.
  - `tool_timeline(*, handelse: str = "", vittne: str = "", nyckelperson: str = "", fran: str = "", till: str = "", bara_granskade: bool = False) -> str` — `fran`/`till` `HH:MM` filtrerar på överlappande fönster; okänt händelse-id → svar som listar giltiga id ur `load_config()`.
  - `tool_contradictions(*, handelse: str = "", slag: str = "", bara_granskade: bool = False) -> str` — `slag` ∈ `{"", "tid", "plats", "signalement"}`.
  - `tool_document_context(*, source: str) -> str` — `source` är filnamnet från en sökträff (`<stam>.txt`); okänd källa → `Källan finns inte i grafen: <source>. Använd exakt source-värdet från search_archive.`
  - Alla tre fångar `GraphUnavailable` och returnerar meddelandet ur Globala villkor.
- `mcp_server.py`: `@mcp.tool()` `timeline`, `find_contradictions`, `document_context` med `Annotated`-beskrivningar på svenska som anropar `graph_tools`. Docstringarna säger när verktyget ska användas (frågor om tidsförlopp, motstridiga vittnesuppgifter, ett dokuments sammanhang) och att svaret måste beläggas med `get_page`.
- `Utredning.py`: tre poster i `OPENAI_TOOLS` med samma namn, parametrar och standardvärden; `_run_tool` anropar `graph_tools`; `allowed_tools` får `mcp__arkiv__timeline`, `mcp__arkiv__find_contradictions`, `mcp__arkiv__document_context` (även i `src/rag/ask.py`).

- [ ] **Steg 1: Skriv de fallerande testerna** — `graph_tools` med monkeypatchad `open_session` (fake som höjer `GraphUnavailable` respektive ger rader), okänd källa, okänt händelse-id; befintliga `test_openai_verktygsscheman_matchar_mcp_verktygen` utökas så att standardvärdet för `bara_granskade` är `false` i båda; en test att `allowed_tools` i båda filerna innehåller alla MCP-verktygen (`mcp__arkiv__` + namn för varje `mcp.list_tools()`); ett Neo4j-test (testcontainer) för `tool_timeline` och `tool_document_context` mot riktig inläsning.
- [ ] **Steg 2: Kör och se dem falla.**
- [ ] **Steg 3: Implementera.**
- [ ] **Steg 4: Kör testerna** → PASS; `scripts/test.py --static` utan fel.

---

### Task 3: Prompt och skrivhjälp

**Filer:**
- Ändra: `src/prompts.py` (`MCP_SYSTEM_PROMPT`), `src/admin_ui.py` (`PROMPT_WRITING_HELP`, `PROMPT_MODE_HELP`)
- Test: `tests/test_prompts.py`, `tests/test_admin_ui.py`
- Dokumentation: `docs/teknisk-referens.md` (utredningsläget), `AGENTS.md` (MCP-läget: de nya verktygen och att grafen inte är belägg)

**Gränssnitt:**
- Promptens verktygsreferens får en post per nytt verktyg med parametrar och returdata, och en regel: *uppgifter från kunskapsgrafen (timeline, find_contradictions, document_context) är LLM-tolkningar med status; citera aldrig dem som belägg — läs sidan med get_page och citera den; skriv ut status ogranskad när uppgiften inte är granskad; nämn aldrig ett namn för ett maskat vittne.*
- `PROMPT_WRITING_HELP` beskriver samma sak för den som skriver en egen prompt.

- [ ] **Steg 1: Skriv de fallerande testerna** — prompten nämner alla verktyg som `mcp_server` har (namnmängd), och innehåller fraserna `get_page` och `ogranskad`; skrivhjälpen nämner de tre nya verktygen.
- [ ] **Steg 2: Kör och se dem falla.**
- [ ] **Steg 3: Implementera och dokumentera.**
- [ ] **Steg 4: Kör testerna** → PASS; `scripts/test.py --static` utan fel.

---

### Task 4: Filter på ankarhändelse och uppslag i båda lägena

**Filer:**
- Ändra: `src/Utredning.py` (`_render_rag_settings`, `_render_mcp_settings`, RAG-sökningen kring `facet_stems`, Claude-vägens miljö kring `ENV_RERANKER`), `src/rag/mcp_server.py` (`search_with_settings` och `search_archive`), `src/ontologi/graph_tools.py`
- Test: `tests/test_ontologi_graph_tools.py`, `tests/test_utredning_ui.py`, `tests/test_mcp_server.py`

**Gränssnitt:**
- Producerar:
  - `graph_tools.stems_for_filter(*, handelse: str = "", uppslag: str = "") -> set[str] | None` — `None` när inget filter är valt; annars stammarna för dokument med observationer som `AVSER` händelsen respektive `INGÅR_I` uppslaget (snitt om båda); `GraphUnavailable` vidare till anroparen.
  - `mcp_server.search_with_settings(..., where: str | None = None)` och miljövariablerna `MCP_FILTER_HANDELSE`, `MCP_FILTER_UPPSLAG` (Claude-vägen); `search_archive` löser filtret med `stems_for_filter` och `facets.sources_where_clause` vid varje anrop; grafen nere → sökningen görs utan filter och svaret får raden `Filtret kunde inte användas (kunskapsgrafen svarar inte) — sökningen gäller hela arkivet.`
  - Sidofältet: i båda sektionerna en rullista **Ankarhändelse** (tom + händelserna ur `load_config()` i ordning) och ett textfält **Uppslag** (t.ex. `D-4991`, normaliseras som i Graf-sidans uppslagssökning); nycklar `rag_handelse`/`rag_uppslag` och `mcp_handelse`/`mcp_uppslag`, speglade med `_spara_sokval`/`_aterstall_sokval`, och värdena går in i `sokval`.
  - RAG-läget: filtrets stammar slås ihop med facetternas (snitt när båda finns) före `sources_where_clause`; noll stammar → statusraden `Inga dokument matchar filtret — ta bort händelse- eller uppslagsfiltret.` och ingen sökning.
  - OpenAI-vägen i utredningsläget skickar `where` direkt; Claude-vägen sätter `MCP_FILTER_HANDELSE`/`MCP_FILTER_UPPSLAG` i subprocessens miljö.

- [ ] **Steg 1: Skriv de fallerande testerna** — `stems_for_filter` (fake-session: inget filter → `None`, båda → snitt); `search_archive` med filter och nere graf (svaret har raden ovan); AppTest: filtren ritas i båda lägena, överlever ett lägesbyte, och noll stammar ger statusraden utan sökning.
- [ ] **Steg 2: Kör och se dem falla.**
- [ ] **Steg 3: Implementera.**
- [ ] **Steg 4: Kör testerna** → PASS; `scripts/test.py --static` utan fel.

---

### Task 5: Svarsgrafen visar de citerade dokumenten

**Filer:**
- Ändra: `src/Utredning.py` (`_render_answer_graph`), `src/graph/viz.py`
- Test: `tests/test_viz.py`, `tests/test_utredning_ui.py`

**Gränssnitt:**
- Konsumerar: `citations` (befintlig tolkning av `[Nr X, sida Y]` till stammar), `viz.fetch_document_ego`/`assemble_document_graph` (befintliga, utökade med observationer i delprojekt 3 uppgift 6).
- Producerar: `viz.cited_documents_graph(session, stems: list[str], *, limit_per_doc: int = 10) -> tuple[list[dict], list[dict]]` — slår ihop dokumentgraferna för de citerade stammarna (dubbletter av noder och kanter slås ihop) med bara uppslag, observationer och händelser (inte hänvisningar eller entiteter, för läsbarhetens skull). `_render_answer_graph` visar den som en egen flik **Dokument i svaret** bredvid den befintliga entitetsgrafen; utan citat eller utan graf visas en kort rad i stället.

- [ ] **Steg 1: Skriv de fallerande testerna** — ren test att sammanslagningen dedupar noder och kanter; AppTest att fliken finns när svaret har citat och att den ger en rad när grafen är nere.
- [ ] **Steg 2: Kör och se dem falla.**
- [ ] **Steg 3: Implementera.**
- [ ] **Steg 4: Kör testerna** → PASS; `scripts/test.py --static` utan fel.
- [ ] **Steg 5: Prova i appen (efter användarens klartecken)** — ställ en fråga om skotten i utredningsläget med en billig profil; kontrollera att modellen anropar `timeline`, läser sidan med `get_page`, citerar sidan och anger status, och att fliken **Dokument i svaret** visar uppslag och observationer.
