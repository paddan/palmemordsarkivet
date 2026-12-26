# LLM-härledd omaskning Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Bygga en granskningsbar omaskningsfunktion där en vald LLM undersöker `[MASKAD]`-förekomster med arkivsök och valfri webbsök och sparar belagda förslag i ett eget hypoteslager.

**Architecture:** En ny `unmasking`-modul hittar mål i `generated/text`, kör en verktygsanvändande LLM-agent per mål (OpenAI-kompatibel eller Claude via MCP-subprocessen), validerar varje belägg och sparar resultat i fem nya SQLite-tabeller (migration 21). En ny Streamlit-sida `Omaskning` och en ruta i läsvyn visar förslag och godkända hypoteser; källtext, index, graf och MCP/RAG rörs aldrig.

**Tech Stack:** Python 3.11+, SQLite, pytest, Streamlit, `openai`, `claude_agent_sdk`, MCP-servern i `src/rag/mcp_server.py`, LanceDB/embeddings via befintlig sökfunktion.

**Spec:** `docs/superpowers/specs/2026-12-26-llm-omaskning-design.md`

## Global Constraints

- Kod, kommentarer, docstrings och dokumentation skrivs på svenska.
- Kör aldrig `git commit` eller `git push`; varje uppgift slutar med gröna tester och lämnar commit till användaren.
- Worktreen saknar egen `.venv`: använd `PY=/Users/patrik/projects/palmemordsarkivet/.venv/bin/python` och kör `$PY -m pytest …` respektive `$PY scripts/test.py --static` från worktreens rot.
- All SQLite-SQL bor i `src/db/` och re-exporteras i `src/db/__init__.py`.
- Ny admin-synlig operation kräver post i `operations/registry.py`, `scripts/unmask_redactions.py` + körbar `./unmask_redactions.sh` (bara `exec … "$@"`), `OPERATION_HELP`, `FORM_LAYOUT`, `MAIN_FIELDS` i `admin_ui.py`, plats i ett flöde i `workflows.py`.
- Ny sida läggs i `src/sidor/` och registreras i `src/webapp.py`; nya paket i `src/` med i `pyproject.toml` (`packages.find.include`).
- Inga nätanrop i testsviten; LLM, webbsök och MCP-anrop mockas.
- Logga skäl och antal, aldrig nycklar eller hela dokumenttexter; Streamlit-sidor använder `web_log.get_logger`.
- Originaltexter, `generated/text`, `pdf_pages`, LanceDB, Neo4j och MCP/RAG-svar får aldrig ändras av funktionen.
- Webbelägg måste komma från faktiskt returnerade `web_search`-träffar; wpu.nu räknas inte som självständigt belägg.
- Nya exporter i `src/db/__init__.py` ska även in i `__all__` där det används.

## Review Focus

1. **Sidtexten ändras efter att målen sparats** (omskanning, rättning, översättning): gamla mål ska bli inaktiva och gamla förslag ska inte visas som aktuella; testas i Task 1 (`test_sync_marks_removed_targets_inactive`) och Task 6 (`test_run_unmask_marks_changed_page_targets_inactive`).
2. **Modellen hittar på belägg** (citat som inte står på sidan, citat från målets egen sida, påhittad URL eller wpu.nu-URL): förslaget ska sakna giltigt belägg och inte sparas; testas i Task 3.
3. **Verktygsloopen tar slut eller leverantören felar** (tursgräns, avklippt svar, 401/402/403, webbsöksbudget): tvingat slutsvar, budgettak och sparat fel utan att köra vidare; testas i Task 4, Task 5 och Task 6.
4. **Tomt eller saknat arkivunderlag** (ingen `[MASKAD]`, saknad textkatalog, saknad LanceDB-tabell, torrkörning): tydligt fel eller noll urval utan att skriva körningsrader eller betala för anrop; testas i Task 2, Task 4 och Task 6.
5. **Omkörning och granskning** (nya förslag ersätter gamla pending, godkända/avvisade behålls, godkännande syns bara i hypotesrutan): testas i Task 1, Task 6 och Task 7.

---

### Task 1: Databas, migration 21 och SQL-hjälpare

**Files:**
- Modify: `src/db/_schema.py` (ny `UNMASK_SCHEMA_SQL`, `SCHEMA_VERSION = 21`, migration 21 i `MIGRATIONS`, lägg schemat i `SCHEMA_SQL`)
- Create: `src/db/unmasking.py`
- Modify: `src/db/__init__.py` (re-exportera alla publika funktioner)
- Test: `tests/test_db_unmasking.py`

