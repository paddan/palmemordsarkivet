# Teknisk referens

[← Översikt](../README.md) · [Kom igång](kom-igang.md)

Detaljerad dokumentation av alla pipeline-steg, flaggor och delsystem. För en
snabbstart, se [Kom igång](kom-igang.md).

## State-databas (`generated/db/state.db`)

Alla pipeline-markörer och status lagras i SQLite (`generated/db/state.db`).
Inspektera med t.ex. `sqlite3 generated/db/state.db`. Tabellerna:

- `downloads` — palmemordsarkivet- och wpu-nedladdningar (Drive-ID eller URL, sha1 där det finns, filename, bytes)
- `pdf_files` — per-PDF-status (redaction_checked_at, merged_at, normalized_at, text_mtime, tesseract_done_at, tesseract_failed, tesseract_blacklisted_at, surya_failed_at)
- `pdf_pages` — per-sida OCR-resultat (text, engine, score; för motorn `surya-layout` även `markdown` — `NULL` för tom sida —, `layout_json` med blocklayouten — `{"dpi": N, "blocks": [...]}`, där `dpi` är upplösningen sidbilden faktiskt renderades i; rader från före renderingstaket är en ren blocklista och läses som 300 dpi — och `engine_identity` med workerns `--identity`-svar). Äldre rader kan ha `text = NULL` (markörer); då är sidan i `generated/text/<stem>.txt` den gällande läsningen
- `pdf_page_readings` — historik över tidigare läsningar av en sida (motor, text, Markdown, layout, motoridentitet, poäng, `reason` = `rescan`/`restore`/`rejected`; `rejected` = en ny läsning som underkändes vid jämförelse). `rescan-page` sparar den gällande läsningen här innan den skrivs över, så att en sämre omskanning kan återställas
- `quality` / `quality_pages` — kvalitetspoäng per fil och sida
- `ingest` — vad som indexerats i LanceDB och med vilken text_mtime
- `document_meta` — dokumentmetadata tolkad ur filnamnen (en rad per stam): `arkiv` (`palme`/`wpu`), `nr`, `titel`, `bestallt`, `upplagt`, `anmarkning`, `antal_sidor`, `dokumentdatum`, `uppslag_json` och `hanvisningar_json` (JSON-listor), `avkortat` och `updated_at` ("senast uppdaterad av ingest" — skrivs om för alla rader vid varje ingest, inte "senast ändrad"). Fylls av ingest ur filnamnen och är ren tolkning — ingen källtext lagras. Överblivna rader rensas med `prune_document_meta`
- `ontology_failures` — avklippta extraktionsförsök per stam och sida: `text_hash`, `schemaversion`, `model`, `reason`, `attempts` (räknas om från 1 när texten, schemaversionen eller händelsefingeravtrycket `handelser_fp` ändrats) och `last_at`. Används av urvalet för att sluta betala för sidor där modellen fastnar i en upprepning.
- `ontology_extractions` — rå modellutdata för ontologi-extraktionen (en rad per stam och sida): `text_hash` (sha256 av den normaliserade sidtexten), `schemaversion` och `handelser_fp` (sha256 över ankarhändelsernas id, namn och beskrivning — inte tider eller belägg; migration 18) avgör om sidan behöver extraheras om, så ändrade händelsenamn väljer om ogranskade sidor automatiskt (granskade bara med `--force`), `profile`/`model`, `raw` (modellens svar), `parsed_json` (tolkat svar), `n_observationer` och `extracted_at`. Sidurvalet görs av den rena `ontologi.selection.select_pages`
- `ontology_verifications` — maskinkontrollen av mordnattens observationer (migration 19), en rad per observation och `verify_version`: `observation_id`, `pdf_stem`, `sida`, `text_hash`, `extraction_schemaversion`, `profile`/`model`, `rules_json` (utfall per regel), `verdict_json` (utfall per fält med motivering, citat och förslag), `outcome` (`maskinkontrollerad` eller `till_granskning`), `reasons`, `cost_usd` och `verified_at`. `revoked_at` är satt när en återkallning tagit tillbaka kontrollen; en ny kontroll nollställer den.
- `ontology_verification_failures` — avklippta eller ogiltiga kontrollförsök per observation och `verify_version` (`model`, `reason`, `attempts`, `last_at`). Efter två försök (`MAX_FORSOK`) väljs posten inte om.
- `ontology_verification_samples` — stickprovsdragningar: en rad per observation och frö med `model`, `verify_version` och `drawn_at`. Felandelen räknas bara på observationer som finns här.
- `llm_corrections` — vilka sidor som LLM-korrigerats
- `translations` — svenska översättningar av sidor på andra språk (migration 20): `text_key` (sha256 av sidtexten utan blanksteg och skiftläge), `language`, `status` (`ok`/`rejected`), `text`, `reason` (varför svaret underkändes), `profile`/`model` och `created_at`. Nyckeln är texten, inte sidan: kopior delar översättning, och en sida som får ny text saknar översättning tills nästa körning
- `unmask_targets`, `unmask_runs`, `unmask_results`, `unmask_suggestions`, `unmask_evidence` — omaskningens hypoteslager (migration 21). Mål är `[MASKAD]`-förekomster per dokument, sida och index med sidhash, sammanhang och `active`; körningar bokför profil, modell, promptversion, parametrar, antal och kostnad; resultat bokför `forslag`/`inga_forslag`/`fel` med fingeravtryck; förslag har `varde`, kategori, säkerhet, motivering och status `pending`/`accepted`/`rejected`/`superseded`; belägg är `arkiv` (source, sida, citat) eller `webb` (url, titel, utdrag). Ingen av tabellerna läses av RAG/MCP eller skrivs tillbaka till källtexten
- `wpu_decisions` — vilka wpu-stems `merge_wpu` redan fattat beslut för
- `doc_entities` — extraherade entiteter/relationer per sida (kunskapsgrafen)
- `casebook_entries` — sparade fråga/svar-spår från webgränssnittets utredningspärm
- `source_bookmarks` — bokmärkta källor från källlistorna i webgränssnittet
- `source_annotations` — utredarens fritextanteckningar knutna till en källa/sida (flera per källa tillåts)
- `map_places` — äldre platskatalog som behålls vid migration 17
- `llm_usage` — ackumulerade token och kostnader per LLM-profil (en rad per profil, `calls`/`input_tokens`/`output_tokens`/`cache_hit_tokens`/`cost_usd`/`cost_partial`/`last_model`). Räknas upp av Utredningssidans anrop och av omaskningen, och visas både i sidofältet och i Admin → LLM-profiler

Schemat är versionsstyrt i `src/db/_schema.py`. `init_schema(conn)` skapar en färsk
databas direkt, migrerar äldre databaser via pending migrations och skriver
aktuell version både till tabellen `schema_version` och `PRAGMA user_version`.
Om databasen har högre version än koden stödjer avbryts initieringen med fel,
så äldre kod inte tyst skriver mot ett nyare schema.

**Livscykel:** radera inte `generated/db/state.db` mitt under en pågående
pipeline-körning — befintliga processer fortsätter skriva mot den unlinkade inoden
medan nya processer skapar en tom db, vilket ger inkonsekvent state.
Om databasen däremot saknas när `scripts/ingest.py` startar identifieras befintliga
LanceDB-källor och ersätts i stället för att dupliceras.

## Vad install.py gör

`scripts/install.py` sköter pipeline- och webgränssnittsberoendena via Homebrew och pip:

- `ocrmypdf`, `tesseract-lang`, `poppler`, `qpdf`, `unpaper`, `hunspell` via brew
- sv_SE-ordlista till `~/Library/Spelling/` (för kvalitetspoängen): länkad från brews hunspell om den finns där, annars hämtad från LibreOffices ordlistor (LGPL-3, pinnad commit `SV_DICTIONARY_COMMIT`); båda filerna skrivs först när båda hämtats
- `.venv/` skapas med den nyaste Python ≥ 3.11 som finns i `PATH` (`python3`, `python3.11`–`python3.30`)
- `.venv/` med `pip install -e .[web,graph]` (bl.a. Streamlit, `folium` och `streamlit-folium`)
- en befintlig `.venv/` återanvänds; saknar den pip (t.ex. skapad av `uv venv`/`uv sync`, som bara installerar grundberoendena) körs först `python -m ensurepip --upgrade`, och paketen installeras med `.venv/bin/python -m pip`; kör en befintlig `.venv/` äldre Python än den nyaste skrivs en uppmaning att ta bort den och köra om
- med `--dev`: `.venv/` med `pip install -e '.[dev,web,graph]'` (utan `--dev` `web,graph`) så `.venv/bin/python scripts/test.py --static` även kan köra `ruff` och `mypy`
- skapar en tom `chunks`-tabell i `generated/lancedb/` om den saknas (`ingest.ensure_table`), så att `./web.sh` startar direkt; en befintlig tabell rörs inte och ingest fyller den tomma tabellen som vanligt
- påminner till sist om LLM-nyckeln när ingen av `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `DEEPSEEK_API_KEY` eller `OPENROUTER_API_KEY` finns i miljön (nyckeln sparas aldrig, så den kan inte sättas av installationen)
- Laddar ner `swe_best.traineddata` (~12 MB) via `scripts/setup_tessdata.py`

Surya-OCR ingår som standard. Hoppa över det (snabbare install) med:

```bash
.venv/bin/python scripts/install.py --no-surya
```

För utveckling/tester:

```bash
.venv/bin/python scripts/install.py --dev
```

Surya 2-layout har ett eget beroendeträd och installeras bara på begäran:

```bash
.venv/bin/python scripts/install.py --surya-layout
```

Flaggan kräver Homebrew och gör följande (ingenting annat körs, och projektets
`.venv` rörs inte): `brew install llama.cpp uv` för det som saknas,
`uv venv --python 3.12 ~/.local/share/palmemordsarkivet/surya-venv` om venv:en
inte finns, `uv pip install --python <venv>/bin/python 'surya-ocr==0.22.1'` och
sist `<venv>/bin/python src/surya_worker.py --identity` som kontroll. Python 3.12
är avsiktligt: PyTorch-hjulen finns inte för Homebrews nyare Python, så en
3.14-venv installerar ett paket som inte går att importera. En befintlig venv
med en annan Python-version skrivs därför inte över: skriptet avbryter med ett
felmeddelande, och du tar bort katalogen eller låter `PALME_SURYA_PYTHON` peka
på en annan venv. Se
[Surya 2-layout](#surya-2-layout---surya-engine-layout) för miljövariabler och licenser.

> **Beroendepinnar:** `sentence-transformers<5` och `transformers<5` är medvetet pinnade — 5.x-versionerna bryter cross-encoder-laddning och Surya-integrationen.

## Användning

Diagrammet visar huvudstegen; OCR-steget omfattar även sammanslagning av
sidtext och hantering av WPU-material.

```mermaid
flowchart TD
    A["PDF:er från palmemordsarkivet.se och wpu.nu"] --> B["Ladda ner till lokalt arkiv"]
    B --> C["OCR och maskeringsdetektering<br/>Tesseract, med valfri Surya-fallback"]
    C --> D["Sammanfoga och normalisera text<br/>Bedöm kvalitet, kör vid behov Surya igen"]
    D --> E{"LLM-korrigering vald?"}
    E -->|Ja| F["LLM korrigerar lågkvalitativ OCR-text<br/>Kvaliteten bedöms igen"]
    E -->|Nej| G["Dela texten i överlappande utdrag"]
    F --> G
    G --> H["Embedding-modell omvandlar<br/>utdragen till sökvektorer"]
    H --> I[("LanceDB<br/>Text, vektorer och källreferenser")]
    S[("SQLite: state.db<br/>Status och sidtext för återupptagning")] -.-> C
    S -.-> D
    S -.-> G
