"""Tester för citations — uppslag och länkning av [Nr X, sida Y]-citat."""

from __future__ import annotations

from pathlib import Path

from citations import (
    CITE_RE,
    build_nr_to_pdf,
    extract_cited_sources,
    linkify_citations,
    resolve_nr_all,
)


def _mapping(tmp_path: Path, names: list[str]) -> dict[str, Path]:
    """Bygg en nr→PDF-mapping från riktiga filer i en tmp-katalog."""
    d = tmp_path / "downloaded" / "files"
    d.mkdir(parents=True, exist_ok=True)
    for name in names:
        (d / f"{name}.pdf").write_bytes(b"%PDF")
    return build_nr_to_pdf(tmp_path)


# ---------------------------------------------------------------------------
# CITE_RE
# ---------------------------------------------------------------------------

def test_cite_re_matches_simple_and_dotted_nr() -> None:
    assert CITE_RE.search("[Nr 281, sida 4]").group(1) == "281"
    assert CITE_RE.search("Nr 1322.7, sida 12").group(1) == "1322.7"
    assert CITE_RE.search("[Nr 281,10, sida 1]").group(1) == "281,10"


def test_cite_re_matches_reference_without_page() -> None:
    """Modellen citerar ibland hela filen, utan sida."""
    assert CITE_RE.search("[Nr 582.1]").group("ref") == "582.1"
    assert CITE_RE.search('[Nr 582.1, "Samtliga erkännanden"]').group("ref") == "582.1"


# ---------------------------------------------------------------------------
# build_nr_to_pdf / resolve_nr_all
# ---------------------------------------------------------------------------

def test_build_nr_to_pdf_uses_first_name_field(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, ["281 — Förhör — 2022 — D-1 — 2"])
    assert "281" in mapping


def test_build_nr_to_pdf_registers_wpu_prefix_alias(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, ["Pol-1986_-_total_version_nr_0 — x"])
    assert "Pol-1986" in mapping
    assert "Pol-1986_-_total_version_nr_0" in mapping


def test_resolve_exact_match(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, ["281 — Titel"])
    assert [p.stem for p in resolve_nr_all("281", mapping)] == ["281 — Titel"]


def test_resolve_prefix_fallback_for_truncated_nr(tmp_path: Path) -> None:
    """Modellen klipper ofta titelsuffixet — prefix-matchning ska hitta filen."""
    mapping = _mapping(tmp_path, ["Pol-1986-EA9982-00-B_Förhör-Jan — x"])
    hits = resolve_nr_all("Pol-1986-EA9982-00-B", mapping)
    assert len(hits) == 1


def test_resolve_prefix_does_not_match_longer_nr(tmp_path: Path) -> None:
    """'28' får inte prefix-matcha '281' (nästa tecken är alfanumeriskt)."""
    mapping = _mapping(tmp_path, ["281 — Titel"])
    assert resolve_nr_all("28", mapping) == []


def test_resolve_ambiguous_returns_all_sorted(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, [
        "EA9982-00-B_Förhör-B — x",
        "EA9982-00-B_Förhör-A — x",
    ])
    hits = resolve_nr_all("EA9982-00-B", mapping)
    assert [p.stem for p in hits] == [
        "EA9982-00-B_Förhör-A — x",
        "EA9982-00-B_Förhör-B — x",
    ]


# ---------------------------------------------------------------------------
# pdf_anchor
# ---------------------------------------------------------------------------

def test_pdf_anchor_format(tmp_path: Path) -> None:
    from citations import pdf_anchor
    pdf = tmp_path / "281 — Titel.pdf"
    out = pdf_anchor(pdf, "281", title='Öppna "PDF"')
    assert out.startswith('<a href="?pdf=')
    assert 'target="pdf_opener"' in out
    assert ">281</a>" in out
    # Titeln HTML-escapas (citattecken får inte bryta attributet).
    assert "&quot;PDF&quot;" in out


def test_pdf_anchor_can_include_page_query_param(tmp_path: Path) -> None:
    from citations import pdf_anchor

    pdf = tmp_path / "281 — Titel.pdf"

    out = pdf_anchor(pdf, "281", page=4)

    assert "&page=4" in out


# ---------------------------------------------------------------------------
# linkify_citations
# ---------------------------------------------------------------------------

def test_linkify_single_match_renders_anchor(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, ["281 — Titel"])
    out = linkify_citations("Se [Nr 281, sida 4].", mapping)
    assert "<a href=" in out
    assert "[Nr 281, sida 4]" in out
    assert "&page=4" in out


