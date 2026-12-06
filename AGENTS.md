# AGENTS.md

Instruktioner för kodagenter (Claude Code och Codex) som arbetar i det här repot.

## Commit och push

Använd **inte** git-worktrees — arbeta i den vanliga checkouten och skapa en vanlig
branch (`git switch -c <typ>/<namn>`) när en ändring behöver isoleras.

Kör **inte** `/cap` automatiskt efter varje ändring — användaren kör det själv när hen är redo. Kör aldrig `git commit`/`git push` direkt heller.

## Implementation med Superpowers och subagenter

All implementation ska använda relevanta Superpowers-skills innan kodändringar
görs. Använd subagenter med en modell och nivå som är lämplig för den specifika uppgiften: dela ut självständiga, tydligt avgränsade
deluppgifter när arbetet har flera delar eller behöver parallell granskning, men
undvik att skapa onödiga agenter för triviala ändringar.

För varje subagent ska en noggrann plan skapas med mål, berörda filer, förväntad
leverans och verifiering. Huvudagenten ska övervaka subagenterna löpande, stämma
av att de följer planen, granska deras resultat och integrera endast sådant som
passar projektets befintliga arkitektur och instruktioner.

## Dokumentation hålls synkad

När du gör förändringar i projektet ska du **alltid** uppdatera den användarvända dokumentationen och `AGENTS.md` i samma commit — om ändringen påverkar något i dem.

- `README.md` — presentationssida (svenska): vad projektet är, länkar vidare
- `docs/kom-igang.md` — snabbstart (svenska): krav, installation, API-nyckel, kör pipelinen, ställ första frågan
- `docs/teknisk-referens.md` — detaljerad dokumentation (svenska): flödesdiagram, alla steg/flaggor, state-db, kunskapsgraf, LLM-config, filöversikt, tester
- `docs/jev-reranker-pilot.md` — pilotstudie (svenska): Jev mot BGE som reranker, mått, begränsningar och rekommendation, samt uppföljningen som mätte kandidatlistans storlek (RAG och MCP), höjde `top_k` till 50 i båda lärna och gjorde Jev valbar även i utredningsläget
- `docs/surya-layout-pilot.md` — spik och pilot (svenska): vad Surya 2 (layout + Markdown) ger för SPANINGSUPPSLAG-blanketter och förhör, maskeringarnas beteende, hastighet och konsekvenser för planen i `docs/superpowers/plans/2026-10-25-surya-layout-markdown.md`, samt piloten mot 50 riktiga arkivsidor (lines mot layout, blankettfält, repliker, sökkvalitet, `PAGE_TOO_LARGE`) med utfall per acceptanskriterium och rekommendationen att behålla `lines` som standard; dokumentet innehåller också hastighetsutredningen 2026-10-28
- `AGENTS.md` — instruktioner för kodagenternas sessioner

## Project Overview

**palmemordsarkivet** laddar ner, OCR-processar och gör 3 762 palme-PDF:er + 7 155 wpu-PDF:er (~47 000 sidor, 8 665 sökbara dokument efter merge) från palmemordsarkivet.se och wpu.nu sökbara via RAG + Claude (eller annan vald LLM-backend), med Streamlit-flikarna Utredning, Källor, Utredningspärm, Graf, Sökverkstad, Maskeringar, Jämförelse, Mordnatten, Sidgranskning och Admin. Alla kommentarer och docstrings är på svenska.

Pipeline: download → OCR (Tesseract + optional Surya) → detect redactions → normalize → quality scoring → LanceDB ingest → RAG query → Streamlit UI.

## Directory Structure

Modulöversikten finns i varje moduls docstring (`ls src/` + första raden); se även `docs/teknisk-referens.md`.

Data-kataloger (gitignored):
- `downloaded/files/`, `downloaded/wpu_files/` — PDF:er
- `generated/text/` — OCR-text, `generated/text_pages/` — per-sida-artefakter
- `generated/lancedb/` — vektorindex
- `generated/db/state.db` — SQLite-databas med pipeline-state (markörer, kvalitet, ingest-mtime) samt Utredningspärm, källbokmärken och anteckningar. WAL-filer (`state.db-wal`, `state.db-shm`) ligger bredvid.
- `generated/errors.log` — fellog

Repo-data:
- `data/karta/platser.json` — platsregister för ontologin
- `data/formular/*.json` — blankettmallar (t.ex. SPANINGSUPPSLAG varianter 1 och 2): etiketter per fältnummer, alias, fritextfält och fast tryck; valideras vid inläsning i `form_layout.py`

## Commands

Alla produktionsscript är Python-entrypoints i `scripts/`. Varje entrypoint har
dessutom en tunn genväg i projektroten med samma namn — `./run_pipeline.sh` är
samma kommando som `.venv/bin/python scripts/run_pipeline.py`. Kör med
`.venv/bin/python`:

```bash
# Tests
.venv/bin/python scripts/test.py            # pytest
.venv/bin/python scripts/test.py --static   # pytest + ruff/mypy via .venv
.venv/bin/pytest tests/                     # bara pytest
.venv/bin/pytest -m external tests/test_surya_real.py  # verklig Surya 2 (PALME_SURYA_PYTHON); bortvald annars

# Setup
.venv/bin/python scripts/install.py         # Installera (brew, Python-paket, tessdata)
.venv/bin/python scripts/install.py --dev   # Installera även pytest/ruff/mypy
.venv/bin/python scripts/install.py --surya-layout  # Bara Surya 2:s separata venv (brew: llama.cpp, uv)

# Workflow
.venv/bin/python scripts/run_pipeline.py                   # Hela pipelinen
.venv/bin/python scripts/run_pipeline.py --test 5          # Testläge: 5 filer
.venv/bin/python scripts/run_pipeline.py --with-llm --profile "Deepseek v4 flash"
.venv/bin/python scripts/download.py                       # Hämta PDF:er (Google Sheet)
.venv/bin/python scripts/ocr.py                            # Full OCR-pipeline
.venv/bin/python scripts/ocr.py --skip-redo                # Ingen Surya
.venv/bin/python scripts/ocr_tesseract.py                  # Bara Tesseract
.venv/bin/python scripts/detect_redactions.py              # Redaktionsdetektering
.venv/bin/python scripts/quality.py --top 30 --per-page
.venv/bin/python scripts/llm_correct.py --threshold 60
.venv/bin/python scripts/merge_pages.py --all
.venv/bin/python scripts/build_user_words.py
.venv/bin/python scripts/ingest.py --rebuild
.venv/bin/python scripts/web.py                            # Starta Streamlit
# eller: ./web.sh

# Bakgrundsjobb (adminsidan och CLI delar samma registry)
.venv/bin/python scripts/jobs.py start run-pipeline --jobs 4
.venv/bin/python scripts/jobs.py status
.venv/bin/python scripts/jobs.py log --follow
.venv/bin/python scripts/jobs.py cancel
.venv/bin/python scripts/jobs.py list

# Skanna om en sida (historiken i pdf_page_readings; --restore-reading ID återställer)
.venv/bin/python scripts/rescan_page.py --pdf-stem "<stam>" --page 3 [--engine tesseract] [--no-reindex]

# Skanna om många sidor under en poängtröskel (behåller den bättre läsningen)
.venv/bin/python scripts/rescan_pages.py --engine tesseract --threshold 30 --max-pages 2 --dry-run
.venv/bin/python scripts/rescan_pages.py --engine llm-vision --profile "<profil>" --max-pages 50

# wpu.nu (valfritt)
.venv/bin/python scripts/download_wpu.py && .venv/bin/python scripts/merge_wpu.py

# Kunskapsgraf (Neo4j är obligatoriskt: install.py ger podman + .[graph], web.py startar den)
.venv/bin/python scripts/extract_entities.py --limit 5 --dry-run
.venv/bin/python scripts/neo4j.py status
# eller: ./neo4j.sh [start|stop|status] (start är standard)
.venv/bin/python scripts/load_graph.py
.venv/bin/python scripts/load_documents.py            # dokument, sidor, uppslag, hänvisningar och delar
.venv/bin/python scripts/extract_mordnatten.py --dry-run --profile "<profil>"  # urval + kostnad, inga LLM-anrop
.venv/bin/python scripts/extract_mordnatten.py --load-only  # läs in sparade råsvar i grafen igen
.venv/bin/python scripts/reset_mordnatten.py               # töm extraktionen (state.db + grafnoder) före ny pilot
.venv/bin/python scripts/verify_mordnatten.py --dry-run --profile "<profil>"  # maskinkontroll: urval + kostnad, inga LLM-anrop
.venv/bin/python scripts/verify_mordnatten.py --load-only  # projicera sparade maskinkontroller i grafen igen
.venv/bin/python scripts/verify_mordnatten.py --revert --model "<modell>" --verify-version <n>  # återkalla en modells kontroller
.venv/bin/python scripts/neo4j_backup.py
.venv/bin/python scripts/neo4j_restore.py --file "<kopia>"
.venv/bin/python scripts/graph_review.py
.venv/bin/python scripts/graph_review_llm.py --profile "Standard"
.venv/bin/python scripts/graph_sync.py                 # förhandsvisa skillnader
.venv/bin/python scripts/graph_sync.py --apply --expected <kontrollkod>
.venv/bin/python scripts/graph_sync.py --reset-stale   # beslut vars objekt försvunnit
# Äldre graf utan ägarmärkning: lägg till --adopt-legacy i båda kommandona.
```

Alla entrypoints delar registry i `src/operations/registry.py`; adminsidan (`src/pages/8_Admin.py`)
och CLI använder samma operationer/parametrar/defaults. Samma kommandon kan köras
som `./X.sh` i stället för `.venv/bin/python scripts/X.py`. Shell-genvägarna ska
förbli dumma: en per `scripts/X.py`, med `exec … "$@"` och ingen egen flaggparsning
eller logik — flaggor, defaults och validering bor i registret.

**Ny operation kräver tre saker i samma ändring:** posten i
`src/operations/registry.py`, ett `scripts/X.py` som kör `run("<operation-id>")`
och en `./X.sh`. Annars hamnar operationen bara i Admin (eller bara i skalet) och
då glider ytorna isär. `tests/test_scripts.py` kräver att registret, entrypoints
och genvägarna är **samma mängd** i båda riktningarna; Admin-formuläret,
CLI-flaggorna och hjälptexterna genereras ur samma definition och bevakas av
`tests/test_admin_ui.py` och `tests/test_operation_registry.py`.

**Standardvärden för `jobs`** sätts i registret via `cpu_jobs(per_worker)`
(kärnor − 2, delat med kärnor per arbetare): OCR-stegen delar med
`per_file_jobs` eftersom ocrmypdf själv använder så många kärnor per fil,
processpoolerna (`detect-redactions`, `merge-wpu`) använder `cpu_jobs()`, och
LLM-stegen har fast 4 — de är nätverksbundna. `JOBS`/`PER_FILE_JOBS` i miljön går
före. Hårdkoda inte en ny CPU-bunden standard.

**Ny toppnivåmodul i `src/`** måste läggas till i `py-modules` i `pyproject.toml`
(`tests/test_packaging.py` kräver att mängderna är lika). All SQLite-SQL bor i
paketet `src/db/` — `tests/test_sql_boundary.py` underkänner `.execute(` någon
annanstans, och nya db-funktioner måste re-exporteras i `src/db/__init__.py`.
CI (`.github/workflows/ci.yml`) kör `scripts/test.py --static` på Python 3.11.