```

SQLite håller reda på vad som redan är gjort, så pipelinen kan återupptas
och bara bearbeta det som behövs. LanceDB lagrar det sökbara indexet.

Alla kommandon nedan skrivs som `.venv/bin/python scripts/X.py …`. Samma kommando
går att skriva `./X.sh …` från projektroten: varje entrypoint har en tunn genväg
med samma namn som bara vidarebefordrar argumenten — se
[Kortkommandon](kom-igang.md#kortkommandon).

### 1. Ladda ner PDF-filerna

```bash
.venv/bin/python scripts/download.py
.venv/bin/python scripts/download.py --dry-run    # lista vad som skulle hämtas
.venv/bin/python scripts/download.py --rebuild    # hämta om allt (ignorera manifestet)
.venv/bin/python scripts/download.py --out files --help
```

- Hämtar Google Sheet som CSV, plockar ut Drive-ID från "Länk till kopia".
- Filnamn blir `<Nr> — <Titel> — <Beställt> — <Upplagt> — <Anmärkning> — <Sidor>.pdf`;
  tomma kolumner hoppas över och namnet kapas vid 180 tecken (kapade stammar tolkas försiktigt).
- Korrekt extension via magic-bytes (PDF/JPG/PNG/...).
- Idempotent: hoppa över redan nedladdade. Visar progress + ETA. `--dry-run`
  hämtar inget och skriver inga nedladdningsrader (state.db öppnas för att läsa
  manifestet); `--rebuild` hämtar om även filer som ligger på disk eller står i
  manifestet — använd det om ett dokument saknas lokalt eller fastnat som
  permanent misslyckat.

För hela arkivet (tar några timmar), kör i bakgrunden:

```bash
nohup .venv/bin/python scripts/download.py > log.txt 2>&1 &
```

#### Komplettera med wpu.nu

[wpu.nu](https://wpu.nu/wiki/Dokument) publicerar en del av samma material men ibland med bättre skanningar. Ladda ner hela wpu-samlingen till en separat katalog:

```bash
.venv/bin/python scripts/download_wpu.py          # ladda ner alla PDF:er → downloaded/wpu_files/
.venv/bin/python scripts/download_wpu.py --dry-run  # lista utan att ladda ner
```

Wpu-PDF:er får exakt samma OCR-behandling som palme-PDF:er: `scripts/ocr.py` kör `scripts/ocr_tesseract.py` på `downloaded/wpu_files/` också så varje wpu-fil får sin egen `generated/text/<stem>.txt` och `generated/ocr/<stem>.pdf`. Om Tesseract inte får fram text försöker `scripts/ocr.py` Surya som helfils-fallback innan wpu-merge. Sen kör `scripts/merge_wpu.py` som jämför kvalitetspoäng för matchande dokument-ID och **raderar förlorarens** text- och ocr-filer:

| Jämförelse (margin 5 p) | Utfall |
|---|---|
| wpu vinner | palme-versionens `generated/text/`+`generated/ocr/` raderas |
| palme vinner | wpu-versionens `generated/text/`+`generated/ocr/` raderas |
| inom margin (oavgjort) | båda behålls |
| ingen matchning | wpu står ensam, inget händer |

Om en wpu-PDF saknar text efter både Tesseract och Surya (`surya_failed_at` satt)
hoppar `scripts/merge_wpu.py` över den tyst; vanliga saknade textfiler varnas
fortfarande som resume-problem. Saknas texten trots att filen har
`tesseract_done_at` har den raderats av en tidigare jämförelse — jämförelsen
görs mot alla texter i `generated/text/`, så två wpu-dubbletter med samma
dokument-ID jämförs också mot varandra. Den filen markeras då som avgjord med en
debugrad i stället för att ge `[saknar text]` vid varje körning, eftersom
`ocr_tesseract` aldrig läser om den. Sådana dokument döljs i Sidgranskningen
och kan inte skannas om sida för sida.

Surya-steget för låga kvalitetspoäng körs sen mot kvarvarande
`generated/text/`-filer och hanterar palme- och wpu-filer identiskt.

```bash
.venv/bin/python scripts/merge_wpu.py             # kör om manuellt (parallellt, default cpu_count)
.venv/bin/python scripts/merge_wpu.py --dry-run   # visa vad som skulle hända
.venv/bin/python scripts/merge_wpu.py --rebuild   # ignorera wpu_decisions-tabellen i state.db
.venv/bin/python scripts/merge_wpu.py --jobs 8    # antal parallella processer
```

### 2. OCR till text

#### Rekommenderad workflow: `scripts/ocr.py`

Kör hela OCR-pipelinen i ett enda kommando — Tesseract på allt, Surya-fallback
för filer där Tesseract inte fick fram text, kvalitetsbedömning, Surya på sidor
som inte når tröskeln, och slutbedömning:

```bash
.venv/bin/python scripts/ocr.py                         # full pipeline (rekommenderas)
.venv/bin/python scripts/ocr.py --threshold 60          # mer aggressiv om-OCR
.venv/bin/python scripts/ocr.py --skip-redo             # bara Tesseract + bedömning, ingen Surya
.venv/bin/python scripts/ocr.py --fallback-failed       # Surya-fallback för Tesseract-fel i defaultkatalogen
.venv/bin/python scripts/ocr.py --fallback-failed --in downloaded/wpu_files
.venv/bin/python scripts/ocr.py --help
```

Surya-stegen hoppas automatiskt över om paketet inte är installerat. Skriptet
är idempotent — kan avbrytas och köras om utan dubbelarbete.

#### Manuell kontroll

Vill du köra stegen individuellt (för felsökning eller delkörningar) anropar
du delarna direkt:

```bash
.venv/bin/python scripts/ocr_tesseract.py               # Tesseract på alla nya filer
.venv/bin/python scripts/quality.py --per-page          # bedöm + skriv per-sida-poäng till state.db (tabellerna quality/quality_pages)
.venv/bin/python scripts/ocr.py --redo --mode pages     # Surya på sidor under tröskeln
.venv/bin/python scripts/quality.py --per-page          # uppdaterad fil- och per-sida-bedömning
```

```bash
.venv/bin/python scripts/ocr_tesseract.py --jobs 8 --per-file-jobs 2 --psm 4
.venv/bin/python scripts/ocr_tesseract.py --retry-failed       # försök misslyckade filer igen
.venv/bin/python scripts/ocr_tesseract.py --retry-blacklist    # försök även Tesseract-blacklistade filer
.venv/bin/python scripts/ocr_tesseract.py --help
```

**Standardvärden för parallellitet** följer datorns kärnor
(`operations.registry.cpu_jobs`): två kärnor lämnas åt systemet och
webbgränssnittet. OCR-stegen (`run-pipeline`, `ocr`, `ocr-tesseract`) kör
`(kärnor − 2) / --per-file-jobs` filer samtidigt, eftersom varje ocrmypdf-körning
själv använder `--per-file-jobs` kärnor (standard 2); `detect-redactions` och
`merge-wpu` kör `kärnor − 2` processer. På en dator med 18 kärnor blir det 8
respektive 16. LLM-stegen (`llm-correct`, `extract-entities`,
`extract-mordnatten`) är nätverksbundna och har kvar 4. Miljövariablerna
`JOBS` och `PER_FILE_JOBS` går före alla standardvärden. Observera att `jobs` i
`ocr` och `run-pipeline` också används för maskeringsdetekteringen och
`merge-wpu` inne i OCR-steget.

Dokumenten med flest sidor OCR:as först, och är filerna färre än `--jobs` delar de på
alla kärnor. OCRmyPDF laddar tillägget `src/operations/ocrmypdf_plugin.py`, som tar bort
dubbelarbete utan att ändra text eller sidbild. En PDF som redan har text kopieras, men
sidor i den som saknar text OCR:as (`text-finns, N bildsidor→ocr` i loggen).

Maskeringsdetekteringen skriver om textfilen när den infogar `[MASKAD]` och
uppdaterar då `pdf_files.text_mtime`, så att normalisering, kvalitetspoäng och
Surya-redo ser ändringen. Normaliseringen tar dessutom med en fil vars mtime på
disken är nyare än `text_mtime` — en äldre version uppdaterade den inte, och
filerna normaliserades och poängsattes då aldrig om.

Filer som upprepat misslyckas i Tesseract (t.ex. korrupt JPEG inuti PDF:en,
eller PDF:er som ocrmypdf inte kan hantera) markeras med
`tesseract_blacklisted_at` i `pdf_files`. Det är bara en Tesseract-spärr:
`scripts/ocr.py` försöker fortfarande Surya-fallback om `surya_failed_at` är tomt.
Först när även Surya-fallback inte producerar text sätts `surya_failed_at`.
`--retry-failed` tar inte in Tesseract-blacklistade filer; `--retry-blacklist`
nollställer Tesseract- och Surya-felstatus så filerna kan försökas separat igen.
Vill du bara ge befintliga Tesseract-fel en Surya-chans utan hela pipelinen kör
du `.venv/bin/python scripts/ocr.py --fallback-failed`; lägg till `--in downloaded/wpu_files` för en
separat WPU-körning.

#### Surya för värsta sidorna

Tesseract klarar ~85 % av materialet bra men kämpar på degraderade scans. För
de sidorna ger [Surya](https://github.com/VikParuchuri/surya) (transformer-OCR)
markant högre kvalitet — i stickprov på 50 svåra filer: medelpoäng 60 → 73,
49 av 50 bättre. Priset är fart (~30–100 s/sida på Apple Silicon MPS, mot
~1 s/sida för Tesseract).

Surya används på två ställen i full pipeline: först som helfils-fallback när
Tesseract inte producerade någon text alls, och senare per sida via
`.venv/bin/python scripts/ocr.py --redo --mode pages`. I per-sida-läget OCR:as bara sidor med score <
threshold om, och resultatet mergas tillbaka in i `generated/text/<stem>.txt`
per dokument. Se `Per-sida OCR` nedan.

#### Surya 2-layout (`--surya-engine layout`)

**När den används.** Layoutmotorn passar sidor där radbaserad OCR slår sönder
strukturen: omkörning av sidor med låg kvalitetspoäng (`--redo --mode pages`),
SPANINGSUPPSLAG-försidor med numrerade fält och kryssrutor, förhör och tabeller,
och senare manuell omskanning av enstaka sidor. Standard är fortfarande `lines`:
piloten 2026-10-26 (`docs/surya-layout-pilot.md`) klarade 2 av 5 acceptanskriterier.
Förhörssidorna kom igenom utan tappade repliker, men bara 61 % av
blankettfälten parades rätt, motorerna var ungefär lika snabba (median 16–18 s per
sida) och sidor över 16,7 megapixel i 300 dpi (4,2 % av arkivet) gav
`PAGE_TOO_LARGE`. Lägre upplösning är inte snabbare och tappar blankettfält, så
den begärda dpi:n sänks bara för de sidor som inte ryms (se *Renderingstak*).
Efter piloten är tre hinder åtgärdade: renderingstaket, värden som står kvar på
etikettraden och `[Redacted]` i alla skrivsätt (se *Blankettfält och
maskeringsmarkörer*). Efter en andra omgång parningsregler (beslut BJ: etikettrader
och spalter, två nummer på en etikettrad, värden bredvid etiketten och alias) parar
layoutmotorn 50 av 56 ifyllda fält rätt (89 %) på pilotens fem kontrollerade
blanketter, mot 68 % före; hastighetskriteriet är fortfarande inte uppfyllt.
Hastighetsutredningen 2026-10-28 finns i samma dokument (H1 lediga slots,
H2 logprobs, H3a sidans första giriga anrop, H4 flera sidor per anrop och en
strömmande scratchprototyp): ingen åtgärd ger ett godkänt kriterium, H4:s
1,46× kräver en protokolländring, och arbetet är pausat av ägaren.

**Installation och miljö.** `scripts/install.py --surya-layout` (se
[Vad install.py gör](#vad-installpy-gör)) skapar worker-venv:en.
`PALME_SURYA_PYTHON` pekar på tolken (standard
`~/.local/share/palmemordsarkivet/surya-venv/bin/python`); en befintlig venv med
`surya-ocr==0.22.1`, till exempel infoscrys (`~/.local/share/infoscry/surya-venv`),
kan återanvändas genom att peka dit i stället för att installera igen.
`LLAMA_CPP_BINARY` anger sökvägen till `llama-server` när den inte ligger i
`PATH`. Homebrews llama.cpp är inte pinnad och flyttar med `brew upgrade`, därför
ingår llama-server-bygget i motoridentiteten (`engine_identity`). Vikterna
(`surya-2.gguf` och `surya-2-mmproj.gguf`, ca 1,36 GiB) hämtas till
`~/.cache/huggingface/hub/models--datalab-to--surya-ocr-2-gguf` när den första
sidan läses.

**Licenser.** `surya-ocr`-paketet är Apache-2.0 och llama.cpp MIT. Vikterna
([datalab-to/surya-ocr-2-gguf](https://huggingface.co/datalab-to/surya-ocr-2-gguf))
har en modifierad AI Pubs Open Rail-M-licens: fri för forskning, personligt bruk
och startups under 5 MUSD i finansiering eller omsättning; bredare kommersiell
självhosting kräver licens från upphovsmännen (se
[prissidan](https://www.datalab.to/pricing)). Villkoren kan ändras — kontrollera
alltid modellkortet.

**Hur den fungerar.** Med `scripts/ocr.py --surya-engine layout`
körs fallbacken och redo-steget med motorn `surya-layout` i stället för den
radbaserade `surya` (standard är fortfarande `lines` tills piloten är klar).
Motorn läser varje sida som layoutblock (rubriker, stycken, tabeller,
sidhuvud, blanketter) via en fristående worker i en egen venv
(`PALME_SURYA_PYTHON`, standard `~/.local/share/palmemordsarkivet/surya-venv/bin/python`,
`surya-ocr==0.22.1`) och sparar per sida både ren text (`pdf_pages.text`),
Markdown (`pdf_pages.markdown`, `NULL` för tom sida), blocklayouten
(`layout_json`) och workerns identitet (`engine_identity`). Pixeldetekterade
maskeringar läggs in som `[MASKAD]`-block, och PDF-textlagret skrivs per block.
Workern startas en gång per PDF och bara om någon sida faktiskt ska OCR:as. Ett
fel på en enskild sida loggas och sidan hoppas.

**Renderingstak.** Workern vägrar sidbilder över `MAX_PAGE_PIXELS` =
16 777 216 bildpunkter (`PAGE_TOO_LARGE`; konstanten speglas i `surya_client` och
bevakas av ett test). En layoutsida som är större än så i den begärda dpi:n
(`--dpi`, standard 300) renderas därför om i den högsta dpi som ryms,
`floor(dpi·sqrt(gräns/bildpunkter))` (`ocr_pages.cap_layout_image`). Den faktiska
renderade storleken kontrolleras, och ger avrundningen ändå en för stor bild sänks
dpi:n ett steg i taget. Samma bild används för maskeringsdetekteringen, Surya och
PDF-textlagret (skala `72/använd dpi`, `update_pdf_text_layer(page_dpi=…)`), och
den använda dpi:n sparas i `layout_json`. Omskanning (`rescan-page`) går samma väg.
Med debugloggning på skrivs stam, sida, begärd och använd dpi för varje nedskalad
sida. Övriga motorer (`tesseract`, `vision`, radbaserad `surya`) renderas som förut
i den begärda dpi:n. Sidbilden skrivs till en
tillfällig PNG som tas bort direkt efter läsningen, så layoutvägen lämnar inga
`page-NNN.png` efter sig och återanvänder aldrig en gammal bild.

Exitkoder från `ocr_pages.py --engine surya-layout`:

- `0` — filen kördes klart. Enstaka sidor kan ha hoppats över (loggas). På
  fallback-vägen räknas en fil med text och rc 0 som klar och felflaggorna
  rensas, så en hoppad sida plockas inte upp av fallbacken igen; bara redo-steget
  kan ta den, och då bara om sidans poäng är låg.
- `3` (`EXIT_SURYA_UNAVAILABLE`) — Surya-runtimen går inte att använda: workern
  svarade `NEEDS_SURYA`, `NEEDS_LLAMA_CPP`, `NEEDS_SURYA_MODEL` eller
  `SURYA_START_FAILED`, eller dog (`WORKER_DIED`/`PROTOCOL_MISMATCH`) tre sidor i
  rad. Ett enstaka dödsfall hoppar bara sidan och workern startas om vid nästa.
  `scripts/ocr.py` tolkar 3 som ett miljöfel: fallbacken och redo-steget loggar en
  rad och stoppar steget utan att markera någon fil som misslyckad eller
  blacklistad. Steget lämnar 3 vidare, och resten av körningens Surya-steg
  (wpu-fallbacken och redo) hoppas med en loggrad som namnger steget som
  stoppade — en trasig runtime kostar ett försök per körning, inte tre. Stegen
  utan Surya (merge_wpu, maskeringar, normalisering, kvalitet) körs ändå, och
  `scripts/ocr.py` avslutar med icke-noll exitkod.
- `1` — övriga fel (saknad PDF, `--pages` som inte är heltal, tom `--out-dir`; standard är `generated/text_pages`).
- `2` — argparse avvisade kommandoraden (okänd eller saknad flagga).
- `130` — avbrutet med Ctrl-C; `143` — avbrutet med SIGTERM (128 + 15), som när
  ett bakgrundsjobb avbryts.

**Blankettfält och maskeringsmarkörer.** Fälten i SPANINGSUPPSLAG tolkas
geometriskt mot mallarna i `data/formular/` (`src/form_layout.py`). En numrerad
rad godtas bara som etikett när *hela* raden liknar mallens etikett, så prosa som
börjar med ett fältnummer ("07 avsnitt i bandet saknas, sa han.") förblir text.
Står det text efter mallens etikett på en godtagen etikettrad (`07 Avsnitt E`,
där Surya lagt det handskrivna värdet på etikettraden) blir den texten fältets
värde när fältet inte fick något värde underifrån och texten är högst 60 tecken
(`LABEL_REST_MAX_CHARS`), inte mallens fasta tryck (`printed`, t.ex. "Signatur")
och inte ett fältnummer med text (`04 sekunder`). Annars står den kvar som vanlig
text i läsordningen — den försvinner aldrig ur Markdown. En etikettrad med två
fältnummer (`03 Uppgiftsmottagare 04 telefon`, `05 datum 06 klockan`) blir två
etiketter när det inre numret finns i mallen, är högre än det första och båda
halvorna liknar sina etiketter; gränsen i x-led uppskattas ur teckenbredden
(blockets bredd delad med dess längsta rad).
Var etiketten slutar avgörs genom att raden justeras mot mallens etikett (eller
alias): etiketten är det radprefix som liknar mallens mest och vars sista ord
täcks av justeringen, och klippet får ske mitt i ett ord där en bokstav följs av
en siffra. Ett hopskrivet värde (`07 Avsnitt12`, `08 Löpande nr1974-B`) och text
efter en förkortad etikett (`12 Uppgiftslämnarens efternamn Andersson`) blir
därmed kvarlevor i stället för att försvinna med etiketten. Ett ensamt tal (`12`)
är ett värde, inte ett fältnummer. Inledande förklarande parenteser efter
etiketten (`I sak. (anteckna …)`, `15 Arbetsplats (arbetsgivare, postadress) Volvo
AB`) är tryckt etikett och stannar i etiketten; resten (`Volvo AB`) är kvarlevan.
En etikett som godtas men inte liknar mallens nog för att rättas står kvar som
den lästes, och är fältet då tomt skrivs raden också som vanlig text — ett tomt
fält skrivs inte till Markdown och får aldrig vara textens enda bärare.
Till sist går ett skyddsnät över varje godtagen etikettrad: varje ord som inte
syns någonstans blir lös text i läsordningen. Ett ord syns när det står i värdet
eller i lös text, eller i etiketten på ett fält som skrivs till Markdown (fältet
har ett värde eller en ikryssad ruta). Undantag är bara ord som är mallens text
enligt en difflib-justering, beslut BI:
- raden justeras mot mallens etikett,
- varje parentes som motsvarar en tryckt parentes i mallen (likhet ≥ 0,85)
  justeras mot just den parentesen, ord för ord och aldrig hela parentesen på en
  gång,
- ett ord räknas som täckt när minst 80 % av tecknen täcks och minst hälften är
  lika tecken (utbytta tecken räknas bara som korta ersättningar av lika längd,
  t.ex. OCR-felet `rått`/`rätt`).

Ett inskjutet ord täcks därför aldrig och blir lös text. Exempel:
- `Eftersson` i `12 Uppgiftslämnarens Eftersson efternamn …`
- `Volvo` i `(… postadress och Volvo arbetet)`
- `Borg` i `03 Uppgifts Borg mottagare`

v1:s tryckta förklaringsparenteser (12, 15, 17, 18) ligger i mallens `printed`.

*Etikettrader och spalter (beslut BJ).* Etiketter vars rutor överlappar lodrätt
minst halva den lägre rutans höjd (`ROW_OVERLAP`) står på samma rad och delar
sidan i spalter: från etikettens vänsterkant till nästa etiketts, men högst
0,08 × sidbredden till höger om etikettens högerkant (`ROW_VALUE_REACH`). Reglerna:
- En rad under etikettraden hör till spalten där dess *text* har sin mitt, inte
  där den börjar. Maskinskrivna värden börjar ofta före den lilla tryckta etiketten
  (`87-07-17` före `05 datum`) och får börja högst 0,03 × sidbredden till vänster
  om sin etikett (`ROW_VALUE_LEFT`).
- Når texten in i grannspalter som saknar eget värde under raden delas den ord för
  ord efter spalterna, men bara när varje del är *värdeformad*: den har en siffra,
  eller är högst fyra ord där minst ett börjar med versal och högst ett med gemen
  (namn, koder, `krinsp Lennart Gustafsson`), och ingen mening slutar mitt i den.
  På en rad med en siffra räknas också ett ensamt kort gement ord före numret
  (`krinsp 08-7694169`). En rad som inte kan delas och inte själv är värdeformad är
  prosa (`springa mot Tunnelgatan`): den blir inget värde och står kvar som vanlig
  text på sin plats i läsordningen. Spåret räknar dem i `row_prose`. `Ingvar Kjellvås 08-7694169` under 03 och 04 blir två
  värden, liksom `EBE 10324-1-A` under 07 och 08. Har grannen ett eget värde delas
  inget, eftersom ett långt namn ofta når in under nästa etikett.
- Ord i raden som tillsammans liknar en etikett, ett alias eller fast tryck (högst
  `MAX_LABEL_RUN` ord i följd) är tryck och står kvar som text
  (`Förhörsprot Promemoria 920114/GT` ger bara datumet som värde).
- Raden lämnas åt den vanliga kolumnkedjan när den har kryssrutor, när dess mitt
  inte ligger i någon spalt eller när ett ensamt nummer på etikettraden ännu
  väntar på sin etikett från raden under.
- En grannetikett eller tryckt rubrik på samma rad avbryter inte längre en
  värdekedja, men löptext och avvisade etiketter gör det alltid, liksom fast tryck
  mellan etiketten och värdet (rubriken `Uppgiftslämnare (efternamn och
  förnamn)` skiljer 08:s ruta från uppgiftslämnarens).
- En värdeformad rad som inget fält tog och som står på samma rad som en tom etikett, högst
  `ROW_VALUE_REACH` till höger om den och inom dess spalt, blir fältets värde
  (sidfotens `20 Tagit del  860308`, `23 Ärendet tilldelat  0 870980 TS`). En
  etikettrad bakom rutans linje (`| 25 Spanchef: sign`) blir aldrig ett värde.
- En onumrerad rad som liknar ett alias för fält N och står till höger om
  etiketten N på samma rad är en egen etikett för N. Variant 2 trycker
  `Utskriftsdatum` bredvid `06`, vars etikett `Promemoria` står under numret, så
  fält 06 får två rader: `06 Promemoria` och `06 Utskriftsdatum: 081013` (pilotsida 9,
  där OCR läste 881013 som 081013).
- En rad är fast tryck också när varje del mellan rutornas linjer (lästa som `|`)
  är det (`| datum`, `Bitr spaningschef | Registrator`).

Spåret räknar besluten utan text: `label_pairs`, `alias_labels`, `row_values`
(varav delade `row_splits`) och `right_values`.
Ren text tappar aldrig ett ord från en etikettrad. När mallen har skrivit om
raden (rättad etikett, eller ord flyttade till värde eller lös text) följer den
råa raden med i fältets `source` och skrivs på egen rad i `pdf_pages.text`, men
aldrig i Markdown. Spåret räknar dessa fall i `label_words_text`. Spårets `label_rest_values`/`label_rest_text` räknar
besluten (utan text). Suryas maskeringsmarkör skrivs om till `[MASKAD]` i alla
skrivsätt (`\[\s*redacted\s*\]` utan hänsyn till skiftläge: `[REDACTED]`,
`[Redacted]`, `[ redacted ]`), i text och tabellceller, och kontrollen att ett
block redan har en maskering (så att en pixeldetekterad maskering inte läggs in
två gånger) känner igen samma varianter.

**Markdown, sidhuvud och sidfot.** `PAGE_FOOTER` (oftast sidnummer) utelämnas ur
Markdown och därmed ur embeddings, men finns kvar i `pdf_pages.text` och därför i
fuzzy-sökning och citat. `PAGE_HEADER` skrivs som första raden
`> Sidhuvud: …` (högst 200 tecken) och blir kontextrad i varje chunk på sidan i
stället för en egen chunk — i förhören är det sidhuvudet som säger vem som hörs.
Kvalitetspoängen räknas alltid på ren text, så Markdown-tecken sänker aldrig
poängen. Hur Markdown används i indexeringen (och färskhetsregeln) beskrivs under
[Ingest](#3-indexera-i-vektor-db).

Sidor som hann sparas före ett fel slås ändå ihop till `text/<stem>.txt` och
normaliseras; filen räknas fortfarande som misslyckad. En fil som Surya-fallbacken
inte läste klart (exitkod 3 mitt i filen) är fortfarande fallback-kandidat vid nästa
körning trots att textfilen har innehåll: kandidat är en Tesseract-misslyckad fil
utan `surya_failed_at` som antingen saknar text eller vars PDF har fler sidor
(räknat med pypdfium2) än den har rader i `pdf_pages`. Eftersom `ocr_pages.py`
hoppar redan sparade sidor läses bara de som saknas. En oläsbar PDF räknas inte som
ofullständig, och en fil helt utan `pdf_pages`-rader men med text (Tesseract-text)
heller inte. I redo-steget behövs ingen motsvarighet: sidor som inte hann läsas
saknas i `pdf_pages` och står därför kvar bland redo-sidorna nästa gång. Avbryts jobbet (SIGTERM)
stängs workern och `llama-server` direkt i stället för att vänta på sidan.
Saknas runtime när layout valts loggar `scripts/ocr.py` orsaken (tolken saknas,
svarar inte på `--identity` inom 30 s, eller identiteten säger
`llama-server unresolved`) och Surya-stegen hoppas; samma kontroll görs en gång
för `--redo` ensam.

#### Per-sida OCR (`scripts/ocr_pages.py`)

Renderar PDF:en sida för sida och lagrar OCR-text + metadata i `pdf_pages`-
tabellen i state.db. Kombination med `.venv/bin/python scripts/quality.py --per-page` +
`.venv/bin/python scripts/ocr.py --redo --mode pages` kör om bara sidor under tröskeln med Surya.

```bash
.venv/bin/python scripts/ocr_pages.py --in downloaded/files/foo.pdf --out-dir generated/text_pages --engine surya
.venv/bin/python scripts/ocr_pages.py --in downloaded/files/foo.pdf --out-dir generated/text_pages --engine surya-layout --pages 3
.venv/bin/python scripts/ocr_pages.py --help
```

`src/ocr_pages.py` (kommandoraden som OCR-stegen startar som underprocess) har
dessutom `--force`: sidorna i `--pages` OCR:as även om de redan finns i
`pdf_pages`. Den gamla raden står kvar tills den nya läsningen skrivs, och kunde
någon av de angivna sidorna inte läsas blir exitkoden `1` (i stället för `0`) så
att anroparen kan skilja ett misslyckat försök från en lyckad omskanning.
`--force` utan `--pages` avvisas med exitkod `1`. Flaggan används av
`rescan-page` och finns inte i registeroperationen `ocr-pages`.

#### Skanna om en sida (`scripts/rescan_page.py`)

Operationen `rescan-page` (Flöden → Granska och skanna om → delsteget *Skanna om sida*, CLI
`./rescan_page.sh`) skannar om **en** sida med vald motor som ett vanligt
bakgrundsjobb (ett skrivande jobb åt gången) och sparar den tidigare läsningen i
`pdf_page_readings`, så att den kan återställas från Sidgranskning.

```bash
.venv/bin/python scripts/rescan_page.py --pdf-stem "<stam>" --page 3
.venv/bin/python scripts/rescan_page.py --pdf-stem "<stam>" --page 3 --engine tesseract --no-reindex
.venv/bin/python scripts/rescan_page.py --pdf-stem "<stam>" --page 3 --restore-reading 42
```

| Flagga | Standard | Betydelse |
|---|---|---|
| `--pdf-stem` | (krävs) | Dokumentets filstam; PDF:en söks i `downloaded/files`, `downloaded/wpu_files` och sist `generated/ocr` (OCR-kopian) |
| `--page` | (krävs) | Sidnummer, 1-baserat; måste ligga inom PDF:ens sidantal (vid återställning textfilens) |
| `--engine` | `surya-layout` | `surya-layout`, `surya`, `tesseract`, `vision` eller `llm-vision` |
| `--profile` | – | LLM-profil som läser sidbilden; krävs för `llm-vision`, ignoreras annars |
| `--dpi` | `300` | Render-DPI före OCR |
| `--no-reindex` | av | Hoppa över omindexeringen; annars indexeras dokumentet om direkt |
| `--restore-reading` | – | Återställ läsningen med detta id ur historiken i stället för att OCR:a. Döljs i Admin-formuläret; sätts av Sidgranskningens *Återställ* |
| `--root` | projektroten | Projektrot |

#### Skanna om många sidor (`scripts/rescan_pages.py`)

Operationen `rescan-pages` (Flöden → Granska och skanna om → *Skanna om många sidor*, CLI `./rescan_pages.sh`)
skannar om **alla sidor under en poängtröskel** med vald motor som ett vanligt
bakgrundsjobb och **behåller den bättre läsningen** per sida. Dokumenten tas ett i
taget (flera samtidigt för `llm-vision` och `tesseract`); för varje dokument arkiveras de gällande
läsningarna, sidorna OCR:as med `ocr_pages.py --pages … --force`, och den nya läsningen
jämförs mot den gamla med kvalitetspoängen (samma sidpoäng som `quality.py --per-page` ger). Bara en
läsning som säkert är bättre behålls: den ska ha högre poäng, vara läsbar (minst 70 om den gamla
var oläslig, minst 50 om den gamla var en påhittad slinga) och ha kvar minst hälften av texten och
tre fjärdedelar av talen; en sämre, lika bra eller tom ny läsning
förkastas (lika poäng, t.ex. 0 mot 0 för en kodlista som heuristiken inte kan bedöma, är
inget belägg för en förbättring): den sparas i historiken med skälet `rejected`
("underkänd vid jämförelse" i Sidgranskning) och den gamla läsningen återställs; saknade
den gamla läsningen egen poäng (en textfilsida) får raden jämförelsepoängen. En sida vars
läsning kraschade eller aldrig skrevs räknas som misslyckad: historikraden tas bort och
den gällande läsningen rörs inte.
Efteråt poängsätts de berörda dokumenten om, och de som fick ny text indexeras om (om
inte `--no-reindex`). Avbryts jobbet poängsätts de dokument som redan fått ny text ändå om, men de indexeras
inte om (det sker vid nästa ingest). I Admin måste en bekräftelseruta kryssas i innan
jobbet kan startas.

```bash
.venv/bin/python scripts/rescan_pages.py --engine tesseract --threshold 30 --max-pages 2 --dry-run
.venv/bin/python scripts/rescan_pages.py --engine surya-layout --threshold 50
.venv/bin/python scripts/rescan_pages.py --engine tesseract --empty-pages --jobs 14
.venv/bin/python scripts/rescan_pages.py --engine llm-vision --profile "<profil>" --max-pages 50
.venv/bin/python scripts/rescan_pages.py --engine surya-layout --pdf-stem "<stam>"   # hela dokumentet
```

| Flagga | Standard | Betydelse |
|---|---|---|
| `--engine` | `surya-layout` | `surya-layout`, `surya`, `tesseract`, `vision` eller `llm-vision` |
| `--profile` | – | LLM-profil som läser sidbilderna; krävs för `llm-vision` |
| `--pdf-stem` | – | Dokumentläge: alla sidor i dokumentet, oavsett `--threshold` och `--source`. Sidor som redan lästs med motorn (gällande läsning eller historik, även underkända; för `llm-vision` samma modell) hoppas över, så en upprepad körning tar bara de sidor som återstår (`--max-pages` räknas efter bortvalet, `--dry-run` gäller). En raderad dubblett eller saknad PDF vägras före skrivning |
| `--force` | av | Ingen poängjämförelse: den nya läsningen blir gällande även med lägre eller lika poäng; den gamla sparas i historiken (`rescan`) och kan återställas. Sidor som redan lästs med motorn hoppas ändå över |
| `--empty-pages` | av | Läs sidorna som saknar läsbar text i stället för dem med låg poäng. En ny läsning behålls bara om den är läsbar (minst 30 tecken, poäng minst `--threshold`, och i korta läsningar minst hälften kända ord); annars förblir sidan tom. Går inte ihop med `--pdf-stem` |
| `--threshold` | `70` | Sidor med kvalitetspoäng under värdet väljs (bildsidor och opoängsatta utelämnas). Med `--empty-pages`: lägsta poäng för den nya läsningen |
| `--source` | `any` | `any`, `files` (palme) eller `wpu` |
| `--max-pages` | `0` | Högst så många sidor, de sämsta först; `0` = alla |
| `--dry-run` | av | Skriv bara ut urvalet, ändra ingenting |
| `--no-reindex` | av | Hoppa över omindexeringen (kvalitetspoängen räknas om ändå) |
| `--jobs` | `4` | Parallella dokument; gäller `llm-vision` och `tesseract` |
| `--dpi` | `300` | Render-DPI före OCR |
| `--root` | projektroten | Projektrot |

**Urvalet upprepas inte:** en sida väljs inte om den redan lästs med samma motor. För
`llm-vision` måste även motoridentiteten (`llm-vision:<profil>:<modell>`) stämma, så en
annan profil eller modell får läsa om; för övriga motorer är ett nytt Surya-bygge inte en
ny motor. Raderade dubbletter och dokument vars PDF saknas väljs aldrig.

**Motorn `llm-vision`** låter en LLM-profil läsa sidbilden och skriva av den som Markdown
(ren text härleds ur Markdownen). Profilen måste vara OpenAI-kompatibel (Claude stöds inte
ännu) och provas med en provbild före körningen. Bilden skickas till profilens endpoint:
en **lokal** modell (t.ex. LM Studio på localhost) lämnar inte datorn, en **extern** tjänst får
sidbilderna och kostar per sida. Kostnadsbromsar: `--dry-run` visar omfattningen och
`--max-pages` begränsar antalet sidor (de sämsta först). Svarta maskeringar märks av
modellen med `[MASKAD]` där de står i texten; modellens egna varianter (`[svärtat]`,
`[maskerat]`, `[redacted]`, `███` …) skrivs om till `[MASKAD]`. Pixeldetekteringen är
reserv: dess markörer (egna stycken, placerade efter höjd) läggs bara in när modellen
inte skrev någon markör, så att markörerna aldrig dubbleras. Den rena texten (det som indexeras och citeras)
härleds ur Markdownen genom att bara ta bort syntax utan eget textinnehåll — rubrikens
`#`, citatets `>`, `**`/`__` och tabellstreck; punktnummer (`12.`, `2)`) och listtecken
står kvar ordagrant. Vid 429, 5xx eller nätfel görs upp till fem försök per sida (väntan
2, 4, 8 och 16 s, eller serverns numeriska `Retry-After`, högst 60 s); en 429 som
kvarstår efter sista försöket är fatal.

Avbrott: exitkod 3 (Surya saknas) och exitkod 4 (LLM-tjänsten vägrar: 401/402/403/429
efter återförsök) samt fem dokument i rad där varje sida misslyckas ger ett avbrutet jobb
utan att något markeras som permanent fel. Enstaka misslyckade sidor ger bara slutkod 1.
Sidor som PDFium inte kan ladda läses ur en tillfällig qpdf-lagad kopia
(`pdf_repair.open_pdf`; originalet ändras aldrig). Det gäller t.ex. en sida vars
objekt är markerat fritt i en äldre xref-sektion och återanvänds i en stegvis
uppdatering — qpdf och poppler läser den, PDFium inte. Samma reservväg används av
all sidrendering (`ocr_pages.render_pages`/`render_page`, Sidgranskning). Sidor som
inte går att ladda ens så (trasig fil, en HTML-/ljudfil med `.pdf`-ändelse, eller
qpdf saknas) kontrolleras före OCR:en (`page_review.unloadable_pages`) och hoppas
över med en varning. De räknas
som "hoppade (trasig PDF)", inte som misslyckade, och påverkar varken slutkoden
eller avbrottsgränsen — en trasig PDF stoppar aldrig körningen.

Flöde vid omskanning: PDF:en och sidnumret valideras **före all skrivning**
(saknad PDF eller sida utanför 1–N ger `OperationFailed`, ingen historikrad) →
den gällande läsningen arkiveras med `reason="rescan"` (se *Vilken läsning
arkiveras* nedan) →
`src/ocr_pages.py --pages N --force` körs som underprocess (inte i processen —
det är `ocr_pages.py` som har SIGTERM-hanteraren som stänger Surya-workerns
processgrupp vid avbrott) → `merge_one` (`create_missing=True`, `only_pages={N}`: bara den omskannade sidan slås in, så en inaktuell grannrad i `pdf_pages` aldrig skriver över en oarkiverad sida i textfilen) →
`normalize_text.process_file` → `mark_normalized` → om omindexering är på tas
dokumentets rad i `ingest` bort (en ny läsning kan ge byte-identisk text men ny
Markdown, och mtime-jämförelsen hade då hoppat dokumentet) och ingest körs för
bara det dokumentet med registrets standardvärden för operationen `ingest`. Ingen PDF-textlager-
patch görs (`--ocr-dir` skickas inte), så en återställning lämnar inget
inaktuellt textlager efter sig.

Exitkoder från underprocessen: `3` (Surya-runtimen kunde inte användas) och alla
andra icke-noll-koder ger `OperationFailed` och jobbet slutar `failed`; den
gällande läsningen och textfilen är då orörda. Historikraden som skrevs precis
före OCR-försöket tas då bort (`delete_page_reading`), liksom när jobbet avbryts
under OCR:en, så misslyckade försök inte lämnar kopior *sparad vid omskanning*
efter sig. Hann `pdf_pages`-raden ändå ändras behålls historikraden (varning i
loggen), eftersom den då är den enda kopian av läsningen som ersattes.

**Vilken läsning arkiveras.** Den gällande läsningen är sidan i
`generated/text/<stem>.txt` — den som indexeras och citeras. Äldre
`pdf_pages`-rader kan ha `text = NULL` (markörer från tidiga Surya-körningar; i
arkivet är det tusentals sidor): då finns läsningen **bara** i textfilen. Även en
rad med text kan vara inaktuell (LLM-korrigering, `merge_wpu`, manuell
redigering). Därför:

| `pdf_pages`-raden | Arkiveras |
|---|---|
| finns, och `markdown_is_fresh(text, filens sida)` | raden som den är (motor, text, Markdown, layout, motoridentitet, poäng) |
| finns med text, men avviker från filens sida | **filens sida** som text, radens motor; Markdown, layout, motoridentitet och poäng `NULL` |
| finns med `text = NULL` | **filens sida**, motorn `hel-fils-OCR`, övrigt `NULL` |
| saknas | filens sida, motorn `hel-fils-OCR`, poäng `NULL` |
| finns med text, men textfilen har ingen sida | raden som den är |
| ingen text någonstans | ingenting (debugrad med orsaken) |

Utan den regeln hade omskanningen skrivit över filens sida och den gamla
läsningen gått förlorad för gott. Sidgranskningen visar på samma sätt en rad med
`text = NULL` som *hel-fils-OCR* utan radens poäng, Markdown och layout.

