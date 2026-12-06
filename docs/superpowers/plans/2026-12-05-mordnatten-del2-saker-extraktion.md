# Mordnatten del 2: säker extraktion med härledda tider — implementationsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** En ny extraktion som bara tar med det som står: vittnesnamn med säker källa (dokumenttiteln före OCR), klockslag bara när de står, relativa tider som ordagranna relationer till en ankarhändelse med härledd tid som räknas i kod, plus nollställning av gamla ontologidata.

**Architecture:** Rena moduler för titelnamn (`ontologi/titelnamn.py`) och tidshärledning (`ontologi/tider.py`) testas fristående. `extraction.py` får schema v2 och strängare kontroller; titeln skickas in i prompten och i `parse_response`. Extraktionens identitet utökas med ett fingeravtryck av händelselistan (ny kolumn, migration 18). Härledda tider lagras aldrig — läsvägen (`queries`, verktyg, vyer) räknar dem ur `cfg.handelser` och `tidsmarginaler.json`. Nollställningen är en egen operation `reset-mordnatten`.

**Tech Stack:** Python 3.11+, SQLite (`src/db/`), Neo4j, Streamlit, pytest.

**Spec:** `docs/superpowers/specs/2026-12-05-mordnatten-handelser-belagg-design.md` (*Projekt 2*, *Händelsernas påverkan på extraktionen*, *Övriga berörda delar*). Del 1 är genomförd (staged i arbetskopian).

**Utanför den här planen (del 3):** nya vyerna Händelser-observationer och Vittnen, beslut i state.db, att ta bort granskningskön/identitetsvyn, tidslinje över hela kvällen. Gamla vyer hålls bara körbara med de nya fälten.

## Global Constraints

- Ingen `git commit`/`git push` (AGENTS.md); ägaren kör `/cap`.
- Kör tester med `PYTHONPATH=$PWD/src /Users/patrik/projects/palmemordsarkivet/.venv/bin/pytest …` från arbetskopian; slutkontroll `pytest`, `ruff check .`, `mypy --explicit-package-bases src` samma väg.
- Svenska i kod, kommentarer, UI, loggar. Loggning: `ctx.log(..., level=…)` i pipelinekod, `web_log.get_logger("mordnatten")` i sidor.
- All SQLite-SQL i `src/db/` med re-export i `src/db/__init__.py` (+ `__all__`).
- Ny operation = registry + `scripts/X.py` + `./X.sh` + `admin_ui.OPERATION_HELP` (alla fält, i formulärordning).
- Ny `schemaversion` = **2** i `data/ontologi/schema.json`.
- Tidsmarginaler (startvärden, minuter): `strax` 0–10, `en stund` 5–30, `obestämd` 0–60; fil `data/ontologi/tidsmarginaler.json`.
- Härledning: `efter` → [ankare.tid_till + min, ankare.tid_till + max]; `före` → [ankare.tid_fran − max, ankare.tid_fran − min]; `under` → [ankare.tid_fran, ankare.tid_till]. Härledda tider lagras aldrig.
- Motsägelser och avvikelser räknas **bara** på `tid_typ == "klockslag"`.
- Händelser till LLM:en: `id`, `namn`, `beskrivning` — **inga tider**.
- Initialer och förkortade namn expanderas aldrig och ger aldrig `SAMMA_PERSON`-förslag; maskade vittnen får aldrig identitetskant.
- Kontrollen "står på sidan" = `normalize_text(x) in normalize_text(sidtext)` (samma som utdraget).
- Nollställningen rör aldrig `Dokument`, `Sida`, `Uppslag`, `Händelse`, `Kartplats`, `Nyckelperson` eller kunskapsgrafen.

## Review Focus

1. **Titel med namn följt av svans** ("Alla förhör med Ulf Lingärde och ev PM …", "Förhör med Bo Tibblin om Alf Enerström mm") — bara det förhörda namnet ska tas (Task 2: tabelltestet).
2. **OCR-stavat namn nära titelnamnet men annan person med samma efternamn** ("Bo Hage" mot titeln "Anna Hage") — får inte få titelns stavning (Task 2: `test_match_requires_similar_full_name`).
3. **Relativ tid mot en händelse vars fönster ägaren sedan rättar** — härledd tid ska följa direkt utan ny extraktion (Task 1: `test_derived_follows_event_change`).
4. **Klockslag i ord eller utan siffror i texten** ("kvart över elva") — får inte bli `klockslag` (Task 3: `test_clock_requires_digits_in_text`).
5. **Gamla vyer och MCP-verktyg med observationer som saknar `tid_fran`** (relativa/saknas) — ska inte krascha och ska märka härledd tid (Task 6: `test_timeline_marks_derived`, `test_old_views_handle_relative_rows`).