Env-variabler: `CLAUDE_CODE_OAUTH_TOKEN` (Pro/Max, räknas mot prenumeration) eller `ANTHROPIC_API_KEY`. Valfritt: `OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `OPENROUTER_API_KEY` (backend-katalogen i `src/backends.py` styr vilka modeller som listas).

**Jobbinvarianter (bakgrundsjobb/admin):**

- Endast ett aktivt skrivande jobb åt gången — `admin_jobs.active_slot` är atomisk via partiellt unikt index; all jobb-SQL ligger i `src/db/` (`jobs.py`).
- Workern startas fristående (`start_new_session=True`) och överlever webbläsare/Streamlit-omstarter. Heartbeat skrivs var 5:e sekund; heartbeat äldre än 15 s utan levande process → `interrupted`.
- Hemliga parametrar (API-nycklar, token, lösenord) sparas aldrig i `params_json` eller loggar; bakgrundsjobb läser dem ur processmiljön, och kommandorader redigeras före loggning.
- Jobbloggar: `generated/admin_jobs/<job-id>.log` (append-only, tidsstämplad).
- Återkoppling i Admin: startade jobb bekräftas med toast via `session_state` (inte `st.success` före `st.rerun`), och när inget jobb körs visar en resultatruta senaste jobbets utfall med orsaken ur loggens `[error]`-rader (`admin_ui.job_failure_reasons`) — jobbets `error` säger bara exitkoden. Loggtolkning bor i `admin_ui.py`, aldrig i sidan. Admin-flikarna har `key="admin_tab"` + `on_change` med spegling till `admin_tab_sparad` som `default` — ta inte bort nyckeln, annars hoppar sidan till Pipeline varje gång toppen byts (jobb startar/avslutas); `test_admin_tab_survives_starting_a_job` bevakar det.
- Cancel sker kontrollerat via `cancel_requested` → SIGTERM till processgrupp → SIGKILL efter grace; ett jobb får aldrig `succeeded` efter begärd cancel. Efter SIGKILL markeras jobbet `interrupted` direkt och workerns barn (egna sessioner) dödas separat, så en hårt dödad worker varken låser `active_slot` eller lämnar kvar tunga processer.
- En worker som dött utan att skriva status upptäcks som zombie (inte som levande PID) av `reconcile_active_job`, som då frigör `active_slot`.
- Adminsidan och CLI:n genereras ur samma `src/operations/registry.py` — lägg aldrig till operationer eller flaggor på bara ena sidan. Nya parametrar hamnar automatiskt i formulärets rutnät (`FORM_COLUMNS` fält per rad; sidan körs i full bredd) och hemliga parametrar får inget fält. Varje operation visas som ett eget kort (`st.container(border=True)`) med rubrik (operationens etikett) — utom Neo4j-operationerna, som är parameterlösa och delas upp i ett kort med knapparna Starta/Stopp/Status (`render_neo4j_section`), vilket alltid renderas först i fliken *Extraktion och graf* eftersom grafen kräver en startad databas — och fälten grupperas per sort av `parameter_groups` (Alternativ/Inställningar/Sökvägar) så att kryssrutor och talfält inte blandas. Varje kort har också en hjälp till höger (`OPERATION_HELP` i `src/admin_ui.py`: en förklaring plus en punktlista som förklarar varje val, med etiketter hämtade från formuläret och samma caption-stil som förklaringen via `section_help_markdown`). Punktlistan följer formulärets ordning (`form_field_order`) och **varje fält som visas måste ha en punkt** — testerna `test_help_explains_every_field_in_every_operation`, `test_help_bullets_follow_the_field_order` och `test_every_admin_operation_has_a_help_text` bevakar det. Äldre LLM-fält (`provider`/`model`/`base_url`) döljs i formulär som har en `profile`-parameter (`LEGACY_LLM_PARAMS`) men finns kvar som CLI-flaggor. Etiketter, knapptext och kortare rubriker per operation sätts i `FORM_LAYOUT` i `src/admin_ui.py` — lägg inte in layout i registret, och lägg inte till flaggor bara i formuläret. Talfält hålls smala (`FIELD_WIDTHS`, men över Streamlits brytpunkt ~148 px där stegknapparna döljs) och deras titel ritas separat ovanför fältet så att `width` inte tvingar fram radbrytning; radvikterna i `row_specs` packar fälten till vänster. Parametrar där användaren väljer en befintlig fil får en filväljare i `FILE_PICKERS` (operation, parameter) → källor + mönster, så att rullistan öppnar rätt katalog för funktionens syfte (PDF-arkivet, `state:pdf_pages` för dokument med per-sida-text, `state:pdf_files` för alla dokument, `generated/text`) — lägg inte till ett nytt filnamnsfält som textinmatning. Operationer som bara ska köras från CLI:t sätts till `admin_visible=False` (t.ex. `download` och `download-wpu`, som ingår i `run-pipeline`).

## Loggning

Lägg alltid in relevant debugloggning när du bygger eller ändrar funktionalitet.
En framtida felsökning ska kunna se *varför* något hände — vilket värde som
jämfördes, vilken fil som hoppades över och varför — inte bara att det hände.

- Använd den befintliga vägen: `ctx.log("<vad och varför>", level="debug")` i
  pipeline-/jobbkod (hamnar som `[debug]` i jobbloggen), `level="warning"` för
  något som gick att fortsätta förbi och `level="error"` när en enhet
  misslyckades. Riktiga fel skrivs dessutom med
  `errors_log.log_error(component, item, message)`.
- Logga beslut och avvikelser med kontext: fil/sida/id, värdet som jämfördes och
  orsaken till att något hoppades över, t.ex. `hoppar 123.pdf: text_mtime äldre
  än ingest-raden`. Undvik per-post-spam i heta loopar — logga summeringar
  (antal, första exemplen) eller bara vid avvikelse.
- Logga aldrig hemligheter (API-nycklar, token, lösenord) och inte hela
  dokumenttexter.
- Nivåerna syns och filtreras i Admin → Logg (ett fönster, källa väljs i en
  lista: systemloggen `errors.log` eller en enskild jobblogg). `error` ska vara
  så sällsynt att den alltid betyder att något faktiskt misslyckades.
- Debugrader skrivs bara när debugloggning är på: växlingen **Debugloggning** i
  Admin → Logg (sparas i `generated/admin_settings.json` och sätts som
  `PALME_DEBUG_LOG` för jobb som startas efteråt) eller `PALME_DEBUG_LOG=1` i
  miljön för förgrundskörning. `OperationContext.log(..., level="debug")` är
  därför gratis när växlingen är av och får användas frikostigt.
- Streamlit-sidor och moduler de anropar (citat, Sidgranskning, Utredning) har
  ingen `ctx`: använd `web_log.get_logger("<namn>")`, inte
  `logging.getLogger(__name__)` — annars hamnar raderna ingenstans. De skrivs
  till `generated/web.log` (källan **Webbsidorna** i Admin → Logg), och
  debugrader följer samma växling direkt, utan omstart.

## Non-obvious Design Decisions

**MCP-läge (Utredning.py)**: Lägena väljs med en **segmenterad kontroll**
(`st.segmented_control`) högst upp på Utredning-sidan — inte `st.tabs`, eftersom
flikkomponenten kör båda kropparna varje rerun och inte rapporterar vilken flik
som är aktiv, så sidofältet inte kan veta om RAG-läget är valt. Valet sparas i
`session_state["main_mode"]`, ritas medvetet **före** sidofältet i koden och
faller tillbaka på RAG om användaren avmarkerar det. Bara den valda kroppen ritas
(`_render_rag_tab`/`_render_mcp_tab`); en misslyckad RAG-sökning får avbryta med
`return` — aldrig `st.stop()`, som hade tömt hela sidan.
RAG-lägets sökinställningar (reranker, top-K/top-N, facetter, fuzzy) ritas i en
**hopfällbar** `Sökinställningar`-sektion i sidofältet (minimerad som standard), ovanför tokenräknaren, och
bara när RAG-läget är
valt (`_render_rag_settings`, vars val skickas in i `_render_rag_tab`).
Utredningsläget har sin egen sektion (`_render_mcp_settings`) med samma tre
rattar men nycklarna `mcp_*` plus webbsök-togglen, budgeten och tursgränsen, och bara den valda sektionen ritas: `mode` är
normaliserat till RAG, så kropparna får alltid ett komplett set via `sokval`.
Rattarna i MCP-läget gäller per verktygsanrop och **går före modellens argument**
för reranker, `top_k` och `top_n` (`mcp_server.resolve_search_policy`) —
reranker-valet är en driftfråga, inte en bedömningsfråga. Claude-vägen når
subprocessen via `MCP_RERANKER`/`MCP_TOP_K`/`MCP_TOP_N` (+ `OPENROUTER_API_KEY`
när Jev valts, annars faller Jev på saknad nyckel); OpenAI-vägen skickar in
värdena direkt till `mcp_server.search_with_settings`;
standarden är `top_k` 50 och `top_n` 6 i båda lärna — 50 och inte 20 eftersom
mätningen i `docs/jev-reranker-pilot.md` visade att topp 6 rymde 38 av 60 belägg
med 20 kandidater och 44 med 50 i RAG-läget, och 37 mot 47 när första steget är
hybridsökning (MCP-läget). Kandidaterna kostar inga tokens (`top_n` styr vad som
skickas till modellen);
sidofältet har annars LLM-profil, kunskapsgrafens toggle (grafen kan byggas för
båda lägena) och tokenräknaren, som är fäst i botten av sidofältet
(`_SIDEBAR_BOTTOM_CSS`: `st-key-sidebar_scroll` scrollar för sig medan
`st-key-palme_usage_slot` positioneras absolut i sidofältets botten).
Sökvalen speglas (`_spara_sokval`/`_aterstall_sokval` till `<key>_sparad`):
Streamlit raderar widgetstate för widgets som inte ritas i en körning, så
sektionen som avmonteras vid ett lägesbyte hade annars tyst tappat reranker-,
top-K/N-, facett- och fuzzyvalen. Speglingen behövs åt båda hållen nu när båda
lärna har en egen sektion.
`tests/test_utredning_ui.py` kör sidan headless (AppTest) och låser det beteendet
 i stället för källtexten.
Konversationskontinuitet uppnås genom att fånga `session_id` från `ResultMessage`
och skicka tillbaka det som `ClaudeAgentOptions(resume=...)` på nästa fråga.
"Ny konversation" (överst i MCP-läget) nollställer `chat_history` +
`mcp_session_id`.

**Spår i utredningsläget (`src/utredningsspar.py` + `propose_leads`)**: modellen
avslutar svaret med verktyget `propose_leads` (Claude-namnet
`mcp__arkiv__propose_leads` finns i `allowed_tools`), och sidan ritar spårkort
med **Gräv** under svaret. Spårlistan bor **bara** i `session_state["leads"]`
(`id`, `turn`, `status` `föreslagen`/`grävd`); turen i `chat_history` sparar bara
`lead_ids` och `counter_question`, så en knapp aldrig visar inaktuell status.
Belägg filtreras mot de `source`-värden som faktiskt setts i verktygssvaren
(`sources_from_tool_output`), och ett spår som då saknar belägg visas inte —
påhittade belägg får aldrig nå kortet (även i CLI:t). **Gräv** sätter
`session_state["pending_question"]` och `pending_lead_id`, och sidan måste
**poppa** båda före modellanropet och behandla frågan som en skriven fråga;
annars skickas samma fråga om vid varje rerun. Spåret markeras grävt först när
svaret kommit utan fel (`ok` ur `stream_*_to_string`) — markera det aldrig i
callbacken, då låser ett misslyckat anrop spåret. Inför varje fråga skickas en kort sammanfattning
`[Spår hittills i konversationen]` (rubrik och status per spår) med till modellen
— före frågetexten i Claude-prompten och i user-meddelandets `content` i
OpenAI-vägen. Den visas aldrig i chatten och ligger inte i `chat_history`.
Verktyget fångas i Claude-läget ur `ToolUseBlock`, i
OpenAI-läget i verktygsloopen **före** `_run_tool` (spåren är data till sidan,
modellen får bara kvittensen). På sidan höjer `LEADS_EXTRA_TURNS` tursgränsen i
**båda** vägarna (Claude och OpenAI) så spåren inte tränger ut en sökning; i
OpenAI-vägen är de turerna reserverade (`_leads_only_tools`, sökningar avvisas),
medan Claude-vägen inte kan byta verktyg per tur. CLI:t
(`src/rag/ask.py --mcp`) har en egen `max_turns=10` utan tillägg.

**Sidhuvud och hjälp-ikoner (alla sidor)**: Rubriken ritas med
`casebook_ui.render_page_header(titel, meta)` i stället för `st.title` +
`st.caption` — en kompakt rad i `.palme-header` (namn + förklaring) och
huvudytans `padding-top` neddragen till 1,5 rem (Streamlits standard är 6 rem).
Anropet installerar också CSS:en som sätter hjälp-? direkt efter etiketten:
`[data-testid="stWidgetLabel"] > div { flex: 0 1 auto; justify-content:
flex-start; }` — Streamlits egen wrapper runt ikonen har `flex: 1;
justify-content: flex-end` och trycker den annars till högerkanten. Nya sidor ska
använda samma hjälpare (och samma CSS) i stället för `st.title`; lägg inte
tillbaka h1-rubriken, 6 rem-marginalen eller ta bort label-regeln.

**LLM-konfiguration i Admin**: `render_llm_settings` visar profilval och profilens
namn, standardstatus, tjänst, modell, endpoint och miljövariabel som en
sammanhållen konfiguration. En ny profil får inte läggas till i session state
innan hela formuläret sparas; namnbyte, payload och standardprofil appliceras
tillsammans via den rena hjälparen `apply_llm_profile_form`. API-nyckelvärden
får aldrig sparas. oMLX är en lokal OpenAI-kompatibel backend med standardadress
`http://127.0.0.1:8000/v1` och nyckelreferensen `OMLX_API_KEY`. Nyckelkontrollen
före LLM-anrop går via `config.missing_api_key`, som aldrig kräver nyckel mot en
lokal endpoint (klienterna skickar då platshållaren `"local"`) — skriv inte en
egen `api_key_env and not api_key`-kontroll.
**Modellinställningar per profil** (`temperature`, `top_p`, `presence_penalty`,
`extra_body`) är valfria, kontrolleras i `config.sampling_from_profile` (ett fel värde ger
`ValueError` när profilen löses, alltså före första anropet) och skickas med via
`config.sampling_kwargs(cfg)` i mordnattsextraktionen, grafgranskningen och Utredningens
tre OpenAI-vägar. `llm_correct`, `extract_entities`, `answer_entities`, `llm_vision` och
Jämförelse har ingen upplöst profil och använder dem inte. Tänkandet styrs via
`extra_body`, eftersom formen skiljer sig per modell och tjänst — lägg inte in en
gemensam "tänkande"-ratt som gissar översättningen. Inställningarna behandlas som
priserna i `llm_config_cli` (`PROFILE_SAMPLING_KEYS`: behålls vid samma tjänst, rensas
vid tjänstebyte). Mätning 2026-12-06: Qwen4-35B-A3B med tänkande loopade till 8 000
token på 3 av 12 mordnattssidor; utan tänkande hörde citat och iakttagelse ofta inte ihop.
OpenAI-kompatibla modellistor hämtas från respektive
`/v1/models` med fem minuters cache; den lokala katalogen är endast reserv när
endpointen inte kan nås. Ett uttryckligt profilnamn måste finnas; okända namn
ska avbryta med `OperationFailed` före LLM-anrop i stället för att falla tillbaka
till Claude. Samma gäller ett okänt `backend_name` i profilen:
`resolve_runtime_profile` höjer `ValueError` i stället för att välja katalogens
första backend, och anroparen gör om det till ett begripligt fel. En tom
`api_key_env` för en känd molnbackend använder dess
katalogdefinierade standardvariabel. Prisfälten (`input_price_usd`/
`output_price_usd`/`cache_hit_price_usd`) hämtas automatiskt via
`backends.fetch_model_pricing` när leverantörens `/v1/models` anger ett
pricing-objekt (OpenRouter gör det, USD per token, omräknat till USD per 1M).
Omräkningen sker med `Decimal` på rådata-strängen, inte `float(värde) *
1_000_000` — den binära flyttalsmultiplikationen gav brus som
`0.19999999999999998` i stället för `0.2` för vissa priser, och det bruset
hade annars sparats rakt in i profilen. Formuläret visar då priset som
skrivskyddad text i stället för de tre
`number_input`-fälten. OpenAI och DeepSeek anger inget pris i `/v1/models`,
så deras profiler faller tillbaka på manuell inmatning. Samma
fem minuters `st.cache_data`-cache (utan nyckelvärdet i cache-nyckeln) som
modellistan. Texten byggs med `format_fetched_price` och måste escapa `$`
(`\$`) innan den går till `st.caption` — två `$` i samma markdown-block blir
annars LaTeX-matte hos Streamlit (samma gotcha som sidofältets
kostnadsräknare). **Modell-rullistan** visar samma pris inline per rad
(`format_model_option` som `st.selectbox`s `format_func`) — annars syns priset
bara för den redan valda modellen och går inte att jämföra mellan modeller
utan att klicka igenom dem en och en. `format_func` byter bara den visade
etiketten; värdet `st.selectbox` returnerar (och som sparas i profilen) är
fortfarande leverantörens rena modell-id, så `format_model_option` behöver
ingen escaping — `st.selectbox`s rullista renderas som vanlig text, inte
markdown. Båda formatterarna delar `format_price_usd`, som varken rundar eller
visar onödiga nollor — `30.0` → `"30"`, `2.5` → `"2.5"`, `0.035` → `"0.035"`.
Avrundning till två decimaler provades men förkastades: det gjorde
`0.035` till `"0.04"`, vilket döljer verkliga skillnader för priser under ett
öre (vanligt för cacherabatt). Formattern bygger på `str()`s egen kortaste
rundtrippande decimalrepresentation och klipper bara ett rent heltals `.0`.

