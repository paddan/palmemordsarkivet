# Mordnatten: händelser med belägg, säker extraktion och ny granskningssida

Datum: 2026-12-05. Status: design, inte godkänd för implementation.

## Avsikt och varför

Mordnattens ontologi (operationen `extract-mordnatten`, sidan `7_Mordnatten.py`) har
inte blivit bra. Ägaren har tre problem:

1. **Händelserna saknar grund.** De elva ankarhändelserna i
   `data/ontologi/ankarhandelser.json` skrevs för hand (`"utkast": true`) och pekar
   inte på något textställe i arkivet. "Palmes lämnar hemmet 20:30–20:40" är fel,
   och det går inte att se varifrån uppgiften kom eller att rätta den i
   gränssnittet. Händelserna styr dessutom hur LLM:en klassar varje observation, så
   ett fel i en händelse sprids till allt som klassas mot den.
2. **Extraktionen gissar.** Vittnesnamn har tagits ur OCR-texten trots att filnamnet
   (dokumenttiteln) har rätt stavning, och LLM:en har fyllt i uppgifter i stället
   för att hålla sig till det som säkert står.
3. **Sidan går inte att arbeta i.** Fyra vyer (Översikt, Identiteter,
   Granskningskö, Stickprov) är svåra att navigera, det är oklart vad ett beslut
   gäller, källtexten syns bara som LLM:ens utdrag plus en PDF-länk, kön töms och
   går sedan inte att använda för rättning, avvisade poster kan inte ångras och
   tidslinjen är låst till 23:00–23:40.

Ägarens krav, i hens ord: det ska gå att se **var en händelse har härletts från,
vilken text i vilket källmaterial** som ligger till grund, och **källmaterialets
text ska visas utan att man behöver klicka sig vidare**.

## Mål

- Varje händelse har egna **belägg** (dokument, sida, citat) som ägaren sätter, och
  citaten är kontrollerade mot sidtexten.
- Händelsens namn, tidsfönster, beskrivning och belägg rättas **på sidan**.
- Sidan har två arbetsingångar: **händelse för händelse** och **vittne för vittne**.
  Stickprovet finns kvar som tredje, mindre framträdande ingång.
- Källtexten (citatet markerat i sitt sammanhang på sidan) visas på plats vid varje
  belägg och varje observation.
- Observationernas tider visas bredvid händelsen som stöd eller avvikelse.
- En ny extraktion som bara tar med det som står: namn med säker källa, klockslag
  bara när de står, relativa tider som ordagranna relationer till en ankarhändelse.
- Relativa tider ("strax efter att filmen slutat") får ett **härlett** klockslag som
  räknas i kod ur ankarhändelsens tid och visas med hela kedjan.

## Icke-mål

- Ingen hänsyn till befintliga ontologidata. Observationer, granskningsbeslut,
  identitetsgrupper och stickprov från den nuvarande extraktionen får kastas.
- Ingen automatisk upptäckt av nya händelser med LLM. Händelselistan är ägarens.
- Ingen ändring av dokumentlagret (`Dokument`/`Sida`/`Uppslag` i Neo4j), OCR-stegen
  eller kunskapsgrafens `NÄMNER`/`RELATERAR`.
- Ingen automatisk justering av en händelses tidsfönster ur observationerna. Systemet
  visar underlaget, ägaren bestämmer.

## Anti-mål (misslyckande även om det tekniskt fungerar)

- Ett värde som LLM:en tolkat visas som om det vore kontrollerat.
- Källtext som bara nås via klick, expander eller PDF-länk.
- En härledd tid utan synlig kedja till ankarhändelsens belägg.
- Ett belägg som tyst försvinner eller tyst slutar stämma (t.ex. efter omskanning av
  sidan).
- Ett namn ur OCR-texten som visas utan märkning när titeln säger något annat.
- En ny vy som är lika svår att navigera: fler än ett val innan man ser en händelse
  eller ett vittne med källtext.

## Begränsningar (från projektet)

- All SQLite-SQL i `src/db/` (`tests/test_sql_boundary.py`).
- Ny parameter på en operation går via `src/operations/registry.py` och kräver
  hjälptext i `admin_ui.OPERATION_HELP` (bevakas av testerna).
