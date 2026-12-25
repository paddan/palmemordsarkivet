"""Vyn Händelser på Mordnatten-sidan körs headless mot en kopia av händelsefilen."""

from __future__ import annotations

import json
import logging
import shutil
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from ontologi.config import ROOT, load_config

PAGE = Path(__file__).resolve().parents[1] / "src/sidor/7_Mordnatten.py"
STEM = "12 — Förhör med Anna — 1986-03-01"
SIDA_1 = "Första sidan.\n"
SIDA_2 = "Vittnet såg en man\nvid Tunnelgatan klockan 23.21.\nSedan sprang han.\n"


@pytest.fixture
def tmp_root(tmp_path: Path) -> Path:
    (tmp_path / "data").mkdir()
    shutil.copytree(ROOT / "data" / "ontologi", tmp_path / "data" / "ontologi")
    (tmp_path / "data" / "karta").mkdir()
    shutil.copy(ROOT / "data" / "karta" / "platser.json", tmp_path / "data" / "karta")
    text_dir = tmp_path / "generated" / "text"
    text_dir.mkdir(parents=True)
    (text_dir / f"{STEM}.txt").write_text(f"{SIDA_1}\f{SIDA_2}\f", encoding="utf-8")
    return tmp_path


def _fil(root: Path) -> Path:
    return root / "data" / "ontologi" / "ankarhandelser.json"


def _med_belagg(root: Path) -> None:
    """Ge första händelsen (ordning 1) ett belägg på sida 2."""
    data = json.loads(_fil(root).read_text("utf-8"))
    data["handelser"][0]["belagg"] = [
        {"stem": STEM, "sida": 2, "citat": "vid Tunnelgatan", "anteckning": "Tidig uppgift"}]
    _fil(root).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _bygg(monkeypatch, tmp_root: Path, *, graf: bool) -> SimpleNamespace:
    import web_log
    from graph import viz
    from ontologi import config, handelser_ui, load_graph

    verklig = config.load_config
    synkar: list = []
    sokningar: list = []
    saknade = {"n": 0}  # belägg utan sida i grafen, som sync_reference_nodes returnerar

    monkeypatch.setattr(web_log, "get_logger", lambda *_: logging.getLogger("test.mordnatten"))
    monkeypatch.setattr(config, "load_config", lambda root=tmp_root: verklig(root))
    monkeypatch.setattr(handelser_ui, "ROOT", tmp_root)
    monkeypatch.setattr(handelser_ui, "TEXT_DIR", tmp_root / "generated" / "text")

    def synka(session, cfg):
        synkar.append((session, cfg))
        return saknade["n"]

    monkeypatch.setattr(load_graph, "sync_reference_nodes", synka)

    def sok(fraga, top_k=10):
        sokningar.append(fraga)
        return [(STEM, 2), (STEM, 1)]

    monkeypatch.setattr(handelser_ui, "sok_belagg", sok)

    def connect(*_a):
        if not graf:
            raise AssertionError("grafen får inte öppnas utan lösenord")
        return SimpleNamespace(session=lambda: nullcontext("session"), close=lambda: None)

    monkeypatch.setattr(viz, "resolve_password", lambda: "test" if graf else None)
    monkeypatch.setattr(viz, "connect", connect)
    at = AppTest.from_file(str(PAGE), default_timeout=30)
    at.session_state["mordnatten_vy"] = "Händelser"  # sidan öppnar annars i tidslinjen
    return SimpleNamespace(at=at,
                           synkar=synkar, sokningar=sokningar, saknade=saknade)


@pytest.fixture
def app(monkeypatch, tmp_root):
    return _bygg(monkeypatch, tmp_root, graf=True)


@pytest.fixture
def app_utan_graf(monkeypatch, tmp_root):
    return _bygg(monkeypatch, tmp_root, graf=False)


def widget(at, kind, label):
    return next(w for w in getattr(at, kind) if w.label == label)


def test_handelser_works_without_graph(app_utan_graf):
    at = app_utan_graf.at.run()
    assert not at.exception
    assert at.segmented_control(key="mordnatten_vy").value == "Händelser"
    assert not at.error  # ingen OFFLINE-text i Händelser-vyn
    assert widget(at, "selectbox", "Händelse").value == "palmes-lamnar-hemmet"


