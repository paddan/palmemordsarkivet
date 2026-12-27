"""Tillägg som ``ocrmypdf`` laddar med ``--plugin``: halva tiden per sida, inga felvända sidor.

Med ``--clean --deskew`` rätar OCRmyPDF upp varje sida två gånger med identiskt
resultat, en gång för sidbilden och en gång för OCR:en, och packar mellanbilderna
hårt trots att de slängs direkt. Tillägget återanvänder den första upprätningen och
skriver mellanbilderna med snabb komprimering. Pixlarna är desamma. Bilder som bäddas
in i PDF:en packas som förut, så filerna växer inte.

Med ``--rotate-pages`` vänder OCRmyPDF en sida när Tesseract gissar att den ligger fel,
men gissningen är opålitlig på lågupplösta maskinskrivna sidor och kan vara säker och
ändå fel. Tillägget läser därför sidan åt båda hållen och vänder den bara om den då går
att läsa mycket bättre.

Filen körs i OCRmyPDF:s egen Python (Homebrew) och får därför inte importera något ur
projektet. Den ändrar OCRmyPDF:s interna funktioner: finns de inte i en ny version
gör tillägget ingenting, och OCR:en fungerar som utan det.
"""

from __future__ import annotations

import functools
import logging
import os
import subprocess
import tempfile
from pathlib import Path

from ocrmypdf import hookimpl
from PIL import Image

log = logging.getLogger("ocrmypdf")

# Mellanbilder i OCRmyPDF:s arbetskatalog.
_SCRATCH = ("_rasterize.png", "_pp_deskew.png", "_pp_clean.png")

# Svagare gissningar än så provläses inte.
MIN_CONFIDENCE = 5.0
# Så många lästa bokstäver krävs i den vända sidan, och så många gånger fler än i den ovända.
MIN_LETTERS = 30
MIN_RATIO = 2


def _readable_letters(image: Image.Image, languages: list[str]) -> int:
    """Antal bokstäver i ord (minst fyra tecken) som Tesseract är säker på."""
    # psm 6 läser raderna som de ligger; psm 3 läser även text som är vriden 90 grader.
    with tempfile.NamedTemporaryFile(suffix=".png") as png:
        image.save(png.name, compress_level=1)
        tsv = subprocess.run(
            ["tesseract", png.name, "-", "-l", "+".join(languages), "--psm", "6", "tsv"],
            capture_output=True, timeout=120, check=True,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},  # sidorna läses redan parallellt
        ).stdout.decode("utf-8", "replace")
    letters = 0
    for line in tsv.splitlines()[1:]:
        cells = line.split("\t")
        if len(cells) == 12 and float(cells[10]) >= 70:
            word = cells[11].strip(".,:;()-")
            letters += len(word) if len(word) >= 4 and word.isalpha() else 0
    return letters


def _checked_correction(preview, page_context) -> int:
    """Ersätter ``get_orientation_correction``: vinkeln att vända sidan, 0 = låt den vara."""
    options = page_context.options
    guess = page_context.plugin_manager.get_ocr_engine(options=options).get_orientation(
        preview, options)
    angle = guess.angle % 360
    if not angle or guess.confidence < MIN_CONFIDENCE:
        return 0
    try:
        with Image.open(preview) as image:
            before = _readable_letters(image, options.languages)
            after = _readable_letters(image.rotate(angle, expand=True), options.languages)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log.warning("sidan kunde inte provläsas (%s), den vänds inte", exc)
        return 0
    turn = after >= MIN_LETTERS and after > MIN_RATIO * before
    log.info("gissning %d grader (säkerhet %.1f), lästa bokstäver %d mot %d: %s",
             angle, guess.confidence, after, before, "vänds" if turn else "vänds inte")
    return angle if turn else 0


@hookimpl
def initialize(plugin_manager) -> None:
    try:
        from ocrmypdf._pipeline import should_visible_page_image_use_jpg
        from ocrmypdf._pipelines import _common

        deskew = _common.preprocess_deskew
        _common.get_orientation_correction  # noqa: B018 - finns den i den här versionen?
    except (ImportError, AttributeError) as exc:
        log.warning("palme-tillägget passar inte den här versionen av OCRmyPDF (%s)", exc)
        return
    if getattr(deskew, "palme", False):
        return
    save = Image.Image.save
    embedded: set[str] = set()

    @functools.wraps(deskew)
    def deskew_once(input_file, page_context):
        output = page_context.get_path("pp_deskew.png")
        if output.exists():
            return output
        if not should_visible_page_image_use_jpg(page_context.pageinfo):
            embedded.add(str(output))
        return deskew(input_file, page_context)

    @functools.wraps(save)
    def fast_save(self, fp, format=None, **params):
        if isinstance(fp, (str, Path)):
            name = str(fp)
            if name.endswith(_SCRATCH) and name not in embedded:
                params.setdefault("compress_level", 1)
        return save(self, fp, format, **params)

    deskew_once.palme = True  # type: ignore[attr-defined]
    _common.preprocess_deskew = deskew_once
    _common.get_orientation_correction = _checked_correction
    Image.Image.save = fast_save  # type: ignore[method-assign]