- Streamlit-sidor loggar via `web_log.get_logger`; pipelinekod via `ctx.log`.
- Text som renderas med `st.markdown` måste escapa `$` (LaTeX-gotcha).
- Grafen är ett register som byggs om ur beständiga kopior: inget som bara ägaren
  kan återskapa får ha Neo4j som enda kopia.
- Testerna når aldrig nätet; LLM, sökning och Neo4j injiceras (`run.Deps`).
- Dokumentationen (`docs/teknisk-referens.md`, `AGENTS.md`) uppdateras i samma
  ändring.

## Alternativ som övervägdes

| | Var händelser och belägg sparas | Avvägning |
|---|---|---|
| **A (valt)** | `data/ontologi/ankarhandelser.json`, skrivs av sidan | Varje ändring blir en git-diff: vem ändrade vad och från vilket belägg. Samma fil ägaren redan äger. Pris: ändringar ligger ocommittade tills ägaren kör `/cap`; samtidiga skrivningar kräver en enkel konfliktkontroll. |
| B | Nya tabeller i state.db, JSON bara startdata | Transaktioner och samma säkerhetskopia som Utredningspärmen, men historiken försvinner ur git och två källor kan glida isär. |
| C | Neo4j som sanning | Avfärdad: grafen byggs om och manuella belägg skulle kunna gå förlorade. |

Grunden för en händelse övervägdes i tre former: (1) härledd ur sina observationer,
(2) bara egna belägg, (3) egna belägg med observationerna bredvid. Ägaren valde
**3**. Alternativ 1 blir cirkulärt (LLM:en klassar mot listan den ska härleda) och
ger tunn grund där observationerna är få.

För relativa tider övervägdes (1) bara uttalade klockslag på tidslinjen och (2)
härledning. Ägaren valde **härledning**, med motiveringen att andra vittnesmål ger
den exakta tiden. Härledningen görs i kod, inte av LLM:en.

## Projekt 1: händelser med belägg

### Datamodell (ägarbeslut: A)

`ankarhandelser.json` får per händelse en lista `belagg`. Den globala flaggan
`utkast` tas bort och ersätts av en status per händelse som räknas fram: en händelse
utan belägg visas som **obelagd** (varning i sidan och i extraktionskörningen).

```json
{
  "handelser": [
    {
      "id": "palmes-lamnar-hemmet",
      "namn": "Palmes lämnar hemmet",
      "ordning": 1,
      "tid_fran": "20:30",
      "tid_till": "20:40",
      "beskrivning": "Olof och Lisbet Palme lämnar bostaden i Gamla stan.",
      "belagg": [
        {"stem": "<pdf-stam>", "sida": 2, "citat": "ordagrant ur sidan", "anteckning": null}
      ]
    }
  ]
}
```

- `citat` ska stå på sidan efter normalisering (gemener, hopvikta blanksteg, samma
  `normalize_text` som observationernas utdrag). Kontrollen görs när belägget sparas.
- Sidtexten hämtas ur `generated/text/<stem>.txt` (sida `n` = n:te `\f`-delen),
  samma källa som citat och ingest använder.
- Ett belägg som inte längre hittas på sidan (sidan har skannats om) **tas inte
  bort**. Det visas som "hittas inte längre på sidan" med den gamla citattexten och
  räknas som en varning i körningen. Laddningen av konfigurationen får inte fallera
  på det.
- `config.py` får en ren skrivfunktion (t.ex. `save_handelser(cfg_handelser,
  expected_hash)`) som validerar som `_handelser`, skriver atomärt (tempfil +
  `replace`), behåller UTF-8 och en stabil, läsbar formatering (en nyckel per rad så
  att git-diffen blir läsbar), och vägrar skriva om filens hash ändrats sedan den
  lästes (meddelande: "filen har ändrats — ladda om").

### Händelsernas påverkan på extraktionen

Händelselistan ingår i extraktionsprompten. Ändras en händelses `id`, `namn` eller
`beskrivning`, eller läggs en händelse till eller tas bort, klassas redan extraherade
sidor mot en annan lista. **Min lösning:** ett fingeravtryck av händelselistans
id/namn/beskrivning (inte tider och inte belägg) ingår i extraktionens identitet
bredvid `schemaversion`, så att urvalet väljer om sådana sidor automatiskt. Tider
skickas **inte** längre med i prompten (se projekt 2), så en tidsrättning kräver
aldrig ny extraktion. Sidan visar före sparandet när en ändring kommer att göra
sidor inaktuella ("ändringen gör N extraherade sidor inaktuella", varav M
granskade).

