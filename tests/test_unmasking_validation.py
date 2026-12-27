"""Tester för prompt, JSON-tolkning och beläggvalidering vid omaskning."""

from __future__ import annotations

import json

import pytest

from unmasking.validation import (
    KATEGORIER,
    MAX_FORSLAG,
    MAX_VARDE_CHARS,
    PROMPT_VERSION,
    SAKERHETER,
    UnmaskFormatError,
    build_user_prompt,
    parse_response,
    validate_response,
)

TARGET = {
    "pdf_stem": "A",
    "page_num": 1,
    "mask_index": 0,
    "page_hash": "h",
    "context_before": "namn ",
    "context_after": " datum",
}
PAGES = {
    ("B", 1): "Per Lindqvist var ordförande i klubben 1986.",
    ("B", 2): "En helt annan sida om klubben.",
    ("A", 1): "namn [MASKAD] datum",
}


def _lookup(stem: str, page: int, text_dir) -> str | None:
    return PAGES.get((stem, page))


def _belagg(**kw) -> dict:
    base = {"typ": "arkiv", "source": "B.txt", "sida": 1, "citat": "Per Lindqvist var ordförande"}
    base.update(kw)
    return base


def _forslag(varde: str = "Per Lindqvist", belagg: list | None = None) -> dict:
    return {
        "varde": varde,
        "kategori": "namn",
        "sakerhet": "hog",
        "motivering": "Samma klubb nämns på en annan sida.",
        "belagg": [_belagg()] if belagg is None else belagg,
    }


def _validate(data: dict, *, web_urls: set[str] | None = None):
    return validate_response(
        data, target=TARGET, text_dir=None, web_urls=web_urls or set(),
        page_lookup=_lookup,
    )


def test_constants_have_spec_values():
    assert PROMPT_VERSION == 2
    assert MAX_VARDE_CHARS == 300
    assert MAX_FORSLAG == 3
    assert KATEGORIER == ("namn", "adress", "telefon", "personnummer", "datum",
                          "organisation", "annat")
    assert SAKERHETER == ("hog", "medel", "lag")


def test_system_prompt_and_user_prompt_state_the_rules_and_mark_target():
    from unmasking.validation import SYSTEM_PROMPT

    assert "belägg" in SYSTEM_PROMPT
    assert "[MASKAD]" in SYSTEM_PROMPT
    assert "JSON" in SYSTEM_PROMPT
    prompt = build_user_prompt(TARGET, "namn [MASKAD] datum", {"titel": "Förhör 281"})
    assert "Förhör 281" in prompt
    assert "MÅL 0" in prompt
    assert "[[MÅL 0: [MASKAD]]]" in prompt
    assert "namn " in prompt and " datum" in prompt


def test_parse_response_accepts_fenced_json_and_rejects_missing_forslag():
    raw = 'Här är svaret:\n```json\n{"forslag": [], "inga_forslag_skal": "inget"}\n```'
    parsed = parse_response(raw)
    assert parsed == {"forslag": [], "inga_forslag_skal": "inget"}
    assert parse_response('{"forslag": [{"varde": "x"}]}')["forslag"][0]["varde"] == "x"
    for bad in ("inte json", '{"fel": 1}', '{"forslag": "inte en lista"}', "[]"):
        with pytest.raises(UnmaskFormatError):
            parse_response(bad)


def test_validate_accepts_valid_archive_and_web_evidence():
    data = {"forslag": [_forslag(belagg=[
        _belagg(),
        {"typ": "webb", "url": "https://example.se/a", "titel": "Titel", "utdrag": "Utdrag"},
    ])]}
    suggestions, reason = _validate(data, web_urls={"https://example.se/a"})
    assert reason == ""
    assert len(suggestions) == 1
    assert suggestions[0]["varde"] == "Per Lindqvist"
    assert [e["typ"] for e in suggestions[0]["evidence"]] == ["arkiv", "webb"]
    assert suggestions[0]["evidence"][0]["source"] == "B.txt"
    assert suggestions[0]["evidence"][1]["url"] == "https://example.se/a"