def test_linkify_escapes_unknown_html_but_keeps_citation_anchor(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, ["281 — Titel"])
    out = linkify_citations(
        '<img src=x onerror=alert(1)> [Nr 281, sida 4]',
        mapping,
    )
    assert "<img" not in out
    assert "&lt;img src=x onerror=alert(1)&gt;" in out
    assert out.count("<a href=") == 1
    assert "[Nr 281, sida 4]" in out


def test_linkify_unknown_nr_left_untouched(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, ["281 — Titel"])
    text = "Se [Nr 999, sida 1]."
    assert linkify_citations(text, mapping) == text


def test_linkify_known_sources_narrows_ambiguous(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, [
        "EA9982-00-B_Förhör-A — x",
        "EA9982-00-B_Förhör-B — x",
    ])
    out = linkify_citations(
        "[Nr EA9982-00-B, sida 1]",
        mapping,
        known_sources={"EA9982-00-B_Förhör-A — x.txt"},
    )
    # Smalnat till en kandidat → exakt en länk
    assert out.count("<a href=") == 1
    assert "Förhör-A" not in out  # entydig länk märks inte med suffix


def test_linkify_ambiguous_renders_one_link_per_candidate(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, [
        "EA9982-00-B_Förhör-A — x",
        "EA9982-00-B_Förhör-B — x",
    ])
    out = linkify_citations("[Nr EA9982-00-B, sida 1]", mapping)
    assert out.count("<a href=") == 2


def test_linkify_pol_reference_without_nr_prefix(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, [
        "Pol-1996-12-19_KK17882-00-B_Förhör-advokat-Per-Svensson",
    ])

    out = linkify_citations("Se [Pol-1996-12-19, sida 40].", mapping)

    assert out.count("<a href=") == 1
    assert "Pol-1996-12-19, sida 40" in out


def test_linkify_wpu_reference_with_joined_title_suffix(tmp_path: Path) -> None:
    """WPU:s dokument-ID kan följas direkt av titeln utan avskiljare."""
    mapping = _mapping(tmp_path, [
        "Pol-YYYY-MM-DD_B1952-89_HRdomenChristerPetterssonPalmemordet",
    ])

    out = linkify_citations(
        "Se [Nr Pol-YYYY-MM-DD_B1952-89_HRdomen, sida 28].", mapping
    )

    assert out.count("<a href=") == 1
    assert "Pol-YYYY-MM-DD_B1952-89_HRdomen, sida 28" in out


def test_linkify_reference_without_page_links_the_file(tmp_path: Path) -> None:
    """"[Nr 582.1]" (hela filen, ingen sida) ska bli en länk utan #page."""
    mapping = _mapping(tmp_path, ["582.1 — Samtliga erkännanden"])

    out = linkify_citations(
        'I filen "Samtliga erkännanden" [Nr 582.1] finns allt.', mapping
    )

    assert out.count("<a href=") == 1
    assert "[Nr 582.1]</a>" in out
    assert "&page=" not in out


def test_linkify_reference_without_page_but_with_title(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, ["582.1 — Samtliga erkännanden"])

    out = linkify_citations('[Nr 582.1, "Samtliga erkännanden"]', mapping)

    assert out.count("<a href=") == 1
    assert "&page=" not in out


def test_linkify_bare_number_outside_brackets_left_untouched(tmp_path: Path) -> None:
    """Sida-lösa länkar kräver hakparentes så löst tal i prosan inte länkas."""
    mapping = _mapping(tmp_path, ["281 — Titel"])
    text = "Klockan 281 på natten."
    assert linkify_citations(text, mapping) == text


def test_linkify_page_list_stays_inside_one_anchor(tmp_path: Path) -> None:
    """"sida 103, 112" ska inte lämna ", 112]" utanför länken."""
    mapping = _mapping(tmp_path, ["1322.26 — Förhör ", "112 — x"])

    out = linkify_citations("[Nr 1322.26, sida 103, 112]", mapping)

    assert out.count("<a href=") == 1
    assert "[Nr 1322.26, sida 103, 112]</a>" in out
    assert "&page=103" in out


def test_linkify_multiple_references_inside_same_brackets(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, [
        "282.1 — Förhör med advokat Pelle Svensson",
        "Pol-1996-12-19_KK17882-00-B_Förhör-advokat-Per-Svensson",
        "Pol-1997-12-05_DH16321-00-Q_Okänd_påstår_att_Lennart_G_vet_vart_GF_har_mordvapnet",
        "Pol-1997-12-05_KH18116-00_resningsansökan_mot_CP",
    ])

    out = linkify_citations(
        "[Nr 282.1, sida 30; Pol-1996-12-19, sida 40] och "
        "[Pol-1997-12-05, sida 20].",
        mapping,
        known_sources={
            "282.1 — Förhör med advokat Pelle Svensson.txt",
            "Pol-1996-12-19_KK17882-00-B_Förhör-advokat-Per-Svensson.txt",
            "Pol-1997-12-05_DH16321-00-Q_Okänd_påstår_att_Lennart_G_vet_vart_GF_har_mordvapnet.txt",
        },
    )

    assert out.count("<a href=") == 3
    assert "Nr 282.1, sida 30" in out
    assert "Pol-1996-12-19, sida 40" in out
    assert "Pol-1997-12-05, sida 20" in out


