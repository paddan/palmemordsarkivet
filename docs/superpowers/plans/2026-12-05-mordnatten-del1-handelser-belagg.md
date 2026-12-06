# Mordnatten del 1: händelser med belägg — implementationsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ankarhändelserna får egna källbelägg (dokument, sida, kontrollerat citat) som ägaren lägger till, rättar och tar bort i en ny vy **Händelser** på Mordnatten-sidan, med källtexten synlig på plats.

**Architecture:** `data/ontologi/ankarhandelser.json` förblir sanningen (ägarbeslut A). Ren logik i nya moduler i `src/ontologi/` (sidtext och citatmatchning, skrivning av händelsefilen, källutdrag). Grafen får `(Händelse)-[:BELÄGG]->(Sida)` som kopia via `sync_reference_nodes`. Vyn **Händelser** läggs först i en ny `st.segmented_control` på `7_Mordnatten.py` och fungerar utan Neo4j. De gamla vyerna ligger kvar tills del 3 ersätter dem.

**Tech Stack:** Python 3.11+, Streamlit (AppTest i tester), Neo4j-drivrutin, pytest.

**Spec:** `docs/superpowers/specs/2026-12-05-mordnatten-handelser-belagg-design.md` (avsnitten *Projekt 1*, *Källtextkomponent*, *Ordning* steg 1).

**Utanför den här planen:** ny extraktion, tidsmodell, fingeravtryck och varningen "gör N sidor inaktuella" (del 2); observations- och vittnesvyer, tidslinje över hela kvällen, borttagning av gamla vyer, beslut i state.db (del 3).

## Global Constraints

- Ingen `git commit`/`git push` (AGENTS.md): varje uppgift slutar med att testerna är gröna; ägaren kör `/cap`.
- Kod, kommentarer, docstrings, UI-texter och loggrader på svenska.
- Kodläsning och kodändringar via Gortex MCP enligt användarens instruktioner (`change(operation:"impact")` före, `change(operation:"detect")` efter).
- Streamlit-loggning via `web_log.get_logger("mordnatten")`; ingen `logging.getLogger(__name__)`.
- Text till `st.markdown` escapar `$`; arkivtext i HTML escapas med `html.escape` (ingen HTML-injektion ur arkivet).
- Citatkontrollen använder samma normalisering som observationernas utdrag: `ontologi.extraction.normalize_text` (gemener, hopvikta blanksteg).
- Sidtext = `generated/text/<stem>.txt` delad på `\f` utan tomt sista segment; sida `n` = index `n-1`.
- Ingen ny toppnivåmodul i `src/` (allt i paketet `ontologi`), så `pyproject.toml` ändras inte.
- Graf-id för sida: `"<stem>#<sida>"` (dokumentlagret).
- Testkommando: `.venv/bin/pytest <fil> -q`; slutkontroll `.venv/bin/python scripts/test.py --static`.

## Review Focus

1. **Citat med radbrytning/avstavning över radslut i sidtexten** — ett citat inklistrat ur en PDF-visare har mellanslag där sidtexten har `\n`; det ska matcha (test i Task 2: `test_find_citat_spans_line_breaks`).
2. **Arkivtext med `<`, `&`, `$` eller `**`** — ska visas ordagrant, inte tolkas som HTML/LaTeX/markdown (test i Task 4: `test_excerpt_html_escapes_archive_text`).
3. **Händelsefilen ändrad i en annan flik eller för hand mellan läsning och sparande** — sparandet ska vägras med "filen har ändrats — ladda om", inte skriva över (test i Task 3: `test_save_refuses_stale_hash`).
4. **Belägg vars sida skannats om och inte längre innehåller citatet, eller vars textfil saknas** — konfigurationen ska ändå laddas och belägget visas flaggat (test i Task 3: `test_check_belagg_reports_missing_text_without_raising`, Task 1: `test_load_config_accepts_belagg_without_checking_text`).
5. **Neo4j nere när ägaren sparar** — sparandet till filen ska lyckas och sidan visa en varning om att grafen inte uppdaterades (test i Task 5: `test_save_works_without_graph`).

---

### Task 1: Datamodell för belägg i konfigurationen

