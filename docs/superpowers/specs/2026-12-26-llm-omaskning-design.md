# LLM-härledd omaskning med granskningsbara förslag

Datum: 2026-12-26
Status: förslag på design

## Syfte

Arkivet innehåller tusentals maskerade partier (`[MASKAD]`) i OCR-texten. I dag
går det att se *var* och *hur många* maskeringar ett dokument har, men inte att
systematiskt undersöka om uppgiften bakom en maskering går att härleda ur andra
arkivdokument eller ur offentliga webbkällor.

Funktionen ska låta en vald LLM-profil gå igenom maskeringarna en i taget och
föreslå vad som döljs, med motivering, säkerhet och verifierbara belägg. Ett
förslag är en **hypotes**, inte en ändring av arkivet. Operatören granskar och
godkänner eller avvisar förslagen i en egen vy.

Varför: en maskering kan ibland förstås med stöd i annat material — ett parallellt
förhör, en annan kopia av samma dokument, en bokstavlig upprepning av en mening
där namnet inte är maskerat, eller en samtida tidningsuppgift. Arbetet ska vara
spårbart och inte blandas ihop med källtexten.

## Mål

- En ny operation `unmask-redactions` (Admin, CLI och Flöden) som hittar
  maskeringar i den gällande sidtexten och låter en vald LLM-profil undersöka ett
  urval av dem.
- Modellen får verktygen `search_archive`, `get_page` och (valfritt) `web_search`,
  med samma kontrakt och källregler som i Utredningsläget. Den ska söka i andra
  dokument och på nätet, inte gissa ur egen minneskunskap.
- Varje sparat förslag innehåller: föreslaget innehåll, kategori, säkerhet,
  motivering och minst ett verifierat belägg. Belägg är antingen en arkivsida
  med ordagrant citat eller en webb-URL med titel och utdrag som faktiskt
  returnerats av `web_search` under körningen.
- En ny granskningsvy **Omaskning** visar maskeringar i sitt sammanhang, med
  förslag och belägg. Operatören kan godkänna eller avvisa förslag.
- Godkända förslag visas som en tydligt märkt hypotes i Omaskning och i läsvyn
  (`10_Läs.py`) bredvid sidans maskeringar. Källtexten, sökindexet, grafen och
  MCP/RAG-svaren lämnas orörda.
- Körningar kan torrkörningsköras för urval och kostnadsuppskattning, begränsas
  med `--limit`, hoppa över redan behandlade maskeringar och köras om med
  `--force`. Webbsök har ett per-maskering-tak och kan stängas av.
- Tokenanvändning och kostnader bokförs i `llm_usage` och i körningens rad, och
  loggningen följer AGENTS.md (skäl och antal, aldrig nycklar eller hela
  dokumenttexter).

## Icke-mål

- Att skriva tillbaka förslag i `generated/text`, `pdf_pages`, översättningar
  eller LanceDB-indexet. Originaltexten och sökindexet är orörda även efter ett
  godkännande.
- Att göra förslag eller godkända hypoteser tillgängliga för Utredning, RAG,
  MCP-verktyg eller Mordnatten-ontologin, eller att skapa grafkanter/personer av
  dem.
- Att lägga till eller förbättra maskeringsdetekteringen i PDF-bilder.
- Att automatiskt godkänna förslag, eller att köra utan mänsklig granskning.
- Samtidig parallellkörning av flera maskeringar i första versionen.

## Anti-mål

- Förslag utan verifierbart belägg, eller belägg vars citat/URL inte finns i
  källan eller i körningens webbsökträffar.
- Att modellen gissar bakom `[MASKAD]` ur allmänkunskap och att gissningen sparas
  som ett förslag.
- Att ett godkännande ändrar OCR-texten, sökindexet eller något som en vanlig
  arkivfråga kan citera som arkivbelägg.
- Att webbkälla och arkivbelägg blandas ihop, eller att en wpu.nu-kopia räknas
  som självständigt arkivbelägg.
- Att en körning tyst spenderar pengar utan torrkörning, tak eller loggad orsak.

## Begränsningar och utgångsläge