---

### Task 1: Tidsmarginaler och härledda tider

**Files:**
- Create: `data/ontologi/tidsmarginaler.json`, `src/ontologi/tider.py`
- Modify: `src/ontologi/config.py` (`OntologiConfig.tidsmarginaler`, `load_config`)
- Test: `tests/test_ontologi_tider.py`, `tests/test_ontologi_config.py`

**Interfaces:**
- Produces:
  - `tidsmarginaler.json`: `{"marginaler": {"strax": [0, 10], "en stund": [5, 30], "obestämd": [0, 60]}}`
  - `OntologiConfig.tidsmarginaler: dict[str, tuple[int, int]]` (sist i dataclassen med default `{}` så befintliga konstruktorer fungerar); `load_config` validerar exakt nycklarna `strax`, `en stund`, `obestämd`, heltal 0 ≤ min ≤ max ≤ 240.
  - `RIKTNINGAR = ("före", "efter", "under")`, `NARHETER = ("strax", "en stund", "obestämd")` i `tider.py`.
  - `@dataclass(frozen=True) class HarleddTid: fran: str; till: str; riktning: str; narhet: str; ankare_id: str; ankare_namn: str; ankare_fran: str; ankare_till: str`
  - `harled(riktning: str | None, narhet: str | None, ankare_id: str | None, cfg: OntologiConfig) -> HarleddTid | None` — `None` om något saknas eller ankaret inte finns. Tider klipps till 00:00–23:59.
  - `effektiv_tid(row: dict, cfg: OntologiConfig) -> tuple[str | None, str | None, bool]` — (fran, till, härledd); uttalat klockslag (`tid_typ == "klockslag"`) går före härledd.

- [ ] **Step 1: Skriv de fallerande testerna** — `test_efter_uses_end_plus_margin` (ankare 23:05–23:12, `efter`/`strax` → 23:12–23:22), `test_fore_uses_start_minus_margin` (`före`/`en stund` → fran−30..fran−5), `test_under_is_event_window`, `test_unknown_anchor_gives_none`, `test_derived_follows_event_change` (byt ankarets tider via `dataclasses.replace` → ny härledning), `test_clamps_to_day`, `test_explicit_clock_wins_over_relation` (`effektiv_tid`), `test_margins_validation_rejects_bad_files` (config: saknad nyckel, min>max, negativt).
- [ ] **Step 2: Kör och se dem fallera** — `pytest tests/test_ontologi_tider.py tests/test_ontologi_config.py -q` → FAIL.
- [ ] **Step 3: Implementera** enligt Interfaces; minuträkning med heltal, formatera `HH:MM`.
- [ ] **Step 4: Kör och se dem passera** — samma kommando → PASS.

---

### Task 2: Vittnesnamn ur dokumenttiteln

**Files:**
- Create: `src/ontologi/titelnamn.py`
- Test: `tests/test_ontologi_titelnamn.py`

**Interfaces:**
- Produces:
  - `titelnamn(titel: str | None, arkiv: str = "palme") -> str | None` — det förhörda huvudvittnets namn ur titeln, annars `None`. För `arkiv == "wpu"` och titel utan mellanslag ersätts `-` med mellanslag före tolkning.
  - `ar_initialer(namn: str) -> bool` — sant om något ord är en till tre versaler (`AA`, `GH`, `DF`) eller en bokstav med valfri punkt (`A`, `R`, `J.`, `J.T.`).
  - `liknar(sidnamn: str, titelnamn: str) -> bool` — samma person trots OCR-fel: normaliserade (`normalize_text`) namn med samma antal ord, och varje ordpar har `difflib.SequenceMatcher(...).ratio() >= 0.8`.
  - `NamnBeslut = tuple[str | None, Literal["titel", "sida", "okänd"], str | None]` (namn, namn_kalla, namn_ocr)
  - `bestam_namn(sidnamn: str | None, talande_ar_forhord: bool, titelnamn_: str | None) -> NamnBeslut`:
    - sidnamnet liknar titelnamnet → `(titelnamn_, "titel", sidnamn)`
    - `talande_ar_forhord` och titelnamn finns → `(titelnamn_, "titel", sidnamn)`
    - sidnamn finns (annan person, eller titel utan namn) → `(sidnamn, "sida", None)`
    - annars → `(None, "okänd", None)`

