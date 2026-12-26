"""Tolkning och kontroll av LLM-svaret för mordnattens iakttagelser."""

from __future__ import annotations

import json

import pytest

from ontologi.config import SIGNALEMENT_TYPER, load_config
from ontologi.extraction import (
    PLATSHALLARE_RE,
    SYSTEM_PROMPT,
    VITTNESKATEGORIER,
    build_prompt,
    normalize_text,
    parse_response,
    text_hash,
)
from ontologi.tider import NARHETER, RIKTNINGAR

PAGE = (
    "Vittnet Anna Berg såg kl 23.21 en man i mörk rock, ca 180-185 cm, springa in på "
    "Tunnelgatan. [MASKAD] uppgav att gärningsmannen var cirka 40 år."
)


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def klockslag(text, fran, till):
    return {"typ": "klockslag", "text": text, "klockslag_fran": fran, "klockslag_till": till,
            "relation": None}


def relativ(text, riktning, narhet, ankare):
    return {"typ": "relativ", "text": text, "klockslag_fran": None, "klockslag_till": None,
            "relation": {"riktning": riktning, "narhet": narhet, "ankare": ankare}}


def vittne(namn, *, maskad=False, talande=False, roll=None):
    return {"namn": namn, "maskad": maskad, "kategori": "namn", "roll": roll,
            "talande_ar_forhord": talande}


def obs(**over):
    o = {
        "tid": klockslag("kl 23.21", "23:21", "23:21"),
        "plats": "Tunnelgatan",
        "handelse_id": "skotten",
        "vittne": {"namn": "Anna Berg", "maskad": False, "kategori": "namn", "roll": "Vittnet",
                   "talande_ar_forhord": False},
        "observerade": [
            {
                "beskrivning": "man i mörk rock",
                "signalement": [
                    {"typ": "längd", "varde_text": "ca 180-185 cm", "min": 180, "max": 185, "enhet": None}
                ],
                "kan_vara": [],
            }
        ],
        "utdrag": "såg kl 23.21 en man i mörk rock",
        "osakerhet": None,
    }
    o.update(over)
    return o


def parse(cfg, *observationer, page=PAGE, titel=None):
    return parse_response(json.dumps({"observationer": list(observationer)}), page, cfg, titel=titel)


def test_valid_observation_is_kept_with_index(cfg):
    r = parse(cfg, obs())
    assert len(r.observationer) == 1
    o = r.observationer[0]
    assert o["index"] == 0
    assert o["tid_typ"] == "klockslag" and o["tid_text"] == "kl 23.21"
    assert (o["tid_fran"], o["tid_till"]) == ("23:21", "23:21")
    assert o["relation"] is None
    assert o["vittne"]["namn"] == "Anna Berg"
    assert o["handelse_id"] == "skotten"


def test_invented_quote_is_dropped(cfg):
    r = parse(cfg, obs(utdrag="Han flydde därifrån med en vit bil"))
    assert r.observationer == []
    assert r.varningar and r.varningar[0].startswith("citat saknas på sidan:")


def test_missing_quote_is_dropped(cfg):
    o = obs()
    del o["utdrag"]
    assert parse(cfg, o).observationer == []


def test_index_counts_only_kept(cfg):
    r = parse(cfg, obs(utdrag="påhittat"), obs())
    assert [o["index"] for o in r.observationer] == [0]


def test_invented_name_becomes_unknown(cfg):
    r = parse(cfg, obs(vittne={"namn": "Bo Ek", "maskad": False, "kategori": "namn", "roll": None}))
    v = r.observationer[0]["vittne"]
    assert v["namn"] is None and v["maskad"] is False
    assert any(w.startswith("namn saknas på sidan:") for w in r.varningar)


@pytest.mark.parametrize("namn", ["[MASKAD]", "[ maskad ]", "NN", "N.N.", "okänd", "okänd person", "X", "XX", "xxx", "Maskad", "MASKAD]", "[MASKAD] [MASKAD]", "Anna Ekberg [MASKAD]", "[MASKAD] Berg", "Okänd kvinna", "okänt", "NN NN", "[maskerad]", "[Redacted]", "okänd man i rock", "Okänd äldre kvinna", "Maskerad", "maskerat", "Redacted", "X X", "x x x"])
def test_placeholder_name_becomes_masked(cfg, namn):
    r = parse(cfg, obs(vittne={"namn": namn, "maskad": False, "kategori": "namn", "roll": None}))
    v = r.observationer[0]["vittne"]
    assert v["maskad"] is True and v["namn"] is None