**Interfaces:**
- Produces:
  - `sync_unmask_targets(conn: sqlite3.Connection, targets: Sequence[Mapping[str, object]]) -> dict[str, int]` — returnerar `{"upserted": n, "deactivated": n}`; varje mål har nycklarna `pdf_stem`, `page_num`, `mask_index`, `page_hash`, `context_before`, `context_after`.
  - `list_unmask_targets(conn, *, active_only: bool = True, pdf_stem: str = "") -> list[dict]`
  - `create_unmask_run(conn, *, profile: str, model: str, prompt_version: int, params: Mapping[str, object], selected_targets: int) -> int`
  - `finish_unmask_run(conn, run_id: int, *, status: str, processed_targets: int, suggestions: int, errors: int, cost_usd: float | None, web_searches: int, note: str = "") -> None`
  - `record_unmask_result(conn, *, run_id: int, target_id: int, fingerprint: str, status: str, reason: str = "", web_searches: int = 0, cost_usd: float | None = None) -> int`
  - `save_unmask_suggestions(conn, *, run_id: int, target_id: int, suggestions: Sequence[Mapping[str, object]]) -> list[int]` — varje förslag har `varde`, `kategori`, `sakerhet`, `motivering`, `evidence` (lista av dictar med `typ` = `"arkiv"`/`"webb"` och övriga källfält); markerar äldre `pending` för samma mål som `superseded` först.
  - `set_unmask_suggestion_status(conn, suggestion_id: int, status: str) -> bool` — tillåter `pending`, `accepted`, `rejected`; ogiltig status ger `ValueError`.
  - `get_unmask_target_result(conn, target_id: int, fingerprint: str) -> dict | None` — senaste resultatet för målet, oavsett fingeravtryck (inkl. `status`, `fingerprint`, `reason`).
  - `count_unmask_target_errors(conn, target_id: int, fingerprint: str) -> int`
  - `list_unmask_review_items(conn, *, status: str = "", pdf_stem: str = "", query: str = "", include_stale: bool = False) -> list[dict]`
  - `unmask_counts(conn) -> dict[str, int]` — nycklar `targets`, `pending`, `accepted`, `rejected`, `no_suggestion`.
  - `list_accepted_unmask_suggestions(conn, pdf_stem: str, page_num: int) -> list[dict]`
  - `list_unmask_runs(conn, limit: int = 20) -> list[dict]`

Tabellerna ska ha kolumnerna från designen: `unmask_targets`, `unmask_runs`, `unmask_results`, `unmask_suggestions`, `unmask_evidence` med `CHECK`-villkor för statusar/kategori/säkerhet/typ och `REFERENCES … ON DELETE CASCADE`. `list_unmask_review_items` returnerar mål med `id`, `pdf_stem`, `page_num`, `mask_index`, `page_hash`, `context_before`, `context_after`, `active`, `last_result` (senaste resultat eller `None`) och `suggestions` (varje med `id`, `varde`, `kategori`, `sakerhet`, `motivering`, `status`, `created_at`, `reviewed_at`, `evidence`). Statusfiltret `"pending"`/`"accepted"`/`"rejected"` väljer mål med minst ett förslag i den statusen; `"no_suggestion"` väljer mål utan något förslag i dessa tre statusar. `query` matchar skiftlägesokänsligt i `pdf_stem`, sammanhang och förslagstext.

- [ ] **Step 1: Skriv fallande tester i `tests/test_db_unmasking.py`**

```python
def test_migration_21_and_target_sync_roundtrip(tmp_path):
    # init_schema ger schema_version 21; sync med 2 mål ger active=1.
    # Efter ny sync med ett ändrat page_hash blir det gamla målet active=0.

def test_suggestions_evidence_and_supersede():
    # save_unmask_suggestions skapar förslag + belägg;
    # ny sparning för samma mål sätter äldre pending till superseded;
    # accepted/rejected behåller sin status.

def test_review_filters_counts_and_accepted_lookup():
    # lista med status/pdf_stem/query filtrerar rätt;
    # unmask_counts räknar targets/pending/accepted/rejected/no_suggestion;
    # list_accepted_unmask_suggestions filtrerar på dokument och sida.

def test_set_suggestion_status_rejects_unknown_status():
    # ValueError för "superseded" och "okänd"; True/False för träff/icke-träff.
```

- [ ] **Step 2: Kör testerna och se dem falla**

Run: `$PY -m pytest tests/test_db_unmasking.py -v`
Expected: FAIL med `ImportError`/`AttributeError` för de nya funktionerna.

- [ ] **Step 3: Implementera schemat och `src/db/unmasking.py`**

Lägg `UNMASK_SCHEMA_SQL` i `_schema.py`, höj `SCHEMA_VERSION` till 21, lägg `UNMASK_SCHEMA_SQL` i `SCHEMA_SQL` och lägg till `_Migration(21, "LLM-omaskning", _migration_021_unmasking)` i `MIGRATIONS` (migrationen kör varje statement i `UNMASK_SCHEMA_SQL`). Använd `now()` för tidsstämplar och `conn.row_factory`-rader som dictar i returvärden. All SQL ska ligga i `db/unmasking.py`; re-exportera i `db/__init__.py`.

- [ ] **Step 4: Kör riktade och befintliga db-tester**

Run: `$PY -m pytest tests/test_db_unmasking.py tests/test_db.py tests/test_db_package.py -v`
Expected: PASS.

---

### Task 2: Målidentifiering, fingeravtryck och urval

**Files:**
- Create: `src/unmasking/__init__.py`
- Create: `src/unmasking/targets.py`
- Modify: `pyproject.toml` (lägg `"unmasking*"` i `packages.find.include`)
- Modify: `tests/test_packaging.py` (lägg test att `unmasking*` ingår)
- Test: `tests/test_unmasking_targets.py`

