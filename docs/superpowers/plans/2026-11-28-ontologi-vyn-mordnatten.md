# Ontologi: vyn Mordnatten och granskning — implementationsplan

> **För agentiska arbetare:** KRÄVD UNDER-SKILL: använd superpowers:subagent-driven-development (rekommenderas) eller superpowers:executing-plans för att genomföra planen uppgift för uppgift. Stegen använder kryssrutor (`- [ ]`).

**Mål:** Observationerna från mordnatten går att se som tidslinje, karta och motsägelser, granskas på plats (godkänn, avvisa, rätta) och säkerhetskopieras — och Karta-sidan med sin gamla observationsmodell ersätts.

**Arkitektur:** Ett läsmodul `src/ontologi/queries.py` hämtar observationer ur Neo4j till platta rader, och rena funktioner bygger tidslinje, motsägelser och spridning ur raderna (samma modul används av Utredning i delprojekt 4). `src/ontologi/review.py` skriver granskningsbeslut, `src/ontologi/backup.py` exporterar och återställer det som bara finns i Neo4j. Sidan `src/pages/7_Mordnatten.py` ritar allt. Den gamla kartmodellen (tomma tabeller, kandidatkö, extraktor) tas bort.

**Teknik:** Python 3.11+, Neo4j 5, Streamlit (Altair för tidslinjen — finns redan med Streamlit), folium + streamlit-folium (finns), pytest.

**Spec:** `docs/superpowers/specs/2026-11-27-ontologi-mordnatten-design.md` — delprojekt 3 (avsnitten Granskningsstatus, Motsägelser, Vyn Mordnatten, Säkerhetskopiering). Bygger på delprojekt 1–2 (dokumentlagret och `src/ontologi/`), som är klara.

## Globala villkor

- Kommentarer, docstrings, UI-text, loggrader och dokumentation på svenska.
- Ingen `git commit`/`git push` av agenter.
- All SQLite-SQL i `src/db/` med re-export; schemaändringar som ny migration i `src/db/_schema.py`.
- Ny operation kräver registerpost, `scripts/X.py`, `./X.sh` och `OPERATION_HELP` (en punkt per visat fält); en borttagen operation tas bort på alla fyra ställen.
- Cypher alltid parametriserad. Inga skrivningar mot `NÄMNER`, `RELATERAR`, `HAR_SIDA`, `INGÅR_I`, `HÄNVISAR_TILL`, `DEL_AV`.
- **Status:** `ogranskad`, `godkänd`, `avvisad`, `rättad`, `inaktuell`. Granskningen sätter bara `godkänd`, `avvisad` eller `rättad`; ingen kod sätter någonsin tillbaka `ogranskad`, och `inaktuell` sätts bara av inläsningen. Varje granskningsskrivning sätter `granskad_at`.
- **"Bara granskade"** = status `godkänd` eller `rättad`. `avvisad` och `inaktuell` räknas aldrig i tidslinje eller motsägelser.
- **Maskning:** en `MaskadUppgift` visas som "maskat vittne" med kategori och roll, aldrig med ett namn, och granskningen kan aldrig ge den `SAMMA_PERSON` eller ett namn.
- Grafen är inte belägg: varje observation i vyn visas med utdrag och en PDF-knapp till källsidan (`casebook_ui.render_pdf_opener` med `page=`).
- Sidan klarar att Neo4j inte svarar: ett tydligt meddelande, inget undantag.
- Streamlit-sidor loggar via `web_log.get_logger("mordnatten")`.
- Neo4j-tester märks `@pytest.mark.neo4j` och använder fixturen `neo4j_session` (testcontainer på port 17687, aldrig 7687).
- Verifiering: `.venv/bin/python scripts/test.py --static` grönt efter varje uppgift.

## Fokus vid granskning