def test_other_views_still_report_offline_graph(app_utan_graf):
    at = app_utan_graf.at.run()
    at.segmented_control(key="mordnatten_vy").set_value("Tidslinje och karta").run()
    assert any("Admin → Databas" in e.value for e in at.error)
    assert any("Händelser" in e.value for e in at.error)  # vyn som fungerar ändå
    at.segmented_control(key="mordnatten_vy").set_value("Händelser").run()
    assert not at.error


def test_obelagd_event_is_flagged(app, tmp_root):
    _med_belagg(tmp_root)
    at = app.at.run()
    etiketter = widget(at, "selectbox", "Händelse").options
    assert etiketter[0] == "Palmes lämnar hemmet · 20:30–20:40 · 1 belägg"
    assert etiketter[1] == "Ankomst till Grand · 20:45–20:55 · obelagd"
    varning = " ".join(w.value for w in at.warning)
    assert "Ankomst till Grand" in varning and "Palmes lämnar hemmet" not in varning


def test_correcting_event_time_writes_file(app, tmp_root):
    at = app.at.run()
    widget(at, "text_input", "Tid från (HH:MM)").set_value("20:40")
    widget(at, "text_input", "Tid till (HH:MM)").set_value("20:50")
    widget(at, "button", "Spara händelsen").click().run()
    assert not at.exception and not at.error
    h = load_config(tmp_root).handelser[0]
    assert (h.tid_fran, h.tid_till) == ("20:40", "20:50")
    assert any("Händelsen sparad." in t.value for t in at.toast)
    assert len(app.synkar) == 1 and app.synkar[0][0] == "session"
    assert app.synkar[0][1].handelser[0].tid_fran == "20:40"
    assert not any("grafen kunde inte" in w.value for w in at.warning)


def test_invalid_time_is_reported_and_not_written(app, tmp_root):
    fore = _fil(tmp_root).read_bytes()
    at = app.at.run()
    widget(at, "text_input", "Tid från (HH:MM)").set_value("25:00")
    widget(at, "button", "Spara händelsen").click().run()
    assert any("HH:MM" in e.value for e in at.error)
    assert _fil(tmp_root).read_bytes() == fore


def test_conflict_is_reported_not_overwritten(app, tmp_root):
    at = app.at.run()
    data = json.loads(_fil(tmp_root).read_text("utf-8"))
    data["handelser"][1]["namn"] = "Handändrad"
    _fil(tmp_root).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    handandrad = _fil(tmp_root).read_bytes()
    widget(at, "text_input", "Tid från (HH:MM)").set_value("20:31")
    widget(at, "button", "Spara händelsen").click().run()
    assert any("har ändrats" in e.value for e in at.error)
    assert _fil(tmp_root).read_bytes() == handandrad
    assert not app.synkar


def test_adding_belagg_validates_citat(app, tmp_root):
    fore = _fil(tmp_root).read_bytes()
    at = app.at.run()
    widget(at, "text_input", "Stam").set_value(STEM)
    widget(at, "number_input", "Sida").set_value(2).run()
    # Hela sidan visas innan citatet skrivs in.
    assert any("Tunnelgatan" in m.value for m in at.markdown)
    widget(at, "text_area", "Citat (klistra in ordagrant ur sidan)").set_value("står inte här")
    widget(at, "button", "Lägg till").click().run()
    assert any("står inte på sidan" in e.value for e in at.error)
    assert _fil(tmp_root).read_bytes() == fore

    widget(at, "text_area", "Citat (klistra in ordagrant ur sidan)").set_value(
        "en man vid  tunnelgatan")
    widget(at, "text_input", "Anteckning").set_value("Ögonvittne")
    widget(at, "button", "Lägg till").click().run()
    assert not at.error
    b = load_config(tmp_root).handelser[0].belagg
    assert [(x.stem, x.sida, x.citat, x.anteckning) for x in b] == [
        (STEM, 2, "en man vid  tunnelgatan", "Ögonvittne")]
    assert any("Belägget sparat." in t.value for t in at.toast)


