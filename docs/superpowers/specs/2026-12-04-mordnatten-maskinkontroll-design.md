# Maskinkontroll och guidad granskning i Mordnatten

Datum: 2026-12-04 · Status: utkast för ägarens godkännande

## Syfte

Granskningen av Mordnattens observationer är i dag helt manuell och svår att
överblicka: fyra jämbördiga vyer (Översikt, Identiteter, Granskningskö,
Stickprov) utan anvisning om var man börjar, vad som är kvar eller vad nästa
steg är. Ägaren vill automatisera så mycket som möjligt och göra det som blir
kvar åt människan smidigt.

Två delar:

1. **Maskinkontroll** — en ny operation låter regler och en andra LLM-modell
   kontrollera ogranskade observationer mot källsidan. Klarar en observation
   alla kontroller får den statusen `maskinkontrollerad`. Resten hamnar i
   människans kö med maskinens förslag och skäl.
2. **Guidad granskning** — Granskningskö och Stickprov ersätts av en vy
   *Granskning* med tre steg: ① Förbered, ② Granska, ③ Kontrollera kvalitet.

## Beslut som ägaren fattat

- **`maskinkontrollerad` är en egen status** (väg B), skild från `ogranskad`
  och från människans `godkänd`/`rättad`/`avvisad`. Den får aldrig läsas som
  mänskligt granskad.
- **Kontrollen är regler plus en andra modell** (inte enbart regler).
- **Maskinens beslut lagras i state.db och projiceras till grafen** (1a),
  enligt samma mönster som råsvaren i `ontology_extractions`.
- **Gränssnittet blir en guidad vy** (2a); Översikt och Identiteter blir kvar.
- **Identitetskopplingar (`SAMMA_PERSON`) automatiseras inte.**

## Mål

- Färre observationer kräver mänsklig granskning; de som gör det kommer med
  maskinens förslag och motivering.
- Det syns alltid vad som är kvar, vad maskinen gjort och vad nästa steg är.
- Maskinens felandel mäts löpande och automatiken stängs av när den blir för
  hög.
- Allt maskinen gör går att spåra (modell, profil, schemaversion, skäl) och
  ångra.

## Icke-mål

- Grafgranskningen på Graf-sidan (`graph/review*.py`) ändras inte.
- Identitetsgranskningen (`ontologi/identity_review.py`) automatiseras inte;
  vyn Identiteter behålls som den är.
- Maskinen rättar aldrig värden (sätter aldrig `rättad`) och avvisar aldrig
  (sätter aldrig `avvisad`). Den sätter bara `maskinkontrollerad` eller lämnar
  `ogranskad` med ett förslag.
- `KAN_VARA`-kanter granskas inte automatiskt; deras status rörs inte.

## Anti-mål (misslyckande även om det fungerar tekniskt)

- `maskinkontrollerad` behandlas någonstans som `godkänd` — i
  `bara_granskade`, i prompten, i tidslinjens markering eller i säkerhetskopian.
- Maskinen skriver över ett mänskligt beslut.
- Ett fel (nätverk, avklippt svar, okänd profil) leder tyst till
  `maskinkontrollerad` eller tyst till att inget händer.
- Samma modell som extraherade får kontrollera sig själv.

## Nuläge (relevant kod)

- Statusar: `ogranskad`, `godkänd`, `rättad`, `avvisad`, `inaktuell`. Ingen
  central definition — mängderna är kopierade i `review.py:19`
  (`GRANSKNINGSSTATUS`), `view.py:11` (`AKTIVA_STATUS`), `queries.py:10`
  (`_GILTIGA_STATUSAR`) och Cypher på `:14-15`, `review_queue.py:6`,
  `review_sample_ui.py:18` (`_BEDOMDA`), `backup.py:23` (`_STATUS`),
  `graph_tools.py:191`, `graph/viz.py:204,213`, `run.py:61`
  (`_GRANSKADE_CYPHER`), `load_graph.py:98,115`.
- Statusskrivning: `review._reviewed` (sätter `status`, `granskad_at`).
- Extraktion: `ontologi/run.py` (`Deps`, `_resolve_profile`, `_extract` med
  `asyncio.Semaphore(jobs)`, `LlmFatal`, `LlmTruncated`), `ontologi/llm.call_page`,
  operationen `extract-mordnatten` i `operations/registry.py:434` och
  `operations/adapters.py:240`.