1. **Två observationer av samma händelse där den ena saknar tid eller plats** — ingen motsägelse av det slaget; observationer utan tid syns i listan men inte på tidslinjen. Test i uppgift 1.
2. **En rättning görs två gånger** — originalvärdena sparas bara första gången, så det ursprungliga LLM-värdet går inte förlorat. Test i uppgift 2.
3. **Återställning från en kopia där en observation inte längre finns** (sidan har extraherats om) — hoppas över och räknas, inget undantag, ingen ny nod skapas. Test i uppgift 3.
4. **Migrationen som tar bort karttabellerna körs mot en databas där de inte är tomma** — avbryter med ett begripligt fel och tar inte bort något. Test i uppgift 5.
5. **Signalementsmotsägelse via en `KAN_VARA` som granskats som `avvisad`** — räknas inte. Test i uppgift 1.

---

### Task 1: Läsmodul och rena funktioner för tidslinje, motsägelser och spridning

**Filer:**
- Skapa: `src/ontologi/queries.py`
- Test: `tests/test_ontologi_queries.py`

**Gränssnitt:**
- Konsumerar: noderna och kanterna som `src/ontologi/load_graph.py` skriver (läs dess docstring), `OntologiConfig`.
- Producerar:
  - `fetch_observations(session, *, handelse_id: str | None = None, stem: str | None = None, nyckelperson_id: str | None = None, bara_granskade: bool = False, med_inaktuella: bool = False) -> list[dict]` — en rad per observation: `id, status, granskad_at, tid_fran, tid_till, tid_text, osakerhet, utdrag, plats_ra, plats {id, namn, lat, lon} | None, handelse {id, namn, ordning} | None, vittne {typ: "vittne"|"maskad"|"okänd", namn, kategori, roll}, stem, sida, nr, titel, observerade [{id, beskrivning, signalement [{id, typ, varde_text, min, max, enhet}], kan_vara [{id, namn, status}]}], samma_uppgift [observations-id]`. `avvisad` och `inaktuell` utelämnas om inte `med_inaktuella`; `bara_granskade` begränsar till `godkänd`/`rättad`. För en maskad uppgift är `vittne.namn` alltid `None`.
  - `timeline(rows: list[dict]) -> list[dict]` — rader med `tid_fran`, sorterade på (`tid_fran`, `handelse.ordning`, `id`); rader utan tid utelämnas.
  - `find_contradictions(rows: list[dict], *, tolerans_min: int = 2, avstand_m: float = 150.0) -> list[dict]` — `{slag: "tid"|"plats"|"signalement", a: id, b: id, skal: str}` med `a < b`, en post per par och slag. Regler ur specen: **tid** = samma `handelse.id`, båda har fönster, fönstren överlappar inte ens med `tolerans_min` minuter; **plats** = samma händelse, båda har `plats.lat/lon`, haversine-avstånd > `avstand_m`; **signalement** = två observerade personer i olika observationer med `KAN_VARA` till samma nyckelperson (status ≠ `avvisad`), samma `typ` ∈ {`längd`, `ålder`}, båda `min`/`max` satta och intervallen överlappar inte. Par vars observationer är kopplade med `SAMMA_UPPGIFT` och observationer i samma dokument och sida paras aldrig. `skal` är en kort svensk mening med värdena (`"23:21–23:21 mot 23:25–23:26"`).
  - `spridning(rows: list[dict], nyckelperson_id: str) -> dict[str, list[dict]]` — per kategorisk typ (`kroppsbyggnad`, `hår`, `klädsel`, `färg`, `övrigt`): `[{varde_text, observation_id}]`.
  - `HAVERSINE_R = 6_371_000`.

- [ ] **Steg 1: Skriv de fallerande testerna** — rena tester med handbyggda rader plus Neo4j-tester:

```python
def _rad(id, *, h="skotten", f=None, t=None, lat=None, lon=None, stem="A", sida=1, obs=(), su=()):
    ...  # bygger en rad i fetch_observations-formen

def test_timeline_sorts_and_drops_rows_without_time(): ...
def test_time_contradiction_respects_tolerance():
    rows = [_rad("1", f="23:20", t="23:21"), _rad("2", f="23:24", t="23:25", stem="B")]
    assert [c["slag"] for c in find_contradictions(rows)] == ["tid"]
    assert find_contradictions(rows, tolerans_min=3) == []
def test_missing_time_or_place_gives_no_contradiction(): ...
def test_place_contradiction_over_150_m(): ...            # Sveavägen/Tunnelgatan ~170 m isär → plats; samma koordinat → inget
def test_samma_uppgift_and_same_page_are_never_paired(): ...
def test_height_contradiction_needs_shared_key_person_and_ignores_rejected_link(): ...
    # längd 175–180 mot 185–190, båda KAN_VARA garningsmannen ogranskad → signalement;
    # samma men ena KAN_VARA status 'avvisad' → inget
def test_spridning_groups_categorical_values(): ...

@pytest.mark.neo4j
def test_fetch_observations_shapes_rows_and_hides_masked_names(neo4j_session): ...
    # sätt upp dokumentlager + en extraktion via ontologi.load_graph.load_ontology (en namngiven, en maskad)
    # → två rader; maskad rad har vittne.typ "maskad" och namn None; plats/handelse/nr/titel ifyllda
@pytest.mark.neo4j
def test_filters_status_event_and_stem(neo4j_session): ...
```

- [ ] **Steg 2: Kör och se dem falla** — `.venv/bin/pytest tests/test_ontologi_queries.py -v` → FAIL (`ModuleNotFoundError`).
- [ ] **Steg 3: Implementera** enligt gränssnittet; en Cypher-fråga med `OPTIONAL MATCH` och `collect` per observation, resten i Python.
- [ ] **Steg 4: Kör testerna** (Neo4j-testen mot testcontainern) → PASS; `scripts/test.py --static` utan fel.

---

### Task 2: Granskningsbeslut i Neo4j

**Filer:**
- Skapa: `src/ontologi/review.py`
- Test: `tests/test_ontologi_review.py`

**Gränssnitt:**
- Konsumerar: noderna från `load_graph`; `OntologiConfig` (händelser, platser).
- Producerar:
  - `GRANSKNINGSSTATUS = ("godkänd", "avvisad", "rättad")`.
  - `set_status(session, observation_id: str, status: str, *, tillat_inaktuell: bool = False) -> None` — bara `godkänd`/`avvisad`; `ValueError` för annat (även `ogranskad`, `inaktuell`, `rättad`); `ValueError` om observationen saknas, och om den är `inaktuell` utom när `tillat_inaktuell` och status är `avvisad` (listan "Källtexten har ändrats"). Sätter `granskad_at` (ISO UTC).
  - `correct_observation(session, observation_id: str, *, tid_fran: str | None, tid_till: str | None, handelse_id: str | None, kartplats_id: str | None) -> None` — validerar `HH:MM` och ordning, att händelse och kartplats finns; sparar första gången originalen som `original_tid_fran`, `original_tid_till`, `original_handelse_id`, `original_kartplats_id`; byter `AVSER`/`PLATS`-kanterna; status `rättad`, `granskad_at`.
  - `set_link_status(session, kind: Literal["KAN_VARA", "SAMMA_PERSON"], from_id: str, to_id: str, status: Literal["godkänd", "avvisad"]) -> None` — `SAMMA_PERSON` bara mellan två `Vittne` (en `MaskadUppgift` ger `ValueError`).
  - `add_kan_vara(session, observerad_person_id: str, nyckelperson_id: str) -> None` — godkänner en befintlig `KAN_VARA` eller skapar en med `status: 'godkänd'`, `granskad_at` och `kalla: 'granskning'`. Sätt `kalla` bara när kanten skapas manuellt, så att säkerhetskopian kan återskapa den.
  - `place_unknown_location(session, observation_id: str, *, namn: str, lat: float, lon: float) -> str` — skapar (`MERGE` på slug-id) en `Kartplats {id, namn, lat, lon, kalla: 'granskning'}`, kopplar `PLATS` från observationen och returnerar platsens id; lat/lon valideras (−90..90, −180..180).

- [ ] **Steg 1: Skriv de fallerande testerna** (Neo4j, uppsättning som i uppgift 1):