- [ ] **Step 1: Skriv de fallerande testerna** — en parametriserad tabell `test_titelnamn` med minst dessa (titel → förväntat):

| titel | förväntat |
|---|---|
| `Förhör med Gunnar Lundgren i mars 1986.` | `Gunnar Lundgren` |
| `Alla förhör med Carl-Gustaf Östling` | `Carl-Gustaf Östling` |
| `Förhör med Securitasvakten Annett Kohut 19 mars 1986.` | `Annett Kohut` |
| `Förhör 1986-03-01 Theodoros Athanasiou` | `Theodoros Athanasiou` |
| `Förhör Lennart Unger 2018-03-29` | `Lennart Unger` |
| `Alla förhör med Ulf Lingärde och ev PM som han själv lämnat in.` | `Ulf Lingärde` |
| `Förhör med Bo Tibblin om Alf Enerström mm` | `Bo Tibblin` |
| `Förhör med polismannen vid narkotikaroteln Ove Persson 1989-02-07` | `Ove Persson` |
| `Alla förhör med vittnet Hans Gyllenhammar.` | `Hans Gyllenhammar` |
| `Alla ev förhör med Löjtnant Lars Nilsson` | `Lars Nilsson` |
| `Alla förhör med, brevväxling och telefonsamtal med Eugene De Kock` | `Eugene De Kock` |
| `Alla ev förhör med Åke J. Ek samt dokument som rör hans medlemsskap i vissa föreningar` | `Åke J. Ek` |
| `Förhör med Ingrid Zetterström (annan maskning)` | `Ingrid Zetterström` |
| `Samtliga förhör med Bertil Lantz, biografmaskinist på Grand, Förhör 25 mars 1986` | `Bertil Lantz` |
| `Alla förhör med AA` | `AA` |
| `Tillägg Christer A från 2000` | `Christer A` |
| `Förhör med vapenhandlare` | `None` |
| `Förhör angående biobesök på Grand` | `None` |
| `Buss 43` | `None` |
| `PM daterad 1987-02-09 med titeln -Uppföljning av Stig Engström och Yvonne Nieminen-` | `None` |
| `Förhör-Anna-Hage` (arkiv `wpu`) | `Anna Hage` |
| `Förhör Peter Wikström` (arkiv `wpu`) | `Peter Wikström` |

  Plus `test_initials` (`AA`, `Christer A`, `GH - Christer A`, `J.T.` sanna; `Eugene De Kock`, `Anna Hage` falska), `test_match_requires_similar_full_name` (`Gunnar Lundqren`~`Gunnar Lundgren` sant; `Bo Hage`~`Anna Hage` falskt; `Lundgren`~`Gunnar Lundgren` falskt), och `test_bestam_namn` för alla fyra grenar.
- [ ] **Step 2: Kör och se dem fallera** — `pytest tests/test_ontologi_titelnamn.py -q` → FAIL.
- [ ] **Step 3: Implementera.** Tolkningen: ta bort inledande förhörsfras (`(Alla|Samtliga)? (ev\.?|eventuella)? förhör (troligen)? (och konfrontation)? (med)?,?` respektive `Förhör <datum>` / `Tillägg`), hoppa över inledande gemena rollord och kända titelord (`Löjtnant`, `Securitasvakten`, …: gemen början eller ord som slutar på `-vakten`/`-en`/`-polisen` före ett versalinlett ord är byggarens val, tabellen styr), ta sedan den längsta följden versalinledda ord (tillåt `-`, initialer med punkt och partiklarna `De`, `von`, `af`, `van`) och stoppa vid siffra, `,`, `(`, ` - `, eller orden `om`, `och`, `samt`, `angående`, `gällande`, `i`, `från`. Tom följd → `None`. Titlar utan ordet "förhör"/"tillägg" ger `None`.
- [ ] **Step 4: Kör och se dem passera** → PASS.