**Interfaces:**
- Consumes: `redactions.MASK_TOKEN`, `ontologi.sidtext.split_pages`.
- Produces:
  - `CONTEXT_CHARS = 400`
  - `page_hash(page_text: str) -> str` — sha256-hex över exakt sidtext.
  - `discover_targets(text_dir: Path) -> list[dict]` — sorterad på `(pdf_stem, page_num, mask_index)`; varje dict har `pdf_stem`, `page_num`, `mask_index` (0-baserad per sida), `page_hash`, `context_before`, `context_after`.
  - `target_fingerprint(target: Mapping[str, object], *, profile: str, model: str, prompt_version: int) -> str` — sha256 över `page_hash`, profil, modell och promptversion.
  - `select_targets(targets: Sequence[Mapping[str, object]], *, fingerprints: Mapping[int, str], latest_results: Mapping[int, Mapping[str, object]], error_counts: Mapping[int, int], limit: int, pdf_stem: str = "", force: bool = False) -> tuple[list[Mapping[str, object]], dict[str, int]]` — hoppar över mål vars senaste resultat har samma fingeravtryck och status `forslag`/`inga_forslag`; hoppar över `fel` med samma fingeravtryck när `error_counts >= 2`; `force` tar med alla; `limit=0` = alla. Skip-räknaren har nycklarna `dokumentfilter`, `redan_behandlade`, `upprepade_fel`.

- [ ] **Step 1: Skriv fallande tester i `tests/test_unmasking_targets.py`**

```python
def test_discover_targets_orders_pages_and_extracts_context(tmp_path):
    # två filer, sida med två [MASKAD]: rätt mask_index 0 och 1,
    # context_before/context_after runt varje förekomst, page_hash skiljer sig mellan sidor.

def test_discover_targets_handles_no_text_and_only_final_pagebreak(tmp_path):
    # tom katalog -> []; fil utan [MASKAD] -> []; sista \f ger ingen tom sida.

def test_select_targets_skips_processed_and_repeated_errors_but_force_includes():
    # results med samma fingeravtryck skippas; annat fingeravtryck väljs;
    # fel med error_counts 1 väljs, med 2 skippas; force tar med allt; limit skär efter filtrering.

def test_target_fingerprint_changes_with_profile_model_prompt_and_page_hash():
    # assert att alla fyra komponenter påverkar strängen.
```

- [ ] **Step 2: Kör testerna och se dem falla**

Run: `$PY -m pytest tests/test_unmasking_targets.py -v`
Expected: FAIL (modulen finns inte).

- [ ] **Step 3: Implementera `src/unmasking/targets.py` och uppdatera `pyproject.toml`/`tests/test_packaging.py`**

Använd `sorted(text_dir.glob("*.txt"))`, `split_pages` från `ontologi.sidtext`, och `re.finditer(re.escape(MASK_TOKEN), sida)`. `context_before`/`context_after` skärs till högst `CONTEXT_CHARS` tecken. `select_targets` bevarar insorterad ordning och returnerar `(valda, räknare)`.

- [ ] **Step 4: Kör testerna**

Run: `$PY -m pytest tests/test_unmasking_targets.py tests/test_packaging.py -v`
Expected: PASS.

---

### Task 3: Prompt, JSON-tolkning och beläggvalidering

**Files:**
- Create: `src/unmasking/validation.py`
- Test: `tests/test_unmasking_validation.py`

**Interfaces:**
- Consumes: `ontologi.sidtext.page_text`, `ontologi.citat.hitta_citat`, `mcp_server.excluded_domain`.
- Produces:
  - `PROMPT_VERSION = 1`, `KATEGORIER = ("namn","adress","telefon","personnummer","datum","organisation","annat")`, `SAKERHETER = ("hog","medel","lag")`, `MAX_VARDE_CHARS = 300`, `MAX_FORSLAG = 3`.
  - `SYSTEM_PROMPT: str` — svensk systemprompt enligt designens regler (belägg krävs, arkiv först, webb märks, egen sida får inte användas som arkivbelägg, inga platshållare/egen minneskunskap, JSON-schema).
  - `build_user_prompt(target: Mapping[str, object], page_text: str, meta: Mapping[str, object] | None = None) -> str` — visar målindex/sammanhang, dokumentmetadata och hela sidtexten med mål-förekomsten markerad (t.ex. `[[MÅL 0: [MASKAD]]]`; markören är bara för modellen och får inte bli en del av förslaget).
  - `parse_response(raw: str) -> dict` — tar ut JSON-objektet även ur kodblock/omgivande text; kräver nyckeln `forslag` som lista; kastar `UnmaskFormatError`.
  - `validate_response(data: Mapping[str, object], *, target: Mapping[str, object], text_dir: Path, web_urls: set[str], page_lookup=None) -> tuple[list[dict], str]` — returnerar `(förslag, orsak)`; varje förslag har `varde`, `kategori`, `sakerhet`, `motivering`, `evidence`. `page_lookup(stem, sida, text_dir)` används injicerat i tester, annars `ontologi.sidtext.page_text`.

Valideringsregler från designen: icke-tomt `varde` ≤ 300 tecken utan `[MASKAD]`/platshållare, giltig kategori/säkerhet, minst ett giltigt belägg, arkivbelägg får inte peka på målets egen `(pdf_stem, page_num)`, citatet måste hittas med `hitta_citat` på den angivna sidan, webbelägg måste ha URL i `web_urls` och inte vara wpu.nu. Dubbletter av samma normaliserade `varde` slås ihop och högst `MAX_FORSLAG` sparas.

- [ ] **Step 1: Skriv fallande tester i `tests/test_unmasking_validation.py`**