- Observationens id innehåller extraktionens hash
  (`load_graph.observation_id`), så en ny extraktion ger nya id:n.
- `load_graph.write_page` tar bort `ogranskad`-observationer med annan hash och
  markerar övriga (allt som inte är `ogranskad`) som `inaktuell`.
- `run._GRANSKADE_CYPHER` räknar en sida som granskad om någon observation har
  `status <> 'ogranskad'`.
- Senaste migrering i `src/db/_schema.py`: 17.

## Del 1: Maskinkontroll

### Statusmodell

- Ny status `maskinkontrollerad`. Den är **aktiv** (räknas i tidslinje, karta,
  motsägelser) men **inte mänskligt granskad**.
- Statusmängderna samlas i en modul (`ontologi/status.py`): `AKTIVA`,
  `MANSKLIGT_GRANSKADE` (`godkänd`, `rättad`, `avvisad`), `MASKIN`
  (`maskinkontrollerad`) m.fl. Alla ställen i listan ovan använder den
  (Cypher får listan som parameter). Ett test kräver att ingen annan modul
  hårdkodar statussträngarna.
- **Omextraktion:** `maskinkontrollerad` behandlas som `ogranskad` i
  `load_graph.write_page` (tas bort vid ny hash, blir inte `inaktuell`) och i
  `run._GRANSKADE_CYPHER` (en sida med bara maskinkontrollerade observationer
  är inte granskad och får extraheras om). Skäl: maskinens beslut gäller en
  viss extraktion och följer inte med till en ny.
- Människans beslut via `review.py` fungerar på `maskinkontrollerad` precis
  som på `ogranskad` och går alltid före.

### Lagring (migrering 18)

Ny tabell `ontology_verifications`, SQL i `src/db/` (re-export i
`db/__init__.py`):

| kolumn | innehåll |
|---|---|
| `observation_id` | grafens id (innehåller extraktionens hash) |
| `pdf_stem`, `sida`, `text_hash` | sidans identitet och textversion |
| `extraction_schemaversion` | extraktionens schemaversion |
| `verify_version` | kontrollens version (prompt + regler), höjs vid ändring |
| `profile`, `model` | den kontrollerande profilen och modellen |
| `rules_json` | utfall per regel |
| `verdict_json` | modellens utfall per fält + motivering + ev. förslag |
| `outcome` | `maskinkontrollerad` eller `till_granskning` |
| `reasons` | kort text: varför posten gick till granskning |
| `cost_usd` | om känd |
| `verified_at` | tid |

Primärnyckel: (`observation_id`, `verify_version`). En senare körning med samma
version hoppar över posten. Ett avklippt eller ogiltigt svar sparas **inte**
(samma princip som extraktionen) men räknas i en felräknare så att posten inte
väljs om i all oändlighet (tak två försök, som `selection.MAX_FORSOK`).

### Urval

En observation väljs om den
- har status `ogranskad` i grafen,
- har sin sidas nuvarande `text_hash` (oförändrad text),
- saknar rad för aktuell `verify_version`,
- inte har nått felräknarens tak.

`--force` kör om poster som redan har en rad (ny modell utan versionshöjning).
`--max-observations` och `--dry-run` (antal + kostnadsuppskattning ur
profilens priser, annars `kostnad okänd`) som i `extract-mordnatten`.

### Kontrollerna

En observation blir `maskinkontrollerad` bara om **alla** kontroller går igenom:

**Regler (deterministiska, utan LLM):**
1. `utdrag` står på sidan (normaliserad jämförelse, samma som `parse_response`).
2. Observationen ingår inte i någon motsägelse (`queries.find_contradictions`
   mot aktiva observationer).
3. `osakerhet` är tom (modellen markerade ingen osäkerhet).
4. Har observationen en tid ska tiden gå att hitta i utdraget eller på sidan
   (klockslag i formerna `23.21`, `23:21`, `kl 2321` m.fl.). En tid som bara
   kan härledas ("kvart över elva") klarar inte regeln — den går till
   granskning med modellens bedömning som förslag.