def test_maskad_flag_wins_over_name(cfg):
    r = parse(cfg, obs(vittne={"namn": "Anna Berg", "maskad": True, "kategori": "namn", "roll": None}))
    v = r.observationer[0]["vittne"]
    assert v["maskad"] is True and v["namn"] is None


def test_placeholder_regex_does_not_match_real_names():
    assert not PLATSHALLARE_RE.match("Xavier Nilsson")
    assert PLATSHALLARE_RE.match("[MASKAD]")


def test_bad_category_becomes_unknown(cfg):
    r = parse(cfg, obs(vittne={"namn": "Anna Berg", "maskad": False, "kategori": "hobby", "roll": None}))
    assert r.observationer[0]["vittne"]["kategori"] == "okänd"


def test_kan_vara_requires_alias_in_quote(cfg):
    page = PAGE
    ok = obs(
        utdrag="uppgav att gärningsmannen var cirka 40 år",
        observerade=[{"beskrivning": "x", "signalement": [], "kan_vara": ["garningsmannen", "olof-palme", "påhittad"]}],
    )
    r = parse(cfg, ok, page=page)
    assert r.observationer[0]["observerade"][0]["kan_vara"] == ["garningsmannen"]
    nej = obs(observerade=[{"beskrivning": "x", "signalement": [], "kan_vara": ["garningsmannen"]}])
    r = parse(cfg, nej)
    assert r.observationer[0]["observerade"][0]["kan_vara"] == []


def test_height_interval_and_reversed_interval(cfg):
    r = parse(cfg, obs())
    s = r.observationer[0]["observerade"][0]["signalement"][0]
    assert (s["min"], s["max"], s["enhet"]) == (180, 185, "cm")
    rev = obs(
        observerade=[
            {
                "beskrivning": "x",
                "signalement": [{"typ": "längd", "varde_text": "ca 180-185 cm", "min": 185, "max": 180, "enhet": None}],
                "kan_vara": [],
            }
        ]
    )
    r = parse(cfg, rev)
    s = r.observationer[0]["observerade"][0]["signalement"][0]
    assert s["min"] is None and s["max"] is None
    assert any(w.startswith("omvänt intervall:") for w in r.varningar)


def test_signalement_type_and_non_numeric(cfg):
    o = obs(
        observerade=[
            {
                "beskrivning": "x",
                "signalement": [
                    {"typ": "skor", "varde_text": "stövlar", "min": 5, "max": 6, "enhet": "m"},
                    {"typ": "hår", "varde_text": "mörkt", "min": 1, "max": 2, "enhet": "cm"},
                    {"typ": "ålder", "varde_text": "40,5 år", "min": "40", "max": 40.5, "enhet": None},
                ],
                "kan_vara": [],
            }
        ]
    )
    page = PAGE + " stövlar, mörkt hår, 40,5 år"
    sig = parse(cfg, o, page=page).observationer[0]["observerade"][0]["signalement"]
    assert sig[0]["typ"] == "övrigt" and sig[0]["min"] is None and sig[0]["enhet"] is None
    assert sig[1]["min"] is None and sig[1]["max"] is None and sig[1]["enhet"] is None
    assert sig[2]["min"] is None and sig[2]["max"] == 40.5 and sig[2]["enhet"] == "år"


def test_unknown_event_and_bad_time(cfg):
    r = parse(cfg, obs(handelse_id="påhittad", tid=klockslag("kl 23.21", "kvart över", "kvart över")))
    o = r.observationer[0]
    assert o["handelse_id"] is None
    assert o["tid_typ"] == "saknas" and o["tid_fran"] is None and o["tid_till"] is None
    assert any(w.startswith("okänd händelse:") for w in r.varningar)
    assert any(w.startswith("ogiltig tid:") for w in r.varningar)


def test_single_time_fills_other_and_reversed_order(cfg):
    o = parse(cfg, obs(tid=klockslag("kl 23.21", "23:21", None))).observationer[0]
    assert (o["tid_fran"], o["tid_till"]) == ("23:21", "23:21")
    o = parse(cfg, obs(tid=klockslag("kl 23.21", None, "23:21"))).observationer[0]
    assert (o["tid_fran"], o["tid_till"]) == ("23:21", "23:21")
    r = parse(cfg, obs(tid=klockslag("kl 23.21", "23:30", "23:10")))
    o = r.observationer[0]
    assert o["tid_typ"] == "saknas" and o["tid_fran"] is None and o["tid_till"] is None
    assert any(w.startswith("omvänd tid:") for w in r.varningar)