def test_validate_drops_same_page_fabricated_wpu_and_unreturned_evidence():
    bad = [
        _belagg(source="A.txt", sida=1, citat="namn [MASKAD] datum"),  # samma sida som målet
        _belagg(citat="Per Lindqvist var kassör"),                    # står inte på sidan
        _belagg(source="../B.txt"),
        {"typ": "webb", "url": "https://wpu.nu/x", "titel": "kopia", "utdrag": "x"},
        {"typ": "webb", "url": "https://example.se/pahittad", "titel": "x", "utdrag": "x"},
    ]
    suggestions, reason = _validate({"forslag": [_forslag(belagg=bad)]},
                                    web_urls={"https://wpu.nu/x"})
    assert suggestions == []
    assert reason

    mixed, _ = _validate({"forslag": [_forslag(belagg=[
        _belagg(citat="Per Lindqvist var kassör"),
        _belagg(),
        {"typ": "webb", "url": "https://example.se/a", "titel": "T", "utdrag": "U"},
        {"typ": "webb", "url": "https://example.se/pahittad", "titel": "T", "utdrag": "U"},
    ])]}, web_urls={"https://example.se/a"})
    assert len(mixed) == 1
    assert [e["typ"] for e in mixed[0]["evidence"]] == ["arkiv", "webb"]
    assert mixed[0]["evidence"][0]["citat"] == "Per Lindqvist var ordförande"
    assert mixed[0]["evidence"][1]["url"] == "https://example.se/a"


def test_validate_rejects_placeholder_empty_too_long_and_invalid_enum():
    bad_values = ["", "   ", "[MASKAD]", "NN", "okänd", "x" * (MAX_VARDE_CHARS + 1)]
    for value in bad_values:
        suggestions, reason = _validate({"forslag": [_forslag(varde=value)]})
        assert suggestions == [], value
        assert reason
    for field, value in (("kategori", "okänd"), ("sakerhet", "mycket")):
        item = _forslag()
        item[field] = value
        suggestions, _ = _validate({"forslag": [item]})
        assert suggestions == []
    item = _forslag()
    item["motivering"] = "  "
    assert _validate({"forslag": [item]})[0] == []


def test_validate_dedupes_and_caps_at_three_and_uses_reason():
    duplicates = {"forslag": [
        _forslag("Per Lindqvist"),
        _forslag(" per   lindqvist "),
    ]}
    suggestions, _ = _validate(duplicates)
    assert [s["varde"] for s in suggestions] == ["Per Lindqvist"]

    many = {"forslag": [_forslag(f"Namn {n}") for n in range(4)]}
    suggestions, _ = _validate(many)
    assert len(suggestions) == MAX_FORSLAG

    empty, reason = _validate({"forslag": [], "inga_forslag_skal": "Inget stöd i materialet."})
    assert empty == []
    assert reason == "Inget stöd i materialet."
    empty2, reason2 = _validate({"forslag": []})
    assert empty2 == [] and reason2
    no_evidence, reason3 = _validate({"forslag": [_forslag(belagg=[])]})
    assert no_evidence == [] and reason3


def test_parse_and_validate_do_not_need_json_roundtrip():
    raw = json.dumps({"forslag": [_forslag()]}, ensure_ascii=False)
    suggestions, _ = _validate(parse_response(raw))
    assert suggestions[0]["varde"] == "Per Lindqvist"

def test_only_a_reason_counts_as_no_suggestions():
    from unmasking.validation import format_error, parse_response

    assert parse_response('{"inga_forslag_skal": "inget stöd"}') == {
        "forslag": [], "inga_forslag_skal": "inget stöd"}
    assert format_error('{"inga_forslag_skal": ""}') is not None
    assert format_error('{"inga_forslag_skal": "x", "forslag": "Per"}') is not None


def test_prompt_shows_a_valid_answer_without_suggestions():
    from unmasking.validation import EMPTY_EXAMPLE, SYSTEM_PROMPT, parse_response

    assert EMPTY_EXAMPLE in SYSTEM_PROMPT
    assert parse_response(EMPTY_EXAMPLE)["forslag"] == []