---

### Task 3: Schema v2 och strängare tolkning

**Files:**
- Modify: `data/ontologi/schema.json`, `src/ontologi/extraction.py`
- Test: `tests/test_ontologi_extraction.py` (skriv om `obs()`-hjälparen till v2 och de tre tester som låser gamla tidsmodellen)

**Interfaces:**
- Consumes: `titelnamn`, `bestam_namn` (Task 2); `RIKTNINGAR`, `NARHETER` (Task 1).
- Produces:
  - Schema v2 (`schemaversion: 2`): observationens `tid_text`/`tid_fran`/`tid_till` ersätts av `tid: {typ: enum[klockslag, relativ, saknas], text: string|null, klockslag_fran: string|null (HH:MM), klockslag_till: string|null (HH:MM), relation: {riktning: enum[före, efter, under], narhet: enum[strax, en stund, obestämd], ankare: string|null} | null}`; `vittne` får `talande_ar_forhord: boolean`. Allt annat oförändrat.
  - `build_prompt(page_text: str, cfg: OntologiConfig, *, titel: str | None = None) -> str` — händelser som `- {id}: {namn} — {beskrivning}` (inga tider); före sidtexten raden `Dokumentets titel: {titel}` när titel finns.
  - `parse_response(raw: str, page_text: str, cfg: OntologiConfig, *, titel: str | None = None, arkiv: str = "palme") -> ParsedPage`. Observationsdictens nya form (ersätter `tid_text/tid_fran/tid_till`):
    ```
    tid_typ: "klockslag" | "relativ" | "saknas"
    tid_text: str | None
    tid_fran, tid_till: "HH:MM" | None        # bara klockslag
    relation: {riktning, narhet, ankare} | None  # bara relativ; ankare får vara None
    vittne: {namn, maskad, kategori, roll, namn_kalla, namn_ocr}
    ```
  - Nya varningsprefix: `tid saknas på sidan`, `klockslag utan siffror`, `okänt ankare`, `plats saknas på sidan`, `signalement saknas på sidan`, `osäkerhet saknas på sidan`, `talande utan titelnamn`.
  - `SYSTEM_PROMPT` får reglerna: tidsangivelse ordagrant i `tid.text`; klockslag bara när det står med siffror; relativ tid som riktning/närhet/ankare utan att räkna fram klockslag; `talande_ar_forhord` bara när sidan är förhörspersonens egen berättelse; `handelse_id` bara när utdraget självt beskriver händelsen, annars null; "Är du osäker: lämna fältet tomt. Fyll aldrig i det som inte står."

**Regler i `parse_response` (exakt):**
- `tid.text` som inte står på sidan → `tid_typ = "saknas"`, alla tidsfält `None`, varning `tid saknas på sidan: …`.
- `klockslag`: godtas bara om `tid.text` innehåller siffror (`\d`) och klockslagen är giltiga HH:MM med fran ≤ till (en saknad sida fylls med den andra); annars → `saknas` + `klockslag utan siffror: …` respektive befintliga `ogiltig tid`/`omvänd tid`.
- `relativ`: `riktning`/`narhet` måste finnas i listorna (annars `saknas`); `ankare` som inte är ett händelse-id → `ankare = None` + `okänt ankare: …` (tiden förblir `relativ`, utan härledning).
- Vittne: befintliga kontroller för maskering/platshållare gäller först. Sidnamnet kontrolleras mot sidan som i dag; därefter `bestam_namn(sidnamn, talande_ar_forhord, titelnamn(titel, arkiv))`. `talande_ar_forhord` utan titelnamn och utan sidnamn → varning `talande utan titelnamn: …`.
- `plats`, varje signalements `varde_text` och `osakerhet` måste stå på sidan; annars tas de bort (plats → `None`-plats, signalementet utelämnas, osäkerhet → `None`) med respektive varning.