**Redigerbara promptar (`src/prompts.py`)**: Systempromptarna för RAG- och
MCP-läget kan ändras i Admin → Inställningar och lagras i
`generated/prompts.json`. `rag_prompt()`/`mcp_prompt()` anropas vid
frågetillfället (aldrig cachat vid import), så ändringar gäller direkt.
`SYSTEM_PROMPT`/`MCP_SYSTEM_PROMPT` i `prompts.py` är default och fallback;
modulen får inte importera `rag.ask` (tung import för adminsidan).
Standardpromptarna skiljer källuppgifter från tolkningar och kräver belägg,
hantering av motsägelser och OCR-osäkerhet. MCP-promptens verktygsreferens ska
stämma med `rag/mcp_server.py` och `Utredning.OPENAI_TOOLS` (namn, parametrar,
gränser och returdata). `search_archive` inkluderar
exakt `source` som JSON-sträng per träff via `format_context(include_source=True)`.
`get_page` och `document_context` använder detta värde direkt.
`timeline` och `find_contradictions` visar granskningsstatus.
Grafverktygen pekar ut källsidor som modellen läser med `get_page` före citat.
Filter på ankarhändelse och uppslag ligger kvar vid lägesbyte. Ett tomt
filterresultat avbryter sökningen. **Dokument i svaret** utgår från upplösta citat.
RAG använder samma formatterare utan `source`-raden.
Promptkorten har hopfällbar skrivhjälp i `admin_ui.PROMPT_WRITING_HELP`,
`PROMPT_MODE_HELP` och etiketterna i `PROMPT_MODE_LABELS`; håll även den synkad
med verktygskontrakten. Hjälpen ska
förklara att egna promptar ersätter standardtexten och att RAG saknar verktyg.

**Token- och kostnadsräknare (`llm_usage`)**: Varje avslutat LLM-anrop bokförs i
tabellen `llm_usage` i state.db med **profilnamnet som nyckel** (ackumuleras
alltså mellan sessioner, till skillnad från `st.session_state`), och visas både
längst ner i Utrednings sidofält (mindre text via CSS-klassen `.palme-usage`,
kompakt form `↑34k ↓8k`) och i Admin → Inställningar vid profilen. Panelen är
fäst i botten av sidofältet (se `_SIDEBAR_BOTTOM_CSS`), alltså också under
RAG-lägets `Sökinställningar`, som är minimerad som standard. Kostnaden tas
från leverantören när den finns (Claude Agent SDK:s `total_cost_usd`, en
klientberäkning — inte en faktura), annars ur profilens
`input_price_usd`/`output_price_usd`/`cache_hit_price_usd` (USD per 1M token).
Saknas priserna visas `kostnad okänd` och summan märks ofullständig — aldrig en
påhittad nolla. Ett anrop där leverantören inte
rapporterar någon usage alls bokförs ändå (annars visar räknaren "0 anrop" mot
en endpoint som struntar i `stream_options`). Räknaren omfattar bara
Utredning-sidans fyra svarsvägar: kunskapsgrafens entitetsextraktion,
Vittnesjämförelsen och bakgrundsjobbens LLM-anrop bokförs inte, så summan är en
undre gräns. Cachade indata-token måste prissättas
med cache-priset: DeepSeek cachar automatiskt och cache-träffen är ~50×
billigare, så annars överskattas kostnaden kraftigt. Ett namnbyte flyttar
räknaren (`rename_llm_usage`), **Ta bort** raderar den, och `llm_config_cli`
behåller priserna när tjänsten är oförändrad men rensar dem vid tjänstebyte.
Sidofältets panel är en enda markdown-klump i ett `st.empty()` som skrivs om
*efter* bokföringen, eftersom sidofältet ritas innan frågan körs; `$` escapas
vid rendering, eftersom två dollartecken i samma markdown-block blir
LaTeX-matte hos Streamlit.

**PDF-opener för citat/källor**: inline-citat och källkort använder `casebook_ui.render_pdf_opener` + `citations.pdf_anchor`. När sidnummer finns ska länken bära `page=N`; openern validerar både PDF-token och sida, bygger `file://...#page=N` och öppnar PDF:en med `webbrowser.open(..., new=2)` så den hamnar i en ny webbläsarflik i stället för macOS Preview. WPU-uppslag måste även acceptera stammar där ett `Pol-..._...`-dokument-ID följs direkt av titeltext. Referenser utan sida (`[Nr X]`) länkar till hela filen utan `page=`, och flera sidnummer i samma citat hör till samma länk. Utredning, Jämförelse, Utredningspärm och grafens dokumentöppningar ska använda samma opener. Ett avkortat id (`[Nr Pol-…-E15-A…, sida 3]`, även `...`) löses med `citations.resolve_truncated` och länkas bara när prefixet ger exakt en PDF efter avsmalning mot hämtade källor — i utredningsläget `source`-raderna i verktygssvaren (`sources_from_tool_output`), eftersom sidan annars inte vet vilka dokument modellen läste. Ett tvetydigt prefix förblir text och loggas på debugnivå; gissa aldrig fram en länk. `[samma dokument, sida Y]`, `[samma källa]` och `[samma sida]` ärver närmast föregående entydigt lösta hänvisning och förblir text efter en olöst eller tvetydig. Promptarna kräver ändå hela dokument-ID:t i varje hänvisning — toleransen är ett skyddsnät.

**Avklippta modellsvar (`stop_notice` i `src/rag/ask.py`)**: leverantörerna kan avsluta mitt i en mening och ändå svara HTTP 200 — DeepSeek `length`/`insufficient_system_resource`, Claude `max_tokens`/`error_max_turns`. Varje svarsväg i Utredning (`ask.openai`, `ask.openai-mcp`, `ask.claude`) ska därför gå via `ask.stop_notice` och visa `*[Svar avklippt — …]*` i svaret plus logga i `errors.log`; bara `stop`/`end_turn` (och motsvarande kompletta orsaker) får vara tysta. Lägg inte till en ny svarsväg utan slutorsakskontroll, och återinför inte den gamla ensidiga `finish_reason == "length"`-kontrollen.

**MCP-verktygen körs i subprocess för Claude men in-process för OpenAI**: Claude
Agent SDK har en inbyggd MCP-klient, så `mcp_servers={"arkiv": {"command": …,
"args": …, "env": …}}` (`McpStdioServerConfig`) låter SDK:n starta
`src/rag/mcp_server.py` och tala MCP med den över stdio — vår kod startar
ingenting själv. Samma konfiguration används av `src/rag/ask.py`, och därför är
servern körbar fristående från Claude Desktop och Claude Code. OpenAI-kompatibla
API:er har ingen MCP-klient (Chat Completions bär bara funktionsscheman, och den
som ringer måste köra funktionen), så `Utredning.OPENAI_TOOLS` + `_run_tool`
definierar och kör motsvarande verktyg i sidans process. Priset för uppdelningen
ska inte "städas bort": sökvalen måste korsa processgränsen via `MCP_RERANKER`/
`MCP_TOP_K`/`MCP_TOP_N` (+ `OPENROUTER_API_KEY` när Jev valts, annars faller Jev
på saknad nyckel), subprocessen laddar sina egna modellkopior, och Jevs mätvärden
går till stderr i stället för till statusraden. Lägg inte till ett andra
startläge (`McpSdkServerConfig`) för sidans räkning — `mcp_server.py` måste ändå
finnas som fristående server, och två startvägar ger två kontrakt att hålla i synk.

**Experimentell Jev-reranker (`rag/ask.py` + `Utredning.py`)**: Jev är valbar i
RAG-läget och i utredningsläget (MCP); BGE förblir standard i båda, och
Jämförelse-sidan använder den befintliga BGE-vägen. Jev använder den fasta
Noul-frågan från piloten, högst fyra parallella anrop och `OPENROUTER_API_KEY`.
I RAG-läget visar UI:t API:ets rapporterade usage per sökning men lagrar den inte
i `llm_usage`; i MCP-läget går samma mätvärden till subprocessens stderr i
stället, eftersom verktygssvaret är modellens kontext. Vid nätverks-, HTTP- eller
valideringsfel ska sökningen avbrytas och loggas — fall aldrig tyst tillbaka till
BGE, eftersom det gör jämförelsen ogiltig. Logga aldrig nyckeln eller hela
dokumenttexter.