# ---------------------------------------------------------------------------
# extract_cited_sources
# ---------------------------------------------------------------------------

def test_extract_cited_pages_retains_all_pages_and_discards_ambiguity(tmp_path: Path) -> None:
    from citations import extract_cited_pages

    first = "EA9982-00-B_Förhör-A — Första"
    second = "EA9982-00-B_Förhör-B — Andra"
    mapping = _mapping(tmp_path, [first, second, "2 — Entydig"])
    answer = (
        "[Nr EA9982-00-B, sida 2] [samma dokument, sida 3] "
        "[Nr 2] [Nr 2, sida 4, 5] [Nr 2, sida 6]"
    )
    expected = {("2 — Entydig", p) for p in (4, 5, 6)}
    assert extract_cited_pages(answer, mapping) == expected
    assert extract_cited_pages(answer, mapping, {f"{first}.txt"}) == (
        expected | {(first, 2), (first, 3)}
    )


def test_extract_cited_sources_dedups_per_stem(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, ["281 — Titel"])
    answer = "Först [Nr 281, sida 1], sen [Nr 281, sida 2]."
    srcs = extract_cited_sources(answer, mapping)
    assert len(srcs) == 1
    assert srcs[0]["source"] == "281 — Titel.txt"
    assert srcs[0]["page"] == 1
    assert srcs[0]["titel"] == "Titel"


def test_extract_cited_sources_handles_pol_reference_without_nr(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, [
        "Pol-1996-12-19_KK17882-00-B_Förhör-advokat-Per-Svensson",
    ])

    srcs = extract_cited_sources("[Pol-1996-12-19, sida 40]", mapping)

    assert len(srcs) == 1
    assert srcs[0]["source"] == "Pol-1996-12-19_KK17882-00-B_Förhör-advokat-Per-Svensson.txt"
    assert srcs[0]["page"] == 40


def test_extract_cited_sources_without_page(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, ["582.1 — Samtliga erkännanden"])

    srcs = extract_cited_sources("[Nr 582.1]", mapping)

    assert len(srcs) == 1
    assert srcs[0]["source"] == "582.1 — Samtliga erkännanden.txt"
    assert srcs[0]["page"] is None


def test_extract_cited_sources_empty_for_no_citations(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, ["281 — Titel"])
    assert extract_cited_sources("Inget citat här.", mapping) == []


# ---------------------------------------------------------------------------
# Avkortade dokument-id ("…") och tillbakasyftningar ("samma dokument")
# ---------------------------------------------------------------------------

_NIEMINEN = [
    "Pol-1986-03-02_E15-01-G_förhör-yvonne-nieminen-forts",
    "Pol-1986-03-02_E15-01_13.55Yvonne_Nieminen",
    "Pol-1986-03-02_E15-01_förhör-yvonne-nieminen-forts",
    "Pol-1986-03-02_E15-01_förhör-yvonne-nieminen",
]
_JEPPSSON = "Pol-1986-03-04_1050_E15-A_Förhör-med-Lars-Jeppsson"


def _hrefs(out: str) -> list[str]:
    """Länkmålen (``?pdf=…&page=N``) i den renderade texten, i ordning."""
    import re

    return re.findall(r'href="([^"]+)"', out)


def _href_for(pdf: Path, page: int | None) -> str:
    import base64

    token = base64.urlsafe_b64encode(str(pdf).encode()).decode().rstrip("=")
    return f"?pdf={token}" + (f"&page={page}" if page else "")


def test_linkify_truncated_unique_prefix_links_pdf_and_page(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, [_JEPPSSON, "Pol-1986-03-04_1050_E15-B_Annat"])
    out = linkify_citations("Se [Nr Pol-1986-03-04_1050_E15-A…, sida 3].", mapping)
    assert _hrefs(out) == [_href_for(mapping[_JEPPSSON], 3)]
    assert "Pol-1986-03-04_1050_E15-A…, sida 3" in out


