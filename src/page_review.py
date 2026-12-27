"""Sidvy-logik för sidgranskningen (Streamlit-fri).

Samlar det en granskningssida behöver om en enskild sida: den gällande texten
ur ``generated/text/<stem>.txt``, OCR-radens metadata, Markdown, layoutblock,
historiska läsningar och en renderad sidbild med ritade layoutramar.
"""
from __future__ import annotations

import html
import re
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import db as state_db
import web_log
from normalize_text import markdown_is_fresh
from spelling import misspelled
from surya_layout import LEGACY_LAYOUT_DPI, BlockKind, LayoutBlock, layout_from_json

if TYPE_CHECKING:
    from PIL.Image import Image

log = web_log.get_logger("page_review")

# Projektroten som Sidgranskning läser PDF:er och textfiler under (tester byter den).
PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Visas vid sidbilden när den kommer från OCR-kopian (``find_pdf``).
OCR_COPY_NOTE = ("Originalet saknas, så sidan visas ur OCR-kopian. Den kan vara uträtad "
                 "eller vänd jämfört med originalet.")

# Motor som visas för sidor utan pdf_pages-rad (kommer från hel-fils-OCR:en).
WHOLE_FILE_ENGINE = "hel-fils-OCR"

# En färg per blocktyp (RGB) för layoutramarna.
KIND_COLOURS: dict[BlockKind, tuple[int, int, int]] = {
    BlockKind.HEADING: (200, 30, 30),
    BlockKind.PARAGRAPH: (30, 100, 220),
    BlockKind.LIST_ITEM: (20, 150, 150),
    BlockKind.TABLE: (230, 120, 0),
    BlockKind.FORMULA: (140, 60, 200),
    BlockKind.CODE: (90, 90, 90),
    BlockKind.CAPTION: (200, 160, 0),
    BlockKind.FOOTNOTE: (130, 100, 60),
    BlockKind.PAGE_HEADER: (0, 150, 60),
    BlockKind.PAGE_FOOTER: (120, 180, 60),
    BlockKind.FIGURE: (220, 60, 160),
    BlockKind.FORM: (0, 90, 160),
}


@dataclass(frozen=True)
class PageView:
    """Allt sidgranskningen visar om en sida."""

    pdf_stem: str
    page_num: int
    page_count: int
    current_text: str | None
    engine: str
    score: float | None
    processed_at: str | None
    engine_identity: str | None
    markdown: str | None
    blocks: list[LayoutBlock] = field(default_factory=list)
    stale: bool = False
    readings: list[dict] = field(default_factory=list)
    pdf_available: bool = False
    # dpi som layoutblockens bbox är i (sidan kan ha renderats under den begärda)
    ocr_dpi: int = LEGACY_LAYOUT_DPI
    # kvalitetssteget räknade sidan som bildsida (för lite text att bedöma)
    image_page: bool = False


def find_pdf(root: Path, pdf_stem: str) -> Path | None:
    """PDF:en för en stem: originalet (palme, sedan wpu), annars OCR-kopian, annars ``None``.

    Originalet går först eftersom OCR-steget rätar upp och ibland vänder sidor i kopian.
    """
    for sub in ("downloaded/files", "downloaded/wpu_files", "generated/ocr"):
        cand = root / sub / f"{pdf_stem}.pdf"
        if cand.exists():
            return cand
    return None


def _log_repair(message: str) -> None:
    log.info("%s", message)


def page_count(pdf_path: Path) -> int:
    """Antal sidor i en PDF (pypdfium2, med qpdf-reservväg)."""
    from pdf_repair import open_pdf

    with open_pdf(pdf_path, on_repair=_log_repair) as doc:
        return int(len(doc))


def unloadable_pages(pdf_path: Path, pages: list[int],
                     on_repair: Callable[[str], None] | None = None) -> set[int]:
    """De av ``pages`` (1-baserade) som inte går att ladda, inte ens ur en qpdf-lagad kopia.

    Går dokumentet inte att öppna alls (trasig fil, HTML eller ljud med
    PDF-ändelse) är alla sidorna oladdbara. En sida utanför dokumentet räknas
    också som oladdbar. ``on_repair`` får en rad när reservvägen används.
    """
    import pypdfium2 as pdfium

    from pdf_repair import open_pdf

    try:
        with open_pdf(pdf_path, on_repair=on_repair or _log_repair) as doc:
            bad: set[int] = set()
            for page in pages:
                if not 1 <= page <= len(doc):
                    bad.add(page)
                    continue
                try:
                    doc.page(page).close()
                except pdfium.PdfiumError:
                    bad.add(page)
            return bad
    except pdfium.PdfiumError:
        return set(pages)


def render_page_image(pdf_path: Path, page_num: int, dpi: int = 150) -> Image:
    """Rendera sida ``page_num`` (1-baserad) som PIL-bild (med qpdf-reservväg)."""
    from pdf_repair import open_pdf

    with open_pdf(pdf_path, on_repair=_log_repair) as doc:
        if not 1 <= page_num <= len(doc):
            raise ValueError(
                f"Sidan {page_num} finns inte i {pdf_path.name} (giltigt: 1–{len(doc)})"
            )
        image: Image = doc.page(page_num).render(scale=dpi / 72).to_pil()
        return image


