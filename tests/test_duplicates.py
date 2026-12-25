"""Tester för duplicates.py — sammanslagning av nästan lika träffar."""

from __future__ import annotations

import ask
import mcp_server
from ask import format_context

from citations import sources_from_tool_output
from duplicates import collapse_duplicates, hit_sources

TEXT = (
    "Vittnet uppger att mannen sprang uppför trapporna mot Malmskillnadsgatan strax efter "
    "skotten. Han bar mörk rock och hade ingen mössa enligt vad hon kunde se från bilen."
)
ANNAN = (
    "Taxichauffören larmade växeln och väntade därefter på polisen vid hörnet. Han såg "
    "ingen beväpnad person men hörde två smällar med några sekunders mellanrum."
)


def _hit(source: str, page: int = 1, text: str = TEXT, chunk: int = 0) -> dict:
    return {"text": text, "source": source, "page": page, "chunk_idx": chunk,
            "nr": source.split(" ")[0].removesuffix(".txt"), "titel": "Förhör"}


def test_kopia_i_annat_dokument_hanvisas_fran_basta_traffen() -> None:
    kopia = TEXT.replace("Malmskillnadsgatan", "Malmskilnadsgatan")

    ut = collapse_duplicates([_hit("281 — a.txt", 4), _hit("Pol-1.txt", 2, kopia)], 6)

    assert [h["source"] for h in ut] == ["281 — a.txt"]
    assert [(k["source"], k["page"]) for k in ut[0]["also_in"]] == [("Pol-1.txt", 2)]


def test_platsen_efter_en_kopia_fylls_med_nasta_unika_traff() -> None:
    hits = [_hit("a.txt"), _hit("b.txt"), _hit("c.txt", text=ANNAN)]

    ut = collapse_duplicates(hits, 2)

    assert [h["source"] for h in ut] == ["a.txt", "c.txt"]


def test_kopia_langre_ned_an_top_n_hanvisas_anda() -> None:
    hits = [_hit("a.txt"), _hit("c.txt", text=ANNAN), _hit("b.txt")]

    ut = collapse_duplicates(hits, 2)

    assert [k["source"] for k in ut[0]["also_in"]] == ["b.txt"]


def test_annan_maskering_slas_ihop_men_markeras() -> None:
    maskad = TEXT.replace("Malmskillnadsgatan", "[MASKAD]")

    ut = collapse_duplicates([_hit("a.txt"), _hit("b.txt", text=maskad), _hit("c.txt")], 6)

    assert [(k["source"], k["other_masking"]) for k in ut[0]["also_in"]] == [
        ("b.txt", True), ("c.txt", False)]


def test_samma_blankett_med_andra_uppgifter_ar_ingen_kopia() -> None:
    mall = ("Uppslag {0} Datum {1} Uppgiftslämnare {2} Telefon {3} Ärende {4} "
            "Mottaget av {5} Åtgärd {6}")
    a = mall.format("D4991", "860301", "Karin Berg", "112233", "man vid Grand", "Ek", "förhör")
    b = mall.format("E1200", "870914", "Olle Sund", "445566", "bil på Tunnelgatan", "Alm", "inget")

    assert len(collapse_duplicates([_hit("a.txt", text=a), _hit("b.txt", text=b)], 6)) == 2


def test_utdrag_ur_samma_dokument_slas_aldrig_ihop() -> None:
    assert len(collapse_duplicates([_hit("a.txt", 1), _hit("a.txt", 2)], 6)) == 2


def test_korta_texter_slas_bara_ihop_nar_de_ar_identiska() -> None:
    lika = collapse_duplicates([_hit("a.txt", text="Bilaga 1"), _hit("b.txt", text="bilaga  1")], 6)
    olika = collapse_duplicates([_hit("a.txt", text="Bilaga 1"), _hit("b.txt", text="Bilaga 2")], 6)

    assert (len(lika), len(olika)) == (1, 2)


def test_tomma_texter_ar_inte_kopior() -> None:
    assert len(collapse_duplicates([_hit("a.txt", text=""), _hit("b.txt", text="")], 6)) == 2


def test_indata_andras_inte() -> None:
    hits = [_hit("a.txt"), _hit("b.txt")]

    collapse_duplicates(hits, 6)

    assert "also_in" not in hits[0]


def test_hit_sources_tar_med_kopiorna() -> None:
    ut = collapse_duplicates([_hit("a.txt"), _hit("b.txt")], 6)

    assert hit_sources(ut) == {"a.txt", "b.txt"}


def test_kontexten_namner_kopian_och_gor_den_lasbar_for_get_page() -> None:
    ut = collapse_duplicates([_hit("281 — a.txt", 4), _hit("Pol-1.txt", 2)], 6)

    rag = format_context(ut)
    mcp = format_context(ut, include_source=True)

    assert "Finns även i: [Nr Pol-1, sida 2]" in rag
    assert "source:" not in rag
    assert sources_from_tool_output(mcp) == {"281 — a.txt", "Pol-1.txt"}


def test_search_archive_fyller_top_n_med_olika_texter(monkeypatch) -> None:
    hits = [_hit("a.txt"), _hit("b.txt"), _hit("c.txt", text=ANNAN)]
    monkeypatch.setattr(mcp_server, "_table", object())
    monkeypatch.setattr(mcp_server, "_model", object())
    monkeypatch.setattr(ask, "search_hybrid", lambda *a: hits)
    monkeypatch.setattr(ask, "rerank", lambda q, found, n: found[:n])

    for reranker in ("none", "bge"):
        svar = mcp_server.search_with_settings(
            "fråga", hybrid=True, reranker=reranker, top_k=5, top_n=2)
        assert "→ 2 träffar" in svar
        assert "Taxichauffören" in svar
        assert "Finns även i: [Nr b, sida 1]" in svar