5. Plats: om observationen har en plats ska platsnamnet eller ett alias ur
   platsregistret stå i utdraget.
6. Vittnet är inte en `MaskadUppgift` med `roll` som saknas på sidan (redan
   kontrollerat i extraktionen; regeln är ett skyddsnät).

**Andra modellen:** får sidtexten, utdraget och observationens tolkade fält
(tid, händelse, plats, observerade personer, signalement) och svarar i JSON
per fält: `stämmer` / `stämmer_inte` / `kan_inte_avgöra`, en kort motivering
med citat ur sidan, och vid `stämmer_inte` ett föreslaget värde. Alla fält
måste vara `stämmer` för `maskinkontrollerad`. Svaret valideras: ett citat i
motiveringen som inte står på sidan gör fältet till `kan_inte_avgöra`.

Regler körs först; en post som faller på en regel skickas ändå till modellen
så att människan får ett förslag.

### Den andra modellen

- Profilen anges med `--profile` och löses som i `run._resolve_profile`
  (okänd profil, fel backend eller saknad nyckel → `OperationFailed` före alla
  anrop).
- **Modellen får inte vara samma som extraherade observationen**
  (`ontology_extractions.model`). Sådana poster hoppas över med en varning och
  räknas i summeringen; finns ingen annan modell avbryts körningen med ett
  begripligt fel.
- Parallellitet, `LlmFatal`, `LlmTruncated` och slutorsakskontroll som i
  `run._extract`. LLM injiceras via `Deps` så testerna aldrig når nätet.
- Kostnaden bokförs inte i `llm_usage` (som övriga bakgrundsjobb) men sparas
  per rad och summeras i loggen och i steg ①.

### Projektion till grafen

Efter varje sparad rad (och vid `--load-only`) sätts `status =
'maskinkontrollerad'` och `maskinkontrollerad_at` på observationen **bara om**
den fortfarande är `ogranskad` — villkoret ligger i samma Cypher-sats så att
ett samtidigt mänskligt beslut aldrig skrivs över. `--load-only` i
`extract-mordnatten` projicerar också sparade kontroller efter inläsningen, så
en ombyggd graf får tillbaka statusen utan nya LLM-anrop. Neo4j nere → raderna
ligger kvar, varning, exitkod 0 (som extraktionen).

### Spärren (felandel)

- Steg ③ drar stickprov även ur `maskinkontrollerad`. Människans beslut på en
  sådan post räknas: `godkänd` = rätt, `rättad`/`avvisad` = fel.
- Felandelen räknas per (`model`, `verify_version`). Når den
  `--max-error-rate` (standard 0,05) med minst `--min-judged` (standard 20)
  bedömda poster vägrar operationen att sätta nya `maskinkontrollerad` för den
  kombinationen: kontrollerna körs och sparas men får `outcome =
  till_granskning` med skälet "spärrad: felandel X %". Steg ① visar spärren
  tydligt.
- **Redan satta poster ligger kvar när spärren slår till** (ägarbeslut). Steg
  ① visar då en tydlig varning för kombinationen (felandel, antal bedömda,
  antal berörda poster) med knappen **Återkalla alla från den här modellen**.
  Knappen kräver en bekräftelse med antalet och startar
  `verify-mordnatten --revert --model <m> --verify-version <v>` som
  bakgrundsjobb. Återkallningen sätter tillbaka alla `maskinkontrollerad` från
  kombinationen till `ogranskad` och märker raderna som återkallade, så att de
  inte projiceras igen vid `--load-only`. Mänskliga beslut rörs inte.
  `--revert`-flaggorna döljs i Admin-formuläret (`ADMIN_HIDDEN_PARAMS`) och nås
  bara via knappen i steg ① eller via CLI:t.

### Nedströms

- `queries.py`, `view.py`, `graph_tools.py`, `graph/viz.py`, `tool_text.py`:
  `maskinkontrollerad` räknas som aktiv. Tidslinjen ritar den med en egen
  markering (inte vit som `ogranskad`, inte fylld som `godkänd`).
- `bara_granskade` i `queries.py`, `mcp_server.timeline`,
  `mcp_server.find_contradictions` och `Utredning.OPENAI_TOOLS` betyder
  fortsatt **mänskligt** granskade (`godkänd`, `rättad`). Verktygstexterna
  visar `status: maskinkontrollerad`.
