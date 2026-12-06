"""Citatet markeras i en kopia av PDF:en; originalet ändras aldrig."""
from __future__ import annotations

import ctypes
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
import pytest

from ontologi.pdf_markering import citat_rutor, markera_pdf


def _pdf_med_text(path: Path, rader: list[str]) -> None:
    doc = pdfium.PdfDocument.new()
    page = doc.new_page(400, 300)
    font = pdfium_c.FPDFText_LoadStandardFont(doc.raw, b"Helvetica")
    for n, rad in enumerate(rader):
        obj = pdfium_c.FPDFPageObj_CreateTextObj(doc.raw, font, 12.0)
        text = (rad + "\0").encode("utf-16-le")
        buf = ctypes.create_string_buffer(text)
        pdfium_c.FPDFText_SetText(obj, ctypes.cast(buf, ctypes.POINTER(pdfium_c.FPDF_WCHAR)))
        pdfium_c.FPDFPageObj_Transform(obj, 1, 0, 0, 1, 20, 260 - 20 * n)
        pdfium_c.FPDFPage_InsertObject(page.raw, obj)
    pdfium_c.FPDFPage_GenerateContent(page.raw)
    doc.save(str(path))
    doc.close()


@pytest.fixture
def pdf(tmp_path):
    path = tmp_path / "källa.pdf"
    _pdf_med_text(path, ["Forsta raden handlar om annat", "Paret gick mot Tunnelgatan",
                         "och sedan hem", "Sista raden"])
    return path


def _annots(path: Path, sida: int = 1) -> int:
    doc = pdfium.PdfDocument(str(path))
    try:
        return int(pdfium_c.FPDFPage_GetAnnotCount(doc[sida - 1].raw))
    finally:
        doc.close()


def test_quote_over_two_lines_gets_one_box_per_line(pdf):
    rutor = citat_rutor(pdf, 1, "gick mot Tunnelgatan och sedan")
    assert len(rutor) == 2
    assert rutor[0][1] > rutor[1][1]  # läsordning uppifrån


def test_marked_copy_leaves_original_and_is_reused(pdf, tmp_path):
    before = pdf.read_bytes()
    out = markera_pdf(pdf, 1, "Paret gick mot Tunnelgatan", tmp_path / "ut")
    assert out is not None and out.parent == tmp_path / "ut"
    assert pdf.read_bytes() == before and _annots(pdf) == 0
    assert _annots(out) == 1
    assert markera_pdf(pdf, 1, "Paret  gick mot\nTunnelgatan", tmp_path / "ut") == out


def test_missing_quote_or_page_gives_no_copy(pdf, tmp_path):
    assert markera_pdf(pdf, 1, "står inte här alls", tmp_path / "ut") is None
    assert markera_pdf(pdf, 9, "Paret gick", tmp_path / "ut") is None
    assert markera_pdf(pdf, 1, "  ", tmp_path / "ut") is None
    assert not (tmp_path / "ut").exists()


def test_partly_different_ocr_marks_the_matching_chunks(pdf):
    # Första biten (sex ord) skiljer sig från textlagret; andra biten står där.
    rutor = citat_rutor(pdf, 1, "Xyz qwe rty uio pas dfg Paret gick mot Tunnelgatan")
    assert len(rutor) == 1


def test_no_temp_files_are_left_behind(pdf, tmp_path):
    out_dir = tmp_path / "ut"
    markera_pdf(pdf, 1, "Paret gick mot Tunnelgatan", out_dir)
    assert not list(out_dir.glob("*.tmp"))