@pytest.mark.parametrize("raw", ["Tyvärr kan jag inte", "{trasig", '{"observationer": 3}', "[]"])
def test_garbage_response_gives_no_observations(cfg, raw):
    r = parse_response(raw, PAGE, cfg)
    assert r.observationer == [] and r.varningar


def test_json_in_code_fence_is_accepted(cfg):
    raw = "```json\n" + json.dumps({"observationer": [obs()]}) + "\n```"
    assert len(parse_response(raw, PAGE, cfg).observationer) == 1


def test_place_is_matched_to_catalog(cfg):
    p = parse(cfg, obs()).observationer[0]["plats"]
    assert p["match"] in ("exact", "fuzzy")
    assert p["lat"] is not None and p["lon"] is not None
    assert p["namn_ra"] == "Tunnelgatan" and p["kartplats_namn"]
    p = parse(cfg, obs(plats=None)).observationer[0]["plats"]
    assert p["match"] == "none" and p["lat"] is None


def test_non_dict_observation_is_skipped(cfg):
    r = parse_response(json.dumps({"observationer": ["x", obs()]}), PAGE, cfg)
    assert len(r.observationer) == 1 and r.varningar


def test_text_hash_ignores_whitespace():
    assert text_hash("a  b\n") == text_hash("A b")
    assert normalize_text(" A\n\tB ") == "a b"


def test_prompt_lists_events_and_key_persons(cfg):
    p = build_prompt(PAGE, cfg)
    assert "skotten" in p and "olof-palme" in p and PAGE in p
    assert p.index("skotten") < p.index(PAGE)
    assert "[MASKAD]" in SYSTEM_PROMPT and "300" in SYSTEM_PROMPT


def test_empty_name_is_no_witness_not_masked(cfg):
    for namn in ("", None, "  "):
        r = parse(cfg, obs(vittne={"namn": namn, "maskad": False, "kategori": "namn", "roll": None}))
        v = r.observationer[0]["vittne"]
        assert v["namn"] is None and v["maskad"] is False


@pytest.mark.parametrize("utdrag", ["a", "Han sprang"])
def test_short_quote_is_dropped(cfg, utdrag):
    page = PAGE + " a Han sprang"
    r = parse(cfg, obs(utdrag=utdrag), page=page)
    assert r.observationer == []
    assert r.varningar[0].startswith("citat för kort:")


def test_name_needs_word_boundary_and_length(cfg):
    r = parse(cfg, obs(vittne={"namn": "Ek", "maskad": False, "kategori": "namn", "roll": None}), page=PAGE + " Ekberg")
    v = r.observationer[0]["vittne"]
    assert v["namn"] is None and v["maskad"] is False and r.varningar
    r = parse(cfg, obs(vittne={"namn": "Berg", "maskad": False, "kategori": "namn", "roll": None}), page=PAGE + " Bergman")
    assert r.observationer[0]["vittne"]["namn"] == "Berg"  # "Anna Berg" på sidan
    page = "Vittnet Bergman såg kl 23.21 en man i mörk rock springa."
    r = parse(cfg, obs(utdrag="såg kl 23.21 en man i mörk rock", vittne={"namn": "Berg", "maskad": False, "kategori": "namn", "roll": None}), page=page)
    assert r.observationer[0]["vittne"]["namn"] is None


@pytest.mark.parametrize(
    "utdrag,pid",
    [("Palmeutredningen leddes av en man i mörk rock", "olof-palme"), ("en sportskytten i mörk rock sprang", "garningsmannen")],
)
def test_alias_needs_word_boundary(cfg, utdrag, pid):
    o = obs(utdrag=utdrag, observerade=[{"beskrivning": "x", "signalement": [], "kan_vara": [pid]}])
    r = parse(cfg, o, page=utdrag)
    assert r.observationer[0]["observerade"][0]["kan_vara"] == []


def test_malformed_lists_do_not_crash(cfg):
    o = obs(observerade=[
        {"beskrivning": "x", "signalement": 5, "kan_vara": "olof-palme"},
        {"beskrivning": "y", "signalement": "abc", "kan_vara": 7},
        "skräp",
        {"beskrivning": "z", "signalement": ["x", 3], "kan_vara": []},
    ])
    r = parse(cfg, o)
    ob = r.observationer[0]["observerade"]
    assert len(ob) == 3 and all(x["signalement"] == [] and x["kan_vara"] == [] for x in ob)
    assert any(w.startswith("ogiltig post:") for w in r.varningar)
    r = parse(cfg, obs(observerade=5))
    assert r.observationer[0]["observerade"] == []


