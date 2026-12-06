# Maskinkontroll och guidad granskning i Mordnatten – implementationsplan

> **För agenter:** OBLIGATORISK DELSKILL: använd superpowers:subagent-driven-development (rekommenderas) eller superpowers:executing-plans för att genomföra planen uppgift för uppgift. Stegen använder kryssrutor (`- [ ]`).

**Mål:** Regler och en andra LLM-modell kontrollerar Mordnattens ogranskade observationer och sätter statusen `maskinkontrollerad`. En guidad vy, *Granskning*, med stegen ① Förbered, ② Granska och ③ Kontrollera kvalitet ersätter Granskningskö och Stickprov.

**Arkitektur:** Kontrollerna körs i en ny operation, `verify-mordnatten`, byggd som `extract-mordnatten`: profilen löses först, anropen går parallellt via `asyncio` med `Deps`-injektion och varje resultat sparas i state.db direkt. Maskinens beslut lagras i `ontology_verifications` (migrering 18) och projiceras till grafen bara när observationen fortfarande är `ogranskad`. Statusmängderna samlas i `ontologi/status.py`. UI:t byggs i nya moduler under `src/ontologi/`, och `7_Mordnatten.py` anropar dem.

**Teknik:** Python 3.11+, Streamlit, Neo4j (Cypher via `session.execute_write`/`execute_read`), SQLite (`src/db/`), pytest (+ `@pytest.mark.neo4j`), Streamlit AppTest.

**Spec:** `docs/superpowers/specs/2026-12-04-mordnatten-maskinkontroll-design.md`

## Globala krav

- Kommentarer, docstrings och UI-texter skrivs på svenska.
- **Ingen `git commit`/`git push`** (AGENTS.md). Varje uppgift avslutas med grön testkörning och `git diff --stat` för granskning. Användaren kör `/cap` själv.
- All SQLite-SQL ligger i `src/db/`, och nya funktioner re-exporteras i `src/db/__init__.py` (`tests/test_sql_boundary.py`).
- En ny toppnivåmodul i `src/` läggs i `py-modules` i `pyproject.toml`. Nya moduler under `src/ontologi/` behöver inte det.
- En ny operation kräver tre saker i samma ändring: posten i registret, `scripts/X.py` och `./X.sh` (`tests/test_scripts.py`). Varje synligt fält ska ha en hjälppunkt i `OPERATION_HELP`.
- Statusvärden: `ogranskad`, `maskinkontrollerad`, `godkänd`, `rättad`, `avvisad`, `inaktuell`. `maskinkontrollerad` är aktiv men aldrig mänskligt granskad.
- Spärr: `--max-error-rate` har standard `0.05` och `--min-judged` standard `20`. Felandelen räknas per (`model`, `verify_version`).
- `--jobs` har standard `_LLM_JOBS` (4).
- Loggning sker via `ctx.log(..., level=…)` med skäl och kontext, `errors_log.log_error` för fel per post och `web_log.get_logger` i Streamlit-moduler. Hemligheter och hela sidtexter loggas aldrig.
- Ett avklippt eller ogiltigt LLM-svar sparas aldrig som kontroll, och sökningen faller aldrig tyst tillbaka på något annat.
- Människans beslut skrivs aldrig över av maskinen.

## Granskningsfokus

1. **En människa fattar beslut medan kontrollen körs.** Projektionen får inte skriva över `godkänd`/`rättad`/`avvisad`. Testas i uppgift 6: `test_projection_never_overwrites_human_decision`.
2. **Extraktionen görs om efter maskinkontroll.** Den nya extraktionen ska ta bort de maskinkontrollerade observationerna (inte göra dem `inaktuell`), och sidan ska kunna väljas igen. Testas i uppgift 1: `test_reextraction_removes_machine_checked`.
3. **Modellnamnet har prefix eller stora bokstäver** (`DeepSeek/deepseek-chat` mot `deepseek-chat`). Kontrollen ska vägra som "samma modell". Testas i uppgift 4: `test_same_model_normalizes_prefix_and_case`.
4. **Modellen citerar text som inte står på sidan, eller föreslår ett id som inte finns.** Fältet blir `kan_inte_avgöra`, och förslaget förkastas. Testas i uppgift 4: `test_fabricated_quote_is_undecidable`, `test_unknown_id_suggestion_dropped`.
5. **Spärren slår till mitt i en körning eller före den.** Inga nya `maskinkontrollerad` sätts för kombinationen, raderna sparas som `till_granskning`, och redan satta poster rörs inte. Testas i uppgift 5: `test_blocked_combination_records_but_does_not_set`.

## Filstruktur