def is_removed_duplicate(root: Path, pdf_stem: str, tesseract_done_at: str | None) -> bool:
    """Sant när ``merge_wpu`` har raderat dokumentets text som sämre dubblett.

    Tesseract är klar men textfilen saknas: merge_wpu behåller bara den bättre
    kopian av ett palme/wpu-par och tar bort den andras ``text/``-fil (raden i
    ``pdf_files`` ligger kvar). Texten finns i den andra kopian.
    """
    return (tesseract_done_at is not None
            and not (root / "generated" / "text" / f"{pdf_stem}.txt").exists())


def reviewable_documents(rows: Iterable[sqlite3.Row], root: Path) -> list[str]:
    """Stammar att visa i dokumentväljaren — utan dubbletter vars text raderats."""
    stems: list[str] = []
    hidden: list[str] = []
    for row in rows:
        if is_removed_duplicate(root, row["pdf_stem"], row["tesseract_done_at"]):
            hidden.append(row["pdf_stem"])
        else:
            stems.append(row["pdf_stem"])
    if hidden:
        log.debug("döljer %d dokument vars text raderats som sämre dubblett (t.ex. %s)",
                  len(hidden), hidden[:3])
    return stems


def document_labels(conn: sqlite3.Connection, root: Path) -> dict[str, str]:
    """Stam → läsbar titel ("nr · titel · datum") för alla dokument med läsbar text."""
    meta = {row["pdf_stem"]: row for row in state_db.list_document_meta(conn)}
    labels = {}
    for stem in reviewable_documents(state_db.list_documents_for_review(conn), root):
        row = meta.get(stem)
        parts = [row["nr"], row["titel"], row["dokumentdatum"]] if row else [stem]
        labels[stem] = " · ".join(str(p) for p in parts if p)
    return labels


def file_page(root: Path, pdf_stem: str, page_num: int) -> str | None:
    """Sidans gällande text ur textfilen (split på ``\\f``), eller ``None``."""
    txt = root / "generated" / "text" / f"{pdf_stem}.txt"
    if not txt.exists():
        return None
    pages = txt.read_text(encoding="utf-8").split("\f")
    if 1 <= page_num <= len(pages):
        return pages[page_num - 1]
    return None


def text_page_count(root: Path, pdf_stem: str) -> int | None:
    """Antal sidor i textfilen (split på ``\\f``), eller ``None`` om den saknas."""
    txt = root / "generated" / "text" / f"{pdf_stem}.txt"
    if not txt.exists():
        return None
    return len(txt.read_text(encoding="utf-8").split("\f"))


@dataclass(frozen=True)
class PageHit:
    """En sida i ett dokument där sökordet förekommer."""

    page: int
    count: int
    excerpt: str


def _query_pattern(query: str) -> re.Pattern[str] | None:
    """Skiftlägesokänsligt mönster där blanksteg i frågan även matchar radbrytningar."""
    words = query.split()
    return re.compile(r"\s+".join(map(re.escape, words)), re.IGNORECASE) if words else None


def find_in_document(root: Path, pdf_stem: str, query: str, context: int = 60) -> list[PageHit]:
    """Sidorna där ``query`` finns i dokumentets gällande text, i sidordning."""
    pattern = _query_pattern(query)
    txt = root / "generated" / "text" / f"{pdf_stem}.txt"
    if pattern is None or not txt.exists():
        return []
    hits = []
    for number, text in enumerate(txt.read_text(encoding="utf-8").split("\f"), start=1):
        found = list(pattern.finditer(text))
        if found:
            first = found[0]
            around = text[max(0, first.start() - context): first.end() + context]
            hits.append(PageHit(number, len(found), " ".join(around.split())))
    return hits


def _hinted(text: str, start: int, end: int, hints: list[tuple[int, int, str]]) -> str:
    """``text[start:end]`` escapad, med troliga felstavningar som ligger helt inom utsnittet."""
    parts = []
    for a, b, suggestion in hints:
        if a >= start and b <= end:
            parts += [html.escape(text[start:a]),
                      f'<span class="palme-stavning" title="Kan vara: {html.escape(suggestion)}">'
                      f"{html.escape(text[a:b])}</span>"]
            start = b
    return "".join([*parts, html.escape(text[start:end])])


def page_text_html(text: str, query: str = "", corrections: Mapping[str, str] | None = None) -> str:
    """Sidtexten som escapad HTML med ``query`` markerad — OCR-text tolkas aldrig som HTML.

    Troliga felstavningar (``corrections``) får förslaget som tips; orden står kvar.
    """
    hints = misspelled(text, corrections or {})
    pattern = _query_pattern(query)
    if pattern is None:
        return _hinted(text, 0, len(text), hints)
    parts = []
    end = 0
    for match in pattern.finditer(text):
        parts += [_hinted(text, end, match.start(), hints),
                  f"<mark>{html.escape(match.group())}</mark>"]
        end = match.end()
    return "".join([*parts, _hinted(text, end, len(text), hints)])