- `prompts.py` (MCP-prompten) och skrivhjälpen i `admin_ui.py` förklarar
  statusen: kontrollerad av regler och en andra modell, inte av människa.
- `backup.py` exporterar inte `maskinkontrollerad` (den återskapas ur
  state.db) men får inte heller vägra den vid validering.

## Del 2: Guidad granskning

Mordnattens segmenterade kontroll får vyerna **Översikt**, **Granskning**,
**Identiteter**. Granskningskö och Stickprov blir steg i Granskning.

```
Mordnatten · Granskning
① Förbered   ② Granska   ③ Kontrollera kvalitet
────────────────────────────────────────────────────────────
Ogranskade: 87 · Maskinkontrollerade: 412 · Spärr: av · Nästa steg: ②
```

Statusraden visas överst i alla tre steg och föreslår nästa steg (finns
okontrollerade observationer → ①; finns poster i kön → ②; finns
maskinkontrollerade utan stickprov → ③).

### ① Förbered

- Antal ogranskade, okontrollerade, maskinkontrollerade och till granskning.
- Profilval (bara profiler vars modell skiljer sig från extraktionens) och
  knappen **Uppskatta kostnad** (startar `--dry-run`) och **Kör
  maskinkontroll** (startar bakgrundsjobbet via samma registry som Admin).
  Pågående jobb visas med status.
- Spärrens läge per modell.

### ② Granska — en post i taget

- Kön byggs av `review_queue.build_queue` utökad med skälet
  `maskinförslag` (posten föll på en kontroll). Ordning: motsägelse,
  citerad, maskinförslag, osäkerhet, oklar attribution.
- Filter (händelse, anledning) ligger i en hopfällbar rad och har `key` +
  spegling (`_sparad`) så att de överlever vybyten.
- Kortet visar: källsidan med `utdrag` markerat, observationens fält,
  maskinens utfall per fält (✓/✗/?) med motivering och föreslaget värde.
- Knappar: **Godkänn**, **Godkänn förslaget** (när maskinen föreslagit ett
  värde: sätter `rättad` med det värdet via `review.correct_observation`),
  **Rätta…** (öppnar dagens rättningsformulär), **Avvisa**, **Hoppa över**.
  Efter ett beslut visas nästa post direkt.
- Motsägelser visas sida vid sida (A och B med skälet överst) och båda kan
  avgöras i samma kort.
- Citerade sidor ingår i kön (skälet `citerad`); den separata rutan
  "Citerade sidor med flera observationer" tas bort.
- Räknare: "Post 3 av 47".

### ③ Kontrollera kvalitet

- Dagens stickprov (`review_sample`/`review_sample_ui`) med ett nytt stratum:
  slumpurval ur `maskinkontrollerad`.
- Felandel per (modell, kontrollversion) med antal bedömda och spärrens gräns.

## Operation och ytor

Ny operation `verify-mordnatten` i samma ändring som:
`src/operations/registry.py`, `scripts/verify_mordnatten.py`,
`./verify_mordnatten.sh`, `OPERATION_HELP`/`FORM_LAYOUT` i `admin_ui.py` (en
hjälp-punkt per fält). Parametrar: `--profile`, `--jobs` (standard 4),
`--max-observations`, `--dry-run`, `--force`, `--max-error-rate`,
`--min-judged`, `--load-only`, `--revert`/`--model`/`--verify-version`
(dolda i Admin-formuläret via `ADMIN_HIDDEN_PARAMS`; återkallningen nås via knappen i steg ①).

Loggning enligt AGENTS.md: debugrad per hoppad post med skäl (samma modell,
ändrad text, redan kontrollerad), summering per körning (antal per utfall,
kostnad, spärrstatus), `errors_log` för fel per post.

## Dokumentation

`docs/teknisk-referens.md` (operation, tabell, status, spärr), `AGENTS.md`
(statusmodellen, att `maskinkontrollerad` aldrig är mänskligt granskad,
omextraktionsregeln, spärren), `docs/kom-igang.md` om granskningsflödet nämns
där.

## Tester