| Fil | Ansvar |
|---|---|
| `src/ontologi/status.py` (ny) | Statusmängderna |
| `src/db/_schema.py`, `src/db/pipeline.py` eller ny `src/db/verifications.py`, `src/db/__init__.py` | Migrering 18 och CRUD |
| `src/ontologi/verify_rules.py` (ny) | Deterministiska regler, rena funktioner |
| `data/ontologi/kontroll.json` (ny) | Prompt, svarsschema och `verify_version` |
| `src/ontologi/verify_llm.py` (ny) | Prompt, tolkning och validering av den andra modellens svar, modellnormalisering |
| `src/ontologi/verify_quality.py` (ny) | Felandel och spärr |
| `src/ontologi/verify_graph.py` (ny) | Projektion och återkallning i Neo4j |
| `src/ontologi/verify_run.py` (ny) | Körningen `run_verify_mordnatten` |
| `src/operations/registry.py`, `adapters.py`, `src/admin_ui.py`, `scripts/verify_mordnatten.py`, `verify_mordnatten.sh` | Operationen |
| `src/ontologi/review_queue.py` | Skälen `maskinförslag` och `motsägelse` för maskinkontrollerade |
| `src/ontologi/review_flow.py` (ny) | Ren logik för statusrad, nästa steg och köns ordning |
| `src/ontologi/review_flow_ui.py` (ny) | Vyn Granskning (steg ①–③) |
| `src/ontologi/review_sample.py`, `review_sample_ui.py` | Stratum `maskinkontrollerad` och persistens |
| `src/pages/7_Mordnatten.py` | Vyerna Översikt, Granskning och Identiteter |
| Nedströms: `queries.py`, `view.py`, `graph_tools.py`, `graph/viz.py`, `tool_text.py`, `backup.py`, `run.py`, `load_graph.py`, `rag/mcp_server.py`, `Utredning.py`, `prompts.py`, `admin_ui.py` | Statusen genom hela kedjan |

**Avvikelse från specen, mitt val:** urvalsfilen ligger i dag bara i `st.session_state`, men spärren behöver veta varaktigt vilka maskinkontrollerade observationer som har dragits i ett stickprov. Därför sparar migrering 18 också tabellen `ontology_verification_samples`. Specens krav på att urvalsfilens format utökas med id:n gäller ändå.

---

### Task 1: Statusmodul och omextraktionsregel

**Filer:**
- Skapa: `src/ontologi/status.py`
- Ändra: `src/ontologi/review.py:19`, `view.py:11`, `queries.py:10,14-15`, `review_queue.py:6`, `review_sample_ui.py:18`, `backup.py:23` (+ validering `:115-117`), `graph_tools.py:191`, `src/graph/viz.py:204,213`, `run.py:59-61` (`_GRANSKADE_CYPHER`), `load_graph.py:98,115`
- Test: `tests/test_ontologi_status.py` (ny), `tests/test_ontologi_load_graph.py`, `tests/test_ontologi_run.py`, `tests/test_ontologi_backup.py`, `tests/test_ontologi_queries.py`

**Gränssnitt:**
- Levererar: `status.OGRANSKAD = "ogranskad"`, `MASKINKONTROLLERAD = "maskinkontrollerad"`, `GODKAND`, `RATTAD`, `AVVISAD`, `INAKTUELL`; `AKTIVA: frozenset = {ogranskad, maskinkontrollerad, godkänd, rättad}`; `MANSKLIGT_GRANSKADE = {godkänd, rättad, avvisad}`; `MANSKLIGT_GODKANDA = {godkänd, rättad}` (det `bara_granskade` filtrerar på); `OMEXTRAHERBARA = {ogranskad, maskinkontrollerad}` (statusar som en ny extraktion får ta bort).

- [ ] **Steg 1: Skriv testerna som ska misslyckas**
  - `test_no_status_literals_outside_status_module`: söker igenom `src/**/*.py` utom `status.py` efter strängliteralerna `'ogranskad'`/`"ogranskad"`, `maskinkontrollerad`, `godkänd`, `rättad` och `inaktuell` i jämförelser och mängder. Tillåtna är UI-etiketter i en vitlista, och `review.py`-anropen går via konstanterna. Förväntat: inga träffar.
  - `test_reextraction_removes_machine_checked` (neo4j): skriv en sida, sätt en observation till `maskinkontrollerad`, skriv samma sida med ny hash. Den gamla observationen finns inte kvar och är inte `inaktuell`.
  - `test_page_with_only_machine_checked_is_not_reviewed` (run, `_FakeDriver`): `_GRANSKADE_CYPHER` får statuslistan som parameter, och en sida med bara `maskinkontrollerad` hamnar inte i den granskade mängden.
  - `test_backup_skips_machine_checked`: exporten saknar `maskinkontrollerad`, och valideringen av en export utan fel kastar inte.
  - `test_bara_granskade_excludes_machine_checked` (neo4j, queries): `fetch_observations(bara_granskade=True)` returnerar inte en maskinkontrollerad observation, men utan flaggan returneras den.