**Files:**
- Modify: `src/ontologi/config.py` (`Ankarhandelse`, `OntologiConfig`, `_handelser`, `_utkast`, `load_config`)
- Modify: `data/ontologi/ankarhandelser.json` (ta bort `"utkast"`, lägg `"belagg": []` på varje händelse)
- Modify: `src/ontologi/run.py:426-428` (varningen)
- Test: `tests/test_ontologi_config.py`, `tests/test_ontologi_run.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Belagg: stem: str; sida: int; citat: str; anteckning: str | None`
  - `Ankarhandelse` får fältet `belagg: tuple[Belagg, ...] = ()` (sist, med default, så befintliga konstruktorer fungerar).
  - `OntologiConfig.handelser_utkast` tas bort; ny egenskap `OntologiConfig.obelagda -> tuple[str, ...]` (id för händelser utan belägg, i ordning).
  - `config.ROOT` oförändrad; ny konstant `HANDELSER_FIL = "ankarhandelser.json"`.

- [ ] **Step 1: Skriv de fallerande testerna**

```python
def test_belagg_are_parsed(tmp_path):  # kopiera data/ontologi + data/karta till tmp_path med befintlig hjälpare i filen
    # händelse "skotten" med belagg [{"stem": "S", "sida": 2, "citat": "skotten föll", "anteckning": None}]
    cfg = load_config(root)
    h = next(h for h in cfg.handelser if h.id == "skotten")
    assert h.belagg == (Belagg("S", 2, "skotten föll", None),)

def test_belagg_validation_rejects_bad_rows(tmp_path):
    # sida 0, sida "2", tom citat, okänd nyckel "foo", saknad "stem" → var och en ValueError
    # med "ankarhandelser.json:" i meddelandet

def test_utkast_key_is_rejected(tmp_path):
    # {"utkast": true, "handelser": [...]} → ValueError "okänd nyckel: utkast"

def test_obelagda_lists_events_without_evidence(tmp_path):
    assert cfg.obelagda == ("palmes-lamnar-hemmet", ...)  # alla utom de med belägg, i filordning

def test_load_config_accepts_belagg_without_checking_text(tmp_path):
    # belägg mot en stam som saknar textfil → load_config lyckas (ingen sidkontroll vid laddning)

def test_repo_events_have_belagg_key():
    raw = json.loads((ROOT / "data/ontologi/ankarhandelser.json").read_text("utf-8"))
    assert "utkast" not in raw and all("belagg" in h for h in raw["handelser"])
```

I `tests/test_ontologi_run.py`: ersätt `test_draft_events_warn` med `test_unevidenced_events_warn` — en konfiguration med två obelagda händelser ger exakt en `warning`-rad som innehåller `"2 händelser saknar belägg"` och det första id:t; en konfiguration där alla har belägg ger ingen sådan rad. Ta bort `test_draft_flag_is_exposed`.

- [ ] **Step 2: Kör och se dem fallera**

Run: `.venv/bin/pytest tests/test_ontologi_config.py tests/test_ontologi_run.py -q`
Expected: FAIL (`Belagg` saknas, `obelagda` saknas, `utkast` godtas).

- [ ] **Step 3: Implementera**

`_handelser`: `_objekt(fil, rot, {"handelser"})` (ingen valfri `utkast`); varje rad kräver `belagg` (lista, får vara tom). Varje belägg: `_objekt(fil, b, {"stem", "sida", "citat"}, {"anteckning"})`, `stem`/`citat` via `_strang`, `sida` heltal ≥ 1 och inte bool, `anteckning` `str | None`. Ta bort `_utkast`. Uppdatera `ankarhandelser.json` (behåll tiderna oförändrade — ägaren rättar dem i sidan). I `run.py` ersätt utkastvarningen med: `"{n} händelser saknar belägg ({första id:n}) — lägg till belägg på sidan Mordnatten → Händelser."` på nivån `warning`.

- [ ] **Step 4: Kör och se dem passera**

Run: `.venv/bin/pytest tests/test_ontologi_config.py tests/test_ontologi_run.py tests/test_mordnatten_page.py -q`
Expected: PASS

---

### Task 2: Sidtext och citatmatchning

**Files:**
- Create: `src/ontologi/sidtext.py`
- Modify: `src/ontologi/run.py` (`_split_pages` ersätts av import av `split_pages`)
- Test: `tests/test_ontologi_sidtext.py`

