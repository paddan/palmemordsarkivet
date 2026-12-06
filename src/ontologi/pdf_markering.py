"""Markera ett citat i en kopia av källans PDF så att det syns när PDF:en öppnas.

Webbläsarnas PDF-visare kan inte markera text via adressen, så öppnaren skriver en
kopia med markeringsannoteringar (``Highlight``) på citatets rader och öppnar den
i stället för originalet. Placeringen hämtas ur PDF:ens textlager (OCR-PDF:erna i
``generated/ocr`` har ett); citatet söks med samma tolerans som extraktionen
(``ontologi.citat.hitta_citat``). Hittas citatet inte i textlagret skrivs ingen
kopia — då öppnas originalet på rätt sida, och ingen gissad markering visas.

Originalet ändras aldrig. Kopiorna ligger i ``generated/pdf_markerade`` och
återanvänds per (fil, ändringstid, sida, citat); kopior äldre än en vecka tas bort.
"""
from __future__ import annotations

import hashlib
import os
import re
import time
import uuid
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

import web_log
from ontologi.citat import hitta_citat
from ontologi.config import ROOT
from ontologi.sidtext import find_citat

log = web_log.get_logger("pdf_markering")

OUT_DIR = ROOT / "generated" / "pdf_markerade"
MAX_ALDER_S = 7 * 24 * 3600
# Hittas inte hela citatet söks det i bitar om så många ord (OCR-lagret i PDF:en
# kan skilja sig från sidtexten); en bit under tre ord markeras aldrig.
BIT_ORD = 6
_FARG = (255, 214, 0, 110)

Ruta = tuple[float, float, float, float]  # vänster, botten, höger, topp (PDF-punkter)


def _sok(text: str, citat: str) -> tuple[int, int] | None:
    span: tuple[int, int] | None = hitta_citat(text, citat) or find_citat(text, citat)
    return span


def _spann(text: str, citat: str) -> list[tuple[int, int]]:
    """Teckenintervall i ``text`` för citatet, helt eller i bitar."""
    hel = _sok(text, citat)
    if hel is not None:
        return [hel]
    ord_ = citat.split()
    bitar = [" ".join(ord_[i:i + BIT_ORD]) for i in range(0, len(ord_), BIT_ORD)]
    return [s for b in bitar if len(b.split()) >= 3 and (s := _sok(text, b)) is not None]


def _rader(rutor: list[Ruta]) -> list[Ruta]:
    """Slå ihop teckenrutor till en ruta per textrad (i läsordning)."""
    rader: list[list[float]] = []
    for v, b, h, t in rutor:
        if rader:
            rv, rb, rh, rt = rader[-1]
            if rb <= (b + t) / 2 <= rt and v >= rv - 1:
                rader[-1] = [rv, min(rb, b), max(rh, h), max(rt, t)]
                continue
        rader.append([v, b, h, t])
    return [(r[0], r[1], r[2], r[3]) for r in rader]


def citat_rutor(pdf_path: Path, sida: int, citat: str) -> list[Ruta]:
    """Radrutor för citatet på sidan ``sida`` (1-baserad), tom lista utan träff."""
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        if not 1 <= sida <= len(pdf):
            return []
        tp = pdf[sida - 1].get_textpage()
        n = tp.count_chars()
        if n == 0:
            log.debug("Inget textlager: pdf=%s sida=%s", pdf_path.name, sida)
            return []
        text = tp.get_text_range(0, n)
        if len(text) != n:
            # Teckenindex och textindex måste vara samma för att rutorna ska stämma.
            text = "".join(tp.get_text_range(i, 1) or " " for i in range(n))
        spann = _spann(text, citat)
        rutor: list[Ruta] = []
        for start, slut in spann:
            for i in range(start, slut):
                if text[i].isspace():
                    continue
                try:
                    v, b, h, t = tp.get_charbox(i)
                except pdfium.PdfiumError:
                    continue
                if h > v and t > b:
                    rutor.append((v, b, h, t))
        rader = _rader(rutor)
        log.debug("Citat i PDF: pdf=%s sida=%s bitar=%d rader=%d", pdf_path.name, sida,
                  len(spann), len(rader))
        return rader
    finally:
        pdf.close()


def _skriv(pdf_path: Path, sida: int, rader: list[Ruta], mal: Path) -> None:
    # Streamlit kör sessioner som trådar i samma process: pid räcker inte som unikt namn.
    tmp = mal.with_suffix(f".{os.getpid()}.{uuid.uuid4().hex}.tmp")
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        page = pdf[sida - 1]
        for v, b, h, t in rader:
            annot = pdfium_c.FPDFPage_CreateAnnot(page.raw, pdfium_c.FPDF_ANNOT_HIGHLIGHT)
            if not annot:
                raise RuntimeError("PDFium kunde inte skapa en markering")
            try:
                pdfium_c.FPDFAnnot_SetColor(annot, pdfium_c.FPDFANNOT_COLORTYPE_Color, *_FARG)
                quad = pdfium_c.FS_QUADPOINTSF(v, t, h, t, v, b, h, b)
                pdfium_c.FPDFAnnot_AppendAttachmentPoints(annot, quad)
                pdfium_c.FPDFAnnot_SetRect(annot, pdfium_c.FS_RECTF(v, t, h, b))
            finally:
                pdfium_c.FPDFPage_CloseAnnot(annot)
        pdf.save(str(tmp))
    finally:
        pdf.close()
    tmp.replace(mal)


def _stada(out_dir: Path) -> None:
    gräns = time.time() - MAX_ALDER_S
    for f in out_dir.glob("*.pdf"):
        try:
            if f.stat().st_mtime < gräns:
                f.unlink()
        except OSError:
            pass


def markera_pdf(pdf_path: Path, sida: int, citat: str, out_dir: Path = OUT_DIR) -> Path | None:
    """Sökväg till en kopia med citatet markerat på sidan, eller ``None`` utan träff."""
    citat = re.sub(r"\s+", " ", citat or "").strip()
    if not citat or sida < 1:
        return None
    nyckel = f"{pdf_path.resolve()}|{pdf_path.stat().st_mtime_ns}|{sida}|{citat}"
    mal = out_dir / f"{hashlib.sha256(nyckel.encode()).hexdigest()[:24]}.pdf"
    if mal.is_file():
        return mal
    rader = citat_rutor(pdf_path, sida, citat)
    if not rader:
        log.debug("Citatet hittas inte i PDF:ens textlager: pdf=%s sida=%s", pdf_path.name, sida)
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    _stada(out_dir)
    _skriv(pdf_path, sida, rader, mal)
    log.debug("Markerad kopia skriven: pdf=%s sida=%s rader=%d kopia=%s",
              pdf_path.name, sida, len(rader), mal.name)
    return mal
