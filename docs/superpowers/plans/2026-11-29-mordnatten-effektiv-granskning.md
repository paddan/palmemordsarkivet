# Effektiv granskning av Mordnatten — implementationsplan

> **För kodagenter:** Använd Superpowers `subagent-driven-development` eller `executing-plans`. Följ uppgifterna i ordning och markera varje steg när verifieringen är klar.

**Mål**. Granska en vittnesidentitet i taget, hitta observationer med störst granskningsbehov och mät kvaliteten per extraktionskörning med reproducerbara stickprov.

**Arkitektur**. Mordnatten får en granskningsyta med identitetsgrupper, en prioriterad observationskö och stickprov. Rena funktioner beräknar förslag och urval. Neo4j förblir källa för beslut och SQLite förblir källa för extraktionsmetadata. Operatören får förhandsvisa ett gruppbeslut innan det skrivs i en transaktion.

**Teknik**. Python 3.11+, Neo4j 5, SQLite, Streamlit och pytest.

**Underlag**. [Ontologins design](../specs/2026-11-27-ontologi-mordnatten-design.md) och [delprojekt 3](2026-11-28-ontologi-vyn-mordnatten.md). Uppgifterna nedan konkretiserar beslutet att prioritera identitetsgrupper, avvikelser och stickprov.

## Krav för hela arbetet

- Maskerade vittnen behandlas separat och deltar aldrig i identitetsförslag. Namnlikhet är en grund för förslag. En uttrycklig avvisning måste gälla också när en serie andra länkar annars skulle sammanföra paret.
- En bekräftad identitetsregel får hantera tydliga fall i grupp. Granskaren ser vilket belägg regeln använder och kan undanta enskilda vittnesposter före skrivning. Ett identitetsbeslut ändrar bara identitetslänkar.
- Källor visas med dokumentnummer, sida, utdrag och befintlig PDF-öppnare. Alla granskningsbeslut bevarar källspår och tidpunkt.
- Använd svenska i gränssnitt, dokumentation, loggar, kommentarer och docstrings. Använd parameteriserad Cypher, logga id:n, regel, antal och konfliktorsak. Utelämna full källtext och hemligheter ur loggen.
- Uppdatera berörd användardokumentation och `AGENTS.md`. Kör `.venv/bin/python scripts/test.py --static` före överlämning. Kör skrivande Neo4j-tester endast mot den tomma testdatabasen på port 17687 med `NEO4J_TEST_URI` och `PALME_REQUIRE_NEO4J_TESTS=1`. Produktion kan användas för läsande förhandsvisning. Inga automatiska commits eller pushar.

## Uppgift 1 — Visa identitetsförslag och beslut tydligt

**Filer**. Lägg till `src/ontologi/identity_review.py` och `tests/test_ontologi_identity_review.py`. Ändra `src/ontologi/view.py`, `src/pages/7_Mordnatten.py`, `tests/test_ontologi_view.py` och `tests/test_mordnatten_page.py`.

- [ ] Skriv fallerande tester för tre dokument med samma normaliserade namn. Före granskning ska de ge en gemensam förslagsgrupp och tre obekräftade vittnesposter. Testa också A–B och B–C som godkända med A–C avvisad. Gruppen ska flagga konflikten och får aldrig presentera A och C som en bekräftad identitet. Lås samma beteende med lika namn, utan transitive länkar. Testa att en maskad uppgift utelämnas.
- [ ] Implementera `identity_review.plan_groups(witnesses: list[dict]) -> list[dict]`. Återanvänd radformen från `_witnesses`. Returnera en grupp med `name_key`, `members`, `approved_pairs`, `rejected_pairs` och `conflict`. Normalisera med `casefold()` och hopvikta blanksteg. Kanonisera varje par med `tuple(sorted((a, b)))`. Beräkna komponenter via godkända kanter och kontrollera att ingen innehåller ändpunkterna i ett avvisat par. Visa vid konflikt delposterna separat med konfliktskäl. Namnförslag kan visas tillsammans i granskningsytan, medan vittnesväljaren visar individuella poster och konfliktfria godkända komponenter. Läs namngivna mellanled så att ett aktuellt händelsefilter inte döljer en avvisning.
- [ ] Visa **Identiteter** i Mordnatten. Varje grupp visar namn, antal dokument, befintliga beslut och källkort. AppTest ska skilja namnträff från bekräftad identitet och visa en avvisning även när båda namnen är lika. Kör `.venv/bin/pytest tests/test_ontologi_identity_review.py tests/test_ontologi_view.py tests/test_mordnatten_page.py -q`.

