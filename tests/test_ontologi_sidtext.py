"""Tester för sidtext och citatmatchning."""

from ontologi.sidtext import find_citat, page_text, split_pages


def test_find_citat_is_case_and_whitespace_insensitive():
    page = "Han sade att\n  Paret LÄMNADE   bostaden vid kvart i nio."
    s, e = find_citat(page, "paret lämnade bostaden")
    assert page[s:e] == "Paret LÄMNADE   bostaden"


def test_find_citat_spans_line_breaks():
    page = "gick ut genom\nporten och\nvidare"
    s, e = find_citat(page, "genom porten och")
    assert page[s:e] == "genom\nporten och"


def test_find_citat_missing_returns_none():
    assert find_citat("helt annan text", "paret lämnade") is None
    assert find_citat("text", "   ") is None


def test_find_citat_handles_lowercase_length_change():
    page = "Han reste till İstanbul  igen"
    s, e = find_citat(page, "İstanbul igen")
    assert page[s:e] == "İstanbul  igen"
    page = "a İ b"
    s, e = find_citat(page, "a İ b")
    assert page[s:e] == "a İ b"
    page = "İstanbul  resa"
    s, e = find_citat(page, "resa")
    assert page[s:e] == "resa"


def test_find_citat_leading_and_mixed_whitespace():
    page = "  \n\t Ett  \n zwei\t\tdrei  "
    s, e = find_citat(page, "ett zwei drei")
    assert page[s:e] == "Ett  \n zwei\t\tdrei"


def test_page_text_reads_nth_page(tmp_path):
    (tmp_path / "S.txt").write_text("ett\fTVÅ\f", encoding="utf-8")
    assert page_text("S", 2, tmp_path) == "TVÅ"
    assert page_text("S", 3, tmp_path) is None
    assert page_text("S", 0, tmp_path) is None
    assert page_text("saknas", 1, tmp_path) is None
    assert page_text("../S", 1, tmp_path) is None
    assert page_text("a/S", 1, tmp_path) is None


def test_split_pages_drops_empty_tail():
    assert split_pages("a\fb\f") == ["a", "b"]