**Återställning** (`--restore-reading ID`): läsningen måste höra till samma
`pdf_stem` och sida och ha text, annars `OperationFailed` före all skrivning.
PDF:en behövs inte: sidnumret kontrolleras mot textfilens sidantal (PDF:ens bara
om textfilen saknas), och `--engine` används inte. Den gällande
läsningen arkiveras med `reason="restore"`, den historiska läsningens fält skrivs
som ny `pdf_pages`-rad (`record_page`), och sedan följer samma väg merge →
normalize → (omindexering). Ingen OCR körs. Därmed hamnar även återställningen i
historiken och kan i sin tur ångras. Är den återställda läsningen en
`hel-fils-OCR`-läsning tas `pdf_pages`-raden bort efter sammanslagningen
(`delete_page_row`): sidan hade ingen OCR-rad från början, och en kvarlämnad rad
hade stängt den för Surya-sidoredo (`page_exists`) och fått Surya-fallbacken att
räkna filen som ofullständig. Textfilens sida blir då åter den gällande
läsningen, byte för byte som före omskanningen.

Att tänka på:

- Omindexeringen gäller bara det omskannade dokumentet; andra inaktuella filer
  väntar på nästa `ingest`. Embedding-modellen laddas ändå (tar en stund).
- Efter en omskanning kan ett dokument ha färre `pdf_pages`-rader än PDF:en har
  sidor. Det spelar bara roll för Tesseract-misslyckade stammar: där läser
  Surya-fallbacken då de återstående sidorna vid nästa körning.
- Avbryts jobbet efter att `ocr_pages.py` skrivit sidan men före merge ligger
  `pdf_pages` före textfilen tills nästa merge eller omskanning.
- Under `--force` skrivs sidans PNG (Tesseract/vision) alltid om från den färska
  renderingen, så en kvarlämnad bild med en annan DPI läses aldrig.

Debugloggen visar varje steg med stam, sida, motor, läsnings-id och poäng
(`rescan <stam> s<sida>: arkiverade läsning <id> (<motor>, poäng <poäng>, …)`),
aldrig sidtexten, och skälet till vad som arkiverades (raden stämmer, text
`NULL`, avviker från textfilen). Avbrott kontrolleras före arkiveringen och efter
OCR:en; en återställning avbryts inte mellan skrivningen och sammanslagningen.

#### Auto-byggda user-words (`scripts/build_user_words.py`)

Bygg `tessdata/swe.user-words.auto` från befintliga `text/*.txt`. Filtrerar
mot hunspell sv_SE om installerat, annars freq ≥ 30. Plockas upp automatiskt
av `scripts/ocr_tesseract.py`:

```bash
.venv/bin/python scripts/build_user_words.py
```

### 2b. LLM-korrektion av dåliga sidor (valfritt)

> **Obs:** Regelbaserad normalisering (`scripts/normalize.py`) körs numera automatiskt
> av `scripts/ocr.py` — det behöver inte köras separat.

#### Översättning till svenska (`scripts/translate.py`)

Översätter läsbara sidor på andra språk (`quality_pages.payload.language`, poäng minst 60, inga
påhittade slingor) med vald LLM-profil. Originaltexten ändras inte. Svaret måste vara på svenska, ha lika
många `[MASKAD]` som originalet, rimlig längd och inga slingor; annars görs upp till tre försök och sidan
sparas som underkänd. Körningen kan avbrytas och fortsätter där den slutade. Fem anropsfel i rad stoppar den.

```bash
.venv/bin/python scripts/translate.py --dry-run          # antal sidor per språk
.venv/bin/python scripts/translate.py --limit 20         # prov
.venv/bin/python scripts/translate.py --profile "gemma-4-31B-it-qat-4bit"
.venv/bin/python scripts/translate.py --retry-rejected   # försök igen med underkända
```

Hela pipelinen (`run_pipeline.py`) kör samma steg före indexeringen, med profilen som är markerad **Använd som
standard för översättning** i Admin → LLM-profiler. Är ingen vald, eller svarar inte modellservern, hoppas steget
över med en varning. `--skip-translate` stänger av det. Utan `--profile` använder `translate.py` samma
översättningsprofil, annars standardprofilen.

`--jobs` är 1 som standard, eftersom en lokal modell annars kan få slut på minne. Kör
`quality.py --per-page` först, så att språket är känt för nya sidor.

#### Troliga felstavningar (`src/spelling.py`)

`ingest` räknar om förslagen när något indexerats och sparar dem i `generated/spelling.json`. Ett ord får ett
förslag när det har minst sex bokstäver, saknas i ordlistorna, är ovanligt i arkivet och har ett enda vanligt ord
en bokstav bort. Ord med versal rörs inte. Avsnitt med förslag läggs i LanceDB-tabellen `chunks_corrected`, med
originalet i `text` och den rättade texten i `search_text`, som bara BM25 söker i. `ask.search_misspelled`
används av Sök, av hybridsökningen i MCP-läget och av RAG-läget, och räknar bara avsnitt där en rättning är
något av frågans ord. Utan hunspells svenska ordlista blir det inga förslag. Tabellen och filen
kan tas bort utan att något annat påverkas.

#### LLM-korrektion av dåliga sidor (`scripts/llm_correct.py`)

Skickar sidor med låg kvalitetspoäng till Claude Haiku som rättar
OCR-fel (fellästa tecken, trasiga ord, skräptecken) med svenska
språkets kontext. Kör automatiskt `scripts/normalize.py`:s logik på varje
sida före och efter rättningen.

Förutsätter att per-sida-poäng finns i state.db (byggs av `.venv/bin/python scripts/quality.py --per-page`).
Idempotent: sidor som redan korrigerats spåras via `llm_corrections`-tabellen och hoppas över.

```bash
.venv/bin/python scripts/llm_correct.py                     # rätta sidor med score < 50
.venv/bin/python scripts/llm_correct.py --threshold 60      # striktare tröskel
.venv/bin/python scripts/llm_correct.py --jobs 8            # 8 parallella LLM-anrop (default 4)
.venv/bin/python scripts/llm_correct.py --dry-run           # visa vad som skulle rättas
.venv/bin/python scripts/llm_correct.py --help              # alla flaggor
```

Sidorna är oberoende, så flera rättas samtidigt via en delad semafor
(`--jobs N`, default 4 eller env `JOBS`; LLM-anrop följer inte antalet kärnor). DB-skrivningarna sker synkront i
event loop-tråden, så den delade sqlite-anslutningen är säker.

Kostnad: Claude Haiku är billig (~$0,25/M tokens). En typisk OCR-sida
är ~600–1 000 tokens — om 5 % av ~47 000 sidor är dåliga är totalkostnaden
~$25–40 för hela arkivet.

Kör sedan `.venv/bin/python scripts/quality.py --per-page` och därefter `.venv/bin/python scripts/ingest.py` för att uppdatera
per-sida-poängen och re-indexera ändrade filer. `.venv/bin/python scripts/run_pipeline.py --with-llm`
gör båda stegen automatiskt. Med `--profile NAMN` väljer du vilken namngiven
LLM-konfiguration korrigeringssteget ska använda; utan flaggan används standardprofilen.

### 3. Indexera i vektor-DB

```bash
.venv/bin/python scripts/ingest.py                       # nya + ändrade filer (mtime-detektering)
.venv/bin/python scripts/ingest.py --rebuild             # börja om från noll
.venv/bin/python scripts/ingest.py --reindex-since 2026-05-01  # tvinga om för gamla filer modifierade efter datum
.venv/bin/python scripts/ingest.py --help                # alla flaggor
```

**Per-sida-merge av Surya-omkörningar:** `.venv/bin/python scripts/ocr.py --redo --mode pages` skriver
per-sida-text till `pdf_pages`-tabellen i state.db. Direkt efter att ett dokument
är klart slår `scripts/ocr.py` automatiskt ihop dessa sidor in i
`generated/text/<stem>.txt` en sida i taget och behåller övriga sidor.
Idempotens spåras i state.db, och ingest fångar ändringarna via textfilens mtime.
Surya-redo väljer bara dåliga sidor som saknar rad i `pdf_pages`; rader från
Surya, LLM-korrektion eller andra per-sida-motorer räknas som redan försökt så
pipeline-resume inte startar processer som direkt hoppar alla sidor.

För att slå ihop alla väntande per-sida-resultat från state.db:

```bash
.venv/bin/python scripts/merge_pages.py --all            # slå ihop alla väntande per-sida-resultat
.venv/bin/python scripts/merge_pages.py --stem "1 — PM …"  # bara en specifik fil
```

Båda kommandona är idempotenta.

- Chunkar `text/*.txt` (800 tecken med 150 teckens överlapp, bryter på radslut).
- Sidor som OCR:ats med `surya-layout` chunkas i stället från sin Markdown
  (`pdf_pages.markdown`, `chunk_markdown`), men bara när Markdownen är färsk:
  `normalize(pdf_pages.text)` måste vara exakt lika med sidan i `text/<stem>.txt`.
  Ändrad text (LLM-korrigering, `merge_wpu`, manuell redigering) ger ren text som
  tidigare. Markdown-chunkningen delar vid tomrader och före varje replik
  (`**F:**`, `**S:**` …), håller en fråga ihop med nästa replik när paret ryms,
  delar stora tabeller mellan rader med rubrik + avdelare upprepade (ingen
  överlapp inuti tabellen) — men bara när rubriken lämnar plats åt minst en hel
  rad; ryms ingen rad bredvid rubriken står rubriken en gång som vanlig rad, och
  en rad som ensam är för lång delas vid cellgränser (`|`), i sista hand vid
  ordgränser (ingen token kapas), delar blanketter mellan fält och lägger sidhuvudet
  (`> Sidhuvud: …`) först i varje chunk — inräknat i chunkstorleken. Alla andra
  sidor ger exakt samma chunks som förut; LanceDB bär bara `nr`/`titel` (de fyra
  övriga filnamnskolumnerna tas bort vid nästa ingest).
  En chunk som blir för kort för att indexeras (under 80 tecken utan sidhuvudet,
  t.ex. en ensam replik `**M:** Ja.`) slås ihop med föregående eller nästa chunk
  eller får grannens slut som överlapp, så att ingen text faller ur indexet.
  Ett senare `[MASKAD]`-tillägg från maskeringsdetekteringen ändrar sidans text,
  och då faller layoutsidan tillbaka på ren textchunkning. En LLM-korrigering
  spelar in sidan på nytt utan Markdown (`record_page` nollar den), så sidan
  chunkas som ren text. Förkastad Markdown loggas på debugnivå, en rad per fil
  med antal sidor och de första sidnumren.
- Embeddar lokalt med `intfloat/multilingual-e5-large` (svenska duger bra).
- Tolkar filnamnen efter form (`dokumentmeta.parse_stem`, inte efter position) och
  fyller `document_meta` i state.db för **alla** textfiler (eller bara `only_stems`)
  före indexeringen, även när inget behöver indexeras. Ett ensamt datum är
  *Upplagt/uppdaterat*, inte *Beställt*. Gamla rader för borttagna filer rensas bara
  vid full körning, och aldrig när textkatalogen saknar `.txt`. Loggen får en
  summeringsrad (`Dokumentmetadata: N palme, M wpu, …`); tolkningsvarningar står på
  debugnivå, grupperade med antal och högst fem stammar.
- Lagrar i lokal LanceDB med metadata (Nr, Titel, Sida) **och `mtime`**; övriga
  filnamnsfält bor i `document_meta`. En äldre tabell med kolumnerna `bestallt`,
  `upplagt`, `anmarkning` och `antal_sidor` (som tolkades efter position och ofta
  var fel) migreras vid nästa ingest genom att de tas bort. `nr` och `titel` är
  byte-identiska med den gamla tolkningen (`dokumentmeta.lance_name_fields`).
  Ändrade `.txt`-filer (t.ex. efter `.venv/bin/python scripts/ocr.py --redo`) detekteras automatiskt
  via mtime i state.db och re-indexeras vid nästa körning.
- För filer som indexerades innan mtime-tracking infördes saknas mtime i tabellen
  (lagras som `0.0`). Använd `--reindex-since <tid>` för att tvinga re-index av
  legacy-rader vars `.txt` modifierats efter en känd tidpunkt — t.ex. när du
  precis kört en re-OCR-våg.
- Filtrerar bort OCR-skräp (chunks med <55 % alfanumeriska tecken; för
  Markdown-chunks räknas andelen efter att `*#>|-`, backtick och blanksteg tagits bort).
- Idempotent. Första körningen laddar ned ~1.1 GB modell.

### 4. Ställ frågor

```bash
.venv/bin/python scripts/web.py   # Starta Streamlit-webgränssnittet
```

OAuth-token genereras med `claude setup-token` (engångsåtgärd).

Diagrammet visar de två sätten att besvara en fråga. I RAG-läget hämtar
programmet kontext före LLM-anropet. I MCP-läget styr LLM:en själv vilka
sökningar och sidläsningar som behövs.

```mermaid
flowchart TD
    Q["Din fråga"] --> Mode{"Valt sökläge"}
    subgraph RAG["RAG: ett förutbestämt sökflöde"]
        R1["Embedding av frågan"] --> R2["Sök relevanta utdrag i LanceDB"]
        R2 --> R3["Välj de bästa utdragen<br/>Valfri omrankning med cross-encoder"]
        R3 --> R4["Fråga och källutdrag skickas<br/>till vald LLM-profil"]
    end
    subgraph MCP["MCP: LLM:en söker i flera steg"]
        M1["LLM:en planerar nästa steg"] --> M2{"Behövs mer underlag?"}
        M2 -->|Ja| M3["Sök i arkivet, läs källsidor,<br/>fråga grafen, sök på webben eller föreslå spår"]
        M3 --> M4["Källtext tillbaka till LLM:en"]
        M4 --> M1
    end
    Mode -->|RAG| R1
    Mode -->|MCP| M1
    R4 --> A["Svar med källhänvisningar"]
    M2 -->|Nej| A
    A --> P["Öppna original-PDF och kontrollera källan"]
```

#### RAG-läge (standard)

Klassisk *retrieval-augmented generation*: en fast pipeline i tre steg.

1. **Vektorsökning** — frågan embedas lokalt med `intfloat/multilingual-e5-large`
   och matchas mot LanceDB-indexet (top-50 kandidater som standard, ställbart 5–100
   i sökinställningarna).