- [ ] **Step 1: Skriv de fallerande testerna** — `test_schema_v2_has_tid_object`, `test_prompt_has_no_event_times_and_has_title`, `test_clock_requires_digits_in_text` ("kvart över elva" → `saknas`), `test_clock_accepted_with_digits` ("vid 23.20-tiden", 23:20 → `klockslag`), `test_relative_time_kept_without_clock`, `test_unknown_anchor_keeps_relative_without_anchor`, `test_time_text_must_be_on_page`, `test_name_from_title_when_ocr_similar` (sida "Lundqren", titel "Förhör med Gunnar Lundgren" → `Gunnar Lundgren`, `namn_kalla == "titel"`, `namn_ocr == "Gunnar Lundqren"`), `test_other_person_keeps_page_name`, `test_speaker_is_interviewee`, `test_place_signalement_uncertainty_must_be_on_page`, `test_masked_witness_never_gets_title_name`. Uppdatera `test_schema_enums_match_code` och `test_prompt_contains_the_response_schema`.
- [ ] **Step 2: Kör och se dem fallera** — `pytest tests/test_ontologi_extraction.py -q` → FAIL.
- [ ] **Step 3: Implementera** enligt ovan; `_tider` ersätts av `_tid(raw, sida_norm, cfg, varn) -> dict`.
- [ ] **Step 4: Kör och se dem passera** → PASS (andra testfiler som använder gamla fält rättas i Task 5–7).

---

### Task 4: Händelsefingeravtryck och extraktionskörning

**Files:**
- Modify: `src/db/_schema.py` (migration 18), `src/db/pipeline.py`, `src/db/__init__.py`, `src/ontologi/config.py`, `src/ontologi/selection.py`, `src/ontologi/run.py`
- Test: `tests/test_db_ontology_extractions.py`, `tests/test_db_ontology_failures.py`, `tests/test_ontologi_selection.py`, `tests/test_ontologi_run.py`

**Interfaces:**
- Consumes: `build_prompt`/`parse_response` med `titel`/`arkiv` (Task 3).
- Produces:
  - Migration 18: kolumnen `handelser_fp TEXT` på `ontology_extractions` och `ontology_failures` (även i `SCHEMA_SQL` för färska databaser). `upsert_ontology_extraction` och `record_ontology_failure(…, handelser_fp: str | None = None)` skriver den; `list_*` returnerar den; `record_ontology_failure` räknar om från 1 även när `handelser_fp` ändrats.
  - `handelser_fingeravtryck(cfg: OntologiConfig) -> str` i `config.py` — sha256-hex av `json.dumps([[h.id, h.namn, h.beskrivning] for h in cfg.handelser], ensure_ascii=False)` (ordning som i filen; tider och belägg ingår inte).
  - `select_pages(..., handelser_fp: str, ...)`: "oförändrad" kräver nu samma `text_hash`, `schemaversion` **och** `handelser_fp`; granskade sidor väljs inte om vid ändrat fingeravtryck utan `force` (samma regel som schemaversion); `upprepade_fel` kräver samma tre.
  - `run._extract(..., titlar: Mapping[str, tuple[str, str]])` (stam → (titel, arkiv)) byggd i `_select` ur `list_document_meta`; `en_sida` skickar `titel`/`arkiv` till `build_prompt` och `parse_response` och sparar `handelser_fp`.
  - `inaktuella_vid_byte(conn, nytt_fp: str) -> int` i `src/db/pipeline.py` — antal rader i `ontology_extractions` vars `handelser_fp` skiljer sig (NULL räknas som skild). Används i Task 9.

- [ ] **Step 1: Skriv de fallerande testerna** — `test_migration_18_adds_fingerprint_columns`, `test_upsert_and_list_keep_fingerprint`, `test_failure_resets_on_fingerprint_change`, `test_fingerprint_ignores_times_and_belagg` (config), `test_changed_fingerprint_reselects_unreviewed_only` (selection), `test_run_sends_title_and_stores_fingerprint` (run: `_Spy` ser `Dokumentets titel:` i prompten; raden har `handelser_fp`), `test_inaktuella_vid_byte_counts`.
- [ ] **Step 2: Kör och se dem fallera** → FAIL.
- [ ] **Step 3: Implementera**; uppdatera `admin_ui.OPERATION_HELP["extract-mordnatten"]`s `force`-punkt: "… även sidor som redan granskats väljs om när händelselistans namn/beskrivningar eller schemat ändrats" (ingen manuell schemaversionshöjning nämns för händelser).
- [ ] **Step 4: Kör och se dem passera** — `pytest tests/test_db_ontology_*.py tests/test_ontologi_selection.py tests/test_ontologi_run.py tests/test_admin_ui.py -q` → PASS.