**Webbsök utanför arkivet (`web_search`)**: utredningsläget kan slå på **Tillåt
webbsök** i sina sökinställningar (avstängt som standard), och modellen får då ett
tredje verktyg. Sökningen görs av OpenRouters `web`-plugin med `engine:"exa"` och
`max_tokens:1`; modellens svar används aldrig, bara `url_citation`-annoteringarna
(url, titel, utdrag) — verktyget ska ge källutdrag, inte en mellanhands
sammanfattning. Lägg inte pluggen på hela MCP-loopen: den söker på varje anrop
oavsett behov (~$0,007 per tur i upp till tio turer) och fyller kontexten med
orelaterade webbutdrag i ett verktyg som ska vara källbundet. Verktyget finns i
`mcp_server.py` (Claude-vägen via `allowed_tools`, OpenAI-vägen via
`Utredning.OPENAI_TOOLS` — samma verktygsmängd i båda, bevakad av
`tests/test_mcp_server.py`) och kräver `OPENROUTER_API_KEY` oberoende av vald
LLM-backend. Nätverks-, HTTP- och tolkningsfel redovisas som text till modellen
och loggas — aldrig en tyst sökning utan träffar.

Källor utanför arkivet får aldrig gå att läsa som arkivbelägg: prompten och
skrivhjälpen kräver att varje sådan uppgift märks `[webbkälla: domän,
titel](url)` med adressen synlig och aldrig som `[Nr X, sida Y]`, att det står att
uppgiften kommer från internet, och att arkivet förblir förstahandskällan när
uppgifterna motsäger varandra. Sökavgiften syns inte i något tokenfält, så
kostnaden bokförs via `llm_usage.provider_cost` (OpenRouters `usage.cost`), som
går före profilens priser; i Claude-vägens subprocess når den bara stderr.

**När webbsöket ska ske räckte inte prompten.** En svagare modell läste en
`[MASKAD]`-post som "uppgiften finns inte" och fyllde i betydelsen av en
förkortning ur egen minneskunskap (CHP = "Centrala högskoleförbundet" om en
vapenannons från 1993) — alltså precis den gissning verktyget finns för att
undvika. Signalen ligger därför även i verktygssvaret
(`mcp_server._mask_hint`, som lägger en rad i `search_archive`/`get_page` när
texten innehåller `[MASKAD]`) och i båda verktygsbeskrivningarna; prompten pekar
ut samma observerbara signaler: `[MASKAD]`, en förkortning eller ett begrepp som
inte går att tolka, ett tvetydigt eller OCR-skadat namn, och samtida företeelser.
Betydelsen ska komma ur materialet, ur ett uppslag eller inte alls. Innehållet
bakom en maskering får varken gissas eller rekonstrueras från nätet. Saknas
`OPENROUTER_API_KEY` när valet är på varnar sidofältet och anropet loggas —
annars går ett dött webbsök inte att skilja från ett verktyg modellen aldrig
valde.