- [ ] **Steg 2: Kör testerna.** `.venv/bin/pytest tests/test_ontologi_status.py tests/test_ontologi_run.py -q`. Förväntat: FAIL.
- [ ] **Steg 3: Implementera.** Skapa `status.py`. Byt alla hårdkodade mängder och Cypher-listor mot konstanter eller `$parametrar`. I `load_graph` blir villkoret `o.status IN $omextraherbara` för borttagning och `NOT o.status IN $omextraherbara` för inaktuell.
- [ ] **Steg 4: Kör testerna.** `.venv/bin/python scripts/test.py`. Förväntat: allt grönt. Kör också Neo4j-testerna mot testcontainern på port 17687.
- [ ] **Steg 5: Kontrollpunkt.** `git diff --stat` (ingen commit).

### Task 2: Migrering 18 och db-funktioner

**Filer:**
- Ändra: `src/db/_schema.py` (`SCHEMA_VERSION = 18`, `_migration_018_ontology_verifications`, post i `MIGRATIONS`), ny `src/db/verifications.py` (eller i `pipeline.py` enligt mönstret), `src/db/__init__.py`
- Test: `tests/test_db_ontology_verifications.py` (ny)

**Gränssnitt (levererar):**
- Tabellen `ontology_verifications` med kolumnerna i specen plus `revoked_at TEXT NULL`. Primärnyckeln är (`observation_id`, `verify_version`).
- Tabellen `ontology_verification_failures(observation_id, verify_version, model, reason, attempts, last_at)` med primärnyckeln (`observation_id`, `verify_version`).
- Tabellen `ontology_verification_samples(observation_id, seed, model, verify_version, drawn_at)` med primärnyckeln (`observation_id`, `seed`).
- `upsert_ontology_verification(conn, row: Mapping[str, Any]) -> None`
- `list_ontology_verifications(conn, *, include_revoked: bool = False) -> list[dict]`
- `verified_observation_ids(conn, verify_version: int) -> set[str]`
- `record_verification_failure(conn, observation_id: str, verify_version: int, model: str, reason: str) -> int` (returnerar antal försök)
- `clear_verification_failure(conn, observation_id: str, verify_version: int) -> None`
- `list_verification_failures(conn) -> dict[tuple[str, int], dict]`
- `revoke_verifications(conn, model: str, verify_version: int) -> list[str]` (sätter `revoked_at` och returnerar de berörda id:na)
- `record_sample_draws(conn, rows: list[Mapping[str, Any]]) -> None`
- `list_sample_draws(conn) -> list[dict]`

- [ ] **Steg 1: Skriv testerna som ska misslyckas**
  - `test_migration_18_creates_tables`: på en databas i version 17 ger `init_schema` `user_version == 18` och alla tre tabellerna.
  - `test_upsert_and_list_roundtrip`: en sparad rad läses tillbaka. `verdict_json`/`rules_json` lagras som text och läses som dict.
  - `test_failure_counter_increments`: två anrop ger 1 och sedan 2.
  - `test_revoke_marks_and_hides`: efter `revoke_verifications("m", 1)` ger `list_ontology_verifications()` inte raden, men med `include_revoked=True` gör den det.
- [ ] **Steg 2: Kör testerna.** `.venv/bin/pytest tests/test_db_ontology_verifications.py -q`. Förväntat: FAIL.
- [ ] **Steg 3: Implementera** migreringen enligt mönstret för `_migration_017_…` och funktionerna med `conn`-parameter.
- [ ] **Steg 4: Kör testerna.** `.venv/bin/pytest tests/test_db_ontology_verifications.py tests/test_sql_boundary.py tests/test_db_*.py -q`. Förväntat: PASS.
- [ ] **Steg 5: Kontrollpunkt.** `git diff --stat`.

### Task 3: Regler

**Filer:** skapa `src/ontologi/verify_rules.py`; test `tests/test_ontologi_verify_rules.py`

**Gränssnitt:**
- Tar emot: en observationsrad från `queries.fetch_observations` (nycklarna `id, utdrag, tid_fran, tid_till, osakerhet, plats{id,namn}, vittne{typ,roll}`), sidtexten (str), motsägelser från `queries.find_contradictions` och platsregistret `cfg.platser`.
- Levererar: `@dataclass(frozen=True) class RuleResult: regel: str; ok: bool; skal: str`, `check_rules(row: dict, page_text: str, contradictions: list[dict], platser: list[dict]) -> list[RuleResult]` och `rules_pass(results: list[RuleResult]) -> bool`. Regelnamnen är `utdrag`, `motsagelse`, `osakerhet`, `tid`, `plats` och `maskad_roll`.

