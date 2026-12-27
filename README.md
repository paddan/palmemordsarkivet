# palmemordsarkivet

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Skript för att ladda ner, OCR-tolka och söka i material om Palmemordet från
[palmemordsarkivet.se](https://palmemordsarkivet.se) och
[wpu.nu](https://wpu.nu/wiki/Dokument). Palmemordsarkivet länkar till PDF:er
via ett publikt Google Sheet, medan WPU kompletterar med fler dokument och
ibland bättre skanningar av samma material.

Pipelinen laddar ner arkivet, OCR-tolkar varje sida (Tesseract + Surya-fallback
vid Tesseract-fel och på svåra sidor; valfritt med Surya 2-layout som läser sidor
som struktur — blanketter, förhör, tabeller; se
[Surya 2-layout i tekniska referensen](docs/teknisk-referens.md#surya-2-layout---surya-engine-layout)), indexerar texten i en lokal
vektor-databas och ger dig ett
webgränssnitt där du kan ställa frågor om Palme-mordet — med källhänvisningar
tillbaka till original-PDF:erna. Som komplement kan materialet byggas upp som en
kunskapsgraf och utforskas visuellt.

![Fråga-sidan i webbgränssnittet: frågan "Hur många och vilka bevittnade
mordet?" i RAG-läget, svaret med källhänvisningar till dokumentnummer och sida,
sökinställningarna i sidofältet och räknaren för token och kostnad i botten](Palmemordsarkivet.png)

*Fråga-sidan i RAG-läget: läget väljs högst upp, frågan ställs i mitten och
svaret citerar källorna med dokumentnummer och sida. Sökvalen (reranker,
top-K/top-N, facetter och fuzzy) ligger minimerade i sidofältet, och under dem
står räknaren för token och kostnad.*

## Från PDF till sökbart arkiv

Pipelinen förbereder materialet för sökning: nedladdning, OCR med
maskeringsdetektering, sammanslagning och normalisering, kvalitetsbedömning
och indexering i vektor-databasen. Stegen och ett diagram över flödet finns i
[Teknisk referens → Användning](docs/teknisk-referens.md#användning).

SQLite håller reda på vad som redan är gjort, så pipelinen kan återupptas och
bara bearbeta det som behövs. LanceDB lagrar det sökbara indexet.
En **embedding** är en numerisk representation av textens betydelse; den
gör att sökningen kan hitta relevanta utdrag även när ordvalet skiljer sig.
LLM-korrigering är valfri och separat från LLM:en som senare besvarar frågor.

## Web-gränssnitt

Efter nedladdning och OCR-scanning finns ett webgränssnitt (`./web.sh`, en
genväg till `.venv/bin/python scripts/web.py`) med
åtta sidor i menyn:

- **Sök** hittar i titlar och text från en enda ruta, även svärtade avsnitt.
- **Omaskning** låter en vald LLM undersöka maskeringar med hjälp av andra
  arkivdokument och valfri webbsök, och samlar de belagda förslagen för
  granskning och godkännande.
- **Fråga** ger AI-svar med källhänvisningar, i tre lägen: fråga arkivet, utredning
  och jämför källor.
- **Mordnatten** visar källhänvisade händelser och observationer från mordkvällen.
- **Graf** visar hur personer, platser, organisationer och dokument hänger ihop.
- **Pärm** samlar sparade svar, bokmärken och anteckningar.
- **Flöden** leder dig steg för steg genom arbetet med materialet: nya dokument,
  granska och skanna om, förbättra texten, kunskapsgraf, Mordnatten och omaskning.
- **Admin** är driften: jobbhistorik, logg, grafdatabas, LLM-profiler och inställningar.

Läsvyn och Sidgranskning står inte i menyn. De öppnas från en
sökträff, ett citat, ett dokument eller ett flöde.

### Fråga

Det finns två sätt att besvara en fråga, och ett tredje läge som jämför källor. I RAG-läget hämtar programmet kontext
före LLM-anropet; i MCP-läget styr LLM:en själv vilka sökningar och sidläsningar
som behövs. [Teknisk referens → Ställ frågor](docs/teknisk-referens.md#4-ställ-frågor)
visar båda flödena i ett diagram.

Arkivet används som källunderlag vid frågetillfället; modellerna tränas inte
om på dokumenten. Källhänvisningarna låter dig kontrollera LLM:ens tolkning
mot originalmaterialet.

#### RAG (standard)

En fast pipeline: frågan
embedas och matchas mot vektorindexet, de bästa utdragen rerankas, och de
6 mest relevanta skickas som kontext till AI som formulerar svaret med
källhänvisningar. Snabbt och förutsägbart — passar enkla faktafrågor där ett
söksteg räcker. Finns samma text i flera dokument visas den en gång, med raden
*Finns även i: …*.

Vilken reranker som används väljs i **Sökinställningar → Reranker** i
sidofältet: **BGE –
lokal** (standard) eller **Ingen**. Där finns också **Jev – OpenRouter,
experimentell**, som gav bättre källurval i den inledande pilotstudien
([docs/jev-reranker-pilot.md](docs/jev-reranker-pilot.md)) men kräver
`OPENROUTER_API_KEY` och gör debiterade anrop till en extern tjänst. Efter varje
sökning visar en rad vilken reranker som användes och hur lång tid den tog (**BGE**
och **Jev**); för Jev även antal indatatoken och leverantörens rapporterade
kostnad. **Ingen** hoppar över omrankningen helt.
Båda lärna har samma meny, men
den är separat för varje läge: rattarna i utredningsläget gäller varje sökning
modellen gör, och de går före de sökparametrar modellen själv anger.

#### MCP (utredningsläge)

AI söker *autonomt* via
[Model Context Protocol](https://modelcontextprotocol.io). Istället för en
fast pipeline får AI:n tillgång till verktyg (`search_archive`, `get_page`)
som den anropar hur många gånger den vill — provar olika söktermer, följer
upp intressanta träffar och läser hela sidor för mer kontext. Bättre täckning
på komplexa flerstegs-frågor, men långsammare (~1–3 min).
Modellen kan också avsluta svaret med **spår att gräva vidare i**: belagda luckor
och motsägelser i materialet, med en **Gräv**-knapp som ställer nästa fråga, och
en motfråga när svaret beror på vilken hypotes eller tidsperiod du avser.
Räcker inte arkivet, eller är modellen osäker — ett namn, en plats, en förkortning,
en firma, en adress, eller frågan "hur är det i dag" — kan du slå på **Tillåt
webbsök** under *Sökinställningar*. Sökningar görs också för att kontrollera
samtida företeelser när arkivet svarar, och modellen ska märka varje uppgift
därifrån som `[webbkälla: domän, titel](url)` och säga att den kommer från
internet, aldrig citera den som arkivmaterial. Avstängt som standard: det kräver
en söknyckel och debiterar en sökavgift per anrop. Sökningen är inte låst till
OpenRouter — **Sökmodell** låter dig välja vilken av dina konfigurerade
LLM-profiler som gör sökningen (profilens leverantör avgör sök-API:et), och
**Standardval för webbsök** gör valet till förstahandsval nästa gång.

Läget väljs med en segmenterad kontroll högst upp: **Fråga arkivet (RAG)** och
**Utredningsläge (MCP)**. Båda lärna har en hopfällbar sektion *Sökinställningar* i
sidofältet (minimerad som standard) med reranker, top-K, top-N, antal
verktygsomgångar och tak för antalet webbsökningar per fråga. I RAG-läget
finns dessutom facetter och OCR-tolerant fuzzy-sökning, och rattarna gäller den
enda sökningen; i utredningsläget gäller de varje sökning modellen gör. Chatten
och **Ny konversation** finns bara i utredningsläget. Sidofältet visar dessutom LLM-profilen, kunskapsgrafens
toggle och en räknare över token och ackumulerad kostnad för profilen, som alltid
ligger allra sist.

LLM-profiler skapas och redigeras i ett sammanhållet formulär under **Admin →
LLM-profiler** och väljs i Utredningssidans sidofält. I
samma panel anger du profilnamn, standardstatus, tjänst och modell; endpoint,
miljövariabel och priser (USD per 1M token, för kostnadsräkningen) ligger under
avancerade inställningar. Själva API-nyckeln sparas aldrig.

**Admin → Inställningar** har en sektion **Promptar** där systempromptarna för RAG-läget och
Utredningsläget kan skrivas om, var för sig, och återställas till standard.
Varje promptkort har en hopfällbar **Skrivhjälp** med riktlinjer och MCP-verktygens
parametrar — en egen sparad prompt ersätter hela standardtexten, inte bara det du
ändrat. Ändringarna sparas i `generated/prompts.json` och gäller vid nästa fråga.

### Sök

Fliken **Sök** letar i både dokumenttitlar och text utan att fråga AI:n. Varje
dokument visas en gång, med sina träffsidor och en rad om varför det kom med.
Namn hittas även när arkivet stavar dem med enkel eller dubbel konsonant
(*Jeppson*/*Jeppsson*). **Bara maskerat** begränsar till textavsnitt där något är
svärtat; utan sökord visas dokumenten med flest maskeringar. De tekniska
reglagen ligger under **Avancerat**.

### Omaskning

**Omaskning** låter en vald LLM-profil gå igenom maskeringar (`[MASKAD]`) och
försöka härleda vad som döljs — med arkivsökning i andra dokument och, om du slår
på **Tillåt webbsök**, med webbsökningar. Varje förslag måste ha ett verifierat
belägg: ett ordagrant citat från en annan arkivsida eller en webb-URL som
faktiskt returnerats av webbsökningen. Förslag utan belägg sparas inte, och
innehållet bakom en maskering gissas aldrig ur modellens allmänkunskap.

Starta under **Flöden → Omaskning** eller med `./unmask_redactions.sh`; kör först
med **Bara visa urvalet** för att se antal maskeringar och en kostnadsuppskattning.
Standard kör 25 maskeringar per omgång (`--limit 0` tar alla) och webbsök är
avstängt som standard. I vyn **Omaskning** läser du varje maskering i sitt
sammanhang, kontrollerar beläggen och godkänner eller avvisar förslagen.
Godkännande ändrar bara hypoteslagret: källtexten, sökindexet, grafen och
vanliga svar påverkas inte. Godkända förslag visas som en tydligt märkt ruta
*LLM-hypotes (godkänd), inte källtext* i läsvyn.

### Läsvyn

Läsvyn visar en PDF-sida bredvid texten. Sökträffar, källkort och citat i
svaren öppnas här, på rätt sida. Du kan söka i dokumentet, bläddra, bokmärka,
anteckna och gå vidare till dokumentet i grafen. Godkända omaskningsförslag
visas bredvid texten i en separat hypotesruta.

Troliga felstavningar från OCR-läsningen är prickat understrukna. Pekar du på ordet visas
förslaget, men texten är alltid den som lästes.

Sidor på andra språk översätts till svenska när nya dokument läses in, om du har valt en modell för det i
**Admin → LLM-profiler**. Det går också att starta under **Flöden → Förbättra texten**.
Översättningen visas i en egen flik, märkt som maskinöversatt, och går att söka i.
Träffar och hänvisningar gäller alltid originalsidan.

### Pärm

I **Pärm** visas fråga/svar-spår som sparats från både RAG- och
MCP-läget som kollapsade poster med kort rubrik; öppna en post för att läsa
svaret, källorna, modellvalet, grafentiteterna och eventuell egen anteckning.
Källorna visas som källkort som öppnas i läsvyn eller som PDF, och sparade
grafentiteter har en länk som återskapar grafen i Graf-sidan. Källor i svarens
källista kan också bokmärkas separat så att du snabbt hittar tillbaka till
viktiga PDF:er och sidor. En egen flik samlar dessutom alla **anteckningar** du
skrivit på källor (✏️-rutan på källkorten) — flera anteckningar per källa.
Hela pärmen (svar, bokmärken och anteckningar) går att ladda ner som Markdown
eller JSON.

### Sidgranskning

**Sidgranskning** (öppnas från Flöden → Granska och skanna om, eller *Skanna om sidan* i läsvyn) visar
en PDF-sida bredvid texten som OCR:en gav (text,
Markdown, layoutblock och blankettfält), och låter dig skanna om just den sidan
med en annan motor eller återställa en tidigare läsning. För att skanna om
många sidor på en gång finns steget **Skanna om många sidor** i samma flöde
(`./rescan_pages.sh`): den läser om alla sidor under en kvalitetspoäng med vald
motor — även en LLM-profil som läser sidbilden — och behåller den bättre
läsningen. Se [Teknisk referens](docs/teknisk-referens.md).

### Jämför källor

Läget **Jämför källor** under **Fråga** är ett korsförhörsläge: ange ett ämne så hämtas
flera källor och AI:n ställer dem mot varandra och lyfter fram var de **säger emot**
varandra — i stället för att jämka ihop uppgifterna som i vanliga svar.
Referenserna i svaret öppnar sidan i läsvyn.

### Mordnatten

**Mordnatten** öppnar med en tidslinje och en karta över observationerna. Välj en
händelse, en person eller ett vittne för att avgränsa urvalet. **Motsägelser** har en
egen vy: olika klockslag för samma händelse samlas i en lista, och ett vittne
jämförs med sina egna uppgifter om platsen. Filtren är desamma. **Händelser** visar
mordnattens ankarhändelser med sina belägg, där varje beläggs källtext visas direkt med citatet markerat. Där
rättar du tider, lägger till belägg (sök eller ange sidan, klistra in citatet)
och lägger till eller tar bort händelser. Observationer kan du godkänna, avvisa och
rätta direkt under tidslinjen.

I alla granskningsvyer visas citatet markerat mitt i sidans text (hela sidan går
att fälla ut), och **Öppna PDF** öppnar OCR-PDF:en på rätt sida med citatet
gulmarkerat. **Identiteter** samlar vittnesposter med samma eller liknande namn
("Engström" och "Stig Engström"); varje post godkänns eller avvisas för sig mot en
referenspost, och listan visar hur många beslut som återstår per grupp. Där rättar du också
ett namn som OCR har läst fel (**Rätta namn**) och flyttar iakttagelser som hamnat på fel person
(**Byt vittne**). Är vittnet rätt fast dokumentets titel nämner någon annan tar **Vittnet stämmer**
bort varningen.
**Granskning** leder dig genom tre steg: ① *Förbered* låter regler och en andra
LLM-modell maskinkontrollera de ogranskade observationerna mot källsidan
(`./verify_mordnatten.sh`), ② *Granska* visar en post i taget med maskinens förslag,
status och hur mycket som är kvar och klart, och ③ *Kontrollera kvalitet* tar
stickprov och mäter maskinens felandel. En **maskinkontrollerad** observation är
aldrig mänskligt granskad och märks alltid så.

`./extract_mordnatten.sh` läser utvalda arkivsidor och lägger in observationerna
som **ogranskade** uppgifter. Kör med `--dry-run` för att se urval och beräknad
kostnad. Urvalet och ankarhändelserna ligger i `data/ontologi/`.
Tider som bara anges relativt ("strax efter att filmen slutat") räknas fram ur händelsen och är märkta som härledda;
vittnets namn tas ur dokumenttiteln när den anger ett förhör eller ett vittne. Är titeln bara
ett namn och sidan nämner ett annat vittne gäller sidans namn, märkt som osäkert.
Använd PDF-länken för att kontrollera uppgiften mot källsidan.

### Graf

Grafen ligger i menyn och öppnas även med *Visa i grafen* från ett dokument eller
*Sök i grafen* från en sökning. Överst står hur många av arkivets dokument den bygger på.
Sidan visualiserar kunskapsgrafen: sök en person, plats eller
organisation och utforska dess nätverk av relationer och källdokument som ett
interaktivt ego-nätverk — dubbelklicka en nod för att fälla ut dess grannskap
eller öppna ett källdokument. Samma graf kan även visas till ett svar i
frågeläget, centrerad kring de entiteter svaret handlar om — den byggs först när
du öppnar grafsektionen, inte automatiskt efter varje svar. I Graf-sidan kan du
också återkommande hitta tveksamma noder och relationer, granska dem mot
källsidan manuellt eller med LLM-förslag och sedan förhandsvisa, uppdatera och
verifiera Neo4j. Beslut som blivit inaktuella efter en ny extraktion kan
återställas i samma vy innan grafen uppdateras.
I samma vy kan du skapa en global namnregel, till exempel
`RKA2` → `Rikskriminalen A2`, och se dess träffar innan den används över hela
den granskade grafen.

Grafen innehåller också alla dokument och sidor med metadata ur filnamnen —
uppslag, hänvisningar ("se 531.1") och delar — så att du kan söka på
dokumentnummer, titel eller uppslagskod (`D-4991`) och se dokumentets kopplingar
och öppna PDF:en. Dokumentnoderna läses in med `./load_documents.sh` och sist i
Full pipeline. Neo4j körs i podman och startas av `./web.sh`.

## Dokumentation

- **[Kom igång](docs/kom-igang.md)** — installation, API-nyckel, kör pipelinen
  och ställ din första fråga.
- **[Teknisk referens](docs/teknisk-referens.md)** — alla steg och flaggor i
  detalj: nedladdning, OCR (Tesseract/Surya, valfri Surya 2-layout), indexering, RAG/MCP, state-databasen,
  kunskapsgrafen (Neo4j via podman), ontologin för mordnatten, LLM-konfiguration, filöversikt och
  tester.
- **[Designbeslut](docs/designbeslut.md)** — icke-uppenbara beslut, invarianter
  och fallgropar per område, för den som ändrar koden.

## Licens

Koden är licensierad under [MIT](LICENSE). Materialet i arkivet ägs av sina
respektive upphovsmän och berörs inte av denna licens.
