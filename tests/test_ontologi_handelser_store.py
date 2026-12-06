"""Skrivning av händelsefilen och kontroll av belägg."""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path

import pytest

from ontologi.config import ROOT, Belagg, load_config
from ontologi.handelser_store import (
    HandelserKonflikt,
    check_belagg,
    file_hash,
    make_belagg,
    new_event_id,
    remove_event,
    save_handelser,
)


@pytest.fixture
def tmp_root(tmp_path: Path) -> Path:
    (tmp_path / "data").mkdir()
    shutil.copytree(ROOT / "data" / "ontologi", tmp_path / "data" / "ontologi")
    (tmp_path / "data" / "karta").mkdir()
    shutil.copy(ROOT / "data" / "karta" / "platser.json", tmp_path / "data" / "karta")
    return tmp_path


def _fil(root: Path) -> Path:
    return root / "data" / "ontologi" / "ankarhandelser.json"


def test_save_roundtrip_and_format(tmp_root):
    h = load_config(tmp_root).handelser
    ny = dataclasses.replace(h[0], tid_fran="20:40", tid_till="20:50")
    nyhash = save_handelser((ny, *h[1:]), expected_hash=file_hash(tmp_root), root=tmp_root)
    assert load_config(tmp_root).handelser[0].tid_fran == "20:40"
    text = _fil(tmp_root).read_text("utf-8")
    assert "\\u00e4" not in text and "ä" in text
    assert '"tid_fran": "20:40"' in text and text.endswith("\n")
    assert nyhash == file_hash(tmp_root)


def test_save_keeps_file_mode(tmp_root):
    _fil(tmp_root).chmod(0o644)
    h = load_config(tmp_root).handelser
    save_handelser(h, expected_hash=file_hash(tmp_root), root=tmp_root)
    assert _fil(tmp_root).stat().st_mode & 0o777 == 0o644


def test_save_roundtrip_keeps_belagg(tmp_root):
    h = load_config(tmp_root).handelser
    b = Belagg("S", 2, "ett citat", None)
    ny = dataclasses.replace(h[0], belagg=(b,))
    save_handelser((ny, *h[1:]), expected_hash=file_hash(tmp_root), root=tmp_root)
    assert load_config(tmp_root).handelser[0].belagg == (b,)


def test_save_refuses_stale_hash(tmp_root):
    gammal = file_hash(tmp_root)
    _fil(tmp_root).write_text(_fil(tmp_root).read_text("utf-8") + "\n", encoding="utf-8")
    with pytest.raises(HandelserKonflikt):
        save_handelser(load_config(tmp_root).handelser, expected_hash=gammal, root=tmp_root)


def test_save_invalid_leaves_file_untouched(tmp_root):
    h = load_config(tmp_root).handelser
    for ny in (
        dataclasses.replace(h[0], tid_fran="25:00"),
        dataclasses.replace(h[0], belagg=(Belagg("S", 0, "x", None),)),
    ):
        fore = _fil(tmp_root).read_bytes()
        with pytest.raises(ValueError):
            save_handelser((ny, *h[1:]), expected_hash=file_hash(tmp_root), root=tmp_root)
        assert _fil(tmp_root).read_bytes() == fore
        assert sorted(p.name for p in _fil(tmp_root).parent.iterdir()) == sorted(
            p.name for p in (ROOT / "data" / "ontologi").iterdir()
        )


def test_new_event_id():
    assert new_event_id("Paret går ut ur porten", []) == "paret-gar-ut-ur-porten"
    assert new_event_id("Skotten", ["skotten"]) == "skotten-2"
    assert new_event_id("Skotten", ["skotten", "skotten-2"]) == "skotten-3"
    assert new_event_id("Östra Åsgatan", []) == "ostra-asgatan"
    assert new_event_id("Café Gondolen", []) == "cafe-gondolen"
    assert new_event_id("Möte på Crème", []) == "mote-pa-creme"
    with pytest.raises(ValueError):
        new_event_id("  !! ", [])


def test_remove_event(tmp_root):
    h = load_config(tmp_root).handelser
    ren = dataclasses.replace(h[0], belagg=())
    assert remove_event((ren, *h[1:]), ren.id) == h[1:]


def test_remove_event_refuses_with_belagg(tmp_root):
    h = load_config(tmp_root).handelser
    med = dataclasses.replace(h[0], belagg=(Belagg("S", 1, "x", None),))
    with pytest.raises(ValueError, match="har belägg"):
        remove_event((med, *h[1:]), med.id)


def _textfil(tmp_path: Path) -> None:
    (tmp_path / "S.txt").write_text("Sida ett\fHär   står Ett Citat.\f", encoding="utf-8")


def test_make_belagg_validates_against_page(tmp_path):
    _textfil(tmp_path)
    b = make_belagg("S", 2, "  ett  citat ", "anm", tmp_path)
    assert b == Belagg("S", 2, "ett  citat", "anm")
    with pytest.raises(ValueError, match="står inte på sidan 2 i S"):
        make_belagg("S", 2, "något annat", None, tmp_path)
    with pytest.raises(ValueError, match="Sidan 9 i S saknas"):
        make_belagg("S", 9, "x", None, tmp_path)


def test_check_belagg_reports_missing_text_without_raising(tmp_path):
    _textfil(tmp_path)
    assert check_belagg(Belagg("S", 9, "x", None), tmp_path) == "sidan_saknas"
    assert check_belagg(Belagg("Z", 1, "x", None), tmp_path) == "sidan_saknas"
    assert check_belagg(Belagg("S", 2, "borta", None), tmp_path) == "saknas_pa_sidan"
    assert check_belagg(Belagg("S", 2, "ETT citat", None), tmp_path) == "ok"