- [ ] **Steg 1: Skriv testerna som ska misslyckas**
  - `test_utdrag_must_be_on_page`: ett utdrag som saknas på sidan ger `ok=False`. Med andra blanksteg och radbrytningar ger det `ok=True` (samma normalisering som `parse_response`).
  - `test_contradiction_fails`: ett id som `a` eller `b` i en motsägelse ger `motsagelse` `ok=False`.
  - `test_uncertainty_fails`: `osakerhet="tid ungefärlig"` ger `ok=False`.
  - `test_time_forms`: med `tid_fran="23:21"` klarar utdragen `"kl. 23.21"`, `"23:21"`, `"kl 2321"` och `"23.21.30"` regeln, men inte `"kvart över elva"`. Utan tid går regeln igenom.
  - `test_place_name_or_alias_in_excerpt`: platsen Sveavägen med aliaset `Sveav.` klarar regeln när utdraget innehåller `Sveav.`, men inte när inget av namnen förekommer.
  - `test_masked_role_not_on_page_fails`.
- [ ] **Steg 2: Kör testerna.** Förväntat: FAIL.
- [ ] **Steg 3: Implementera.** Normaliseringen av klockslag är byggarens val, men den ska klara formerna ovan. Utdragsjämförelsen återanvänder normaliseringen ur `ontologi/extraction` (hjälparen som `parse_response` använder) och kopierar den inte.
- [ ] **Steg 4: Kör testerna.** Förväntat: PASS.
- [ ] **Steg 5: Kontrollpunkt.**

### Task 4: Den andra modellen (prompt, tolkning, modellnormalisering)

**Filer:** skapa `data/ontologi/kontroll.json` och `src/ontologi/verify_llm.py`; ändra `src/ontologi/config.py` (läs `kontroll.json` till `OntologiConfig.kontroll: dict` och `verify_version: int`); test `tests/test_ontologi_verify_llm.py`

**Gränssnitt:**
- `kontroll.json`: `{"verify_version": 1, "system": "...", "instruktion": "...", "schema": {...}}`. Svarsschemat är `{"falt": {"<fält>": {"utfall": "stämmer"|"stämmer_inte"|"kan_inte_avgöra", "motivering": str, "citat": str, "forslag": str|null}}}`, och fälten är `tid`, `handelse`, `plats`, `observerade` och `signalement`.
- `normalize_model(model: str) -> str` tar bort allt till och med sista `/` och gör om till gemener.
- `same_model(a: str, b: str) -> bool`
- `build_prompt(row: dict, page_text: str, cfg: OntologiConfig) -> str`: tar med händelselistan (`id`, `namn`) och platsregistret (`id`, `namn`) och skickar schemat ordagrant.
- `@dataclass(frozen=True) class Verdict: falt: dict[str, dict]; alla_stammer: bool; forslag: dict[str, str]`
- `parse_verdict(text: str, page_text: str, cfg: OntologiConfig) -> Verdict`: kastar `LlmPageError` för ogiltig JSON eller fel schema.

- [ ] **Steg 1: Skriv testerna som ska misslyckas**
  - `test_same_model_normalizes_prefix_and_case`: `same_model("DeepSeek/deepseek-chat", "deepseek-chat")` är sant, och `same_model("deepseek-chat", "deepseek-reasoner")` är falskt.
  - `test_all_fields_agree`: ett svar där alla fem fält är `stämmer` (med citat som står på sidan) ger `alla_stammer is True`.
  - `test_fabricated_quote_is_undecidable`: ett citat som inte står på sidan gör fältet till `kan_inte_avgöra`, så `alla_stammer` blir falskt.
  - `test_unknown_id_suggestion_dropped`: med `handelse` `stämmer_inte` och `forslag="okänt-id"` saknas `"handelse"` i `forslag`. Ett giltigt id finns kvar. Förslag för tid är ett klockslag som `HH:MM`.
  - `test_invalid_json_raises_page_error`.
  - `test_prompt_contains_schema_and_catalogs`: prompten innehåller `json.dumps(schema)`, varje händelse-id och varje plats-id.
- [ ] **Steg 2: Kör testerna.** Förväntat: FAIL.
- [ ] **Steg 3: Implementera.** Promptens text är byggarens val, men den ska säga att modellen bara bedömer mot sidan, aldrig gissar vad som står bakom `[MASKAD]` och citerar ordagrant.
- [ ] **Steg 4: Kör testerna.** Förväntat: PASS. Kör även `tests/test_ontologi_config.py`.
- [ ] **Steg 5: Kontrollpunkt.**

### Task 5: Felandel, spärr och körningen

**Ordning:** utför uppgift 6 före den här. Uppgiften behöver `verify_graph.project`/`revert`.

**Filer:** skapa `src/ontologi/verify_quality.py` och `src/ontologi/verify_run.py`; test `tests/test_ontologi_verify_quality.py` och `tests/test_ontologi_verify_run.py`