def test_prompt_mentions_alias_and_placeholder_rules():
    assert "alias" in SYSTEM_PROMPT and "NN" in SYSTEM_PROMPT and "okänd" in SYSTEM_PROMPT


@pytest.mark.parametrize("namn", ["***", "---", "..."])
def test_letterless_name_is_unknown(cfg, namn):
    r = parse(cfg, obs(vittne={"namn": namn, "maskad": False, "kategori": "namn", "roll": None}))
    v = r.observationer[0]["vittne"]
    assert v["namn"] is None and v["maskad"] is False
    assert any(w.startswith("namn saknar bokstäver:") for w in r.varningar)


def test_inflected_aliases_in_config(cfg):
    alias = {a for p in cfg.nyckelpersoner for a in p.alias}
    assert {"Palmes", "gärningsmannens", "mördarens", "skyttens", "statsministerns", "Lisbet Palmes"} <= alias


_SCHEMANYCKLAR = (
    "observationer", "tid", "text", "klockslag_fran", "klockslag_till", "relation",
    "riktning", "narhet", "ankare", "plats", "handelse_id", "vittne",
    "namn", "maskad", "kategori", "roll", "talande_ar_forhord", "observerade", "beskrivning",
    "signalement", "typ", "varde_text", "min", "max", "enhet", "kan_vara", "utdrag", "osakerhet",
)


def test_prompt_contains_the_response_schema(cfg):
    prompt = build_prompt("Sidans text.", cfg)
    for nyckel in _SCHEMANYCKLAR:
        assert f'"{nyckel}"' in prompt, nyckel
    assert prompt.index('"observationer"') < prompt.index("Sidans text.")
    assert json.dumps(cfg.schema, ensure_ascii=False) in prompt
    assert "exakt" in prompt


def test_schema_enums_match_code(cfg):
    obs_schema = cfg.schema["properties"]["observationer"]["items"]["properties"]
    typ = obs_schema["observerade"]["items"]["properties"]["signalement"]["items"][
        "properties"]["typ"]["enum"]
    kategori = obs_schema["vittne"]["properties"]["kategori"]["enum"]
    assert tuple(typ) == SIGNALEMENT_TYPER
    assert tuple(kategori) == VITTNESKATEGORIER
    tid = obs_schema["tid"]["properties"]
    relation = tid["relation"]["properties"]
    assert tuple(tid["typ"]["enum"]) == ("klockslag", "relativ", "saknas")
    assert tuple(relation["riktning"]["enum"]) == RIKTNINGAR
    assert tuple(relation["narhet"]["enum"]) == NARHETER


def test_masked_witness_role_must_stand_on_page(cfg):
    r = parse(cfg, obs(vittne={"namn": "[MASKAD]", "maskad": True, "kategori": "namn",
                               "roll": "granne, Karin Ek"}))
    v = r.observationer[0]["vittne"]
    assert v["maskad"] is True and v["roll"] is None
    assert any(w.startswith("roll saknas på sidan:") for w in r.varningar)


def test_masked_witness_role_on_page_is_kept(cfg):
    r = parse(cfg, obs(vittne={"namn": "[MASKAD]", "maskad": True, "kategori": "namn",
                               "roll": "Vittnet"}))
    assert r.observationer[0]["vittne"]["roll"] == "Vittnet"
    r = parse(cfg, obs(vittne={"namn": "[MASKAD]", "maskad": True, "kategori": "namn",
                               "roll": "vitt"}))
    assert r.observationer[0]["vittne"]["roll"] is None


# --- Schema v2: bara det som står på sidan --------------------------------------------


def test_schema_v2_has_tid_object(cfg):
    assert cfg.schemaversion == 2
    obs_schema = cfg.schema["properties"]["observationer"]["items"]
    props = obs_schema["properties"]
    assert not {"tid_text", "tid_fran", "tid_till"} & set(props)
    assert "tid" in obs_schema["required"]
    tid = props["tid"]
    assert set(tid["required"]) == {"typ", "text", "klockslag_fran", "klockslag_till", "relation"}
    assert tid["additionalProperties"] is False
    relation = tid["properties"]["relation"]
    assert "null" in relation["type"] and "object" in relation["type"]
    assert set(relation["required"]) == {"riktning", "narhet", "ankare"}
    vittne_ = props["vittne"]
    assert vittne_["properties"]["talande_ar_forhord"] == {"type": "boolean"}
    assert "talande_ar_forhord" in vittne_["required"]