def test_search_offers_pages_as_radio(app, tmp_root):
    at = app.at.run()
    widget(at, "text_input", "Sökfråga").set_value("Tunnelgatan")
    widget(at, "button", "Sök").click().run()
    assert app.sokningar == ["Tunnelgatan"]
    traff = widget(at, "radio", "Träff")
    assert traff.options == [
        "Nr 12 · sida 2 · Förhör med Anna", "Nr 12 · sida 1 · Förhör med Anna"]
    traff.set_value((STEM, 2)).run()
    assert any("Sedan sprang han." in m.value for m in at.markdown)
    widget(at, "text_area", "Citat (klistra in ordagrant ur sidan)").set_value("Sedan sprang han")
    widget(at, "button", "Lägg till").click().run()
    assert load_config(tmp_root).handelser[0].belagg[0].sida == 2


def test_belagg_shows_source_text_inline(app, tmp_root):
    _med_belagg(tmp_root)
    at = app.at.run()
    html = [m.value for m in at.markdown if "<mark>" in m.value]
    assert len(html) == 1
    assert "<mark>vid Tunnelgatan</mark>" in html[0] and "Vittnet såg en man" in html[0]
    captions = " ".join(c.value for c in at.caption)
    assert "Nr 12 · Förhör med Anna · sida 2" in captions
    assert "Tidig uppgift" in captions


def test_remove_belagg(app, tmp_root):
    _med_belagg(tmp_root)
    at = app.at.run()
    widget(at, "button", "Ta bort belägg").click().run()
    assert not at.error
    assert load_config(tmp_root).handelser[0].belagg == ()


def test_save_works_without_graph(app_utan_graf, tmp_root):
    at = app_utan_graf.at.run()
    widget(at, "text_input", "Tid från (HH:MM)").set_value("20:35")
    widget(at, "button", "Spara händelsen").click().run()
    assert load_config(tmp_root).handelser[0].tid_fran == "20:35"
    assert any("grafen kunde inte uppdateras" in w.value for w in at.warning)


def test_remove_event_disabled_with_belagg(app, tmp_root):
    _med_belagg(tmp_root)
    at = app.at.run()
    knapp = widget(at, "button", "Ta bort händelse")
    assert knapp.disabled
    assert knapp.help == "Ta bort beläggen först."
    widget(at, "checkbox", "Jag vill ta bort Palmes lämnar hemmet").check().run()
    assert widget(at, "button", "Ta bort händelse").disabled


def test_remove_event_requires_confirmation(app, tmp_root):
    at = app.at.run()
    widget(at, "selectbox", "Händelse").set_value("ambulans").run()
    assert widget(at, "button", "Ta bort händelse").disabled
    widget(at, "checkbox", "Jag vill ta bort Ambulans").check().run()
    widget(at, "button", "Ta bort händelse").click().run()
    assert not at.error
    assert "ambulans" not in [h.id for h in load_config(tmp_root).handelser]
    assert widget(at, "selectbox", "Händelse").value in [
        h.id for h in load_config(tmp_root).handelser]


def test_add_event_gets_id_and_next_order(app, tmp_root):
    at = app.at.run()
    assert widget(at, "number_input", "Ordning").value == 12
    widget(at, "text_input", "Nytt namn").set_value("Taxichauffören ringer")
    widget(at, "text_input", "Ny tid från (HH:MM)").set_value("23:23")
    widget(at, "text_input", "Ny tid till (HH:MM)").set_value("23:24")
    widget(at, "text_area", "Ny beskrivning").set_value("Larm via taxiväxeln.")
    widget(at, "button", "Skapa händelse").click().run()
    assert not at.error
    ny = load_config(tmp_root).handelser[-1]
    assert (ny.id, ny.ordning, ny.belagg) == ("taxichaufforen-ringer", 12, ())
    assert any(c.value == "id: taxichaufforen-ringer" for c in at.caption)
    assert widget(at, "selectbox", "Händelse").value == "taxichaufforen-ringer"