**Gränssnitt:**
- `verify_quality.error_rates(draws: list[dict], statuses: dict[str, str]) -> dict[tuple[str, int], dict]` ger per (model, verify_version) `{"bedomda": int, "fel": int, "andel": float}`. Bedömd betyder status i `MANSKLIGT_GRANSKADE`, och `rättad`/`avvisad` räknas som fel.
- `verify_quality.blocked(rates: dict, *, max_error_rate: float = 0.05, min_judged: int = 20) -> set[tuple[str, int]]`. Kombinationen spärras när `bedomda >= min_judged` och `andel >= max_error_rate`.
- `verify_run.Deps` (dataclass): `llm = ontologi.llm.call_page`, `driver_factory`, `password`, `load_config` och `project: Callable[[session, list[dict]], int] = verify_graph.project` (från uppgift 6), samma mönster som `run.Deps`.
- `verify_run.run_verify_mordnatten(*, profile: str, max_observations: int, dry_run: bool, force: bool, load_only: bool, revert: bool, model: str, verify_version: int | None, max_error_rate: float, min_judged: int, jobs: int, uri: str, user: str, text_dir: Path, context=None, deps: Deps | None = None) -> int`
- Profilen löses med `run._resolve_profile` (återanvänds och kopieras inte).

Beteende:
1. Urvalet hämtar `fetch_observations` och tar observationer med status `ogranskad` vars sidtext har samma `text_hash` som extraktionsraden. Observationer som har en rad för aktuell `verify_version` hoppas över (om inte `force` är satt), liksom de som nått felräknarens tak på 2 och de vars extraktionsmodell är densamma som den kontrollerande (`same_model`, med en debugrad per post och en varning med antal). Är alla kandidater samma modell avbryts körningen med `OperationFailed("Kontrollmodellen är samma som extraktionsmodellen …")`. Därefter gäller `max_observations`.
2. `dry_run` loggar antal per skäl och en kostnadsuppskattning ur profilens priser (annars `kostnad okänd`) och returnerar 0 utan LLM-anrop.
3. Per observation körs reglerna (uppgift 3) och sedan LLM (uppgift 4). `outcome` blir `maskinkontrollerad` om reglerna och `alla_stammer` håller och kombinationen inte är spärrad, annars `till_granskning`, med `reasons` (regel- och fältnamn eller `spärrad: felandel X %`). Raden sparas direkt, och sedan projiceras den.
4. `LlmTruncated`/`LlmPageError` ger ingen sparad rad men `record_verification_failure` och `errors_log`. `LlmFatal` stoppar nya anrop, projicerar det som sparats och kastar `OperationFailed`.
5. Är Neo4j nere ligger raderna kvar, körningen varnar och returnerar 0.
6. `revert=True` kör `revoke_verifications(model, verify_version)` och sedan `verify_graph.revert(session, ids)` och returnerar 0. Inga LLM-anrop görs.
7. `load_only=True` projicerar alla icke-återkallade rader med `outcome == maskinkontrollerad`.

- [ ] **Steg 1: Skriv testerna som ska misslyckas**
  - quality: `test_error_rate_counts_only_drawn_and_judged` (5 dragna, varav 1 `godkänd`, 1 `rättad` och 3 `maskinkontrollerad`, ger `bedomda=2, fel=1, andel=0.5`), `test_blocked_needs_min_judged` (19 bedömda med andelen 0,5 spärras inte, 20 bedömda med 0,05 spärras).
  - run (fakes som `_Spy`/`_FakeDriver` i `test_ontologi_run.py`): `test_dry_run_makes_no_llm_calls`, `test_unknown_profile_fails_before_llm`, `test_same_model_skipped_and_all_same_fails`, `test_passing_observation_saved_and_projected`, `test_rule_failure_goes_to_review_with_reasons` (LLM anropas ändå och förslaget sparas), `test_truncated_not_saved_counts_failure`, `test_fatal_stops_and_raises_after_projecting`, `test_neo4j_down_keeps_rows_returns_zero`, `test_blocked_combination_records_but_does_not_set`, `test_revert_revokes_and_resets`, `test_changed_text_hash_not_selected`.
- [ ] **Steg 2: Kör testerna.** Förväntat: FAIL.
- [ ] **Steg 3: Implementera** båda modulerna. Statusar hämtas för `error_rates` via en Cypher-fråga på id:na i `list_sample_draws`.
- [ ] **Steg 4: Kör testerna.** Förväntat: PASS.
- [ ] **Steg 5: Kontrollpunkt.**

### Task 6: Projektion och återkallning i grafen, och `--load-only` i extraktionen

**Filer:** skapa `src/ontologi/verify_graph.py`; ändra `src/ontologi/run.py` (efter `load_ontology` i `--load-only` och i den vanliga inläsningen: anropa `verify_graph.project` med icke-återkallade `maskinkontrollerad`-rader); test `tests/test_ontologi_verify_graph.py` (neo4j) och `tests/test_ontologi_run.py`