**Interfaces:**
- Produces:
  - `TEXT_DIR = ROOT / "generated" / "text"`
  - `split_pages(text: str) -> list[str]` (samma beteende som nuvarande `run._split_pages`)
  - `page_text(stem: str, sida: int, text_dir: Path = TEXT_DIR) -> str | None` — `None` om filen saknas eller sidan ligger utanför; stam med `/`, `\` eller `..` ger `None`.
  - `find_citat(page: str, citat: str) -> tuple[int, int] | None` — start/slut som index i den **råa** sidtexten.

- [ ] **Step 1: Skriv de fallerande testerna**

```python
def test_find_citat_is_case_and_whitespace_insensitive():
    page = "Han sade att\n  Paret LÄMNADE   bostaden vid kvart i nio."
    s, e = find_citat(page, "paret lämnade bostaden")
    assert page[s:e] == "Paret LÄMNADE   bostaden"

def test_find_citat_spans_line_breaks():
    page = "gick ut genom\nporten och\nvidare"
    s, e = find_citat(page, "genom porten och")
    assert page[s:e] == "genom\nporten och"

def test_find_citat_missing_returns_none():
    assert find_citat("helt annan text", "paret lämnade") is None
    assert find_citat("text", "   ") is None

def test_page_text_reads_nth_page(tmp_path):
    (tmp_path / "S.txt").write_text("ett\fTVÅ\f", encoding="utf-8")
    assert page_text("S", 2, tmp_path) == "TVÅ"
    assert page_text("S", 3, tmp_path) is None
    assert page_text("saknas", 1, tmp_path) is None
    assert page_text("../S", 1, tmp_path) is None

def test_split_pages_drops_empty_tail():
    assert split_pages("a\fb\f") == ["a", "b"]
```

- [ ] **Step 2: Kör och se dem fallera**

Run: `.venv/bin/pytest tests/test_ontologi_sidtext.py -q`
Expected: FAIL (modulen saknas)

- [ ] **Step 3: Implementera i `src/ontologi/sidtext.py`**

`find_citat`: bygg den normaliserade sidan tecken för tecken med en lista som pekar varje normaliserat tecken tillbaka på sitt råindex (blankstegsföljder → ett mellanslag som pekar på följdens första tecken; inledande/avslutande blanksteg bort), sök `normalize_text(citat)` med `str.find`, och översätt träffens första och sista tecken till råindex (slut = sista tecknets råindex + 1). `.lower()` måste ge lika lång sträng per tecken — för tecken där `len(c.lower()) != 1` används `c` oförändrat i den normaliserade sidan. `run.py` importerar `split_pages` och `_split_pages` tas bort (anropare uppdateras).

- [ ] **Step 4: Kör och se dem passera**

Run: `.venv/bin/pytest tests/test_ontologi_sidtext.py tests/test_ontologi_run.py -q`
Expected: PASS

---

### Task 3: Skriva händelsefilen och kontrollera belägg

**Files:**
- Create: `src/ontologi/handelser_store.py`
- Test: `tests/test_ontologi_handelser_store.py`

**Interfaces:**
- Consumes: `Ankarhandelse`, `Belagg`, `HANDELSER_FIL`, `config._handelser` (Task 1); `page_text`, `find_citat` (Task 2).
- Produces:
  - `class HandelserKonflikt(Exception)` — meddelande `"Händelsefilen har ändrats sedan den lästes — ladda om sidan."`
  - `file_hash(root: Path = ROOT) -> str` — sha256-hex av filens bytes.
  - `save_handelser(handelser: Sequence[Ankarhandelse], *, expected_hash: str, root: Path = ROOT) -> str` — validerar via `_handelser`, skriver atomärt, returnerar ny hash; höjer `HandelserKonflikt` om `file_hash(root) != expected_hash`, `ValueError` vid ogiltigt innehåll (filen orörd).
  - `new_event_id(namn: str, befintliga: Iterable[str]) -> str` — slug (gemener, å/ä→a, ö→o, icke-alfanumeriskt → `-`, trimmat), suffix `-2`, `-3` … vid krock; tomt namn → `ValueError`.
  - `remove_event(handelser: Sequence[Ankarhandelse], handelse_id: str) -> tuple[Ankarhandelse, ...]` — `ValueError("Händelsen har belägg — ta bort dem först.")` om belägg finns.
  - `BelaggStatus = Literal["ok", "saknas_pa_sidan", "sidan_saknas"]`
  - `check_belagg(b: Belagg, text_dir: Path = TEXT_DIR) -> BelaggStatus`
  - `make_belagg(stem: str, sida: int, citat: str, anteckning: str | None, text_dir: Path = TEXT_DIR) -> Belagg` — `ValueError` med svensk orsak om sidan saknas eller citatet inte står på sidan; citatet sparas med inmatarens text, trimmat.

- [ ] **Step 1: Skriv de fallerande testerna**

```python
def test_save_roundtrip_and_format(tmp_root):
    h = load_config(tmp_root).handelser
    ny = dataclasses.replace(h[0], tid_fran="20:40", tid_till="20:50")
    nyhash = save_handelser((ny, *h[1:]), expected_hash=file_hash(tmp_root), root=tmp_root)
    assert load_config(tmp_root).handelser[0].tid_fran == "20:40"
    text = (tmp_root / "data/ontologi/ankarhandelser.json").read_text("utf-8")
    assert "\\u00e4" not in text and "Palmes lämnar hemmet" in text  # ensure_ascii=False
    assert '"tid_fran": "20:40"' in text and text.endswith("\n")
    assert nyhash == file_hash(tmp_root)