def test_prompt_has_no_event_times_and_has_title(cfg):
    p = build_prompt(PAGE, cfg, titel="Förhör med Anna Berg")
    h = next(h for h in cfg.handelser if h.id == "skotten")
    assert f"- skotten: {h.namn} — {h.beskrivning}" in p
    for handelse in cfg.handelser:
        assert handelse.tid_fran not in p and handelse.tid_till not in p
    assert "Dokumentets titel: Förhör med Anna Berg" in p
    assert p.index("Dokumentets titel:") < p.index("Sidtext:")
    assert "Dokumentets titel" not in build_prompt(PAGE, cfg)
    assert "Fyll aldrig i det som inte står" in SYSTEM_PROMPT
    assert "talande_ar_forhord" in SYSTEM_PROMPT and "siffror" in SYSTEM_PROMPT


def _ingen_tid(o):
    return (o["tid_typ"], o["tid_text"], o["tid_fran"], o["tid_till"], o["relation"]) == (
        "saknas", None, None, None, None)


def test_clock_requires_digits_in_text(cfg):
    page = PAGE + " Det var kvart över elva."
    r = parse(cfg, obs(tid=klockslag("kvart över elva", "23:15", "23:15")), page=page)
    assert _ingen_tid(r.observationer[0])
    assert any(w.startswith("klockslag utan siffror:") for w in r.varningar)


def test_clock_accepted_with_digits(cfg):
    page = PAGE + " Hon gick hemifrån vid 23.20-tiden."
    r = parse(cfg, obs(tid=klockslag("vid 23.20-tiden", "23:20", "23:20")), page=page)
    o = r.observationer[0]
    assert o["tid_typ"] == "klockslag" and o["tid_text"] == "vid 23.20-tiden"
    assert (o["tid_fran"], o["tid_till"]) == ("23:20", "23:20")
    assert o["relation"] is None


def test_relative_time_kept_without_clock(cfg):
    page = PAGE + " Det var strax efter att filmen slutat."
    tid = relativ("strax efter att filmen slutat", "efter", "strax", "grand-slut")
    tid["klockslag_fran"] = tid["klockslag_till"] = "23:15"  # uträknat: ska bort
    o = parse(cfg, obs(tid=tid), page=page).observationer[0]
    assert o["tid_typ"] == "relativ" and o["tid_text"] == "strax efter att filmen slutat"
    assert o["tid_fran"] is None and o["tid_till"] is None
    assert o["relation"] == {"riktning": "efter", "narhet": "strax", "ankare": "grand-slut"}
    for fel in (relativ("strax efter att filmen slutat", "bredvid", "strax", None),
                relativ("strax efter att filmen slutat", "efter", "snart", None)):
        assert _ingen_tid(parse(cfg, obs(tid=fel), page=page).observationer[0])


def test_unknown_anchor_keeps_relative_without_anchor(cfg):
    page = PAGE + " Det var strax efter att filmen slutat."
    tid = relativ("strax efter att filmen slutat", "efter", "strax", "påhittad")
    r = parse(cfg, obs(tid=tid), page=page)
    o = r.observationer[0]
    assert o["tid_typ"] == "relativ"
    assert o["relation"] == {"riktning": "efter", "narhet": "strax", "ankare": None}
    assert o["tid_fran"] is None and o["tid_till"] is None
    assert any(w.startswith("okänt ankare:") for w in r.varningar)


def test_time_text_must_be_on_page(cfg):
    r = parse(cfg, obs(tid=klockslag("kl 23.45", "23:45", "23:45")))
    assert _ingen_tid(r.observationer[0])
    assert any(w.startswith("tid saknas på sidan:") for w in r.varningar)
    r = parse(cfg, obs(tid=relativ("strax före skotten", "före", "strax", "skotten")))
    assert _ingen_tid(r.observationer[0])


VALLGREN = "Förhör med Sixten Vallgren"


def test_name_from_title_when_ocr_similar(cfg):
    page = "Sixten Vallqren såg kl 23.21 en man i mörk rock springa förbi."
    r = parse(cfg, obs(vittne=vittne("Sixten Vallqren")), page=page, titel=VALLGREN)
    v = r.observationer[0]["vittne"]
    assert v["namn"] == "Sixten Vallgren" and v["namn_kalla"] == "titel"
    assert v["namn_ocr"] == "Sixten Vallqren"
    v = parse(cfg, obs(vittne=vittne("Sixten Vallqren")), page=page).observationer[0]["vittne"]
    assert (v["namn"], v["namn_kalla"], v["namn_ocr"]) == ("Sixten Vallqren", "sida", None)


