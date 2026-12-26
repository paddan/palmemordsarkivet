"""Registry för projektets gemensamma operationsdefinitioner."""

from __future__ import annotations

import os
from pathlib import Path

from .models import OperationDefinition, ParameterDefinition, ParameterKind


class OperationRegistry:
    """Samlar operationer som kan användas från CLI och administration."""

    def __init__(self) -> None:
        self._definitions: dict[str, OperationDefinition] = {}

    def register(self, definition: OperationDefinition) -> OperationDefinition:
        """Registrera en operation och avvisa dubbla identiteter."""
        if definition.id in self._definitions:
            raise ValueError(f"Operationen {definition.id!r} är redan registrerad")
        self._definitions[definition.id] = definition
        return definition

    def get(self, operation_id: str) -> OperationDefinition:
        """Hämta en operation eller ge ett svenskt felmeddelande."""
        try:
            return self._definitions[operation_id]
        except KeyError as exc:
            raise KeyError(f"Okänd operation: {operation_id}") from exc

    def admin_operations(self) -> tuple[OperationDefinition, ...]:
        """Returnera administrationssynliga operationer i visningsordning."""
        return tuple(
            sorted(
                (definition for definition in self._definitions.values() if definition.admin_visible),
                key=lambda definition: (definition.group, definition.label),
            )
        )

    def all_operations(self) -> tuple[OperationDefinition, ...]:
        """Returnera samtliga operationer, även de som bara körs från CLI:t.

        Används för att kontrollera att varje operation nås från ett
        ``scripts``-entrypoint (och därmed från sin shell-genväg).
        """
        return tuple(self._definitions.values())


_registry = OperationRegistry()

ROOT = Path(__file__).resolve().parents[2]

# Kärnor som lämnas åt systemet och webbgränssnittet när CPU-bundna steg körs.
RESERVED_CORES = 2
# Kärnor varje ocrmypdf-körning får (``--per-file-jobs``) om inget annat anges.
DEFAULT_PER_FILE_JOBS = 2


