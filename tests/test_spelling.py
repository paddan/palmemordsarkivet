"""Troliga felstavningar: urval, sökbarhet och att texten aldrig ändras."""
from __future__ import annotations

import lancedb
import pytest

import spelling

KNOWN = {"polismannen", "telefon", "vagnen", "vapnet", "gick", "sammen"}
FIXES = {"polissannen": "polismannen", "telelon": "telefon"}


@pytest.fixture
def dictionary(monkeypatch):
    monkeypatch.setattr(spelling, "known_words", lambda words, lang: (
        {w for w in words if w in KNOWN - {"sammen"}} if lang == "sv"
        else {w for w in words if w == "sammen"}))


def _build(*texts: str) -> dict[str, str]:
    return spelling.build_corrections(list(texts))


def test_rare_unknown_word_gets_the_one_common_neighbour(dictionary) -> None:
    assert _build("polismannen " * 40 + "polissannen") == {"polissannen": "polismannen"}


@pytest.mark.parametrize("texts", [
    ("polismannen " * 5 + "polissannen",),                      # förslaget är för ovanligt
    ("polismannen " * 40 + "polissannen " * 10,),               # ordet är för vanligt
    ("vagnen " * 40 + "vapnet " * 40 + "vagnet",),              # två rimliga förslag
    ("polismannen " * 40 + "Polissannen Polissannen polissannen",),  # oftast ett namn
    ("polismannen " * 40 + "Polissannen",),                     # bara som namn
])
def test_uncertain_words_get_no_suggestion(dictionary, texts) -> None:
    assert _build(*texts) == {}


def test_words_in_other_languages_are_left_alone(dictionary, monkeypatch) -> None:
    monkeypatch.setitem(globals(), "KNOWN", KNOWN | {"samman"})
    assert _build("samman " * 40 + "sammen") == {}


def test_without_dictionary_nothing_is_suggested(monkeypatch) -> None:
    monkeypatch.setattr(spelling, "known_words", lambda words, lang: None)
    assert _build("polismannen " * 40 + "polissannen") == {}


def test_only_lowercase_whole_words_are_found() -> None:
    text = "polissannen Telelon telelonen telelon"
    assert [(text[a:b], s) for a, b, s in spelling.misspelled(text, FIXES)] == [
        ("polissannen", "polismannen"), ("telelon", "telefon")]


def test_corrections_survive_saving(tmp_path) -> None:
    path = tmp_path / "x" / "spelling.json"
    assert spelling.load_corrections(path) == {}
    spelling.save_corrections(path, FIXES)
    assert spelling.load_corrections(path) == FIXES
    path.write_text("trasig", encoding="utf-8")
    assert spelling.load_corrections(path) == {}


# --- Tabellen med rättad söktext --------------------------------------------------

def _chunk(source: str, text: str, idx: int = 0) -> dict:
    return {"vector": [1.0, 0.0], "text": text, "source": source, "page": 1, "chunk_idx": idx,
            "mtime": 0.0, "nr": "1", "titel": source}


def test_misspelled_chunk_is_found_with_its_text_unchanged(tmp_path) -> None:
    import ask

    base = lancedb.connect(str(tmp_path / "db"))
    table = base.create_table("chunks", [
        _chunk("a.txt", "Den andra polissannen stod utanför bilen"),
        _chunk("b.txt", "Den andra mannen stod utanför bilen"),
        _chunk("c.txt", "The polissannen was standing on the street and he had been there with the "
                        "others for a long time when it was over and they were gone")])
    spelling.refresh_table(base, table, FIXES)

    corrected = spelling.open_table(base)
    assert corrected.count_rows() == 1
    hits = ask.search_misspelled(corrected, "polismannen", 5)
    assert [(h["source"], h["text"], h["misspelled"]) for h in hits] == [
        ("a.txt", "Den andra polissannen stod utanför bilen", {"polissannen": "polismannen"})]
    assert ask.search_misspelled(corrected, "polismannen", 5, where="source = 'b.txt'") == []


def test_quoted_phrase_finds_corrected_text(tmp_path) -> None:
    import ask

    base = lancedb.connect(str(tmp_path / "db"))
    table = base.create_table("chunks", [_chunk("a.txt", "Den andra polissannen stod där"),
                                         _chunk("b.txt", "En polissannen, den andra, stod där")])
    spelling.refresh_table(base, table, FIXES)
    corrected = spelling.open_table(base)
    hits = ask.search_misspelled(corrected, '"andra polismannen" "finns inte"', 5)
    assert [h["source"] for h in hits] == ["a.txt"]


def test_single_document_can_be_refreshed(tmp_path) -> None:
    base = lancedb.connect(str(tmp_path / "db"))
    table = base.create_table("chunks", [_chunk("a.txt", "en polissannen här"),
                                         _chunk("b.txt", "en telelon här")])
    spelling.refresh_table(base, table, FIXES)
    table.delete("source = 'a.txt'")
    table.add([_chunk("a.txt", "en polismannen här")])
    spelling.refresh_table(base, table, FIXES, sources=["a.txt"])
    rows = spelling.open_table(base).search().select(["source"]).limit(9).to_list()
    assert [r["source"] for r in rows] == ["b.txt"]


def test_missing_table_is_none(tmp_path) -> None:
    assert spelling.open_table(lancedb.connect(str(tmp_path / "db"))) is None


# --- Visningen ----------------------------------------------------------------------

def test_reader_hint_keeps_the_text_and_the_search_mark() -> None:
    import re

    import page_review

    text = "<b> polissannen ringde telelon"
    out = page_review.page_text_html(text, "ringde", FIXES)
    assert '<span class="palme-stavning" title="Kan vara: polismannen">polissannen</span>' in out
    assert "<mark>ringde</mark>" in out
    assert re.sub(r"</?(?:span|mark)[^>]*>", "", out) == "&lt;b&gt; polissannen ringde telelon"
    assert "<mark>polissannen</mark>" in page_review.page_text_html(text, "polissannen", FIXES)


def test_search_hit_tells_which_misspelling_matched() -> None:
    from search_workbench import marked_excerpt, match_reason

    hit = {"source": "a.txt", "page": 1, "text": "Den andra polissannen",
           "misspelled": {"polissannen": "polismannen"}}
    doc = {"stem": "a", "in_title": False, "hits": [hit]}
    assert marked_excerpt(hit, "polismannen") == "Den andra <mark>polissannen</mark>"
    assert match_reason(doc, "polismannen") == "Träff på trolig felstavning: polissannen"
    assert "Liknande" in match_reason(doc, "telefon")


def test_misspelling_only_counts_when_it_matches_the_question(tmp_path) -> None:
    import ask

    base = lancedb.connect(str(tmp_path / "db"))
    table = base.create_table("chunks", [_chunk("a.txt", "bilen stod vid en telelon")])
    spelling.refresh_table(base, table, FIXES)
    corrected = spelling.open_table(base)
    assert ask.search_misspelled(corrected, "bilen", 5) == []
    assert len(ask.search_misspelled(corrected, "Telefon vid bilen?", 5)) == 1
    assert ask.search_misspelled(corrected, "'?", 5) == []