def test_title_witness_wins_over_other_person_on_page(cfg):
    for talande in (False, True):
        r = parse(cfg, obs(vittne=vittne("Anna Berg", talande=talande)), titel=VALLGREN)
        v = r.observationer[0]["vittne"]
        assert (v["namn"], v["namn_kalla"], v["namn_ocr"]) == ("Sixten Vallgren", "titel", None)


def test_speaker_is_interviewee(cfg):
    page = "Vallgren berättar: Jag såg kl 23.21 en man i mörk rock springa förbi."
    r = parse(cfg, obs(vittne=vittne(None, talande=True)), page=page, titel=VALLGREN)
    v = r.observationer[0]["vittne"]
    assert (v["namn"], v["namn_kalla"], v["namn_ocr"]) == ("Sixten Vallgren", "titel", None)
    r = parse(cfg, obs(vittne=vittne(None, talande=True)), page=page)
    v = r.observationer[0]["vittne"]
    assert (v["namn"], v["namn_kalla"]) == (None, "okänd")
    assert any(w.startswith("talande utan titelnamn:") for w in r.varningar)
    # Utan "talande" används inte titeln.
    v = parse(cfg, obs(vittne=vittne(None)), page=page, titel=VALLGREN).observationer[0]["vittne"]
    assert v["namn"] is None


def test_place_signalement_uncertainty_must_be_on_page(cfg):
    o = obs(
        plats="Sveavägen",
        observerade=[{
            "beskrivning": "man",
            "signalement": [
                {"typ": "klädsel", "varde_text": "blå jacka", "min": None, "max": None, "enhet": None},
                {"typ": "klädsel", "varde_text": "mörk rock", "min": None, "max": None, "enhet": None},
            ],
            "kan_vara": [],
        }],
        osakerhet="minns inte säkert",
    )
    r = parse(cfg, o)
    ut = r.observationer[0]
    assert ut["plats"]["namn_ra"] is None and ut["plats"]["match"] == "none"
    assert [s["varde_text"] for s in ut["observerade"][0]["signalement"]] == ["mörk rock"]
    assert ut["osakerhet"] is None
    for prefix in ("plats saknas på sidan:", "signalement saknas på sidan:",
                   "osäkerhet saknas på sidan:"):
        assert any(w.startswith(prefix) for w in r.varningar), prefix
    ut = parse(cfg, obs(osakerhet="cirka 40 år")).observationer[0]
    assert ut["osakerhet"] == "cirka 40 år" and ut["plats"]["namn_ra"] == "Tunnelgatan"


def test_masked_witness_never_gets_title_name(cfg):
    page = "Vallgren [MASKAD] såg kl 23.21 en man i mörk rock springa förbi."
    for namn in ("[MASKAD]", "Sixten Vallgren"):
        r = parse(cfg, obs(vittne=vittne(namn, maskad=True, talande=True)), page=page, titel=VALLGREN)
        v = r.observationer[0]["vittne"]
        assert v["maskad"] is True and v["namn"] is None
        assert v["namn_kalla"] == "okänd" and v["namn_ocr"] is None


def test_clock_values_must_stand_in_text(cfg):
    page = PAGE + " Han kom vid 23-tiden. Hon gick kl 11 på kvällen. Klockan var 2320."
    r = parse(cfg, obs(tid=klockslag("vid 23-tiden", "23:45", "23:45")), page=page)
    assert _ingen_tid(r.observationer[0])
    assert any(w.startswith("klockslag står inte i texten:") for w in r.varningar)
    o = parse(cfg, obs(tid=klockslag("vid 23-tiden", "23:00", None)), page=page).observationer[0]
    assert (o["tid_typ"], o["tid_fran"], o["tid_till"]) == ("klockslag", "23:00", "23:00")
    o = parse(cfg, obs(tid=klockslag("kl 11 på kvällen", "23:00", "23:00")), page=page).observationer[0]
    assert o["tid_typ"] == "klockslag"
    o = parse(cfg, obs(tid=klockslag("Klockan var 2320", "23:20", "23:20")), page=page).observationer[0]
    assert o["tid_typ"] == "klockslag"
    o = parse(cfg, obs(tid=klockslag("kl 23.21", "23:21", "23:25")), page=page).observationer[0]
    assert _ingen_tid(o)


def test_invalid_clock_side_voids_time(cfg):
    page = PAGE + " Det var 23.45."
    r = parse(cfg, obs(tid=klockslag("Det var 23.45", "kvart", "23:45")), page=page)
    assert _ingen_tid(r.observationer[0])
    assert any(w.startswith("ogiltig tid:") for w in r.varningar)