- Den befintliga principen i `docs/designbeslut.md` är att innehållet bakom en
  maskering inte får gissas eller rekonstrueras, varken i vanliga svar eller i
  MCP-verktygen. Detta är ett **medvetet undantag** som bara gäller den här
  funktionens hypoteslager; principen för vanliga svar, RAG och MCP står kvar.
  Designbeslutet måste uppdateras med den gränsdragningen.
- Maskeringar finns som `redactions.MASK_TOKEN` (`[MASKAD]`) i sidtexten.
  Gällande sidtext läses ur `generated/text/<stem>.txt` med samma sidbrytning
  (`\f`) som `ontologi.sidtext`/`ingest`/`mcp_server.get_page` använder.
- LLM-profiler, upplösning och priser finns i `config.py`/`backends.py`;
  tokenbokföring i `db.add_llm_usage` och `llm_usage.py`.
- `mcp_server.search_archive`, `get_page` och `search_web` körs in-process i
  OpenAI-vägen och via MCP-subprocess i Claude-vägen. Webbsök kräver
  `OPENROUTER_API_KEY` (eller motsvarande nyckel för vald leverantör) och
  kostnadsbokförs via `llm_usage.provider_cost`; wpu.nu är undantagen som
  oberoende webbkälla.
- Utredningslägets webbsök är avstängt som standard och har både tursgräns och
  webbsöksbudget. Samma kostnadsbromsar ska finnas här.
- Alla SQLite-frågor ska ligga i `src/db/` och re-exporteras i
  `src/db/__init__.py`. Nya admin-synliga operationer kräver post i
  `operations/registry.py`, `scripts/…` + `./….sh`, `OPERATION_HELP`,
  `FORM_LAYOUT` och `MAIN_FIELDS` i `admin_ui.py`, samt plats i ett flöde i
  `workflows.py`. Nya toppnivåmoduler/paket ska med i `pyproject.toml`.
- Streamlit läser inte om importerade moduler vid rerun; nya sidor registreras i
  `src/webapp.py`.

## Ansatser

**A. Verktygsanvändande agent per maskering (vald).** För varje maskering får
modellen hela sidans kontext plus ett mål-markering och en systemprompt, och
anropar sedan `search_archive`, `get_page` och eventuellt `web_search` i en
begränsad verktygsloop (samma modell som Utredningsläget, både OpenAI-kompatibla
backends och Claude via MCP-subprocessen). Till sist svarar den med JSON enligt
ett fast schema. Fördelar: modellen kan söka iterativt, precis som i
Utredningsläget, och kan följa upp en träff med `get_page`. Nackdel: flera
LLM-turer per maskering och mer kod för verktygsloopen. Väljs eftersom kravet är
att *härleda via andra dokument och websökningar*, inte bara göra en förbestämd
sökning.

**B. Förhämtad bevisbunt i ett anrop.** Bygg en sökfråga ur sammanhanget, hämta
träffar med `search_archive` och eventuellt `web_search`, och skicka allt till
ett enda LLM-anrop med befintliga `ontologi.llm.call_page`. Enklare och billigare
per maskering, men modellen kan inte välja nästa sökning efter vad den hittat,
och en förbestämd fråga träffar sällan rätt när maskeringen ligger mitt i en
mening. Förkastas som huvudväg.

**C. En batch per sida med alla maskeringar samtidigt.** Färre anrop, men otydlig
koppling mellan förslag och enskilda maskeringar, svårare att begränsa och
återuppta körningen, och risk att modellen blandar ihop maskeringar på samma
sida. Förkastas för första versionen; en maskering i taget ger entydig
beviskedja och enkel urvalslogik.

## Design

### 1. Mål och urval

En maskering identifieras av `(pdf_stem, page_num, mask_index)` där `mask_index`
räknar förekomsterna av `[MASKAD]` uppifrån och ned på sidan (0-baserat), samt
`page_hash` = sha256 över den gällande sidtexten. Sammanhanget före och efter
maskeringen (cirka 400 tecken vardera) sparas som ögonblicksbild för visning och
granskning.

En `refresh_targets`-funktion läser alla `*.txt` i `text_dir` (standard
`generated/text`), delar sidor som `ontologi.sidtext.split_pages`, hittar
`[MASKAD]` och infogar/uppdaterar aktuella mål. Mål vars `page_hash` inte längre
stämmer med sidans gällande text markeras inaktiva (stale), så att gamla förslag
inte råkar kopplas till en ändrad sida. Inaktiva mål och deras förslag sparas för
spårbarhet men visas inte i standardvyn.