def test_save_refuses_stale_hash(tmp_root):
    gammal = file_hash(tmp_root)
    # ändra filen för hand
    with pytest.raises(HandelserKonflikt):
        save_handelser(load_config(tmp_root).handelser, expected_hash=gammal, root=tmp_root)

def test_save_invalid_leaves_file_untouched(tmp_root):
    # tid_fran "25:00" → ValueError, filens bytes oförändrade, ingen tempfil kvar i katalogen

def test_new_event_id():
    assert new_event_id("Paret går ut ur porten", []) == "paret-gar-ut-ur-porten"
    assert new_event_id("Skotten", ["skotten"]) == "skotten-2"
    with pytest.raises(ValueError):
        new_event_id("  !! ", [])

def test_remove_event_refuses_with_belagg(): ...
def test_make_belagg_validates_against_page(tmp_path):  # textfil med sida 2, citat finns/finns inte/sida saknas
def test_check_belagg_reports_missing_text_without_raising(tmp_path):
    assert check_belagg(Belagg("S", 9, "x", None), tmp_path) == "sidan_saknas"
    # sida finns men citat borta → "saknas_pa_sidan"; citat finns → "ok"
```

`tmp_root` är en fixtur som kopierar `data/ontologi/` och `data/karta/platser.json` till `tmp_path`.

- [ ] **Step 2: Kör och se dem fallera**

Run: `.venv/bin/pytest tests/test_ontologi_handelser_store.py -q`
Expected: FAIL (modulen saknas)

- [ ] **Step 3: Implementera**

Serialisering: `{"handelser": [ {id, namn, ordning, tid_fran, tid_till, beskrivning, belagg: [{stem, sida, citat, anteckning}]} ]}` med `json.dumps(..., ensure_ascii=False, indent=2) + "\n"`, nycklarna i den ordningen. Validera genom att köra `config._handelser(HANDELSER_FIL, json.loads(text))` på den serialiserade texten före skrivning. Skriv till `NamedTemporaryFile(dir=samma katalog, delete=False)` + `os.replace`; ta bort tempfilen vid fel. Logga `get_logger("mordnatten")` på debugnivå: vilken händelse som ändrades och ny hash (första 12 tecknen).

- [ ] **Step 4: Kör och se dem passera**

Run: `.venv/bin/pytest tests/test_ontologi_handelser_store.py tests/test_ontologi_config.py -q`
Expected: PASS

---

### Task 4: Källutdrag och källtextkomponent

**Files:**
- Create: `src/ontologi/source_view.py`
- Test: `tests/test_ontologi_source_view.py`

**Interfaces:**
- Consumes: `page_text`, `find_citat`, `TEXT_DIR` (Task 2).
- Produces:
  - `@dataclass(frozen=True) class Utdrag: fore: str; traff: str; efter: str; hittad: bool` — om citatet inte hittas: `fore` = hela sidan, `traff`/`efter` tomma, `hittad=False`.
  - `excerpt(page: str, citat: str) -> Utdrag` — hela sidan delas i före/träff/efter (rutan scrollar, så inget klipps bort).
  - `excerpt_html(u: Utdrag) -> str` — `html.escape` på varje del, träffen i `<mark>`, `$` → `&#36;`, radbrytningar bevaras med `white-space: pre-wrap` på omslutande `<div class="palme-source">`.
  - `render_source(stem: str, sida: int, citat: str, *, rubrik: str, text_dir: Path = TEXT_DIR, hojd: int = 260) -> None` — Streamlit: rubrikrad (`rubrik` · sida · PDF-länk via `citations.pdf_anchor` om PDF:en finns lokalt, samma uppslag som `7_Mordnatten._source`), därefter `st.container(height=hojd)` med `excerpt_html`; när citatet inte hittas en `st.warning("Citatet hittas inte längre på sidan.")` före rutan; när sidan saknas `st.warning("Sidans text saknas.")` och citatet visas ensamt. Hela sidan visas i rutan (inget klipps); träffen markeras och en caption ovanför rutan säger `"Citatet på rad {n} av {m}"`. Med tomt `citat` visas hela sidan utan markering och utan caption.