## Uppgift 2 — Förhandsvisa och verkställ ett helt gruppbeslut

**Filer**. Ändra `src/ontologi/identity_review.py`, `src/ontologi/review.py`, `src/ontologi/backup.py` och `src/pages/7_Mordnatten.py`. Testa i `tests/test_ontologi_identity_review.py`, `tests/test_ontologi_review.py`, `tests/test_ontologi_backup.py` och `tests/test_mordnatten_page.py`.

- [ ] Skriv fallerande tester för en referenspost och tre föreslagna poster, varav en undantas och en har ett tidigare avvisat par. Testa att förhandsvisningen är skrivfri, att samma beslut kan skickas om utan dubletter, att ändrade gruppdata stoppar skrivningen och att en säkerhetskopia återställer manuella länkar efter omladdning. Testa samtidiga beslut för samma vittnespost mot isolerad Neo4j.
- [ ] Implementera `preview_identity_group(session, *, anchor_id: str, member_ids: list[str], evidence: dict[str, dict]) -> dict`. Returnera `token`, `add`, `approve`, `already_approved`, `blocked` och `evidence`. Använd befintliga `Vittne.id` och gör en länk från varje ny medlem till referensposten. Fingeravtrycket byggs av sorterade medlems-id:n, befintliga statusar, aktiva källobservationer och valda belägg. Blockera en länk om den förenar två komponenter med ett tidigare avvisat par mellan sig, om en post försvunnit eller om en berörd komponent redan är konfliktfylld.
- [ ] Implementera `apply_identity_group(session, *, anchor_id: str, member_ids: list[str], evidence: dict[str, dict], expected: str) -> dict` i en `execute_write`. Lås berörda `Vittne`-noder i stabil id-ordning enligt befintligt skrivlåsmönster. Bygg om förhandsvisningen i transaktionen. Spara inga beslut om underlaget ändrats, någon aktuell post är ogiltig eller ett valt par är blockerat. Samordna det med låsningen i det befintliga enskilda `set_link_status` så att båda vägarna respekterar avvisningar. Använd befintlig kant om den finns i endera riktningen. Skapa annars en kanoniskt riktad `SAMMA_PERSON` med `MERGE`. Spara `godkänd`, `granskad_at` och en beslutsorsak. Använd `kalla='granskning'` för nya manuella kanter.
- [ ] Lägg till en konservativ regel som väljer ut poster med **exakt namn och uttrycklig källhänvisning mellan posterna**. Första versionen använder en hänvisning som operatören har markerat vid källsidan. Den kan sen återanvändas för att välja en hel grupp. Poster som bara delar namn visas för samlat beslut. Enstaka undantag och det särskilda alternativet **Avvisa koppling** är tillgängliga före verkställighet. För Stig Engström ska operatören kunna granska ett urval och bekräfta gruppen i samma flöde.
- [ ] Utöka backup med valfria beslutsegenskaper och stöd för att återskapa en saknad manuell `SAMMA_PERSON` mellan två befintliga `Vittne`. Kontrollera avvisningar och sammanhängande komponenter även vid återställning. En äldre version 1-kopia utan de valfria fälten ska läsas som förut. Försvunna ändpunkter räknas i `saknas`. Kör uppgiftens fyra testfiler och kontrollera återställning i testgrafen.

## Uppgift 3 — Prioritera observationer i Mordnatten

**Filer**. Lägg till `src/ontologi/review_queue.py` och `tests/test_ontologi_review_queue.py`. Ändra `src/pages/7_Mordnatten.py` och `tests/test_mordnatten_page.py`.