def test_role_must_stand_on_page_for_every_witness(cfg):
    r = parse(cfg, obs(vittne=vittne("Anna Berg", roll="granne")))
    assert r.observationer[0]["vittne"]["roll"] is None
    assert any(w.startswith("roll saknas på sidan:") for w in r.varningar)
    r = parse(cfg, obs(vittne=vittne("Anna Berg", roll="Vittnet")))
    assert r.observationer[0]["vittne"]["roll"] == "Vittnet"


def test_interval_must_stand_in_value_text(cfg):
    o = obs(observerade=[{
        "beskrivning": "x",
        "signalement": [{"typ": "längd", "varde_text": "ca 180-185 cm", "min": 150, "max": 185, "enhet": None}],
        "kan_vara": [],
    }])
    r = parse(cfg, o)
    s = r.observationer[0]["observerade"][0]["signalement"][0]
    assert s["varde_text"] == "ca 180-185 cm"
    assert s["min"] is None and s["max"] is None
    assert any(w.startswith("intervall står inte i texten:") for w in r.varningar)


def test_speaker_warning_when_title_name_not_adopted(cfg):
    page = "Han berättar: Jag såg kl 23.21 en man i mörk rock springa förbi."
    # Filnamnet räcker, även när efternamnet inte står på sidan.
    r = parse(cfg, obs(vittne=vittne(None, talande=True)), page=page, titel=VALLGREN)
    assert r.observationer[0]["vittne"]["namn"] == "Sixten Vallgren"
    r = parse(cfg, obs(vittne=vittne(None, talande=True)), page=page, titel="Förhör med Christer A")
    v = r.observationer[0]["vittne"]
    assert v["namn"] is None
    assert any(w.startswith("talande utan titelnamn:") for w in r.varningar)


def test_clock_text_must_be_whole_words_on_page(cfg):
    page = PAGE + " Det hände den 28 februari 1986."
    r = parse(cfg, obs(tid=klockslag("2", "02:00", "02:00")), page=page)
    assert _ingen_tid(r.observationer[0])
    assert any(w.startswith("tid saknas på sidan:") for w in r.varningar)


def test_clock_hour_never_taken_from_date(cfg):
    page = PAGE + " Datum 1986-02-28 23:20 enligt rapporten."
    r = parse(cfg, obs(tid=klockslag("1986-02-28", "02:00", "02:00")), page=page)
    assert _ingen_tid(r.observationer[0])
    r = parse(cfg, obs(tid=klockslag("1986-02-28 23:20", "23:28", "23:28")), page=page)
    assert _ingen_tid(r.observationer[0])
    o = parse(cfg, obs(tid=klockslag("1986-02-28 23:20", "23:20", "23:20")), page=page).observationer[0]
    assert o["tid_typ"] == "klockslag"


def test_clock_accepted_as_time_expression(cfg):
    page = PAGE + " Hon stod vid 23.20 i porten. Han gick kl. 11 på kvällen."
    o = parse(cfg, obs(tid=klockslag("vid 23.20", "23:20", "23:20")), page=page).observationer[0]
    assert o["tid_typ"] == "klockslag"
    o = parse(cfg, obs(tid=klockslag("kl. 11 på kvällen", "23:00", "23:00")), page=page).observationer[0]
    assert o["tid_typ"] == "klockslag"


# --- Citat mot OCR-text (ontologi.citat) ------------------------------------------------

OCR_PAGE = (
    "VT: Ja, det är svårt att ge en exakt tidangivelse, men jag skulle tippa att jag "
    "ser honom där ett par tre minu-\nter innan skotten kommer. Han hade en mössa ®& "
    "som var brett uppvikt."
)


def test_quote_with_ocr_noise_is_kept_as_page_text(cfg):
    res = parse(cfg, obs(utdrag="jag skulle tippa att jag ser honom där ett par tre "
                              "minuter innan skotten kommer. Han hade en mössa som var "
                              "brett uppvikt."), page=OCR_PAGE)
    assert len(res.observationer) == 1, res.varningar
    # Sidans egen text sparas, så att citatet alltid står ordagrant på sidan.
    assert res.observationer[0]["utdrag"] == (
        "jag skulle tippa att jag ser honom där ett par tre minu- ter innan skotten "
        "kommer. Han hade en mössa ®& som var brett uppvikt.")
    assert not any(v.startswith("citat saknas") for v in res.varningar)


