"""Den andra modellen: prompt, tolkning och modellnormalisering."""

import json

import pytest

from ontologi import verify_llm as v
from ontologi.config import load_config
from ontologi.llm import LlmPageError

SIDA = "Jag såg en man vid Sveavägen klockan 23.21.\nHan var lång."


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def _svar(cfg, **over):
    falt = {n: {"utfall": "stämmer", "motivering": "ok", "citat": "såg en man", "forslag": None}
            for n in v.FALT}
    for n, d in over.items():
        falt[n].update(d)
    return json.dumps({"falt": falt}, ensure_ascii=False)


def test_same_model_normalizes_prefix_and_case():
    assert v.same_model("DeepSeek/deepseek-chat", "deepseek-chat")
    assert not v.same_model("deepseek-chat", "deepseek-reasoner")


def test_all_fields_agree(cfg):
    res = v.parse_verdict(_svar(cfg), SIDA, cfg)
    assert res.alla_stammer is True
    assert res.forslag == {}


def test_fabricated_quote_is_undecidable(cfg):
    res = v.parse_verdict(_svar(cfg, plats={"citat": "hittepå som inte står där"}), SIDA, cfg)
    assert res.falt["plats"]["utfall"] == "kan_inte_avgöra"
    assert res.alla_stammer is False


def test_unknown_id_suggestion_dropped(cfg):
    fel = {"utfall": "stämmer_inte"}
    res = v.parse_verdict(_svar(cfg, handelse={**fel, "forslag": "okänt-id"}), SIDA, cfg)
    assert "handelse" not in res.forslag
    giltigt = cfg.handelser[0].id
    res = v.parse_verdict(_svar(cfg, handelse={**fel, "forslag": giltigt}), SIDA, cfg)
    assert res.forslag["handelse"] == giltigt


def test_time_and_place_suggestions(cfg):
    fel = {"utfall": "stämmer_inte"}
    plats = next(iter(v.place_catalog(cfg)))
    res = v.parse_verdict(
        _svar(cfg, tid={**fel, "forslag": "23:21"}, plats={**fel, "forslag": plats}), SIDA, cfg)
    assert res.forslag == {"tid": "23:21", "plats": plats}
    res = v.parse_verdict(_svar(cfg, tid={**fel, "forslag": "kvart över elva"}), SIDA, cfg)
    assert "tid" not in res.forslag


def test_invalid_json_raises_page_error(cfg):
    with pytest.raises(LlmPageError):
        v.parse_verdict("inget json", SIDA, cfg)
    with pytest.raises(LlmPageError):
        v.parse_verdict('{"falt": {"tid": {}}}', SIDA, cfg)
    # Djup nästling ger RecursionError, inte JSONDecodeError, i Python 3.11.
    with pytest.raises(LlmPageError):
        v.parse_verdict('{"a":' * 5000 + "}", SIDA, cfg)


def test_prompt_contains_schema_and_catalogs(cfg):
    prompt = v.build_prompt({"id": "x", "utdrag": "u"}, SIDA, cfg)
    assert json.dumps(cfg.kontroll["schema"], ensure_ascii=False) in prompt
    assert all(h.id in prompt for h in cfg.handelser)
    assert all(pid in prompt for pid in v.place_catalog(cfg))
    assert SIDA in prompt


def test_prompt_sends_only_allowlisted_observation_fields(cfg):
    row = {
        "id": "obs-hemligt-123", "status": "ogranskad", "granskad_at": "2026-12-01T10:00",
        "tid_fran": "23:21", "tid_till": "23:22", "tid_text": "kl 23.21",
        "osakerhet": "låg", "utdrag": "såg en man vid Sveavägen",
        "plats_ra": "Sveav.", "plats": {"id": "sveavagen", "namn": "Sveavägen", "lat": 1.0},
        "handelse": {"id": "mordet", "namn": "Mordet på Olof Palme", "ordning": 3},
        "vittne": {"id": "vitt-77", "namn": "Hemlig Vittne", "roll": "granne"},
        "stem": "stam-hemlig", "sida": 4,
        "observerade": [{"id": "p-9", "beskrivning": "en lång man",
                         "signalement": [{"id": "e-1", "typ": "längd", "varde_text": "lång",
                                          "min": None, "max": None, "enhet": None}],
                         "kan_vara": [{"id": "n-1", "namn": "Kandidat", "status": "ogranskad"}]}],
        "samma_uppgift": ["obs-annan"],
    }
    prompt = v.build_prompt(row, SIDA, cfg)
    obs = prompt.split("Observation att kontrollera:\n")[1].split("\n\nSidtext:")[0]
    for hemligt in ("obs-hemligt-123", "granskad_at", "kan_vara", "Kandidat", "vitt-77",
                    "stam-hemlig", "p-9", "obs-annan", '"status"'):
        assert hemligt not in obs
    for synligt in ("såg en man vid Sveavägen", "23:21", "Mordet på Olof Palme",
                    "en lång man", "Sveavägen"):
        assert synligt in obs


@pytest.mark.parametrize("andra", ["fyra", "extra"])
def test_wrong_field_set_raises(cfg, andra):
    falt = json.loads(_svar(cfg))["falt"]
    if andra == "fyra":
        del falt["signalement"]
    else:
        falt["extra"] = falt["tid"]
    with pytest.raises(LlmPageError):
        v.parse_verdict(json.dumps({"falt": falt}), SIDA, cfg)


def test_empty_quote_is_undecidable(cfg):
    res = v.parse_verdict(_svar(cfg, tid={"citat": ""}), SIDA, cfg)
    assert res.falt["tid"]["utfall"] == "kan_inte_avgöra"
    assert res.alla_stammer is False


def test_quote_inside_longer_word_is_undecidable(cfg):
    # "Sveav" och "ma" står bara inuti längre ord, inte som egna ord.
    for citat in ("ma", "Sveav"):
        res = v.parse_verdict(_svar(cfg, tid={"citat": citat}), SIDA, cfg)
        assert res.falt["tid"]["utfall"] == "kan_inte_avgöra"


def test_kontroll_schema_must_have_the_five_fields(tmp_path):
    import shutil

    from ontologi.config import ROOT

    shutil.copytree(ROOT / "data", tmp_path / "data")
    sokvag = tmp_path / "data" / "ontologi" / "kontroll.json"
    k = json.loads(sokvag.read_text(encoding="utf-8"))
    del k["schema"]["falt"]["signalement"]
    sokvag.write_text(json.dumps(k), encoding="utf-8")
    with pytest.raises(ValueError, match="kontroll.json"):
        load_config(tmp_path)