**Gränssnitt:**
- `project(session, rows: list[dict]) -> int` sätter `status=maskinkontrollerad` och `maskinkontrollerad_at` endast där `o.status = 'ogranskad'`, i samma Cypher-sats och under skrivlås. Den returnerar antal ändrade.
- `revert(session, observation_ids: list[str]) -> int` sätter tillbaka till `ogranskad` endast där status är `maskinkontrollerad`.

- [ ] **Steg 1: Skriv testerna som ska misslyckas**
  - `test_projection_never_overwrites_human_decision`: en observation som är `godkänd` förblir `godkänd`, och returvärdet är 0.
  - `test_projection_sets_unreviewed`.
  - `test_revert_only_touches_machine_checked`.
  - `test_load_only_restores_machine_checked` (run med fakes): efter `load_only=True` anropas `project` med de sparade raderna, men inte med återkallade.
- [ ] **Steg 2: Kör testerna.** Förväntat: FAIL.
- [ ] **Steg 3: Implementera.**
- [ ] **Steg 4: Kör testerna.** Förväntat: PASS (Neo4j-testerna mot port 17687).
- [ ] **Steg 5: Kontrollpunkt.**

### Task 7: Operationen `verify-mordnatten`

**Filer:** ändra `src/operations/registry.py` (i `_register_graph_operations`, efter `extract-mordnatten`), `src/operations/adapters.py` (`verify_mordnatten_adapter(context, params)` med `_raise_on_failure`), `src/admin_ui.py` (`OPERATION_HELP["verify-mordnatten"]` och `ADMIN_HIDDEN_PARAMS["verify-mordnatten"] = ("revert", "model", "verify_version")`); skapa `scripts/verify_mordnatten.py` och `verify_mordnatten.sh` (kopior av extract-mordnattens filer med nytt namn); test: befintliga `tests/test_scripts.py`, `test_operation_registry.py` och `test_admin_ui.py` plus `tests/test_ontologi_verify_run.py::test_cli_flags`

**Gränssnitt:** `OperationDefinition(id="verify-mordnatten", label="Maskinkontrollera mordnatten", group="Extraktion och graf", mutating=True, admin_visible=True, confirmation="Kontrollen skickar sidtext och observationer till den valda LLM-profilen och kostar pengar. Kör först med Visa urval och kostnad.", run=adapters.verify_mordnatten_adapter)` med parametrarna `profile` (str, ""), `max_observations` (`--max-observations`, int, 200), `dry_run`, `force`, `load_only`, `revert`, `model` (str, ""), `verify_version` (int, 0 = aktuell), `max_error_rate` (float, 0.05), `min_judged` (int, 20), `jobs` (`_LLM_JOBS`), `uri`, `user`, `text_dir`, med samma standardvärden som `extract-mordnatten`.

- [ ] **Steg 1: Skriv testet som ska misslyckas.** `test_cli_flags`: `scripts/verify_mordnatten.py --help` listar `--max-error-rate` och `--revert`. Kör de befintliga registertesterna, som ska misslyckas tills hjälpen och genvägen finns.
- [ ] **Steg 2: Kör testerna.** `.venv/bin/pytest tests/test_scripts.py tests/test_operation_registry.py tests/test_admin_ui.py -q`. Förväntat: FAIL.
- [ ] **Steg 3: Implementera.** `chmod +x verify_mordnatten.sh`. Hjälpen har en punkt per synligt fält i formulärets ordning.
- [ ] **Steg 4: Kör testerna.** Förväntat: PASS.
- [ ] **Steg 5: Kontrollpunkt.**

### Task 8: Nedströms (visning, MCP, prompt)

**Filer:** ändra `src/ontologi/view.py` och `src/pages/7_Mordnatten.py:109` (tidslinjens markering: `ogranskad` vit, `maskinkontrollerad` halvfylld/streckad, mänskligt godkänd fylld), `tool_text.py`, `graph_tools.py:153` (räkna även `maskinkontrollerad`), `rag/mcp_server.py:1056,1070` och `Utredning.py:857,873` (beskrivningen av `bara_granskade` säger "bara mänskligt granskade; maskinkontrollerade ingår inte"), `prompts.py:81,83` och `admin_ui.py:794`; test `tests/test_ontologi_tool_text.py`, `test_ontologi_graph_tools.py`, `test_ontologi_view.py` och `test_mcp_server.py`