- [ ] **Step 1: Skriv de fallerande testerna**

```python
def test_excerpt_splits_around_hit():
    u = excerpt("a\nParet lämnade bostaden\nb", "paret lämnade")
    assert (u.fore, u.traff, u.efter, u.hittad) == ("a\n", "Paret lämnade", " bostaden\nb", True)

def test_excerpt_not_found_keeps_whole_page():
    u = excerpt("hela sidan", "saknas")
    assert u.fore == "hela sidan" and not u.hittad

def test_excerpt_html_escapes_archive_text():
    html_ = excerpt_html(excerpt("<b>1 $ & 2 $</b> **fet** träff", "träff"))
    assert "<b>" not in html_ and "&lt;b&gt;" in html_
    assert "$" not in html_ and "&#36;" in html_
    assert "<mark>träff</mark>" in html_ and "**fet**" in html_
```

Ett AppTest-test för `render_source` hör till Task 5 (sidan).

- [ ] **Step 2: Kör och se dem fallera**

Run: `.venv/bin/pytest tests/test_ontologi_source_view.py -q`
Expected: FAIL

- [ ] **Step 3: Implementera** enligt Interfaces. Radnumret i captionen = antal `\n` i `fore` + 1.

- [ ] **Step 4: Kör och se dem passera**

Run: `.venv/bin/pytest tests/test_ontologi_source_view.py -q`
Expected: PASS

---

### Task 5: Vyn Händelser på Mordnatten-sidan

**Files:**
- Create: `src/ontologi/handelser_ui.py`
- Modify: `src/pages/7_Mordnatten.py` (`main`, `_render` och vyvalet)
- Test: `tests/test_mordnatten_handelser_ui.py` (AppTest, samma fixturmönster som `tests/test_mordnatten_page.py::page`), `tests/test_mordnatten_page.py` (befintliga tester väljer sin vy explicit)

**Interfaces:**
- Consumes: Task 1–4 samt `load_graph.sync_reference_nodes(session, cfg)` (befintlig; Task 6 lägger till `BELÄGG` och ett returvärde som vyn ignorerar, så Task 5 fungerar före och efter Task 6).
- Produces:
  - `render_handelser(cfg: OntologiConfig, *, root: Path, text_dir: Path, graf: Callable[[], ContextManager[Session | None]]) -> None` — `graf()` ger en Neo4j-session eller `None` när grafen inte nås.
  - `sok_belagg(fraga: str, top_k: int = 10) -> list[tuple[str, int]]` — tunt omslag kring `ontologi.run._default_search([fraga], top_k)`; testerna monkeypatchar det.
  - Sidans vyval: `st.segmented_control("Vy", ["Händelser", "Översikt", "Identiteter", "Granskningskö", "Stickprov"], key="mordnatten_vy", default="Händelser")` med spegling till `mordnatten_vy_sparad` (som `Utredning.py`), fallback `"Händelser"` vid avmarkering.