---

### Task 5: Inläsning i grafen

**Files:**
- Modify: `src/ontologi/load_graph.py` (`_rader`, `_OBSERVATION_CYPHER`, `_VITTNE_CYPHER`, `_SAMMA_PERSON_CYPHER`, docstring)
- Test: `tests/test_ontologi_load_graph.py` (`_obs`-hjälparen till v2)

**Interfaces:**
- Consumes: observationsdictens v2-form (Task 3); `ar_initialer` (Task 2).
- Produces:
  - `Observation` får `tid_typ`, `tid_text`, `tid_fran`, `tid_till`, `relation_riktning`, `relation_narhet`, `relation_ankare` (inga härledda tider).
  - `Vittne` får `namn_kalla` och `namn_ocr`; id oförändrat `f"{stem}#{normalize_text(namn)}"` med det **beslutade** namnet.
  - `SAMMA_PERSON`-förslag skapas bara mellan `Vittne` i olika dokument med `namn_kalla = 'titel'`, identiskt `namn_norm` och `v.initialer = false` (egenskap `initialer` sätts vid skrivning med `ar_initialer`). Kantens egenskap `skal: 'titelnamn'`.

- [ ] **Step 1: Skriv de fallerande testerna** — `test_observation_rows_carry_time_model`, `test_vittne_rows_carry_name_source`, `test_samma_person_only_for_title_names` (fakesession: queryn filtrerar på `namn_kalla` och `initialer`), samt `@pytest.mark.neo4j` `test_samma_person_roundtrip_titelnamn` (två dokument "Anna Hage" via titel → en kant; "AA" i två dokument → ingen; sidnamn i två dokument → ingen).
- [ ] **Step 2: Kör och se dem fallera** → FAIL.
- [ ] **Step 3: Implementera.**
- [ ] **Step 4: Kör och se dem passera** — `pytest tests/test_ontologi_load_graph.py -q` (och `-m neo4j` med `NEO4J_TEST_URI` mot testcontainern på 17687) → PASS.

---

### Task 6: Läsvägen — frågor, verktyg, vyer, promptar

**Files:**
- Modify: `src/ontologi/queries.py`, `src/ontologi/tool_text.py`, `src/ontologi/graph_tools.py`, `src/ontologi/view.py`, `src/graph/viz.py`, `src/pages/7_Mordnatten.py` (bara tidsetiketter och tidslinjens rader), `src/prompts.py`, `src/admin_ui.py` (`PROMPT_WRITING_HELP`), `src/rag/mcp_server.py` och `src/Utredning.py` (bara verktygsbeskrivningarnas text)
- Test: `tests/test_ontologi_queries.py`, `tests/test_ontologi_tool_text.py`, `tests/test_ontologi_graph_tools.py`, `tests/test_ontologi_view.py`, `tests/test_mordnatten_page.py`, `tests/test_prompts.py`, `tests/test_mcp_server.py`

**Interfaces:**
- Consumes: `effektiv_tid`, `harled` (Task 1); grafens nya egenskaper (Task 5).
- Produces:
  - `fetch_observations` returnerar dessutom `tid_typ`, `relation` (`{riktning, narhet, ankare}` eller `None`) och `vittne.namn_kalla`/`vittne.namn_ocr`.
  - `with_effective_times(rows: list[dict], cfg: OntologiConfig) -> list[dict]` i `queries.py` — lägger till `tid_eff_fran`, `tid_eff_till`, `tid_harledd: bool`, `harledning: HarleddTid | None` utan att ändra övriga fält.
  - `timeline(rows)` sorterar på effektiv tid (kräver `with_effective_times`), utelämnar rader utan effektiv tid; `find_contradictions` jämför tider **bara** när båda raderna har `tid_typ == "klockslag"`.
  - `tool_text._observation`: härledd tid skrivs `tid: 23:12–23:22 (härledd: efter Filmen på Grand slutar, strax)`; vittne med `namn_kalla == "sida"` får ` (namn ur OCR-text, ej bekräftat av titeln)`.
  - `graph_tools.tool_timeline` filtrerar tidsfönster på effektiv tid.
  - `view.timeline_frame`/`time_window_rows` och sidans tidsetiketter använder effektiv tid och märker härledd (`" (härledd)"`); rader utan effektiv tid kraschar inte.
  - Promptarnas och verktygsbeskrivningarnas text: härledda tider märks som härledda, namnets källa anges, motsägelser gäller bara uttalade klockslag. Verktygsnamn och parametrar oförändrade.

