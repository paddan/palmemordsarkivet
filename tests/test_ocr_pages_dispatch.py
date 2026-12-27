"""Tester för motorvalet i ``run_ocr_pages``: tesseract, vision, surya och detect-only.

Motorerna fejkas vid systemgränsen (underprocessen respektive Surya-modellerna), så
att kommandon, PNG-hantering och textlager går genom den riktiga koden. Motorerna
``surya-layout`` och ``llm-vision`` har egna testfiler.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

import db as state_db
import ocr_pages
from operations.context import OperationContext


class _Sink:
    def write_log(self, message: str, level: str = "info") -> None:
        return None

    def write_progress(self, update: object) -> None:
        return None

    def write_traceback(self, exc: BaseException) -> None:
        return None


class _Engines:
    """Fejkade motorer: ``texts`` ger svaret per PNG-namn, ``lines`` Suryas rader."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []
        self.surya_sizes: list[tuple[int, int]] = []
        self.texts: dict[str, str] = {}
        self.lines: list[tuple[str, list[int]]] = []

    def run(self, cmd: list[str], **_kwargs) -> subprocess.CompletedProcess:
        self.commands.append(cmd)
        png = Path(cmd[1])
        assert png.exists(), "motorn fick en sökväg till en PNG som inte finns"
        text = self.texts.get(png.name)
        if text is None:
            return subprocess.CompletedProcess(cmd, 1, b"", b"trasig sida")
        if cmd[0] == "ocrit":
            out_dir = Path(cmd[cmd.index("-o") + 1])
            (out_dir / f"{png.stem}.txt").write_text(text, encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        return subprocess.CompletedProcess(cmd, 0, text.encode(), b"")

    def recognize(self, images, det_predictor=None):
        self.surya_sizes.append(images[0].size)
        return [SimpleNamespace(
            text_lines=[SimpleNamespace(text=t, bbox=b) for t, b in self.lines]
        )]


@pytest.fixture
def engines(monkeypatch) -> _Engines:
    fake = _Engines()
    monkeypatch.setattr(ocr_pages.shutil, "which", lambda name: f"/fejk/{name}")
    monkeypatch.setattr(ocr_pages.subprocess, "run", fake.run)
    monkeypatch.setattr(ocr_pages, "_surya_load", lambda: (fake.recognize, object()))
    return fake


@pytest.fixture
def errors(monkeypatch) -> list[tuple]:
    logged: list[tuple] = []
    monkeypatch.setattr(ocr_pages, "log_error", lambda *args: logged.append(args))
    return logged


@pytest.fixture
def images(monkeypatch) -> dict[int, Image.Image]:
    """Färdiga sidbilder i stället för en renderad PDF (en vit sida som standard)."""
    pages = {1: Image.new("RGB", (200, 400), "white")}
    monkeypatch.setattr(
        ocr_pages, "render_pages", lambda path, dpi, needed=None: iter(sorted(pages.items()))
    )
    return pages


@pytest.fixture
def run(tmp_path, errors):
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.7")

    def _run(engine: str, **kwargs) -> tuple[int, dict]:
        params: dict = {
            "inp": pdf, "out_dir": str(tmp_path / "pages"), "engine": engine,
            "langs": "swe+eng", "dpi": 72, "pages": None, "ocr_dir": None,
            "no_update_pdf": False, "no_detect_redactions": False, "txt_dir": None,
        }
        params.update(kwargs)
        ctx = OperationContext(sink=_Sink(), cancel_requested=lambda: False)
        rc = ocr_pages.run_ocr_pages(**params, context=ctx)
        conn = state_db.connect()
        state_db.init_schema(conn)
        stem = Path(params["inp"]).stem
        rows = {r["page_num"]: r for r in state_db.get_pages_for_stem(conn, stem)}
        conn.close()
        return rc, rows

    return _run


def _black_bar(y0: int, y1: int) -> Image.Image:
    image = Image.new("RGB", (200, 400), "white")
    ImageDraw.Draw(image).rectangle((20, y0, 180, y1), fill="black")
    return image


def test_tesseract_reads_the_page_png_in_the_chosen_languages(
    engines, images, run, tmp_path
) -> None:
    engines.texts = {"page-001.png": "läst av tesseract"}

    rc, rows = run("tesseract")

    png = tmp_path / "pages" / "doc" / "page-001.png"
    assert rc == 0
    assert engines.commands == [["tesseract", str(png), "-", "-l", "swe+eng"]]
    assert engines.surya_sizes == []
    assert (rows[1]["engine"], rows[1]["text"]) == ("tesseract", "läst av tesseract")


def test_vision_reads_the_page_with_ocrit(engines, images, run) -> None:
    engines.texts = {"page-001.png": "läst av vision"}

    rc, rows = run("vision")

    assert rc == 0
    assert [cmd[0] for cmd in engines.commands] == ["ocrit"]
    assert engines.surya_sizes == []
    assert (rows[1]["engine"], rows[1]["text"]) == ("vision", "läst av vision")


def test_surya_reads_the_image_without_subprocess_or_png(
    engines, images, run, tmp_path
) -> None:
    engines.lines = [("rad ett", [10, 10, 100, 20]), ("rad två", [10, 30, 100, 40])]

    rc, rows = run("surya")

    assert rc == 0
    assert engines.commands == []
    assert engines.surya_sizes == [(200, 400)]
    assert list((tmp_path / "pages" / "doc").iterdir()) == []
    assert (rows[1]["engine"], rows[1]["text"]) == ("surya", "rad ett\nrad två")


@pytest.fixture
def two_page_pdf(tmp_path) -> Path:
    pymupdf = pytest.importorskip("pymupdf")
    path = tmp_path / "riktig.pdf"
    doc = pymupdf.open()
    for n in (1, 2):
        doc.new_page().insert_text((72, 72), f"original {n}")
    doc.save(str(path))
    doc.close()
    return path


def _pdf_texts(path: Path) -> list[str]:
    import pymupdf

    with pymupdf.open(str(path)) as doc:
        return [page.get_text().strip() for page in doc]


def test_surya_patches_the_text_layer_of_read_pages_only(
    engines, run, two_page_pdf, tmp_path
) -> None:
    engines.lines = [("suryas rad", [72, 60, 400, 80])]

    rc, rows = run("surya", inp=two_page_pdf, pages="1", ocr_dir=str(tmp_path / "ocr"))

    assert rc == 0
    assert rows[1]["text"] == "suryas rad"
    assert _pdf_texts(tmp_path / "ocr" / "riktig.pdf") == ["suryas rad", "original 2"]
    assert _pdf_texts(two_page_pdf) == ["original 1", "original 2"]


@pytest.mark.parametrize(("engine", "no_update_pdf"), [("surya", True), ("tesseract", False)])
def test_ocr_pdf_is_left_alone(
    engine, no_update_pdf, engines, images, run, tmp_path
) -> None:
    """Textlagret skrivs bara av Surya, och inte med --no-update-pdf."""
    engines.texts = {"page-001.png": "text"}
    engines.lines = [("text", [10, 10, 100, 20])]
    ocr_dir = tmp_path / "ocr"

    rc, rows = run(engine, ocr_dir=str(ocr_dir), no_update_pdf=no_update_pdf)

    assert rc == 0 and rows[1]["text"] == "text"
    assert not ocr_dir.exists()


def test_redaction_is_placed_by_surya_line_boxes(engines, images, run, tmp_path) -> None:
    """Alla rader ligger ovanför blocket: rutorna ger rätt plats, radandelen inte."""
    images[1] = _black_bar(190, 210)
    engines.lines = [("ett", [10, 10, 100, 20]), ("två", [10, 30, 100, 40])]

    _, with_boxes = run("surya", ocr_dir=str(tmp_path / "ocr"))

    assert with_boxes[1]["text"] == "ett\ntvå\n[MASKAD]"


@pytest.mark.parametrize("engine", ["tesseract", "vision", "surya"])
def test_redaction_without_line_boxes_is_placed_by_height(
    engine, engines, images, run
) -> None:
    images[1] = _black_bar(190, 210)
    engines.texts = {"page-001.png": "ett\ntvå"}
    engines.lines = [("ett", [10, 10, 100, 20]), ("två", [10, 30, 100, 40])]

    _, rows = run(engine)

    assert rows[1]["text"] == "ett\n[MASKAD]\ntvå"


def test_failed_page_is_logged_and_the_next_page_is_read(
    engines, images, run, errors
) -> None:
    images[2] = images[1]
    engines.texts = {"page-002.png": "sida två"}  # sida 1 ger felkod från motorn

    rc, rows = run("tesseract")

    assert rc == 0
    assert {n: r["text"] for n, r in rows.items()} == {2: "sida två"}
    assert errors == [("ocr_pages", "doc.pdf#p1", "trasig sida")]


def test_page_already_read_by_another_engine_is_not_read_again(
    engines, images, run
) -> None:
    images[2] = images[1]
    engines.texts = {"page-001.png": "tesseract ett"}
    run("tesseract", pages="1")
    engines.lines = [("surya", [10, 10, 100, 20])]

    rc, rows = run("surya")

    assert rc == 0
    assert len(engines.surya_sizes) == 1
    assert {n: (r["engine"], r["text"]) for n, r in rows.items()} == {
        1: ("tesseract", "tesseract ett"), 2: ("surya", "surya"),
    }


def test_requested_page_missing_from_the_pdf_is_recorded_as_tried(
    engines, images, run
) -> None:
    rc, rows = run("surya", pages="7")

    assert rc == 0
    assert engines.surya_sizes == []
    assert {n: (r["engine"], r["text"], r["score"]) for n, r in rows.items()} == {
        7: ("surya", "", 0.0),
    }


def test_detect_only_marks_the_text_file_without_ocr(
    engines, images, run, tmp_path
) -> None:
    images[1] = _black_bar(190, 210)
    txt_dir = tmp_path / "text"
    txt_dir.mkdir()
    (txt_dir / "doc.txt").write_text("ett\ntvå", encoding="utf-8")

    rc, rows = run("detect-only", out_dir=None, txt_dir=str(txt_dir))

    assert rc == 0
    assert (txt_dir / "doc.txt").read_text(encoding="utf-8") == "ett\n[MASKAD]\ntvå"
    assert engines.commands == [] and engines.surya_sizes == []
    assert rows == {}


@pytest.mark.parametrize("bad", [{"out_dir": None}, {"pages": "1,två"}, {"inp": Path("saknas.pdf")}])
def test_invalid_input_stops_before_ocr(bad, engines, images, run) -> None:
    rc, rows = run("tesseract", **bad)

    assert rc == 1
    assert engines.commands == [] and rows == {}


def test_only_the_pages_to_read_are_rendered(engines, run, tmp_path, monkeypatch) -> None:
    """Rendering i 300 dpi av alla sidor i ett långt dokument tog längre tid än
    OCR:en när bara någon enstaka sida skulle läsas."""
    import pypdfium2 as pdfium

    pdf = tmp_path / "lang.pdf"
    doc = pdfium.PdfDocument.new()
    for _ in range(4):
        doc.new_page(200, 300)
    doc.save(str(pdf))
    rendered: list[int] = []
    render = pdfium.PdfPage.render

    def spy(page, **kwargs):
        rendered.append(1)
        return render(page, **kwargs)

    monkeypatch.setattr(pdfium.PdfPage, "render", spy)
    engines.texts = {"page-003.png": "sida tre", "page-004.png": "sida fyra"}

    run("tesseract", inp=pdf, pages="3")
    rc, rows = run("tesseract", inp=pdf, pages="3,4")

    assert rc == 0
    assert sorted(rows) == [3, 4]
    assert len(rendered) == 2


def test_rescan_leaves_no_page_images_behind(engines, images, run, tmp_path) -> None:
    """Under --force läses bilden aldrig igen; annars lämnar en massomskanning
    flera megabyte per sida på disken."""
    engines.texts = {"page-001.png": "läst"}

    rc, rows = run("tesseract", pages="1", force=True)

    assert (rc, rows[1]["text"]) == (0, "läst")
    assert not (tmp_path / "pages" / "doc" / "page-001.png").exists()


def test_reading_the_ocr_copy_keeps_the_documents_source(engines, images, run, tmp_path) -> None:
    """OCR-kopian ligger utanför wpu_files: utan skyddet blev ett wpu-dokument palme."""
    copy = tmp_path / "generated" / "ocr" / "doc.pdf"
    copy.parent.mkdir(parents=True)
    copy.write_bytes(b"%PDF-1.7")
    conn = state_db.connect()
    state_db.init_schema(conn)
    state_db.upsert_pdf_file(conn, pdf_stem="doc", source="wpu",
                             pdf_path="downloaded/wpu_files/doc.pdf")
    engines.texts = {"page-001.png": "läst"}

    rc, rows = run("tesseract", inp=copy, pages="1", force=True)

    row = state_db.get_pdf_file(conn, "doc")
    conn.close()
    assert (rc, rows[1]["text"]) == (0, "läst")
    assert (row["source"], row["pdf_path"]) == ("wpu", "downloaded/wpu_files/doc.pdf")