**Beteende (exakt):**
- Vyvalet ritas **före** Neo4j-anslutningen. `Händelser` renderas även när `viz.resolve_password()` saknas eller anslutningen felar; övriga vyer visar `OFFLINE` som i dag.
- Sidhuvudets meta ändras till `"Händelser med belägg och observationer kring mordnatten"`.
- Händelseväljare (`st.selectbox`, key `handelse_val`): etikett `"{namn} · {tid_fran}–{tid_till} · {n} belägg"` eller `"… · obelagd"`. Ovanför: `st.warning` som listar obelagda om några finns.
- **Rätta händelsen** (`st.form`, key `handelse_form`): namn, tid från, tid till (text `HH:MM`), beskrivning. Spara → `save_handelser(..., expected_hash=st.session_state["handelser_hash"])`; `handelser_hash` sätts när filen läses i körningen och uppdateras efter sparande. `HandelserKonflikt`/`ValueError` → `st.error(str(exc))`, inget skrivs.
- **Ny händelse** (expander `"Lägg till händelse"`, form): namn, tider, beskrivning, ordning (standard: högsta + 1); id via `new_event_id`; visas som caption `"id: …"` efter sparandet.
- **Ta bort händelse**: knapp, `disabled` när händelsen har belägg, med hjälptexten `"Ta bort beläggen först."`; kräver kryssrutan `"Jag vill ta bort {namn}"`.
- **Belägg**: för varje belägg `render_source(stem, sida, citat, rubrik=f"Nr {nr} · {titel}")` (nr/titel ur `dokumentmeta.parse_stem(stem)`), `anteckning` som caption, och knappen `Ta bort belägg`.
- **Lägg till belägg** (expander öppen när händelsen är obelagd): sökfält + `Sök` → `sok_belagg` → radioknappar `"Nr {nr} · sida {sida} · {titel}"`; eller fritt `stam` + `sida`. Vald sida visas med `render_source(stem, sida, citat="")` (hela sidan) direkt under, sedan `st.text_area("Citat (klistra in ordagrant ur sidan)")`, `anteckning`, knapp `Lägg till`. `make_belagg` → fel visas som `st.error`; lyckat → `save_handelser` och toast `"Belägget sparat."`.
- Efter varje lyckat sparande: `with graf() as s: sync_reference_nodes(s, load_config(root))` om `s` inte är `None`; annars eller vid fel `st.warning("Sparat i händelsefilen, men grafen kunde inte uppdateras — den uppdateras vid nästa inläsning.")` och en `warning`-loggrad med feltypen.
- Loggning (debug): vald händelse, sökfråga + antal träffar, varje sparande med händelse-id och åtgärd.

- [ ] **Step 1: Skriv de fallerande testerna** (AppTest; `load_config`, `sok_belagg`, `viz` och textkatalog monkeypatchade mot `tmp_root`)

```python
def test_handelser_is_default_view_and_works_without_graph(app_utan_graf):
    at = app_utan_graf.run()
    assert at.segmented_control(key="mordnatten_vy").value == "Händelser"
    assert not at.error  # ingen OFFLINE-text i Händelser-vyn

def test_obelagd_event_is_flagged(app): ...  # etikett slutar på "· obelagd", varning listar den

def test_correcting_event_time_writes_file(app, tmp_root):
    # fyll formuläret med 20:40/20:50, skicka → load_config(tmp_root) har nya tider, toast visas

def test_conflict_is_reported_not_overwritten(app, tmp_root):
    # ändra filen efter första run, skicka formuläret → st.error med "har ändrats", filen = handändringen

def test_adding_belagg_validates_citat(app, tmp_root):
    # citat som inte står på sidan → st.error, filen oförändrad; korrekt citat → belägget i filen

def test_belagg_shows_source_text_inline(app):
    # händelse med belägg → sidans text och <mark> finns i en markdown/html-utdata utan klick

def test_save_works_without_graph(app_utan_graf, tmp_root):
    # spara rättning → filen ändrad + varningen "grafen kunde inte uppdateras"

def test_remove_event_disabled_with_belagg(app): ...
```

- [ ] **Step 2: Kör och se dem fallera**

Run: `.venv/bin/pytest tests/test_mordnatten_handelser_ui.py -q`
Expected: FAIL