- [ ] Skriv fallerande tester där en observation förekommer i två motsägelser och därför visas en gång med två motiveringar. Testa att bedömda observationer kan vara motpart och att endast ogranskade aktiva rader blir köposter. Testa stabil ordning vid lika prioritet och ett tomt urval.
- [ ] Implementera `build_queue(rows: list[dict], contradictions: list[dict], *, cited_ids: set[str] | None = None) -> list[dict]`. Returnera `observation_id`, `reasons`, `priority` och `counterpart_ids`. Återanvänd `queries.find_contradictions`. Lägg högst prioritet på en motsägelse, därefter explicit osäkerhet eller oklar attribution och därefter en observerad källhänvisning från Utredning. Behåll orsak och exakt källsida. Deduplicera per observations-id och sortera på prioritet, dokumentstam, sidnummer och id. Ingen prioritet innebär vanligt sökbart underlag utanför kön. Bearbeta hela det valda underlaget och paginera presentationen, så att motsägelser över sidgränser ingår.
- [ ] Återanvänd källupplösningen från `src/citations.py` i `src/Utredning.py`. Skicka bara entydigt upplösta kombinationer av dokument och sida vidare till Mordnattens granskningsvy via sessionens tillstånd. Markera bara en specifik observation som citerad om den är den enda på sidan. Annars får källsidan en egen grupp med kandidater. Använd denna signal från den aktuella sessionen, med samma sorts källa som i svarsgrafen.
- [ ] Visa orsak, motpart och PDF-länk i **Granskningskö**, med filter på anledning och händelse. Återanvänd befintliga enskilda granskningsåtgärder. AppTest ska visa att ett granskningsbeslut tar bort objektet ur den ogranskade kön och att båda källsidorna i en motsägelse går att nå. Kör `.venv/bin/pytest tests/test_ontologi_review_queue.py tests/test_mordnatten_page.py tests/test_utredning_ui.py -q`.

## Uppgift 4 — Stickprov per extraktionskörning

**Filer**. Lägg till `src/ontologi/review_sample.py` och `tests/test_ontologi_review_sample.py`. Ändra `src/pages/7_Mordnatten.py`, `tests/test_mordnatten_page.py`, `docs/kom-igang.md`, `docs/teknisk-referens.md` och `AGENTS.md`.

- [ ] Skriv fallerande tester för fast frö, omordnad indata, färre rader än begärt och en sida som annars skulle kunna hamna i båda stickproven. Testa att en sida med noll observationer kan väljas och att en omextraherad sida markeras som ändrad när en gammal urvalsfil öppnas.
- [ ] Implementera `build_sample(rows: list[dict], *, seed: str, random_count: int = 20, risk_count: int = 10) -> dict`. Läs `db.list_ontology_extractions` med profil, modell och valt intervall för `extracted_at`. Visa intervallet som urvalsdefinition. Extraktionsraderna innehåller den senaste versionen per sida. Spara därför ett nedladdningsbart JSON-manifest med tidsintervall, profil, modell, frö, `pdf_stem`, `sida`, `text_hash`, extraktionshash och urvalsskäl. Använd SHA-256 över frö, stam och sida som stabil sortering för slumpdelen. Välj därefter från återstående högrisksidor med befintliga extraktionsvarningar, misslyckade försök eller låg OCR-kvalitet där uppgiften finns. Deduplicera på `(pdf_stem, sida)` och håll isär slumpdel och riskdel i sammanställningen.
- [ ] Visa stickprovens sidor med källöppnare, observationer och varningsgrupp. Ta med både tomma svar och misslyckade sidor när de ingår i underlaget. Jämför manifestets hash mot aktuellt underlag när ett sparat urval öppnas. Visa ändrad eller saknad sida uttryckligen. Använd observationernas befintliga granskningsbeslut och visa antal bedömda per delurval. Visa sidor utan bedömda observationer i en egen rad så att de syns vid kontroll av bortfall.
- [ ] Dokumentera hur man granskar ett identitetskluster, tolkar kön och återkommer till samma stickprov. Dokumentera vilka siffror som hör till slumpurval respektive riskurval och att resultaten för det senare lokaliserar feltyper. Kör `.venv/bin/pytest tests/test_ontologi_review_sample.py tests/test_mordnatten_page.py -q`.

## Slutverifiering

- [ ] Kör hela statiska sviten inklusive Neo4j-integrationerna i en isolerad testgraf. Kontrollera särskilt att gruppbeslut från olika sessioner inte kan kringgå en avvisning och att backup från tidigare versioner fortfarande fungerar.
- [ ] Kör en läsande förhandsvisning på arkivet. Visa antal namnförslag, antal blockerade konflikter och antal gruppbeslut för Stig Engström. Kör motsvarande skrivflöde i testgrafen med representativa fixturer.
- [ ] Kontrollera att **Identiteter**, **Granskningskö** och stickprovet är användbara i AppTest, med källsidor, tydliga skäl och uppdaterat statusläge efter beslut. Gå igenom ett stickprov för att verifiera att samma frö och manifest ger samma sidor.