**Granskade sidor väljs inte om** när fingeravtrycket ändras — samma princip som i
dag ("hellre för få omextraktioner än överskrivna granskningar"); `--force` väljer om
dem uttryckligen. En granskad observation vars `handelse_id` eller `ankare` pekar på
en borttagen händelse behålls, hamnar under "Utan händelse" och märks "händelsen är
borttagen"; dess härledda tid försvinner (tiden blir relativ utan ankare).

**Händelser i gränssnittet:** ägaren kan lägga till, rätta och ta bort händelser på
sidan. En ny händelses `id` skapas ur namnet (slug, unikt) och är därefter **låst** —
ett namnbyte ändrar bara `namn`. En händelse kan bara tas bort när inga belägg finns
kvar; observationer som pekar på den behandlas som ovan. Id-byte görs bara genom att
redigera filen för hand.

### Grafen

`sync_reference_nodes` skriver `(Händelse)-[:BELÄGG {citat, anteckning}]->(Sida)`
ur JSON-filen och tar bort kanter som inte längre finns i filen. Saknas `Sida`-noden
(dokumentlagret ej inläst) hoppas kanten över med en varning. Grafen är bara en
kopia; sidan läser händelser och belägg ur JSON-filen.

## Projekt 2: ny extraktion som håller sig till det säkra

### Nollställning

Ny `schemaversion` (2). Operationen får en uttrycklig parameter (förslag
`--reset`) som tömmer `ontology_extractions`, `ontology_failures` och
ontologidelen av grafen (Observation, Vittne, MaskadUppgift, ObserveradPerson,
Egenskap och deras kanter, `SAMMA_PERSON`, `SAMMA_UPPGIFT`, stickprovsfiler) men
aldrig dokumentlagret, `Händelse`, `Kartplats`, `Nyckelperson` eller
kunskapsgrafen. Körningen skriver vad som togs bort. Parametern kräver bekräftelse
i Admin (`confirmation` i registret). Ägaren tog uttryckligen ställning: befintliga
data behöver inte bevaras.

### Vittnesnamn

- **Titelns namn** tolkas deterministiskt i kod ur `document_meta.titel` (ingen
  LLM): mönster som "Förhör med X …", "Alla förhör med X", "Förhör <datum> X",
  "Tillägg X …", med rollord ("Securitasvakten") och datum/årtal bortskalade.
  Initialer och förkortade namn ("AA", "Christer A") behålls som de står och
  expanderas aldrig. Titlar utan namn ("Buss 43", "PM daterad …") ger inget
  titelnamn. Tolkaren är en ren funktion med tabelltester över ett stort urval
  riktiga titlar.
- LLM:en anger namnet **ordagrant som på sidan** (eller att den talande är den
  förhörda personen när sidan är ett förhör i jag-form; nytt fält, se schemat).
- Koden avgör slutnamnet och dess källa (`namn_kalla`):
  - sidans namn liknar titelns namn (normaliserad likhet över en tröskel, t.ex. OCR
    "Lundqren" mot "Lundgren") → titelns stavning, `namn_kalla = "titel"`, sidans
    form sparas i `namn_ocr`;
  - den talande är den förhörda och titeln har ett namn → titelns namn,
    `namn_kalla = "titel"`;
  - sidans namn är någon annan, eller titeln saknar namn → sidans namn,
    `namn_kalla = "sida"`, visas märkt "ur OCR-text, ej bekräftat av titeln";
  - namnet står varken på sidan eller i titeln → okänt (som i dag);
  - platshållare och `[MASKAD]` → maskat vittne utan namn (som i dag).
- Ett dokument med flera förhörda personer ("Alla förhör med …") får titelns
  stavning bara för det namn som matchar titeln.

### Tider

LLM:en räknar aldrig fram en tid. Svarsschemats tidsfält ersätts av:

```
tid: {
  typ: "klockslag" | "relativ" | "saknas",
  text: ordagrann tidsangivelse ur sidan eller null,
  klockslag_fran / klockslag_till: "HH:MM" eller null   (bara typ klockslag)
  relation: {riktning: "före" | "efter" | "under",
             narhet: "strax" | "en stund" | "obestämd",
             ankare: händelse-id} eller null              (bara typ relativ)
}
```