2. **Hybrid + reranking (valfritt)** — `--hybrid` kombinerar vektor och BM25 (FTS)
   med *Reciprocal Rank Fusion* (k=60). Fraser inom citattecken söks ordagrant av
   BM25, var för sig (`ask.fts_query`). Det kräver ett sökindex med ordpositioner;
   ett index från före december 2026 får det nästa gång `./ingest.sh` körs. Sedan omrankar
   `BAAI/bge-reranker-v2-m3` resultaten och plockar ut topp-6. BGE körs lokalt och
   är standard i **Sökinställningar → Reranker** (hopfällbar sektion, minimerad
   som standard, i sidofältet och bara synlig i RAG-läget), där **Ingen** också
   finns. Utredningsläget (MCP) har samma meny för sina egna sökningar, se
   [Sökinställningar i utredningsläget](#sökinställningar-i-utredningsläget).
   Läget Jämför källor använder samma inställning.
   Samma meny erbjuder i stället **Jev – OpenRouter, experimentell**: samma väg
   som pilotstudien [jev-reranker-pilot.md](jev-reranker-pilot.md) mätte —
   modellalias `typesafe/jev-1.13` mot `/api/alpha/decisions`, ett anrop per
   fråga–utdrag-par och högst fyra samtidiga anrop. Endast frågan och utdragstexten
   skickas (aldrig titeln), lika poäng behåller sökordningen och timeouten är 60 s
   per anrop. Efter en Jev-sökning visar en rad faktisk modellversion, tid, antal
   indatatoken och leverantörens rapporterade kostnad; saknas usage står
   `kostnad okänd` i stället för en påhittad nolla. Mätvärdena gäller den enskilda
   sökningen och bokförs inte i token- och kostnadsräknaren. Jev kräver
   `OPENROUTER_API_KEY` och gör debiterade anrop; misslyckas anropet avbryts
   sökningen och felet loggas som `ask.rerank_jev` i stället för att tyst falla
   tillbaka på BGE. I utredningsläget går mätvärdena till processens stderr i
   stället för till en statusrad, eftersom verktygssvaret är modellens kontext.
3. **Claude svarar** — de 6 utdragen skickas som kontext till Claude Opus 4.8
   (adaptive thinking). Svaret innehåller källhänvisningar `[Nr X, sida Y]`.

Snabbt och förutsägbart. Passar enkla faktafrågor där ett enstaka söksteg räcker.

Finns samma text i flera dokument blir det en träff med raden *Finns även i: …*, så att
de sex platserna går till olika innehåll. Raden säger också om en kopia har annan
maskering. Det gäller alla sökvägar: RAG, `search_archive`, Sök och Jämför källor.

#### MCP-läge (`--mcp`)

I utredningsläget söker Claude *autonomt* via
[Model Context Protocol](https://modelcontextprotocol.io). Istället för en fast
pipeline startar systemet en MCP-server (`src/rag/mcp_server.py`) som subprocess
och låter Claude anropa dessa verktyg hur många gånger det vill:

| Verktyg | Vad |
|---|---|
| `search_archive` | Vektor- eller hybridsökning med valfri reranking; returnerar utdrag med källinfo |
| `get_page` | Läser råtexten från en specifik sida för att få mer kontext kring en träff |
| `web_search` | Söker utanför arkivet hos OpenRouter och returnerar webbsidor med titel, adress och utdrag — bara när operatören slagit på **Tillåt webbsök** |
| `timeline` | Visar observationer om ett tidsförlopp, med granskningsstatus och källsida. |
| `find_contradictions` | Visar par av motstridiga tider, platser eller signalement med båda källsidorna. |
| `document_context` | Visar dokumentets uppslag, hänvisningar, delar och antal observationer per status. |
| `propose_leads` | Föreslår belagda spår att gräva vidare i och en eventuell motfråga, som visas under svaret (se [Spår att gräva vidare i](#spår-att-gräva-vidare-i)) |

Grafverktygen visar granskningsstatus och pekar ut källsidor. Modellen ska läsa
sidorna med `get_page` innan den citerar. **Ankarhändelse** och **Uppslag**
avgränsar arkivsökningen i båda lägena. När båda är valda måste dokumentet
matcha båda. RAG tar även hänsyn till sina övriga sökfilter. Vid grafavbrott
visas en varning och arkivsökningen fortsätter utan ontologifiltret.
Fliken **Dokument i svaret** visar uppslag, observationer och händelser för
citerade dokument när svarsgrafen är aktiverad.

Claude väljer själv söktermer, kan söka flera gånger med olika fraser, och kan
följa upp intressanta träffar med `get_page`. Det ger markant bättre täckning på
komplexa flerstegs-frågor — till priset av längre svarstid (upp till 15
verktygsomgångar som standard, plus de två spårturerna, och ~1–3 min beroende på
fråga; CLI:t `--mcp` har 10).

```text
Enkla faktafrågor  → RAG-läge (snabbt, deterministiskt)
Komplexa utredningsfrågor  → MCP-läge (--mcp, autonomt, bättre täckning)
```

Sidan **Fråga** (`src/Utredning.py`) har tre lägen, **Fråga arkivet (RAG)** med den fasta
pipelinen, **Utredningsläge (MCP)** med chatten och **Jämför källor**, valda med en segmenterad
kontroll högst upp på sidan (`st.segmented_control`) — inte `st.tabs`, eftersom
flikarnas alla kroppar annars körs varje rerun och sidofältet inte kan veta vilket
läge som är valt. Bara den valda kroppen ritas, så ett misslyckat RAG-svar lämnar
chatten orörd.
I MCP-läget får du en chatt där Claude minns tidigare frågor i konversationen
(implementerat via Claude Agent SDK:s `resume`-fält — `session_id` från senaste
svaret skickas med nästa fråga). Knappen "Ny konversation" överst i MCP-läget
nollställer historiken och startar en ny session. RAG-lägets sökinställningar
(reranker, top-K/top-N, facetter och fuzzy) ligger i den hopfällbara sektionen
**Sökinställningar** i sidofältet och ritas bara när RAG-läget är valt;
RAG-läget tillåter top-K 5–100 och top-N 1–30. Sidofältet har annars
LLM-profilen och kunskapsgrafens toggle, som gäller båda lägena, samt
tokenräknaren, som är fäst i botten av sidofältet.

#### Fråga-sidan

Stödjer flera AI-backends via namngivna profiler. Profiler skapas och redigeras
i **Admin → LLM-profiler**; i Utredning väljer du vilken
profil som ska användas för frågan.

- **Claude Opus 4.8** (default) — via `claude-agent-sdk` med adaptive thinking,
  kräver `CLAUDE_CODE_OAUTH_TOKEN` eller `ANTHROPIC_API_KEY`. Stödjer MCP-läge.
  (andra Claude-modeller kan anges i en profil.)
- **OpenAI GPT-5 / GPT-4o** — kräver `OPENAI_API_KEY`.
- **DeepSeek V4** — kräver `DEEPSEEK_API_KEY`. Aktuella API-ID:n hämtas
  från DeepSeeks `/v1/models`; reservlistan innehåller `deepseek-v4-flash`,
  `deepseek-v4-pro` och `deepseek-v4-flash-vision-exp`.
- **OpenRouter** — kräver `OPENROUTER_API_KEY`. Hela modellistan hämtas live från
  `https://openrouter.ai/api/v1/models`, som är publik och inte kräver någon
  nyckel; katalogens namn är bara offline-reserv och default.
  Modell-id:n har formen `leverantör/modell` (`openai/gpt-4o`,
  `anthropic/claude-sonnet-4.5`). Varianter som går mot OpenRouters batch-API
  (`:batch`) filtreras bort eftersom de inte svarar på chat completions.
- **OpenAI-kompatibel (custom)** — pekar på vilken `/v1`-endpoint som helst
  (LM Studio, llama.cpp, vLLM, fjärr-OpenAI-providers...). URL, modellnamn och
  namnet på API-nyckelns miljövariabel konfigureras i Admin.

Lägg till `openai` om du vill använda andra backends än Claude:

```bash
.venv/bin/pip install openai
```

För oMLX på Mac, välj **oMLX (lokal)** i Admin → LLM-profiler.
Standardadressen är `http://127.0.0.1:8000/v1`. Sätt `OMLX_API_KEY` i miljön
för Admin eller CLI om servern kräver autentisering; mot en lokal adress
(`localhost`, `127.0.0.1`, `::1`) avbryts ingen körning för att nyckeln saknas
(`config.missing_api_key`). När servern går att nå
hämtas modellistan live från dess `/v1/models`; reservlistan för offline
innehåller `gemma-4-31B-it-qat-4bit`, `gemma-4-31B-it-qat-4bit:gemma4`,
`gemma-4-31B-it-qat-assistant-mxfp8`, `Inkling-2-Mini-oQ4e-mtp` och
`Qwen3.8-Flash-Next-oQ2.5e-fp16-mtp`. Det går även att skriva in modell-ID:t manuellt.

Citat i svaret renderas som små inline-knappar som öppnar sidan i läsvyn, i en egen
webbläsarflik så att svaret ligger kvar. Knapparna **Öppna PDF** går via en öppnare
som validerar PDF-token och sidnummer, bygger en `file://...#page=N`-URL när sida
finns och öppnar PDF:en i en ny webbläsarflik. Om samma dokument-ID delas av flera
filer (t.ex. en palme- och en wpu-version) och svaret inte entydigt pekar ut
vilken, visas en knapp per fil märkt med titeldelen. Referenser utan sida
(`[Nr X]`) länkar till dokumentets första sida, och en referens som listar flera sidor
(`[Nr X, sida 3, 7]`) öppnar den första.

Modellen avkortar ibland långa WPU-id (`[Nr Pol-1986-03-04_1050_E15-A…, sida 3]`,
även med `...`) och syftar tillbaka med `[samma dokument, sida 2]`,
`[samma källa]` eller `[samma sida]`. Ett avkortat id löses som prefix
(`citations.resolve_truncated`) och länkas bara när det pekar ut exakt en PDF,
efter avsmalning mot källorna som faktiskt hämtades: RAG-lägets träffar, och i
utredningsläget `source`-raderna i verktygssvaren (`sources_from_tool_output`;
Claude-vägen läser dem ur `ToolResultBlock`, OpenAI-vägen ur samtalets
`tool`-meddelanden). Ett tvetydigt prefix förblir text och loggas på debugnivå
(loggern `citations`) — länken gissas aldrig fram. En tillbakasyftning ärver
närmast föregående hänvisning när den gav exakt en PDF (`samma sida` även dess
sida); efter en olöst eller tvetydig hänvisning förblir den text. Båda
systempromptarna kräver dessutom hela dokument-ID:t i varje hänvisning, så
toleransen är ett skyddsnät och inte normalfallet.

Leverantören kan avsluta mitt i en mening och ändå svara HTTP 200: DeepSeek
skickar `finish_reason: length` (token-/kontextgränsen) eller
`insufficient_system_resource` (resursbrist hos dem), och Claude
`max_tokens`/`error_max_turns`. Alla svarsvägar kontrollerar slutorsaken
(`stop_notice` i `src/rag/ask.py`) och skriver då en rad i svaret —
`*[Svar avklippt — …]*` — i stället för att visa halva meningen som ett
färdigt svar. Avvikelsen loggas samtidigt i `generated/errors.log`
(komponenterna `ask.openai`, `ask.openai-mcp` och `ask.claude`), så i
efterhand går det att se hur ofta och varför svar klipptes av.

#### Redigerbara promptar

Systempromptarna för Fråga-sidans båda lägen (RAG och Utredningsläge/MCP)
kan ändras under **Admin → Inställningar → Promptar**. Overrides sparas i
`generated/prompts.json` (nycklarna `rag` och `mcp`); saknas filen eller en
nyckel används standardtexterna i `src/prompts.py` (`SYSTEM_PROMPT` /
`MCP_SYSTEM_PROMPT`). Prompten läses vid frågetillfället och inte vid import,
så ändringar gäller direkt vid nästa fråga — ingen omstart krävs (i en pågående
chatt med OpenAI/DeepSeek i MCP-läget slår ändringen igenom först efter **Ny
konversation**). Varje prompt har en egen **Spara**- och **Återställ till
standard**-knapp, så de kan ändras oberoende av varandra. Tomt fält eller
**Återställ till standard** tar bort overriden för den prompten.

Varje promptkort har hopfällbar **Skrivhjälp för RAG/MCP** med riktlinjer,
formuleringsexempel och MCP-verktygens parametrar. Utgå från standardtexten,
ändra en sak i taget och jämför svar på samma fråga. Skriv arbetsinstruktioner
i systemprompten och själva utredningsfrågan i Fråga-sidan. Behåll regler
om källhänvisningar, osäkerhet och motsägelser: en sparad egen prompt ersätter
hela standardtexten, inte bara de delar som ändrats. RAG kan inte anropa
verktyg; sökinställningar görs i RAG-läget (sidofältet). MCP kan använda verktygen nedan,
men att nämna andra verktyg i prompten gör dem inte tillgängliga.

Standardpromptarna kräver källhänvisningar nära sakuppgifterna, skiljer
vittnesuppgifter från tolkningar och hanterar motsägelser, OCR-fel och maskeringar.
RAG-svaret begränsas till de bifogade utdragen. MCP-prompten inleds med en persona
— en erfaren, källkritisk mordutredare som driver utredningen framåt och efter
svaret pekar ut vad som inte är utrett — och beskriver ett
fokuserat sökflöde och dessa verktyg:

| Verktyg | Parametrar och användning |
| --- | --- |
| `search_archive` | `query` på svenska; `top_k=50` (5–50), `top_n=6` (1–15), `hybrid=true`, `rerank=true`. Returnerar ett urval av textutdrag med dokument-ID, sida, titel och exakt `source`-filnamn. Kopior av samma text slås ihop till en träff med `Finns även i:` och kopiornas `source`. När verktyget körs från Fråga-sidan går operatörens sökinställningar före parametrarna (se [Sökinställningar i utredningsläget](#sökinställningar-i-utredningsläget)). |
| `get_page` | `source`: exakt textfilnamn eller filstam, med valfri `.txt`; `page`: sidnummer från 1. Läser sidtext, inte PDF-bilden. |
| `web_search` | `query` på svenska; `max_results=5` (3–10). Söker på nätet och returnerar webbsidor med titel, adress och ett utdrag på högst 700 tecken. Finns bara när **Tillåt webbsök** är påslagen i sökinställningarna; annars är verktyget inte med i listan modellen ser. |
| `timeline` | `handelse`, `vittne`, `nyckelperson`, `fran`, `till` och `bara_granskade`. Tomma strängar lämnar filtren öppna. Tider visas som `HH:MM` eller `HH:MM–HH:MM`; en härledd tid (relativ uppgift) är märkt `(härledd: …)`, och en rad utan tid utelämnas ur tidsfönstret. |
| `find_contradictions` | `handelse`, `slag` (`tid`, `plats`, `signalement` eller tomt) och `bara_granskade`. |
| `document_context` | `source` är dokumentets exakta filnamn från `search_archive`, inklusive `.txt`. Verktyget visar observationsantal per status. |
| `propose_leads` | `leads`: högst 4 spår med `title`, `why`, `question` och `sources`; `counter_question`: en motfråga eller tom. Anropas högst en gång per svar, sist efter att svaret skrivits. `sources` ska vara `source` exakt ur en sökträffs `source`-rad plus sida. Finns alltid i utredningsläget, oberoende av webbsök. |

Claude använder namnen `mcp__arkiv__search_archive`,
`mcp__arkiv__get_page`, `mcp__arkiv__timeline`, `mcp__arkiv__find_contradictions`,
`mcp__arkiv__document_context`, `mcp__arkiv__web_search` och
`mcp__arkiv__propose_leads`; OpenAI-kompatibla modeller
använder kortnamnen.
Varje MCP-sökträff innehåller en `source:`-rad med det exakta filnamnet som
JSON-sträng. Modellen använder strängens värde som `source` till `get_page`,
även när titeln är avkortad. Filnamnet finns redan i indexet, så ändringen
kräver ingen omindexering. RAG-utdragens format är oförändrat. Verktygen kan inte
läsa kunskapsgrafen eller ändra arkivet.
Uppdaterade standardtexter ersätter inte egna sparade overrides; använd
**Återställ till standard** för att börja använda dem där en override finns.

#### Sökinställningar i utredningsläget

MCP-läget har samma hopfällbara **Sökinställningar** i sidofältet som RAG-läget,
men rattarna gäller **per verktygsanrop**: modellen söker själv och gör ofta flera
sökningar i samma fråga.

| Ratt | Intervall | Standard | Betydelse |
| --- | --- | --- | --- |
| Reranker | BGE / Jev / Ingen | BGE | Hur kandidaterna sorteras om i varje sökning. Jev kräver `OPENROUTER_API_KEY`, debiterar per anrop och tar ~5 s per sökning vid 50 kandidater. |
| Hämta top-K kandidater | 5–50 | 50 | Kandidater per sökning som rerankern får välja bland. Taket 50 är verktygets eget (`search_archive` annonserar 5–50). |
| Skicka top-N till AI | 1–15 | 6 | Utdrag per sökning som går till modellen. Modellens flera sökningar lägger sina utdrag till samma kontext — håll N lågt. |
| Verktygsomgångar (max) | 3–30 | 15 | Antal omgångar modellen får använda verktyg i. En omgång kan innehålla **flera** anrop (15 omgångar blev 29 anrop i en mätning), så taket räknar turer. Nås taket tvingas ett svar fram på det hämtade underlaget. |
| Högst antal webbsökningar per fråga | 1–20 | 3 | Tak för antalet **betalda** sökningar (~$0,007 per styck). Grå när webbsök är avstängt. |
| Tillåt webbsök | på/av | av | Ger modellen `web_search`, som söker utanför arkivet. Se [Webbsökning i utredningsläget](#webbsökning-i-utredningsläget). |
| Sökmodell | dina LLM-profiler | förstahandsvalet | Vilken av dina **konfigurerade LLM-profiler** som gör sökningen. Profilens leverantör avgör sök-API:et och profilens modell gör anropet, så man slipper välja både API och modell — och byter man här gäller det bara frågorna man ställer, inte vilken modell som svarar. Listan byggs ur `generated/llm_config.json`: DeepSeek och custom-endpoints har ingen sök-API och listas inte. Profilen som är **förstahandsval** (kryssrutan **Använd som standard för webbsök** i LLM-konfigurationen, `web_search_default` i `generated/llm_config.json`) ligger först i listan och är förvald. Finns inget förstahandsval används standardkonfigurationen om den kan söka, annars första sökbara profilen — det finns ingen "auto"-post, valet är alltid ett namn man känner igen. Grå när webbsök är avstängt. |

**Operatörens val går före modellens argument** för reranker, `top_k` och
`top_n`: reranker-valet är en driftfråga (kostnad, nätverk, API-nyckel), inte en
bedömningsfråga, och modellen kan inte veta att Jev debiterar kredit. Modellen
behåller sin `query` och `hybrid`. Valet når verktyget på två vägar — Claude-vägen
kör `mcp_server.py` som subprocess och får värdena via miljövariablerna
`MCP_RERANKER`, `MCP_TOP_K` och `MCP_TOP_N` (plus `OPENROUTER_API_KEY` när Jev är
valt), medan OpenAI-vägen kör verktyget in-process och skickar in dem direkt.

Startas `mcp_server.py` utan de variablerna — från Claude Desktop eller
`src/rag/ask.py --mcp` — finns ingen operatör, och då gäller modellens argument
och verktygets standardvärden. Ett okänt värde i `MCP_RERANKER` avbryter med ett
tydligt fel i stället för att tyst falla tillbaka på BGE.

Jevs mätvärden (modellversion, indatatoken, kostnad) skrivs till processens
stderr i stället för att läggas i verktygssvaret, som är modellens kontext. De
bokförs inte heller i token- och kostnadsräknaren, så räknaren är en undre gräns
och MCP-anrop med Jev syns bara i jobbloggen/stderr. Samma sak gäller
webbsökningens mätvärden (`web_search: N träffar, kostnad, query`): i OpenAI-vägen
bokförs sökavgiften i räknaren, i Claude-vägen når den bara stderr.

#### Webbsökning i utredningsläget

Arkivet räcker inte alltid: ett namn, en plats, en förkortning eller en samtida
omständighet kan behöva slås upp för att arkivtexten ska gå att tyda. **Tillåt
webbsök** (avstängt som standard) ger modellen ett tredje verktyg, `web_search`,
som söker på nätet via OpenRouters `web`-plugin och returnerar **källutdragen**
— url, titel och sidtext — i stället för en mellanhands textsammanfattning.
Modellen sammanfattar alltså inte sökresultatet åt sig själv; den får
råmaterialet och måste citera det.

- **När sökningen ska ske: så fort modellen är osäker.** Regeln är blankett, inte
  en lista av objekttyper — den senare varianten visade sig läcka: varje klass som
  inte stod i listan passerade tyst (en förkortning i en liggarepost, en
  ordförandes mandattid). Prompten säger nu att osäkerhet alltid är ett skäl att
  söka: tvekar modellen, eller ger materialet inget entydigt svar, söker den
  innan den svarar — och den ska söka innan den avslutar med att något "inte
  framgår". Det omfattar maskeringar, oläsliga namn, okända förkortningar,
  firmor, adresser, vapenmärken, tidningsannonser och mandattider. Den ärliga
  gränsen står kvar: en motsägelse mellan två vittnesmål kan nätet inte avgöra —
  modellen ska säga det, men söka först.
  *Maskeringen får fortfarande inte fyllas i.* Det som får kontrolleras på nätet
  är rollen eller företeelsen runt maskeringen (vilka som varit ordförande i
  klubben, var firman låg, vad förkortningen står för), och svaret får aldrig
  påstå att webbens namn *är* det maskerade namnet — bara att nätet uppger ett
  namn för den rollen och att arkivet har maskerat namnet där.
  Att bara beskriva policyn i
  systemprompten räckte inte: en svagare modell läste en `[MASKAD]`-post som
  "uppgiften finns inte" och fyllde sedan i betydelsen av förkortningen ur egen
  minneskunskap (`CHP` = "Centrala högskoleförbundet" om en vapenannons från
  1993). `mcp_server._mask_hint` lägger därför en rad i
  `search_archive`/`get_page`-svaret när texten innehåller `[MASKAD]`, och
  prompten förbjuder uttryckligen att en betydelse gissas: den ska komma ur
  materialet, ur ett uppslag eller inte alls.
  Priset för blanketten är fler sökningar (~$0,007 per kontroll) och mer
  webbmaterial i svaren — därför märks det alltid för sig, och operatörens
  kryssruta är den enda kostnadsbromsen. Ber användaren uttryckligen om en
  nätkontroll görs den direkt, utan motfråga.
- **Källor utanför arkivet märks alltid.** Prompten kräver att varje uppgift från
  nätet skrivs som `[webbkälla: domän, titel](url)` med adressen synlig, att det
  uttryckligen står att uppgiften kommer från internet och inte ur arkivet, att
  arkivformatet `[Nr X, sida Y]` aldrig används för den, samt att svaret avslutas
  med webbkällorna i en egen kort lista. Arkivet är förstahandskällan; motsäger
  webb och arkiv varandra ska båda redovisas. Innehållet bakom en maskering får
  varken gissas eller rekonstrueras från nätet — det som får slås upp är
  sammanhanget runt maskeringen.
- **Nuläget och offentliga personuppgifter.** Frågor om vad som gäller i dag
  eller numera — vad en person gör, om en klubb eller firma finns kvar, hur en
  adress ser ut — ligger efter det arkivet kan svara på i tid och söks alltid på
  nätet. Nulägesuppgifter ska dateras ("enligt en uppgift från <år>") och
  webbkällans datum skiljas från arkivmaterialets. Ägarens beslut: uppgifter som
  finns offentligt på nätet får tas med även om de hör till personens privatliv;
  det som styr är källan och datumet, inte en egen gallringsregel. Arkivets
  uppgifter om en person upprepas inte som nuläge.
- **Tursgränsen har ett tvingat svar.** Utredningsläget ger modellen högst
  **Verktygsomgångar (max)** (3–30, standard 15) verktygsomgångar — Claude-vägen
  hade tidigare ett eget tak på 10, men båda styrs nu av samma ratt. Med webbsök
  påslaget gick tio turer lätt
  åt till att söka, och då visades tidigare bara "Svar avklippt — modellen nådde
  gränsen för antal verktygsanrop" i stället för ett svar. Nu görs en sista
  förfrågan med `tool_choice="none"`, så det redan hämtade underlaget alltid
  sammanfattas, följt av en notis om att fler sökningar inte gjordes. Ta inte
  bort den vägen: den är skillnaden mellan ett ofullständigt svar och inget svar.
  Kostnaden är värd att känna till: en körning med gpt-5.6-luna gjorde 16
  webbsökningar (~$0,12 i sökavgifter) efter en ordförandes mandattid som inte
  finns på nätet.
- **wpu.nu utesluts som källa.** wpu.nu är en spegling av arkivet självt, så
  träffar därifrån är ingen självständig källa och tränger ut riktiga nätkällor.
  Domen skickas som `exclude_domains` ("wpu.nu" och "*.wpu.nu") till
  OpenRouter — och filtreras dessutom bort lokalt i
  `mcp_server._hits_from_annotations` och `_search_anthropic`, eftersom
  filtret är motorns ansvar och OpenAI-motorn ignorerar det. En wpu.nu-adress kan
  fortfarande stå inne i en *annan* sajts citat eller foruminlägg; det är sajtens
  egen text och rörs inte, men wpu.nu är aldrig den märkta källan.
- **Taket för betalda sökningar.** Webbsökningar är den enda utgiften per anrop
  (~$0,007), så antalet begränsas av **Högst antal webbsökningar per fråga**
  (1–20, standard 3). OpenAI-vägen tar bort `web_search` ur verktygslistan när
  taket är nått, så modellen slutar se verktyget i stället för att fortsätta be
  om det; Claude-vägen får taket via `MCP_WEB_SEARCH_BUDGET` och servern svarar
  "budgeten är slut". Serverns räknare är per process, vilket är per fråga
  eftersom servern startas per fråga — i den långlivade Streamlit-processen
  nollställs den av sidan vid varje fråga. Arkivsökningarna är gratis och styrs i
  stället av **Verktygsomgångar (max)**.
- **Leverantören är inte låst till OpenRouter.** Det finns ingen gemensam sök-API:
  varje leverantör har sin mekanism, så `search_web` väljer väg efter den valda
  **sökmodellen** (en LLM-profil) och alla vägar svarar med samma
  url_citation-form (url, titel, utdrag) — `format_web_hits`, wpu.nu-undantaget
  och budgeten delas.

  | Leverantör | Mekanism | Nyckel | Kostnad i räknaren |
  | --- | --- | --- | --- |
  | OpenRouter | chat/completions med `plugins: [{id: "web"}]` (Exa-motorn) | `OPENROUTER_API_KEY` | ja, ur `usage.cost` |
  | OpenAI | Responses-API:et med verktyget `web_search` | `OPENAI_API_KEY` | nej — faktureras separat och rapporteras inte |
  | Anthropic | Messages-API:et med serververktyget `web_search` | `ANTHROPIC_API_KEY` | nej — faktureras separat och rapporteras inte |

  **`auto`** följer LLM-profilens endpoint (`openrouter.ai`, `api.openai.com`,
  `api.anthropic.com` eller en Claude-profil), så kör du en OpenRouter-modell
  används OpenRouter-nyckeln utan att någon ny profil behövs. En vald sökprofil
  använder sin egen endpoint, modell och nyckel (`api_key_env`), oberoende av
  vilken profil frågan besvaras av — vill du låta en billig OpenRouter-profil göra
  sökningarna medan en annan modell svarar är det hela poängen. Sidofältet varnar
  när nyckeln för vald profil saknas.

  **OpenAI- och Anthropic-vägarna är best effort.** De är skrivna mot respektive
  dokumenterade svarsformat (`output[*].content[*].annotations[*].url_citation`
  respektive `web_search_tool_result`) och enhetstestade mot mockad klient, men
  har inte kunnat köras live härifrån eftersom bara OpenRouter- och
  DeepSeek-nycklar funnits tillgängliga. Anthropic returnerar ingen sidtext i
  sökresultatet, så träffarna får url och titel utan utdrag.
- **Nyckel och kostnad.** Verktyget kräver nyckeln för vald leverantör, oberoende
  av vilken LLM-backend som är vald. OpenRouter debiterar en sökavgift per anrop
  (~$0,007 för Exa auto, upp till 10 träffar; `max_results` 3–10); avgiften syns
  inte i något tokenfält utan bokförs via `usage.cost` — se
  [Token och kostnad per profil](#token-och-kostnad-per-profil). OpenAI och
  Anthropic fakturerar sökningen separat utan att rapportera den i svaret, så där
  står `kostnad okänd` och summan märks ofullständig. Saknas nyckeln
  när valet är på visas en varning i sidofältet och anropet loggas i
  `errors.log`; annars går ett dött webbsök inte att skilja från ett verktyg
  modellen aldrig valde.
- **Avstängt är inte samma sak som tomt.** Saknas nyckeln, eller svarar
  OpenRouter med ett fel, redovisas det som text till modellen och loggas —
  aldrig som en tyst sökning utan träffar.
- **Claude-vägen** får verktyget via `allowed_tools` (`mcp__arkiv__web_search`);
  OpenAI-vägen filtrerar `Utredning.OPENAI_TOOLS`, så verktyget syns inte alls
  för modellen när valet är av. Är valet av och modellen ändå begär verktyget
  (t.ex. efter injicerad text i ett dokument) avvisas anropet.

#### Spår att gräva vidare i

Verktyget `propose_leads` låter modellen avsluta svaret med upp till fyra
belagda förslag på vad som bör undersökas härnäst. Verktyget finns **alltid** i
utredningsläget, oberoende av webbsök, och har inget eget reglage. Modellen
anropar det högst en gång per svar och som sista åtgärd, efter att svaret är
skrivet; verktyget svarar bara med en kort kvittens, så texten i svaret och
spåren inte upprepas.

Ett spår är `title`, `why`, `question` och `sources`; `counter_question` är en
motfråga eller tom. `mcp_server.normalize_leads` validerar och klampar båda
vägarna lika: högst fyra spår, tomma fält trimmas, ett spår utan `title` eller
`question` släpps och `sources` måste vara `source` + `sida`. Ogiltiga poster
loggas på debugnivå. Claude-vägen fångar `ToolUseBlock` med namnet
`mcp__arkiv__propose_leads` i `allowed_tools`; OpenAI-vägen fångar
`propose_leads` i verktygsloopen före `_run_tool` och ger modellen kvittensen i
stället för spåren (spåren är data till sidan). Anropas verktyget flera gånger i
samma svar gäller det sista, med en debugrad.

**Spårlistan** ligger i `session_state["leads"]`: `id` (löpnummer), `turn` (index
i `chat_history`), fälten ovan och `status` (`föreslagen` / `grävd`). **Ny
konversation** nollställer den. Varje assistenttur i `chat_history` sparar bara
`lead_ids` och `counter_question` — status bor enbart i spårlistan, så en knapp
aldrig visar inaktuell status. Ett spår vars normaliserade rubrik redan finns
räknas som samma spår och får samma `id`.

**Beläggsfiltret** hindrar påhittade källor: sidan håller en mängd `source`-värden
som faktiskt setts i verktygssvaren under konversationen (samma
`sources_from_tool_output` som citatlänkarna använder). Belägg som inte finns där
tas bort ur spåret, och ett spår som då saknar belägg visas inte alls — orsaken
skrivs på debugnivå med rubriken. Filtreringen sker efter `normalize_leads`, som
förblir ren.

Under svaret ritas rubriken **Spår att gräva vidare i** med ett kort per spår
(rubrik, varför, belägg som PDF-länkar med sida — eller som escapad text när
PDF:en inte kan lösas, aldrig en gissad länk) och knappen **Gräv**, som blir
inaktiv och märkt **Grävt** när spåret är grävt. Motfrågan visas i en egen ruta
med en rad om att svara i chattrutan. **Gräv** är en `on_click`-callback som
sätter `session_state["pending_question"]` till spårets `question` och
`pending_lead_id` till spårets id; Streamlit kör sedan om sidan. Sidan poppar
båda **före** modellanropet och behandlar frågan exakt som en skriven fråga, så
den aldrig skickas två gånger; under anropet visas knappen som **Gräver…**.
Spåret markeras grävt först när svaret kommit utan fel — faller anropet förblir
det föreslaget och går att gräva igen. En skriven fråga i samma körning går före
en köad Gräv-fråga, som då släpps. `chat_history`
innehåller bara operatörens egen text. En egen listvy över konversationens alla
spår är planerad men inte byggd.

Vid varje ny fråga skickas en kort sammanfattning med till modellen — men visas
inte i chatten:

```text
[Spår hittills i konversationen]
1. (grävd) Vittnet vid Tunnelgatan 23.20 förhördes bara en gång
2. (föreslagen) Bilen som nämns i tre tips 1987–1989
```

Claude får den före frågetexten i `prompt`; OpenAI-vägen lägger den i
user-meddelandets `content`. Sammanfattningen innehåller bara rubrik och status
och utelämnas när listan är tom — det räcker för att modellen inte ska föreslå
ett spår som redan grävts; spåret som grävs i just den frågan står där redan som
grävt. `LEADS_EXTRA_TURNS` (2) höjer tursgränsen internt på sidan, så att spåren
inte tränger ut en sökning. I OpenAI-vägen är de två turerna **reserverade**:
efter operatörens tak får modellen bara `propose_leads`, och en sökning som ändå
begärs körs inte, så **Verktygsomgångar (max)** gäller för sökarbetet. Claude
Agent SDK kan inte byta verktyg per tur, så i Claude-vägen är taket i praktiken
`max_turns + 2` även för sökningar. Nås taket ändå skiljer sig vägarna:
OpenAI-vägen gör en sista tur utan verktyg (`_answer_without_tools`) som tvingar
fram ett svar på det hämtade underlaget, medan Claude-vägen stannar vid
`max_turns` och får en avklippt-notis ur `ResultMessage` (`error_max_turns`). Det
svaret får normalt inga spår. Svarets textdelar (text före spåren, slutturen,
notiser) fogas med en blankrad.

I det fristående CLI:t (`src/rag/ask.py --mcp`) läggs verktyget i
`allowed_tools`, och spåren samt motfrågan skrivs ut som text efter svaret —
rubrik, varför, belägg med källa och sida, följdfråga. Beläggen filtreras mot
källorna i verktygssvaren på samma sätt som på sidan, och ett spår utan
kvarvarande belägg skrivs inte ut. CLI:t håller ingen
spårlista mellan frågor, så där finns ingen **Gräv**-knapp.

#### Menyn

`src/webapp.py` är startfilen och bygger menyn med `st.navigation`: `MENU` är de åtta
synliga sidorna (Sök, Omaskning, Fråga, Mordnatten, Graf, Pärm, Flöden och Admin) och
`LINKED` de som bara nås via länkar (läsvyn, Sidgranskning).
Mappen heter `sidor` och inte `pages`: finns `pages/` bredvid
startfilen visar Streamlit sin egen sidlista när en djuplänk öppnas först efter en omstart.
En ny fil i `src/sidor/` måste läggas till i en av listorna, annars går den inte att öppna
eller länka till. `tests/test_webapp.py` bevakar det.

#### Bakgrundssvar

Streamlit avbryter sidkörningen vid sidbyte och varje klick. LLM-anropen i Utredning
körs därför i en egen tråd (`src/live_answer.py`, `LiveAnswer`). Sidan startar svaret
med `_start_answer`, sparar det i `session_state["rag_live"]` eller `["mcp_live"]` (`["jmf_rag_live"]` för jämförelsen) och
följer det med `_follow_answer`; kommer du tillbaka från en annan sida fortsätter
visningen där den var. Citatlänkar, spår och tokenräknare bokförs när sidan hämtar det
färdiga svaret. En ny RAG-fråga eller **Ny konversation** avbryter det pågående svaret.
Svaret finns bara i sessionen: laddas webbsidan om går det förlorat.

#### Sök

`src/sidor/0_Sök.py` söker utan LLM-anrop. Titlarna matchas i `title_matches`, texten med
`search_hybrid` (eller `search`) och `rerank`, och kopior slås ihop med
`collapse_duplicates`. `group_by_document` väger ihop listorna (RRF) till en post per
dokument, och `match_reason` skriver varför det kom med: titel, text eller bara
liknande innehåll. `spelling_variants` lägger till stavningar ur arkivets egna titlar som
bara skiljer i dubbeltecknade bokstäver (*Jeppson*/*Jeppsson*); siffror rörs inte.
**Bara maskerat** filtrerar på `[MASKAD]` i indexet, och utan sökord listas dokumenten med
flest maskeringar. Frågan ligger i adressen (`?q=`). Logiken utan Streamlit finns i
`src/search_workbench.py`.

#### Läsvyn

`src/sidor/10_Läs.py` visar en PDF-sida bredvid texten, med sökning i dokumentet
(`page_review.find_in_document`), bokmärke, anteckning och en länk till Sidgranskning
(*Skanna om sidan*). `?doc=<pdf_stem>&page=<n>` öppnar en sida direkt, och `&find=<ord>` söker också i
dokumentet. *Visa i grafen* öppnar dokumentets grannskap i kunskapsgrafen. Länkarna byggs av
`citations.reader_params` och `citations.reader_anchor`.

Troliga felstavningar (`generated/spelling.json`) är prickat understrukna med förslaget som tips.

Har sidan en godkänd översättning (`translate.page_translation`) visas flikarna *Svensk översättning*
och *Original*. Efter översättningen tas dokumentens rader i `ingest` bort, så att nästa indexering
lägger in översättningen som egna textavsnitt på samma sida, inledda med `[Maskinöversatt från …]`.

Saknas originalet i `downloaded/` visar Läs och Sidgranskning OCR-kopian ur `generated/ocr`, med en rad om
det ovanför sidbilden. Omskanningen läser då också kopian.

Har sidan godkända omaskningsförslag visas dessutom en separat ruta, **LLM-hypotes (godkänd), inte källtext**,
med värde, säkerhet, motivering och belägg. Den ritas bredvid källtexten; texten, citeringarna och sökningen ändras inte.

#### Omaskning

`src/sidor/12_Omaskning.py` visar omaskningens hypoteslager: räknare för aktiva mål, filter på status,
dokument och fritext, varje `[MASKAD]` i sitt sammanhang med länk till läsvyn, samt förslag med
kategori, säkerhet, motivering och belägg. Vyn öppnas på *Att granska* och ritar 20 maskeringar per sida;
filter, antal och sidindelning görs i SQL (`count_unmask_review_items`, `list_unmask_review_items` med
`limit`/`offset`). Arkiverade belägg öppnas i läsvyn och webbelägg visas som
`[webbkälla: domän, titel](url)` (internetmaterial, inte arkivbelägg). **Godkänn** och **Avvisa** ändrar
bara förslagets status; källtext, sökindex, graf och MCP/RAG-svar rörs aldrig. Flödet **Omaskning**
(`src/workflows.py`) har stegen *Härled maskeringar* (`unmask-redactions`) och *Granska förslag*.

Operationen `unmask-redactions` (`scripts/unmask_redactions.py` → `src/unmasking/run.py`) har flaggorna
`--profile`, `--limit` (standard 25, 0 = alla), `--pdf-stem`, `--dry-run`, `--force`, `--web-search`
(av som standard), `--web-search-profile`, `--max-web-searches` (standard 2 per mål, 0–10), `--max-turns`
(standard 6) och `--text-dir`. `--dry-run` visar urval, hoppade mål, högsta antal webbsökningar och
kostnadsuppskattning utan att skriva körningsrader. Körningen arbetar sekventiellt: `src/unmasking/targets.py`
hittar målen i `generated/text`, `src/unmasking/agent.py` kör en verktygsanvändande LLM-agent per mål
(OpenAI-kompatibla backends med `search_archive`/`get_page`/`web_search` in-process, Claude via
MCP-subprocessen), `src/unmasking/validation.py` tolkar JSON och validerar varje belägg mot källsidan
respektive körningens faktiska webbsökträffar, och `src/unmasking/run.py` sparar resultat, förslag,
`llm_usage` och körningsrad. OpenAI-kompatibla servrar får svarsformen
som JSON-schema (`response_format`); en server som avvisar det frågas utan. Ett svar med bara `inga_forslag_skal`
räknas som inget förslag. Följer svaret ändå inte schemat får modellen frågan en gång till i samma samtal, utan
verktyg. Båda svarens början (200 tecken) loggas, och är även det andra i fel format räknas målet som fel. Ett mål med samma fingeravtryck (sidhash, profil, modell, promptversion)
hoppas över när det har ett lyckat resultat; två fel med samma fingeravtryck hoppas också över tills
`--force`. Webbelägg från wpu.nu avvisas, och arkivbelägg från målets egen sida godtas inte. Alla
`unmask_*`-tabeller och deras SQL bor i `src/db/unmasking.py`; modulen re-exporteras av `src/db/__init__.py`.

#### Utredningspärm och bokmärken

Webgränssnittet har en egen flik, **Utredningspärm**, för återupptagbart
grävarbete. Varje RAG-svar och varje assistentsvar i MCP-chatten kan sparas
från Fråga-sidan med frågan, svaret, källistan, backend/modell, eventuella
inline-grafentiteter och en kort egen anteckning. Poster sparas i
`casebook_entries` i `generated/db/state.db` och visas nyast först på
Utredningspärm-sidan. Sparade svar renderas som stängda expanders med en kort
rubrik byggd från anteckningen om den finns, annars från frågan; fullständigt
svar och metadata visas först när posten öppnas. Källorna i en öppnad post
renderas som samma typ av källkort som i Fråga-sidan, med länk till
läsvyn och en knapp för matchande PDF när filen finns lokalt. Sparade
grafentiteter renderas inte som en passiv lista, utan som en länk till
Graf-sidan; länken skickar de sparade center-entiteterna i query-parametern
`centers` och Graf-sidan återskapar då samma flerkärniga startgraf.

Källlistorna i både RAG- och MCP-läget har dessutom knappen **Bokmärk**. Den
sparar eller uppdaterar källan i `source_bookmarks`, deduplicerat på
`source` + `page` (okänd sida lagras som 0 internt men visas som tom sida i UI).
Bokmärkena visas på Utredningspärm-sidan och kan öppna matchande PDF i ny
webbläsarflik.

Utredningspärmen kan laddas ner som Markdown eller JSON (`src/casebook_export.py`:
`casebook_to_markdown`/`casebook_to_json`, med sparade svar, bokmärken och
anteckningar).

#### Anteckningar på källor

Varje källkort under **Fråga**, och läsvyn, har en hopfällbar
**✏️ Anteckna**-ruta för fritextanteckningar. Till skillnad från bokmärken kan
en källa/sida ha flera anteckningar; de sparas i `source_annotations` och
samlas på en egen flik (**Anteckningar**) i Utredningspärmen där de kan läsas,
öppna matchande PDF och tas bort. CRUD ligger i `src/db/casebook.py`
(`record_source_annotation`, `list_source_annotations`,
`update_source_annotation`, `delete_source_annotation`).

#### Sökfilter: facetter och OCR-tolerant fuzzy-sökning

I RAG-läget har Fråga-sidans sidofält två sökfilter. De visas inte i
MCP-läget eftersom MCP-verktygen väljer egna sökparametrar per verktygsanrop:

- **Facetter** — en multiselect med personer, platser och organisationer ur
  kunskapsgrafen (`doc_entities`). Väljs en eller flera entiteter *prefiltreras*
  vektorsökningen på `source`-kolumnen (`facets.sources_where_clause` →
  `table.search(...).where(..., prefilter=True)`), så att även dokument som
  ligger utanför den ofiltrerade topp-K kan ytas. `src/facets.py` bygger ett
  cachat `casefold(namn) → {pdf_stem}`-index så `doc_entities` inte parsas om
  per sökning.
- **OCR-tolerant fuzzy-sökning** — en toggle (med en likhetströskel-slider) som
  lägger till träffar där söktermen förekommer felstavad av OCR (t.ex.
  *Engstrcm* för *Engström*). `src/search_fuzzy.py` bygger med ren `difflib` ett
  token-index över hela chunk-korpusen *en gång* (cachat med
  `st.cache_resource`, kolumnprojicerat så vektorkolumnen aldrig laddas,
  ~100 MB minne, ~30 s första körningen) och matchar frågans tokens mot
  vokabulären. Tröskeln styr toleransen: korta namn med ett OCR-fel
  (*Palme*→*Paine*, difflib-ratio ~0.6) kräver låg tröskel, längre ord klarar
  högre. Träffarna varvas (round-robin) med vektorträffarna så de får plats
  bland topp-N även utan reranker; med rerankern rangordnas hela den utökade
  kandidatmängden.

#### Sidgranskning

Öppnas från Flöden → Granska och skanna om och från läsvyn. `src/sidor/9_Sidgranskning.py` visar en PDF-sida bredvid dess text; all logik
som inte är Streamlit ligger i `src/page_review.py` (`load_page_view`,
`render_page_image`, `draw_layout_overlay`, `escape_markdown_dollars`).

- **Val:** dokument (`st.selectbox` över `db.list_documents_for_review`, sökbar)
  och sida (`st.number_input` 1–sidantal plus *Föregående*/*Nästa*). Query-
  parametrarna `doc=<pdf_stem>&page=<n>` öppnar en sida direkt och skrivs
  tillbaka vid varje val, så adressen går att länka till. En `doc` utanför
  `pdf_files` läggs ändå till i listan. Dokument vars text `merge_wpu` raderat
  som sämre dubblett (Tesseract klar men ingen textfil,
  `page_review.reviewable_documents`) visas inte — texten finns i den andra
  kopian. Samma regel gäller Admins dokumentväljare för omskanning, och
  `rescan-page` vägrar sådana dokument: en omskanning hade annars byggt en ny
  textfil av bara den sidan och lagt en ofullständig dubblett i indexet.
- **Poäng:** kvalitetsstegets sidpoäng ur `quality_pages` (samma som histogrammet och
  urvalet i `rescan-pages`), även för sidor utan egen `pdf_pages`-rad (`hel-fils-OCR`);
  bildsidor visas som *bildsida*. OCR-radens egen poäng används bara när sidan saknar
  kvalitetsrad. `rescan-page` kvalitetsbedömer dokumentet efter varje omskanning och
  återställning, så den nya läsningens poäng syns direkt.
- **Skanna om hela dokumentet:** knappen bredvid *Skanna om sidan* startar
  `rescan-pages --pdf-stem <stam>` med samma motor-, profil- och omindexeringsval.
  Sidor som redan lästs med vald motor hoppas över, så en andra körning tar bara
  de sidor som återstår. Kryssrutan *Ersätt alltid* motsvarar `--force`: den nya
  läsningen blir gällande utan poängjämförelse. Varje sida behåller den bättre läsningen; den andra sparas i historiken och kan
  återställas sida för sida. Med `llm-vision` måste kryssrutan *Skicka upp till N sidor
  till profilens endpoint* vara ikryssad. Ett pågående dokumentjobb visas med logg
  på varje sida i dokumentet.
- **Sidbild:** renderas bara via `render_page_image` (validerar sidnumret) i
  110 dpi och cachas med `st.cache_data` på `(pdf-sökväg, sida, dpi, PDF:ens
  mtime)`. **Visa layoutblock** ritar blockramarna; blockens bbox skalas från
  layoutens lagrade dpi (`PageView.ocr_dpi` ur `layout_json`, 300 för det äldre
  listformatet), eftersom en sida över pixelgränsen renderats i lägre dpi. Saknas PDF:en visas *PDF:en
  saknas — bara texten visas* och textflikarna fungerar ändå.
- **Flikar:** *Text* är sidan ur `generated/text/<stem>.txt` i `st.code` (radbrytningar
  och tabbar syns exakt). *Markdown* (renderad, `$` escapat — två `$` blir annars
  LaTeX) och *Markdown-källa* visas bara när `pdf_pages.markdown` finns, *Layout*
  (ordning, typ, nivå, bbox, utdrag ≤ 80 tecken) bara med layoutblock och
  *Formulärfält* (fältnummer, etikett, värde, kryssruta) bara när något block har
  fält — blankettfält och förhörsmetadata. Ingen dokumenttext renderas med
  `unsafe_allow_html`.
- **Metadata:** motor, poäng, tidpunkt och motoridentitet (sidor utan
  `pdf_pages`-rad, eller med en äldre rad där `text` är `NULL`, visas med motorn
  *hel-fils-OCR*). Varningen *Texten har ändrats
  efter OCR — Markdown används inte i sökindexet* visas när sidan har Markdown och
  `normalize(pdf_pages.text)` skiljer sig från filens sida (samma färskhetsregel
  som ingest).
- **Omskanning och Återställ** startar bakgrundsjobbet `rescan-page` via
  `job_service.start_job` med registrets parameternamn (`root`, `pdf_stem`,
  `page`, `engine`, `dpi`, `reindex`, och `restore_reading` vid återställning —
  då skickas ingen motor, registrets standard fylls i); motorlistan och
  standardvärdena läses ur registret. Väljs motorn `llm-vision` visas en
  rullista **LLM-profil** (`llm_vision.vision_profile_names`: samma profilkatalog
  som Admin, bara OpenAI-kompatibla profiler med endpoint och modell,
  standardprofilen först) och `profile` skickas med; finns ingen sådan profil är
  *Skanna om sidan* inaktiverad med en förklaring. Saknas PDF:en men textfilen finns är
  *Skanna om sidan* inaktiverad med en förklaring, medan *Återställ* fungerar.
  Ett `doc`-värde i länken som innehåller `/`, `\` eller `..` avvisas med en
  varning och behandlas som inget val. Ingen OCR körs i
  Streamlit-processen. När `reconcile_active_job()` returnerar ett aktivt jobb är
  knapparna inaktiverade med en förklaring. Är det aktiva jobbet `rescan-page`
  för just den här sidan visas status och loggsvans i ett
  `st.fragment(run_every=2)` tills jobbet är klart; då töms sidbildens cache för
  sidan och hela sidan ritas om med den nya läsningen (texten läses om från
  filen vid varje körning och cachas inte). Eftersom fragmentet kan köras på en
  annan tråd än sidans anslutning läses slutstatusen med en egen kortlivad
  `db.connect()` som stängs direkt i fragmenttråden; SQLite:s trådskydd
  (`check_same_thread`) är kvar på.
- **Historik:** hopfällbar lista över `pdf_page_readings` (tid, motor, poäng,
  orsak) med *Visa* (texten i `st.code`) och *Återställ*.

#### Vittnesjämförelse (läget Jämför källor)

Läget är ett korsförhörsläge i `src/Utredning.py`: ange ett ämne, hämta flera källor med
samma sökning och sökinställningar som RAG-läget (åtta utdrag som standard,
`jmf_top_n`), och låt språkmodellen ställa dem mot varandra. Systemprompten (i
`src/compare.py`) ber modellen lyfta fram **motstridiga** och **överensstämmande**
uppgifter med källhänvisningar, i stället för att syntetisera bort konflikterna.
Kroppen delas med RAG-läget (`_render_rag_tab(compare=True)`), men fråga, träffar och svar
har egna `jmf_*`-nycklar (`_AnswerState`), så lägena skriver inte över varandras svar.
Profilen i sidofältet gäller, och anropen räknas i tokenräknaren.

#### Mordnatten

I **Identiteter** väljer du en referenspost och de vittnesposter som ska jämföras.
Öppna källorna, markera en uttrycklig hänvisning där den finns och välj
**Förhandsvisa gruppbeslut**. Förhandsvisningen visar både planerade ändringar
och konflikter. **Godkänn gruppbeslut** sparar gruppen i en transaktion.
Ett förändrat underlag kräver en ny förhandsvisning. Vittnesfiltret bygger
bekräftade grupper från godkända länkar. En avvisad koppling hindrar även en
indirekt sammanslagning. Namnträffar visas som förslag i identitetsvyn.

Vyn väljs med en segmenterad kontroll överst.
Granskning har tre steg (se *Maskinkontroll av mordnatten* nedan): ① Förbered,
② Granska och ③ Kontrollera kvalitet. Granskningskön (steg ②) prioriterar
motsägelser, citerade sidor, maskinförslag, osäkerhet och oklara tillskrivningar,
i den ordningen. En redan granskad observation kan visas som motpart. Källsidor som
citerats i Utredning under samma session kan också visas i kön.

**Stickprovet** (steg ③) använder de senaste extraktions- och felraderna i SQLite.
Avgränsa med profil, modell och ett UTC-intervall där start ingår och slutet
utelämnas. Felrader har modell och senaste försökstid. De ingår när alla
profiler är valda. Slumpurvalet väljer sidor med en stabil hash av frö, stam
och sidnummer. Riskurvalet fyller på med andra sidor med misslyckade försök,
parserns varningar eller OCR-poäng under 30. Visningen räknar de två urvalen
var för sig. Använd riskurvalet för att hitta feltyper i underlaget.
Urvalsfilen sparar sidornas revisionshashar och flaggar ändrade och saknade
sidor när den öppnas igen. Även sidor utan en bedömd observation syns i
sammanställningen. Granskning i stickprovet använder ordinarie grafbeslut för
den valda extraktionsversionen. Stickprovet visar också felandelen per
(modell, kontrollversion) mot spärrgränsen.

Vyerna väljs med en segmenterad kontroll: **Tidslinje och karta** (förvald),
Motsägelser, Händelser, Granskning och Identiteter. De två första delar filtren i sidofältet.
Motsägelser samlar klockslagen per händelse (`view.contradiction_groups`), och **Rätta** öppnar
observationen under tidslinjen. **Händelser** (`src/ontologi/handelser_ui.py`)
visar ankarhändelserna med belägg. Där rättar du tider och lägger till eller tar bort
belägg. Källtexten visas direkt i sidan med citatet markerat och en länk till PDF:en
(`src/ontologi/source_view.py`). Sparandet skriver `ankarhandelser.json` atomärt och
avbryts med en konflikt om filen ändrats sedan formuläret byggdes. Vyn fungerar utan
Neo4j; `BELÄGG`-kanterna (kopian) uppdateras vid nästa inläsning
(`./extract_mordnatten.sh --load-only`).

Sidan `src/sidor/7_Mordnatten.py` hämtar källbundna observationer ur Neo4j
via `ontologi.queries`. Tidslinjen omfattar 23.00–23.40 och kartans
tidsanimering visar observationer med tid och koordinater. Observationer med
ofullständiga uppgifter kan granskas via listan.

**Källan i alla granskningsvyer** (Tidslinje och karta, Motsägelser, Granskning — kön i
steg ② och stickprovet i steg ③ —, Identiteter och Händelser) ritas av `source_view.render_source`:
citatet visas markerat med åtta rader före och efter, hela sidan ligger i den
hopfällda sektionen *Hela sidan*, och en rad anger på vilken rad citatet står.
I Identiteter är det i stället vittnesnamnets ord som är gula, och citatet har en svag
markering med etiketten *Iakttagelsen*. Är namnet rättat markeras även det lästa.
Initialer och ord under tre tecken räknas inte. En rad anger var namnet står, eller
*Namnet står inte på sidan*. Länken **Öppna PDF** pekar alltid på OCR-kopian i `generated/ocr`
när den finns (den har textlager; originalet i `downloaded/` är reserv) och
bär citatet i parametern `cite`. Öppnaren (`casebook_ui.highlighted_pdf` →
`ontologi.pdf_markering.markera_pdf`) skriver då en kopia med citatets rader
markerade (PDF-annoteringen `Highlight`) i `generated/pdf_markerade/` och öppnar
den på rätt sida. Citatet söks i textlagret med samma tolerans som extraktionen
(`ontologi.citat.hitta_citat`), och hittas det inte helt söks det i bitar om sex
ord. Utan träff, eller vid fel, öppnas originalet utan markering — aldrig en
gissad markering. Originalet ändras aldrig; kopior återanvänds per fil,
ändringstid, sida och citat och tas bort efter en vecka.

**Liknande namn i Identiteter.** Grupperna utgår från exakt samma namn, men
`identity_review.liknande_namn` föreslår också poster med samma efternamn och
förenliga förnamn eller initialer ("Engström" och "S. Engström" ~ "Stig
Engström", men inte "Anna Engström"). En post visas som grupp även ensam när
den har ett liknande namn. Andra namngivna poster (t.ex. en OCR-felstavning) läggs
till via sökfältet *Lägg till annan vittnespost*. Ett förslag är inget beslut.

**Beslut per post.** Varje post i gruppen visas med sin källa och sin status mot
den valda referensposten (`identity_review.decision_status`: godkänd även via ett
godkänt mellanled, avvisad när en avvisning finns mellan komponenterna, annars
obeslutad) och har knapparna **Samma person** och **Inte samma person**.
**Samma person: alla N obeslutade** godkänner alla obeslutade poster på en gång, utom dem som
verkar ha fel vittne.
Ovanför källan säger `vittnen_ui.render_lage` varför posten visas, vem som är vittne nu och vad som
ska avgöras. Avviker titeln är **Byt vittne** den framhävda knappen i stället för **Samma person**,
och posten väljs inte som referens när det finns en annan. Namnet i *Byt vittne* är bara ett
förslag från titeln tills bytet sparas.
Förhandsvisningen (`preview_identity_group`) körs fortfarande, men internt: den
är spärren mot att en avvisning kringgås via ett mellanled och mot att underlaget
ändrats (`token`). Blockerade poster hoppas över och skälet visas. Grupplistan
visar `⚠ N beslut kvar` (`pending_decisions`: par av ännu inte sammankopplade
komponenter utan avvisning mellan sig) eller `✓`, grupper med beslut kvar står
först, och växeln *Bara grupper med beslut kvar* är på som standard.

**Rätta namn eller vittne.** Varje post i Identiteter har **Rätta namn** (samma person,
felläst namn) och **Byt vittne** (iakttagelsen är någon annans; alla från posten eller bara den
som visas, till ett namn eller till okänt vittne). Rutan *Rätta namn eller vittne* överst når
alla vittnesposter, även dem utan identitetsgrupp. Poster där dokumentets titel nämner någon
annan än vittnet (`titelnamn.avviker_fran_titeln`) står först med ⚠ tills vittnet är avgjort: bytt, med rättat namn
eller bekräftat med **Vittnet stämmer**. Den knappen visas bara när det finns en varning, gäller alla
iakttagelser från posten, godkänner dem inte och kan ångras på samma ställe. *Bytta vittnen* listar bytena
med **Ångra**. I grafen: `Vittne.original_namn`/`namn_rattat_at` och
`Observation.original_vittne_id`/`original_vittne_namn`/`vittne_rattat_at`, samt `Vittne.bekraftat_at`,
som också finns kvar efter en ny inläsning. Ett rättat namn
gäller i alla vyer och i namngrupperingen och skrivs inte över av en ny inläsning. Läses sidan om
med nytt svar blir en flyttad observation inaktuell, och bytet får göras om på den nya.
Vid nya inläsningar används vittnet i filnamnet direkt (`titelnamn.filnamnsvittne`) när titeln anger
ett förhör eller ett vittne, om inte sidan själv anger förhör med någon annan. Är titeln bara ett namn
gäller sidans vittne. Övriga avvikelser märks som *osäkert vittne*. Märkningen syns vid namnet,
ger skälet *oklar attribution* i granskningskön och faller i maskinkontrollen (`osakert_vittne`).
Ett vittnesbyte, ett rättat namn eller **Vittnet stämmer** tar bort den.

**Kön i Granskning (steg ②)** visar `N att granska · M klara` och en förloppsindikator
för urvalet (händelse och anledning), och varje post har sin status (`○ att granska`,
`◐ maskinkontrollerad – inte mänskligt granskad`, `✓ godkänd`, `✓ rättad`, `✗ avvisad`;
etiketterna finns i `ontologi.status.ETIKETTER`). `review_queue.build_queue(...,
include_reviewed=True)` tar med mänskligt granskade observationer med samma skäl, efter
de öppna och märkta `klar`; en maskinkontrollerad är aldrig `klar`. Växeln *Visa även
granskade* (av som standard) visar dem. När allt i urvalet är granskat står det i
stället för en tom kö.

**Sidhoppet i PDF:en.** macOS `/usr/bin/open` (som `webbrowser` använder) gör om en
`file://`-adress till en sökväg och tappar `#page=N`, så PDF:erna öppnades alltid på
första sidan. `casebook_ui.open_pdf_in_browser` öppnar därför en liten HTML-sida
(`page_redirect`, i systemets tempkatalog under `palmemordsarkivet-pdf/`, rensas
efter ett dygn) som omedelbart dirigerar om till `…pdf#page=N` inne i webbläsaren.
Gäller alla PDF-länkar med sida, i alla vyer.

**Neo4j-notiser.** Alla drivrutiner skapas med `graph.driver_options.DRIVER_OPTIONS`,
som stänger av servernotiserna i klassen `UNRECOGNIZED` (t.ex. `01N52` "property key
does not exist"). Läsfrågorna läser medvetet egenskaper som ännu inte finns —
originalfälten för en rättad tid finns först när något rättats — och Neo4j
6-drivrutinen skrev annars hela frågan som varning vid varje sidkörning.

Tids- och platskonflikter jämför observationer av samma händelse. Längd och
ålder jämförs när observationerna har en aktiv koppling till samma
nyckelperson. Intervallen måste gå att jämföra. Kategoriska signalement visas
sida vid sida. Avvisade och inaktuella observationer utelämnas från dessa
beräkningar. **Bara granskade** begränsar urvalet till godkända och rättade
observationer.

Granskningsbeslut lagras i Neo4j via `ontologi.review`. Säkerhetskopiera dem
med `./neo4j_backup.sh` och återställ med `./neo4j_restore.sh --file <sökväg>`.
En granskad identitetskoppling skyddar också sin observation vid omextraktion.
När sidans text ändras behålls den gamla observationen som inaktuell.
Kopian sparas som `generated/neo4j-backup/granskning-*.json` och innehåller
granskningsstatus, rättade tider och signalement, originalvärden, granskade
kopplingar, platser som lagts till vid granskning, rättade vittnesnamn, vittnesbyten och bekräftade
vittnen (`vittnesnamn`, `vittnesbyten`, `vittnesbekraftelser`; äldre kopior utan dem går att återställa). Vid återställning
rensas även tidsfält som var tomma när kopian togs.

Läs först in dokumentlagret och de sparade råsvaren i en ombyggd graf.
Återställningen matchar observationerna på id och redovisar saknade mål i
`saknas`. Den återskapar manuella `KAN_VARA`-kopplingar när både den
observerade personen och nyckelpersonen finns kvar.

Migration 17 tar bort de gamla observationstabellerna när de är tomma.
Om det finns äldre kartobservationer eller kandidater avbryts uppgraderingen
med ett felmeddelande så att materialet kan tas om hand.

#### Kunskapsgraf till svaret

När Neo4j är igång (`.venv/bin/python scripts/neo4j.py` + `.venv/bin/python scripts/load_graph.py`) erbjuds ett ego-nätverk ur
kunskapsgrafen som en hopfälld sektion (toggle) i fullbredd mellan svaret och
källistan — i både RAG-läget och utredningsläget. **Grafen byggs först när
användaren öppnar toggeln, inte automatiskt efter varje svar.** Det är då, och
bara då, som den valda LLM-backenden listar svarets nyckelentiteter
(`src/graph/answer_entities.py`). DeepSeek/OpenAI använder vald modell och
Claude använder Haiku för den lilla extraktionsuppgiften. Namnen slås upp i
grafen (`viz.lookup_centers`) och ritas med Cytoscape (st-link-analysis, ingår
i extran `.[graph]`). Resultatet (center-noderna) cachas per svar i session
state så att öppna/stänga eller andra reruns inte kör om den dyra extraktionen.
Cytoscape-komponenten kan dessutom inte monteras dold (ingen resize-hantering),
så grafen ritas oavsett bara när sektionen är synlig. `Visa kunskapsgraf` i
sidofältet styr om sektionen (toggeln) visas alls.

Grundgrafen visar **endast svarets entiteter** och relationerna mellan dem —
inte deras hela grannskap. Grafen är interaktiv: dubbelklick på en entitetsnod
fäller ut dess grannskap (relationer + dokument som nämner den), dubbelklick
på en dokumentnod öppnar PDF:en i ny webbläsarflik. Centernoder (svarets entiteter +
utfällda) märks med ★ i namnet. Inbyggd verktygsrad ger fullskärm och
zoom-passning.

I grafsektionen finns en sidopanel med:

- **Höjdreglage** — gör graffönstret större (400–1200 px).
- **Legend** — typ och färg för nodtyperna som ingår (Person, Plats,
  Organisation, Dokument).
- **Återställ** — tar bort utfällda noder. Utfällda noder sparas per svar och
  nollställs automatiskt vid nytt svar.
- **Dokumentlänkar** — grafens dokumentnoder som klickbara länkar; öppnar
  dokumentet i läsvyn, i samma flik som citatlänkarna i svaret
  (utan sidnummer om grafnoden inte har sida).

Grafen är frivillig: är Neo4j nere eller LLM-konfig saknas visas en kort notis
i stället, och sidofältets toggle "Visa kunskapsgraf" (på som standard)
stänger av hela steget. Entitetslistorna cachas per svar i session state, så
klick på PDF-knappar triggar inga nya LLM-anrop.

## Kunskapsgraf (Neo4j)

Utöver vektorsökningen kan arkivet byggas upp som en kunskapsgraf: en LLM
extraherar personer, platser, organisationer och relationer ur arkivtexten,
sida för sida. Grafen är ett **komplement** till RAG-sökningen, inte en
ersättning — LanceDB sköter fortfarande all sökning, medan Neo4j ger
relationsfrågor och visualisering. De två lagren delar nyckeln `pdf_stem`.

Extraktionen använder samma LLM som är konfigurerad i `generated/llm_config.json`
(samma config som Fråga-sidan/`scripts/llm_correct.py`); finns ingen config används Claude
Haiku som default. Flaggorna `--provider`, `--model`, `--base-url` och
`--api-key` skriver över den sparade konfigurationen för just denna körning.

Neo4j är obligatoriskt: `./install.sh` installerar podman (brew) och extran `graph`, och
`scripts/web.py` startar Neo4j före Streamlit (misslyckas det skrivs en rad till stderr och
webben startar ändå). Podman-maskinen behöver skapas en gång:

```bash
podman machine init --memory 4096
```

```bash
.venv/bin/python scripts/extract_entities.py --dry-run        # se omfång utan kostnad
.venv/bin/python scripts/extract_entities.py --limit 20       # provkörning
.venv/bin/python scripts/extract_entities.py                  # hela arkivet (~$60–120, gäller Claude Haiku)
```

Starta sedan Neo4j och ladda grafen. `.venv/bin/python scripts/neo4j.py` (podman) sköter allt —
startar podman-maskinen vid behov, genererar ett lösenord (sparas i
`neo4j/.password`, läses automatiskt av `scripts/load_graph.py`), skapar/startar
containern och väntar tills Neo4j svarar:

```bash
.venv/bin/python scripts/neo4j.py             # starta (skapar container + lösenord första gången)
.venv/bin/python scripts/load_graph.py        # ladda grafen — lösenordet plockas upp automatiskt
.venv/bin/python scripts/neo4j.py status      # kör den?
.venv/bin/python scripts/neo4j.py stop

# Genväg: ./neo4j.sh start, ./neo4j.sh stop eller ./neo4j.sh status
# Utan argument startar ./neo4j.sh Neo4j.
```

### Återkommande grafgranskning

Graf-sidans vy **Granska och uppdatera** är ett guidat flöde med stegen
**Analysera**, **Granska** och **Uppdatera**. Den hittar bland annat korta
personnamn, initialer, OCR-skräp, dubbletter och relationer med saknade eller
tvetydiga ändpunkter. Varje post visas för sig med ett kort källutdrag; hela
källsidan, PDF-länk, filter och historik är utfällbara. Ett beslut kan behålla,
utesluta eller ersätta just den förekomsten och måste motiveras.
Huvudknappen analyserar högst 20 källsidor per LLM-omgång och visar hur många poster som
återstår. Annan gräns, inklusive `0` för alla, ligger under avancerade
inställningar.
Originalet i `doc_entities` bevaras och beslutet slutar automatiskt att gälla
om sidan extraheras på nytt.

Under **Ersätt namn i hela grafen** kan du skapa en beständig, typbunden
namnregel. Regeln matchar versaloberoende och ignorerar extra blanksteg, men
matchar aldrig en annan entitetstyp. Exempelvis ersätter en organisationsregel
`RKA2` → `Rikskriminalen A2` alla sådana organisationsförekomster och deras
relationsändpunkter. Vyn räknar berörda omnämnanden, sidor och
relationsförekomster innan
regeln sparas. Originalet och ett uttryckligt manuellt ersättningsbeslut
bevaras; den senare har företräde. Reglerna ingår i synkens fingerprint, så en
förhandsvisning måste göras om om reglerna har ändrats.

Granskningen kan också köras med en namngiven LLM-profil. Modellen måste lämna
ett textbelägg som verkligen finns på källsidan och resultatet sparas som ett
förslag. Först när förslaget accepteras i Graf-vyn blir det ett granskningsbeslut.
LLM-förslag ändrar därför aldrig Neo4j direkt.

```bash
.venv/bin/python scripts/graph_review.py
.venv/bin/python scripts/graph_review_llm.py --profile "Standard" --limit 20
.venv/bin/python scripts/graph_sync.py
# Förhandsvisningen skriver ut kontrollkoden:
.venv/bin/python scripts/graph_sync.py --apply --expected <kontrollkod>
# Beslut vars objekt försvunnit efter en ny extraktion kan aldrig appliceras men
# blockerar uppdateringen tills de återställs (samma knapp finns i Graf-vyns steg 3):
.venv/bin/python scripts/graph_sync.py --reset-stale
# För en befintlig äldre graf i CLI: lägg till --adopt-legacy i både
# förhandsvisningen och appliceringen. UI:t hanterar detta automatiskt.
```

`graph_sync.py` jämför först den granskade projektionen med Neo4j. Vid
applicering måste kontrollkoden, målanslutningen och den levande grafen fortfarande
matcha förhandsvisningen. Importerade `NÄMNER`- och källförsedda `RELATERAR`-kanter
märks med `graph_owner='palmemordsarkivet'` och ersätts atomiskt; andra
Neo4j-data lämnas kvar. En äldre graf har omärkta projektkanter och kräver ett
uttryckligt engångsval i CLI:t att ta över dem innan de kan rensas. Det guidade
UI:t tar med dem automatiskt och visar omfattningen i förhandsvisningen. En
efterkontroll verifierar att inga avvikelser återstår. Kontrollkoder,
fingeravtryck och jobbid:n döljs i normalflödet och finns bara under avancerad
felsökning.

Kör du **Docker** istället för podman finns även en compose-fil:

```bash
cd neo4j && NEO4J_PASSWORD=... docker compose up -d
NEO4J_PASSWORD=... .venv/bin/python scripts/load_graph.py     # ladda grafen till Neo4j
```

> Podman-maskinen behöver ≥4 GiB minne för Neo4j:s 2G-heap:
> `podman machine set --memory 4096` (en gång, med maskinen stoppad).

> Om Fråga-sidan har sparat en dyrare modell (t.ex. Opus) i `llm_config.json`, kör
> `.venv/bin/python scripts/extract_entities.py --model claude-haiku-4-5-20251001` för att tvinga
> Haiku och hålla kostnaden nere.

`--jobs` (default 4) styr hur många sidor som extraheras parallellt — sidorna
i ett dokument är oberoende av varandra, så detta krävs för att hinna med hela
arkivet (~40 000 sidor) på rimlig tid. `--timeout` (default 120 s) sätter en
maxgräns per LLM-anrop; sidor som tar längre loggas som fel och försöks om vid
nästa körning.

Schema:

```
(:Dokument {stem, nr, titel})
(:Person {norm, namn})  (:Plats {norm, namn})  (:Organisation {norm, namn})
(:Dokument)-[:NÄMNER {sida}]->(entitet)
(entitet)-[:RELATERAR {typ, stem, sida}]->(entitet)
```

### Utforska i Neo4j Browser

Öppna Neo4j Browser på <http://localhost:7474> och logga in med användarnamnet
`neo4j` och lösenordet du satte i `NEO4J_PASSWORD`. Exempel-Cypher:

```cypher
MATCH (p:Person {norm: "stig engström"})<-[:NÄMNER]-(d:Dokument) RETURN d.titel, d.nr
MATCH (a:Person)-[r:RELATERAR]->(b) RETURN a.namn, r.typ, b.namn LIMIT 50
```

Extraktionen är idempotent — vilka sidor som behandlats spåras i
`doc_entities`-tabellen i state.db. Neo4j-grafen kan alltid byggas om från
grunden därifrån, och en omkörning av `scripts/load_graph.py` ger samma graf igen
(`MERGE`).

**Dokumentnoder.** `scripts/load_documents.py` (operationen *Ladda dokumentnoder*,
`--uri`, `--user`, `--batch`, `--text-dir`) läser in alla dokument ur
`document_meta` som `Dokument` med metadata, en `Sida`-nod per sida
(`<stam>#<sida>`, sidantalet räknas ur `generated/text/<stam>.txt` utan det tomma segment som filens avslutande `\f` ger) och
`Uppslag`, med kanterna `HAR_SIDA`, `INGÅR_I`, `HÄNVISAR_TILL` och `DEL_AV`.
Omkörning är idempotent; sidor och dokument som försvunnit ur arkivet städas
bort, men kunskapsgrafens `NÄMNER`/`RELATERAR` rörs aldrig. Steget körs sist i
Full pipeline och hoppas över med en varning om Neo4j inte är igång.

**Mordnattens ontologi.** `scripts/extract_mordnatten.py` (operationen *Extrahera
mordnatten*, `src/ontologi/run.py`) väljer sidor ur `data/ontologi/urval.json`
(serier i dokumentens uppslag, sökfrågor — hybridsökning, topp 20 per fråga, ingen
reranker —, hela dokument och enskilda sidor; uttryckliga före sök före serie),
skickar varje sida till en namngiven LLM-profil (`src/ontologi/llm.py`: Claude med en
tur utan verktyg, eller OpenAI-kompatibelt `chat.completions` med `max_tokens=8000`
och JSON-läge för OpenAI) och sparar råsvaret plus det kontrollerade svaret
(`ontologi.extraction.parse_response`) i `ontology_extractions` direkt efter svaret.
Användarprompten innehåller händelselistan, nyckelpersonerna och svarsschemat ur
`data/ontologi/schema.json` ordagrant, före sidtexten. Därefter läses sidorna in som
`Observation` → `KÄLLA` → `Sida` med vittnen, maskade
uppgifter, händelser, kartplatser och signalement (`src/ontologi/load_graph.py`), alla
med status `ogranskad`. **Vad som kontrolleras:** citatet (`utdrag`) måste stå på sidan,
annars förkastas observationen. Matchningen (`ontologi.citat.hitta_citat`) tål avstavning
vid radbrytning, OCR-skräp (`®&`, `lj`), blanksteg före skiljetecken och enstaka
bokstavsfelläsningar (högst ett byte per påbörjat hundratal tecken, aldrig en siffra), men
inte stycken ihopklippta med "..." eller utelämnade ord; det som sparas är sidans egen text
för träffen, så citatet står alltid ordagrant på sidan; ett vittnesnamn som inte står på sidan blir
okänt, ett maskerat vittnes roll som inte står på sidan tas bort, och `kan_vara` behålls
bara mot nyckelpersoner vars alias står i citatet. Schema v2 kontrollerar mer — se
*Säker extraktion* nedan. Händelsekoppling, beskrivningar och en relativ tids `relation`
(riktning, närhet, ankare) kontrolleras inte — de är modellens tolkning och är alltid
märkta `ogranskad` tills någon granskat dem. Härledda tider bygger på `relation` och är
alltså också overifierad tolkning. Varje ankarhändelse i
`data/ontologi/ankarhandelser.json` har `belagg` (lista av `stem`, `sida`, `citat`,
`anteckning`); en händelse utan belägg är obelagd och varje körning varnar
`N händelser saknar belägg …` tills de lagts till (Mordnatten → Händelser). Ett belägg
vars sida saknas eller vars citat inte längre står på sidan ger varningen
`N belägg stämmer inte längre mot sidtexten (första: …)` i varje körning och
`⚠ N belägg stämmer inte` i händelseväljaren.
Den gamla nyckeln `"utkast"` är borttagen och avvisas vid inläsning. Filen är sanningen:
grafen får bara en kopia som `(Händelse)-[:BELÄGG {citat, anteckning}]->(Sida)`, och
inläsningen varnar när ett belägg pekar på en sida som saknas i dokumentlagret (även
vyn Händelser efter sparande). En händelse som tagits bort ur filen tas bort ur grafen
när inga observationer avser den, annars märks noden `borttagen = true`. Flaggor: `--profile`, `--max-pages` (100; kostnadsbromsen,
0 = urvalsfilens `max_sidor`), `--dry-run` (antal sidor per skäl, de tio första och
uppskattad kostnad `(tecken/4 + 1500) · inpris + 2500 · utpris` per sida ur profilens
priser, annars `kostnad okänd`; skriver ingenting), `--force` (extrahera om granskade
sidor vid ny schemaversion eller ändrad händelselista — oförändrade sidor, alltså samma
text, schemaversion och händelsefingeravtryck (`handelser_fp`), väljs
aldrig om, inte ens med `--force`), `--load-only` (bara
inläsning av alla sparade rader), `--jobs` (samtidiga anrop), `--uri`, `--user`,
`--text-dir`. Utan `--profile` används standardprofilen, och körningen varnar med dess
namn. **Köra om efter byte av modell eller prompt:** höj `schemaversion` i
`data/ontologi/schema.json` — det väljer om redan extraherade sidor med oförändrad text.
Höj den varje gång prompten, schemat eller modellen ändras. Ändrade ankarhändelsers id,
namn eller beskrivning väljer om sidor av sig självt (händelsefingeravtrycket
`handelser_fp`, migration 18); en ändrad *tid* gör det inte, eftersom tiderna inte står i
prompten. Granskade sidor väljs då om bara med `--force`. Kan grafen inte läsas (Neo4j nere eller lösenord saknas)
behandlas alla sidor som redan har en rad i `ontology_extractions` som granskade, med en
varning, så att granskade observationer aldrig skrivs över i blindo. Återförsök:
429/5xx/nätfel upp till fyra försök (2, 4, 8 s); 401/402/403
eller 429 efter sista försöket stoppar körningen efter att det sparade lästs in (felet
skrivs i `errors.log`). Ett avklippt svar (slutorsak annan än `stop`/`end_turn`, t.ex.
`length`), ett svar som inte går att tolka (`ogiltigt svar`) och ett oväntat fel på en
sida sparas inte: sidan räknas som misslyckad, skrivs i `errors.log` och tas om nästa
körning medan övriga sidor fortsätter. Ett giltigt svar utan observationer sparas.
Under extraktionen visar `./extract_mordnatten.sh` behandlade sidor, procent,
antal misslyckade och ETA efter varje avslutad sida. Raden visar även sparade
sidor/min och, när det finns rapporterade utdata-token från sparade sidor,
utdata-token/s. Båda måtten använder väggtiden sedan extraktionen startade och
summerar arbetet från alla parallella anrop. ETA blir tillgänglig efter
första sidförsöket och utgår från den uppmätta takten för alla arbetare. Grafens
inläsning sker efter extraktionen och ligger utanför uppskattningen.
Utdata är begränsat till 8 000 token (`ontologi.llm.MAX_TOKENS`); ett riktigt svar
ligger kring 2 400, så ett svar som når taket är nästan alltid en upprepning där
modellen fastnat på OCR-skräp. Avklippta försök räknas i `ontology_failures`, och en
sida som klippts av två gånger (`ontologi.selection.MAX_FORSOK`) med samma text,
schemaversion och händelsefingeravtryck väljs inte igen — den syns som `upprepade_fel` i torrkörningen. `--force`
tar med den igen (t.ex. med en annan modell), ny text, ny schemaversion eller ändrade
händelser nollställer
räkningen, och ett lyckat försök tar bort den.
Svarar inte Neo4j ligger råsvaren kvar och körningen avslutas med en varning om att
köra `--load-only` senare. Slutraden: `Mordnatten: E sidor extraherade (T token in,
U ut), O observationer, V varningar.`; tolkningsvarningarna grupperas per prefix på
debugnivå. Admin kräver en bekräftelse före start.

**Säker extraktion (schema v2).** Principen är hellre ingen uppgift än en gissad.
`tid` är ett objekt: `typ` (`klockslag`, `relativ`, `saknas`), `text` (tidsuppgiften
ordagrant), `klockslag_fran`/`klockslag_till` (`HH:MM`) och `relation` (`riktning`
före/efter/under, `narhet` strax/en stund/obestämd, `ankare` = händelse-id). Modellen får
aldrig räkna fram ett klockslag ur en relativ uppgift; `tid.text` måste stå som hela ord
på sidan, och ett klockslag godtas bara när timmen (24-timmars eller timme−12) står som
tidsuttryck i `tid.text` — fristående tal 0–23 (ev. efter `kl`, `kl.`, `klockan`) med
valfritt `.MM`/`:MM`, eller `HHMM`, aldrig inuti ett datum — och minuterna ≠ 00 står i
samma tidsuttryck eller som "MM minuter"; annars blir tiden `saknas`. Händelsernas tider står inte i prompten. En relativ tid härleds vid
läsning (`ontologi.tider.harled`/`effektiv_tid`) ur ankarhändelsens fönster och
marginalerna i `data/ontologi/tidsmarginaler.json` (`strax` 0–10 min, `en stund` 5–30,
`obestämd` 0–60; `efter` räknas från fönstrets slut, `före` från dess början, `under` är
fönstret självt, allt kapat till 00:00–23:59) och sparas aldrig; härledda tider märks
`(härledd)` i tidslinje, karta, MCP-verktyg och graf och jämförs inte i
motsägelsekontrollen, som bara jämför `klockslag`. Plats, signalement (även `min`/`max`,
som måste stå som tal i `varde_text`), `osakerhet` och vittnets roll (för alla vittnen,
inte bara maskerade) måste stå som hela ord på sidan, annars tas värdet bort (hela observationen behålls). `vittne` har
`talande_ar_forhord`. Prompten får dokumentets titel; `ontologi.titelnamn` tolkar den
till ett personnamn eller `None` (relationsord, roller, platser, ensamma icke-initialord,
versaler och genitiv-s ger `None`) och `bestam_namn` väljer vittnets namn: sidans namn som
liknar titelnamnet får titelns stavning (`namn_kalla = titel`, OCR-stavningen i
`namn_ocr`), annars sidans namn (`sida`, utan bekräftelse), och titelnamnet ensamt bara
vid `talande_ar_forhord` utan sidnamn när det inte är initialer och efternamnet står på
sidan. Anger filnamnet ett förhör eller ett vittne går namnet där (`filnamnsvittne`) före ett annat namn på sidan. I grafen får `Observation` `tid_typ`, `tid_text` och `relation_*`, `Vittne`
`namn_kalla`, `namn_ocr` och `initialer`; `SAMMA_PERSON`-förslag skapas bara för
titelnamn (`skal: 'titelnamn'`, inte initialer).

**Rättning och säkerhetskopia.** Rättning av en observations tid i Mordnatten har
tidstyperna klockslag, relativ (riktning, närhet, ankarhändelse) och saknas, och
ursprungsvärdet sparas (`original_*`). Säkerhetskopian är format version 2 (tidstyp,
relation och original) och vägrar en version 1-kopia. Sparar du en händelseändring som
gör redan extraherade sidor inaktuella (ändrat id/namn/beskrivning) varnar vyn
Händelser och sparar först vid ett andra tryck.

**Nollställ mordnatten (`reset-mordnatten`).** `./reset_mordnatten.sh` (flaggor `--uri`,
`--user`; Admin → Databas, med bekräftelse) tömmer `ontology_extractions` och
`ontology_failures` i state.db och grafens extraktionsnoder (`Observation`, `Vittne`,
`MaskadUppgift`, `ObserveradPerson`, `Egenskap` samt borttagna `Händelse` utan `AVSER`).
Dokumentlagret, ankarhändelser, belägg, kartplatser, nyckelpersoner och kunskapsgrafen
rörs aldrig. Grafen töms först och state.db bara om grafen lyckades: saknas Neo4j eller
lösenord avbryts körningen (`Neo4j svarar inte — ingenting har tagits bort. Kör igen när
Neo4j är igång.`, rad i `errors.log`) utan att något tagits bort. Det går inte att ångra
och granskningsbesluten försvinner — kör `./neo4j_backup.sh` först. Kopian är ett arkiv:
besluten kan inte appliceras på en ny extraktion, eftersom observations-id:t bär
extraktionens hash.
Behövs före pilotkörningen av schema v2 (se *Piloten* i [kom-igång](kom-igang.md)).

### Maskinkontroll av mordnatten (`verify-mordnatten`)

Operationen *Maskinkontrollera mordnatten* (`scripts/verify_mordnatten.py`, `./verify_mordnatten.sh`,
`src/ontologi/verify_run.py`) låter regler och en andra LLM-modell kontrollera de
**ogranskade** observationerna mot källsidan. En observation blir `maskinkontrollerad`
bara om alla kontroller går igenom. Allt annat går till människans granskningskö med
maskinens utfall och skäl. Maskinen sätter aldrig `godkänd`, `rättad` eller `avvisad`
och rättar aldrig värden.

**Kontrollerna.** Reglerna (`src/ontologi/verify_rules.py`, utan LLM) är `utdrag`
(citatet står på sidan), `motsagelse` (observationen ingår inte i en motsägelse mot
aktiva observationer), `osakerhet` (tom), `tid` (klockslaget står ordagrant i
utdraget: `23.21`, `23:21` eller `kl 2321`; en tid som bara kan härledas godkänns inte),
`plats` (platsnamnet eller en del av det ur `data/karta/platser.json` står i utdraget;
registret har inga alias ännu, och namnen jämförs som hela ord) och `maskad_roll`.
Regelfel stoppar inte modellanropet, så att människan får ett förslag. Den andra
modellen (`src/ontologi/verify_llm.py`) får sidtexten, utdraget och de tolkade
fälten och svarar per fält (`tid`, `handelse`, `plats`, `observerade`, `signalement`)
med `stämmer`, `stämmer_inte` eller `kan_inte_avgöra`, en motivering, ett citat och
ett eventuellt förslag. Prompten och svarsschemat ligger i `data/ontologi/kontroll.json`
och versioneras med `verify_version`. Ett citat som inte står på sidan (hela ord) gör
fältet till `kan_inte_avgöra`. Förslag med okänt id eller ogiltigt klockslag släpps.
Utfallet blir `maskinkontrollerad` bara om inga regler fallit och alla fält är
`stämmer` och ingen spärr gäller. Annars blir det `till_granskning`, med skälet i
`reasons` (till exempel `regler: utdrag; fält: plats`).

**Urval.** En observation väljs när den har status `ogranskad`, sidans nuvarande
text och extraktion stämmer (`text_hash`), den saknar rad för aktuell `verify_version`
(`--force` tar med även de som redan har en rad) och felräknaren inte nått två försök.
`--max-observations` (standard 200, 0 = ingen gräns) begränsar körningen. Observationer
som extraherats av samma modell som kontrollerar hoppas över med en varning.
Modellerna jämförs efter att leverantörsprefixet tagits bort och gemener använts.
`--dry-run` visar urvalet, skälen till bortvalen och kostnaden ur profilens priser
(annars `kostnad okänd`), utan anrop. Profilen löses före första anropet; okänd profil,
fel backend eller saknad nyckel ger `OperationFailed`.

**Felhantering.** Ett avklippt eller ogiltigt svar sparas aldrig. Det räknas i
`ontology_verification_failures`, och efter två försök med samma `verify_version`
väljs posten inte om förrän versionen höjs. Fatala fel (401/402/403) stoppar nya anrop
som i extraktionen. Lyckade svar sparas direkt i `ontology_verifications`, så ett
avbrott tappar inget som redan är klart. Loggen har en debugrad per hoppad post
(skäl, aldrig hela sidtexter) och en summering per körning.

**Statusmodellen.** Alla statusvärden och mängder finns bara i `src/ontologi/status.py`
(`tests/test_ontologi_status.py` underkänner statussträngar i andra moduler). Cypher får
listorna som parametrar eller via `status.cypher()`.

| Status | Betydelse |
|---|---|
| `ogranskad` | Extraherad, ingen kontroll eller ett mänskligt beslut ännu |
| `maskinkontrollerad` | Alla kontroller gick igenom. Aktiv i tidslinje, karta och motsägelser, men **inte mänskligt granskad** |
| `godkänd`, `rättad`, `avvisad` | Mänskliga beslut (`review.py`). Gäller alltid före maskinen |
| `inaktuell` | Ersatt av en ny extraktion |

Mängderna är `AKTIVA` (ogranskad, maskinkontrollerad, godkänd, rättad),
`MANSKLIGT_GRANSKADE` (godkänd, rättad, avvisad), `MANSKLIGT_GODKANDA` (godkänd,
rättad: det som `bara_granskade` filtrerar på och som MCP-verktygen använder),
`OMEXTRAHERBARA` (ogranskad, maskinkontrollerad) och `UTESLUTNA` (avvisad, inaktuell).
En ny extraktion tar bort ogranskade och maskinkontrollerade observationer med annan
hash och lämnar mänskliga beslut kvar som `inaktuell`. En sida med bara maskinkontrollerade
observationer räknas inte som granskad och extraheras om.

**Projektion till grafen.** I slutet av varje körning (alla ej återkallade maskinkontrollerade rader för aktuell `verify_version`, så en avbruten körning tas igen nästa gång) och vid `--load-only` sätts
`status = 'maskinkontrollerad'` och `maskinkontrollerad_at` på observationen. Villkoret
`status = 'ogranskad'` ligger i samma Cypher-sats, så ett mänskligt beslut aldrig skrivs
över. Bara kontroller för aktuell `verify_version` projiceras, och återkallade
kontroller projiceras aldrig igen. Är Neo4j nere ligger raderna kvar, körningen
varnar och lyckas (exitkod 0). `--load-only` återställer statusen utan nya anrop. Att höja `verify_version` kontrollerar inte om redan
maskinkontrollerade observationer: bara `ogranskad` väljs, så skicka tillbaka dem med `--revert` för den gamla versionen.

**Spärren.** Felandelen räknas per (`model`, `verify_version`) och bara för de
observationer som dragits i stickprovet (`ontology_verification_samples`) och som
fått ett mänskligt beslut. `rättad` och `avvisad` räknas som fel. Kombinationen spärras
när minst `--min-judged` (standard 20) är bedömda och andelen fel är minst
`--max-error-rate` (standard 0,05). Då får nya kontroller från modellen utfallet
`till_granskning` med skälet `spärrad: felandel X %`. Redan satta poster ligger kvar. Spärren för en (modell, version) är kumulativ och släpper bara med ny `verify_version` eller genom att återkalla.
Steg ① visar spärren per modell, med felandel och antal bedömda, och knappen
**Återkalla alla från den här modellen**, som kräver att du bekräftar antalet.

**Återkallning.** `verify-mordnatten --revert --model <modell> --verify-version <version>`
(`--revert`, `--model` och `--verify-version` är dolda i Admin och nås via knappen i steg ①
eller från CLI:t). Återkallningen nollställer först grafen: alla maskinkontrollerade
observationer för kombinationen går tillbaka till `ogranskad`. Är Neo4j nere felar
operationen med `OperationFailed` och ingenting ändras i state.db. Därefter märks raderna
med `revoked_at`. En återkallning nollställer även observationen när en annan modell också
kontrollerat den, eftersom posten då ska tillbaka till människan. Mänskliga beslut rörs
aldrig.

**Admin.** Operationen visas i Flöden → Mordnatten som *Kontrollera mot källan*
och kräver en bekräftelse. Kör först *Visa urval och kostnad* (`--dry-run`). Flaggor:
`--profile`, `--max-observations` (200), `--dry-run`, `--force`, `--load-only`,
`--max-error-rate` (0,05), `--min-judged` (20), `--jobs` (LLM-standard), `--uri`,
`--user` och `--text-dir`.

**Vyn Granskning.** Statusraden överst visar antal ogranskade, okontrollerade,
maskinkontrollerade och i kön, spärrens läge och nästa steg: okontrollerade poster ger
① Förbered, poster i kön ger ② Granska, och maskinkontrollerade poster utan stickprov ger ③.
- **① Förbered** visar antal per status, profilval, knapparna **Uppskatta kostnad**
  (startar `--dry-run`) och **Kör maskinkontroll**, samt spärrens läge per modell och
  pågående jobb.
- **② Granska** visar en post i taget, med räknaren *Post X av N*, postens status
  (`ontologi.status.etikett`; `maskinkontrollerad` visas som
  "◐ maskinkontrollerad – inte mänskligt granskad") och `N att granska · M klara` med en
  förloppsindikator. Bara mänskligt granskade poster (godkänd, rättad, avvisad) räknas
  som klara; växeln **Visa även granskade** tar med dem i kön. Kortet har källan ritad av
  `source_view.render_source` (citatet i sitt sammanhang, hela sidan hopfälld och PDF-länk
  med markering), observationens fält och maskinens utfall per fält (✓, ✗ eller ?) med
  motivering och eventuellt förslag. Knapparna är **Godkänn**, **Godkänn förslaget** (när
  maskinen föreslagit tid, händelse eller plats; sätter `rättad` via
  `review.correct_observation` — ett föreslaget klockslag ger tidstypen `klockslag`,
  annars behålls tidstyp och relation), **Rätta…**, **Avvisa** och **Hoppa över**. Efter
  ett beslut visas nästa post. Filtren ligger i en hopfällbar rad och överlever vybyte.
  Motsägelser visas sida vid sida. Citerade sidor ingår i kön (skälet `citerad`).
- **③ Kontrollera kvalitet** visar felandelen per (modell, kontrollversion) och stickprovet.

**Filer.** `src/ontologi/status.py` (statusmodell), `verify_rules.py` (regler),
`verify_llm.py` (andra modellen), `verify_quality.py` (felandel och spärr),
`verify_graph.py` (projektion och återkallning i Neo4j), `verify_run.py` (flödet),
`review_flow.py` (statusrad, nästa steg och nästa post), `review_flow_ui.py`
(vyn Granskning), `data/ontologi/kontroll.json` (prompt, schema och `verify_version`),
`src/db/verifications.py` (SQL för de tre tabellerna, migration 19).

### Utforska i webgränssnittet

Webgränssnittet (`.venv/bin/python scripts/web.py`) har sidan **Graf** i menyn, som även öppnas från ett dokument (*Visa i grafen*)
eller en sökning (*Sök i grafen*, `?q=`). Överst står hur många dokument grafen
bygger på (`viz.graph_coverage`: dokument med minst en `NÄMNER`-kant). Sök en person,
plats eller organisation så ritas dess nätverk (relationer + dokument som
nämner den) som en interaktiv graf, och källdokumenten listas med
PDF-knappar. Kräver att Neo4j är igång (`.venv/bin/python scripts/neo4j.py`) och grafen laddad
(`.venv/bin/python scripts/load_graph.py`) — saknas det visar sidan en uppmaning i stället för fel.
Utöver grafsidan visas också ett ego-nätverk automatiskt under varje svar på
frågesidan (se *Kunskapsgraf till svaret* ovan).

**Fäll ut noder:** dubbelklicka på en entitetsnod i grafen för att lägga till
dess nätverk — så går det att vandra utåt från den sökta noden. Dubbelklick på
en dokumentnod öppnar PDF:en. Centernoder (sökta + utfällda) märks med ★;
*Återställ till sökt nod* i sidofältet fäller ihop igen. Återkommer en
relation i flera dokument kollapsas den till en kant märkt `×N`.

**Dokument och uppslag:** sökrutan hittar även dokument (nr som är lika med eller
börjar med sökordet, eller en titeldel, skiftlägesokänsligt) och uppslag
(`D-4991` och `d4991` hittar `D4991-00`) ur dokumentlagret
(*Ladda dokumentnoder* i Admin) i samma träfflista som entiteterna. Ett dokument
som center visar dess metadata (nr, titel, arkiv, datum, sidor …) med knappen
**Öppna PDF** och en graf över dess uppslag, hänvisningar (ut och in), förälder
och delar, andra dokument i samma uppslag och nämnda entiteter; ett uppslag
visar sina dokument. Dubbelklick på ett dokument öppnar PDF:en, på ett uppslag
eller en entitet gör den till center. Är flera center utfällda styr det senast
valda vyn (dokument/uppslag eller entitetsvyn). Saknas dokumentlagret visar
sidan `Dokumentnoderna är inte inlästa — kör Ladda dokumentnoder i Admin.`
Frågorna bor i `src/graph/viz.py` (`search_documents`, `fetch_document_ego`,
`fetch_uppslag_ego`, `assemble_document_graph`, `document_meta_rows`).

### Namnvarianter (entity resolution)

Samma person kan stavas på flera sätt i materialet. Två deterministiska steg i
`load_neo4j` motar det utan att gissa: `Efternamn, Förnamn` vänds till
`Förnamn Efternamn`, och ett ensamt efternamn (`Engström`) slås ihop med
fullnamnet (`Stig Engström`) **bara om exakt ett** fullnamn i samma dokument
matchar. Tvetydiga fall (dokument med både Olof och Lisbeth Palme) lämnas
orörda. Återstående varianter motas vid källan av en prompt-regel som kräver
konsekvent `Förnamn Efternamn`-form (gäller nya extraktioner). Efter ändrade
regler: töm grafen (`MATCH (n) DETACH DELETE n` i Neo4j Browser) och kör
`scripts/load_graph.py` igen.

## LLM-konfiguration (`generated/llm_config.json`)

Admin visar varje namngiven profil som en sammanhållen konfiguration: namn,
standardstatus, tjänst och modell redigeras i samma panel, medan endpoint och
miljövariabel ligger under **Avancerade inställningar**. Ny profil skapas först
när hela formuläret sparas; namnbyte, parameterändringar och standardval skrivs
tillsammans. Utredning väljer en profil per session.

Ett uttryckligt profilnamn i en operation, exempelvis `--profile NAMN`, måste
finnas i filen. Ett felstavat namn avbryter operationen före LLM-anropet och
byter aldrig tyst till standardprofilen. Detsamma gäller profilens
`backend_name`: ett namn som inte finns i backend-katalogen avbryter med ett
begripligt fel i stället för att köra jobbet mot katalogens första backend. Om
`api_key_env` lämnas tomt för en
känd molnbackend används i stället backendens standardvariabel, som
`DEEPSEEK_API_KEY` för DeepSeek eller `OPENROUTER_API_KEY` för OpenRouter;
lokala backends kan vara nyckelfria.

Profilerna lagras i `generated/llm_config.json`. Filen skapas automatiskt — ta
bort den för att återgå till standardprofilen (Claude Opus 4.8). API-nycklar
läses alltid från miljövariabler och lagras aldrig i filen. För en egen
OpenAI-kompatibel endpoint anger profilen endast miljövariabelns namn i
`api_key_env`.

```json
{
  "profiles": {
    "Standard": {
      "backend_name": "Claude",
      "provider": "claude",
      "model": "claude-opus-4-8",
      "base_url": ""
    }
  },
  "default": "Standard"
}
```

| Fält | Möjliga värden |
|---|---|
| `provider` | `claude` eller `openai`; DeepSeek, OpenRouter och egna endpoints använder det OpenAI-kompatibla protokollet |
| `model` | t.ex. `claude-opus-4-8`, `gpt-4o`, `deepseek-v4-flash`, `openai/gpt-4o` (OpenRouter) |
| `translate_default` | Profilen som översätter nya sidor i hela pipelinen. Sätts med kryssrutan **Använd som standard för översättning**; tomt = steget hoppas över |
| `default` / `web_search_default` | Standardprofilen för sidor och operationer, respektive profilen som är förstahandsval för webbsök i utredningsläget. Den första sätts med kryssrutan **Använd som standardkonfiguration**, den andra med **Använd som standard för webbsök** (grå för tjänster utan sök-API). Ett namnbyte följer med, och `web_search_default` som pekar på en borttagen profil faller tillbaka på standardkonfigurationen. |
| `base_url` | Tomt för molntjänster; URL för lokal endpoint (`http://localhost:1234/v1` för LM Studio) |
| `backend_name` | Visningsnamn i gränssnittet (valfritt) |
| `api_key_env` | Namnet på miljövariabeln som innehåller API-nyckeln; aldrig nyckelvärdet |
| `input_price_usd` / `output_price_usd` / `cache_hit_price_usd` | Priser i USD per 1M token för kostnadsräkningen. `cache_hit_price_usd` gäller cachade indata-token (DeepSeek cachar automatiskt); tomt = samma pris som `input_price_usd`. Utelämnade fält betyder "kostnad okänd". Hämtas automatiskt (se nedan) för leverantörer vars `/v1/models` anger pris — annars valfri manuell inmatning |
| `temperature` / `top_p` / `presence_penalty` | Valfria modellinställningar (0–2 / 0–1 / −2–2) som skickas med i OpenAI-kompatibla anrop; utelämnat = modellens eller serverns standard. Kontrolleras när profilen löses (`config.sampling_from_profile`) — ett fel värde stoppar körningen före första anropet. Claude-vägen tar inga sådana parametrar |
| `extra_body` | Valfritt JSON-objekt som skickas som extra fält i anropet, för modellspecifika val som tänkande: Qwen4/Gemma 4 i oMLX `{"chat_template_kwargs": {"enable_thinking": false}}`, OpenRouter `{"reasoning": {"effort": "low"}}`. Redigeras som JSON i Admin → LLM-konfiguration → *Modellinställningar* |

**Pris hämtas automatiskt när leverantören anger det.** OpenRouters `/v1/models`
innehåller ett `pricing`-objekt (USD per token) per modell —
`backends.fetch_model_pricing` räknar om det till USD per 1M token. Priset syns
på två ställen i Admins profilformulär: dels inline i **Modell**-rullistan för
varje modell (`openai/gpt-5.6-luna — in $0.2 / out $1.2 per 1M`, så
modeller går att jämföra utan att klicka igenom dem en och en), dels som
skrivskyddad text under "Avancerade inställningar" för den valda modellen i
stället för de tre manuella prisfälten — och de hämtade värdena sparas rakt av.
OpenAI och DeepSeek anger inget pris i sin `/v1/models`, så deras profiler (och
ett eget inskrivet modellnamn) faller tillbaka på de tre manuella fälten precis
som tidigare. Katalogen cachas tillsammans med modellistan i fem minuter
(`st.cache_data`, nyckelvärdet ingår aldrig i cache-nyckeln).

### Token och kostnad per profil

Varje avslutat svarsgenererande LLM-anrop i Utredning bokförs i `llm_usage` (state.db) under
profilens namn: antal anrop, indata-/utdata-token, cachade indata-token och
kostnad. Summeringen **ärvs mellan sessioner** — den nollställs inte när
webbläsaren laddas om — och visas både längst ner i Utrednings sidofält
("Totalt" och "Session", kompakt form `↑34k ↓8k`) och i Admin → LLM-profiler
vid varje profil (`Ackumulerat: … · senast <modell>`). Ett namnbyte flyttar
räknaren med profilen; **Ta bort** raderar den, så ett återanvänt namn inte ärver gamla
siffror.

Kostnaden hämtas i första hand från leverantören: Claude Agent SDK rapporterar
`total_cost_usd`, och OpenRouter rapporterar hela anropets kostnad i
och `usage.cost` — den siffran går före profilens priser och innehåller även
sökavgiften för `web_search`, som inte syns i något tokenfält. OpenAI och DeepSeek
rapporterar bara token, och då räknas kostnaden ur profilens priser. Saknas priserna visas `kostnad okänd` i
stället för en gissning, och summan märks som ofullständig när något anrop
saknade pris. Priserna slås upp när anropet görs — ändrar du dem i efterhand
ändras inte redan bokförd kostnad.

Två saker att känna till innan siffran läses som en faktura:

- **Bara Fråga-sidans svar räknas.** Kunskapsgrafens entitetsextraktion,
  Vittnesjämförelsen och bakgrundsjobbens LLM-anrop (entitetsextraktion,
  LLM-korrigering, kartextraktion) bokförs inte, så summan är en undre gräns för
  vad materialet kostat.
- **Claudes siffra är en uppskattning.** `total_cost_usd` beräknas lokalt av
  SDK:n utifrån en prislista som följer med verktyget. Med
  `CLAUDE_CODE_OAUTH_TOKEN` (Pro/Max) debiteras du per prenumeration, så talet
  visar vad anropen skulle ha kostat via API — inte en faktisk kostnad.

Token kommer alltid från leverantörens svar: `stream_options={"include_usage":
true}` för OpenAI-kompatibel streaming, `usage` per tur i MCP-läget och
`ResultMessage.usage` för Claude. Modul `src/llm_usage.py` är Streamlit-fri och
innehåller hela räkningen (parsning, prissättning av cache-träffar,
formatering).

### Visa/ändra konfigen utan webgränssnitt (`scripts/llm_config.py`)

Snabbaste sättet att se eller byta vald LLM utan att starta Streamlit.

Kör utan argument i en terminal startas en **interaktiv meny** där backend och
modell väljs ur samma backend-katalog som Admin (Claude / OpenAI / DeepSeek /
OpenRouter / oMLX / OpenAI-kompatibel). För OpenAI-kompatibla providers hämtas modell-listan
live från `/v1/models` (faller tillbaka på en inbyggd lista om endpoint eller
nyckel saknas), och konfigurerbara backends frågar efter endpoint-URL — samt
API-nyckel när ingen miljövariabel är kopplad. Admin använder samma katalog och uppdaterar sin lista högst
var femte minut, utan att lägga API-nyckelvärdet i cache-nyckeln. Körs skriptet
utan terminal (pipe/skript) skrivs i stället den aktuella konfigurationen ut.

```bash
.venv/bin/python scripts/llm_config.py                                              # interaktiv meny (terminal); annars visa konfig
.venv/bin/python scripts/llm_config.py --model claude-haiku-4-5-20251001            # byt modell (samma provider)
.venv/bin/python scripts/llm_config.py --provider openai                            # byt provider, modell återställs till providerns default
.venv/bin/python scripts/llm_config.py --provider openai --model gpt-4o --base-url https://api.deepseek.com/v1
.venv/bin/python scripts/llm_config.py --reset                                      # ta bort sparad konfig, tillbaka till defaults
```

Backend-katalogen (namn, modell-listor, endpoints) bor i `src/backends.py` och
delas mellan Admin, Utredning och `scripts/llm_config.py`.

## Bakgrundsjobb och adminsida

Produktionsflöden (download, OCR, kvalitet, ingest, LLM-extraktion, Neo4j) kan
köras i förgrunden som vanliga scripts eller som **bakgrundsjobb** från CLI
eller adminsidan (`src/sidor/8_Admin.py`). Jobbet startas som en fristående
worker-process och fortsätter även om webbläsaren eller Streamlit stängs.

### Jobbmodell (`admin_jobs` i `state.db`)

- Tabellen skapas av schema-migration 7 i `src/db/_schema.py`; all jobb-SQL ligger i
  `src/db/jobs.py` (konsumenter skriver aldrig egen SQL).
- Statusar: `queued` → `running` → `succeeded`/`failed`, eller via
  `cancel_requested` → `cancelled`; kraschade/omstartade jobb markeras
  `interrupted`.
- **Endast ett aktivt skrivande jobb åt gången**: `queued`, `running` och
  `cancel_requested` har `active_slot = 1`; det partiella unika indexet
  `admin_jobs_one_active` gör regeln atomisk även vid parallella startförsök.
- Parametrar sparas som normaliserad JSON i `params_json`. Parametrar markerade
  `secret` (t.ex. `--api-key`) avvisas i bakgrundsläget — API-nycklar läses i
  stället ur processmiljön (`CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY`,
  `OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `OPENROUTER_API_KEY`) och skrivs aldrig till JSON eller logg.

### Worker och livscykel

1. `scripts/jobs.py start <operation> [flaggor]` (eller adminsidans startknapp)
   skapar jobbraden, loggfilen `generated/admin_jobs/<id>.log` och startar
   `python -m operations.worker --job-id <id>` med `start_new_session=True`.
2. Workern claimar jobbet (`queued` → `running` + PID), startar en
   heartbeat-loop som skriver `heartbeat_at` minst var 5:e sekund och kör
   operationen med en jobb-context som skriver progress till SQLite och output
   till loggfilen.
3. Vid avslut skrivs ett terminaltillstånd och `active_slot` frigörs i samma
   transaktion. Ett ohanterat undantag ger `failed` med traceback i loggen.
4. `status`/adminsidan kör en reconcile: aktivt jobb med färsk heartbeat
   (< 15 s) eller levande process lämnas orört; gammal heartbeat utan process
   markeras `interrupted`. Signalering sker aldrig enbart utifrån ett sparat
   PID (återanvända PID:er). Ett pid-löst `queued`-jobb äldre än 60 s antas
   kvarlämnat och avbryts.

Efter en datoromstart markeras jobbet `interrupted`; starta samma idempotenta
operation igen för att slutföra arbetet.

### Progress och logg

- Strukturerad progress ligger i SQLite: `current_step`, `completed_units`,
  `total_units` och senaste `message`. Steg utan känd total har
  `total_units = NULL` och visas utan procentsiffra.
- Loggfilen `generated/admin_jobs/<id>.log` är append-only och tidsstämplad;
  kommandorader redigeras så att hemligheter (nycklar, token, lösenord) aldrig
  hamnar i loggen.
- `scripts/jobs.py log [--job-id X]` visar de sista 50 raderna;
  `log --follow` följer tills jobbet når ett terminaltillstånd.

### Avbryta

`scripts/jobs.py cancel [--job-id X]` och adminsidans Avbryt-knapp anropar
samma `request_cancel()`: status → `cancel_requested`, workern ser begäran via
heartbeat-loopen, externa barnprocesser får SIGTERM som processgrupp och efter
en grace-period SIGKILL. Ctrl-C i förgrunden ger exitkod 130. Redan committade
per-dokumentresultat behålls; ett avbrutet jobb markeras aldrig `succeeded`.

### Flöden (`src/sidor/11_Flöden.py`)

`src/workflows.py` beskriver flödena: `FLOWS` med numrerade steg (en operation med
formulär, eller en länk till en granskningsvy) och `extra`, delsteg som visas med
**Visa enskilda delsteg**. `ADMIN_OPERATIONS` är de operationer som i stället ligger i
Admin → Databas. Varje admin-synlig operation har exakt ett av de två hemmen
(`tests/test_workflows.py`), men får ingå i flera flöden. Bara det valda flödet ritas, och
`?flode=<id>` öppnar ett flöde direkt. Grafens och Mordnattens granskning öppnas med
`?vy=granska` respektive `?vy=Granskning`.

Jobbpanelen (`admin_ui.render_job_panel`) och korten (`admin_ui.render_operation`) är
gemensamma för Flöden och Admin och beskrivs nedan.

### Adminsidan (`src/sidor/8_Admin.py`)

Flikarna är **Jobbhistorik**, **Logg**, **Databas** (Neo4j, säkerhetskopior och
nollställning), **LLM-profiler** och **Inställningar** (sökvägar och promptar).
`?flik=<namn>` öppnar en flik direkt.


- Lokal, utan inloggning; exponerar bara produktionsflöden (installation,
  tester, tessdata och webbstart visas inte).
- Aktivt jobb-panel överst med operationens etikett, starttid, hur länge jobbet
  kört, progress eller steg, de fem senaste loggraderna (utan debug) och Avbryt;
  uppdateras med `st.fragment(run_every=...)` bara medan ett jobb är aktivt.
- Ett startat jobb bekräftas med en toast ("Sid-OCR startat"). Etiketten sparas i
  `session_state["job_started_label"]` och visas efter `st.rerun` — ett
  `st.success` före omritningen hinner aldrig synas.
- När inget jobb körs visar en resultatruta det **senaste** jobbets utfall (grön
  lyckades, röd misslyckades, gul avbruten) med sluttid och varaktighet. Lyckat
  jobb: de tre sista loggraderna (vad det kom fram till, t.ex. Neo4j-status).
  Misslyckat eller avbrutet: loggens `[error]`-rader utan traceback
  (`job_failure_reasons`), eftersom jobbets `error` bara anger exitkoden.
  Ett lyckat jobb visas i en timme (`is_old_success`), ett misslyckat tills det döljs.
  **Dölj** gömmer rutan för just det jobbet under sessionen. Jobbhistoriken visar
  samma felorsak (`job_failure_text`). Loggtolkningen ligger i `admin_ui.py`;
  sidan läser aldrig loggfiler själv (`test_admin_page_has_a_log_tab_that_owns_all_logging`).
- Flikarna har nyckeln `admin_tab` och en `on_change`-callback, så vald flik
  sparas på servern och speglas till `admin_tab_sparad`, som skickas som
  `default`. Utan nyckel räknas flikarnas identitet ur positionen: när toppen
  byts (resultatruta ↔ jobbpanel) vid start eller avslut blev flikarna ett nytt
  element och hoppade tillbaka till den första.
- **Logg**-fliken äger all loggning och använder hela sidbredden
  (`layout="wide"`): **ett** loggfönster med källväljare — **Systemlogg (nu)**
  (felloggen, som alla steg skriver till), **Webbsidorna** (`generated/web.log`,
  Streamlit-sidornas egen logg via `web_log.get_logger`: citatlänkar, Utredning,
  Sidgranskning) eller en av de senaste jobbloggarna.
  Förvalet är det körande jobbet, annars systemloggen. Webbsidornas debugrader
  skrivs direkt när växlingen slås på (inställningen läses vid varje debugrad),
  utan omstart av Streamlit; loggern sprider inte till rotloggern. Filtren — källa, nivå
  (Alla/Debug/Info/Varning/Fel), fritextsökning och debug-växlingen — ligger
  staplade i en smal vänsterkolumn, så loggfönstret får resten av bredden.
  Fönstret uppdateras automatiskt medan ett jobb körs. Läsningen skannar de sista
  5 000 raderna och visar högst 300 träffar, så en flera MB stor logg inte
  blockerar sidan. `job_service.read_log_tail` läser filen bakifrån i block på
  64 kB tills raderna räcker, så resultatrutan och Jobbhistoriken inte läser hela
  loggar vid varje omritning.
- **Debugloggning** slås på/av med växlingen i Logg-fliken. Inställningen sparas
  i `generated/admin_settings.json` och sätts som `PALME_DEBUG_LOG` för jobb som
  startas efter växlingen (pågående jobb påverkas inte). För förgrundskörning
  sätts samma variabel manuellt: `PALME_DEBUG_LOG=1 .venv/bin/python
  scripts/run_pipeline.py`. Debugrader skrivs via `ctx.log(..., level="debug")`
  och inkluderar bl.a. kommandoraden för varje underprocess, delta-beslut i
  ingest/normalize och Surya-fallbackens urval.
- Medan ett aktivt skrivande jobb finns är startknapparna för andra skrivande
  operationer avstängda; jobbstatus, logg och Neo4j-status förblir tillgängliga.
- API-nycklar visas eller lagras inte — sidan visar bara om relevant
  miljövariabel är tillgänglig. LLM-provider, modell och base URL sparas via
  den gemensamma konfigurationsmodulen (`generated/llm_config.json`).
- Varje operation är ett eget kort (`st.container(border=True)`) med rubrik (stegets namn
  i ett flöde, annars operationens etikett eller en kortare från `FORM_LAYOUT`) och en kort
  förklaring (`OPERATION_HELP`). Varje fält har sin förklaring bakom **?** vid fältet, och
  tester kontrollerar att inget fält saknar en.
- Bara de viktigaste fälten (`MAIN_FIELDS`) och obligatoriska fält syns direkt. Resten
  ligger hopfällda under **Fler inställningar** med sina standardvärden.
- Parametrar som är en fil (Sid-OCR:s PDF, *Slå ihop per-sida-text*:s dokument och
  LLM-korrigeringens textfil) väljs i en **filväljare** i stället för att skrivas:
  rullistan listas ur den katalog som hör till funktionens syfte
  (`FILE_PICKERS` — PDF-arkivet, dokument med per-sida-text i state.db, respektive
  `generated/text`), och listan cachas i en minut.
- Neo4j-operationerna (`neo4j-start`, `neo4j-stop`, `neo4j-status`) har inga
  parametrar och visas som ett gemensamt kort **Neo4j** först i Admin → Databas med
  knapparna Starta, Stopp och Status.
- Modell, provider och API-URL väljs med **LLM-konfiguration** (profilen). De
  äldre flaggorna `--provider`/`--model`/`--base-url` finns bara kvar i CLI:t och
  visas aldrig som fält i adminsidan.
- Fälten i ett kort grupperas per sort — **Alternativ** (kryssrutor, en per rad),
  **Inställningar** (val, text och tal) och **Sökvägar** (obligatoriska filer) —
  så att likartade fält hamnar intill varandra. Grupprubriken visas bara under
  *Fler inställningar*, och bara när där finns fler än en grupp.
- Formulär, validering och startknappar genereras ur samma operationsregistry
  som CLI:n, så parametrar/defaults är identiska. Parametrarna läggs i ett rutnät
  (`FORM_COLUMNS` fält per rad) eftersom sidan körs i full bredd; hårdkodade
  sökvägar injiceras tyst utan eget fält. Talfält får en smal, fast bredd
  (`FIELD_WIDTHS`, 170/180 px) — under ~148 px döljer Streamlit stegknapparna
  (`-`/`+`), och etiketten ritas därför separat ovanför fältet så att en lång
  titel inte tvingas radbrytas. Rader med bara talfält får en fast pixelbredd
  (`numeric_row_spec`: etikettens uppskattade bredd per kolumn), så två talfält
  ligger ~25 px isär i stället för att spridas ut över en sida i full bredd.
  Övriga rader läggs i ett 12-vikt-rutnät där etikettens längd styr kolumnbredden
  och resten blir en tom spacer.
  `FORM_LAYOUT` i `src/admin_ui.py` styr etiketter, knapptext och kortare
  rubriker per operation. Nedladdningarna (`download`, `download-wpu`) är
  `admin_visible=False`: de körs som första steg i `run-pipeline` eller via
  CLI:t (`scripts/download.py [--dry-run|--rebuild]`).

## Filer

| Fil | Vad |
|---|---|
| `scripts/jobs.py` | Starta/övervaka/avbryta bakgrundsjobb (`start`, `status`, `list`, `log`, `log --follow`, `cancel`) — delar registry med adminsidan |
| `scripts/install.py` | Installera pipeline/webgränssnitt via Homebrew och pip (Python-paket, tessdata, hunspell) |
| `scripts/run_pipeline.py` | Kör hela pipelinen i ett kommando: download → OCR → översättning → ingest → dokumentnoder i Neo4j (flaggor: `--skip-wpu`, `--skip-redo`, `--skip-translate`, `--with-llm`, `--profile NAMN`, `--jobs N`, `--test N`) |
| `scripts/download.py` → `src/download.py` | Hämta PDF:er från Drive |
| `scripts/download_wpu.py` → `src/download_wpu.py` | Ladda ner alla PDF:er från wpu.nu → `downloaded/wpu_files/` |
| `scripts/merge_wpu.py` → `src/merge_wpu.py` | Jämför wpu- och palme-text per fil, behåll bäst kvalitet |
| `scripts/setup_tessdata.py` | Sätt upp projekt-lokal `tessdata/` med swe_best |
| `scripts/ocr.py` | Full OCR-pipeline (Tesseract → Surya-fallback för Tesseract-fel → kvalitet → Surya på dåliga sidor); `--redo` kör om dåliga filer/sidor |
| `scripts/ocr_tesseract.py` | Bara Tesseract-steget (textextraktion + ocrmypdf) |
| `src/ocr_db_helper.py` | CLI-hjälpare för tesseract-steget: tesseract-status och `text_mtime`-stämpling i `state.db` |
| `scripts/ocr_pages.py` → `src/ocr_pages.py` | Per-sida OCR (Tesseract/Surya), lagrar sidtext och metadata i `state.db` |
| `scripts/rescan_page.py` → `src/operations/rescan.py` | Skanna om en sida (`ocr_pages.py --force`) eller återställ en historisk läsning; historiken i `pdf_page_readings` |
| `scripts/rescan_pages.py` → `src/operations/rescan_pages.py` | Massomskanning av sidor under en poängtröskel; behåller den bättre läsningen, underkända sparas som `rejected` |
| `src/operations/page_readings.py` | Delade hjälpare för `rescan-page`/`rescan-pages`: motorlista, `ocr_argv`, vision-profilkontroll, arkivera/återställ/underkänn läsning, `comparison_score` |
| `src/llm_vision.py` | Bildmotorn `llm-vision`: OpenAI-kompatibel LLM-profil skriver av sidbilden som Markdown (exitkod 4 vid fatalt tjänstefel) |
| `scripts/merge_pages.py` → `src/merge_pages.py` | Slå ihop per-sida-text från `state.db` in i `generated/text/<stem>.txt` |
| `scripts/build_user_words.py` → `src/build_user_words.py` | Bygg `tessdata/swe.user-words.auto` från `generated/text/*.txt` |
| `scripts/quality.py` → `src/quality.py` | Heuristisk kvalitetsbedömning av `generated/text/*.txt` (`--per-page` finns) |
| `src/page_quality.py` | Sidpoäng, språk och påhittade slingor per sida (används av `quality.py --per-page` och `rescan-pages`) |
| `scripts/normalize.py` → `src/normalize_text.py` | Regelbaserad OCR-normalisering (körs automatiskt av `scripts/ocr.py`) |
| `src/spelling.py` | Troliga felstavningar: förslag, rättad söktext och tips i läsvyn |
| `scripts/translate.py` → `src/translate.py` | Översätter sidor på andra språk till svenska, vid sidan av originalet |
| `scripts/llm_correct.py` → `src/llm_correct.py` | LLM-korrektion av dåliga OCR-sidor via Claude Haiku |
| `scripts/detect_redactions.py` → `src/operations/detect_redactions.py` | Kör redaktionsdetektering på befintliga text/OCR-par, parallellt i separata processer (`--jobs`) — aldrig trådar, eftersom PDFium inte är trådsäkert; dör en arbetsprocess körs de drabbade filerna om en i taget så att bara den skyldiga filen blir ett fel |
| `scripts/ingest.py` → `src/rag/ingest.py` | Bygg vektorindex (LanceDB + BM25 FTS) och fyll `document_meta` |
| `src/dokumentmeta.py` | Tolkar filnamnsstammar efter form (`parse_stem`) till metadata för `document_meta` och ger LanceDB:s `nr`/`titel` (`lance_name_fields`) |
| `src/rag/ask.py` | Frågefunktioner — RAG-läge och MCP-läge (importeras av Fråga-sidan och mcp_server), `format_leads` för CLI:ts spårutskrift samt `stop_notice` som flaggar avklippta modellsvar |
| `src/rag/mcp_server.py` | MCP-server för arkivsökning, sidläsning, ontologiverktyg, webbsök och spår (startas av ask.py/Utredning.py) |
| `src/utredningsspar.py` | Konversationens spårlista för utredningsläget (Streamlit-fri): registrera spår, status, beläggsfilter mot sedda källor och sammanfattningen som skickas till modellen |
| `src/prompts.py` | Redigerbara systempromptar (RAG/MCP): default-texter samt läsning/skrivning av overrides |
| `generated/llm_config.json` | Sparad LLM-konfiguration (backend, modell, URL) — se ovan |
| `generated/prompts.json` | Sparade prompt-overrides (nycklarna `rag` och `mcp`) — se *Redigerbara promptar* ovan |
| `src/config.py` | Läser/skriver `generated/llm_config.json` (delas av Fråga-sidan och llm_correct) |
| `src/backends.py` | Delad backend-katalog (Claude/OpenAI/DeepSeek/OpenRouter/oMLX/custom) + `fetch_models`/`available_models`/`fetch_model_pricing` — delas av Fråga-sidan och `scripts/llm_config.py` |
| `scripts/llm_config.py` → `src/llm_config_cli.py` | Visa/ändra `generated/llm_config.json` utan webgränssnittet (interaktiv meny i terminal) |
| `src/citations.py` | Slår upp `[Nr X, sida Y]` (även `[Nr X, sida Y, Z]` och sida-lösa `[Nr X]`) och WPU-prefix som `[Pol-..., sida Y]` mot PDF:er och renderar citatlänkar; hanterar även WPU-stammar där dokument-ID och titel sitter ihop utan avskiljare, avkortade id (`…`) som löses bara när prefixet är entydigt, och tillbakasyftningar som `[samma dokument, sida Y]`/`[samma sida]` |
| `src/workflows.py` → `src/sidor/11_Flöden.py` | Arbetsflödena: steg, delsteg och vilka operationer som hör till Admin |
| `src/webapp.py` | Startfil för webbgränssnittet: menyn och vilka sidor som finns |
| `src/live_answer.py` | `LiveAnswer`: LLM-svar i en egen tråd som överlever sidbyte; samlar text, steg och usage tills sidan hämtar dem |
| `src/search_workbench.py` → `src/sidor/0_Sök.py` | Sök: träffar per dokument, stavningsvarianter, utdrag med markerade ord |
| `src/page_review.py` → `src/sidor/10_Läs.py` | Läsvyn: PDF-sida bredvid text, sökning i dokumentet, bokmärke och anteckning |
| `src/web_log.py` | Streamlit-sidornas logg: `get_logger(namn)` skriver till `generated/web.log` i jobbloggarnas radformat (`<tid> [nivå] namn: meddelande`); debugrader bara när Debugloggning är på (`admin_settings.json` eller `PALME_DEBUG_LOG`), visas som källan **Webbsidorna** i Admin → Logg |
| `src/Utredning.py` | Streamlit-sida för frågor (RAG, MCP och Jämför källor, valda med en segmenterad kontroll), token-/kostnadsräknare, svarsgraf, sparknapp, källbokmärken samt facett-/fuzzy-sökfilter i sidofältet |
| `src/llm_usage.py` | Token- och kostnadsräkning för LLM-anrop (Streamlit-fri): parsning av leverantörernas usage, prissättning inkl. cache-träffar och formatering av räknaren |
| `src/casebook_ui.py` | Delade Streamlit-komponenter: kompakt sidhuvud (`render_page_header`), utredningspärm, källbokmärken och anteckningar |
| `src/sidor/2_Utredningspärm.py` | Streamlit-sida för sparade fråga/svar-spår, bokmärkta källor och anteckningar |
| `src/facets.py` | Facetterad sökning: entiteter ur `doc_entities` → filtrera sökträffar |
| `src/search_fuzzy.py` | OCR-tolerant fuzzy-sökning (difflib token-index över chunk-korpusen) |
| `src/redactions.py` | Räknar `[MASKAD]` per dokument ur `pdf_pages` (Sök → Bara maskerat) |
| `scripts/unmask_redactions.py` → `src/unmasking/run.py` (+ `targets.py`, `agent.py`, `tools.py`, `validation.py`) | Operationen `unmask-redactions`: LLM-härledd omaskning med arkivsök och valfri webbsök, beläggvalidering och sparning i hypoteslagret; `src/db/unmasking.py` har SQL:en |
| `src/sidor/12_Omaskning.py` | Granskningsvyn Omaskning: mål i sammanhang, förslag, belägg, godkänn/avvisa och senaste körningar |
| `src/page_review.py` → `src/sidor/9_Sidgranskning.py` | Sidgranskning: PDF-sida bredvid text/Markdown/layout/blankettfält, omskanning och återställning via `rescan-page` |
| `src/pdf_repair.py` | Reservväg för PDF-sidor som PDFium inte kan ladda: läser dem ur en tillfällig qpdf-lagad kopia (`open_pdf`) |
| `src/compare.py` | Vittnesjämförelse (korsförhörsläge — letar motstridiga uppgifter) |
| `src/ontologi/vittnen.py`, `vittnen_ui.py` | Rätta vittnesnamn, byt eller bekräfta vittne och varna när titeln nämner någon annan |
| `src/ontologi/view.py` → `src/sidor/7_Mordnatten.py` | Tidslinje, karta, motsägelser och vyerna Händelser, Granskning och Identiteter |
| `src/ontologi/citat.py` | Citatmatchning mot OCR-text (avstavning, skräptecken, enstaka felläsningar); ger sidans egen text för träffen |
| `src/ontologi/tider.py` (+ `data/ontologi/tidsmarginaler.json`) | Härledning av relativa tider ur ankarhändelsens fönster och marginaler; sparas aldrig |
| `src/ontologi/titelnamn.py` | Personnamn ur dokumenttiteln (hellre `None`), `liknar` och `bestam_namn` för vittnets namn och namnkälla |
| `scripts/reset_mordnatten.py` → `src/ontologi/reset.py` | Operationen `reset-mordnatten`: töm extraktionen i state.db och grafen |
| `src/ontologi/handelser_ui.py` (+ `handelser_store.py`, `source_view.py`, `sidtext.py`) | Vyn Händelser: rättning av ankarhändelser, belägg med hashkontroll, källtext med markerat citat |
| `src/ontologi/pdf_markering.py` | Markerad PDF-kopia: citatets rader som `Highlight`-annoteringar ur OCR-PDF:ens textlager (`generated/pdf_markerade/`) |
| `src/ontologi/review_flow.py` + `review_flow_ui.py` | Vyn Granskning (①②③), statusrad, nästa steg och kö-navigering |
| `scripts/verify_mordnatten.py` → `src/ontologi/verify_run.py` (+ `status.py`, `verify_rules.py`, `verify_llm.py`, `verify_quality.py`, `verify_graph.py`, `data/ontologi/kontroll.json`) | Maskinkontroll av mordnattens observationer: regler, andra modellen, spärr, projektion och återkallning |
| `src/map_extract.py` | Platsmatchning för extraktionen i Mordnatten |
| `scripts/extract_entities.py` → `src/graph/extract_entities.py` | Entitets-/relationsextraktion till `doc_entities` i state.db (Claude Haiku) |
| `scripts/load_graph.py` → `src/graph/load_neo4j.py` | Ladda den granskade grafprojektionen från state.db till Neo4j |
| `scripts/load_documents.py` → `src/graph/load_documents.py` (+ `src/graph/document_rows.py`) | Ladda dokument, sidor, uppslag, hänvisningar och delar till Neo4j |
| `scripts/extract_mordnatten.py` → `src/ontologi/run.py` (+ `config.py`, `extraction.py`, `selection.py`, `llm.py`, `load_graph.py`) | Mordnattens observationer: urval, LLM per sida, råsvar i `ontology_extractions`, inläsning i Neo4j |
| `scripts/graph_review.py` → `src/graph/review.py` | Regelbaserad kvalitetskontroll av entiteter och relationer |
| `scripts/graph_review_llm.py` → `src/graph/review_llm.py` | Källbunden LLM-granskning som sparar manuellt godkända förslag |
| `scripts/graph_sync.py` → `src/graph/review_service.py` | Förhandsvisa, transaktionellt uppdatera och efterkontrollera Neo4j |
| `scripts/neo4j.py` → `src/operations/neo4j.py` | Starta/stoppa Neo4j via podman (genererar lösenord → `neo4j/.password`) |
| `src/graph/viz.py` | Bygg ego-nätverk (flera center) + Cytoscape-konvertering för grafvyerna |
| `src/graph/answer_entities.py` | Vald LLM-backend listar nyckelentiteter ur ett RAG-svar — DeepSeek/OpenAI använder vald modell, Claude använder Haiku |
| `src/sidor/3_Graf.py` | Streamlit-grafsida: utforska nätverket eller granska noder/relationer med källtext och LLM-förslag |
| `neo4j/docker-compose.yml` | Neo4j 5 för kunskapsgrafen med Docker (Browser på :7474) |
| `scripts/web.py` | Startar Streamlit-servern |
| `*.sh` i projektroten | Tunna genvägar till `scripts/*.py` (`./ingest.sh` = `.venv/bin/python scripts/ingest.py`); en per entrypoint, ingen egen flaggparsning eller logik |
| `src/operations/` | Delat operationslager: modeller, registry, CLI, `job_service`/`worker`, OCR/redactions/pipeline/neo4j-orkestrering |
| `src/admin_ui.py` + `src/sidor/8_Admin.py` | Lokal Streamlit-adminsida: bakgrundsjobb, operationer och LLM-inställningar |
| `src/db/` | SQLite-state (paket; `__init__` re-exporterar allt som `db.X`, `tests/test_sql_boundary.py` förbjuder SQL utanför paketet): versionsstyrt schema + CRUD + delta-queries, inklusive `admin_jobs`, grafbeslut/LLM-förslag, utredningspärm, källbokmärken och anteckningar |
| `tests/fixtures/state_db_v4.sql` + `tests/fixtures/state_db_v5_missing_surya.sql` | Gamla state-db-fixtures som verifierar schema-migreringar |
| `tessdata/swe.user-words` | Palme-specifika ord (committat) |
| `tessdata/tesseract.config` | `preserve_interword_spaces 1` (committat) |
| `data/karta/platser.json` | Platsregister för ontologin |

### Bonus: kvalitetskoll

```bash
.venv/bin/python scripts/quality.py --top 30      # visa värsta 30 filer
.venv/bin/python scripts/quality.py --histogram   # poängfördelning, 10 poäng per rad
.venv/bin/python scripts/quality.py --rebuild     # tvinga om-bedömning av alla filer
```

Poäng 0–100 per fil, inkrementellt (bara filer vars `text_mtime` är nyare än `scored_at`). `--top` och `--histogram` läser ur `quality`-tabellen och fungerar även när inget behöver poängsättas om. Histogrammet visar dokument (`quality`) och sidor (`quality_pages`, bildsidor utelämnade eftersom de får 100) med en kumulativ kolumn, så antalet under 50, 70 osv. kan läsas av direkt; sidraderna kräver en tidigare körning med `--per-page`. Därefter kommer två tabeller med antal, median, medel och antal under 10/30/50/70/90: sidor per OCR-motor och dokument per källtyp. Motorerna heter `tesseract` (sidor utan egen `pdf_pages`-rad, som Tesseract läste som hel fil, plus omskannade Tesseract-sidor), `surya-lines` (radbaserad Surya, lagrad som `surya`), `surya-layout`, `vision`, `llm-vision`, `llm` (LLM-rättad OCR-text) och `textlager` (original-PDF:ens egen text, ingen OCR); en motor syns bara när den har sidor. Jämför inte motorerna rakt av: Surya körs bara på sidor som Tesseract läste dåligt, så Surya-gruppen är de svåra sidorna och de dåliga Tesseract-läsningarna finns inte längre kvar, och en omskannad sida räknas bara under motorn som vann. Notera att `text-layer` inte automatiskt innebär god kvalitet — vissa PDF:er har gammalt OCR-skräp inbäddat. Sortera på `score`, inte källa. Dåliga textlager rättas med `.venv/bin/python scripts/ocr.py --redo --mode files`.

**Sidpoängen** (`--per-page`, `src/page_quality.py`) räknas på ett annat sätt än filens: den är andelen ord
som finns i ordlistan för sidans språk, utan datum, diarienummer, förkortningar och namn. 80 % kända ord ger
70 poäng. Sidor där OCR:en hittat på text i slingor får under 50. Språket (`sv`, `en`, `no`, `da`, `de`, `af`,
`fr` eller tomt) sparas i `quality_pages.payload`. Efter en ändring av poängen: kör
`scripts/quality.py --rebuild --per-page`.

Valfritt: installera hunspell + sv_SE-ordlista för att fylla i `pct_swe`-kolumnen (`brew install hunspell` + ordlistfiler från LibreOffice/dictionaries).

## Tester

```bash
.venv/bin/pip install -e '.[dev,web,graph]'
.venv/bin/python scripts/test.py
.venv/bin/python scripts/test.py --static
```

`scripts/test.py` kör pytest. Med `--static` körs även `ruff check .` och `mypy src`
via `.venv/`; saknas verktygen avslutar scriptet med en installationshint.

Testerna täcker: `score_text` (quality), `chunk_text`/`chunk_markdown` (ingest), `extract_drive_id`/`sniff_extension` (download),
`detect_redactions_image` (ocr_pages), `merge_one` (merge_pages), `merge_wpu` (merge_wpu),
LLM-korrektionslogiken (llm_correct), re-ingest-flödet (ingest), state-databasen inkl.
schema-migrationer, delta-urval och `text_mtime`-stämpling (db, ocr_db_helper, normalize, quality),
citatuppslag/-länkning (citations), RRF-hybridsökningen (ask) och `get_page` (mcp_server),
entitetsextraktion (extract_entities), graf-laddning (load_neo4j) och
nyckelentiteter ur svar (answer_entities), mordnattens ontologi (`test_ontologi_*`: konfiguration, tolkning, urval, LLM-återförsök och körflödet med fejkad LLM, sökning och Neo4j) samt maskinkontrollen (`test_ontologi_verify_*`, `test_ontologi_status`, `test_ontologi_review_flow`, `test_db_ontology_verifications`: regler, andra modellen med fejkad LLM, spärr, projektion och återkallning) samt de sparade promptändringarna och
Admin-formuläret för dem (prompts, admin_ui). `tests/test_utredning_ui.py` kör
Fråga-sidan headless med Streamlits AppTest och kontrollerar lägesvalet
(att varje läge visar sin egen sökinställningssektion, att valen överlever ett
varv i det andra läget och att tokenpanelen finns i båda lägena) med fejkad vektor-db, modell och
state-db.
Fixturen som genererar en mini-PDF med pymupdf skipas gracefully om pymupdf inte är installerat.
`tests/test_surya_real.py` är markerat `external` och kör den riktiga Surya 2-workern
mot en tabellsida som ritas med PIL. Markören registreras i `pyproject.toml`, där
`addopts = "-m 'not external'"` väljer bort testet i den vanliga sviten. Testet hoppas
också när layoutmotorn inte går att köra. Kör det uttryckligen med
`PALME_SURYA_PYTHON=… .venv/bin/pytest -m external tests/test_surya_real.py -v`.

Tester märkta `neo4j` kör mot en riktig, **tom** testdatabas som anges med
`NEO4J_TEST_URI` (+ `NEO4J_TEST_USER`, `NEO4J_TEST_PASSWORD`) och fixturen
`neo4j_session` i `tests/conftest.py`. Saknas URI hoppas de över (med
`PALME_REQUIRE_NEO4J_TESTS=1`, som CI sätter, faller de i stället); innehåller
databasen någon nod vägrar fixturen köra, och efteråt rensas den. CI kör en
`neo4j:5`-tjänstecontainer. Lokalt: `podman run -d --rm --name palme-neo4j-test
-p 17687:7687 -e NEO4J_AUTH=neo4j/palme-ci-test neo4j:5` och sedan
`NEO4J_TEST_URI=bolt://localhost:17687 NEO4J_TEST_PASSWORD=palme-ci-test
.venv/bin/pytest -m neo4j` — aldrig port 7687, som är den riktiga grafen.

Tre strukturtester vaktar arkitekturen: `tests/test_packaging.py` kräver att
`py-modules` i `pyproject.toml` är exakt mängden `src/*.py` på toppnivå (en ny
modul måste alltså läggas till där, annars saknas den vid `pip install .`),
`tests/test_sql_boundary.py` underkänner `.execute(` utanför `src/db/` och
`tests/test_db_package.py` kontrollerar att varje `db.X` som används i `src/`
och `scripts/` finns på paketet.

**CI**: `.github/workflows/ci.yml` kör `scripts/test.py --static` på Ubuntu med
Python 3.11 vid push och pull request mot `main`. Den installerar `.[dev,web,graph]`
plus `pymupdf` och CPU-versionen av PyTorch; `surya`-extran behövs inte. Jobbet kör
en `neo4j:5`-tjänstecontainer, och teststeget sätter `NEO4J_TEST_URI`,
`NEO4J_TEST_PASSWORD` och `PALME_REQUIRE_NEO4J_TESTS=1`, så Neo4j-testerna måste
köras där (de hoppas inte över).

## Loggning

Två loggar täcker allt: **jobbloggen** (`generated/admin_jobs/<jobb-id>.log`) med
en rad per händelse i formatet ``ISO8601 [nivå] meddelande`` — nivåerna `info`,
`debug`, `warning` och `error` — och **systemloggen** `generated/errors.log`
(tab-separerade felrader från alla steg). Båda visas i samma fönster i
Admin → Logg, där källan väljs i en lista: systemloggen eller en enskild
jobblogg. Nivå- och fritextfiltret gäller den valda källan. Jobbloggen skrivs av
workern via `ctx.log(...)`; `errors.log` är för fel som någon behöver åtgärda,
medan vanliga avvikelser hör hemma som `warning` i jobbloggen.

`debug` skrivs bara när debugloggning är påslagen: växlingen **Debugloggning** i
Admin → Logg, eller `PALME_DEBUG_LOG=1` för förgrundskörning. Den styr även
kommandoraden som loggas för varje underprocess. Övriga nivåer skrivs alltid.

Skript skriver tab-separerade rader till **felloggen** `generated/errors.log`:
``ISO8601\tcomponent\titem\tmessage``. Alla Python-entrypoints loggar via
`errors_log.log_error` (roteras automatiskt vid 10 MB). Append-only, idempotent.

## Datafiler (gitignorerade)

```
downloaded/   — nedladdade PDF:er (files/, wpu_files/)
generated/    — allt pipeline-genererat (text/, ocr/, lancedb/, db/state.db, errors.log, …)
tessdata/*.traineddata  — laddas av scripts/setup_tessdata.py
```

Åter-skapas helt av skripten — ta bort katalogerna och kör om.

Utan originalen i `downloaded/` fungerar Läs, Sidgranskning och omskanning på OCR-kopiorna, men:

- kopian är inte alltid identisk: OCR-steget rätar upp sidor (`--deskew`) och vänder sidor som ligger fel
  (`--rotate-pages`), och dubbletter som `merge_wpu` tagit bort har ingen kopia alls
- `ocr.py` (Tesseract, Surya-reservvägen och redo), `detect_redactions.py` och `merge_wpu.py` läser bara originalen
- `download_wpu.py` hämtar wpu-filerna igen, medan `download.py` räknar palme-filerna som redan hämtade
