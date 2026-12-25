from search_workbench import (
    group_by_document,
    marked_excerpt,
    match_reason,
    spelling_variants,
    title_matches,
)


def test_marked_excerpt_centres_on_first_query_word_and_escapes() -> None:
    hit = {"text": "x" * 20 + " ord" * 200 + " <b>Tunnelgatan</b> slut"}

    out = marked_excerpt(hit, "mannen på tunnelgatan", max_chars=120)

    assert "&lt;b&gt;<mark>Tunnelgatan</mark>&lt;/b&gt;" in out
    assert out.startswith("…")
    assert len(out) < 220


def test_marked_excerpt_ignores_short_words_and_marks_inflections() -> None:
    out = marked_excerpt({"text": "En man på gatan såg vittnets bil"}, "på vittne")

    assert out == "En man på gatan såg <mark>vittne</mark>ts bil"


def test_marked_excerpt_without_match_starts_from_the_beginning() -> None:
    assert marked_excerpt({"text": "Första raden"}, "saknas") == "Första raden"


def test_spelling_variants_come_from_the_archives_own_words() -> None:
    labels = ["Förhör med Lars Jeppsson", "Lars Jeppson", "Jeppe", "Nr 1322 och 132"]

    assert spelling_variants("jeppson", labels) == ["jeppsson"]
    assert spelling_variants("Jeppsson 132", labels) == ["jeppson"]
    assert spelling_variants("Lars", labels) == []


def test_title_matches_ignore_doubled_letters_but_not_digits() -> None:
    labels = {"a": "Förhör med Lars Jeppsson", "b": "Lars Jeppson 1986", "c": "Nr 1322"}

    assert title_matches("jeppson lars", labels) == ["a", "b"]
    assert title_matches("132", labels) == ["c"]
    assert title_matches("13222", labels) == []


def _hit(stem: str, page: int, text: str = "", also: list | None = None) -> dict:
    return {"source": f"{stem}.txt", "page": page, "text": text, "also_in": also or []}


def test_group_by_document_lists_each_document_once_with_double_matches_first() -> None:
    hits = [_hit("text", 1), _hit("bada", 4), _hit("text", 9)]

    docs = group_by_document(hits, ["titel", "bada"])

    assert [d["stem"] for d in docs] == ["bada", "text", "titel"]
    assert [h["page"] for h in docs[1]["hits"]] == [1, 9]
    assert [d["in_title"] for d in docs] == [True, False, True]


def test_group_by_document_skips_titles_already_shown_as_a_copy() -> None:
    hits = [_hit("a", 1, also=[{"source": "kopia.txt", "page": 1}])]

    assert [d["stem"] for d in group_by_document(hits, ["kopia"])] == ["a"]


def test_match_reason_tells_why_a_document_is_listed() -> None:
    word, other = _hit("a", 1, "Lars Jeppsson såg"), _hit("a", 1, "någon annan")
    q = "jeppson jeppsson"

    assert match_reason({"in_title": True, "hits": [word]}, q) == "Träff i titel och text"
    assert match_reason({"in_title": True, "hits": []}, q) == "Träff i titeln"
    assert match_reason({"in_title": False, "hits": [other, word]}, q) == "Träff i texten"
    assert match_reason({"in_title": False, "hits": [other]}, q) == (
        "Liknande innehåll, sökordet finns inte i avsnittet")


def test_group_by_document_shows_each_page_once() -> None:
    docs = group_by_document([_hit("a", 58, "första"), _hit("a", 58, "andra"), _hit("a", 71)], [])

    assert [(h["page"], h["text"]) for h in docs[0]["hits"]] == [(58, "första"), (71, "")]


def test_machine_translation_is_always_marked_in_the_excerpt() -> None:
    text = "[Maskinöversatt från engelska] " + "ord " * 200 + "Tunnelgatan"

    out = marked_excerpt({"text": text}, "tunnelgatan", max_chars=120)

    assert out.startswith("[Maskinöversatt från engelska] …")
    assert "<mark>Tunnelgatan</mark>" in out