- Statusmodulen: ingen hårdkodad statussträng utanför `ontologi/status.py`.
- Regler: varje regel med träff och miss; tidsformer.
- Kontrollkörningen med injicerad LLM: samma modell hoppas över, avklippt svar
  sparas inte, `LlmFatal` stoppar, påhittat citat ger `kan_inte_avgöra`.
- Projektion: mänskligt beslut skrivs aldrig över; `--load-only` återställer.
- Omextraktion: maskinkontrollerad tas bort vid ny hash och blockerar inte.
- Spärren: når gränsen → `till_granskning`; under `min_judged` → ingen spärr.
- `bara_granskade` utesluter `maskinkontrollerad` (även MCP-verktygen).
- UI (AppTest): stegen, statusraden, nästa post efter beslut, filter
  överlever vybyte.
- Neo4j-tester märkta `@pytest.mark.neo4j`.

## Tillvägagångssätt som övervägdes

**Var maskinbesluten lagras**
- *a) state.db + projektion till grafen (vald).* Överlever ombyggnad med
  `--load-only` utan nya kostnader och ger historik för felandelen.
- *b) Bara i grafen.* Enklare men förlorar allt vid ombyggnad och saknar
  underlag för spärren.

**Gränssnitt**
- *a) Guidad vy med tre steg (vald).* Löser grundproblemet att det är oklart
  hur man går tillväga.
- *b) Stegvisa förbättringar av befintliga vyer.* Mindre risk men behåller
  fyra jämbördiga vyer utan väg.

**Automatiseringsgrad**
- A) Maskinen föreslår, människan bekräftar i grupp. B) Egen status
  `maskinkontrollerad` (vald). C) Maskinen sätter `godkänd` (avråddes: suddar
  ut skillnaden mellan kontrollerat och tolkat).

## Mina val (ägaren kan ändra)

- Maskinkontrollerade observationer följer inte med till en ny extraktion.
- `bara_granskade` utesluter `maskinkontrollerad`.
- Spärrgräns 5 % med minst 20 bedömda; före 20 bedömda finns ingen spärr.
- Regeln om tid kräver att klockslaget står ordagrant.
- Maskinen avvisar aldrig — även när modellen säger `stämmer_inte` på alla
  fält går posten till människan.
- Kontrollens kostnad bokförs inte i `llm_usage`.
- **Förslagens form:** modellen får händelselistan och platsregistret (id +
  namn) och föreslår tid som klockslag, händelse och plats som id. Bara de
  tre fälten får knappen **Godkänn förslaget** (via
  `review.correct_observation`). Ett platsförslag utanför registret och
  förslag för personer/signalement visas som text; människan använder
  **Rätta…**. Ett föreslaget id som inte finns i listorna förkastas vid
  valideringen.
- **Felandelen räknas bara på stickprov:** endast beslut på observationer
  som dragits i stratumet `maskinkontrollerad` (urvalsfilen visar vilka)
  räknas, så att urvalet förblir slumpmässigt. Beslut fattade i andra vyer
  räknas inte. `rättad` på vilket fält som helst räknas som fel
  (konservativt).
- **Stratumet är sidbaserat** som dagens stickprov: det väljer sidor med
  minst en maskinkontrollerad observation, men bara de observationerna räknas
  i felandelen. Urvalsfilens format utökas med deras id:n.
- **Senare motsägelser:** en maskinkontrollerad observation som senare
  hamnar i en motsägelse behåller statusen men tas med i kön i ② med skälet
  `motsägelse` (kön tar då med `maskinkontrollerad`, inte bara `ogranskad`).
- **Samma modell:** jämförelsen görs på modell-id efter att
  leverantörsprefix (`deepseek/`, `openai/` …) tagits bort och gemener
  använts. En annan storlek i samma familj räknas som en annan modell.
- **Kön i ②** innehåller bara poster med ett skäl. Okontrollerade ogranskade
  poster utan skäl räknas i statusraden och leder till steg ①.

## Kvar åt byggaren

- Exakt prompt och JSON-schema för den andra modellen (i
  `data/ontologi/`, versionerad via `verify_version`).
- Normaliseringen av klockslag i regel 4.
- Hur markeringen av `utdrag` i sidtexten görs i Streamlit.
- Uppdelning av `7_Mordnatten.py` i hjälpmoduler (förslagsvis
  `ontologi/review_flow_ui.py`).