Kontroller i `parse_response` (samma grind som utdraget i dag):

- `text` måste stå på sidan; annars blir tiden `saknas` med en varning.
- Ett klockslag godtas bara om siffrorna står i `text` (t.ex. "23.20", "kvart över
  elva" accepteras inte som klockslag utan blir relativ/saknas — ett klockslag i ord
  räknas inte om av LLM:en). *Byggarens val:* om klockslag skrivna i ord ska tolkas
  deterministiskt i kod.
- `ankare` måste vara ett händelse-id ur listan.

### Härledda tider

En ren modul (förslag `ontologi/tider.py`) räknar vid läsning — aldrig lagrat som
fakta — fram en härledd tid för en relativ observation:

- `efter`: [ankarets `tid_till` + min, `tid_till` + max]
- `före`: [ankarets `tid_fran` − max, `tid_fran` − min]
- `under`: ankarets fönster

Marginalerna per `narhet` ligger i en ny ägarredigerbar fil
`data/ontologi/tidsmarginaler.json` (startvärden: strax 0–10 min, en stund 5–30 min,
obestämd 0–60 min; ägaren kan ändra dem). Rättar ägaren en händelses tid flyttas alla
härledda tider med direkt. Uttalade klockslag går alltid före härledda. Ett uttalat
klockslag utanför händelsens fönster flaggas som **avvikelse**, rättas aldrig.

**Motsägelser och avvikelser räknas bara på uttalade klockslag.** Ett härlett fönster
kan vara upp till en timme brett och skulle ge många falska motsägelser; härledda
tider visas som sammanhang (och märks härledda i `timeline`), men `find_contradictions`
och avvikelseflaggan bygger enbart på `typ = klockslag`.

**Rättning av en observations tid:** ägaren kan byta typ, skriva ett klockslag eller
sätta riktning, närhet och ankare. Ursprunget sparas (som `original_*` i dag) och
visas bredvid: "rättad från: strax efter Filmen slutar (LLM)".

Relationer till andra vittnens iakttagelser ("efter att mannen sprungit förbi") tas
bara med när de går att knyta till en ankarhändelse; annars blir tiden `relativ`
utan ankare och sparas som text utan klockslag.

### Händelsekoppling och övriga fält

- Prompten får händelsernas `id`, `namn` och `beskrivning` men **inga tider**, så att
  LLM:en inte lånar händelsens tid som observationens.
- `handelse_id` sätts bara när utdraget självt beskriver händelsen; annars `null`.
  Okopplade observationer får en egen post "Utan händelse" i händelsevyn.
- `plats` och signalementets `varde_text` måste stå ordagrant på sidan; annars tas de
  bort med en varning (i dag är de overifierad fritext).
- Promptregeln skärps: "Är du osäker: lämna fältet tomt. Fyll aldrig i det som inte
  står." `osakerhet` får bara citera sidans egna osäkerhetsord ("tror", "ohörbart").

### Pilot före full körning

Innan hela urvalet körs extraheras ett litet urval (förslag 30 sidor ur olika serier,
inklusive förhör vars titel har namn och sådana utan) och granskas i den nya sidan.
Ägaren avgör om det blev bättre innan hela körningen startas. *Byggarens val:* exakt
urval.

## Den nya sidan

### Ingångar

`st.segmented_control` överst (samma mönster som Utredning, med spegling av valet i
`session_state` så att det överlever rerun): **Händelser | Vittnen | Stickprov**.

### Händelser

