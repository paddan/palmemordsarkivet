"""Härledda klockslag ur relativa tidsuppgifter."""

from __future__ import annotations

import dataclasses

from ontologi.config import load_config
from ontologi.tider import HarleddTid, effektiv_tid, effektiv_tid_harledning, harled


def _cfg():
    return load_config()


def _med_ankare(cfg, fran, till):
    h = dataclasses.replace(cfg.handelser[2], tid_fran=fran, tid_till=till)
    return dataclasses.replace(cfg, handelser=(*cfg.handelser[:2], h, *cfg.handelser[3:]))


def test_efter_uses_end_plus_margin():
    cfg = _cfg()
    h = harled("efter", "strax", "grand-slut", cfg)
    assert isinstance(h, HarleddTid)
    assert (h.fran, h.till) == ("23:12", "23:22")
    assert (h.ankare_fran, h.ankare_till) == ("23:05", "23:12")
    assert h.ankare_id == "grand-slut" and h.ankare_namn


def test_fore_uses_start_minus_margin():
    h = harled("före", "en stund", "grand-slut", _cfg())
    assert h is not None and (h.fran, h.till) == ("22:35", "23:00")


def test_under_is_event_window():
    h = harled("under", "obestämd", "grand-slut", _cfg())
    assert h is not None and (h.fran, h.till) == ("23:05", "23:12")


def test_unknown_anchor_gives_none():
    cfg = _cfg()
    assert harled("efter", "strax", "finns-inte", cfg) is None
    assert harled(None, "strax", "grand-slut", cfg) is None
    assert harled("efter", None, "grand-slut", cfg) is None
    assert harled("efter", "strax", None, cfg) is None
    assert harled("snart", "strax", "grand-slut", cfg) is None


def test_derived_follows_event_change():
    cfg = _cfg()
    before = harled("efter", "strax", "grand-slut", cfg)
    after = harled("efter", "strax", "grand-slut", _med_ankare(cfg, "23:20", "23:30"))
    assert before is not None and after is not None
    assert (after.fran, after.till) == ("23:30", "23:40")
    assert (after.fran, after.till) != (before.fran, before.till)


def test_clamps_to_day():
    cfg = _med_ankare(_cfg(), "23:50", "23:55")
    h = harled("efter", "obestämd", "grand-slut", cfg)
    assert h is not None and (h.fran, h.till) == ("23:55", "23:59")
    cfg = _med_ankare(_cfg(), "00:10", "00:20")
    h = harled("före", "obestämd", "grand-slut", cfg)
    assert h is not None and (h.fran, h.till) == ("00:00", "00:10")


def test_explicit_clock_wins_over_relation():
    cfg = _cfg()
    rad = {
        "tid_typ": "klockslag",
        "tid_fran": "23:30",
        "tid_till": "23:35",
        "relation": {"riktning": "efter", "narhet": "strax", "ankare": "grand-slut"},
    }
    assert effektiv_tid(rad, cfg) == ("23:30", "23:35", False)
    rad["tid_typ"] = "relativ"
    assert effektiv_tid(rad, cfg) == ("23:12", "23:22", True)
    assert effektiv_tid({"tid_typ": "relativ", "relation": None}, cfg) == (None, None, False)
    assert effektiv_tid({"tid_typ": "saknas"}, cfg) == (None, None, False)


def test_relation_that_is_not_dict_counts_as_missing():
    cfg = _cfg()
    for relation in ("efter", ["efter", "strax", "grand-slut"], 3):
        rad = {"tid_typ": "relativ", "relation": relation}
        assert effektiv_tid(rad, cfg) == (None, None, False)
        assert effektiv_tid_harledning(rad, cfg) == (None, None, None)


def test_effektiv_tid_harledning_returns_derivation():
    cfg = _cfg()
    rad = {"tid_typ": "relativ",
           "relation": {"riktning": "efter", "narhet": "strax", "ankare": "grand-slut"}}
    fran, till, h = effektiv_tid_harledning(rad, cfg)
    assert (fran, till) == ("23:12", "23:22")
    assert isinstance(h, HarleddTid) and h.ankare_id == "grand-slut"
    klocka = {"tid_typ": "klockslag", "tid_fran": "23:30", "tid_till": None}
    assert effektiv_tid_harledning(klocka, cfg) == ("23:30", None, None)


def test_schema_v1_row_without_type_keeps_its_clock():
    cfg = _cfg()
    rad = {"tid_typ": None, "tid_fran": "23:21", "tid_till": "23:22", "relation": None}
    assert effektiv_tid(rad, cfg) == ("23:21", "23:22", False)
    assert effektiv_tid({"tid_typ": None, "tid_fran": None}, cfg) == (None, None, False)