def test_failed_correction_does_not_leak_into_other_event(app, tmp_root):
    # skotten och flykt-tunnelgatan har båda tid_fran 23:21.
    at = app.at.run()
    widget(at, "selectbox", "Händelse").set_value("skotten").run()
    widget(at, "text_input", "Tid från (HH:MM)").set_value("23:20")
    widget(at, "text_input", "Tid till (HH:MM)").set_value("23:19")  # fran > till → ogiltigt
    widget(at, "button", "Spara händelsen").click().run()
    assert at.error
    widget(at, "selectbox", "Händelse").set_value("flykt-tunnelgatan").run()
    assert widget(at, "text_input", "Tid från (HH:MM)").value == "23:21"


def test_racing_write_after_hash_gives_conflict_not_overwrite(monkeypatch, tmp_root):
    """En skrivning mellan hash och läsning ska ge en falsk konflikt, aldrig en missad."""
    app = _bygg(monkeypatch, tmp_root, graf=True)
    from ontologi import config

    las = config.load_config
    anrop = {"n": 0}

    def load_med_skrivning(root=tmp_root):
        anrop["n"] += 1
        if anrop["n"] == 1:  # första körningen: vyns läsning, efter att hashen tagits
            data = json.loads(_fil(tmp_root).read_text("utf-8"))
            data["handelser"][1]["namn"] = "Handändrad"
            _fil(tmp_root).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return las(root)

    monkeypatch.setattr(config, "load_config", load_med_skrivning)
    at = app.at.run()
    handandrad = _fil(tmp_root).read_bytes()
    widget(at, "text_input", "Tid från (HH:MM)").set_value("20:31")
    widget(at, "button", "Spara händelsen").click().run()
    assert any("har ändrats" in e.value for e in at.error)
    assert _fil(tmp_root).read_bytes() == handandrad


def test_add_belagg_fields_are_per_event(app, tmp_root):
    at = app.at.run()
    widget(at, "text_input", "Stam").set_value(STEM)
    widget(at, "number_input", "Sida").set_value(2).run()
    widget(at, "text_input", "Sökfråga").set_value("Tunnelgatan")
    widget(at, "button", "Sök").click().run()
    widget(at, "selectbox", "Händelse").set_value("ankomst-grand").run()
    assert widget(at, "text_input", "Stam").value == ""
    assert widget(at, "number_input", "Sida").value is None
    assert not [r for r in at.radio if r.label == "Träff"]
    assert not [w for w in at.button if w.label == "Lägg till"]


def test_markdown_in_names_and_titles_is_escaped(app, tmp_root):
    data = json.loads(_fil(tmp_root).read_text("utf-8"))
    data["handelser"][0]["namn"] = "Skott *1*"
    _fil(tmp_root).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    at = app.at.run()
    assert any("Skott \\*1\\*" in w.value for w in at.warning)
    assert [c for c in at.checkbox if c.label == "Jag vill ta bort Skott \\*1\\*"]
    widget(at, "text_input", "Stam").set_value("x*y*")
    widget(at, "number_input", "Sida").set_value(1).run()
    widget(at, "text_area", "Citat (klistra in ordagrant ur sidan)").set_value("något")
    widget(at, "button", "Lägg till").click().run()
    assert any("x\\*y\\*" in e.value for e in at.error)


def test_search_hit_labels_are_escaped(app, monkeypatch):
    from ontologi import handelser_ui

    monkeypatch.setattr(handelser_ui, "sok_belagg", lambda *_a, **_k: [("7 — Förhör *A* — x", 1)])
    at = app.at.run()
    widget(at, "text_input", "Sökfråga").set_value("A")
    widget(at, "button", "Sök").click().run()
    assert widget(at, "radio", "Träff").options == ["Nr 7 · sida 1 · Förhör \\*A\\*"]


def test_external_change_is_shown_in_correction_form(app, tmp_root):
    at = app.at.run()
    data = json.loads(_fil(tmp_root).read_text("utf-8"))
    data["handelser"][0]["tid_fran"] = "20:33"
    _fil(tmp_root).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    at.run()
    assert widget(at, "text_input", "Tid från (HH:MM)").value == "20:33"


def test_invalid_input_stays_on_same_event_after_failed_save(app, tmp_root):
    at = app.at.run()
    widget(at, "text_input", "Tid från (HH:MM)").set_value("25:00")
    widget(at, "button", "Spara händelsen").click().run()
    assert at.error
    assert widget(at, "text_input", "Tid från (HH:MM)").value == "25:00"