- [ ] **Steg 1: Skriv testerna som ska misslyckas**
  - `test_tool_text_shows_machine_checked`: verktygstexten innehåller `status: maskinkontrollerad`.
  - `test_status_counts_include_machine_checked`.
  - `test_timeline_marks_machine_checked_distinctly`: `timeline_frame` ger en egen markeringskolumn eller ett eget värde för `maskinkontrollerad`.
  - `test_prompt_explains_machine_checked`: `prompts.MCP_SYSTEM_PROMPT` innehåller `maskinkontrollerad` och "inte av människa".
  - `test_bara_granskade_description_synced`: beskrivningarna i `mcp_server` och `Utredning.OPENAI_TOOLS` är identiska och nämner `maskinkontrollerad`.
- [ ] **Steg 2: Kör testerna.** Förväntat: FAIL.
- [ ] **Steg 3: Implementera.**
- [ ] **Steg 4: Kör testerna.** Förväntat: PASS.
- [ ] **Steg 5: Kontrollpunkt.**

### Task 9: Kön och flödeslogiken (ren logik)

**Filer:** ändra `src/ontologi/review_queue.py`; skapa `src/ontologi/review_flow.py`; test `tests/test_ontologi_review_queue.py` och `tests/test_ontologi_review_flow.py`

**Gränssnitt:**
- `build_queue(rows, contradictions, *, cited_ids=None, verifications: dict[str, dict] | None = None) -> list[dict]`. Kön tar med `ogranskad` som har ett skäl, plus `maskinkontrollerad` som ingår i en motsägelse. Det nya skälet `maskinförslag` gäller en `ogranskad` med en kontrollrad vars `outcome` är `till_granskning`. Kö-posten får också nyckeln `verification` (raden eller `None`). Sorteringen följer skälens ordning: motsägelse, citerad, maskinförslag, osäkerhet, oklar attribution.
- `review_flow.Summary` (dataclass): `ogranskade: int, okontrollerade: int, maskinkontrollerade: int, i_ko: int, ej_stickprovade: int, sparrade: list[tuple[str, int]]`
- `review_flow.summarize(rows: list[dict], verifications: dict[str, dict], queue: list[dict], draws: list[dict], blocked: set) -> Summary`
- `review_flow.next_step(s: Summary) -> Literal["förbered", "granska", "kvalitet", "klart"]`. Ordningen är `okontrollerade > 0` → förbered, sedan `i_ko > 0` → granska, sedan `ej_stickprovade > 0` → kvalitet, annars klart.
- `review_flow.next_entry(queue: list[dict], current_id: str | None, skipped: set[str]) -> str | None`

- [ ] **Steg 1: Skriv testerna som ska misslyckas**
  - `test_machine_suggestion_reason`.
  - `test_machine_checked_in_contradiction_enters_queue`.
  - `test_machine_checked_without_reason_not_in_queue`.
  - `test_reason_order`.
  - `test_next_step_priorities`: täcker de fyra fallen.
  - `test_next_entry_skips_skipped_and_wraps_to_none`.
  - De befintliga testerna i `test_ontologi_review_queue.py` ska fortsätta gå igenom.
- [ ] **Steg 2: Kör testerna.** Förväntat: FAIL.
- [ ] **Steg 3: Implementera.**
- [ ] **Steg 4: Kör testerna.** Förväntat: PASS.
- [ ] **Steg 5: Kontrollpunkt.**

### Task 10: Vyn Granskning, steg ① och ② (UI)

**Filer:** skapa `src/ontologi/review_flow_ui.py`; ändra `src/pages/7_Mordnatten.py` (`_render`: vyerna `["Översikt", "Granskning", "Identiteter"]`; ta bort `_render_queue` och den separata rutan för citerade sidor; Stickprov flyttar in under steg ③ i uppgift 11); test `tests/test_mordnatten_page.py` (AppTest)

**Gränssnitt:**
- `render_review(session, rows: list[dict], places: list[dict], cfg, *, render_source: Callable[[dict], None], render_details: Callable[[dict], None], decide: Callable[..., None]) -> None`. Sidan skickar in `_source`, `_details` och `_decide`.
- Stegen väljs med `st.segmented_control`, `key="mordnatten_flow_step"`. Om användaren inte valt något används `next_step`.
- Statusraden: `Ogranskade: N · Maskinkontrollerade: N · I kön: N · Spärr: av|<modell> · Nästa steg: ②`.
- Steg ①: räknarna, en profilrullista (bara profiler där `same_model` är falskt mot de flesta extraktionsmodeller, med en förklarande caption) och knapparna **Uppskatta kostnad** (`start_job("verify-mordnatten", {..., "dry_run": True})`) och **Kör maskinkontroll**. Det pågående jobbet visas via `reconcile_active_job`, och `ActiveAdminJobError` blir ett tydligt meddelande. Spärrade kombinationer visas med `st.warning` (felandel, bedömda, berörda) och knappen **Återkalla alla från den här modellen**. Knappen kräver en kryssruta med antalet, och kryssrutans nyckel bär modell, version och antal. Den startar `revert=True`.
- Steg ②: en post i taget med "Post X av N". Filtren händelse och anledning ligger i en expander, har `key` och speglas till `<key>_sparad`. Källan visas med `utdrag` markerat. Maskinens utfall visas per fält (✓/✗/?) med motivering. Knapparna är **Godkänn**, **Godkänn förslaget** (bara när `forslag` har tid, händelse eller plats, via `review.correct_observation`), **Rätta…** (`render_details`), **Avvisa** och **Hoppa över**. Efter ett beslut sätts `mordnatten_flow_current = next_entry(...)` före `st.rerun()`. En motsägelse visas med A och B i `st.columns(2)` och skälet ovanför.
- Loggning sker via `web_log.get_logger("mordnatten")` med debugrader för beslut (id och knapp).