**Verifieringsläget är ett medvetet val, inte en bieffekt.** Modellen söker även
när arkivet svarar, om svaret vilar på något som går att belägga utanför arkivet:
ett företag, en firma, en adress, ett vapenmärke, en tidningsannons eller ett
osäkert förhör ("tror", "ohörbart"). Skälet: frågan "var låg vapenaffären?"
besvarades av arkivet (Sportskyttematerial på Arsenalsgatan), men firmanamnet,
gatunumret och den samtida adressen går att kontrollera utifrån, och en kontroll
som aldrig sker är ingen kontroll. Priset är en sökavgift per kontroll och att
webbmaterial hamnar i svaret — därför märks det alltid separat, arkivhänvisningen
står kvar, och en webbkopia av ett arkivdokument (t.ex. wpu.nu) räknas inte som
självständigt arkivbelägg. En uttrycklig begäran i frågan ("kontrollera på
nätet") följs direkt.

**Taket för betalda sökningar och tursgränsen ligger i sökinställningarna**
(`mcp_web_search_budget` 1–20, standard 3, och `mcp_max_turns` 3–30, standard
15). Utan webbsökstak gjorde en körning 16 sökningar (~$0,12) efter ett faktum som
inte fanns på nätet, så budgeten är operatörens enda kostnadsbroms utöver
kryssrutan. OpenAI-vägen tar bort `web_search` ur verktygslistan när taket är
nått; Claude-vägen får taket via `MCP_WEB_SEARCH_BUDGET` och servern svarar
"budgeten är slut". Serverns räknare är processvid — i Streamlit-processen
nollställs den av `stream_openai_mcp` vid varje fråga, och i Claude-vägen är
servern ny per fråga. Tursgränsen styr bägge vägarna och räknar turer, inte
anrop: modellen kan begära flera verktyg i
samma tur.

**Osäkerhet och nulägesfrågor är skäl att söka** (en lista av objekttyper räcker
inte — varje klass som inte står i listan passerar tyst, t.ex. en förkortning i
en liggarepost och en ordförandes mandattid): (1) **osäkerhet är alltid ett skäl
att söka** — tvekar modellen, eller ger materialet inget entydigt svar, söker den
innan den svarar, och den ska söka innan den avslutar med att något "inte
framgår"; (2) **nulägesfrågor söks alltid** — vad som gäller i dag eller numera
ligger efter det arkivet kan svara på i tid. Nulägesuppgifter ska dateras. Ett
medvetet beslut: uppgifter som finns **offentligt** på nätet får tas med även om
de hör till en persons privatliv — det som styr är källan och datumet, inte en
egen gallringsregel. Priset är fler sökningar, och taket för betalda sökningar
(ovan) är bromsen. Av samma skäl fick tursgränsen ett tvingat svar:
**Verktygsomgångar (max)** (3–30, standard 15) är taket för verktygsomgångar, och när taket nås görs en
sista förfrågan med `tool_choice="none"` så det hämtade underlaget alltid
sammanfattas i stället för att bara en avklippt-notis visas. Ta inte bort den
vägen.

**Webbsöket är inte låst till OpenRouter** (`WEB_SEARCH_PROVIDERS`): det finns
ingen gemensam sök-API, så `search_web` dispatchar till `openrouter`
(chat/completions + `plugins: [{id: web}]`, verifierad live), `openai` (Responses
+ verktyget `web_search`) eller `anthropic` (Messages + serververktyget
`web_search`). Alla tre svarar med samma url_citation-form, så `_hits_from_annotations`,
`format_web_hits`, wpu.nu-undantaget och budgeten delas — lägg nya leverantörer i
`WEB_SEARCH_BACKENDS` och deras nyckel i `PROVIDER_KEYS`, inte en egen kodväg.
**OpenAI- och Anthropic-vägarna är best effort:** skrivna mot respektive
dokumenterade svarsformat och enhetstestade mot mockad klient, men inte
live-verifierade (ägaren har bara OpenRouter- och DeepSeek-nycklar). Verifiera dem
innan de kallas klara. **Sökmodellen är en av operatörens egna LLM-profiler** (`mcp_server.search_profiles`
listar de som har en sök-API — DeepSeek och custom-endpoints faller bort),
och valet ger både leverantör, endpoint, modell och nyckelnamn på en gång: man
väljer en modell, inte ett API plus en modell. En vald profil löses med
`config.resolve_runtime_profile`, så profilens `api_key_env` och modell används
rakt av och sökningen kan gå via en annan profil än den som svarar. `auto` finns bara kvar som **serverfallback** för fristående körning
(`resolve_web_search_provider` + `WEB_SEARCH_DEFAULT_MODELS`) — sidans rullista
har ingen auto-post, för den är otydlig: där står alltid ett profilnamn.
Standardkonfigurationen används om den kan söka, annars första sökbara profilen; ett uttryckligt val utan nyckel faller tillbaka och sidofältet
skriver vilken leverantör som används i stället. Kostnaden kan bara bokföras för
OpenRouter, som rapporterar `usage.cost`. **Sökmodellen är operatörens egen:**
`WEB_SEARCH_DEFAULT_MODELS` är modellen när ingen profil är vald, och
miljövariabeln `MCP_WEB_SEARCH_MODEL` sätts per fråga och går före. Det är
avsiktligt billigt: bara annoteringarna läses, så en stor modell ger inte bättre
träffar. Förstahandsvalet bor i **LLM-konfigurationen**:
`config.save_search_default()`/`load_search_default()` skriver
`web_search_default` i `generated/llm_config.json`, och kryssrutan **Använd som
standard för webbsök** i profilformuläret (Admin → LLM-konfigurationer) sätter
den — samma form och samma sparflöde som **Använd som standardkonfiguration**,
via den rena hjälparen `apply_web_search_default_form` (namnbytet följer med,
urkryssad ruta tar bort valet). Rutan är grå när tjänsten saknar sök-API. Den
profilen ligger först i sökmodellslistan och är förvald. `save_profiles` måste
bevara nyckeln, annars nollas den när en profil sparas.

**wpu.nu utesluts som källa** (`WEB_SEARCH_EXCLUDE_DOMAINS`): sajten är en
spegling av arkivet självt, så träffar därifrån är ingen självständig källa och
tränger ut riktiga nätkällor. Domen skickas som `exclude_domains` till
OpenRouter och filtreras dessutom bort lokalt i `mcp_server._hits_from_annotations`
och `_search_anthropic`, eftersom
filtret är motorns ansvar (OpenAI-motorn ignorerar `exclude_domains`). En
wpu.nu-adress kan fortfarande stå inne i en annan sajts citat eller
foruminlägg — det är sajtens egen text — men wpu.nu är aldrig den märkta
källan.

**Kunskapsgraf byggs lazy (Utredning.py)**: `_render_answer_graph` tar svaret, inte färdiga centers. Den dyra entitetsextraktionen (`_compute_answer_centers` → vald backend i `generated/llm_config.json`) och Neo4j-frågorna körs **först när användaren öppnar graf-toggeln** — inte automatiskt efter varje svar. DeepSeek/OpenAI använder vald modell; Claude använder Haiku för den lilla extraktionsuppgiften. Resultatet cachas per svar i session state och returneras så utredningspärmen kan spara det.

**Dokumentlagret i Neo4j (`graph/load_documents.py`)**: `load-documents` skriver
`Dokument`, `Sida` (id `<stam>#<sida>`) och `Uppslag` med kanterna `HAR_SIDA`,
`INGÅR_I`, `HÄNVISAR_TILL` och `DEL_AV` ur `document_meta` (rader byggs rent i
`graph/document_rows.py`; sidantal räknas ur textfilerna). Allt är parametriserat
MERGE och körs sist i Full pipeline, som hoppar över steget med en varning när
Neo4j saknas. Kanterna är skilda från kunskapsgrafens `NÄMNER`/`RELATERAR`
(`graph_owner='palmemordsarkivet'`): dokumentlagret ändrar eller tar aldrig bort
dem, och `graph_sync` rör aldrig dokumentlagrets kanter. Städningen tar bort
inaktuella sidor och dokument som lagret själv skrivit (egenskapen `arkiv`), men
ett dokument som kunskapsgrafen fortfarande pekar på behåller `stem`, `nr` och
`titel`.

**Mordnattens ontologi (`src/ontologi/`, operationen `extract-mordnatten`)**:
råsvaren sparas i `ontology_extractions` i state.db **direkt efter varje
LLM-svar** (`run.py`, `asyncio` med högst `--jobs` samtidiga anrop) och är den
beständiga kopian; grafen är ett pekregister ovanpå dokumentlagrets `Sida` och
byggs om med `--load-only`. Framsteg räknar avslutade sidförsök, inklusive fel.
ETA för extraktionen bygger på förfluten väggtid och gemensam takt för arbetarna.
Progressens sidor/min och utdata-token/s använder samma väggtid och räknar
sparade sidor respektive deras rapporterade utdata-token.
Neo4j nere → råsvaren ligger kvar, varning och exitkod
0. Profilen löses före all LLM-kontakt (okänd profil, fel backend eller saknad
nyckel → `OperationFailed`; utan `--profile` varnar körningen med standardprofilens
namn); `LlmFatal` (401/402/403, eller 429 efter fyra försök)
stoppar nya anrop, skrivs i `errors.log`, läser in det som hann sparas och felar sedan; ett avbrott läser
också in det sparade före omhöjningen. Ett avklippt svar (slutorsak annan än
`stop`/`end_turn`/ingen, t.ex. `length`), ett svar `parse_response` bara kan ge
`ogiltigt svar` för och ett oväntat fel på en sida **sparas inte** — sidan räknas som
misslyckad, loggas (även i `errors.log`) och tas om nästa körning; spara dem aldrig,
då väljs sidan aldrig om. Ett giltigt svar med noll observationer sparas. Avklippta
försök räknas däremot i `ontology_failures`: efter två (`selection.MAX_FORSOK`) med
samma text, schemaversion och händelsefingeravtryck väljs sidan inte längre (`upprepade_fel`), utom med
`--force`. Taket på 8 000 utdata-token är medvetet — riktiga svar ligger kring 2 400,
så ett svar som når taket är en upprepning, och ett högre tak gjorde den bara dyrare. Urvalet hoppar alltid över sidor med
oförändrad text, schemaversion och händelsefingeravtryck (`config.handelser_fingeravtryck`:
sha256 över ankarhändelsernas id, namn och beskrivning, lagrat som `handelser_fp`), även med `--force`
(som bara gäller granskade sidor vid ny schemaversion eller ändrad händelselista) — ändrade
händelsenamn och -beskrivningar väljer alltså om ogranskade sidor av sig självt (händelsernas
*tider* ingår inte: de står inte i prompten och härledda tider räknas vid läsning), så höj
`schemaversion` i `data/ontologi/schema.json` bara när prompten, schemat eller modellen byts. Kan grafen inte läsas (Neo4j nere, lösenord saknas) behandlas alla
sidor som redan har en rad i `ontology_extractions` som granskade, med en varning — hellre
för få omextraktioner än överskrivna granskningar. `--dry-run` ger antal per skäl och en kostnadsuppskattning ur
profilens priser (annars `kostnad okänd`). Varje ankarhändelse i `ankarhandelser.json` har
`belagg` (`stem`, `sida`, `citat`, `anteckning`); en händelse utan belägg är `obelagd`
(`OntologiConfig.obelagda`) och varje körning varnar `N händelser saknar belägg …` samt,
via `check_belagg`, en gång `N belägg stämmer inte längre mot sidtexten …` — ett belägg
får aldrig tyst sluta stämma
(den globala `utkast`-flaggan är borttagen och avvisas vid inläsning). Maskningsreglerna: en `MaskadUppgift`
gäller bara inom sitt dokument och får aldrig `SAMMA_PERSON` eller annan
identitetskant, en platshållare (`[MASKAD]`, `NN`, `okänd`, `X`) blir aldrig ett
`Vittne`, och innehållet bakom en maskering gissas aldrig. **Det som kontrolleras
mot sidan** är citatet, vittnesnamnet och `kan_vara`: `parse_response` förkastar en
observation vars `utdrag` inte står på sidan (`ontologi.citat.hitta_citat`, se nedan), ett vittnesnamn som inte står på sidan
blir okänt, ett maskerat vittnes `roll` som inte står på sidan blir `None`, och
`KAN_VARA` skapas bara mot en `Nyckelperson` vars alias står i utdraget. Schema v2
(`schemaversion` 2) skärper det (se *Säker extraktion* nedan): klockslag, plats,
signalement, osäkerhet och roll måste stå på sidan, annars tas värdet bort. Händelse,
beskrivningar och en relativ tids `relation` (riktning, närhet, ankare — härledda tider
bygger på den) är **overifierad LLM-tolkning** som alltid når grafen märkt
`ogranskad` — påstå inte att de är kontrollerade. Svarsschemat
(`cfg.schema`) skickas ordagrant i användarprompten (`build_prompt`). LLM, sökning och Neo4j
injiceras via `run.Deps`; testerna når aldrig nätet.

**Citat mot OCR-text (`ontologi/citat.py`)**: modellen skriver av sidan men fogar ihop
avstavning (`upp- fattade`), hoppar över OCR-skräp (`®&`, `lj`, ensamt `e`), skriver
`upp,` för `upp ,` och rättar enstaka felläsningar (`husvdggen`). En ren
strängjämförelse avvisade därför över hälften av de riktiga citaten. `hitta_citat`
normaliserar sidan och citatet **likadant** och tillåter sedan högst ett bokstavsbyte per
påbörjat hundratal tecken — aldrig en siffra eller ett blanksteg i citatet (klockslag och
ordgränser ska stå som på sidan). Stycken ihopklippta med "..." och utelämnade riktiga ord
matchar inte. `parse_response` sparar **sidans egen text** för träffen som `utdrag`, inte
modellens avskrift, så att citatet alltid står ordagrant på sidan och `find_citat` kan
markera det. Lossa inte toleransen utan att lägga till fall i `tests/test_ontologi_citat.py`.
Sparade extraktioner tolkas inte om av `--load-only` (den läser `parsed_json`).

**Säker extraktion (schema v2, `ontologi/tider.py`, `titelnamn.py`)**: principen är
att hellre ingen uppgift än en gissad. *Tidsmodellen:* modellen skriver av tiden
ordagrant i `tid.text` och väljer `tid.typ` — `klockslag` (bara när siffror står på
sidan; "kvart över elva" är inget klockslag; `tid.text` matchas som hela ord, timmen, ev.
timme−12, måste stå som tidsuttryck — fristående 0–23 ev. efter `kl`/`kl.`/`klockan`, med
valfritt `.MM`/`:MM`, eller `HHMM`, aldrig inuti ett datum — och minuter ≠ 00 i samma
uttryck eller som "MM minuter"), `relativ` (riktning före/efter/under, närhet
strax/en stund/obestämd och ankarhändelse, men **aldrig** ett framräknat klockslag) eller
`saknas`. Ett ogiltigt klockslag gör hela tiden `saknas`. Händelsernas tider står inte i
prompten. En relativ tid härleds vid läsning ur ankarhändelsens fönster och
marginalerna i `data/ontologi/tidsmarginaler.json` (`ontologi.tider.harled`/
`effektiv_tid`) och **sparas aldrig** — rättar ägaren en händelse följer alla härledda
tider med. Uttalat klockslag går före härledd tid; härledda tider visas alltid märkta
(`23:12–23:22 (härledd: efter …, strax)`) och ingår **inte** i motsägelsejämförelsen
(den jämför bara `klockslag`). `signalement.min`/`max` måste stå som tal i `varde_text`;
plats, signalement, `osakerhet` och roll matchas som hela ord på sidan. *Vittnesnamn:*
`ontologi.titelnamn` tolkar dokumenttiteln (prompten får `Dokumentets titel:`) och ger
hellre `None` än en gissning (relationsord, roller, platser, ensamt icke-initialord,
versaler och genitiv-s ger `None`). `bestam_namn(sidnamn, talande_ar_forhord, titelnamn,
sidtext)` väljer namnet: ett sidnamn som liknar titelnamnet (`liknar`: ordvis exakt eller
liten redigeringsdistans, minst ett ord exakt) får titelns stavning (`namn_kalla`
`titel`, OCR-stavningen sparas i `namn_ocr`); annars gäller sidans namn (`sida`, märkt
"ej bekräftat av titeln"); titelnamnet används ensamt bara när modellen sagt
`talande_ar_forhord`, sidan saknar namn, titelnamnet inte är initialer och dess efternamn
står på sidan. `SAMMA_PERSON`-förslag skapas **bara** för titelnamn (`skal:
'titelnamn'`, aldrig initialer), inte för alla namngivna vittnen; en `Vittne`-nod delas per
(stam, namn) och titelkällan vinner över sidkällan oberoende av ordning. *Nollställning:*
operationen `reset-mordnatten` (`ontologi/reset.py`, `./reset_mordnatten.sh`, bekräftelse i
Admin) tömmer `ontology_extractions`/`ontology_failures` och grafens extraktionsnoder
(`Observation`, `Vittne`, `MaskadUppgift`, `ObserveradPerson`, `Egenskap`, borttagna
`Händelse` utan `AVSER`) men aldrig dokumentlagret, händelser, belägg, kartplatser,
nyckelpersoner eller kunskapsgrafen. Grafen töms först och state.db bara om grafen
lyckades; Neo4j nere eller saknat lösenord ger `OperationFailed` utan att något tagits
bort. Kör `neo4j-backup` först, granskningsbesluten försvinner — kopian är ett arkiv:
besluten kan inte appliceras på en ny extraktion (observations-id:t bär extraktionens
hash). Säkerhetskopians format är version 2 (tidsmodellen och originalen); en
version 1-kopia avvisas. Rättning av en observations tid (`review.correct_observation`)
har typerna klockslag/relativ/saknas och sparar ursprungsvärdet. Att spara en
händelseändring som gör extraherade sidor inaktuella varnar i vyn Händelser och kräver ett
andra tryck.

**Maskinkontroll av mordnatten (`ontologi/verify_*.py`, `status.py`, operationen `verify-mordnatten`)**:
`maskinkontrollerad` är ett maskinellt utlåtande och aldrig en mänsklig granskning: den räknas
som aktiv men inte som granskad, `bara_granskade` (och MCP-verktygen) utesluter den, och maskinen
sätter aldrig `godkänd`, `rättad` eller `avvisad`. Kontrollerna sparas i `ontology_verifications`
per (observation, `verify_version`) och projiceras till grafen bara för observationer som fortfarande
är `ogranskad` och bara för aktuell version, i samma Cypher-sats som villkoret, så ett mänskligt
beslut aldrig skrivs över. En ny extraktion tar bort `maskinkontrollerad` precis som `ogranskad`
(`OMEXTRAHERBARA`) och räknar inte sidan som granskad. Kontrollmodellen får inte vara samma som
extraktionsmodellen (jämförelse efter leverantörsprefix och gemener). Spärren per (modell,
`verify_version`) räknas bara på stickprovsdragna observationer med mänskligt beslut, sätts vid minst
20 bedömda och 5 % fel, och redan satta poster ligger kvar tills `--revert`. Sparade kontroller projiceras i slutet av körningen (alla ej återkallade maskinkontrollerade rader för aktuell version, så en avbruten körning tas igen nästa gång) och vid `--load-only`. Att höja `verify_version` kontrollerar inte om redan maskinkontrollerade observationer (bara `ogranskad` väljs; skicka tillbaka dem med `--revert` för den gamla versionen). Spärren för en (modell, version) är kumulativ och släpper bara med ny `verify_version` eller `--revert`. `--revert` nollställer
grafen först och felar om Neo4j är nere, utan att state.db ändras. Statussträngarna får bara finnas i
`ontologi/status.py`; `tests/test_ontologi_status.py` bevakar det.
I vyn *Granskning* (`review_flow_ui`) visas status med `ontologi.status.etikett` (`maskinkontrollerad` blir "◐ maskinkontrollerad – inte mänskligt granskad"), och `review_queue.build_queue(include_reviewed=True)` märker bara mänskligt granskade poster `klar` (`REVIEWED_STATES = MANSKLIGT_GRANSKADE`): en maskinkontrollerad räknas aldrig som klar i räknarna "N att granska · M klara". Källan i kortet ritas av sidans `_source` (`source_view.render_source`), inte av en egen sidtextmarkering. Tabellerna skapas av migration 19 (migration 18 är `handelser_fp`).

**Grafgranskning (`graph/review*.py`)**: Originalen i `doc_entities` ändras aldrig.
Manuella beslut gäller en exakt förekomst och sidans payload-hash; efter ny
extraktion blir beslutet inaktuellt och appliceras inte. Beslut vars objekt helt
försvunnit (ny extraktion gav färre poster) kan aldrig appliceras igen men
blockerade tidigare all uppdatering; de visas därför i Graf-vyns steg 3 med
knappen **Återställ inaktuella beslut**, och kan återställas i CLI med
`--reset-stale` (utan `--apply` — underlaget ändras, så en ny förhandsvisning
krävs efteråt). Historiken bevaras som `reset`.
LLM-granskning använder
en namngiven profil och sparar endast källbundna förslag, aldrig beslut. Neo4j
uppdateras först efter en sparad förhandsvisning vars SQLite-underlag, mål-URI
och levande graf-fingerprint fortfarande matchar; importerade kanter ersätts i
en transaktion och en efterkontroll måste vara tom. Importerade kanter märks
`graph_owner='palmemordsarkivet'`; äldre omärkta projektkanter tas bara över när
`--adopt-legacy` valts uttryckligen i både förhandsvisning och applicering.
Graf-vyn presenterar detta som de tre stegen Analysera, Granska och Uppdatera.
Normalflödet visar en post i taget och döljer jobbid:n, fingeravtryck och rå JSON;
de tekniska uppgifterna hör hemma under avancerad felsökning. Primärknappen för
LLM-analys kör högst 20 källsidor per omgång; en obegränsad körning kräver ett
medvetet val under avancerade inställningar.
**Globala namnregler** lagras separat i `graph_name_rules` och appliceras först
på den granskade projektionen. De är typbundna och matchar normaliserat namn;
originalet i `doc_entities` ändras aldrig och ett uttryckligt manuellt
ersättningsbeslut har företräde. Regler måste ingå i både projektionens och
synkens fingerprint.

**SQLite-state (`generated/db/state.db`)**: all operativ pipeline-state lever här —
downloads, per-PDF-status (redaktion/merge/normalize), per-sida OCR-resultat,
kvalitetspoäng, LLM-korrigeringar och ingest-tracking. Utredningspärmen
lever också här i `casebook_entries` och `source_bookmarks`.
Schemat är versionsstyrt i `src/db/_schema.py`: `init_schema` skapar färsk databas,
kör pending migrations mot äldre databaser, uppdaterar `schema_version` och
`PRAGMA user_version`, och vägrar databaser från nyare kodversioner.
Inkrementell logik
bygger på att jämföra `pdf_files.text_mtime` mot `normalized_at`/`scored_at`/etc.
`--rebuild` tvingar omkörning. `tesseract_blacklisted_at` är bara en spärr för
fler Tesseract-försök; `scripts/ocr.py` försöker Surya-fallback innan en fil betraktas
som slutligt OCR-misslyckad. `surya_failed_at` markerar att även Surya inte fick
fram text, och då hoppar `merge_wpu` sådana textlösa wpu-filer tyst. En wpu-fil utan text men med `tesseract_done_at` har raderats som sämre dubblett (jämförelsen sker mot alla texter i `text/`, även andra wpu-filers) och markeras avgjord med en debugrad — inte `[saknar text]`, eftersom Tesseract aldrig läser om den. Tabellen `document_meta` (en rad per stam) fylls av
ingest ur filnamnen före indexeringen. Modulen
`src/db/` (re-exporterat via `db/__init__.py`) exponerar alla CRUD- och delta-queries; konsumenter skriver aldrig
egen SQL.

**Utredningspärm → Graf/export**: sparade svar i Utredningspärmen visas kollapsade.
När en post öppnas renderas källor som källkort med PDF/text-knappar och
grafentiteter som en länk till Graf-sidan. Länken kodar sparade center-entiteter
i query-parametern `centers`; `src/pages/3_Graf.py` läser den och återskapar
startgrafen utan ny sökning. Utredningspärmen kan exporteras till Markdown och
JSON via `src/casebook_export.py`, utan databas-migrering.

**Källor och Sökverkstad**: `src/pages/1_Källor.py` bläddrar i
`generated/text/*.txt` via `src/archive_browser.py` och återanvänder källkort
för PDF/text/bokmärken. `src/pages/4_Sökverkstad.py` är en fristående
Streamlit-flik för manuell retrieval-inspektion. Den återanvänder `search`,
`search_hybrid` och `rerank` från `src/rag/ask.py`, formaterar träffar via
`src/search_workbench.py` och renderar bokmärkningsbara källkort via
`casebook_ui.render_source_cards`. Den ska inte anropa någon LLM.

**Granskning i Mordnatten**. `ontologi.identity_review` visar identitetsförslag
separat från bekräftade grupper. Skriv gruppbeslut först efter förhandsvisning
och kontroll av aktuella källobservationer och avvisningar i transaktionen.
Vittnesfiltret använder godkända länkar och respekterar avvisningar även mellan
indirekt sammanlänkade poster. `ontologi.review_queue` prioriterar ogranskade
observationer utan att ändra deras status. Citat från Utredning överför exakt
dokument och sida via session state.

**Källan och PDF-markeringen i Mordnatten**: alla granskningsvyer visar källan
via `source_view.render_source` (citatet markerat i sitt sammanhang, hela sidan
hopfälld) — lägg inte tillbaka en vy som bara visar utdragsmeningen.
`pdf_for_stem` tar alltid `generated/ocr` först (textlagret behövs för
markeringen). `pdf_anchor(cite=…)` → öppnaren skriver en kopia med citatet som
`Highlight`-annoteringar (`ontologi.pdf_markering`) i `generated/pdf_markerade/`;
utan träff i textlagret eller vid fel öppnas originalet omarkerat, aldrig en
gissad markering. I Identiteter understryks vittnesnamnet, men skicka aldrig ett
maskerat vittnes namn till `_source`. `identity_review.liknande_namn` (samma
efternamn, förenliga förnamn/initialer) ger förslag i `plan_groups`
(`similar`), aldrig kopplingar. Identiteter beslutas per post (**Samma person** /
**Inte samma person** mot referensposten, status via `decision_status`) och
grupplistan visar `pending` beslut kvar; förhandsvisningen körs internt före varje
godkännande och får inte tas bort — den är spärren mot kringgångna avvisningar.
Steg ② i vyn Granskning visar status per post och `att granska · klara`
(`build_queue(include_reviewed=True)`, växeln *Visa även granskade*); låt inte en
granskad post bara försvinna.
`open_pdf_in_browser` går via en HTML-omdirigering (`page_redirect`) när sidan är
känd — macOS `open` tappar `#page` på `file://`-adresser; ta inte bort den.
Nya Neo4j-drivrutiner skapas med `**DRIVER_OPTIONS` (`graph/driver_options.py`),
annars skriver drivrutinen en varning per fråga som läser en egenskap som saknas.

**Mordnatten**: `ontologi.queries` läser observationer ur Neo4j och
beräknar tidslinje, motsägelser och kategorisk spridning. Granskningsbesluten
skrivs via `ontologi.review`. Visa källsidan med den gemensamma PDF-öppnaren.
Maskade vittnen saknar namn och får ingen identitetskant. Visa inaktuella
observationer i en separat lista. `src/karta.py` bygger tidsanimerad GeoJSON.
Migration 17 tar bara bort tomma tabeller från den gamla kartmodellen.

**Händelser med belägg (`ontologi/handelser_store.py`, `handelser_ui.py`, `source_view.py`, `sidtext.py`)**:
vyn *Händelser* på Mordnatten-sidan (förvald i den segmenterade kontrollen
Händelser | Översikt | Granskning | Identiteter) låter ägaren rätta
ankarhändelsernas tider och knyta belägg till dem. **JSON-filen är sanningen**: sidan skriver
`data/ontologi/ankarhandelser.json` atomärt och jämför filens hash mot den som formuläret
byggde på — har filen ändrats utomhus avbryts sparandet med `HandelserKonflikt` i stället för
att skriva över. `(Händelse)-[:BELÄGG {citat, anteckning}]->(Sida)` i Neo4j är en ren **kopia**
som `sync_reference_nodes` skriver om vid inläsning; rätta aldrig i grafen, och `load_ontology`
varnar när belägg pekar på `Sida`-noder som saknas (vyn gör det också efter sparande).
En händelse som tagits bort ur filen tas bort ur grafen i samma transaktion när ingen
`AVSER` pekar på den, annars märks den `borttagen = true` (observationerna behåller sin
händelse). Ett skrivfel (`OSError`) visas och skrivs i `errors.log`. Citatet kontrolleras mot sidtexten
(`find_citat`: skiftläges- och blankstegsoberoende, men ger råa offset), och
`check_belagg` avvisar ett citat som inte står på sidan. Källtexten ritas av `source_view`:
hela sidan i en rullruta med citatet i `<mark>`, utan Markdown-tolkning, plus PDF-länk. HTML:en
byggs **utan radbrytningar** — en tom rad avslutar ett CommonMark-HTML-block, och då hade
Markdown i OCR-texten (`#`, `*`, `|`) tolkats och formaterats om; escapa texten och behåll
den som en enda rad. Rättelseformulärens nycklar innehåller **händelse-id och filens hash**:
ett misslyckat sparande läcker då inte över till en annan händelse (Streamlit behåller
widgetstate per nyckel), och en extern ändring av filen syns direkt i formuläret.
Formuläret för ny händelse töms bara efter lyckat sparande (revisionsnyckel, aldrig
`clear_on_submit`), så ett avvisat värde kan rättas. Vyn
Händelser ritas **före** Neo4j-anslutningen och fungerar utan Neo4j; övriga vyer kräver
grafen. Delarna 2 och 3 i
`docs/superpowers/specs/2026-12-05-mordnatten-handelser-belagg-design.md` är inte byggda.

**Mordnattens stickprov** (`ontologi/review_sample.py` och `review_sample_ui.py`, steg ③ i vyn Granskning):
slumpurvalet är stabilt med samma frö och riskurvalet hämtar sedan andra sidor.
Urvalsfilen sparar hash för varje sidversion. Räkna grafbeslut enbart för
observations-id som hör till samma extraktion. Felrader har modell och tid men
saknar profil och visas när alla profiler är valda.

**Säkerhetskopiering av ontologigranskningen**: exportera aktuella och
ursprungliga rättade värden, granskade kanter och manuellt skapade platser.
Manuellt skapade KAN_VARA-kanter har `kalla: 'granskning'` och kan återskapas
när deras ändpunkter finns. Läs in råsvar före återställning till en tom graf.

**Filnamn tolkas efter form, inte position (`src/dokumentmeta.py`)**: kalkylarkets
tomma kolumner hoppas över i `build_filename`, så fältens plats i namnet varierar
och en positionstolkning gav fel `bestallt`/`upplagt`/`anmarkning`. `parse_stem`
tolkar efter form och är källan för `document_meta`. LanceDB:s `nr`/`titel`
(`lance_name_fields`) ska förbli byte-identiska med den gamla tolkningen eftersom
citat, träffhuvuden och `citations.resolve_truncated` bygger på dem; de övriga
kolumnerna (`DROPPED_NAME_FIELDS`) tas bort ur en äldre tabell vid ingest.

**mtime-tracking (ingest.py)**: Varje `.txt`-fil jämförs mot mtime som lagras i `ingest`-tabellen i state.db (auktoritativt); nyare fil → re-ingest. LanceDB-tabellen har fortfarande en `mtime`-kolumn men den läses inte längre för delta-beslut. Om ingest-state saknas men källan finns i LanceDB behandlas filen som re-indexering, så gamla chunks ersätts i stället för att dupliceras. Legacy-rader med sentinel-mtime `0.0` re-indexeras bara med `--reindex-since`.

**Markdown i ingest (`chunk_markdown`)**: `_chunka_fil` får `get_page_markdown_map`
per fil och chunkar en layoutsida från Markdown bara när `normalize(pdf_pages.text)`
är exakt lika med den råa sidan i `text/<stem>.txt` (split på `\f`, före
`chunk_text`s blankstegskollaps) — merge → normalize ger just det. Annars ren text
som i dag plus en debugrad. Sidor utan Markdown måste ge byte-identiska chunks
(`test_plain_file_chunks_unchanged`); `is_useful(..., markdown=True)` räknar
alfanumerisk andel och längd utan Markdown-syntax respektive utan sidhuvudraden. Markdown-chunks saknar överlapp, så `_rescue_short` måste finnas kvar: en chunk under 80 tecken slås ihop med en granne eller får grannens slut/början som överlapp — annars faller korta repliker (`**M:** Ja.`) ur indexet (`_assert_conserved` i `tests/test_chunk.py` bevakar det). Chunktext visas aldrig i UI:t (källkorten
visar bara titel/källa), så ingen `$`-escaping behövs där — lägg till den om
chunktext någon gång renderas med `st.markdown`.

**Redaktionsdetektering (ocr_pages.py)**: Hittar svarta maskeringsblock i bilder och infogar `[MASKAD]` i texten. På som standard; `--no-detect-redactions` stänger av. Idempotens spåras via `pdf_files.redaction_checked_at` i state.db — `.redact`-markörfilerna är borttagna. `scripts/detect_redactions.py` förfiltrerar listan baserat på databasen så filer som redan kollats spawnar inga subprocesser alls. Filerna analyseras i en `ProcessPoolExecutor` (`_make_pool`), aldrig i trådar: PDFium (pypdfium2) är inte trådsäkert, och med trådar gav nästan varje fil `Failed to load document (PDFium: Data format error)` — felade filer markeras aldrig som kontrollerade och togs därför om varje körning. Tester som monkeypatchar `_detect_one` måste också byta `_make_pool` mot en trådpool, eftersom patchen inte når barnprocesserna. Dör en arbetsprocess hårt (`BrokenProcessPool`) körs de drabbade filerna om i en pool med en arbetare; den första drabbade filen i ordningen är den skyldiga och blir ensam ett fel — annars fäller en krasch hela batchen. När `[MASKAD]` infogas uppdateras `text_mtime` (`touch_text_mtime`) — utan det såg normalisering och kvalitetssteget aldrig ändringen och Surya-redo valde sidor på gamla poäng. Normaliseringen tar därför också med filer vars disk-mtime är nyare än `text_mtime`.

**Per-dokument-cleanup (`scripts/ocr.py` + Surya)**: Efter att `ocr_pages.py` är klar kör `scripts/ocr.py` automatiskt `merge_pages.merge_one` + `normalize_text.process_file`. Idempotens och per-sida-text spåras i `pdf_pages`-tabellen i state.db — `page-NNN.txt`/`.json`-markörerna existerar inte längre. Surya-redo betraktar alla befintliga `pdf_pages`-rader som redan försökt per sida (även `engine='llm'`), annars kan `scripts/run_pipeline.py` starta Surya-processer som direkt hoppar alla sidor.

**Motorn `surya-layout` (`ocr_pages.py` + `operations/ocr.py`)**: väljs i OCR-operationen med
`--surya-engine layout` (standard `lines` = gamla `surya` tills piloten är klar; byt inte standarden
utan den). `run_ocr_pages` öppnar `SuryaWorker` en gång per anrop och först när en sida verkligen
ska OCR:as — sidor som redan finns i `pdf_pages` startar ingen worker (`surya_worker=` injicerar en
falsk i tester). Tolkningen går alltid via `surya_layout.parse_page` (inte `parse_blocks` direkt),
med sidbildens höjd och pixelmaskeringarna; `engine_identity` hämtas en gång per anrop.
`SuryaPageError` hoppar sidan. En saknad runtime (`UNAVAILABLE_CODES`: `NEEDS_SURYA`,
`NEEDS_LLAMA_CPP`, `NEEDS_SURYA_MODEL`, `SURYA_START_FAILED`) avbryter resten av filen med
**exitkod 3** (`EXIT_SURYA_UNAVAILABLE`); `WORKER_DIED`/`PROTOCOL_MISMATCH` hoppar bara sidan
(klienten startar om workern vid nästa sida) tills tre dödsfall i rad avbryter filen, också med
exitkod 3. Exitkod 3 är ett miljöfel: `run_surya_fallback` och `_run_redo` loggar en rad och stoppar
steget **utan** `mark_surya_failed`/blacklist — annars blir en saknad runtime permanent felstatus per
fil. Sidor som hann sparas före ett fel slås ändå ihop och normaliseras (antal rader i `pdf_pages`
före/efter via `count_pages_for_stem`); filen räknas fortfarande som misslyckad när rc ≠ 0.
Båda stegen returnerar 3 vidare, och `run_ocr` hoppar då resten av körningens Surya-steg
(wpu-fallback, redo) med en loggrad — icke-Surya-stegen körs ändå och slutkoden är icke-noll.
Fallback-kandidat är också en fil vars PDF (pypdfium2) har fler sidor än `pdf_pages`-rader (> 0),
även om texten har innehåll; annars blir en fil som stoppades på exitkod 3 tyst ofullständig.
Redo behöver ingen motsvarighet — olästa sidor saknar `page_exists` och listas igen.
Layoutvägen skriver sidbilden till en tillfällig PNG som tas bort direkt efter läsningen (även vid
fel) och återanvänder aldrig en befintlig `page-NNN.png`. `ocr_pages.main()` installerar en
SIGTERM-hanterare som höjer `SystemExit`, och `SuryaWorker.__exit__` stänger bara graciöst när
inget undantag är på väg — annars SIGTERM→SIGKILL mot workerns grupp direkt, så ett avbrutet jobb
inte lämnar worker och `llama-server` kvar (de ligger i en egen session och nås inte av jobbets
egen signal). Ta inte bort hanteraren. PDF-textlagret skrivs per
block; ett block som inte ryms loggas och stoppar inte resten (`update_pdf_text_layer(on_failure=)`),
medan den radbaserade vägen fortfarande avbryter. Tillgängligheten kontrolleras en gång per körning
(även för `--redo` ensam) med `surya_layout_available()`, som också säger nej när identiteten
innehåller `llama-server unresolved`; `--identity`-proben körs i egen session med 30 s tidsgräns och
dödar hela sin processgrupp vid tidsgräns. En saknad runtime loggas med orsak
(tolken saknas, `llama-server unresolved` eller att workern inte svarar på `--identity`).
**Renderingstak och `layout_json` med dpi**: workern vägrar sidbilder över `MAX_PAGE_PIXELS`
(16 777 216; speglas i `surya_client` och bevakas av `test_constants_match_worker`). I motorn
`surya-layout` renderas en för stor sida därför om i högsta dpi som ryms
(`ocr_pages.cap_layout_image`: `floor(dpi·sqrt(gräns/bildpunkter))`, kontrollerat mot den faktiska
bildstorleken), och **samma bild** används för maskeringsdetektering, Surya och PDF-textlagret
(`update_pdf_text_layer(page_dpi=…)`). Den använda dpi:n sparas: `layout_json` är
`{"dpi": N, "blocks": [...]}` (`surya_layout.layout_to_json`/`layout_from_json`; den äldre rena
blocklistan läses som 300 dpi), och Sidgranskningen skalar ramarna från `PageView.ocr_dpi` — anta
aldrig 300 dpi för en layoutrad. Övriga motorer renderas i den begärda dpi:n som förut.

**Etikettradens kvarleva och `[Redacted]` (`form_layout.py`)**: en rad godtas som etikett bara när
*hela* raden liknar mallens etikett (prosa som "07 avsnitt i bandet saknas, sa han." är text); ändra
inte det. Text efter mallens etikett på en godtagen rad (`07 Avsnitt E`) blir fältets värde om fältet
inte fick något värde underifrån och texten är ≤ 60 tecken, inte fast tryck och inte ett fältnummer;
annars står den kvar som vanlig text i läsordningen. Kvarlevan är allt mallens etikett inte
täcker: `_label_match` justerar raden mot mallens etikett (difflib) och väljer det prefix som liknar
mest och vars sista ord täcks, med klipp även mitt i ord vid bokstav→siffra (`Avsnitt12` → `12`);
klipp aldrig bara nära etikettens längd eller låt helradslikheten ersätta hela raden med mallens
etikett — då försvann svansen. Inledande tryckta parenteser i kvarlevan hör till etiketten. En
orättad (rå) etikett med tomt fält skrivs också som lös text. Skyddsnätet (beslut BG/BI,
`safety_net`/`_unrendered_words`/`_template_cover`) skriver varje ord på etikettraden som inte syns
som lös text. Ett ord syns om det står i värdet eller i lös text, eller i etiketten men bara när
fältet skrivs till Markdown. Undantag görs bara genom **justering**, aldrig genom ordlikhet: minst
80 % av ordets tecken måste täckas, minst hälften av dem lika, mot mallens etikett eller mot den
tryckta parentes en parentes på raden motsvarar (ord för ord). Återinför inte likhetsundantag; de
lät inskjutna namn ("Eftersson", "Volvo i parentesen") försvinna. `FormField.source` bär den råa
raden till ren text (`fields_text`) när mallen skrivit om den. En ny blankettvariant med tryckta
förklaringsparenteser behöver dem i mallens `printed`, annars blir de lös text på varje sida. Inget får försvinna ur Markdown —
`assert_label_rests_in_markdown` i `tests/test_form_layout.py` jämför radens ord mot etikett, värde
och lös text utan att skala av prefix eller parenteser (bara OCR-stavade etikettord undantas) på alla
riktiga fixturer. Suryas maskeringsmarkör matchas som
`\[\s*redacted\s*\]` utan skiftläge (`surya_layout.REDACTED_RE`, `has_mask`) både när den skrivs om
till `[MASKAD]` och när `with_redactions` avgör om ett block redan är maskerat.

**Varför Surya 2 har en egen venv, och varför `text` förblir ren text**: projektets `.venv` kör
den nyaste Homebrew-Python (`install.py` väljer högsta version ≥ 3.11; i dag 3.15) med `surya-ocr 0.17.1` och `transformers<5` (Gotcha 1); Surya 2 (`surya-ocr==0.22.1`)
är verifierad på Python 3.12 (PyTorch-hjulen saknas för Homebrews nyare Python) och kör modellen via
`llama-server`. Två beroendeträd går inte att hålla ihop i en venv, så `surya_worker.py` körs av en
annan tolk (`PALME_SURYA_PYTHON`, standard `~/.local/share/palmemordsarkivet/surya-venv/bin/python`;
infoscrys venv går att återanvända) och projektet importerar aldrig Surya 2. `install.py
--surya-layout` skapar den; extran `surya` i `pyproject.toml` ska lämnas orörd. Homebrews llama.cpp
är inte pinnad, därför ingår llama-server-bygget i motoridentiteten. `pdf_pages.text` är blockens
rena text (inga `#`/`|`) eftersom kvalitetspoängen, fuzzy-sökning, citat och färskhetsregeln i ingest
räknar på den; Markdown ligger i `pdf_pages.markdown` och används bara av ingest. `PAGE_FOOTER`
utelämnas ur Markdown, `PAGE_HEADER` blir kontextrad (`> Sidhuvud: …`) i varje chunk — båda finns
kvar i `text`. Standardmotorn är `lines` tills piloten visat att `layout` är minst lika bra; byt den
inte utan den. Vikterna (`datalab-to/surya-ocr-2-gguf`) har en egen licens — se modellkortet.

**Innan ytterligare hastighetsoptimering**: läs Hastighetsutredning (2026-10-28) inkl.
prototypen och H4 (flera sidor per anrop, 1,46× men kräver protokolländring) i
`docs/surya-layout-pilot.md`. Ägarbeslut 2026-10-28: arbetet är pausat;
`lines` är kvar som automatisk standard och `surya-layout` finns för riktad omskanning
av blanketter, tabeller och förhör. Osäker tidig avbrytning ska inte integreras. Ingen
aktiv optimeringsuppgift finns; arbetet återupptas endast efter ett nytt beslut från ägaren, inte
automatiskt.

**Omskanning av en sida (`src/operations/rescan.py`)**: `rescan-page` är ett
vanligt skrivande bakgrundsjobb. Validering (PDF finns, `1 ≤ page ≤ sidantal`,
historisk läsning hör till samma stam/sida) sker före all skrivning; den gällande
läsningen arkiveras i `pdf_page_readings` precis före OCR:en. **Gällande läsning
är textfilens sida**, inte `pdf_pages`-raden: äldre rader kan ha `text = NULL`
(tusentals i arkivet) och raden kan vara inaktuell, så `_archive_current`
kopierar raden bara när `markdown_is_fresh(rad, filens sida)`; annars arkiveras
filens sida (motorn `hel-fils-OCR` när raden saknas eller har `NULL`, annars
radens motor; Markdown/layout/poäng `NULL`). Ändra inte det — annars skriver
omskanningen över den enda kopian. Misslyckas eller avbryts OCR:en tas den nyss
skrivna historikraden bort (`db.delete_page_reading`). Återställning kräver inte
PDF:en (sidan kontrolleras mot textfilen), vägrar läsningar med `text = NULL`,
och en återställd `hel-fils-OCR`-läsning lämnar ingen `pdf_pages`-rad efter sig
(`db.delete_page_row`), så sidan inte stängs för Surya-sidoredo. OCR:en körs
som underprocess `src/ocr_pages.py --pages N --force` via `ctx.run_process` —
inte `run_ocr_pages` i processen, eftersom det är `ocr_pages.py` som har
SIGTERM-hanteraren som dödar Surya-workerns processgrupp. `--force` ger exitkod 1
om en angiven sida inte gick att läsa; rc 3 och övriga icke-noll-koder blir
`OperationFailed` med den gällande läsningen orörd. Efter OCR/återställning körs
`operations.ocr.merge_and_normalize` (delas med OCR-stegen) med `only_pages={page}` — bara den sidan slås in i textfilen, så en inaktuell grannrad aldrig skriver över en oarkiverad filsida — och, med omindexering,
`db.delete_ingest` + ingest av **bara det dokumentet** (`only_stems={stam}`, en intern
parameter utan CLI-flagga; föräldralös rensning hoppas då över) med registrets
standardvärden för `ingest` — ingest-raden tas bort eftersom en ny läsning kan ge samma
text men ny Markdown. Utan `only_stems` indexerade en omskanning om alla inaktuella filer
(8 235 efter en OCR-körning). `--restore-reading` är CLI-only och döljs i Admin via
`admin_ui.ADMIN_HIDDEN_PARAMS`; dokumentväljaren använder källan
`state:pdf_files` (alla dokument, inte bara de med per-sida-rader). Dokument vars
text `merge_wpu` raderat som sämre dubblett (`page_review.is_removed_duplicate`:
`tesseract_done_at` satt men ingen textfil) döljs i både Sidgranskningens och Admins
väljare, och `rescan-page` vägrar dem — `merge_one(create_missing=True)` hade annars
byggt en textfil av bara den omskannade sidan, en ofullständig dubblett i indexet.

**Massomskanning (`src/operations/rescan_pages.py`, `page_readings.py`, `llm_vision.py`)**:
`rescan-pages` skannar om alla sidor under `--threshold` (poäng ur `quality_pages`; bildsidor
och opoängsatta utelämnas) och är ett vanligt skrivande jobb. **Urvalsregeln som hindrar upprepning:**
en sida väljs inte om den redan lästs med samma motor (`pdf_pages.engine`); för `llm-vision` måste
även `engine_identity` (`llm-vision:<profil>:<modell>`) stämma, så en annan modell får läsa om.
För övriga motorer räknas inte identiteten — ett nytt Surya-bygge (llama-server-bygget i
identiteten) är **inte** en ny motor och väljer ingenting på nytt. Raderade dubbletter och dokument
vars PDF saknas väljs aldrig. `--max-pages` tar de sämsta sidorna först och `--dry-run` skriver
bara urvalet — det är kostnadsbromsen för `llm-vision`. **Behåll den bättre läsningen:** den gällande
läsningen arkiveras före OCR (samma `archive_current` som `rescan-page`); därefter jämförs ny och
gammal text med `page_readings.comparison_score` (normaliserad text, kvalitetspoäng utan hunspell).
En sämre, **lika bra** eller tom ny läsning som faktiskt skrevs förkastas — bara en strikt högre
poäng vinner. Oavgjort räknas inte som förbättring, eftersom en provkörning med `vision` "förbättrade"
20 av 20 sidor, men 15 var 0 mot 0 (kodlistor) och vision-texten var sämre än Suryas. Poängen är en
heuristik, inte ett facit, och får inte tolkas som att en motor är bättre. `--force` (Sidgranskningens
*Ersätt alltid*) hoppar över jämförelsen så den nya läsningen alltid blir gällande — den gamla
arkiveras som vanligt (`rescan`) — men urvalsregeln "redan läst med motorn" gäller ändå. Den förkastade läsningen lagras i historiken med skälet
**`rejected`** (visas i Sidgranskning som "underkänd vid jämförelse"; schemaversion 13) och den gamla
läsningen återställs. En kraschad eller avbruten läsning blir **inte** `rejected`: är
`pdf_pages`-raden oförändrad efter OCR räknas sidan som misslyckad — historikraden tas bort och den
gällande läsningen rörs inte. Vinner en `hel-fils-OCR`-läsning (sidan hade ingen
`pdf_pages`-rad) behåller sidan ändå en `pdf_pages`-rad med den motorn, så Full OCR:s Surya-redo
inte väljer den igen; raden får jämförelsepoängen (`reject_new_reading(fallback_score=…)`) när den
gamla läsningen saknade egen poäng, så Sidgranskning inte visar "–". **`llm-vision` är inte `llm`:** `llm` (`llm_correct.py`) rättar redan OCR:ad text
utan bild; `llm-vision` läser sidbilden (PNG, högst 2000 px längsta sida) via en OpenAI-kompatibel
profil (Claude stöds inte) och skickar bilden till profilens endpoint — extern tjänst om den inte är
localhost. Svarta fält märks av modellen med `[MASKAD]` där de står (ägarbeslut 2026-11-15:
modellen skrev annars egna `[svärtat]` på rätt ställe *och* pixeldetekteringen lade till lika många
`[MASKAD]` på ungefärliga ställen — dubbla markörer); `llm_vision.normalize_mask_markers` skriver om
modellens varianter och `apply_masks` infogar pixelblocken bara när modellen inte skrev någon markör. Profilen provas med en
provbild före körningen (`check_vision_profile`). Exitkod **4** (`EXIT_LLM_FATAL`: 401/402/403/429 efter
återförsök) avbryter resten av körningen på samma sätt som exitkod 3 för Surya (inga markeringar som
permanent fel); fem dokument i rad där varje sida misslyckas avbryter också. Sidor som PDFium inte
kan ladda läses ur en qpdf-lagad kopia (`pdf_repair.open_pdf`, används av `ocr_pages.render_pages`/
`render_page` och `page_review`; kopian är tillfällig och originalet ändras aldrig) — mönstret är ett
sidobjekt som är fritt i en äldre xref-sektion och återanvänds i en stegvis uppdatering, som qpdf
och poppler läser men PDFium inte. Går sidan inte att ladda ens så (eller saknas qpdf)
(`page_review.unloadable_pages`, kontrolleras före OCR:en) hoppas den över med en varning och
räknas varken som misslyckad, i slutkoden eller mot femgränsen — en trasig PDF får aldrig stoppa
körningen eller ge exitkod 1. Kontrollen körs under `_PDFIUM_LOCK` eftersom dokumenten går i
parallella trådar för `llm-vision` och PDFium inte är trådsäkert. Dokument körs parallellt
(`--jobs`, standard 4) bara för `llm-vision`, som är nätverksbunden; övriga motorer tar ett i taget.
Kvalitetspoängen räknas om för de berörda dokumenten även med `--no-reindex`, annars ligger de gamla
poängen kvar och sidorna väljs om — även efter ett avbrott (`OperationCancelled`: bara kvalitet,
ingen omindexering, med `ctx.without_cancellation()` eftersom kvalitetssteget annars stoppar på det
redan begärda avbrottet). `llm_vision` gör upp till fem försök per sida vid 429/5xx/nätfel (väntan
2, 4, 8, 16 s, eller ett numeriskt `Retry-After` kapat till 60 s) innan 429 blir fatalt.
`markdown_to_text` tar bara bort Markdown-syntax utan eget textinnehåll (`#`, `>`, `**`/`__`,
tabellstreck och avgränsarrader) — punktnummer (`12.`, `2)`) och listtecken är arkivets text och
står kvar, eftersom den rena texten indexeras, citeras och poängsätts. Admin kräver en bekräftelse
(`confirmation` i registret) före start av `rescan-pages`. `rescan-page` har dessutom en valfri
`--profile` (bara för `llm-vision`, ignoreras annars); Sidgranskning visar en profilrullista
(`llm_vision.vision_profile_names`: Admins profilkatalog avsmalnad till OpenAI-kompatibla profiler)
när `llm-vision` väljs och spärrar *Skanna om sidan* när ingen sådan profil finns.
**Sidgranskningens poäng** är `quality_pages` (via `db.get_quality_page`), inte
`pdf_pages.score` (OCR-tidens poäng, som skilde sig för var tredje sida och saknas för
`hel-fils-OCR`-sidor, som därför alltid visade "–"). `rescan-page` kör därför
`page_readings.rescore_documents` (delas med `rescan-pages`) efter varje omskanning och
återställning — annars visade sidan den gamla läsningens poäng.
**Dokumentläget (`--pdf-stem`)**: `rescan-pages` med en stam väljer alla sidor 1…N i dokumentet
(`select_document_pages`) — tröskel och källa gäller inte, men regeln "redan läst med motorn"
(`db.page_read_with`, även historik och underkända läsningar) gör det, så en upprepad omskanning
med samma motor bara tar återstående sidor; `--max-pages` (efter bortvalet) och `--dry-run` gäller, och jämförelsen per sida är densamma. En raderad dubblett eller
saknad PDF ger `OperationFailed` före skrivning. Sidgranskningens *Skanna om hela dokumentet*
startar det (`DOC_OPERATION`); med `llm-vision` krävs en bekräftelse med sidantalet, och
`_rescan_target` ger `(stem, None)` för ett dokumentjobb så att statusen visas på alla sidor.
Bekräftelsens nyckel bär stam, sidantal, motor och profil och rensas när jobbet startar — annars
följde en ikryssad ruta med till ett annat, större dokument (Streamlit behåller en nycklad
kryssruta när etiketten ändras).

**Sidgranskningens statusfragment (`src/pages/9_Sidgranskning.py`)**: sidans långlivade `state_conn()` används bara i sidkörningen. `st.fragment(run_every=2)` kan köras på en annan tråd, så slutstatusen läses med en egen `db.connect()` som stängs i `finally` i samma anrop och tråd; `check_same_thread` är kvar på. Lägg aldrig tillbaka den fångade anslutningen i fragmentet — det ger `sqlite3.ProgrammingError` när jobbet avslutas.

**Pipeline-resume (`scripts/run_pipeline.py`)**: OCR- och ingest-stegen körs alltid, även när download inte hittade nya PDF:er. Stegen är idempotenta och detta gör att en tidigare avbruten körning kan slutföras.

## Common Gotchas

1. **Beroendepinning**: `sentence-transformers<5` och `transformers<5` är avsiktligt pinnade — v5 bryter cross-encoder och AutoProcessor. `mcp<2` pinnas uttryckligen (2.x döpte om `FastMCP`, som `rag/mcp_server.py` importerar; `claude-agent-sdk` tillåter annars 2.x). `pyarrow<27`: först 26 har hjul för Python 3.15, äldre tak tvingar fram ett källkodsbygge som misslyckas. Installera alltid med `install.py` — `uv sync`/`pip install -e .` hoppar över extran `web`, och en uv-venv saknar pip (skriptet kör då `ensurepip` och använder `python -m pip`).
2. **text-layer ≠ bra kvalitet**: Vissa PDF:er har gammal OCR-skräp inbäddad. Sortera på score, inte källa.
3. **Surya-prestanda**: ~30–100 s/sida vs ~1 s/sida för Tesseract. Körs bara på sidor under threshold.
4. **FTS kräver tantivy**: Saknas det faller hybrid-sökning tillbaka på vektor-only.
5. **OAuth vs API**: `CLAUDE_CODE_OAUTH_TOKEN` räknas mot Pro/Max-prenumerationen; `ANTHROPIC_API_KEY` drar API-credits.
6. **SQLite WAL-filer**: `generated/db/state.db-wal` och `-shm` är normala WAL-filer och syncas vid checkpoint. Säkerhetskopiera alla tre samtidigt.
7. **Kartor kräver nät för bakgrundsrutor**: folium-markörer och spår renderas även offline, men OSM-bakgrunden kräver internet.
8. **Ändringar i importerade moduler kräver omstart av Streamlit**: en rerun kör
   om `src/Utredning.py` från disk, men `prompts.py`, `mcp_server.py` och övriga
   importerade moduler ligger kvar i `sys.modules` från första importen — en
   pågående server kör alltså gamla promptar och gamla verktyg tills processen
   startas om. Starta om `./web.sh` innan du felsöker uteblivet webbsök.
9. **Neo4j-tester**: märkta `@pytest.mark.neo4j`, kör bara mot en tom testdatabas via `NEO4J_TEST_URI` (fixturen `neo4j_session` vägrar en databas med noder och rensar efteråt). Använd aldrig `bolt://localhost:7687` lokalt — det är din riktiga graf; lokalt används en testcontainer på port 17687 (se `docs/teknisk-referens.md`). CI:s port 7687 är en tillfällig tjänstecontainer och inte din graf. CI sätter `PALME_REQUIRE_NEO4J_TESTS=1` så de aldrig hoppas över tyst.

<!-- gortex:communities:start -->
## Community Skills

| Area | Description | Explore |
|------|-------------|---------|
| Tests 9 Dirs Append | 660 symbols | `analyze(operation:"communities", id:"community-176")` |
| 7 Dirs | 404 symbols | `analyze(operation:"communities", id:"community-232")` |
| Tests 4 Dirs Log | 381 symbols | `analyze(operation:"communities", id:"community-220")` |
| Tests 6 Dirs | 367 symbols | `analyze(operation:"communities", id:"community-229")` |
| Tests 9 Dirs Join | 278 symbols | `analyze(operation:"communities", id:"community-397")` |
| Tests 3 Dirs Parse Page | 254 symbols | `analyze(operation:"communities", id:"community-398")` |
| Tests 5 Dirs | 185 symbols | `analyze(operation:"communities", id:"community-190")` |
| Graph 5 Dirs | 148 symbols | `analyze(operation:"communities", id:"community-221")` |
| Tests 2 Dirs Pdf Doc | 139 symbols | `analyze(operation:"communities", id:"community-534")` |
| Tests 7 Dirs | 126 symbols | `analyze(operation:"communities", id:"community-294")` |
| Tests Run | 124 symbols | `analyze(operation:"communities", id:"community-568")` |
| Ontologi 1 Dirs Obs | 116 symbols | `analyze(operation:"communities", id:"community-475")` |
| Tests 4 Dirs Pytest | 107 symbols | `analyze(operation:"communities", id:"community-477")` |
| Tests 1 Dirs Run | 103 symbols | `analyze(operation:"communities", id:"community-531")` |
| Tests 4 Dirs Layoutblock | 97 symbols | `analyze(operation:"communities", id:"community-258")` |
| Db 2 Dirs Kor | 95 symbols | `analyze(operation:"communities", id:"community-540")` |
| Tests 4 Dirs Run | 92 symbols | `analyze(operation:"communities", id:"community-462")` |
| 3 Dirs Process One | 91 symbols | `analyze(operation:"communities", id:"community-447")` |
| 3 Dirs Patch | 90 symbols | `analyze(operation:"communities", id:"community-424")` |
| Operations 4 Dirs Get | 83 symbols | `analyze(operation:"communities", id:"community-223")` |

<!-- gortex:communities:end -->