def test_stale_belagg_is_flagged_in_label(app, tmp_root):
    data = json.loads(_fil(tmp_root).read_text("utf-8"))
    data["handelser"][0]["belagg"] = [
        {"stem": STEM, "sida": 2, "citat": "vid Tunnelgatan", "anteckning": None},
        {"stem": STEM, "sida": 2, "citat": "står inte längre här", "anteckning": None},
        {"stem": "Saknas", "sida": 1, "citat": "x", "anteckning": None}]
    _fil(tmp_root).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    at = app.at.run()
    etiketter = widget(at, "selectbox", "Händelse").options
    assert etiketter[0] == (
        "Palmes lämnar hemmet · 20:30–20:40 · 3 belägg · ⚠ 2 belägg stämmer inte")
    assert etiketter[1] == "Ankomst till Grand · 20:45–20:55 · obelagd"


def test_write_error_is_reported(app, tmp_root, monkeypatch):
    import errors_log
    from ontologi import handelser_ui

    loggade: list = []
    monkeypatch.setattr(errors_log, "log_error", lambda *a: loggade.append(a))

    def save(*_a, **_k):
        raise OSError("disken är full")

    monkeypatch.setattr(handelser_ui, "save_handelser", save)
    at = app.at.run()
    widget(at, "text_input", "Tid från (HH:MM)").set_value("20:31")
    widget(at, "button", "Spara händelsen").click().run()
    assert not at.exception
    assert any("Händelsefilen kunde inte skrivas: disken är full" in e.value for e in at.error)
    assert loggade == [("mordnatten", "ankarhandelser.json", "disken är full")]
    assert not app.synkar


def test_missing_graph_pages_are_reported_after_save(app, tmp_root):
    app.saknade["n"] = 2
    at = app.at.run()
    widget(at, "text_input", "Tid från (HH:MM)").set_value("20:31")
    widget(at, "button", "Spara händelsen").click().run()
    assert any("2 belägg pekar på sidor som saknas i grafen — kör load-documents." in w.value
               for w in at.warning)


def test_new_event_form_keeps_values_after_failed_save(app, tmp_root):
    fore = _fil(tmp_root).read_bytes()
    at = app.at.run()
    widget(at, "text_input", "Nytt namn").set_value("Taxichauffören ringer")
    widget(at, "text_input", "Ny tid från (HH:MM)").set_value("25:00")
    widget(at, "text_input", "Ny tid till (HH:MM)").set_value("23:24")
    widget(at, "text_area", "Ny beskrivning").set_value("Larm via taxiväxeln.")
    widget(at, "button", "Skapa händelse").click().run()
    assert any("HH:MM" in e.value for e in at.error)
    assert _fil(tmp_root).read_bytes() == fore
    assert widget(at, "text_input", "Nytt namn").value == "Taxichauffören ringer"
    assert widget(at, "text_input", "Ny tid från (HH:MM)").value == "25:00"
    widget(at, "text_input", "Ny tid från (HH:MM)").set_value("23:23")
    widget(at, "button", "Skapa händelse").click().run()
    assert not at.error
    assert widget(at, "text_input", "Nytt namn").value == ""
    assert widget(at, "text_input", "Ny tid från (HH:MM)").value == ""


# --- Förvarning: händelselistans fingeravtryck (del 2, uppgift 9) ---

@pytest.fixture(autouse=True)
def _state_db(monkeypatch, tmp_path):
    """Egen state.db per test; saknad tabell ger ingen varning."""
    monkeypatch.setenv("STATE_DB", str(tmp_path / "state.db"))


def _extraktioner(tmp_path: Path, tmp_root: Path, antal: int = 2) -> None:
    import db
    from ontologi import config

    fp = config.handelser_fingeravtryck(config.load_config(tmp_root))
    conn = db.connect(tmp_path / "state.db")
    try:
        db.init_schema(conn)
        for sida in range(1, antal + 1):
            db.upsert_ontology_extraction(conn, {
                "pdf_stem": STEM, "sida": sida, "text_hash": "h", "schemaversion": 1,
                "profile": "P", "model": "m", "raw": "{}", "parsed": {},
                "n_observationer": 0, "handelser_fp": fp})
        conn.commit()
    finally:
        conn.close()