```python
@pytest.mark.neo4j
def test_approve_and_reject_set_status_and_time(neo4j_session): ...
@pytest.mark.neo4j
def test_status_never_goes_back_to_unreviewed(neo4j_session):
    with pytest.raises(ValueError): set_status(neo4j_session, oid, "ogranskad")
@pytest.mark.neo4j
def test_stale_observation_cannot_be_reviewed(neo4j_session): ...   # utom avvisad med tillat_inaktuell=True
@pytest.mark.neo4j
def test_correction_keeps_first_original(neo4j_session): ...
    # rätta tid två gånger → original_tid_fran är LLM-värdet, status 'rättad', AVSER pekar på ny händelse
@pytest.mark.neo4j
def test_same_person_never_for_masked(neo4j_session): ...
@pytest.mark.neo4j
def test_unknown_place_gets_coordinates(neo4j_session): ...
```

- [ ] **Steg 2: Kör och se dem falla.**
- [ ] **Steg 3: Implementera.**
- [ ] **Steg 4: Kör testerna** (testcontainer) → PASS; `scripts/test.py --static` utan fel.

---

### Task 3: Säkerhetskopia av granskningen (`neo4j-backup` / `neo4j-restore`)

**Filer:**
- Skapa: `src/ontologi/backup.py`, `scripts/neo4j_backup.py`, `neo4j_backup.sh`, `scripts/neo4j_restore.py`, `neo4j_restore.sh`
- Ändra: `src/operations/registry.py`, `src/operations/adapters.py`, `src/admin_ui.py`
- Test: `tests/test_ontologi_backup.py`
- Dokumentation: `docs/teknisk-referens.md`, `AGENTS.md` (Commands), `docs/kom-igang.md` (en rad)

**Gränssnitt:**
- Konsumerar: noderna och egenskaperna från uppgift 2.
- Producerar:
  - `export_review(session) -> dict` — `{"version": 1, "exporterad": ISO, "observationer": [{id, status, granskad_at, tid_fran, tid_till, original_* om satta, handelse_id, kartplats_id}], "kan_vara": [{from_id, to_id, status, granskad_at, kalla}], "samma_person": [...], "kartplatser": [{id, namn, lat, lon}]}` — bara det som granskats (status ≠ `ogranskad`/`inaktuell`, kanter med status ≠ `ogranskad`, kartplatser med `kalla='granskning'`). Båda aktuella tidsfälten ska finnas i varje exporterad observation. Ett rensat tidsvärde exporteras som `null`.
  - `restore_review(session, data: dict) -> dict[str, int]` — återställer aktuella tider, originalvärden, status och kopplingar per id. `null` i tidsfältet rensar värdet i grafen. Återställ kartplatser före observationskopplingar. Återskapa en saknad `KAN_VARA` med `MERGE` när kopian anger `kalla='granskning'` och båda ändpunkterna finns med rätt typ (`ObserveradPerson` och `Nyckelperson`). Återställ kantens källa, status och granskningstid. Räkna saknade observationer, saknade ändpunkter och övriga saknade kanter i `saknas`. Returnera antal per slag.
  - `run_neo4j_backup(*, uri, user, out_dir: Path, context=None) -> int` — skriver `out_dir/granskning-<YYYYMMDD-HHMMSS>.json` och loggar sökväg och antal.
  - `run_neo4j_restore(*, uri, user, file: Path, context=None) -> int`.
  - Registret: `neo4j-backup` (label "Säkerhetskopiera granskning", group "Extraktion och graf", parametrar `uri`, `user`, `out_dir` (`--out-dir`, path, `ROOT/"generated"/"neo4j-backup"`)), `neo4j-restore` (label "Återställ granskning", parametrar `uri`, `user`, `file` (`--file`, path, `""`, "Kopia att återställa") med filväljare i `FILE_PICKERS` mot `generated/neo4j-backup` och mönstret `granskning-*.json`, `confirmation="Granskningsbesluten i kopian skrivs över de nuvarande."`). Båda `mutating=True`.

- [ ] **Steg 1: Skriv de fallerande testerna.** Granska, exportera, töm testgrafen, läs in samma extraktion och återställ. Kontrollera aktuella tider (även ett rensat tidsfält), original, status och kanter. Lägg till en manuell `KAN_VARA` som saknas i råsvaret och kontrollera att den återskapas med samma status och granskningstid. Kör återställningen igen och kontrollera att kanten finns exakt en gång. Testa att en saknad observation, en manuell kant med saknad ändpunkt och en saknad föreslagen kant räknas i `saknas`. Testa filnamnsmönstret. Befintliga tester bevakar registret, skripten och hjälptexterna.
- [ ] **Steg 2: Kör och se dem falla.**
- [ ] **Steg 3: Implementera och dokumentera.**
- [ ] **Steg 4: Kör testerna** → PASS; `scripts/test.py --static` utan fel.

