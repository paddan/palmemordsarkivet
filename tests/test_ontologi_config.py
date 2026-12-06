"""Ontologins konfiguration i data/ontologi/ och dess laddare."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from ontologi.config import ROOT, Belagg, load_config


def _kopiera(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "data", tmp_path / "data")
    return tmp_path


def _skriv(root: Path, fil: str, data: object) -> None:
    (root / "data" / "ontologi" / fil).write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8"
    )


def _las(root: Path, fil: str) -> dict:
    return json.loads((root / "data" / "ontologi" / fil).read_text(encoding="utf-8"))


def test_repo_config_loads():
    cfg = load_config()
    assert cfg.schemaversion == 2 and len(cfg.handelser) == 11
    assert cfg.urval.max_sidor == 100 and "EAE" in cfg.urval.serier
    assert {p.id for p in cfg.nyckelpersoner} == {
        "garningsmannen",
        "olof-palme",
        "lisbet-palme",
    }
    assert cfg.platser and "name" in cfg.platser[0]


def test_duplicate_event_id_is_rejected(tmp_path):
    root = _kopiera(tmp_path)
    d = _las(root, "ankarhandelser.json")
    d["handelser"].append(dict(d["handelser"][0]))
    _skriv(root, "ankarhandelser.json", d)
    with pytest.raises(ValueError, match="ankarhandelser.json"):
        load_config(root)


def test_bad_time_is_rejected(tmp_path):
    root = _kopiera(tmp_path)
    d = _las(root, "ankarhandelser.json")
    d["handelser"][0]["tid_fran"] = "23.21"
    _skriv(root, "ankarhandelser.json", d)
    with pytest.raises(ValueError, match="HH:MM"):
        load_config(root)


def test_reversed_window_is_rejected(tmp_path):
    root = _kopiera(tmp_path)
    d = _las(root, "ankarhandelser.json")
    d["handelser"][0]["tid_fran"] = "23:30"
    d["handelser"][0]["tid_till"] = "23:20"
    _skriv(root, "ankarhandelser.json", d)
    with pytest.raises(ValueError, match="ankarhandelser.json"):
        load_config(root)


def test_unknown_key_is_rejected(tmp_path):
    root = _kopiera(tmp_path)
    d = _las(root, "ankarhandelser.json")
    d["handelser"][0]["extra"] = 1
    _skriv(root, "ankarhandelser.json", d)
    with pytest.raises(ValueError, match="extra"):
        load_config(root)


def test_max_sidor_below_one_is_rejected(tmp_path):
    root = _kopiera(tmp_path)
    d = _las(root, "urval.json")
    d["max_sidor"] = 0
    _skriv(root, "urval.json", d)
    with pytest.raises(ValueError, match="urval.json"):
        load_config(root)


@pytest.mark.parametrize("varde", [0, -1, "1", 1.5, True])
def test_bad_schemaversion_is_rejected(tmp_path, varde):
    root = _kopiera(tmp_path)
    d = _las(root, "schema.json")
    d["schemaversion"] = varde
    _skriv(root, "schema.json", d)
    with pytest.raises(ValueError, match="schema.json"):
        load_config(root)


def _med_belagg(root: Path, belagg: list) -> None:
    d = _las(root, "ankarhandelser.json")
    for h in d["handelser"]:
        if h["id"] == "skotten":
            h["belagg"] = belagg
    _skriv(root, "ankarhandelser.json", d)


def test_belagg_are_parsed(tmp_path):
    root = _kopiera(tmp_path)
    _med_belagg(root, [{"stem": "S", "sida": 2, "citat": "skotten föll", "anteckning": None}])
    cfg = load_config(root)
    h = next(h for h in cfg.handelser if h.id == "skotten")
    assert h.belagg == (Belagg("S", 2, "skotten föll", None),)


def test_belagg_anteckning_is_optional(tmp_path):
    root = _kopiera(tmp_path)
    _med_belagg(root, [{"stem": "S", "sida": 2, "citat": "skotten föll"}])
    h = next(h for h in load_config(root).handelser if h.id == "skotten")
    assert h.belagg == (Belagg("S", 2, "skotten föll", None),)


@pytest.mark.parametrize(
    "rad",
    [
        {"stem": "S", "sida": 0, "citat": "x"},
        {"stem": "S", "sida": "2", "citat": "x"},
        {"stem": "S", "sida": True, "citat": "x"},
        {"stem": "S", "sida": 2, "citat": " "},
        {"stem": "S", "sida": 2, "citat": "x", "foo": 1},
        {"sida": 2, "citat": "x"},
        {"stem": "S", "sida": 2, "citat": "x", "anteckning": 5},
    ],
)
def test_belagg_validation_rejects_bad_rows(tmp_path, rad):
    root = _kopiera(tmp_path)
    _med_belagg(root, [rad])
    with pytest.raises(ValueError, match="ankarhandelser.json:"):
        load_config(root)


def test_belagg_must_be_present_and_a_list(tmp_path):
    root = _kopiera(tmp_path)
    d = _las(root, "ankarhandelser.json")
    del d["handelser"][0]["belagg"]
    _skriv(root, "ankarhandelser.json", d)
    with pytest.raises(ValueError, match="belagg"):
        load_config(root)
    d["handelser"][0]["belagg"] = "nej"
    _skriv(root, "ankarhandelser.json", d)
    with pytest.raises(ValueError, match="belagg"):
        load_config(root)


def test_utkast_key_is_rejected(tmp_path):
    root = _kopiera(tmp_path)
    d = _las(root, "ankarhandelser.json")
    d["utkast"] = True
    _skriv(root, "ankarhandelser.json", d)
    with pytest.raises(ValueError, match="okänd nyckel: utkast"):
        load_config(root)


def test_obelagda_lists_events_without_evidence(tmp_path):
    root = _kopiera(tmp_path)
    alla = tuple(h.id for h in load_config(root).handelser)
    assert load_config(root).obelagda == alla
    _med_belagg(root, [{"stem": "S", "sida": 2, "citat": "skotten föll"}])
    assert load_config(root).obelagda == tuple(i for i in alla if i != "skotten")


def test_load_config_accepts_belagg_without_checking_text(tmp_path):
    root = _kopiera(tmp_path)
    _med_belagg(root, [{"stem": "finns-inte", "sida": 99, "citat": "x"}])
    assert load_config(root).obelagda


def test_repo_events_have_belagg_key():
    raw = json.loads((ROOT / "data/ontologi/ankarhandelser.json").read_text("utf-8"))
    assert "utkast" not in raw and all("belagg" in h for h in raw["handelser"])


def test_repo_margins_loaded():
    assert load_config().tidsmarginaler == {
        "strax": (0, 10),
        "en stund": (5, 30),
        "obestämd": (0, 60),
    }


@pytest.mark.parametrize(
    "marginaler",
    [
        {"strax": [0, 10], "en stund": [5, 30]},
        {"strax": [0, 10], "en stund": [5, 30], "obestämd": [60, 0]},
        {"strax": [-1, 10], "en stund": [5, 30], "obestämd": [0, 60]},
        {"strax": [0, 241], "en stund": [5, 30], "obestämd": [0, 60]},
        {"strax": [0, 10], "en stund": [5, 30], "obestämd": [0, 60], "extra": [0, 1]},
        {"strax": [0, 10.5], "en stund": [5, 30], "obestämd": [0, 60]},
    ],
)
def test_margins_validation_rejects_bad_files(tmp_path, marginaler):
    root = _kopiera(tmp_path)
    _skriv(root, "tidsmarginaler.json", {"marginaler": marginaler})
    with pytest.raises(ValueError, match="tidsmarginaler.json"):
        load_config(root)


def test_fingerprint_ignores_times_and_belagg(tmp_path):
    import dataclasses

    from ontologi.config import handelser_fingeravtryck

    cfg = load_config()
    fp = handelser_fingeravtryck(cfg)
    assert len(fp) == 64
    forsta, *resten = cfg.handelser
    ny = dataclasses.replace(forsta, tid_fran="00:00", tid_till="23:59", belagg=())
    assert handelser_fingeravtryck(dataclasses.replace(cfg, handelser=(ny, *resten))) == fp
    omdopt = dataclasses.replace(forsta, namn=forsta.namn + " (nytt)")
    assert handelser_fingeravtryck(dataclasses.replace(cfg, handelser=(omdopt, *resten))) != fp
    ny_beskr = dataclasses.replace(forsta, beskrivning=forsta.beskrivning + " x")
    assert handelser_fingeravtryck(dataclasses.replace(cfg, handelser=(ny_beskr, *resten))) != fp