def test_rename_warns_about_stale_pages(app, tmp_root, tmp_path):
    _extraktioner(tmp_path, tmp_root)
    fore = _fil(tmp_root).read_bytes()
    at = app.at.run()
    widget(at, "text_input", "Namn").set_value("Nytt namn")
    widget(at, "button", "Spara händelsen").click().run()
    assert any("Ändringen gör 2 extraherade sidor inaktuella" in w.value for w in at.warning)
    assert _fil(tmp_root).read_bytes() == fore
    widget(at, "button", "Spara händelsen").click().run()
    assert load_config(tmp_root).handelser[0].namn == "Nytt namn"


def test_time_change_does_not_warn(app, tmp_root, tmp_path):
    _extraktioner(tmp_path, tmp_root)
    at = app.at.run()
    widget(at, "text_input", "Tid från (HH:MM)").set_value("20:40")
    widget(at, "button", "Spara händelsen").click().run()
    assert not any("inaktuella" in w.value for w in at.warning)
    assert load_config(tmp_root).handelser[0].tid_fran == "20:40"


def test_no_database_gives_no_warning(app, tmp_root):
    at = app.at.run()
    widget(at, "text_input", "Namn").set_value("Nytt namn")
    widget(at, "button", "Spara händelsen").click().run()
    assert not any("inaktuella" in w.value for w in at.warning)
    assert load_config(tmp_root).handelser[0].namn == "Nytt namn"


def test_time_change_after_confirmed_rename_does_not_warn(app, tmp_root, tmp_path):
    # Raderna blev inaktuella vid namnbytet; en tidsändring därefter rör inget nytt.
    _extraktioner(tmp_path, tmp_root)
    at = app.at.run()
    widget(at, "text_input", "Namn").set_value("Nytt namn")
    widget(at, "button", "Spara händelsen").click().run()
    widget(at, "button", "Spara händelsen").click().run()
    assert load_config(tmp_root).handelser[0].namn == "Nytt namn"
    widget(at, "text_input", "Tid från (HH:MM)").set_value("20:40")
    widget(at, "button", "Spara händelsen").click().run()
    assert not any("inaktuella" in w.value for w in at.warning)
    assert load_config(tmp_root).handelser[0].tid_fran == "20:40"


def test_new_event_warns_about_stale_pages(app, tmp_root, tmp_path):
    _extraktioner(tmp_path, tmp_root)
    fore = _fil(tmp_root).read_bytes()
    at = app.at.run()
    widget(at, "text_input", "Nytt namn").set_value("Taxichauffören ringer")
    widget(at, "text_input", "Ny tid från (HH:MM)").set_value("23:23")
    widget(at, "text_input", "Ny tid till (HH:MM)").set_value("23:24")
    widget(at, "button", "Skapa händelse").click().run()
    assert any("Ändringen gör 2 extraherade sidor inaktuella" in w.value for w in at.warning)
    assert _fil(tmp_root).read_bytes() == fore


def test_other_change_warns_again(app, tmp_root, tmp_path):
    _extraktioner(tmp_path, tmp_root)
    fore = _fil(tmp_root).read_bytes()
    at = app.at.run()
    widget(at, "text_input", "Namn").set_value("Namn A")
    widget(at, "button", "Spara händelsen").click().run()
    assert any("inaktuella" in w.value for w in at.warning)
    widget(at, "text_input", "Namn").set_value("Namn B")
    widget(at, "button", "Spara händelsen").click().run()
    assert any("Ändringen gör 2 extraherade sidor inaktuella" in w.value for w in at.warning)
    assert _fil(tmp_root).read_bytes() == fore
    widget(at, "button", "Spara händelsen").click().run()
    assert load_config(tmp_root).handelser[0].namn == "Namn B"


def test_missing_event_file_shows_error_instead_of_crash(app_utan_graf, tmp_root):
    _fil(tmp_root).unlink()
    at = app_utan_graf.at.run()
    assert not at.exception
    assert any("Händelsefilen kunde inte läsas" in e.value for e in at.error)