---

### Task 4: Sidan Mordnatten

**Filer:**
- Skapa: `src/pages/7_Mordnatten.py`, `src/ontologi/view.py` (rena hjälpare för sidan)
- Ta bort: `src/pages/7_Karta.py` (i uppgift 5, efter att den nya sidan finns)
- Test: `tests/test_ontologi_view.py`, `tests/test_mordnatten_page.py` (AppTest med fejkad datakälla)
- Dokumentation: `README.md` (avsnittet Karta ersätts av Mordnatten), `docs/teknisk-referens.md`, `AGENTS.md` (kort designbeslut)

**Gränssnitt:**
- Konsumerar: `fetch_observations`, `timeline`, `find_contradictions`, `spridning` (uppgift 1); granskningsfunktionerna (uppgift 2); `karta.build_timestamped_geojson` (befintlig — anpassas i `view.py`, se nedan); `casebook_ui.render_page_header`, `casebook_ui.render_pdf_opener`.
- Producerar (`view.py`, rena):
  - `timeline_frame(rows) -> list[dict]` — en post per observation med tidslinjen: `handelse`, `start`/`slut` (datetime på basdatum 1986-02-28), `status`, `vittne_text` ("maskat vittne" för maskade), `id`.
  - `geojson_features(rows) -> dict` — mappar rader med koordinater till formen `karta.build_timestamped_geojson` tar (person = händelsens namn, tid = `tid_fran`, källa = nr och sida).
  - `contradiction_cards(contradictions, rows_by_id) -> list[dict]` — en post per motsägelse med båda observationernas utdrag, källa (`stem`, `sida`, `nr`) och status.
- Sidan (`7_Mordnatten.py`):
  - Sidhuvud `render_page_header("Mordnatten", "Observationer 23.00–23.40 med källa och granskningsstatus")`.
  - Filter i sidofältet: **bara granskade** (kryssruta), händelse (flerval), vittne (namngivna, grupperade på godkända `SAMMA_PERSON` och lika namn), visa inaktuella (kryssruta, av som standard).
  - Tidslinje (Altair, x = klockslag 23:00–23:40, y = händelse i ordning, fylld punkt för `godkänd`/`rättad`, ihålig för `ogranskad`); klick på en punkt väljer observationen.
  - Karta (folium + `TimestampedGeoJson` via `geojson_features`) bredvid listan med motsägelser (`contradiction_cards`) och spridning per nyckelperson.
  - Vald observation: utdrag, vittne, plats, händelse, signalement, PDF-knapp till sidan, och knapparna **Godkänn**, **Avvisa**, **Rätta** (formulär för tid, händelse, plats), **Ange koordinater** när platsen saknar koordinater, samt godkänn/avvisa för dess `KAN_VARA`-förslag. Efter ett beslut: `st.toast` och `st.rerun()`.
  - En lista "Källtexten har ändrats" med `inaktuell`-observationer och knappen **Avvisa** för den gamla (anropar `set_status(..., "avvisad", tillat_inaktuell=True)`; bara listan gör det).
  - Neo4j nere → `st.error("Kunskapsgrafen svarar inte — starta den i Admin → Extraktion och graf.")` och `return`.

- [ ] **Steg 1: Skriv de fallerande testerna** — rena tester för `view.py` (maskade visas aldrig med namn, rader utan koordinater utelämnas ur GeoJSON, korten bär källa) och en AppTest som laddar sidan med en fejkad `fetch_observations` (monkeypatch) och kontrollerar att tidslinje, motsägelselista och felmeddelandet när Neo4j är nere ritas.
- [ ] **Steg 2: Kör och se dem falla.**
- [ ] **Steg 3: Implementera.**
- [ ] **Steg 4: Kör testerna** → PASS; `scripts/test.py --static` utan fel.
- [ ] **Steg 5: Prova sidan (efter användarens klartecken)** — `./web.sh`, öppna Mordnatten mot den riktiga grafen och kontrollera att pilotens observationer syns, att ett beslut sparas och att bara granskade-filtret fungerar.

