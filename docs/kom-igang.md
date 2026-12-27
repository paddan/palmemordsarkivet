# Kom igång

[← Översikt](../README.md) · [Teknisk referens →](teknisk-referens.md)

Den här sidan tar dig från noll till att ställa frågor. För alla flaggor och
detaljer om varje steg, se [Teknisk referens](teknisk-referens.md).

## Krav

- macOS (testat på Darwin 25), Python 3.11+ — `./install.sh` bygger `.venv` med
  den nyaste Python som finns i `PATH` (i dag Homebrews 3.15)
- [Homebrew](https://brew.sh)
- Podman (installeras av `./install.sh`) — kör Neo4j, som webbgränssnittet startar vid `./web.sh`
- Minst en stödd LLM-backend: Claude, OpenAI, DeepSeek, OpenRouter eller en
  OpenAI-kompatibel lokal tjänst

## Kortkommandon

Varje entrypoint i `scripts/` har en tunn genväg i projektroten med samma namn:
`./run_pipeline.sh` är exakt samma kommando som
`.venv/bin/python scripts/run_pipeline.py`. Genvägen vidarebefordrar alla argument
och har ingen egen logik, så flaggor och standardvärden är identiska med
Python-formen. Kör den från projektroten — inget `cd` behövs.

| Genväg | Vad den gör |
|---|---|
| `./install.sh --dev` | installerar beroenden (brew, pip, tessdata); `--no-surya` hoppar Surya-OCR; `--surya-layout` installerar Surya 2-layout (se nedan) |
| `./run_pipeline.sh` | hela pipelinen: download → OCR → översättning → ingest (`--test 5`, `--skip-translate`, `--with-llm`, `--profile NAMN`, `--jobs N`) |
| `./download.sh`, `./download_wpu.sh` | hämtar PDF:er från palmemordsarkivet.se respektive wpu.nu |
| `./ocr.sh`, `./ocr_tesseract.sh` | OCR till text (`--skip-redo` hoppar Surya) |
| `./ingest.sh --rebuild` | bygger vektorindexet i LanceDB |
| `./web.sh` | startar Streamlit-webgränssnittet |
| `./jobs.sh status` | bakgrundsjobb: `start`, `status`, `log --follow`, `cancel`, `list` |
| `./llm_config.sh` | interaktiv meny för att välja LLM-backend och modell |
| `./test.sh --static` | tester samt ruff och mypy |

Alla `scripts/*.py` har en genväg, så samma form fungerar för till exempel
`./graph_sync.sh`, `./merge_pages.sh` och `./setup_tessdata.sh`. Finns ingen
`.venv` ännu (första körningen av `./install.sh`) används `python3`.

## 1. Installera

```bash
./install.sh  # installera pipeline/webgränssnitt (brew, Python-paket, tessdata)
./install.sh --no-surya  # snabbare install utan Surya-OCR
./install.sh --dev  # valfritt: installera pytest/ruff/mypy för utveckling
```

Installera alltid med `./install.sh` — inte med `uv sync`, `uv run` eller
`pip install -e .`. De installerar bara grundberoendena och hoppar över
webbextran (Streamlit m.fl.), så `./web.sh` stoppar med *streamlit saknas i
.venv*. Har det redan hänt räcker det att köra `./install.sh` (gärna `--dev`):
skriptet återanvänder den befintliga `.venv`, lägger till pip om den saknas
(uv-venvar har ingen) och installerar det som fattas. Kör `.venv` en äldre Python
än den nyaste som finns (uv väljer ofta 3.12) skriver skriptet det; ta då bort
`.venv` och kör `./install.sh` igen för att byta.

### Valfritt: Surya 2-layout

Den nya OCR-motorn Surya 2 läser en sida som layoutblock (rubriker, stycken,
tabeller, blanketter som SPANINGSUPPSLAG, förhör) och ger både ren text och
Markdown. Den är avstängd som standard (`--surya-engine lines`) och behövs bara
om du vill köra om dåliga sidor eller blanketter med den. Den kräver en egen
Python 3.12-miljö, så installationen sker separat:

```bash
./install.sh --surya-layout  # llama.cpp + uv via brew (om de saknas), egen venv, surya-ocr==0.22.1
./ocr.sh --redo --mode pages --surya-engine layout
```

Venv:en hamnar i `~/.local/share/palmemordsarkivet/surya-venv`. Modellvikterna
(ca 1,36 GiB) laddas ned första gången en sida läses. Har du redan en venv med
`surya-ocr==0.22.1` (till exempel infoscrys) kan du peka på den i stället:
`export PALME_SURYA_PYTHON=~/.local/share/infoscry/surya-venv/bin/python`.
Ligger `llama-server` utanför `PATH` anger du den med `LLAMA_CPP_BINARY`.
Mer om motorn, hastighet (ca 25 s/sida) och licenser:
[Teknisk referens](teknisk-referens.md#surya-2-layout---surya-engine-layout).

`scripts/install.py` sköter pipeline- och webgränssnittsberoendena via Homebrew och pip — se
[Vad install.py gör](teknisk-referens.md#vad-installpy-gör) för detaljer.
Kör `./test.sh` för pytest; lägg till `--static` när du vill köra ruff och mypy.

## 2. Sätt en API-nyckel

Konfigurera minst en stödd LLM-backend. För molntjänster sätter du dess
API-nyckel:

```bash
# Anthropic (Claude) — Pro/Max-abonnemang (rekommenderas):
export CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-...
# eller API-credits:
export ANTHROPIC_API_KEY=sk-ant-...

# OpenAI (GPT-5 / GPT-4o):
export OPENAI_API_KEY=sk-...

# DeepSeek (V4 / Reasoner):
export DEEPSEEK_API_KEY=sk-...

# OpenRouter (alla modeller via ett konto). Valfritt om du svarar med Claude
# eller en annan leverantör, men krävs för OpenRouter-profiler och för den
# experimentella Jev-rerankern i RAG-läget:
export OPENROUTER_API_KEY=sk-or-...
```

OAuth-token genereras med `claude setup-token` (engångsåtgärd). I **Admin →
LLM-profiler** skapar du en sammanhållen konfiguration med
namn, tjänst och modell och kan markera den som standard. Med **Använd som standard för
översättning** väljer du modellen som översätter sidor på andra språk när nya dokument
läses in; utan val hoppas översättningen över. Webgränssnittet sparar
konfigurationerna i `generated/llm_config.json` mellan sessioner — se
[LLM-konfiguration](teknisk-referens.md#llm-konfiguration-generatedllm_configjson).

## 3. Kör pipelinen

Allt i ett kommando:

```bash
./run_pipeline.sh  # kör alla steg i ett (download → OCR → översättning → ingest)
./run_pipeline.sh --with-llm --profile "Deepseek v4 flash"  # inkluderar LLM-korrigering med vald profil
./web.sh  # Starta webgränssnittet och ställ frågor
```

`--profile` måste vara namnet på en sparad LLM-konfiguration. Om namnet inte
finns avbryts körningen innan LLM-korrigeringen startar, i stället för att byta
till standardprofilen.

Eller steg för steg:

```bash
./download.sh  # 1. Ladda ner alla PDF:er (3 762 st, tar några timmar)
./download_wpu.sh  # 1b. (valfritt) Ladda ner WPU PDF:er (7 155 st)
./ocr.sh  # 2. OCR → text (Tesseract + Surya-fallback/svåra sidor, tar flera timmar)
./ingest.sh  # 3. Bygg vektorindex i LanceDB (kan ta flera timmar)
./web.sh  # 4. Starta webgränssnittet och ställ frågor
```

Varje steg är idempotent — avbryt och fortsätt när som helst.
`./install.sh` skapar ett tomt sökindex, så `./web.sh` går att starta direkt efter
installationen. Sök och Fråga säger då att indexet är tomt och hur det
fylls; pipelinen kan också startas under **Flöden → Nya dokument**.
`scripts/run_pipeline.py` kör därför OCR och ingest även när nedladdningssteget inte
hittar nya filer, så väntande arbete från en tidigare avbruten körning slutförs.

## 4. Ställ frågor

```bash
./web.sh  # Starta Streamlit-webgränssnittet
```

`./web.sh` startar Streamlit och vidarebefordrar eventuella Streamlit-flaggor —
se [Kortkommandon](#kortkommandon) för fler genvägar.

Sidan **Fråga** har tre lägen: **Fråga arkivet (RAG)** (snabbt,
deterministiskt — bra för faktafrågor) och **Utredningsläge (MCP)** (autonomt,
bättre täckning på komplexa frågor) och **Jämför källor** (visar var källorna säger
emot varandra), valda med en segmenterad kontroll högst upp.
Detaljer i
[Teknisk referens](teknisk-referens.md#4-ställ-frågor).

Ett svar skrivs klart även om du byter sida under tiden; det finns kvar när du
kommer tillbaka. Laddar du om hela webbsidan börjar du däremot om.

Startsidan **Sök** är snabbaste vägen till ett dokument: skriv ett namn, en plats eller ett
dokumentnummer. Titlar och text söks samtidigt och varje dokument visas en gång, med
träffsidorna under sig. Klicka på en träff för att öppna läsvyn, där PDF-sidan visas
bredvid texten och du kan söka i dokumentet, bokmärka och anteckna. Citaten i
AI-svaren öppnar samma vy i en egen webbläsarflik, så att svaret ligger kvar.

Sökningen hittar även troliga felstavningar: *polismannen* ger också sidan där det står
*polissannen*. Felstavade namn rättas inte, så prova olika stavningar av ett namn.

En träff som börjar med *[Maskinöversatt från …]* kommer ur en översatt sida. Läsvyn visar då
översättningen och originalet i var sin flik. Citera originalet.

Finns samma text i flera dokument visas den en gång, med en knapp som listar de andra
ställena och säger om en kopia har annan maskering. Med **Bara maskerat** söker du bland
svärtade avsnitt; utan sökord listas dokumenten med flest maskeringar. Vill du att en LLM ska
försöka härleda vad som döljs bakom dem, se [Omaskning](#omaskning). Reranker, antal
kandidater och ordsökning ligger under **Avancerat**.

I RAG-läget ligger sökvalen i den hopfällbara sektionen **Sökinställningar** i
sidofältet (minimerad som standard), ovanför räknaren för token och kostnad. Välj
**Reranker** för att
jämföra samma fråga med **BGE – lokal** (standard, körs lokalt) och **Jev –
OpenRouter, experimentell**. Jev är ett experimentellt läge: det skickar varje
utdrag till en extern tjänst, kräver `OPENROUTER_API_KEY` och gör debiterade
anrop. Efter sökningen visar en rad vilken reranker som användes och hur lång
tid den tog (gäller **BGE** och **Jev**) — för Jev även antal indatatoken och
leverantörens rapporterade kostnad. Väljer du **Ingen** hoppas omrankningen
över helt. Källkorten under svaret visar vilka utdrag som valdes.

I utredningsläget har sektionen samma rattar plus **Tillåt webbsök**, som ger
modellen verktyget `web_search` när den är osäker eller materialet inte ger ett
entydigt svar — vad ett namn, en plats eller en förkortning avser — för att
kontrollera firmor, adresser och andra samtida företeelser även när arkivet
svarar, och för frågor om nuläget ("i dag", "numera") som ligger efter
materialets tid. Det kräver en söknyckel — **Sökmodell** väljer vilken av dina
konfigurerade LLM-profiler som gör sökningen (förstahandsvalet sätter du med
kryssrutan **Använd som standard för webbsök** i LLM-konfigurationen) —
kostar en sökavgift per anrop
och är avstängt som standard; i samma sektion ställer du också **taket för
antalet webbsökningar per fråga** (standard 3) och **antalet verktygsomgångar**
(standard 15), som är de två rattar som håller kostnaden och svarstiden nere.
Modellen ska då märka
varje uppgift från nätet som `[webbkälla: domän, titel](url)` och säga att den
kommer från internet i stället för ur arkivet.

Modellen avslutar svaret med **spår att gräva vidare i** — belagda luckor,
motsägelser eller obesvarade trådar i materialet — och en eventuell motfråga när
svaret beror på vilken hypotes eller tidsperiod du avser. **Gräv** på ett spår
ställer dess följdfråga som nästa fråga, och knappen blir **Grävt** när svaret
har kommit. Misslyckas anropet går spåret att gräva igen. Spåren ingår i konversationen och
nollställs av **Ny konversation**.

När du hittar något intressant kan du spara svaret i **Pärm**.
Sparade spår visas som kollapsade poster med kort rubrik; öppna posten för att
se frågan, svaret, källkort, modellvalet och eventuella
grafentiteter. Grafentiteterna kan öppnas som en länk som återskapar
grafen. Du kan också bokmärka enskilda källor från källistan för att
snabbt komma tillbaka till samma PDF eller sida senare, och skriva fria
**anteckningar** på en källa via ✏️-rutan på källkorten (samlas på en egen flik
i pärmen).

I båda lägena kan du avgränsa arkivsökningen till en **Ankarhändelse**,
ett **Uppslag** eller båda. I utredningsläget kan modellen även hämta
observationer, jämföra motstridiga uppgifter och slå upp dokumentets
sammanhang via grafen. Källsidan läses före citat. Med svarsgrafen på visar
**Dokument i svaret** vilka uppslag och observationer som hör till citaten.

I RAG-lägets **Sökinställningar** finns också två andra sökfilter:
**facetter** (begränsa träffarna till dokument som nämner en viss person/plats/
organisation ur kunskapsgrafen) och **OCR-tolerant fuzzy-sökning** (fångar
söktermer som OCR:en felstavat, t.ex. *Engstrcm* för *Engström* — första
körningen bygger ett index och tar en stund). Med likhetströskeln (sliden under
toggeln) avgör du hur tolerant matchningen är: sänk den mot ~0.6 för korta namn
med ett OCR-fel som *Palme*→*Paine*, höj den för mindre brus.

Läget **Jämför källor** ställer flera källor mot varandra och lyfter fram motstridiga
uppgifter. Det har samma sökinställningar som RAG-läget, men skickar åtta utdrag som
standard i stället för sex.

### Sidgranskning

**Sidgranskning** öppnas från **Flöden → Granska och skanna om** eller med *Skanna om sidan* i läsvyn. Den
visar en PDF-sida bredvid den text OCR:en gav. Välj dokument
(skriv i listan för att söka) och sida; flikarna visar **Text** (exakt som den
indexeras), och för sidor som lästs med `surya-layout` även **Markdown**,
**Markdown-källa**, **Layout** och **Formulärfält**. Kryssrutan **Visa
layoutblock** ritar blockens ramar på sidbilden. Ser texten dålig ut, välj motor
och klicka **Skanna om sidan** — det startar ett bakgrundsjobb (samma som
delsteget *Skanna om sida* i Flöden) och sidan visar jobbets logg tills det är klart.
Den tidigare läsningen sparas under **Historik**, där **Återställ** lägger
tillbaka den om omskanningen blev sämre. Saknas PDF:en går sidan inte att
skanna om, men en sparad läsning kan fortfarande återställas. **Skanna om hela
dokumentet** skannar om dokumentets alla sidor med vald motor; sidor som redan lästs
med motorn hoppas över, så en andra körning tar bara de som återstår. Varje sida
behåller den bättre läsningen, utom när **Ersätt alltid** är ikryssad — då blir den
nya läsningen gällande och den gamla ligger kvar i historiken. Länken
`?doc=<filstam>&page=<n>` öppnar en sida direkt.

Vill du skanna om många dåliga sidor på en gång: Flöden → Granska och skanna om → *Skanna om många sidor*
(eller `./rescan_pages.sh --dry-run` för att först se urvalet). Den bättre läsningen
behålls, och en sämre sparas i historiken som underkänd (`--force` hoppar över
jämförelsen). Sidor som redan lästs med samma motor väljs inte igen. Hur poängen
fördelar sig, även per motor, visar `./quality.sh --histogram`. Steget ber dig bekräfta innan
jobbet startar. Med motorn `llm-vision` väljer du en LLM-profil med bildmodell (även i
Sidgranskning); en extern profil får sidbilderna och kostar per sida.

### Mordnatten

Öppna **Mordnatten** för att se de extraherade observationerna på tidslinjen
och kartan. Välj en observation, öppna PDF:en på den angivna sidan och granska
uppgiften. Filtret **Bara granskade** visar godkända och rättade observationer.
Motsägelserna visar båda källorna så att du kan jämföra dem.

Under **Granskning** går du igenom observationerna i tre steg. ① Förbered visar
hur många som är kvar och låter dig köra en maskinkontroll med en annan modell än
den som extraherade. ② Granska visar en post i taget med maskinens förslag och
skäl. Du godkänner, rättar eller avvisar, och nästa post visas direkt. ③ Kontrollera
kvalitet visar hur ofta maskinen haft fel i stickprovet. Maskinens bedömningar
märks som maskinkontrollerade och räknas inte som mänskligt granskade. Kör
`./verify_mordnatten.sh --dry-run --profile "<profil>"` för att se urval och kostnad.

I stickprovet (steg ③) väljer du profil, modell och tidsintervallet för en
extraktionskörning. Slumpurvalet ger ett brett underlag och riskurvalet pekar
ut möjliga fel. Spara urvalsfilen och öppna den igen för att återgå till samma
sidor. Välj alla profiler och en modell om du också vill fånga misslyckade
försök. Där finns endast modell sparad.

Kör `./extract_mordnatten.sh --dry-run --profile "<profil>"` för att
förhandsvisa ett nytt urval. Samma steg finns under **Flöden → Mordnatten**, och under **Admin → Databas** kan du
säkerhetskopiera och återställa granskningsarbetet.

### Omaskning

Öppna **Flöden → Omaskning** för att låta en LLM-profil undersöka maskeringar
och försöka härleda vad som döljs med hjälp av andra arkivdokument och valfria
webbsökningar. Kör först med **Bara visa urvalet** (eller
`./unmask_redactions.sh --dry-run --profile "<profil>"`) för att se hur många
maskeringar som väljs och en kostnadsuppskattning. Därefter startar du körningen;
den sparar bara förslag med verifierade belägg — arkivcitat från andra sidor eller
webb-URL:er som webbsökningen faktiskt returnerat — och aldrig förslag som saknar
belägg.

Granska förslagen i **Omaskning**: varje maskering visas med sammanhang, förslag,
motivering och källor. Vyn öppnas på **Att granska**; byt **Visa** för att se
godkända, avvisade eller alla, 20 per sida. **Godkänn** eller **Avvisa** ändrar bara hypoteslagret.
Godkända förslag visas som en märkt hypotesruta i läsvyn; källtexten, sökindexet,
grafen och vanliga svar ändras aldrig. Webbsök är avstängt som standard och har
ett tak per maskering (standard 2); `--limit` (standard 25, 0 = alla) och
`--max-turns` håller kostnaden nere. Maskeringar som redan behandlats med samma
modell och promptversion hoppas över; `--force` kör om dem.

## Kunskapsgraf

Utöver vektorsökningen kan arkivet byggas som en kunskapsgraf i Neo4j, med en
interaktiv grafvy i webgränssnittet. Neo4j är en fast del av appen: `./install.sh`
installerar podman och grafberoendena (`.[graph]`), och `./web.sh` startar Neo4j
innan webben. Startar den inte skrivs en varning och webben körs ändå.

### 1. Förbered podman

`./install.sh` har redan installerat podman och grafberoendena. Podman-maskinen
behöver minst 4 GiB minne för Neo4j:

```bash
podman machine init --memory 4096
```

### 2. Välj LLM för extraktionen

`scripts/extract_entities.py` skickar OCR-texten sida för sida till en LLM för att hitta
personer, platser, organisationer och relationer. Det kan därför ta tid och
kosta API-tokens. Skriptet använder normalt samma standardprofil som
webgränssnittet och `scripts/llm_correct.py`. Namngivna profiler hanteras i ett
gemensamt formulär under **Admin → LLM-profiler**. Välj en
profil eller skapa en ny, redigera namn, standardstatus, tjänst och modell och
spara allt tillsammans. Endpoint och namnet på eventuell API-nyckelvariabel
ligger under **Avancerade inställningar**; själva nyckeln sparas aldrig.
Om en känd molntjänsts miljövariabelfält lämnas tomt används tjänstens
standardvariabel, till exempel `DEEPSEEK_API_KEY` för DeepSeek eller
`OPENROUTER_API_KEY` för OpenRouter.

Kör `./llm_config.sh` utan argument i terminalen för en **interaktiv meny** där
du väljer backend och modell ur samma lista som Admin (Claude / OpenAI /
DeepSeek / OpenRouter / oMLX / OpenAI-kompatibel). Vill du hellre sätta värdena direkt går
det med flaggor:

```bash
./llm_config.sh  # interaktiv meny: välj backend + modell

# Eller sätt direkt (sparas och används av framtida körningar och webgränssnittet)
export CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-...  # eller ANTHROPIC_API_KEY
./llm_config.sh --provider claude --model claude-haiku-4-5-20251001

# Alternativt OpenAI
export OPENAI_API_KEY=sk-...
./llm_config.sh --provider openai --model gpt-4o-mini
```

En dyr modell som Opus kan bli kostsam för hela arkivet. Välj därför gärna en
billigare modell uttryckligen innan extraktionen.

Du kan också skriva över det sparade valet för bara en körning:

```bash
./extract_entities.sh --limit 20 \
  --provider claude --model claude-haiku-4-5-20251001
```

### 3. Extrahera entiteter och relationer

Extraktionen skriver resultatet till `generated/db/state.db` och kräver inte att
Neo4j är igång. Börja med en kostnadsfri dry-run och en begränsad provkörning:

```bash
./extract_entities.sh --dry-run  # visa hur många sidor som återstår, utan LLM-anrop
./extract_entities.sh --limit 20  # provkör på 20 dokument
./extract_entities.sh  # extrahera resten av arkivet
```

### 4. Starta, använd och stoppa Neo4j

```bash
./neo4j.sh  # starta Neo4j; skapar container och lösenord första gången
./neo4j.sh status  # kontrollera om Neo4j kör
./load_graph.sh  # ladda extraherade entiteter/relationer från state.db
./web.sh  # öppna Flöden → Kunskapsgraf

./neo4j.sh stop  # stoppa Neo4j
./neo4j.sh  # starta samma container igen senare
```

I **Flöden → Kunskapsgraf → Granska och uppdatera** leds du genom tre steg: **Analysera**
med standardprofilen, **Granska** ett källbundet förslag i taget och
**Uppdatera** Neo4j efter en lättläst förhandsvisning. Förslagen måste godkännas
manuellt. Standardanalysen tar högst 20 källsidor per omgång. Profilval, annan
begränsning, historik och teknisk felsökning finns i
utfällbara avancerade delar. Systemet kontrollerar att varken underlaget eller
Neo4j har ändrats mellan förhandsvisning och uppdatering.

Under **Granska** finns även **Ersätt namn i hela grafen**. Välj entitetstyp,
skriv en variant och dess kanoniska namn, exempelvis `RKA2` →
`Rikskriminalen A2`, och välj **Visa träffar**. Regeln gäller sedan alla
matchande entiteter och relationer i den granskade grafen. Originalextraktionen
ändras inte och regeln kan tas bort igen.

Piloten för mordnatten (observationer, vittnen och signalement ur utvalda sidor) kostar
pengar och körs av ägaren. Kräver inläst dokumentlager (`./load_documents.sh`) och
ankarhändelser med belägg. Gör så här efter ett byte till schema v2 eller när du vill
börja om:

1. `./neo4j_backup.sh` — nollställningen tar bort granskningsbeslut. Kopian är ett
   arkiv: besluten kan inte appliceras på den nya extraktionen, eftersom
   observationernas id bär extraktionens hash.
2. `./reset_mordnatten.sh` — tömmer tidigare extraktioner (grafens extraktionsnoder
   och state.db); dokumentlager, händelser, belägg och kunskapsgraf rörs inte. Neo4j
   måste vara igång: svarar den inte avbryts körningen och ingenting tas bort.
   Samma sak finns i Admin → Databas.
3. `./extract_mordnatten.sh --dry-run --max-pages 30 --profile "<profil>"` — visar
   urval och beräknad kostnad utan LLM-anrop. Granska urvalet.
4. Kör samma kommando utan `--dry-run`.
5. Granska resultatet i Mordnatten-sidan (tider, vittnesnamn och härledda tider, som är
   märkta) innan du kör hela urvalet utan `--max-pages 30`.

 Ankarhändelserna i `data/ontologi/ankarhandelser.json` ska ha
belägg: varje körning varnar för händelser som saknar dem. Rätta tider och lägg till
belägg under Mordnatten → Händelser innan piloten. Ändrar du en händelses namn eller
beskrivning väljs ogranskade sidor om av sig självt (en ändrad tid påverkar inte
extraktionen; relativa tider räknas om vid läsning). Byter du modell eller prompt och vill
köra om redan lästa sidor höjer du `schemaversion` i `data/ontologi/schema.json` —
`--force` väljer aldrig om sidor med oförändrad text, schemaversion och händelsefingeravtryck. En sida där modellen fastnar
(svaret klipps av) försöks två gånger och hoppas sedan över; den syns som
`upprepade_fel` i torrkörningen och kan tas med igen med `--force`, gärna med en annan
modell.

Full beskrivning (schema, kostnad, namnnormalisering) finns under
[Kunskapsgraf](teknisk-referens.md#kunskapsgraf-neo4j).