- [ ] **Steg 1: Skriv testerna som ska misslyckas** (AppTest med fakes för session och `job_service`)
  - `test_views_are_overview_review_identities`.
  - `test_status_row_and_default_step`: med okontrollerade observationer är steg ① förvalt.
  - `test_approve_advances_to_next`: Godkänn anropar `decide(set_status, id1, "godkänd")`, och därefter visas id2.
  - `test_accept_suggestion_calls_correct_observation`.
  - `test_filters_survive_view_switch`.
  - `test_revert_requires_confirmation`: knappen är inaktiv tills kryssrutan är ikryssad, och `start_job` anropas med `revert=True, model=…`.
  - `test_estimate_starts_dry_run_job`.
- [ ] **Steg 2: Kör testerna.** Förväntat: FAIL.
- [ ] **Steg 3: Implementera.**
- [ ] **Steg 4: Kör testerna.** `.venv/bin/pytest tests/test_mordnatten_page.py -q`. Förväntat: PASS.
- [ ] **Steg 5: Kontrollpunkt.**

### Task 11: Steg ③ Kontrollera kvalitet (stickprov och felandel)

**Filer:** ändra `src/ontologi/review_sample.py` (`build_sample(..., machine_rows: list[dict] | None = None, machine_count: int = 10)`, med en ny lista `"machine"` i urvalsfilen och `version: 2`; poster med `observation_ids` är bara maskinkontrollerade id:n; en urvalsfil med `version 1` kan fortfarande läsas), `review_sample_ui.py` (`render_sample` ritar stratumet och anropar `db.record_sample_draws` när ett urval skapas eller laddas upp), `review_flow_ui.py` (steg ③ = `render_sample` + tabellen `error_rates` per modell och version med gränsen); test `tests/test_ontologi_review_sample.py` och `tests/test_mordnatten_page.py`

- [ ] **Steg 1: Skriv testerna som ska misslyckas**
  - `test_machine_stratum_draws_pages_with_machine_checked`: bara sidor med minst en maskinkontrollerad observation dras, och bara deras id:n listas.
  - `test_same_seed_same_machine_sample`.
  - `test_v1_manifest_still_loads`.
  - `test_sample_draws_persisted` (UI): när ett urval skapas anropas `record_sample_draws` med id, frö, modell och version.
  - `test_quality_step_shows_rates`.
- [ ] **Steg 2: Kör testerna.** Förväntat: FAIL.
- [ ] **Steg 3: Implementera.**
- [ ] **Steg 4: Kör testerna.** Förväntat: PASS.
- [ ] **Steg 5: Kontrollpunkt.**

### Task 12: Dokumentation och helhetskontroll

**Filer:** `docs/teknisk-referens.md` (operationen, flaggorna, tabellerna, statusmodellen, spärren och vyn Granskning), `AGENTS.md` (ett stycke under *Non-obvious Design Decisions*: att `maskinkontrollerad` aldrig är mänskligt granskad, att `bara_granskade` utesluter den, omextraktionsregeln, att projektionen bara rör `ogranskad`, spärren och återkallningen, och att statusmängderna bara finns i `ontologi/status.py`; lägg också till `verify_mordnatten.py` i kommandolistan), `docs/kom-igang.md` (om Mordnattens granskning nämns där)

- [ ] **Steg 1: Uppdatera dokumenten.**
- [ ] **Steg 2: Kör hela sviten.** `.venv/bin/python scripts/test.py --static`. Förväntat: pytest, ruff och mypy gröna. Kör sedan `NEO4J_TEST_URI=bolt://localhost:17687 .venv/bin/pytest -m neo4j tests/test_ontologi_*.py -q`. Förväntat: PASS.
- [ ] **Steg 3: Prova i appen.** Med `./web.sh` → Mordnatten → Granskning ska statusraden synas, ① ska starta `--dry-run`, och i ② ska ett beslut leda vidare till nästa post.
- [ ] **Steg 4: Kontrollpunkt.** `git diff --stat`. Lämna över till användaren för `/cap`.
