"""Språk och poäng per sida (``page_quality``)."""

from __future__ import annotations

import pytest

import page_quality as pq

SWEDISH = ("Vittnet uppger att han såg mannen springa från platsen och att det var mörkt när "
           "polisen kom till korsningen efter att skotten hade fallit.")
ENGLISH = ("The witness said that he had seen the man at the corner and that it was dark when "
           "the police arrived at the scene after the shots had been fired.")
GERMAN = ("Der Zeuge hat den Mann an der Ecke gesehen und es war dunkel als die Polizei mit "
          "dem Wagen kam und sich auf den Weg zu der Kirche machte.")


@pytest.fixture
def dictionary(monkeypatch):
    """Ordlista där allt utom ``bad`` är känt; samlar språken som efterfrågas."""
    class Dictionary:
        bad: set[str] = set()
        languages: list = []

    fake = Dictionary()
    fake.languages = []

    def known(words, language):
        fake.languages.append(language)
        return set(words) - fake.bad

    monkeypatch.setattr(pq, "known_words", known)
    return fake


@pytest.mark.parametrize("text, language", [
    (SWEDISH, "sv"), (ENGLISH, "en"), (GERMAN, "de"),
    ("Kort text", None),
    ("ORMGATAN 4 LUND " * 10, None),  # listor saknar småord
])
def test_language(text, language) -> None:
    assert pq.detect_language(text) == language


def test_dates_numbers_and_abbreviations_do_not_lower_the_score(dictionary) -> None:
    form = "EAD2501 86-03-01 kl 23.21 tel 08-7694100 krinsp KK1 DH-15683-01 ca 14.30 nr 12 "

    assert pq.score_page(form * 3 + SWEDISH)["score"] == 100


def test_list_without_prose_is_scored_without_its_numbers() -> None:
    rows = "\n".join(f"{9968 + n} 18 1997-03-{n:02d} OMREG FRÅN Y{8953 + n}" for n in range(1, 9))

    from quality import score_text
    assert pq.score_page(rows)["score"] > score_text(rows, use_hunspell=False)["score"]


def test_unknown_words_lower_the_score(dictionary) -> None:
    """Regression: "illa underhaltet av ronno hansone" fick godkänd poäng."""
    words = pq.judged_words(SWEDISH)
    dictionary.bad = set(words[::3])

    result = pq.score_page(SWEDISH)

    assert result["score"] < 70
    assert result["known_words"] == pytest.approx(
        sum(w not in dictionary.bad for w in words) / len(words), abs=0.001)


def test_words_are_checked_against_the_language_of_the_page(dictionary) -> None:
    assert pq.score_page(ENGLISH)["language"] == "en"
    assert dictionary.languages == ["en"]


def test_names_are_not_judged() -> None:
    assert "Enerstra" not in pq.judged_words("Alf Enerstra kom till Stockholm")


@pytest.mark.parametrize("loop", ["of the state " * 20, "COLLA " * 40])
def test_invented_loops_get_a_low_score(loop, dictionary) -> None:
    result = pq.score_page(SWEDISH + " " + loop)

    assert result["score"] < 50
    assert result["loop_share"] > 0.3


@pytest.mark.parametrize("text", [
    SWEDISH, "[MASKAD] " * 60, "JS: [MASKAD] RA: [MASKAD] " * 4 + SWEDISH,
    " ".join(f"{n} 00 1994-08-05 VAKANT" for n in range(40)),
])
def test_masks_and_numbered_lists_are_not_loops(text) -> None:
    assert pq.loop_share(text) == 0


def test_fully_masked_page_is_an_image_page() -> None:
    assert pq.is_image_page("[MASKAD] " * 20)
    assert not pq.is_image_page(SWEDISH)


def test_without_dictionary_the_character_score_is_used(monkeypatch) -> None:
    monkeypatch.setattr(pq, "known_words", lambda words, language: None)

    result = pq.score_page(SWEDISH)

    assert result["known_words"] is None
    assert result["score"] > 70


@pytest.mark.skipif(pq._extract_wordlist("en") is None, reason="Tesseracts verktyg krävs")
def test_foreign_wordlist_comes_from_the_tesseract_model() -> None:
    known = pq._known_in({"witness", "scene", "xqzzt"}, "en")

    assert known == {"witness", "scene"}


def test_page_scores_and_language_are_stored(tmp_path, monkeypatch, dictionary) -> None:
    import json

    import db as state_db
    from quality import run_quality

    monkeypatch.setenv("STATE_DB", str(tmp_path / "state.db"))
    text = tmp_path / "text"
    text.mkdir()
    (text / "doc.txt").write_text(f"{ENGLISH}\f{'[MASKAD] ' * 20}\f", encoding="utf-8")

    run_quality(top=None, limit=None, per_page=True, text_dir=text, files_dir=tmp_path,
                rebuild=False, files_from=None)

    conn = state_db.connect()
    rows = conn.execute("SELECT score, image_page, payload FROM quality_pages "
                        "ORDER BY page_num").fetchall()
    conn.close()
    assert (rows[0]["score"], json.loads(rows[0]["payload"])["language"]) == (100, "en")
    assert [r["image_page"] for r in rows] == [0, 1, 1]