---

### Task 5: Ta bort den gamla kartmodellen

**Filer:**
- Ta bort: `src/pages/7_Karta.py`, `src/extract_map_observations.py`, `scripts/extract_map_observations.py`, `extract_map_observations.sh`, `tests/test_extract_map_observations.py`, `data/karta/rorelser.json`
- Ändra: `src/db/_schema.py` (migration 17), `src/db/karta.py` och `src/db/__init__.py` (ta bort observations- och kandidatfunktioner), `src/karta.py` (behåll bara det `ontologi/view.py` använder), `tests/test_karta.py`, `tests/test_db.py`, `src/operations/registry.py`, `src/operations/adapters.py`, `src/admin_ui.py`, `src/llm_correct.py:315` (kommentaren)
- Behåll: `src/map_extract.py` (platsmatchningen används av `ontologi.extraction`), `data/karta/platser.json`, tabellen `map_places` och dess funktioner om något fortfarande använder dem — annars tas funktionerna bort men tabellen lämnas (10 rader seedkopia; tas bort i ett senare steg).
- Dokumentation: `README.md`, `docs/teknisk-referens.md`, `AGENTS.md` (stycket om kartmodulen och kartobservations-extraktionen skrivs om till Mordnatten)

**Gränssnitt:**
- Producerar: migration 17 som tar bort `map_observations`, `map_observation_candidates`, `map_observation_extractions` — **bara om alla tre är tomma**; annars `RuntimeError("Karttabellerna innehåller data (…) — exportera eller töm dem innan uppgraderingen.")` och ingen ändring (migrationen körs i samma transaktion som versionsbytet, så inget sparas).

- [ ] **Steg 1: Skriv de fallerande testerna** — färsk databas saknar de tre tabellerna; migration från 16 med tomma tabeller tar bort dem; migration från 16 med en rad i `map_observations` höjer `RuntimeError` och lämnar `schema_version` på 16. `tests/test_scripts.py` ska fortfarande vara grönt efter borttagningen (registret, scripts och genvägar är samma mängd).
- [ ] **Steg 2: Kör och se dem falla.**
- [ ] **Steg 3: Implementera borttagningen.** Kör `grep -rn "map_observation\|extract_map_observations\|7_Karta" src tests scripts docs README.md AGENTS.md` — förväntat: inga träffar utom migrationen och historiska planer under `docs/superpowers/`.
- [ ] **Steg 4: Kör testerna** → PASS; `scripts/test.py --static` utan fel.

---

### Task 6: Ontologins nodtyper i Graf

**Filer:**
- Ändra: `src/graph/viz.py`, `src/pages/3_Graf.py`
- Test: `tests/test_viz.py`

**Gränssnitt:**
- Konsumerar: `fetch_document_ego`/`assemble_document_graph` (befintliga).
- Producerar: `NODE_COLORS`/`NODE_ICONS` för `Observation` (ikon `visibility`) och `Händelse` (ikon `event`); `search_documents` hittar också händelser på namn (`label: "Händelse"`, `norm: id`); `fetch_document_ego` ger raden `{kind: "observation", id, namn: "<tid> <händelse> (<status>)"}` för observationer med `KÄLLA` till dokumentets sidor; `fetch_event_ego(session, handelse_id, limit=60) -> list[dict]` ger händelsens observationer med sina dokument; `assemble_document_graph` får kantetiketterna `observation` (dokument→observation) och `avser` (observation→händelse). Dubbelklick på en observation öppnar PDF:en på dess sida; på en händelse gör den till center.

- [ ] **Steg 1: Skriv de fallerande testerna** (rena för assemble, Neo4j för frågorna).
- [ ] **Steg 2: Kör och se dem falla.**
- [ ] **Steg 3: Implementera.**
- [ ] **Steg 4: Kör testerna** → PASS; `scripts/test.py --static` utan fel.