```
[ Händelser | Vittnen | Stickprov ]
Tidslinje: hela kvällen (alla händelser och observationer, ej låst till 23:00–23:40)

Händelse ▾  Palmes lämnar hemmet · 20:30–20:40 · 2 belägg · 5 obs (3 ogranskade, 1 avvikelse)
┌─ Händelse ──────────────────────────────┬─ Observationer ──────────────────┐
│ Namn / tid / beskrivning [Rätta]        │ Filter: status (inkl. avvisade)  │
│ Belägg (2)                              │ 20:50 Vittne A (titel) ⚠ avvikelse│
│ ┌ Nr 123 · s. 4 ──────────────────────┐ │  ┌ källtext, citat markerat ┐    │
│ │ …rad före…                          │ │  └──────────────────────────┘    │
│ │ ▌citat markerat▐                    │ │  [Godkänn] [Rätta] [Avvisa]     │
│ │ …rad efter…  (scrolla: hela sidan)  │ │ 23:12–23:17 (härledd) Vittne C   │
│ └──────────────────────── [Ta bort] ──┘ │  ↳ efter: Filmen slutar 23:05–…  │
│ [+ Lägg till belägg]                    │ [Nästa ogranskade →]             │
│ Stöd: klockslag i obs: 20:40, 20:45, 20:50                                 │
└─────────────────────────────────────────┴──────────────────────────────────┘
Karta för den valda händelsen
```

- Händelselistan visar per händelse: tid, antal belägg (eller **obelagd**), antal
  observationer, ogranskade och avvikelser. Det ersätter granskningskön: ägaren ser
  alltid vad som återstår och var. "Nästa ogranskade" hoppar inom händelsen och
  vidare till nästa händelse.
- **Rätta händelsen:** formulär för namn, tider och beskrivning; sparas via
  `save_handelser`. Ändringar som påverkar extraktionen förvarnas (se ovan).
- **Lägg till belägg:** sök i arkivet (återanvänd den befintliga hybridsökningen)
  eller ange dokument + sida; sidans text visas och ägaren klistrar in eller markerar
  citatet; citatet kontrolleras mot sidan innan det sparas. *Byggarens val:* hur
  markering av text görs i Streamlit (inklistring i textfält räcker som första
  version).
- **Stöd:** observationernas uttalade klockslag för händelsen listas (min, max,
  spridning) som underlag när ägaren sätter tidsfönstret. Ingen automatisk justering.
- **Observationer:** varje observation visar vittne (med `namn_kalla`-märkning),
  tid (uttalad eller härledd med kedja), status, källtext och besluten Godkänn,
  Rätta och Avvisa. Avvisade visas med filter och kan **ångras** (tillbaka till
  ogranskad). Statusbeslut ska kunna ändras i efterhand oavsett tidigare status.
- Händelsekopplingen kan rättas per observation (som i dag); rättningen visar vilken
  händelse LLM:en valde.

### Vittnen

```
Vittne ▾  Anna X (titel) · 3 förhör · sammanlänkad med 2 poster
 20:48  Palmes lämnar hemmet   Nr 88 · s. 2
        ┌ källtext, citat markerat ┐
 23:21  Skotten                Nr 412 · s. 5   ⚠ motsäger Nr 88
        ┌ källtext, citat markerat ┐
 [Godkänn] [Rätta] [Avvisa]   Länkade poster: Nr 88, Nr 412 [Skilj åt] [Koppla ihop…]
```

- Alla observationer från vittnet och dess sammanlänkade poster (`SAMMA_PERSON`) i
  tidsordning över hela kvällen, med samma källtextkomponent och samma beslut.
- Identitetsbesluten (koppla ihop, skilj åt) görs här med förhandsvisning, med samma
  regler som i dag: maskade vittnen får ingen identitetskant, avvisningar respekteras
  även indirekt.
- **Titelnamn ger förslag, aldrig automatisk koppling (ägarbeslut).** Vittnesposter i
  olika dokument med samma titelnamn (`namn_kalla = "titel"`, identiskt efter
  normalisering) får ett färdigt `SAMMA_PERSON`-förslag märkt "samma namn i
  dokumenttiteln". Vittnesvyn samlar förhören under en person först när ägaren
  godkänt förslaget; innan dess visas förslaget överst i vittnets vy med de berörda
  dokumenten och en knapp för att godkänna eller avvisa. Initialer och förkortade
  namn ("AA", "Christer A") ger inget förslag. Regeln om inga automatiska
  identitetskanter gäller oförändrat.
- Vittneslistan visar namn med källa, antal förhör och antal ogranskade.

### Var granskningsbesluten sparas