Urvalet är deterministiskt sorterat på `(pdf_stem, page_num, mask_index)`.
`--limit N` tar högst N återstående mål (`0` = alla). Som standard hoppas mål som
redan har ett lyckat resultat för samma fingeravtryck (sidhash, promptversion,
profil och modell) över; `--force` tar med dem igen. Misslyckade försök räknas
inte som behandlade och görs om, men efter två fel med samma fingeravtryck
hoppas målet över tills `--force` används (samma försiktighet som
ontologi-urvalet). `--pdf-stem` kan begränsa till ett dokument.

`--dry-run` läser och räknar målen i minnet men skriver ingenting till databasen.
Den visar antal valda mål, hur många som hoppas över, högsta antal webbsökningar
(`limit × max_web_searches`, eller alla mål vid `limit=0`) och en
kostnadsuppskattning ur profilens priser efter samma tumregel som
ontologi-körningarna (tecken/4 + fast prompt, ett typiskt svar ut); saknas priser
sägs "kostnad okänd".

### 2. Agentloopen

Varje valt mål behandlas i tur och ordning (ingen parallellitet i v1) så att
webbsöksbudget, loggning och kostnadsbokföring är deterministisk. Modellen får:

- systemprompt med uppdraget, reglerna och JSON-schemat,
- sidans gällande text med tydlig markering av vilken `[MASKAD]`-förekomst som
  är målet (index och sammanhang),
- dokumentets metadata om den finns (titel/nr/datum ur `document_meta`),
- verktygsscheman och körning för `search_archive`, `get_page` och, när
  `--web-search` är på, `web_search`.

Verktygsloopens gemensamma schema- och körlogik ska delas med Utredningsläget
(bryt ut den ur `Utredning.py` om det behövs) så att verktygsbeskrivningar och
in-process-körning inte divergerar mellan sidan och operationen. Claude-vägen
använder MCP-subprocessen som i `Utredning.stream_mcp`, men utan
`propose_leads` och utan strömning; OpenAI-vägen använder samma loopmönster som
`stream_openai_mcp` med `tool_choice="none"` som tvingat slutsvar när tursgränsen
nås. Tursgränsen är `--max-turns` (standard 6 per mål). Varje mål har ett eget
webbsökstak `--max-web-searches` (standard 2, 0–10) och webbsöket styrs av
`--web-search` (av som standard), valfri `--web-search-profile` (tom = befintlig
standardprofil för webbsök) och befintlig budget räknas per mål.

Modellen ska instrueras att:

- bara föreslå innehåll som stöds av minst ett belägg från verktygen,
- söka i arkivet först och på nätet när arkivet inte räcker eller när en
  företeelse går att kontrollera utifrån,
- aldrig använda egen minneskunskap som enda skäl,
- skilja på arkivbelägg (`source` + `sida` + ordagrant citat) och webbelägg
  (`url` + titel + utdrag),
- inte använda maskeringens egen sida som arkivbelägg (belägget ska komma från en
  annan sida eller ett annat dokument),
- inte läsa in tidigare förslag eller godkända hypoteser som underlag; modellen
  ser bara källtexten och verktygssvaren,
- hellre returnera tomt förslagsfält och en kort orsak än gissa,
- aldrig föreslå en platshållare (`[MASKAD]`, `NN`, `okänd` m.fl.),
- aldrig skriva om eller ändra själva källtexten (modellen får bara svara JSON).

När `--web-search` är av annonseras inte `web_search` för modellen (samma princip
som i Utredningsläget). Nås tursgränsen görs ett sista anrop utan verktyg så att
modellen tvingas lämna ett JSON-svar; går inte det sparas målet som `fel`.

### 3. Svarsschema och validering

Modellens slutsvar ska vara ett JSON-objekt:

```json
{
  "forslag": [
    {
      "varde": "föreslaget innehåll som ersätter maskeringen",
      "kategori": "namn|adress|telefon|personnummer|datum|organisation|annat",
      "sakerhet": "hog|medel|lag",
      "motivering": "varför detta följer av beläggen",
      "belagg": [
        {"typ": "arkiv", "source": "281 — Titel….txt", "sida": 3,
         "citat": "ordagrant utdrag ur sidan"},
        {"typ": "webb", "url": "https://…", "titel": "…", "utdrag": "…"}
      ]
    }
  ],
  "inga_forslag_skal": "kort orsak när inget förslag lämnas"
}
```

