"""Tester för källtextkomponenten (utdrag, HTML och PDF-uppslag)."""
from __future__ import annotations

from ontologi.source_view import excerpt, excerpt_html, markdown_text, pdf_for_stem


def test_excerpt_html_is_single_block_without_newlines():
    page = "a\n\n**x**\n\n# h\n\n    kod\r\nslut"
    html_ = excerpt_html(excerpt(page, "slut"))
    assert "\n" not in html_ and "\r" not in html_
    assert "<br><br>" in html_ and "**x**" in html_ and "# h" in html_
    assert html_.startswith("<div ") and html_.endswith("</div>")
    assert html_.count("<div") == 1 and html_.count("</div>") == 1
    assert "    kod" in html_ and "<mark>slut</mark>" in html_


def test_markdown_text_escapes_specials():
    assert markdown_text("a*b_c[d]#e`f$g\\h") == "a\\*b\\_c\\[d\\]\\#e\\`f\\$g\\\\h"
    assert markdown_text("a~b<c>d|e") == "a\\~b\\<c\\>d\\|e"
    # Listor och citat i början av en rad blir vanlig text.
    assert markdown_text("1. första\n- punkt\n+ plus\n> citat\n  12) tolv") == (
        "1\\. första\n\\- punkt\n\\+ plus\n\\> citat\n  12\\) tolv")
    # Mitt i en rad lämnas bindestreck och siffror orörda.
    assert markdown_text("Sveavägen 1. Klockan 23-24 + 1") == "Sveavägen 1. Klockan 23-24 + 1"


def test_excerpt_splits_around_hit():
    u = excerpt("a\nParet lämnade bostaden\nb", "paret lämnade")
    assert (u.fore, u.traff, u.efter, u.hittad) == ("a\n", "Paret lämnade", " bostaden\nb", True)


def test_excerpt_not_found_keeps_whole_page():
    u = excerpt("hela sidan", "saknas")
    assert u.fore == "hela sidan" and not u.hittad
    assert u.traff == "" and u.efter == ""


def test_excerpt_html_escapes_archive_text():
    html_ = excerpt_html(excerpt("<b>1 $ & 2 $</b> **fet** träff", "träff"))
    assert "<b>" not in html_ and "&lt;b&gt;" in html_
    assert "$" not in html_ and "&#36;" in html_
    assert "<mark>träff</mark>" in html_ and "**fet**" in html_
    assert 'class="palme-source"' in html_ and "white-space: pre-wrap" in html_


def test_excerpt_html_without_hit_has_no_mark():
    html_ = excerpt_html(excerpt("ingen träff här", ""))
    assert "<mark>" not in html_ and "ingen träff här" in html_


def test_pdf_for_stem_exact_match(tmp_path):
    (tmp_path / "downloaded" / "files").mkdir(parents=True)
    (tmp_path / "downloaded" / "wpu_files").mkdir(parents=True)
    a = tmp_path / "downloaded" / "files" / "doc A.pdf"
    b = tmp_path / "downloaded" / "wpu_files" / "doc B.pdf"
    a.write_bytes(b"%PDF")
    b.write_bytes(b"%PDF")
    assert pdf_for_stem("doc A", tmp_path) == a
    assert pdf_for_stem("doc B", tmp_path) == b


def test_pdf_for_stem_rejects_traversal_and_missing(tmp_path):
    (tmp_path / "downloaded" / "files").mkdir(parents=True)
    (tmp_path / "downloaded" / "secret.pdf").write_bytes(b"%PDF")
    assert pdf_for_stem("../secret", tmp_path) is None
    assert pdf_for_stem("saknas", tmp_path) is None
    assert pdf_for_stem("", tmp_path) is None


def test_pdf_for_stem_prefers_ocr_copy(tmp_path):
    for parts in (("generated", "ocr"), ("downloaded", "files")):
        tmp_path.joinpath(*parts).mkdir(parents=True)
        tmp_path.joinpath(*parts, "doc.pdf").write_bytes(b"%PDF")
    (tmp_path / "downloaded" / "files" / "bara.pdf").write_bytes(b"%PDF")
    assert pdf_for_stem("doc", tmp_path) == tmp_path / "generated" / "ocr" / "doc.pdf"
    assert pdf_for_stem("bara", tmp_path) == tmp_path / "downloaded" / "files" / "bara.pdf"


def test_names_are_marked_inside_and_outside_the_quote():
    from ontologi.source_view import namn_monster, namn_rader

    monster = namn_monster(["S. Engström"])
    page = "Vittnet Engström sa\nengströms bil\nStig ENGSTRÖM gick"
    html_ = excerpt_html(excerpt(page, "Stig ENGSTRÖM gick"), monster)
    assert html_.count('class="palme-namn"') == 2  # inte "engströms", inte initialen
    assert 'Stig <mark class="palme-namn">ENGSTRÖM</mark> gick</span>' in html_
    assert namn_rader(page, monster) == [1, 3]
    assert namn_monster(["S.", ""]) is None


def test_context_keeps_lines_around_hit_and_marks_cuts():
    from ontologi.source_view import sammanhang

    page = "\n".join(f"rad {i}" for i in range(1, 31))
    kort, klippt = sammanhang(excerpt(page, "rad 15"), 2)
    assert klippt and kort.hittad and kort.traff == "rad 15"
    assert kort.fore == "…\nrad 13\nrad 14\n" and kort.efter == "\nrad 16\nrad 17\n…"
    hel, klippt = sammanhang(excerpt("a\nträff\nb", "träff"), 2)
    assert not klippt and hel.fore == "a\n" and hel.efter == "\nb"


def test_name_is_yellow_and_quote_is_discreet_when_a_name_is_given():
    from ontologi.source_view import namn_monster

    u = excerpt("Viktor Okman sa att flickorna pekade, Okman gick", "flickorna pekade, Okman")
    html_ = excerpt_html(u, namn_monster(["Viktor Okman"]))
    assert html_.count('<mark class="palme-namn">') == 3
    assert html_.count("<mark") == 3  # citatet är inte gult
    assert html_.count("Iakttagelsen") == 1 and 'class="palme-iakttagelse"' in html_
    # Övriga vyer har inget namn: där är citatet fortsatt gult.
    assert "<mark>flickorna pekade, Okman</mark>" in excerpt_html(u)