I dag lever status, rättningar och identitetsbeslut bara som egenskaper i grafen,
vilket strider mot regeln att det ägaren ensam kan återskapa inte får ha Neo4j som
enda kopia. Eftersom besluten nu ska kunna ändras och ångras flyttas de till
**state.db** (nya tabeller via `src/db/`, schemamigrering): ett beslut per
observation (status, rättade fält med original, tidpunkt) och per identitetspar.
Grafen får besluten som kopia vid inläsning och vid varje beslut. Observationens
nyckel är dess stabila id (stam, sida, extraktionshash, index), så ett beslut
knyts till exakt den extraktion det gällde; vid ny extraktion av en sida blir
besluten inaktuella på samma sätt som i dag. `backup.py` kan då förenklas eller tas
bort. *Byggarens val:* tabellernas exakta form.

### Stickprov

Finns kvar som kontrollverktyg (`review_sample_ui`) anpassat till den nya
observationsmodellen och källtextkomponenten.

### Källtextkomponent

En gemensam komponent (förslag `ontologi/source_view.py` för ren logik +
renderare) som används för både belägg och observationer:

- Läser sidan ur `generated/text/<stem>.txt`, hittar citatet med samma
  normalisering som kontrollen (tål radbrytningar och blanksteg), och visar citatet
  markerat med några rader före och efter. Resten av sidan går att scrolla i samma
  ruta (container med fast höjd) — inget klick krävs för att läsa.
- Rubrik: dokumentets nummer, titel, sida och en PDF-länk via den gemensamma
  openern (`casebook_ui.render_pdf_opener`) som komplement.
- Hittas inte citatet visas hela sidan med en tydlig varning.
- Texten escapas för markdown och `$`; markeringen får inte kunna injicera HTML ur
  arkivtexten.

## Övriga berörda delar

- `ontologi/queries.py`, `graph_tools.py`, `tool_text.py` och MCP-verktygen
  `timeline`/`find_contradictions` (`rag/mcp_server.py`, `Utredning.OPENAI_TOOLS`) ska
  följa den nya tidsmodellen: härledda tider märks som härledda i verktygssvaren och
  namnets källa anges. Promptens verktygsreferens hålls synkad.
- `ontologi/backup.py` exporterar granskningen i den nya modellen; händelser och
  belägg behöver ingen backup utöver git.
- `review_queue.py` och den separata identitetsvyn tas bort när den nya sidan
  ersätter dem.
- Dokumentation: `docs/teknisk-referens.md`, `AGENTS.md` (avsnitten om Mordnattens
  ontologi, granskning och stickprov).

## Ordning (mitt förslag)

1. Händelser med belägg: datamodell, `save_handelser`, källtextkomponenten,
   händelsevyns händelsedel, graf-synk. Ägaren kan direkt rätta "Palmes lämnar
   hemmet" och lägga belägg.
2. Ny extraktion: titelnamn, nytt schema, kontroller, härledda tider, `--reset`,
   pilot.
3. Observations- och vittnesvyerna på den nya modellen, stickprovet anpassat, gamla
   vyer borttagna.

Steg 3 bygger direkt på steg 2:s modell, så observationsdelen byggs inte två gånger.

## Lämnat åt byggaren

- Exakt likhetsmått och tröskel för titelnamn mot OCR-namn (tabelltestas mot riktiga
  titlar och kända OCR-varianter).
- Om klockslag i ord ska tolkas i kod.
- Hur citatmarkering görs i Streamlit (inklistring räcker först).
- Pilotens exakta urval.
- Antal kontextrader i källtextkomponenten och rutans höjd.

## Mina val (ägaren kan ändra)

- Den globala `utkast`-flaggan ersätts av statusen *obelagd* per händelse.
- Händelselistans fingeravtryck (id/namn/beskrivning) väljer om sidor automatiskt i
  stället för att ägaren höjer `schemaversion` manuellt.
- Tider skickas inte till LLM:en.
- Plats och signalement måste stå ordagrant på sidan.
- Startvärdena för tidsmarginalerna.
- Ett belägg som inte längre hittas behålls och flaggas.
- Granskningskön och identitetsvyn ersätts av räknare och vittnesvyn.
- Granskade sidor väljs inte om när händelselistan ändras; observationer mot en
  borttagen händelse hamnar under "Utan händelse".
- Händelser kan läggas till och tas bort på sidan; `id` låses när händelsen skapas.
- Motsägelser och avvikelser räknas bara på uttalade klockslag.
- En rättad tid visar vad den rättades från.
- Granskningsbesluten sparas i state.db med grafen som kopia (kräver
  schemamigrering).