def test_spliced_quote_is_still_dropped(cfg):
    res = parse(cfg, obs(utdrag="jag skulle tippa att jag ser honom ... som var brett "
                              "uppvikt."), page=OCR_PAGE)
    assert res.observationer == []
    assert any(v.startswith("citat saknas på sidan") for v in res.varningar)


@pytest.mark.parametrize(("klocka", "text"), [
    ("23:20", "kl.23.20"),
    ("23:20", "klockan23.20"),
    ("23:20", "kl.23.20-23.25"),
    ("23:25", "kl.23.20-23.25"),
    ("23:25", "23.20-23.25"),
    ("23:25", "23.20 - 23.25"),
])
def test_clock_after_kl_dot_and_in_hyphen_range_is_found(klocka, text):
    from ontologi.extraction import _klockslag_i_text

    assert _klockslag_i_text(klocka, text)


@pytest.mark.parametrize(("klocka", "text"), [
    ("13:00", "E-63-13"),        # dokumentkod, ingen tid
    ("13:00", "uppslag 63-13"),  # vänstersidan är inget klockslag
    ("23:00", "1986-02-28-23"),  # datum
])
def test_codes_and_dates_still_give_no_clock(klocka, text):
    from ontologi.extraction import _klockslag_i_text

    assert not _klockslag_i_text(klocka, text)


def test_filnamnets_vittne_galler_fore_ett_annat_namn_pa_sidan(cfg):
    titel = "Samtliga förhör och handlingar gällande vittnet Kristopher Holmsäter"
    r = parse(cfg, obs(vittne=vittne("Anna Berg")), titel=titel)
    v = r.observationer[0]["vittne"]
    # Anna Berg är en annan person, inte en felläsning av namnet.
    assert (v["namn"], v["namn_kalla"], v["namn_ocr"], v["osakert"]) == (
        "Kristopher Holmsäter", "titel", None, False)
    assert any("vittnet ur filnamnet" in x for x in r.varningar)
    v = parse(cfg, obs(vittne=vittne(None) | {"talande_ar_forhord": True}), titel=titel
              ).observationer[0]["vittne"]
    assert v["namn"] == "Kristopher Holmsäter"
    # Maskat förblir maskat, och utan talande vet vi inte vem som såg något.
    assert parse(cfg, obs(vittne=vittne(None, maskad=True)), titel=titel
                 ).observationer[0]["vittne"]["namn"] is None
    assert parse(cfg, obs(vittne=vittne(None)), titel=titel).observationer[0]["vittne"]["namn"] is None


def test_annan_forhord_pa_sidan_gar_till_granskning(cfg):
    titel = "Samtliga förhör och handlingar gällande vittnet Kristopher Holmsäter"
    sida = PAGE + "\nProtokoll fört vid förhör med Anna Berg"
    v = parse_response(json.dumps({"observationer": [obs(vittne=vittne("Anna Berg"))]}), sida, cfg,
                       titel=titel).observationer[0]["vittne"]
    assert (v["namn"], v["osakert"]) == ("Anna Berg", True)


def test_vittne_som_titeln_inte_namner_marks_som_osakert(cfg):
    titel = "Trafikvakt Maj Dahlkvist på Snickarbacken"
    v = parse(cfg, obs(vittne=vittne("Anna Berg")), titel=titel).observationer[0]["vittne"]
    assert (v["namn"], v["osakert"]) == ("Anna Berg", True)
    for annan in ("Förhör med Anna Berg", "Buss 43", None):
        v = parse(cfg, obs(vittne=vittne("Anna Berg")), titel=annan).observationer[0]["vittne"]
        assert v["osakert"] is False
    v = parse(cfg, obs(vittne=vittne(None, maskad=True)), titel=titel).observationer[0]["vittne"]
    assert v["osakert"] is False


def test_titel_som_bara_ar_ett_namn_byter_inte_ut_sidans_vittne(cfg):
    # Dokumentet kan handla om personen i titeln (en misstänkt) utan att hen berättar.
    r = parse(cfg, obs(vittne=vittne("Anna Berg")), titel="1230 Kristopher Holmsäter")
    v = r.observationer[0]["vittne"]
    assert (v["namn"], v["namn_kalla"], v["osakert"]) == ("Anna Berg", "sida", True)
    assert not any("vittnet ur filnamnet" in x for x in r.varningar)
    # Saknar sidan namn på den förhörda är titelns namn det enda som finns.
    v = parse(cfg, obs(vittne=vittne(None) | {"talande_ar_forhord": True}),
              titel="1230 Kristopher Holmsäter").observationer[0]["vittne"]
    assert (v["namn"], v["osakert"]) == ("Kristopher Holmsäter", False)