```python
def test_parse_response_accepts_fenced_json_and_rejects_missing_forslag():
    # "```json\n{\"forslag\": [], \"inga_forslag_skal\": \"inget\"}\n```" -> dict
    # "inte json" och {"fel": 1} -> UnmaskFormatError

def test_validate_drops_same_page_fabricated_wpu_and_unreturned_evidence():
    # arkivbelägg på annan sida med ordagrant citat behålls;
    # samma sida, citat som inte finns, URL utanför web_urls och wpu.nu tas bort.

def test_validate_rejects_placeholder_empty_too_long_and_invalid_enum():
    # "" / "[MASKAD]" / "x"*301 / kategori "okänd" / säkerhet "mycket" släpps.

def test_validate_dedupes_and_caps_at_three_and_requires_evidence():
    # samma varde två gånger ger ett förslag; fyra olika ger tre; utan belägg -> ([], orsak).
```

- [ ] **Step 2: Kör testerna och se dem falla**

Run: `$PY -m pytest tests/test_unmasking_validation.py -v`
Expected: FAIL.

- [ ] **Step 3: Implementera `src/unmasking/validation.py`**

Normalisera `source` genom att ta bort avslutande `.txt`; avvisa källor med `/`, `\` eller `..`. Använd `hitta_citat(page_text, citat) is not None` för arkivcitat. Läs `forslag`-poster tolerant men strikt: en post utan giltiga fält hoppas över; blir listan tom returneras `([] , orsak)` där orsaken kommer från `inga_forslag_skal` eller en fast svensk förklaringsrad.

- [ ] **Step 4: Kör testerna**

Run: `$PY -m pytest tests/test_unmasking_validation.py -v`
Expected: PASS.

---

### Task 4: Verktygsscheman och in-process-verktyg

**Files:**
- Create: `src/unmasking/tools.py`
- Test: `tests/test_unmasking_tools.py`

**Interfaces:**
- Consumes: `mcp_server.search_with_settings`, `mcp_server.get_page`, `mcp_server.search_web`, `mcp_server.excluded_domain`, `citations.format_source_line`-formatet i verktygssvar.
- Produces:
  - `TOOL_NAMES = ("search_archive", "get_page", "web_search")`
  - `OPENAI_TOOLS: list[dict]` — exakt de tre verktygens scheman (samma beskrivningar/parametrar som `Utredning.OPENAI_TOOLS` och `mcp_server`-verktygen).
  - `active_tools(web_search: bool) -> list[dict]` — filtrerar bort `web_search` när flaggan är av.
  - `web_urls_from_text(text: str) -> set[str]` — tar ur URL:er ur `[webbkälla: domän, titel](url)`-rader.
  - `run_tool(name: str, arguments: Mapping[str, object], *, web_search: bool, urls: set[str] | None = None) -> tuple[str, float | None]` — `search_archive` anropar `search_with_settings(query, hybrid=True, reranker="bge" if rerank else "none", top_k=50, top_n=6)`, `get_page` anropar `mcp_server.get_page`, `web_search` vägrar när flaggan är av och anropar annars `mcp_server.search_web` samt lägger till URL:er i `urls`; okänt verktyg ger en felsträng; verktygsfel fångas till en felsträng.
  - `ensure_search_backend(db_dir: Path | None = None) -> None` — öppnar LanceDB-tabellen `chunks` och kastar `RuntimeError` med svensk förklaring om den inte finns.

- [ ] **Step 1: Skriv fallande tester i `tests/test_unmasking_tools.py`**

```python
def test_openai_tools_match_mcp_server_and_utredning_subset():
    # jämför namn, descriptions, required och properties mot mcp_server.mcp.list_tools()
    # och mot de tre verktygen i Utredning.OPENAI_TOOLS (AST-läsning som i test_mcp_server.py).

def test_active_tools_hides_web_search_when_disabled():
    # [t["function"]["name"] ...] är två namn när False och tre när True.

def test_run_tool_search_get_page_web_budget_and_unknown(monkeypatch):
    # search_archive/get_page/web_search anropar rätt mcp_server-funktion;
    # web_search avstängt gör inget anrop; returnerade URL:er hamnar i urls;
    # okänt verktyg ger text med "Okänt verktyg".

def test_web_urls_from_text_extracts_markdown_links_only():
    # plockar https-URL:er ur webbkällor och ignorerar vanlig text.

def test_ensure_search_backend_raises_clear_error_when_table_missing(tmp_path, monkeypatch):
    # lancedb mot tom katalog -> RuntimeError med "LanceDB"/"chunks".
```

- [ ] **Step 2: Kör testerna och se dem falla**

Run: `$PY -m pytest tests/test_unmasking_tools.py -v`
Expected: FAIL.

- [ ] **Step 3: Implementera `src/unmasking/tools.py`**

Kopiera de tre verktygens scheman ordagrant från `Utredning.OPENAI_TOOLS` (behåll samma beskrivningstexter så jämförelsetestet mot `mcp_server` håller). Importera `mcp_server` lazy i funktionerna så tunga beroenden inte laddas vid modulimport. `web_urls_from_text` använder regex `\[webbkälla:[^\]]*\]\((https?://[^)]+)\)`; URL:er från `search_web`-svaret hämtas därifrån.

- [ ] **Step 4: Kör testerna**

Run: `$PY -m pytest tests/test_unmasking_tools.py tests/test_mcp_server.py -v`
Expected: PASS.

---

### Task 5: Agentloop för OpenAI-kompatibla backends och Claude

**Files:**
- Create: `src/unmasking/agent.py`
- Test: `tests/test_unmasking_agent.py`

**Interfaces:**
- Consumes: `validation.SYSTEM_PROMPT`, `validation.build_user_prompt`, `tools.OPENAI_TOOLS`, `tools.active_tools`, `tools.run_tool`, `llm_usage.{usage_from_openai, usage_from_claude, add_usage, provider_cost, cost_usd}`, `mcp_server.set_web_search_budget/set_web_search_profile`.
- Produces:
  - `@dataclass AgentOutcome`: `text: str`, `web_urls: set[str]`, `web_searches: int`, `tool_calls: int`, `usage: dict[str, int]`, `cost_usd: float | None`.
  - `class AgentError(Exception)` (per-målsfel) och `class AgentFatal(AgentError)` (nyckel/kvot slut).
  - `async def run_agent(*, target: Mapping[str, object], page_text: str, meta: Mapping[str, object] | None, cfg: Mapping[str, object], web_search: bool, web_search_profile: str, max_web_searches: int, max_turns: int, text_dir: Path) -> AgentOutcome` — väljer OpenAI-väg när `cfg["kind"] != "claude"`, annars Claude-väg.

OpenAI-vägen: skicka system + användarprompt, verktyg enligt `active_tools(web_search and web_searches < max_web_searches)`, kör `run_tool` för tool_calls, lägg till `assistant`/`tool`-meddelanden, summera usage och kostnad per tur (`provider_cost` om det finns, annars `cost_usd` ur profilens priser). Om modellen ändå begär `web_search` när verktyget inte är tillåtet (avstängt eller budgeten slut) ska loopen svara med en felsträng utan att anropa `search_web`. Efter `max_turns` turer ska ett sista anrop utan verktyg (`tool_choice="none"`) tvinga fram JSON. `finish_reason` annat än `stop`/`tool_calls` är `AgentError`; HTTP 401/402/403 är `AgentFatal`. Claude-vägen: `ClaudeAgentOptions` med `system_prompt=SYSTEM_PROMPT`, `mcp_servers={"arkiv": {"command": sys.executable, "args": [str(MCP_SERVER)], "env": …}}`, `allowed_tools` med `mcp__arkiv__search_archive`, `mcp__arkiv__get_page` och bara vid behov `mcp__arkiv__web_search`, `max_turns=max_turns`, `setting_sources=[]`. Samla texten ur `AssistantMessage`/`TextBlock`, webb-URL:er ur `ToolResultBlock` som hör till `ToolUseBlock` med namnet `web_search`, och usage/kostnad ur `ResultMessage`; vid `ResultMessage` med `is_error` och subtype `max_turns` görs ett nytt anrop med `allowed_tools=[]` och `resume=session_id` som ber om slutgiltig JSON. Miljön byggs som i `Utredning.stream_mcp` (DB_DIR, sökval, webbudget/profil/nyckel, relevanta miljövariabler).

- [ ] **Step 1: Skriv fallande tester i `tests/test_unmasking_agent.py`**

```python
def test_openai_agent_runs_tool_then_returns_json_and_records_usage(monkeypatch):
    # fejkad AsyncOpenAI-klient: första svaret tool_call search_archive, andra JSON.
    # run_tool patchas; assert outcome.text, tool_calls == 1, usage/cost och tool-meddelande.

def test_openai_agent_collects_web_urls_and_hides_tool_at_budget(monkeypatch):
    # web_search-anrop ger URL i outcome.web_urls; när max_web_searches=1 erbjuds inte verktyget igen.

def test_openai_agent_forces_final_answer_after_max_turns(monkeypatch):
    # klienten svarar tool_call varje tur; sista anropet har tool_choice="none"/inga verktyg och ger JSON.

def test_openai_agent_truncated_and_auth_errors(monkeypatch):
    # finish_reason="length" -> AgentError; status 401 -> AgentFatal.

def test_claude_agent_builds_mcp_options_and_collects_web_urls(monkeypatch):
    # fejkad query yieldar ToolUseBlock+ToolResultBlock (web_search) och AssistantMessage/ResultMessage;
    # assert allowed_tools, env-budget/profil, outcome.web_urls, usage och total_cost_usd.

def test_claude_agent_max_turns_gets_final_json_without_tools(monkeypatch):
    # första query ger ResultMessage(is_error=True, subtype="max_turns", session_id="s");
    # andra anropet har allowed_tools=[] och resume="s" och ger JSON.
```

- [ ] **Step 2: Kör testerna och se dem falla**

Run: `$PY -m pytest tests/test_unmasking_agent.py -v`
Expected: FAIL.

- [ ] **Step 3: Implementera `src/unmasking/agent.py`**

Bygg vidare på mönstren i `src/Utredning.py` (`stream_openai_mcp`, `stream_mcp`, `_run_tool`) men utan Streamlit, spårverktyg eller strömning. Återförsök för övergående fel görs med samma klassning som `ontologi.llm` (429/5xx/nätfel högst 4 försök, väntan 2/4/8 s; injicera väntan så tester inte sover). Använd `mcp_server.set_web_search_budget(max_web_searches)` och `set_web_search_profile(web_search_profile or None)` inför OpenAI-vägens körning; Claude-subprocessen får motsvarande env-variabler.

- [ ] **Step 4: Kör testerna**

Run: `$PY -m pytest tests/test_unmasking_agent.py -v`
Expected: PASS.

---

### Task 6: Körning, urval, kostnadsuppskattning och sparning

**Files:**
- Create: `src/unmasking/run.py`
- Test: `tests/test_unmasking_run.py`

**Interfaces:**
- Consumes: `db.{connect, init_schema, sync_unmask_targets, list_unmask_targets, create_unmask_run, finish_unmask_run, record_unmask_result, save_unmask_suggestions, get_unmask_target_result, count_unmask_target_errors, add_llm_usage, get_document_meta}`; `targets.{discover_targets, target_fingerprint, select_targets}`; `validation.{PROMPT_VERSION, parse_response, validate_response, UnmaskFormatError}`; `agent.{run_agent, AgentError, AgentFatal, AgentOutcome}`; `tools.ensure_search_backend`.
- Produces:
  - `run_unmask(*, profile: str = "", limit: int = 25, pdf_stem: str = "", dry_run: bool = False, force: bool = False, web_search: bool = False, web_search_profile: str = "", max_web_searches: int = 2, max_turns: int = 6, text_dir: Path = ROOT / "generated" / "text", context=None) -> int`
  - Validerar innan databas/LLM-arbete: `limit >= 0`, `max_turns >= 1`, `0 <= max_web_searches <= 10`, profilen finns och backendtyp är `claude`/`openai`, nyckel finns för icke-lokal endpoint (undantag torrkörning med varning), samt vid `web_search` att webbprofil/nyckel går att lösa. Fel kastas som `OperationFailed` med svenskt meddelande.
  - Torrkörning: skriver inga `unmask_*`-rader, loggar valt antal, hoppade mål med skäl, högsta antal webbsökningar (`valda * max_web_searches` när webbsök är på) och kostnadsuppskattning ur profilens priser (saknade priser → `"kostnad okänd"`); returnerar 0.
  - Skarp körning: `sync_unmask_targets`, skapar `unmask_runs`-rad, loopar valda mål sekventiellt med `ctx.check_cancelled()`, anropar `run_agent` med `asyncio.run`, validerar svaret, sparar resultat och förslag, bokför `llm_usage` per mål och uppdaterar körningsraden. `AgentFatal` sparar målets fel och avslutar körningen som `failed` och kastar `OperationFailed`; per-målsfel sparas som `fel` och loopen fortsätter. Returnerar 1 endast om fel finns och inga förslag sparades, annars 0. Vid avbrott avslutas körningen som `cancelled` och `OperationCancelled` återkastas.

- [ ] **Step 1: Skriv fallande tester i `tests/test_unmasking_run.py`**

```python
def test_dry_run_reports_without_writing_unmask_rows(tmp_path, monkeypatch):
    # textfil med 2 [MASKAD], profil med priser och påhittad nyckel;
    # dry_run=True -> retur 0, 0 rader i unmask_runs/unmask_targets, agenten aldrig anropad.

def test_run_saves_validated_suggestion_evidence_usage_and_skips_next_time(tmp_path, monkeypatch):
    # fejkad run_agent returnerar JSON med arkivbelägg från annan sida;
    # assert run succeeded, resultat forslag, förslag pending, belägg sparat, llm_usage-rad,
    # och att andra körningen inte anropar agenten igen (redan behandlad).

def test_run_records_no_evidence_invalid_json_and_retries_errors_to_limit(tmp_path, monkeypatch):
    # tomt förslag -> inga_forslag; ogiltig JSON -> fel; efter två fel med samma fingeravtryck hoppas målet över.

def test_run_limit_pdf_stem_force_and_changed_page_deactivates_old_target(tmp_path, monkeypatch):
    # limit/pdf_stem styr urvalet; force kör om behandlade;
    # ändrad sidtext ger gammalt mål active=0 och nytt mål active=1.

def test_run_rejects_bad_parameters_missing_profile_and_missing_key_before_agent(tmp_path, monkeypatch):
    # limit=-1, max_web_searches=11, okänd profil, saknad nyckel -> OperationFailed och agenten aldrig anropad.

def test_run_web_search_preflight_and_fatal_stops_after_saving_previous(tmp_path, monkeypatch):
    # web_search utan nyckel -> OperationFailed före agenten;
    # AgentFatal på andra målet bevarar första målets förslag och kastar OperationFailed.
```

- [ ] **Step 2: Kör testerna och se dem falla**

Run: `$PY -m pytest tests/test_unmasking_run.py -v`
Expected: FAIL.

- [ ] **Step 3: Implementera `src/unmasking/run.py`**

Använd `closing(state_db.connect())` och `ensure_terminal_context(context)`. För torrkörning: matcha `discover_targets` mot befintliga mål med `list_unmask_targets(conn, active_only=False)` på nyckeln `(pdf_stem, page_num, mask_index, page_hash)` och använd `get_unmask_target_result`/`count_unmask_target_errors` för urvalet, men skriv inget. För skarp körning: synka målen, kartlägg nycklar till id, beräkna `target_fingerprint`, välj med `select_targets`, läs `meta = db.get_document_meta(conn, target["pdf_stem"])` och kör `asyncio.run(run_agent(...))` per mål. `parse_response` + `validate_response` ska fånga `UnmaskFormatError` och spara `fel` med orsak. Logga `ctx.log`/`ctx.progress` med fil, sida, målindex och skäl — aldrig sidtext eller nycklar; `ctx.check_cancelled()` varje varv.

- [ ] **Step 4: Kör testerna**

Run: `$PY -m pytest tests/test_unmasking_run.py -v`
Expected: PASS.

---

### Task 7: Granskningsvy, meny och läsvyns hypotesruta

**Files:**
- Create: `src/sidor/12_Omaskning.py`
- Modify: `src/webapp.py` (registrera sidan i `MENU`)
- Modify: `src/sidor/10_Läs.py` (visa godkända hypoteser som egen ruta)
- Test: `tests/test_omaskning_page.py`, `tests/test_webapp.py`, `tests/test_reader.py`

**Interfaces:**
- Consumes: `db.{unmask_counts, list_unmask_review_items, list_unmask_runs, set_unmask_suggestion_status, list_accepted_unmask_suggestions}`, `_casebook_ui.{render_page_header, state_conn}`, `citations.reader_params`, `web_log.get_logger`.
- Produces: Streamlit-sida med widgetnycklar `omask_filter_status` (val: `all`, `pending`, `accepted`, `rejected`, `no_suggestion`), `omask_filter_doc`, `omask_filter_q`, samt knappar `omask_accept_<suggestion_id>` och `omask_reject_<suggestion_id>`. Rubriken i läsvyns ruta är exakt `"LLM-hypotes (godkänd), inte källtext"`. Inga skrivningar till textfiler eller andra tabeller än `unmask_suggestions.status/reviewed_at`.

- [ ] **Step 1: Skriv fallande tester**

I `tests/test_omaskning_page.py`: läs in `src/sidor/12_Omaskning.py` med `AppTest` och temporär state.db (monkeypatche `page_review.PROJECT_ROOT`/`STATE_DB`, `streamlit.page_link`):
```python
def test_page_lists_target_context_suggestion_and_evidence(tmp_path, monkeypatch):
    # seedat mål + pending-förslag + arkiv- och webbelägg visas med sammanhang, värde,
    # motivering, citat och [webbkälla: ...](url).

def test_accept_and_reject_buttons_update_status(tmp_path, monkeypatch):
    # klick på omask_accept_<id> ger accepted och reviewed_at; reject ger rejected.

def test_filters_and_counts_only_show_matching_items(tmp_path, monkeypatch):
    # status/dokument/fritextfilter och räknare; tomt läge visar ett begripligt meddelande.
```
I `tests/test_webapp.py`: uppdatera menytestet till åtta titlar inklusive `"Omaskning"` (efter `"Sök"`) och lägg gärna `sidor/12_Omaskning.py` i menylänkstestet.
I `tests/test_reader.py`: lägg `test_accepted_unmask_hypothesis_is_shown_separately` — seeda mål + godkänt förslag + belägg i state.db; kör `10_Läs.py` med `doc`/`page`; assert att `"LLM-hypotes (godkänd), inte källtext"` och förslagets värde syns, att sidans vanliga text och `[MASKAD]` finns kvar oförändrade, och att ett `pending`-förslag inte visas i rutan.

- [ ] **Step 2: Kör testerna och se dem falla**

Run: `$PY -m pytest tests/test_omaskning_page.py tests/test_webapp.py tests/test_reader.py -v`
Expected: FAIL.

- [ ] **Step 3: Implementera sidan, menyn och läsvyns ruta**

Sidan använder `_casebook_ui.render_page_header("Omaskning", …)`, visar räknare och senaste körningar, filter, och ett `st.container(border=True)` per mål med sammanhang (före/mål/efter), förslag, säkerhet, motivering, belägg och knappar. Arkiverade belägg länkar till `sidor/10_Läs.py` med `reader_params` + `find`; webbelägg visas som `[webbkälla: domän, titel](url)` och markeras som internetmaterial. Godkännande/avvisande anropar `db.set_unmask_suggestion_status` och `st.rerun()`. I `10_Läs.py`, i högra kolumnen efter sidtexten, hämta `db.list_accepted_unmask_suggestions(conn, stem, page)` och visa rutan med `st.container(border=True)`/`st.markdown` när den inte är tom. Uppdatera `webapp.MENU` med `Entry("sidor/12_Omaskning.py", "Omaskning", ":material/lock_open:", "Omaskning")`.

- [ ] **Step 4: Kör testerna**

Run: `$PY -m pytest tests/test_omaskning_page.py tests/test_webapp.py tests/test_reader.py -v`
Expected: PASS.

---

### Task 8: Operation, CLI, Admin och flöde

**Files:**
- Modify: `src/operations/registry.py` (ny `_register_unmasking_operations()` och anrop i `_register_builtin_operations`)
- Modify: `src/operations/adapters.py` (ny `unmask_redactions_adapter`)
- Modify: `src/admin_ui.py` (`FORM_LAYOUT`, `MAIN_FIELDS`, `OPERATION_HELP`)
- Modify: `src/workflows.py` (nytt flöde `omaskning`)
- Create: `scripts/unmask_redactions.py`, `unmask_redactions.sh`
- Test: `tests/test_unmasking_operation.py` (och befintliga register/admin/flöde/script-tester)

**Interfaces:**
- Consumes: `unmasking.run.run_unmask`, `OperationDefinition`, `_p`, `_raise_on_failure`.
- Produces: operation id `unmask-redactions`, label `"Härled maskeringar"`, group `"Extraktion och graf"`, `admin_visible=True`, `mutating=True`, confirmation som varnar för LLM- och webbsökskostnad. Parametrar med exakta namn/flagg/default:
  - `profile` / `--profile` / `""`
  - `limit` / `--limit` / `25`
  - `pdf_stem` / `--pdf-stem` / `""`
  - `dry_run` / `--dry-run` / `False`
  - `force` / `--force` / `False`
  - `web_search` / `--web-search` / `False`
  - `web_search_profile` / `--web-search-profile` / `""`
  - `max_web_searches` / `--max-web-searches` / `2`
  - `max_turns` / `--max-turns` / `6`
  - `text_dir` / `--text-dir` / `ROOT / "generated" / "text"` (path, tyst i Admin)
  Flödet `omaskning`: titel `"Omaskning"`, steg `"Härled maskeringar"` (operationen) och `"Granska förslag"` (länk till `sidor/12_Omaskning.py`).

- [ ] **Step 1: Skriv fallande tester i `tests/test_unmasking_operation.py`**

```python
def test_unmask_operation_is_registered_with_expected_defaults_and_adapter():
    # id, label, group, admin_visible, mutating, confirmation och alla parametrars default/flags.

def test_unmask_admin_metadata_and_workflow_are_complete():
    # OPERATION_HELP har förklaring för alla icke-tysta fält och inga okända;
    # FORM_LAYOUT/MAIN_FIELDS finns; workflows har flödet "omaskning" med operationen och sidlänken.

def test_unmask_adapter_passes_all_parameters(monkeypatch):
    # monkeypatcha unmasking.run.run_unmask, anropa adaptern och assert kwargs;
    # returvärde 1 ger OperationFailed.

def test_unmask_scripts_and_shell_shortcut_are_wired():
    # scripts/unmask_redactions.py nämner "unmask-redactions"; unmask_redactions.sh är körbar och har ett exec.
```

- [ ] **Step 2: Kör testerna och se dem falla**

Run: `$PY -m pytest tests/test_unmasking_operation.py -v`
Expected: FAIL.

- [ ] **Step 3: Implementera integrationen**

Registrera operationen i registret med `_p(...)` enligt tabellen ovan. Adaptern skickar alla tio parametrar till `run_unmask` (inkl. `context=context`) och använder `_raise_on_failure("unmask-redactions", rc)`. Skapa `scripts/unmask_redactions.py` med `from _bootstrap import run` och `raise SystemExit(run("unmask-redactions"))`; kopiera mönstret i `detect_redactions.sh`, byt till `scripts/unmask_redactions.py` och gör filen körbar. I `admin_ui.py`: lägg `FORM_LAYOUT["unmask-redactions"]` med knapp `"Härled maskeringar"` och svenska etiketter (bl.a. `profile`: `"LLM-profil"`, `web_search`: `"Tillåt webbsök"`, `max_web_searches`: `"Webbsök per maskering"`, `max_turns`: `"Verktygsomgångar (max)"`), `MAIN_FIELDS["unmask-redactions"] = ("dry_run", "profile", "limit", "web_search")` och `OPERATION_HELP["unmask-redactions"]` med en hjälprad för varje icke-tyst parameter (inte `text_dir`). Lägg flödet sist i `FLOWS`.

- [ ] **Step 4: Kör riktade och befintliga integrationstester**

Run: `$PY -m pytest tests/test_unmasking_operation.py tests/test_operation_registry.py tests/test_admin_ui.py tests/test_workflows.py tests/test_scripts.py tests/test_webapp.py -v`
Expected: PASS.

---

### Task 9: Dokumentation och slutkontroll

**Files:**
- Modify: `docs/designbeslut.md` (nytt avsnitt om omaskning som avgränsat undantag)
- Modify: `docs/teknisk-referens.md` (operation, sida, tabeller/migration 21, moduler)
- Modify: `README.md` och `docs/kom-igang.md` (kort användning: torrkör, granska, godkänn)
- Test: alla ovanstående + statiska kontroller

**Interfaces:**
- Consumes: alla tidigare tasks.
- Produces: dokumentation som stämmer med koden och `scripts/test.py --static` grönt.

- [ ] **Step 1: Uppdatera dokumentationen**

I `docs/designbeslut.md`: beskriv att vanliga svar/RAG/MCP fortfarande aldrig får gissa bakom maskeringar, men att `unmask-redactions` är ett uttryckligt hypoteslager: aldrig källtext/index/graf/MCP-svar, bara verifierade belägg, mänsklig granskning, webbkällor märks separat och wpu.nu är inget självständigt belägg. I `docs/teknisk-referens.md`: lägg in operationens flaggor, sidan `12_Omaskning.py`, modulerna i `src/unmasking/`, tabellerna i migration 21 och läsvyns hypotesruta. I `README.md`/`docs/kom-igang.md`: kort flöde "kör torrkörning → kör med limit → granska i Omaskning → godkänn/avvisa".

- [ ] **Step 2: Kör hela sviten och statiska kontroller**

Run: `$PY scripts/test.py --static`
Expected: alla pytest-tester, `ruff check .` och `mypy --explicit-package-bases src` går igenom utan fel.

- [ ] **Step 3: Kontrollera git-status och lämna commit till användaren**

Run: `git status --short`
Expected: endast avsedda filer ändrade/tillagda; kör ingen commit eller push själv.