def test_linkify_truncated_with_three_dots(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, [_JEPPSSON])
    out = linkify_citations("[Nr Pol-1986-03-04_1050_E15-A..., sida 3]", mapping)
    assert _hrefs(out) == [_href_for(mapping[_JEPPSSON], 3)]


def test_linkify_truncated_ambiguous_prefix_stays_text(
    tmp_path: Path, caplog, monkeypatch,
) -> None:
    import logging

    import citations

    mapping = _mapping(tmp_path, _NIEMINEN)
    text = "[Nr Pol-1986-03-02_E15-01…, sida 1]"
    # Webbloggen sprider inte till rotloggern; lyssna direkt på citatloggern.
    monkeypatch.setattr(citations.log, "handlers", [caplog.handler])
    with caplog.at_level(logging.DEBUG, logger=citations.log.name):
        out = linkify_citations(text, mapping)
    assert "<a href=" not in out
    assert out == text
    assert "tvetydig" in caplog.text and "Pol-1986-03-02_E15-01" in caplog.text


def test_linkify_truncated_prefix_narrowed_by_known_sources(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, _NIEMINEN)
    target = "Pol-1986-03-02_E15-01_förhör-yvonne-nieminen"
    out = linkify_citations(
        "[Nr Pol-1986-03-02_E15-01…, sida 1]", mapping,
        known_sources={f"{target}.txt"},
    )
    assert _hrefs(out) == [_href_for(mapping[target], 1)]


def test_linkify_same_document_and_same_page_inherit_previous(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, _NIEMINEN + [_JEPPSSON])
    target = "Pol-1986-03-02_E15-01_förhör-yvonne-nieminen"
    text = (
        "Hon såg mannen [Nr Pol-1986-03-02_E15-01…, sida 1] och följde efter "
        "[samma dokument, sida 2]. Han bar mörk rock [samma sida]. Jeppsson "
        "bekräftar [Nr Pol-1986-03-04_1050_E15-A…, sida 3]."
    )
    out = linkify_citations(text, mapping, known_sources={f"{target}.txt"})
    assert _hrefs(out) == [
        _href_for(mapping[target], 1),
        _href_for(mapping[target], 2),
        _href_for(mapping[target], 2),
        _href_for(mapping[_JEPPSSON], 3),
    ]
    assert ">[samma dokument, sida 2]</a>" in out
    assert ">[samma sida]</a>" in out


def test_linkify_same_document_without_previous_stays_text(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, [_JEPPSSON])
    text = "Se [samma dokument, sida 2] och [samma sida]."
    assert linkify_citations(text, mapping) == text


def test_linkify_same_document_after_ambiguous_citation_stays_text(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, _NIEMINEN)
    text = "[Nr Pol-1986-03-02_E15-01…, sida 1] [samma dokument, sida 2]"
    assert "<a href=" not in linkify_citations(text, mapping)


def test_linkify_same_document_after_unknown_nr_does_not_reuse_older(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, [_JEPPSSON])
    text = f"[Nr {_JEPPSSON}, sida 1] [Nr 999, sida 4] [samma sida]"
    assert len(_hrefs(linkify_citations(text, mapping))) == 1


def test_extract_cited_sources_handles_truncated_unique_prefix(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, [_JEPPSSON] + _NIEMINEN)
    out = extract_cited_sources(
        "[Nr Pol-1986-03-04_1050_E15-A…, sida 3] [Nr Pol-1986-03-02_E15-01…, sida 1]",
        mapping,
    )
    assert [s["source"] for s in out] == [f"{_JEPPSSON}.txt"]
    assert out[0]["page"] == 3


def test_extract_cited_sources_uses_same_retrieved_source_as_pdf_link(tmp_path: Path) -> None:
    mapping = _mapping(tmp_path, _NIEMINEN)
    answer = "[Nr Pol-1986-03-02_E15-01…, sida 1]"
    known_sources = {f"{_NIEMINEN[0]}.txt"}
    linked = linkify_citations(answer, mapping, known_sources=known_sources)

    assert len(_hrefs(linked)) == 1
    assert [source["source"] for source in extract_cited_sources(
        linked, mapping, known_sources=known_sources
    )] == list(known_sources)


def test_sources_from_tool_output_reads_source_lines() -> None:
    from citations import sources_from_tool_output

    text = (
        '[Nr 281, sida 4, "Titel"]\nsource: "281 — Titel.txt"\nutdrag\n\n---\n\n'
        '[Nr Pol-x, sida 1, "T"]\nsource: "Pol-x_förhör \\"A\\".txt"\ntext\n'
        "source: inte json\n"
    )
    assert sources_from_tool_output(text) == {
        "281 — Titel.txt", 'Pol-x_förhör "A".txt',
    }