Valideringen är obligatorisk och görs före varje sparning:

- `varde` måste vara icke-tomt, inte en platshållare, rimligt kort (högst 300
  tecken) och får inte innehålla `[MASKAD]`; kategori och säkerhet måste vara
  giltiga värden.
- Varje förslag måste ha minst ett belägg efter validering.
- Arkivbelägg: `source` ska finnas i `text_dir` och `sida` finnas; `citat` ska
  finnas på den sidan enligt samma normaliserade citatmatchning som
  `ontologi.sidtext.find_citat`/`ontologi.citat` (exakt eller tillåten OCR-tolerans
  enligt befintlig regel). Belägget får inte peka på målets egen sida. Ogiltiga
  arkivbelägg tas bort.
- Webbelägg: `url` måste finnas bland de webbträffar som faktiskt returnerades av
  `web_search` för just det målet under körningen, och får inte vara en
  wpu.nu-adress (arkivkopia, inte självständig webbkälla). Ogiltiga webbelägg tas
  bort.
- Förslag utan kvarvarande giltigt belägg sparas inte; orsaken loggas och målet
  får resultatet `inga_forslag` med skäl. Dubbletter av samma normaliserade
  `varde` för ett mål slås ihop (behåll starkaste belägget). Högst tre förslag per
  mål sparas.
- Ett ogiltigt JSON-svar eller avklippt svar sparas aldrig som ett lyckat
  resultat; målet får `fel` och kan göras om enligt urvalsreglerna.

### 4. Lagring i state.db

Ny migration (schema version 21) och tabeller i `src/db/`:

- `unmask_targets`: mål med `pdf_stem`, `page_num`, `mask_index`, `page_hash`,
  sammanhang före/efter, `active` och tidsstämplar; unikt per
  `(pdf_stem, page_num, mask_index, page_hash)`.
- `unmask_runs`: körningsmetadata (id, profil, modell, promptversion,
  parametrar som JSON, start/slut, status, antal mål/förslag/fel, kostnad och
  antal webbsökningar).
- `unmask_results`: ett resultat per `(run_id, target_id)` med status
  `forslag`/`inga_forslag`/`fel`, orsak, fingeravtryck, antal webbsökningar och
  kostnad.
- `unmask_suggestions`: förslag kopplat till mål och körning med `varde`,
  `kategori`, `sakerhet`, `motivering`, status
  `pending`/`accepted`/`rejected`/`superseded` och granskningstid.
- `unmask_evidence`: belägg kopplat till förslag med typ `arkiv`/`webb` samt
  källfält (source/sida/citat respektive url/titel/utdrag).

När en ny körning ger förslag för ett mål markeras äldre `pending`-förslag för
samma mål som `superseded`; `accepted` och `rejected` behålls som historik.
Granskningsbeslut kan ändras i vyn (samma förslag växlar mellan godkänd/avvisad)
och sparas med tidsstämpel.

### 5. Operation, CLI och flöde

Operationen `unmask-redactions` (etikett "Härled maskeringar", grupp
"Extraktion och graf" eller "LLM-inställningar" enligt registrets gruppering)
har parametrar:

| Parameter | Standard | Betydelse |
|---|---|---|
| `profile` | `""` | LLM-profil; tom = standardprofilen |
| `limit` | `25` | Högsta antal mål (`0` = alla) |
| `pdf_stem` | `""` | Bara ett dokument |
| `dry_run` | `false` | Visa urval och kostnadsuppskattning, skriv inget |
| `force` | `false` | Kör om även redan behandlade mål |
| `web_search` | `false` | Tillåt `web_search` |
| `web_search_profile` | `""` | Profil för webbsök; tom = standard för webbsök |
| `max_web_searches` | `2` | Webbsök per mål (0–10) |
| `max_turns` | `6` | Högsta antal verktygsturer per mål |
| `text_dir` | `generated/text` | Textkatalog |