- [ ] **Step 1: Skriv de fallerande testerna** — `test_fetch_returns_time_model`, `test_with_effective_times_derives`, `test_timeline_marks_derived`, `test_contradictions_only_explicit_clock`, `test_tool_text_marks_derived_and_name_source`, `test_tool_timeline_window_uses_effective_time`, `test_old_views_handle_relative_rows` (`view` + `tests/test_mordnatten_page.py` med en relativ rad), `test_prompt_mentions_derived_times` (prompts).
- [ ] **Step 2: Kör och se dem fallera** → FAIL.
- [ ] **Step 3: Implementera.**
- [ ] **Step 4: Kör och se dem passera** — testfilerna ovan → PASS.

---

### Task 7: Rättning och säkerhetskopia av den nya tidsmodellen

**Files:**
- Modify: `src/ontologi/review.py` (`correct_observation`, `_original`), `src/ontologi/backup.py`, `src/pages/7_Mordnatten.py` (formuläret "Rätta tid, händelse eller plats")
- Test: `tests/test_ontologi_review.py`, `tests/test_ontologi_backup.py`, `tests/test_mordnatten_page.py`

**Interfaces:**
- Produces:
  - `correct_observation(session, observation_id, *, tid_typ: str, tid_fran: str | None, tid_till: str | None, relation: dict | None, handelse_id: str | None, kartplats_id: str | None) -> None` — validerar typ (`klockslag` kräver HH:MM, fran ≤ till; `relativ` kräver riktning/närhet ur listorna och ankare som finns eller `None`; `saknas` nollar allt); `_original` sparar dessutom `original_tid_typ` och `original_relation_*` första gången.
  - Formuläret i sidan: tidstyp (radio), klockslag eller riktning/närhet/ankare beroende på typ; under fälten caption `rättad från: {ursprung} (LLM)` när original finns.
  - `backup.py`: `_OBS_FIELDS` utökas med `tid_typ`, `relation_riktning`, `relation_narhet`, `relation_ankare`; validering accepterar dem; exportens `version` blir 2 och en kopia med version 1 avvisas med ett begripligt fel.

- [ ] **Step 1: Skriv de fallerande testerna** — `test_correct_to_relative_keeps_original` (neo4j), `test_correct_validation_rejects_bad_relation` (neo4j), `test_backup_v2_roundtrip_time_model`, `test_backup_rejects_v1`, `test_correction_form_offers_time_types` (AppTest).
- [ ] **Step 2: Kör och se dem fallera** → FAIL.
- [ ] **Step 3: Implementera.**
- [ ] **Step 4: Kör och se dem passera** → PASS.

---

### Task 8: Operationen `reset-mordnatten`

**Files:**
- Modify: `src/db/pipeline.py`, `src/db/__init__.py`, `src/ontologi/load_graph.py` (nollställningens Cypher), `src/operations/registry.py`, `src/operations/adapters.py`, `src/admin_ui.py` (`OPERATION_HELP`, ev. `FORM_LAYOUT`)
- Create: `src/ontologi/reset.py`, `scripts/reset_mordnatten.py`, `reset_mordnatten.sh`
- Test: `tests/test_ontologi_reset.py`, `tests/test_db_ontology_extractions.py`, `tests/test_scripts.py`/`tests/test_operation_registry.py`/`tests/test_admin_ui.py` (befintliga mängdtester ska passera)

