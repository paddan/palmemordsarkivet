"""Tillägg som ``ocrmypdf`` laddar med ``--plugin``: samma resultat, halva tiden per sida.

Med ``--clean --deskew`` rätar OCRmyPDF upp varje sida två gånger med identiskt
resultat, en gång för sidbilden och en gång för OCR:en, och packar mellanbilderna
hårt trots att de slängs direkt. Tillägget återanvänder den första upprätningen och
skriver mellanbilderna med snabb komprimering. Pixlarna är desamma. Bilder som bäddas
in i PDF:en packas som förut, så filerna växer inte.

Filen körs i OCRmyPDF:s egen Python (Homebrew) och får därför inte importera något ur
projektet. Den ändrar OCRmyPDF:s interna funktioner: finns de inte i en ny version
gör tillägget ingenting, och OCR:en fungerar som utan det.
"""

from __future__ import annotations

import functools
import logging
from pathlib import Path

from ocrmypdf import hookimpl
from PIL import Image

log = logging.getLogger("ocrmypdf")

# Mellanbilder i OCRmyPDF:s arbetskatalog.
_SCRATCH = ("_rasterize.png", "_pp_deskew.png", "_pp_clean.png")


@hookimpl
def initialize(plugin_manager) -> None:
    try:
        from ocrmypdf._pipeline import should_visible_page_image_use_jpg
        from ocrmypdf._pipelines import _common

        deskew = _common.preprocess_deskew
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
    Image.Image.save = fast_save  # type: ignore[method-assign]
