"""Tester för migrerad ocr_tesseract.sh-logik (operations/tesseract.py)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

import db
from operations.context import OperationContext, TerminalSink
from operations.tesseract import (
    ROTATE_THRESHOLD,
    TesseractOptions,
    _base_flags,
    build_ocr_attempts,
    detect_language,
    process_pdf,
    text_quality_ok,
)


def test_text_quality_rejects_ocr_garbage() -> None:
    assert not text_quality_ok("1 2 3 x y z 7a 8b " * 50)


def test_text_quality_accepts_clean_swedish() -> None:
    text = "Detta är en ren svensk mening med normala ord och tydlig struktur. " * 5
    assert text_quality_ok(text)


def test_detect_language_returns_swe_plus_eng_for_empty() -> None:
    assert detect_language("") == "swe+eng"
    assert detect_language("   ") == "swe+eng"
    assert detect_language("Detta är svensk text") == "swe"


def test_build_attempts_drops_clean_then_deskew() -> None:
    attempts = build_ocr_attempts(mode="skip", common=["--rotate-pages"])
    assert len(attempts) == 3
    assert "--clean" in attempts[0]
    assert "--clean" not in attempts[1]
    assert "--deskew" not in attempts[2]


def test_build_attempts_redo_has_two_attempts() -> None:
    attempts = build_ocr_attempts(mode="redo", common=[])
    assert len(attempts) == 2
    assert all("--redo-ocr" in a for a in attempts)


def test_completed_pdf_is_not_scheduled(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "state.db"
    conn = db.connect(db_path)
    db.init_schema(conn)
    db.mark_tesseract_done(conn, "doc", pdf_path=str(tmp_path / "doc.pdf"), source="files")
    conn.close()
    monkeypatch.setenv("STATE_DB", str(db_path))

    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    options = TesseractOptions(inp=tmp_path, ocr=tmp_path / "ocr", txt=tmp_path / "text")
    context = OperationContext(sink=TerminalSink(), cancel_requested=lambda: False)

    result = process_pdf(context, options, pdf)

    assert result.status == "hoppar"


def test_run_tesseract_tolerates_per_file_failures(tmp_path: Path, monkeypatch) -> None:
    """Per-dokumentfel ska loggas men inte faila hela Tesseract-steget (rc=0)."""
    db_path = tmp_path / "state.db"
    conn = db.connect(db_path)
    db.init_schema(conn)
    conn.close()
    monkeypatch.setenv("STATE_DB", str(db_path))

    pdf_dir = tmp_path / "pdf"
    pdf_dir.mkdir()
    (pdf_dir / "a.pdf").write_bytes(b"%PDF-1.4")
    (pdf_dir / "b.pdf").write_bytes(b"%PDF-1.4")

    from operations.tesseract import TesseractResult, run_tesseract

    def fake_process_pdf(ctx, opts, pdf, *, conn=None):
        return TesseractResult(pdf.stem, "fel" if pdf.stem == "a" else "ok",
                               "databasen låst" if pdf.stem == "a" else None)

    monkeypatch.setattr("operations.tesseract.process_pdf", fake_process_pdf)

    class Sink:
        def __init__(self) -> None:
            self.logs: list[tuple[str, str]] = []

        def write_log(self, message: str, level: str = "info") -> None:
            self.logs.append((message, level))

        def write_progress(self, update) -> None:
            pass

        def write_traceback(self, exc: BaseException) -> None:
            pass

    from operations.context import OperationContext

    sink = Sink()
    context = OperationContext(sink=sink, cancel_requested=lambda: False)
    options = TesseractOptions(
        inp=pdf_dir, ocr=tmp_path / "ocr", txt=tmp_path / "text", jobs=2
    )

    rc = run_tesseract(options, context)

    assert rc == 0
    assert any("misslyckades" in msg for msg, _ in sink.logs)
    assert ("a: databasen låst", "error") in sink.logs


# --- Blandade PDF:er, kärnfördelning och OCRmyPDF-tillägget -------------------

GOOD_PAGE = "Detta är en ren svensk mening med normala ord och tydlig struktur. " * 5


class _Tools:
    """Ersätter pdftotext och ocrmypdf: ``texts`` är sidtexten per PDF-innehåll."""

    def __init__(self, texts: dict[bytes, list[str]], ocr_result: bytes | None) -> None:
        self.texts = texts
        self.ocr_result = ocr_result
        self.ocr_calls: list[list[str]] = []

    def __call__(self, argv, *, cwd, env=None) -> int:
        argv = [str(a) for a in argv]
        if argv[0] == "pdftotext":
            pages = self.texts[Path(argv[-2]).read_bytes()]
            Path(argv[-1]).write_text("".join(p + "\f" for p in pages), encoding="utf-8")
            return 0
        self.ocr_calls.append(argv)
        if self.ocr_result is None:
            return 1
        Path(argv[-1]).write_bytes(self.ocr_result)
        return 0


def _process(tmp_path: Path, monkeypatch, tools: _Tools) -> tuple[str, str, bytes]:
    monkeypatch.setenv("STATE_DB", str(tmp_path / "state.db"))
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"original")
    options = TesseractOptions(inp=tmp_path, ocr=tmp_path / "ocr", txt=tmp_path / "text")
    options.ocr.mkdir()
    context = OperationContext(sink=TerminalSink(), cancel_requested=lambda: False)
    context.run_process = tools  # type: ignore[method-assign]
    result = process_pdf(context, options, pdf)
    return (result.status, (options.txt / "doc.txt").read_text(encoding="utf-8"),
            (options.ocr / "doc.pdf").read_bytes())


def test_image_pages_in_a_pdf_with_text_are_read(tmp_path: Path, monkeypatch) -> None:
    """Regression: en PDF med text på några sidor kopierades, och bildsidorna blev
    tomma (Gärningsmannaprofilen: 118 av 137 sidor)."""
    tools = _Tools({b"original": [GOOD_PAGE, " \n", GOOD_PAGE],
                    b"ocr": ["omskriven", "läst ur bilden", "omskriven"]}, b"ocr")

    status, text, pdf = _process(tmp_path, monkeypatch, tools)

    assert text == f"{GOOD_PAGE}\fläst ur bilden\f{GOOD_PAGE}\f"
    assert pdf == b"ocr"
    assert "text-finns" in status and "1 bildsidor" in status
    [argv] = tools.ocr_calls
    assert "--skip-text" in argv
    assert "--deskew" not in argv  # hade byggt om sidbilderna


def test_pdf_with_text_on_every_page_is_not_ocred(tmp_path: Path, monkeypatch) -> None:
    tools = _Tools({b"original": [GOOD_PAGE, GOOD_PAGE]}, b"ocr")

    _, text, pdf = _process(tmp_path, monkeypatch, tools)

    assert text == f"{GOOD_PAGE}\f{GOOD_PAGE}\f"
    assert pdf == b"original"
    assert tools.ocr_calls == []


def test_text_is_kept_when_the_image_pages_cannot_be_read(tmp_path: Path, monkeypatch) -> None:
    tools = _Tools({b"original": [GOOD_PAGE, ""]}, None)

    status, text, pdf = _process(tmp_path, monkeypatch, tools)

    assert text == f"{GOOD_PAGE}\f\f"
    assert pdf == b"original"
    assert status != "fel"


def test_plugin_is_used_first_and_never_in_the_fallbacks() -> None:
    first, *rest = build_ocr_attempts(mode="skip", common=[])

    plugin = Path(first[first.index("--plugin") + 1])
    assert plugin.is_file()
    assert all("--plugin" not in attempt for attempt in rest)


def _run_order(tmp_path: Path, monkeypatch, pages: dict[str, int], **kwargs):
    import pypdfium2 as pdfium

    from operations import tesseract as mod

    monkeypatch.setenv("STATE_DB", str(tmp_path / "state.db"))
    for name, count in pages.items():
        doc = pdfium.PdfDocument.new()
        for _ in range(count):
            doc.new_page(200, 300)
        doc.save(str(tmp_path / f"{name}.pdf"))
    seen: list[tuple[str, int]] = []

    def fake(ctx, options, pdf, *, conn=None):
        seen.append((pdf.stem, options.per_file_jobs))
        return mod.TesseractResult(pdf.stem, "ok")

    monkeypatch.setattr(mod, "process_pdf", fake)
    mod.run_tesseract(
        TesseractOptions(inp=tmp_path, ocr=tmp_path / "ocr", txt=tmp_path / "text", **kwargs),
        OperationContext(sink=TerminalSink(), cancel_requested=lambda: False))
    return seen


def test_longest_documents_start_first(tmp_path: Path, monkeypatch) -> None:
    seen = _run_order(tmp_path, monkeypatch, {"a": 1, "b": 5, "c": 3}, jobs=1, per_file_jobs=2)

    assert [stem for stem, _ in seen] == ["b", "c", "a"]


def test_unreadable_pdf_is_still_processed(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "trasig.pdf").write_bytes(b"inte en pdf")

    seen = _run_order(tmp_path, monkeypatch, {"a": 2}, jobs=1, per_file_jobs=2)

    assert [stem for stem, _ in seen] == ["a", "trasig"]


def test_few_files_share_all_cores(tmp_path: Path, monkeypatch) -> None:
    seen = _run_order(tmp_path, monkeypatch, {"a": 1, "b": 1}, jobs=8, per_file_jobs=2)

    assert {cores for _, cores in seen} == {8}


def test_many_files_keep_the_chosen_cores_per_file(tmp_path: Path, monkeypatch) -> None:
    seen = _run_order(tmp_path, monkeypatch, {str(i): 1 for i in range(9)}, jobs=8,
                      per_file_jobs=2)

    assert {cores for _, cores in seen} == {2}


@pytest.mark.skipif(not (shutil.which("ocrmypdf") and shutil.which("unpaper")
                         and shutil.which("tesseract")),
                    reason="ocrmypdf, unpaper och tesseract krävs")
def test_plugin_gives_the_same_text_and_page_image(tmp_path: Path) -> None:
    """Tillägget ändrar OCRmyPDF:s interna funktioner: slutar det passa en ny version
    märks det här, inte i arkivet."""
    import pypdfium2 as pdfium

    from operations.tesseract import OCRMYPDF_PLUGIN

    page = Image.new("RGB", (1240, 1754), "white")
    draw = ImageDraw.Draw(page)
    for row in range(8):
        draw.text((120, 200 + row * 90), f"Witness statement number {row} was signed here",
                  fill="black", font=ImageFont.load_default(40))
    page.rotate(1.5, fillcolor="white").save(tmp_path / "in.pdf", resolution=150)

    def run(name: str, *extra: str) -> tuple[str, bytes, str]:
        out = tmp_path / name
        log = subprocess.run(
            ["ocrmypdf", "-v", "1", "-l", "eng", "--jobs", "1", "--optimize", "0", "--clean",
             "--skip-text", "--deskew", *extra, str(tmp_path / "in.pdf"), str(out)],
            capture_output=True, text=True, check=True).stderr
        doc = pdfium.PdfDocument(out)
        return (doc[0].get_textpage().get_text_range(),
                doc[0].render(scale=2).to_pil().tobytes(), log)

    text, image, log = run("utan.pdf")
    fast_text, fast_image, fast_log = run("med.pdf", "--plugin", str(OCRMYPDF_PLUGIN))

    assert "Witness statement" in text
    assert (fast_text, fast_image) == (text, image)
    assert fast_log.count("'--psm', '2'") == 1
    assert "passar inte" not in fast_log


def test_pages_are_only_rotated_above_the_highest_wrong_confidence() -> None:
    """Tesseract vände 1 249 rätta sidor med säkerhet upp till 25,3; standarden är 14."""
    flags = _base_flags(TesseractOptions())

    assert float(flags[flags.index("--rotate-pages-threshold") + 1]) == ROTATE_THRESHOLD > 25.3


def _text_page() -> Image.Image:
    page = Image.new("RGB", (1240, 1754), "white")
    draw = ImageDraw.Draw(page)
    for row in range(14):
        draw.text((120, 200 + row * 90), f"Witness statement number {row} was signed here",
                  fill="black", font=ImageFont.load_default(40))
    return page


@pytest.mark.skipif(not (shutil.which("ocrmypdf") and shutil.which("tesseract")),
                    reason="ocrmypdf och tesseract krävs")
@pytest.mark.parametrize("turned", [0, 90, 180, 270])
def test_plugin_rotates_a_page_only_when_it_reads_better(tmp_path: Path, turned: int) -> None:
    """``guess`` är tesseracts gissning: rätt för vridna sidor, fel (180) för den rättvända."""
    import pypdfium2 as pdfium

    from operations.tesseract import OCRMYPDF_PLUGIN

    _text_page().rotate(turned, expand=True).save(tmp_path / "in.pdf", resolution=150)
    guess = {0: 180, 90: 270, 180: 180, 270: 90}[turned]
    liar = tmp_path / "gissning.py"
    liar.write_text(
        "from ocrmypdf._exec import tesseract\n"
        "from ocrmypdf.pluginspec import OrientationConfidence\n"
        f"tesseract.get_orientation = lambda *a, **k: OrientationConfidence({guess}, 20.0)\n",
        encoding="utf-8")

    subprocess.run(
        ["ocrmypdf", "-l", "eng", "--jobs", "1", "--optimize", "0", "--skip-text",
         "--rotate-pages", "--rotate-pages-threshold", str(ROTATE_THRESHOLD),
         "--plugin", str(OCRMYPDF_PLUGIN), "--plugin", str(liar),
         str(tmp_path / "in.pdf"), str(tmp_path / "ut.pdf")],
        capture_output=True, check=True)

    page = pdfium.PdfDocument(tmp_path / "ut.pdf")[0]
    assert page.get_width() < page.get_height()
    image = page.render(scale=1).to_pil().convert("L")
    top, bottom = (image.crop((0, y, image.width, y + 100)).getextrema()[0]
                   for y in (60, image.height - 160))
    assert top < 128 < bottom  # texten börjar högt upp på sidan, nederkanten är tom