Operationen är `admin_visible=True`, `mutating=True` och har en
bekräftelse som varnar för LLM- och webbsökskostnad. Den får `scripts/unmask_redactions.py`
+ `./unmask_redactions.sh`, poster i `OPERATION_HELP`, `FORM_LAYOUT`,
`MAIN_FIELDS` och ett nytt flöde **Omaskning** i `workflows.py` med stegen
"Härled maskeringar" och "Granska förslag" (länk till nya sidan). Alla
admin-synliga fält får hjälptexter.

Kontroll av miljö före betalda anrop: vald profil och nyckel måste finnas, LLM-
backendens typ måste stödjas, LanceDB-tabellen och embedding-modellen måste gå
att läsa för `search_archive`, och om `--web-search` är på krävs webbnyckel och
ett webbsöksprofilval enligt samma felmeddelanden som Utredningsläget. Ett
fatalt LLM-fel (401/402/403 eller 429 efter försök) stoppar nya anrop, sparar
det som redan hunnit sparas och rapporteras som fel; nätfel/5xx försöker om enligt
`ontologi.llm`-mönstret.

### 6. Granskningsvy och läsvy

Ny sida `src/sidor/12_Omaskning.py`, registrerad i `webapp.py` (synlig meny
**Omaskning**). Sidan:

- visar räknare för aktuella mål, förslag att granska, godkända, avvisade och
  utan belägg, samt en lista över senaste körningar (profil, modell, antal,
  kostnad, status),
- låter operatören filtrera på status, dokument och fritext,
- visar varje mål i sitt sammanhang med `[MASKAD]` markerat, dokumentets titel
  och en länk till läsvyn på rätt sida (`10_Läs.py` med doc/page/find),
- visar förslag med värde, kategori, säkerhet, motivering och belägg; arkivbelägg
  länkar till rätt sida i läsvyn och visar citatet, webbelägg visas som
  `[webbkälla: domän, titel](url)` med utdrag och tydlig markering att det är
  internetmaterial,
- har knappar **Godkänn** och **Avvisa** per förslag samt visar tydligt att ett
  godkännande bara gäller hypoteslagret.

I `10_Läs.py` visas, när sidan har godkända förslag, en separat ruta med
godkända hypoteser (målindex, värde, säkerhet, motivering, länkar till belägg)
märkt "LLM-hypotes (godkänd), inte källtext". Den ritas vid sidan av den vanliga
texten; texten, citeringar och sökning ändras inte. Allt i sidan loggas med
`web_log.get_logger("omaskning")` (antal, valda filter, skäl att hoppa över).

### 7. Dokumentation och gränsdragning

- `docs/designbeslut.md`: nytt avsnitt om omaskning som ett medvetet undantag:
  endast hypoteslager, aldrig källtext/index/graf/MCP-svar, beläggkrav,
  mänsklig granskning, webbkällor märks separat och wpu.nu räknas inte som
  självständigt bevis.
- `docs/teknisk-referens.md`: operation, tabeller/migration, sida, moduler.
- `README.md` och `docs/kom-igang.md`: kort beskrivning av funktionen och hur
  man torrkör och granskar.
- `pyproject.toml`: nya moduler/paket (t.ex. `unmasking` och DB-modulen).

## Vad byggaren behöver bestämma

- Exakt moduluppdelning (förslag: `src/unmasking/` för mål, prompt/validering,
  agentloop och körning; `src/db/unmasking.py` för SQL; sidan i `src/sidor/`).
- Hur verktygsscheman och `_run_tool` bryts ut ur `Utredning.py` utan att ändra
  Utredningslägets beteende eller bryta dess tester; verktygsbeskrivningarna ska
  förbli identiska med `mcp_server.py`.
- Exakt promptformulering och JSON-tolerans (kodblock, extra text runt JSON) samt
  hur avklippta svar klassas.
- Exakta kolumnnamn/index och hur gamla rader städas vid `refresh_targets`.
- Testupplägg med mockad LLM och mockad webbsök (inga nätanrop i sviten):
  målidentifiering, stale-hantering, urval/limit/force/fingeravtryck,
  validering av arkivcitat och webb-URL:er, kostnadsbokföring, migration,
  register/CLI/Admin/flöde, Streamlit-vyn samt läsvyns hypotesruta.
  Dessutom ska `scripts/test.py --static` (ruff/mypy) gå igenom.