def load_page_view(
    conn: sqlite3.Connection, root: Path, pdf_stem: str, page_num: int,
) -> PageView:
    """Bygg sidvyn för en sida ur textfilen, ``pdf_pages`` och historiken."""
    pdf = find_pdf(root, pdf_stem)
    count = 0
    available = False
    if pdf is not None:
        try:
            count = page_count(pdf)
            available = True
        except Exception as exc:  # noqa: BLE001 - oläsbar PDF ska inte fälla vyn
            log.debug("sidantal för %s gick inte att läsa: %s", pdf_stem, exc)
    current = file_page(root, pdf_stem, page_num)
    if not available:
        count = text_page_count(root, pdf_stem) or 0
        log.debug("PDF saknas/oläsbar för %s, sidantal ur textfilen: %s", pdf_stem, count)
    row = state_db.get_page_row(conn, pdf_stem, page_num)
    # Poängen är kvalitetsstegets (quality_pages) — samma som histogrammet och
    # rescan-pages väljer på; OCR-radens egen poäng bara när sidan saknar kvalitetsrad.
    quality_row = state_db.get_quality_page(conn, pdf_stem, page_num)
    quality_score = quality_row["score"] if quality_row is not None else None
    image_page = bool(quality_row is not None and quality_row["image_page"])
    if quality_row is None:
        log.debug("%s s.%s saknar kvalitetsrad — kör quality --per-page", pdf_stem, page_num)
    readings = [dict(r) for r in state_db.list_page_readings(conn, pdf_stem, page_num)]
    if row is not None and row["text"] is None:
        # Äldre rad med text NULL (markör från tidiga körningar): läsningen finns
        # bara i textfilen, så sidan visas som hel-fils-OCR utan radens metadata.
        log.debug("%s s.%s: pdf_pages-raden (%s) saknar text, textfilen gäller",
                  pdf_stem, page_num, row["engine"])
        row = None
    if row is None:
        return PageView(
            pdf_stem=pdf_stem, page_num=page_num, page_count=count,
            current_text=current, engine=WHOLE_FILE_ENGINE, score=quality_score,
            processed_at=None, engine_identity=None, markdown=None,
            blocks=[], stale=False, readings=readings, pdf_available=available,
            image_page=image_page,
        )
    blocks: list[LayoutBlock] = []
    ocr_dpi = LEGACY_LAYOUT_DPI
    if row["layout_json"]:
        try:
            ocr_dpi, blocks = layout_from_json(row["layout_json"])
        except Exception as exc:  # noqa: BLE001 - trasig layout visas som utan block
            log.debug("layout för %s s.%s kunde inte tolkas: %s", pdf_stem, page_num, exc)
        else:
            log.debug("layout för %s s.%s: %d block i %d dpi", pdf_stem, page_num, len(blocks), ocr_dpi)
    stale = current is not None and not markdown_is_fresh(row["text"], current)
    return PageView(
        pdf_stem=pdf_stem, page_num=page_num, page_count=count,
        current_text=current, engine=row["engine"],
        score=quality_score if quality_score is not None else row["score"],
        processed_at=row["processed_at"], engine_identity=row["engine_identity"],
        markdown=row["markdown"], blocks=blocks, stale=stale, readings=readings,
        pdf_available=available, ocr_dpi=ocr_dpi, image_page=image_page,
    )


def draw_layout_overlay(
    image: Image, blocks: list[LayoutBlock], ocr_dpi: int, view_dpi: int,
) -> Image:
    """Kopia av ``image`` med en ram per block (färg per typ, ingen fyllning).

    Blockens bbox är i OCR-bildens pixlar och skalas med ``view_dpi / ocr_dpi``;
    ``ocr_dpi`` är layoutens lagrade dpi (``PageView.ocr_dpi``).
    Block utan bbox hoppas över. Indatabilden ändras aldrig.
    """
    from PIL import ImageDraw

    out = image.convert("RGB").copy()
    draw = ImageDraw.Draw(out)
    scale = view_dpi / ocr_dpi
    for block in blocks:
        if block.bbox is None:
            continue
        a, b, c, d = (round(v * scale) for v in block.bbox)
        x0, x1 = min(a, c), max(a, c)
        y0, y1 = min(b, d), max(b, d)
        if x0 == x1 or y0 == y1:
            log.debug("hoppar block med tom bbox %s", block.bbox)
            continue
        draw.rectangle((x0, y0, x1, y1), outline=KIND_COLOURS.get(block.kind, (255, 0, 0)), width=2)
    return out


def escape_markdown_dollars(md: str) -> str:
    """Escapa ``$`` så Streamlit inte tolkar två dollartecken som LaTeX."""
    return md.replace("$", "\\$")