**Interfaces:**
- Produces:
  - `clear_ontology_extractions(conn) -> tuple[int, int]` (borttagna extraktioner, borttagna fel) i `src/db/`.
  - `reset_ontology_graph(session) -> dict[str, int]` i `load_graph.py` — `DETACH DELETE` av noder med etiketterna `Observation`, `Vittne`, `MaskadUppgift`, `ObserveradPerson`, `Egenskap` (antal per etikett); rör inga andra etiketter. `Händelse`-noder med `borttagen = true` och utan `AVSER` efteråt tas också bort.
  - `run_reset_mordnatten(*, uri: str, user: str, context=None, deps=None) -> int` i `ontologi/reset.py` — tömmer state.db-tabellerna, sedan grafen (Neo4j nere → state.db töms ändå, varning, exitkod 0, och nästa `extract-mordnatten` med en tom graf behandlas som förut), loggar antal per tabell/etikett.
  - Registerpost `reset-mordnatten` (label "Nollställ mordnattens extraktion", grupp "Extraktion och graf", parametrar `uri`, `user` som i `extract-mordnatten`, `mutating=True`, `admin_visible=True`, `confirmation="Tar bort alla extraherade observationer, vittnen och granskningsbeslut för mordnatten i state.db och grafen. Händelser, belägg, dokument och kunskapsgrafen påverkas inte. Det går inte att ångra — kör neo4j-backup först om du vill spara granskningen."`).

- [ ] **Step 1: Skriv de fallerande testerna** — `test_clear_ontology_extractions`, `test_reset_graph_only_touches_ontology_labels` (fakesession: querierna nämner bara de fem etiketterna; neo4j-variant: `Sida`, `Händelse`, `Kartplats`, `Nyckelperson` och en `NÄMNER`-kant finns kvar), `test_reset_continues_without_graph`, `test_reset_logs_counts`.
- [ ] **Step 2: Kör och se dem fallera** → FAIL.
- [ ] **Step 3: Implementera** inkl. `scripts/reset_mordnatten.py` (`from _bootstrap import run; raise SystemExit(run("reset-mordnatten"))`) och `reset_mordnatten.sh` (samma form som `extract_mordnatten.sh`, körbar).
- [ ] **Step 4: Kör och se dem passera** — `pytest tests/test_ontologi_reset.py tests/test_scripts.py tests/test_operation_registry.py tests/test_admin_ui.py tests/test_sql_boundary.py tests/test_db_package.py -q` → PASS.

---

### Task 9: Förvarning i vyn Händelser

**Files:**
- Modify: `src/ontologi/handelser_ui.py`
- Test: `tests/test_mordnatten_handelser_ui.py`

**Interfaces:**
- Consumes: `handelser_fingeravtryck` (Task 4), `db.inaktuella_vid_byte` (Task 4).
- Produces: när ett formulär (rätta, ny händelse, ta bort) skulle ändra fingeravtrycket visas före sparknappen `st.warning("Ändringen gör {n} extraherade sidor inaktuella — de extraheras om vid nästa körning (granskade sidor bara med --force).")`; n räknas med det fingeravtryck formulärets nuvarande värden ger. Tidsändringar visar ingen varning.

- [ ] **Step 1: Skriv de fallerande testerna** — `test_rename_warns_about_stale_pages` (state.db i `tmp_path` med två extraktionsrader), `test_time_change_does_not_warn`.
- [ ] **Step 2: Kör och se dem fallera** → FAIL.
- [ ] **Step 3: Implementera** (state.db öppnas och stängs i anropet via `db.connect()`; saknad databas → ingen varning).
- [ ] **Step 4: Kör och se dem passera** → PASS.

---

### Task 10: Dokumentation, slutkontroll och pilotinstruktion

**Files:**
- Modify: `AGENTS.md` (Mordnattens ontologi: schema v2, titelnamn, tidsmodell och härledning, fingeravtryck, `reset-mordnatten`; ta bort det som inte längre gäller om manuell schemaversionshöjning för händelser), `docs/teknisk-referens.md`, `docs/kom-igang.md` (kommandot `reset-mordnatten` och pilotkörningen), `README.md` om något där blivit fel.

- [ ] **Step 1: Uppdatera dokumenten.** Pilotinstruktionen (ägaren kör den, eftersom den kostar pengar): `./reset_mordnatten.sh`, sedan `./extract_mordnatten.sh --dry-run --max-pages 30 --profile "<profil>"`, granska urvalet, kör utan `--dry-run`, granska i Mordnatten-sidan innan hela urvalet körs.
- [ ] **Step 2: Slutkontroll** — `PYTHONPATH=$PWD/src …/pytest -q`, `ruff check .`, `mypy --explicit-package-bases src` → alla gröna; neo4j-märkta tester mot testcontainern på port 17687 (starta och stoppa den enligt `docs/teknisk-referens.md`).