def cpu_jobs(per_worker: int = 1) -> int:
    """Standardantal parallella arbetare för ett CPU-bundet steg.

    Datorns kärnor minus ``RESERVED_CORES``, delat med hur många kärnor varje
    arbetare själv använder (ocrmypdf kör ``per_file_jobs`` kärnor per fil).
    Okänt antal kärnor räknas som 4; resultatet är aldrig under 1.
    """
    cores = os.cpu_count() or 4
    return max(1, (cores - RESERVED_CORES) // max(1, per_worker))


def _env_int(name: str, default: int) -> int:
    """Heltal ur miljön (t.ex. ``JOBS``) med ``default`` när variabeln saknas."""
    value = os.environ.get(name)
    return int(value) if value else default


_PER_FILE_JOBS = _env_int("PER_FILE_JOBS", DEFAULT_PER_FILE_JOBS)
# OCR: filer × kärnor per fil ska rymmas i datorns kärnor.
_OCR_JOBS = _env_int("JOBS", cpu_jobs(_PER_FILE_JOBS))
# Steg där varje arbetare är en Python-process på en kärna.
_CPU_JOBS = _env_int("JOBS", cpu_jobs())
# LLM-anrop är nätverksbundna och styrs av leverantörens gränser, inte kärnorna.
_LLM_JOBS = _env_int("JOBS", 4)


def _p(name: str, flags: str, kind: ParameterKind, default, help_: str, **kw) -> ParameterDefinition:
    return ParameterDefinition(name, (flags,), kind, default, help_, **kw)


def _validate_merge_pages(params) -> None:
    """Kräv exakt en av --stem och --all för merge-pages."""
    if bool(params.get("stem")) == bool(params.get("all")):
        raise ValueError("Ange exakt en av --stem och --all")


def _register_pipeline_operations() -> None:
    """Registrera pipeline-operationerna (hela pipelinen och nedladdningarna)."""
    from . import adapters
    from .pipeline import PipelineOptions, run_pipeline

    _registry.register(OperationDefinition(
        id="run-pipeline", label="Full pipeline", group="Pipeline",
        description="Hela pipelinen: download → OCR → (LLM) → översättning → ingest.",
        parameters=(
            _p("root", "--root", "path", ROOT, "Projektrot"),
            _p("skip_wpu", "--skip-wpu", "bool", False, "Hoppa över wpu.nu-nedladdning"),
            _p("skip_redo", "--skip-redo", "bool", False, "Hoppa över Surya-steget"),
            _p("skip_translate", "--skip-translate", "bool", False,
               "Hoppa över översättningen till svenska"),
            _p("with_llm", "--with-llm", "bool", False, "Kör LLM-korrigering"),
            _p("profile", "--profile", "str", "", "LLM-konfiguration att använda"),
            _p("jobs", "--jobs", "int", _OCR_JOBS, "Parallella processer"),
            _p("test_limit", "--test", "int", 0, "Testläge: N filer"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=lambda ctx, params: run_pipeline(PipelineOptions(**params), ctx),
    ))

    _registry.register(OperationDefinition(
        id="download", label="Ladda ned palme-PDF:er", group="Pipeline",
        description="Ladda ned PDF:er från palmemordsarkivet.se.",
        parameters=(
            _p("root", "--root", "path", ROOT, "Projektrot"),
            _p("out", "--out", "path", ROOT / "downloaded" / "files", "Målmapp"),
            _p("sheet_id", "--sheet-id", "str", "", "Google Sheets-ID"),
            _p("dry_run", "--dry-run", "bool", False, "Lista utan att ladda ned"),
            _p("limit", "--limit", "int", 0, "Begränsa till N filer"),
            _p("rebuild", "--rebuild", "bool", False, "Ladda ned igen"),
        ),
        # Nedladdning körs som första steg i run-pipeline; engångshämtningar görs
        # med scripts/download.py, så formuläret behövs inte i adminsidan.
        admin_visible=False, mutating=True, confirmation=None,
        run=adapters.download_adapter,
    ))

    _registry.register(OperationDefinition(
        id="download-wpu", label="Ladda ned wpu-PDF:er", group="Pipeline",
        description="Ladda ned PDF:er från wpu.nu.",
        parameters=(
            _p("root", "--root", "path", ROOT, "Projektrot"),
            _p("out", "--out", "path", ROOT / "downloaded" / "wpu_files", "Målmapp"),
            _p("dry_run", "--dry-run", "bool", False, "Lista utan att ladda ned"),
            _p("limit", "--limit", "int", 0, "Begränsa till N filer"),
            _p("rebuild", "--rebuild", "bool", False, "Ladda ned igen"),
        ),
        admin_visible=False, mutating=True, confirmation=None,
        run=adapters.download_wpu_adapter,
    ))


def _register_ocr_operations() -> None:
    """Registrera OCR-operationerna för Tesseract, redaktioner och sammanslagning."""
    from . import adapters
    from .ocr import OcrOptions, run_ocr
    from .tesseract import TesseractOptions, run_tesseract

    _registry.register(OperationDefinition(
        id="ocr", label="Full OCR", group="OCR",
        description="Tesseract → Surya-fallback → merge → redactions → normalize → quality → redo.",
        parameters=(
            _p("root", "--root", "path", ROOT, "Projektrot"),
            _p("skip_redo", "--skip-redo", "bool", False, "Hoppa över Surya-redo"),
            _p("fallback_only", "--fallback-failed", "bool", False, "Bara Surya-fallback"),
            _p("redo_only", "--redo", "bool", False, "Hoppa direkt till redo-logiken"),
            _p("mode", "--mode", "choice", "pages", "Redo-läge", choices=("pages", "files")),
            _p("source", "--source", "choice", "any", "Källtyp för redo", choices=("text-layer", "ocr", "any")),
            _p("surya_engine", "--surya-engine", "choice", "lines", "Surya-motor", choices=("lines", "layout")),
            _p("no_update_pdf", "--no-update-pdf", "bool", False, "Hoppa över PDF-textlager-patch efter Surya"),
            _p("inp", "--in", "path", ROOT / "downloaded" / "files", "Ingångskatalog med PDF:er"),
            _p("ocr", "--ocr", "path", ROOT / "generated" / "ocr", "Output-katalog för OCR-PDF:er"),
            _p("txt", "--txt", "path", ROOT / "generated" / "text", "Output-katalog för .txt"),
            _p("pages_out", "--pages-out", "path", ROOT / "generated" / "text_pages", "Per-sida-output"),
            _p("jobs", "--jobs", "int", _OCR_JOBS, "Parallella processer"),
            _p("per_file_jobs", "--per-file-jobs", "int", _PER_FILE_JOBS, "CPU-kärnor per fil"),
            _p("threshold", "--threshold", "float", 50.0, "Score-tröskel"),
            _p("files_from", "--from-list", "path", None, "Filstam-lista"),
            _p("retry_failed", "--retry-failed", "bool", False, "Kör om misslyckade"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=lambda ctx, params: run_ocr(OcrOptions(**params), ctx),
    ))

    _registry.register(OperationDefinition(
        id="ocr-tesseract", label="Tesseract-OCR", group="OCR",
        description="Tesseract-OCR med retries och state-spårning.",
        parameters=(
            _p("root", "--root", "path", ROOT, "Projektrot"),
            _p("inp", "--in", "path", ROOT / "downloaded" / "files", "Ingångskatalog"),
            _p("ocr", "--ocr", "path", ROOT / "generated" / "ocr", "Output-katalog för OCR-PDF:er"),
            _p("txt", "--txt", "path", ROOT / "generated" / "text", "Output-katalog för .txt"),
            _p("tessdata", "--tessdata", "path", ROOT / "tessdata", "Tessdata-katalog"),
            _p("user_words", "--user-words", "path", ROOT / "tessdata" / "swe.user-words", "swe.user-words"),
            _p("user_words_auto", "--user-words-auto", "path", ROOT / "tessdata" / "swe.user-words.auto", "swe.user-words.auto"),
            _p("tess_config", "--tess-config", "path", ROOT / "tessdata" / "tesseract.config", "tesseract.config"),
            _p("psm", "--psm", "int", 6, "Page segmentation mode"),
            _p("langs", "--langs", "str", "swe", "Tesseract-språk"),
            _p("jobs", "--jobs", "int", _OCR_JOBS, "Parallella filer"),
            _p("per_file_jobs", "--per-file-jobs", "int", _PER_FILE_JOBS, "CPU-kärnor per fil"),
            _p("min_text_chars", "--min-text-chars", "int", 200, "Tröskel för \"har redan text\""),
            _p("image_dpi", "--image-dpi", "int", 300, "Bild-DPI för OCR"),
            _p("errors_log", "--errors-log", "path", ROOT / "generated" / "errors.log", "Fellogg"),
            _p("files_from", "--files-from", "path", None, "Filstam-lista"),
            _p("retry_failed", "--retry-failed", "bool", False, "Kör om misslyckade"),
            _p("retry_blacklist", "--retry-blacklist", "bool", False, "Återaktivera blacklistade"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=lambda ctx, params: run_tesseract(TesseractOptions(**params), ctx),
    ))

    _registry.register(OperationDefinition(
        id="detect-redactions", label="Maskeringsdetektering", group="OCR",
        description="Detektera maskeringsblock och infoga [MASKAD].",
        parameters=(
            _p("root", "--root", "path", ROOT, "Projektrot"),
            _p("inp", "--in", "path", ROOT / "downloaded" / "files", "PDF-katalog"),
            _p("txt", "--txt", "path", ROOT / "generated" / "text", "Text-katalog"),
            _p("jobs", "--jobs", "int", _CPU_JOBS, "Parallella processer"),
            _p("dpi", "--dpi", "int", 72, "Render-DPI"),
            _p("rebuild", "--rebuild", "bool", False, "Kör om alla"),
            _p("rebuild_text", "--rebuild-text", "bool", False, "Regenerera text"),
            _p("files_from", "--files-from", "path", None, "Filstam-lista"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.detect_redactions_adapter,
    ))

    _registry.register(OperationDefinition(
        id="merge-pages", label="Slå ihop per-sida-text", group="OCR",
        description="Slå ihop pdf_pages-sidor in i text/<stem>.txt.",
        parameters=(
            _p("stem", "--stem", "str", None, "Enskild filstam"),
            _p("all", "--all", "bool", False, "Alla stems med sidor"),
            _p("txt_dir", "--txt-dir", "path", ROOT / "generated" / "text", "Text-katalog"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.merge_pages_adapter,
        validate=_validate_merge_pages,
    ))

    _registry.register(OperationDefinition(
        id="merge-wpu", label="Jämför wpu mot palme", group="OCR",
        description="Jämför wpu och palme; raderar förloraren.",
        parameters=(
            _p("root", "--root", "path", ROOT, "Projektrot"),
            _p("dry_run", "--dry-run", "bool", False, "Visa utan att radera"),
            _p("rebuild", "--rebuild", "bool", False, "Ignorera wpu_decisions"),
            _p("margin", "--margin", "float", 5.0, "Poängfördel"),
            _p("wpu_dir", "--files-wpu", "path", ROOT / "downloaded" / "wpu_files", "wpu-PDF-katalog"),
            _p("text_dir", "--text-dir", "path", ROOT / "generated" / "text", "Text-katalog"),
            _p("ocr_dir", "--ocr-dir", "path", ROOT / "generated" / "ocr", "OCR-katalog"),
            _p("jobs", "--jobs", "int", _CPU_JOBS, "Parallella processer"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.merge_wpu_adapter,
    ))


def _register_quality_llm_operations() -> None:
    """Registrera användarordlistan och LLM-korrigeringen av OCR-text."""
    from . import adapters

    _registry.register(OperationDefinition(
        id="build-user-words", label="Användarordlista", group="Kvalitet",
        description="Bygg Tesseract user-words från OCR-text.",
        parameters=(
            _p("root", "--root", "path", ROOT, "Projektrot"),
            _p("text_dir", "--text-dir", "path", ROOT / "generated" / "text", "Text-katalog"),
            _p("out", "--out", "path", ROOT / "tessdata" / "swe.user-words.auto", "Output-fil"),
            _p("user_words", "--user-words", "path", ROOT / "tessdata" / "swe.user-words", "Befintliga ord"),
            _p("min_freq", "--min-freq", "int", 0, "Minsta frekvens"),
            _p("rebuild", "--rebuild", "bool", False, "Ignorera cache"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.build_user_words_adapter,
    ))

    _registry.register(OperationDefinition(
        id="llm-correct", label="LLM-korrigering", group="Kvalitet",
        description="LLM-korrigera dåliga OCR-sidor.",
        parameters=(
            _p("profile", "--profile", "str", "", "LLM-konfiguration att använda"),
            _p("threshold", "--threshold", "float", 50.0, "Score-tröskel"),
            _p("provider", "--provider", "str", "", "LLM-provider"),
            _p("model", "--model", "str", "", "Modellnamn"),
            _p("base_url", "--base-url", "str", "", "API-URL"),
            _p("api_key", "--api-key", "str", "", "API-nyckel", secret=True),
            _p("txt", "--txt", "path", ROOT / "generated" / "text", "Text-katalog"),
            _p("root", "--root", "path", ROOT, "Projektrot"),
            _p("jobs", "--jobs", "int", _LLM_JOBS, "Parallella anrop"),
            _p("dry_run", "--dry-run", "bool", False, "Visa utan att skriva"),
            _p("test", "--test", "str", None, "Korrigera en enskild fil"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.llm_correct_adapter,
    ))


def _register_translate_operation() -> None:
    """Registrera översättningen av sidor på andra språk."""
    from . import adapters

    _registry.register(OperationDefinition(
        id="translate", label="Översätt till svenska", group="Kvalitet",
        description="Översätt läsbara sidor på andra språk till svenska, vid sidan av originalet.",
        parameters=(
            _p("profile", "--profile", "str", "", "LLM-konfiguration att använda"),
            _p("dry_run", "--dry-run", "bool", False, "Visa utan att översätta"),
            _p("limit", "--limit", "int", 0, "Högst så många sidor (0 = alla)"),
            _p("min_score", "--min-score", "float", 60.0, "Lägsta sidpoäng"),
            _p("retry_rejected", "--retry-rejected", "bool", False,
               "Försök igen med sidor som underkänts"),
            _p("jobs", "--jobs", "int", 1, "Parallella anrop"),
            _p("text_dir", "--text-dir", "path", ROOT / "generated" / "text", "Text-katalog"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.translate_adapter,
    ))


def _register_page_ocr_operations() -> None:
    """Registrera OCR per sida."""
    from . import adapters

    _registry.register(OperationDefinition(
        id="ocr-pages", label="Sid-OCR", group="OCR",
        description="OCR per sida (Tesseract/Surya/vision).",
        parameters=(
            _p("root", "--root", "path", ROOT, "Projektrot"),
            _p("in", "--in", "path", None, "PDF-fil", required=True),
            _p("out_dir", "--out-dir", "path", ROOT / "generated" / "text_pages", "Output-katalog"),
            _p("engine", "--engine", "choice", "tesseract", "Motor", choices=("tesseract", "vision", "surya", "surya-layout", "detect-only")),
            _p("langs", "--langs", "str", "swe", "Tesseract-språk"),
            _p("dpi", "--dpi", "int", 300, "Render-DPI"),
            _p("pages", "--pages", "str", None, "Kommaseparerade sidnummer"),
            _p("ocr_dir", "--ocr-dir", "path", None, "OCR-PDF-katalog"),
            _p("no_update_pdf", "--no-update-pdf", "bool", False, "Stäng av PDF-patch"),
            _p("no_detect_redactions", "--no-detect-redactions", "bool", False, "Stäng av maskeringsdetektering"),
            _p("txt_dir", "--txt-dir", "path", None, "Text-katalog"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.ocr_pages_adapter,
    ))

    _registry.register(OperationDefinition(
        id="rescan-page", label="Skanna om sida", group="OCR",
        description=(
            "Skanna om en enda sida med vald motor och spara den tidigare läsningen "
            "i historiken, eller återställ en historisk läsning (--restore-reading)."
        ),
        parameters=(
            _p("root", "--root", "path", ROOT, "Projektrot"),
            _p("pdf_stem", "--pdf-stem", "str", None, "Dokumentets filstam", required=True),
            _p("page", "--page", "int", None, "Sidnummer (1-baserat)", required=True),
            _p("engine", "--engine", "choice", "surya-layout", "OCR-motor",
               choices=("surya-layout", "surya", "tesseract", "vision", "llm-vision")),
            _p("profile", "--profile", "str", "",
               "LLM-profil som läser sidbilden (krävs för llm-vision)"),
            # Sätts bara av Sidgranskning (Återställ); dolt i Admin-formuläret.
            _p("restore_reading", "--restore-reading", "int", None,
               "Återställ historisk läsning med detta id i stället för att OCR:a"),
            _p("dpi", "--dpi", "int", 300, "Render-DPI"),
            _p("reindex", "--no-reindex", "bool", True,
               "Hoppa över omindexeringen av dokumentet efteråt"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.rescan_page_adapter,
    ))

    _registry.register(OperationDefinition(
        id="rescan-pages", label="Skanna om sidor", group="OCR",
        description=(
            "Skanna om alla sidor med låg kvalitetspoäng med vald motor och behåll "
            "den bättre läsningen; den sämre sparas i historiken."
        ),
        parameters=(
            _p("root", "--root", "path", ROOT, "Projektrot"),
            _p("engine", "--engine", "choice", "surya-layout", "OCR-motor",
               choices=("surya-layout", "surya", "tesseract", "vision", "llm-vision")),
            _p("profile", "--profile", "str", "",
               "LLM-profil som läser sidbilderna (krävs för llm-vision)"),
            _p("pdf_stem", "--pdf-stem", "str", None,
               "Bara detta dokument: alla sidor som inte redan lästs med motorn, oavsett tröskel"),
            _p("empty_pages", "--empty-pages", "bool", False,
               "Läs sidorna som saknar läsbar text i stället för dem med låg poäng"),
            _p("threshold", "--threshold", "float", 70.0,
               "Poängtröskel; med --empty-pages lägsta poäng för den nya läsningen"),
            _p("source", "--source", "choice", "any", "Källa", choices=("any", "files", "wpu")),
            _p("max_pages", "--max-pages", "int", 0, "Högst antal sidor (0 = alla)"),
            _p("dry_run", "--dry-run", "bool", False, "Visa urvalet utan att skanna"),
            _p("force", "--force", "bool", False,
               "Den nya läsningen ersätter alltid den gamla (ingen poängjämförelse); "
               "sidor som redan lästs med motorn hoppas ändå över"),
            _p("reindex", "--no-reindex", "bool", True,
               "Hoppa över omindexeringen av dokumenten efteråt"),
            _p("jobs", "--jobs", "int", _LLM_JOBS, "Parallella dokument (llm-vision och tesseract)"),
            _p("dpi", "--dpi", "int", 300, "Render-DPI"),
        ),
        admin_visible=True, mutating=True,
        confirmation=(
            "Jag förstår att alla valda sidor (upp till Högst antal sidor) läses om och "
            "att den bättre läsningen blir gällande. Med llm-vision och en extern profil "
            "skickas sidbilderna till en extern tjänst, med kostnad per sida."
        ),
        run=adapters.rescan_pages_adapter,
    ))


def _register_graph_operations() -> None:
    """Registrera grafens laddning, granskning och synk mot Neo4j."""
    from . import adapters

    _registry.register(OperationDefinition(
        id="neo4j-backup", label="Säkerhetskopiera granskning", group="Extraktion och graf",
        description="Spara mordnattens granskningsbeslut och rättningar som JSON.",
        parameters=(
            _p("uri", "--uri", "str", "bolt://localhost:7687", "Neo4j-URI"),
            _p("user", "--user", "str", "neo4j", "Användare"),
            _p("out_dir", "--out-dir", "path", ROOT / "generated" / "neo4j-backup", "Katalog för kopior"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.neo4j_backup_adapter,
    ))
    _registry.register(OperationDefinition(
        id="neo4j-restore", label="Återställ granskning", group="Extraktion och graf",
        description="Återställ mordnattens granskningsbeslut ur en JSON-kopia.",
        parameters=(
            _p("uri", "--uri", "str", "bolt://localhost:7687", "Neo4j-URI"),
            _p("user", "--user", "str", "neo4j", "Användare"),
            _p("file", "--file", "path", "", "Kopia att återställa", required=True),
        ),
        admin_visible=True, mutating=True,
        confirmation="Granskningsbesluten i kopian ersätter motsvarande beslut i grafen.",
        run=adapters.neo4j_restore_adapter,
    ))

    _registry.register(OperationDefinition(
        id="load-graph", label="Ladda grafdata", group="Extraktion och graf",
        description="Ladda doc_entities till Neo4j.",
        parameters=(
            _p("uri", "--uri", "str", "bolt://localhost:7687", "Neo4j-URI"),
            _p("user", "--user", "str", "neo4j", "Användare"),
            _p("batch", "--batch", "int", 1000, "Rader per skrivbatch"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.load_graph_adapter,
    ))

    _registry.register(OperationDefinition(
        id="load-documents", label="Ladda dokumentnoder", group="Extraktion och graf",
        description="Läs in alla dokument och sidor med metadata i Neo4j.",
        parameters=(
            _p("uri", "--uri", "str", "bolt://localhost:7687", "Neo4j-URI"),
            _p("user", "--user", "str", "neo4j", "Användare"),
            _p("batch", "--batch", "int", 1000, "Rader per skrivbatch"),
            _p("text_dir", "--text-dir", "path", ROOT / "generated" / "text", "Text-katalog"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.load_documents_adapter,
    ))

    _registry.register(OperationDefinition(
        id="extract-mordnatten", label="Extrahera mordnatten", group="Extraktion och graf",
        description="Extrahera observationer från mordnatten ur utvalda sidor och läs in "
                    "dem i grafen.",
        parameters=(
            _p("profile", "--profile", "str", "", "LLM-konfiguration"),
            _p("max_pages", "--max-pages", "int", 100, "Max antal sidor"),
            _p("dry_run", "--dry-run", "bool", False, "Visa urval och kostnad utan att köra"),
            _p("force", "--force", "bool", False,
               "Extrahera om även granskade sidor vid ny schemaversion"),
            _p("load_only", "--load-only", "bool", False, "Bara inläsning i grafen"),
            _p("jobs", "--jobs", "int", _LLM_JOBS, "Parallella LLM-anrop"),
            _p("uri", "--uri", "str", "bolt://localhost:7687", "Neo4j-URI"),
            _p("user", "--user", "str", "neo4j", "Användare"),
            _p("text_dir", "--text-dir", "path", ROOT / "generated" / "text", "Text-katalog"),
        ),
        admin_visible=True, mutating=True,
        confirmation=(
            "Extraktionen skickar sidtext till den valda LLM-profilen och kostar pengar. "
            "Kör först med Visa urval och kostnad."
        ),
        run=adapters.extract_mordnatten_adapter,
    ))

    _registry.register(OperationDefinition(
        id="reset-mordnatten", label="Nollställ mordnattens extraktion",
        group="Extraktion och graf",
        description="Töm de extraherade observationerna för mordnatten i state.db och "
                    "grafen, så att en ny extraktion börjar från noll.",
        parameters=(
            _p("uri", "--uri", "str", "bolt://localhost:7687", "Neo4j-URI"),
            _p("user", "--user", "str", "neo4j", "Användare"),
        ),
        admin_visible=True, mutating=True,
        confirmation=(
            "Tar bort alla extraherade observationer, vittnen och granskningsbeslut för "
            "mordnatten i state.db och grafen. Händelser, belägg, dokument och "
            "kunskapsgrafen påverkas inte. Det går inte att ångra — kör neo4j-backup "
            "först om du vill spara granskningen. Kopian är ett arkiv: besluten kan inte "
            "appliceras på en ny extraktion, eftersom observationernas id bär "
            "extraktionens hash."
        ),
        run=adapters.reset_mordnatten_adapter,
    ))

    _registry.register(OperationDefinition(
        id="verify-mordnatten", label="Maskinkontrollera mordnatten",
        group="Extraktion och graf",
        description="Låt en LLM kontrollera ogranskade mordnattsobservationer mot sidtexten "
                    "och läs in resultatet i grafen.",
        parameters=(
            _p("profile", "--profile", "str", "", "LLM-konfiguration"),
            _p("max_observations", "--max-observations", "int", 200,
               "Max antal observationer per körning"),
            _p("dry_run", "--dry-run", "bool", False, "Visa urval och kostnad utan att köra"),
            _p("force", "--force", "bool", False,
               "Kontrollera om även observationer som redan kontrollerats med samma modell"),
            _p("load_only", "--load-only", "bool", False, "Bara inläsning i grafen"),
            _p("revert", "--revert", "bool", False,
               "Återkalla kontrollerna från en modell"),
            _p("model", "--model", "str", "", "Modell vars kontroller återkallas"),
            _p("verify_version", "--verify-version", "int", 0,
               "Kontrollversion (0 = aktuell)"),
            _p("max_error_rate", "--max-error-rate", "float", 0.05,
               "Högsta andel felaktiga svar innan modellen spärras (nya kontroller går då till granskning)"),
            _p("min_judged", "--min-judged", "int", 20,
               "Minsta antal bedömda svar innan felandelen räknas"),
            _p("jobs", "--jobs", "int", _LLM_JOBS, "Parallella LLM-anrop"),
            _p("uri", "--uri", "str", "bolt://localhost:7687", "Neo4j-URI"),
            _p("user", "--user", "str", "neo4j", "Användare"),
            _p("text_dir", "--text-dir", "path", ROOT / "generated" / "text", "Text-katalog"),
        ),
        admin_visible=True, mutating=True,
        confirmation=(
            "Kontrollen skickar sidtext och observationer till den valda LLM-profilen och "
            "kostar pengar. Kör först med Visa urval och kostnad."
        ),
        run=adapters.verify_mordnatten_adapter,
    ))

    _registry.register(OperationDefinition(
        id="graph-review", label="Kontrollera grafkvalitet", group="Extraktion och graf",
        description="Kontrollera grafunderlag och spara rapport utan att ändra Neo4j.",
        parameters=(), admin_visible=True, mutating=True, confirmation=None,
        run=adapters.graph_review_adapter,
    ))

    _registry.register(OperationDefinition(
        id="graph-review-llm", label="LLM-granska grafkvalitet",
        group="Extraktion och graf",
        description="Skapa källbundna LLM-förslag för flaggade grafposter.",
        parameters=(
            _p("profile", "--profile", "str", "", "Namngiven LLM-profil"),
            _p("limit", "--limit", "int", 0, "Max antal sidor (0 = alla)"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.graph_review_llm_adapter,
    ))

    _registry.register(OperationDefinition(
        id="graph-sync", label="Verifiera och uppdatera graf", group="Extraktion och graf",
        description="Jämför Neo4j med granskat underlag. Förhandsvisning som standard.",
        parameters=(
            _p("uri", "--uri", "str", "bolt://localhost:7687", "Neo4j-URI"),
            _p("user", "--user", "str", "neo4j", "Användare"),
            _p("apply", "--apply", "bool", False, "Applicera uppdateringen"),
            _p("expected", "--expected", "str", "", "Kontrollkod från förhandsvisningen"),
            _p("adopt_legacy", "--adopt-legacy", "bool", False,
               "Ta uttryckligen över äldre omärkta projektkanter"),
            _p("reset_stale", "--reset-stale", "bool", False,
               "Återställ beslut vars objekt inte längre finns efter ny extraktion"),
        ),
        admin_visible=True, mutating=True,
        confirmation="Med Applicera uppdateringen ersätts importerade grafkanter med granskat underlag.",
        run=adapters.graph_sync_adapter,
    ))


def _register_quality_operations() -> None:
    """Registrera kvalitetsbedömning och normalisering."""
    from . import adapters

    _registry.register(OperationDefinition(
        id="quality", label="Kvalitetsbedömning", group="Kvalitet",
        description="Bedöm OCR-kvalitet och skriv till quality-tabellerna.",
        parameters=(
            _p("root", "--root", "path", ROOT, "Projektrot"),
            _p("top", "--top", "int", None, "Visa värsta N"),
            _p("histogram", "--histogram", "bool", False, "Visa poängfördelningen"),
            _p("limit", "--limit", "int", None, "Bara N första filerna"),
            _p("per_page", "--per-page", "bool", False, "Bedöm per sida"),
            _p("text_dir", "--text-dir", "path", ROOT / "generated" / "text", "Text-katalog"),
            _p("files_dir", "--files-dir", "path", ROOT / "downloaded" / "files", "PDF-katalog"),
            _p("rebuild", "--rebuild", "bool", False, "Kör om alla"),
            _p("files_from", "--files-from", "path", None, "Filstam-lista"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.quality_adapter,
    ))

    _registry.register(OperationDefinition(
        id="normalize", label="Normalisering", group="Kvalitet",
        description="Regelbaserad textnormalisering.",
        parameters=(
            _p("root", "--root", "path", ROOT, "Projektrot"),
            _p("txt", "--txt", "path", ROOT / "generated" / "text", "Text-katalog"),
            _p("dry_run", "--dry-run", "bool", False, "Visa utan att skriva"),
            _p("stats", "--stats", "bool", False, "Visa per-fil-statistik"),
            _p("rebuild", "--rebuild", "bool", False, "Ignorera delta"),
            _p("files_from", "--files-from", "path", None, "Filstam-lista"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.normalize_adapter,
    ))


def _register_index_operations() -> None:
    """Registrera LanceDB-ingest."""
    from . import adapters

    _registry.register(OperationDefinition(
        id="ingest", label="LanceDB-ingest", group="Index",
        description="Indexera text till LanceDB.",
        parameters=(
            _p("root", "--root", "path", ROOT, "Projektrot"),
            _p("rebuild", "--rebuild", "bool", False, "Börja om från noll"),
            _p("limit", "--limit", "int", None, "Max antal filer"),
            _p("text_dir", "--text-dir", "path", ROOT / "generated" / "text", "Text-katalog"),
            _p("db_dir", "--db-dir", "path", ROOT / "generated" / "lancedb", "LanceDB-katalog"),
            _p("chunk_chars", "--chunk-chars", "int", 800, "Chunk-storlek"),
            _p("chunk_overlap", "--chunk-overlap", "int", 150, "Chunk-överlapp"),
            # Motsvarar rag.ingest.MODEL_NAME — hårdkodad här för att slippa den
            # tunga lancedb/sentence-transformers-importen vid --help.
            _p("model", "--model", "str", "intfloat/multilingual-e5-large", "Embedding-modell"),
            _p("unusable_list", "--unusable-list", "path", ROOT / "generated" / "unusable.txt", "Unusable-lista"),
            _p("reindex_since", "--reindex-since", "str", None,
               "Tvinga re-index av filer modifierade efter denna tid (ISO 8601 eller unix-sekunder)"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.ingest_adapter,
    ))


def _register_extraction_operations() -> None:
    """Registrera LLM-extraktionen av entiteter."""
    from . import adapters

    _registry.register(OperationDefinition(
        id="extract-entities", label="Entitetsextraktion", group="Extraktion och graf",
        description="LLM-extraktion av entiteter/relationer per sida.",
        parameters=(
            _p("profile", "--profile", "str", "", "LLM-konfiguration att använda"),
            _p("text_dir", "--text-dir", "path", ROOT / "generated" / "text", "Text-katalog"),
            _p("limit", "--limit", "int", None, "Max antal dokument"),
            _p("provider", "--provider", "str", "", "LLM-provider"),
            _p("model", "--model", "str", "", "Modellnamn"),
            _p("base_url", "--base-url", "str", "", "API-URL"),
            _p("api_key", "--api-key", "str", "", "API-nyckel", secret=True),
            _p("dry_run", "--dry-run", "bool", False, "Räkna utan LLM-anrop"),
            _p("jobs", "--jobs", "int", _LLM_JOBS, "Parallella sidor"),
            _p("timeout", "--timeout", "float", 120.0, "Timeout per anrop"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.extract_entities_adapter,
    ))


def _register_llm_config_operations() -> None:
    """Registrera LLM-inställningarna från CLI:t."""
    from . import adapters

    _registry.register(OperationDefinition(
        id="llm-config", label="LLM-inställningar", group="LLM-inställningar",
        description="Visa/ändra provider, modell och base URL.",
        parameters=(
            _p("provider", "--provider", "choice", None, "claude eller openai", choices=("claude", "openai")),
            _p("model", "--model", "str", None, "Modellnamn"),
            _p("base_url", "--base-url", "str", None, "API-URL"),
            _p("reset", "--reset", "bool", False, "Återställ till defaults"),
        ),
        admin_visible=True, mutating=True, confirmation=None,
        run=adapters.llm_config_adapter,
    ))


def _register_neo4j_operations() -> None:
    """Registrera Neo4j-livscykeln (status, start och stopp)."""
    from . import neo4j as neo4j_mod

    _registry.register(OperationDefinition(
        id="neo4j-status", label="Neo4j-status", group="Extraktion och graf",
        description="Visa Neo4j-containerstatus.",
        parameters=(), admin_visible=True, mutating=False, confirmation=None,
        run=lambda ctx, params: neo4j_mod.neo4j_status(ctx),
    ))

    _registry.register(OperationDefinition(
        id="neo4j-start", label="Neo4j-start", group="Extraktion och graf",
        description="Starta lokal Neo4j-container.",
        parameters=(), admin_visible=True, mutating=True, confirmation=None,
        run=lambda ctx, params: neo4j_mod.neo4j_start(ctx),
    ))

    _registry.register(OperationDefinition(
        id="neo4j-stop", label="Neo4j-stop", group="Extraktion och graf",
        description="Stoppa lokal Neo4j-container.",
        parameters=(), admin_visible=True, mutating=True, confirmation=None,
        run=lambda ctx, params: neo4j_mod.neo4j_stop(ctx),
    ))


def _register_unmasking_operations() -> None:
    """Registrera LLM-härledd omaskning som granskat hypoteslager."""
    from . import adapters

    _registry.register(OperationDefinition(
        id="unmask-redactions", label="Härled maskeringar",
        group="Extraktion och graf",
        description="Låt en LLM undersöka [MASKAD]-förekomster med arkivsök och "
                    "valfri webbsök och spara belagda förslag för granskning.",
        parameters=(
            _p("profile", "--profile", "str", "", "LLM-konfiguration"),
            _p("limit", "--limit", "int", 25, "Max antal maskeringar (0 = alla)"),
            _p("pdf_stem", "--pdf-stem", "str", "", "Bara dokument"),
            _p("dry_run", "--dry-run", "bool", False,
               "Visa urval och kostnad utan att köra"),
            _p("force", "--force", "bool", False, "Kör om redan behandlade maskeringar"),
            _p("web_search", "--web-search", "bool", False, "Tillåt webbsök"),
            _p("web_search_profile", "--web-search-profile", "str", "",
               "Webbsöksprofil (tom = standard)"),
            _p("max_web_searches", "--max-web-searches", "int", 2,
               "Webbsök per maskering (0–10)"),
            _p("max_turns", "--max-turns", "int", 6,
               "Verktygsomgångar per maskering"),
            _p("text_dir", "--text-dir", "path", ROOT / "generated" / "text",
               "Textkatalog"),
        ),
        admin_visible=True, mutating=True,
        confirmation=(
            "Omaskningen skickar sidtext till den valda LLM-profilen och kan göra "
            "betalda webbsökningar. Förslagen sparas bara som hypoteser för granskning. "
            "Kör först med Bara visa urvalet för att se urval och kostnad."
        ),
        run=adapters.unmask_redactions_adapter,
    ))


def _register_builtin_operations() -> None:
    """Registrera alla inbyggda operationer i samma ordning som tidigare."""
    _register_pipeline_operations()
    _register_ocr_operations()
    _register_quality_llm_operations()
    _register_translate_operation()
    _register_page_ocr_operations()
    _register_graph_operations()
    _register_quality_operations()
    _register_index_operations()
    _register_extraction_operations()
    _register_unmasking_operations()
    _register_llm_config_operations()
    _register_neo4j_operations()


_register_builtin_operations()


def get_registry() -> OperationRegistry:
    """Returnera projektets gemensamma operationsregistry."""
    return _registry