- [ ] **Step 3: Implementera** `handelser_ui.py` och vyvalet i `7_Mordnatten.py`. Befintliga vyer flyttas in under vyvalet oförändrade (deras nuvarande segmenterade kontroll ersätts av den nya). Uppdatera `tests/test_mordnatten_page.py` så att testerna väljer sin vy (t.ex. `"Översikt"`) innan de gör sina kontroller.

- [ ] **Step 4: Kör och se dem passera**

Run: `.venv/bin/pytest tests/test_mordnatten_handelser_ui.py tests/test_mordnatten_page.py -q`
Expected: PASS

---

### Task 6: `BELÄGG`-kanter i grafen

**Files:**
- Modify: `src/ontologi/load_graph.py` (`sync_reference_nodes`, ny Cypher-konstant, modulens docstring)
- Test: `tests/test_ontologi_load_graph.py`

**Interfaces:**
- Consumes: `Ankarhandelse.belagg` (Task 1).
- Produces: `sync_reference_nodes(session, cfg) -> int` returnerar nu antalet belägg som **inte** fick en kant (sidan saknas i grafen); kanten `(h:Händelse)-[:BELÄGG {citat, anteckning}]->(s:Sida {id: "<stem>#<sida>"})`.

- [ ] **Step 1: Skriv de fallerande testerna**

```python
def test_sync_writes_belagg_rows(fake_session):  # befintlig fångande session i filen
    # cfg med ett belägg → en query med "BELÄGG" körs med rows=[{"handelse": "skotten", "sida_id": "S#2", "citat": "...", "anteckning": None}]

def test_sync_removes_belagg_no_longer_in_file(fake_session):
    # querien som tar bort kanter får listan över (handelse, sida_id, citat) som ska finnas kvar

@pytest.mark.neo4j
def test_belagg_edges_roundtrip(neo4j_session):
    # skapa Sida {id:"S#2"}; sync med ett belägg → 1 kant; sync utan belägg → 0 kanter;
    # belägg mot saknad sida → returvärde 1, ingen Sida skapas
```

- [ ] **Step 2: Kör och se dem fallera**

Run: `.venv/bin/pytest tests/test_ontologi_load_graph.py -q`
Expected: FAIL

- [ ] **Step 3: Implementera** i samma transaktion som händelserna: `UNWIND $rows AS row MATCH (h:Händelse {id: row.handelse}) MATCH (s:Sida {id: row.sida_id}) MERGE (h)-[r:BELÄGG {citat: row.citat}]->(s) SET r.anteckning = row.anteckning RETURN count(r)`; skillnaden mot antalet rader är returvärdet. Borttagning: `MATCH (h:Händelse)-[r:BELÄGG]->(s:Sida) WHERE NOT [h.id, s.id, r.citat] IN $behall DELETE r`. `load_ontology` loggar `warning` när returvärdet > 0: `"{n} belägg pekar på sidor som saknas i grafen — kör load-documents."`.

- [ ] **Step 4: Kör och se dem passera**

Run: `.venv/bin/pytest tests/test_ontologi_load_graph.py -q` (och med `NEO4J_TEST_URI` satt mot testcontainern på port 17687 för `-m neo4j`)
Expected: PASS

---

### Task 7: Dokumentation och slutkontroll

**Files:**
- Modify: `AGENTS.md` (avsnittet **Mordnattens ontologi**: ersätt meningen om `"utkast": true` / `handelser_utkast` med belägg, `obelagd`, att sidan skriver `ankarhandelser.json` med hashkontroll och att `BELÄGG`-kanter är en kopia; avsnittet **Mordnatten**: vyn Händelser och källtextkomponenten)
- Modify: `docs/teknisk-referens.md` (ontologins filer, grafmodellen med `BELÄGG`, Mordnatten-sidans vyer)

- [ ] **Step 1: Uppdatera dokumenten** enligt ovan.
- [ ] **Step 2: Slutkontroll**

Run: `.venv/bin/python scripts/test.py --static`
Expected: alla tester gröna, ruff och mypy utan fel.

- [ ] **Step 3: Manuell kontroll** — `./web.sh`, öppna Mordnatten → Händelser, rätta tiden för "Palmes lämnar hemmet", lägg till ett belägg via sökning och se citatet markerat i sidtexten utan klick. Stoppa Neo4j (`./neo4j.sh stop`) och kontrollera att vyn fortfarande fungerar och varnar vid sparande.
