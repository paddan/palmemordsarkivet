"""Testbara presenterare och formulärhelpers för adminsidan.

Hålls Streamlit-fri för de rena hjälparna så att beteendet kan testas utan att
produktionsoperationer körs. De Streamlit-beroende delarna läggs i samma modul
men isoleras så att enhetstesterna bara täcker den rena logiken.
"""

from __future__ import annotations

import html
import json
import re
import sqlite3
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import prompts
from operations.context import debug_value_enabled
from operations.exceptions import OperationFailed

ROOT = Path(__file__).resolve().parents[1]
SETTINGS_FILE = ROOT / "generated" / "admin_settings.json"

BASE_KEY = "base"
# Debugloggning för nya jobb; sätts i miljön av apply_debug_logging.
DEBUG_KEY = "debug_log"

# Etikett för choice-parametrar med default None: användaren kan lämna värdet
# oförändrat i stället för att tvingas välja ett konkret alternativ.
UNCHANGED_CHOICE_LABEL = "oförändrad"
CUSTOM_MODEL_LABEL = "Annan modell…"

# Gemensamma systemvägar (relativa till base-path) som kan sättas en gång i
# Inställningar-fliken. (nyckel, etikett, relativ standardkatalog)
SYSTEM_PATHS: list[tuple[str, str, str]] = [
    ("files", "Palme-PDF:er", "downloaded/files"),
    ("wpu_files", "WPU-PDF:er", "downloaded/wpu_files"),
    ("text", "OCR-text", "generated/text"),
    ("ocr", "OCR-PDF:er", "generated/ocr"),
    ("text_pages", "Per-sida-text", "generated/text_pages"),
    ("lancedb", "Vektorindex (LanceDB)", "generated/lancedb"),
    ("unusable", "Unusable-lista", "generated/unusable.txt"),
    ("errors_log", "Fellogg", "generated/errors.log"),
]

_JOB_STATUS_LABELS: dict[str, str] = {
    "queued": "Köad",
    "running": "Körs",
    "cancel_requested": "Avbrytning begärd",
    "succeeded": "Lyckades",
    "failed": "Misslyckades",
    "cancelled": "Avbruten",
    "interrupted": "Avbruten (omstart)",
}


def progress_fraction(job: Mapping[str, object]) -> float | None:
    """Returnera genomförda/totala enheter, eller None när totalen saknas."""
    total = job.get("total_units")
    if not total:
        return None
    completed = job.get("completed_units") or 0
    # Värdena är objekt i Mapping:en; str()-vägen bevarar float()/int-beteendet.
    return float(str(completed)) / float(str(total))


def format_job_status(status: str) -> str:
    """Returnera en svensk etikett för en jobbstatus."""
    return _JOB_STATUS_LABELS.get(status, status)


def web_log_path() -> Path:
    """Absolut sökväg till webbsidornas logg (följer base-path i Inställningar)."""
    resolved = resolve_path_default(ROOT / "generated" / "web.log", load_settings())
    return Path(str(resolved))


def error_log_path() -> Path:
    """Absolut sökväg till felloggen (följer base-path i Inställningar)."""
    resolved = resolve_path_default(ROOT / "generated" / "errors.log", load_settings())
    return Path(str(resolved))


# Antal loggrader i panelen för pågående jobb.
ACTIVE_JOB_LOG_LINES = 5
# Antal loggrader i resultatrutan för ett lyckat jobb.
JOB_RESULT_LOG_LINES = 3
SUCCESS_SHOWN_SECONDS = 3600

TERMINAL_JOB_STATUSES = frozenset({"succeeded", "failed", "cancelled", "interrupted"})

# Resultatrutans färg per slutstatus (st.success/st.error/st.warning).
_JOB_RESULT_KINDS: dict[str, str] = {
    "succeeded": "success",
    "failed": "error",
    "cancelled": "warning",
    "interrupted": "warning",
}

# En loggrad från JobSink: "<ISO-tidsstämpel> [nivå] meddelande". Rader utan
# prefix är fortsättningsrader (traceback) och visas inte i sammanfattningar.
_JOB_LOG_LINE_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}T[0-9:.]+(?:[+-]\d{2}:\d{2}|Z)?) "
    r"\[(?P<level>debug|info|success|warning|error)\] (?P<msg>.*)$",
    re.IGNORECASE,
)


def operation_label(operation_id: str) -> str:
    """Operationens etikett ur registret (t.ex. *Sid-OCR*), annars id:t."""
    from operations.registry import get_registry

    try:
        return str(get_registry().get(operation_id).label)
    except KeyError:
        return operation_id


def _parse_iso(value: object) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _local_clock(value: object, fmt: str = "%H:%M") -> str:
    """Klockslag i lokal tid för en ISO-tidsstämpel, eller tom sträng."""
    moment = _parse_iso(value)
    if moment is None:
        return ""
    if moment.tzinfo is not None:
        moment = moment.astimezone()
    return moment.strftime(fmt)


def format_duration(start: object, end: object) -> str:
    """Kompakt varaktighet mellan två ISO-tidsstämplar: ``42 s``, ``3 min 5 s``."""
    first, last = _parse_iso(start), _parse_iso(end)
    if first is None or last is None:
        return ""
    seconds = max(0, int((last - first).total_seconds()))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours} h {minutes} min"
    if minutes:
        return f"{minutes} min {secs} s"
    return f"{secs} s"


def job_failure_reasons(log_text: str, *, limit: int = 3) -> list[str]:
    """De sista unika ``[error]``-meddelandena ur en jobblogg.

    Workerns ``Traceback:``-rad och tracebackens fortsättningsrader hoppas över:
    orsaken står i felraden före, och jobbets ``error`` säger bara exitkoden.
    """
    reasons: list[str] = []
    for line in log_text.splitlines():
        match = _JOB_LOG_LINE_RE.match(line)
        if not match or match.group("level").casefold() != "error":
            continue
        message = match.group("msg").strip()
        if not message or message == "Traceback:":
            continue
        if message in reasons:
            reasons.remove(message)
        reasons.append(message)
    return reasons[-limit:] if limit else []


def recent_log_lines(log_text: str, *, limit: int = 5) -> list[str]:
    """De senaste loggraderna utan debug, som ``HH:MM:SS meddelande``."""
    lines: list[str] = []
    for line in log_text.splitlines():
        match = _JOB_LOG_LINE_RE.match(line)
        if not match or match.group("level").casefold() == "debug":
            continue
        clock = _local_clock(match.group("ts"), "%H:%M:%S")
        lines.append(f"{clock} {match.group('msg')}".strip())
    return lines[-limit:] if limit else []


def job_result_headline(job: Mapping[str, object]) -> tuple[str, str]:
    """(färg, rubrik) för ett avslutat jobb, t.ex. ``Sid-OCR lyckades · 19:13 · tog 42 s``."""
    status = str(job.get("status", ""))
    kind = _JOB_RESULT_KINDS.get(status, "info")
    parts = [f"{operation_label(str(job.get('operation', '')))} {format_job_status(status).lower()}"]
    finished = _local_clock(job.get("finished_at"))
    if finished:
        parts.append(finished)
    duration = format_duration(job.get("started_at") or job.get("created_at"), job.get("finished_at"))
    if duration:
        parts.append(f"tog {duration}")
    return kind, " · ".join(parts)


def latest_finished_job(
    jobs: Sequence[Mapping[str, object]], *, dismissed: set[str] | frozenset[str] = frozenset(),
) -> Mapping[str, object] | None:
    """Det nyaste jobbet om det är avslutat och inte dolt, annars None.

    Bara det allra nyaste jobbet räknas: körs det fortfarande visar panelen för
    pågående jobb det, och ett äldre resultat ska inte ta dess plats.
    """
    if not jobs:
        return None
    newest = jobs[0]
    if str(newest.get("status")) not in TERMINAL_JOB_STATUSES:
        return None
    if str(newest.get("id")) in dismissed:
        return None
    return newest


def is_old_success(job: Mapping[str, object], *, now: datetime | None = None) -> bool:
    """Ett lyckat jobb är en nyhet i en timme; sedan räcker Jobbhistorik. Fel står kvar."""
    finished = _parse_iso(job.get("finished_at"))
    if job.get("status") != "succeeded" or finished is None:
        return False
    return ((now or datetime.now(UTC)) - finished).total_seconds() > SUCCESS_SHOWN_SECONDS


def job_option_labels(jobs: Sequence[Mapping[str, object]]) -> list[str]:
    """Etiketter för loggväljaren: operation, status, kort id och starttid."""
    return [
        f"{job.get('operation')} · {format_job_status(str(job.get('status', '')))}"
        f" · {str(job.get('id', ''))[:8]} · {job.get('created_at')}"
        for job in jobs
    ]


# Jobbloggen skrivs som "<tidsstämpel> [nivå] meddelande" (se worker.JobSink).
_LOG_LEVEL_RE = re.compile(r"\[(debug|info|success|warning|error)\]", re.IGNORECASE)
LOG_LEVEL_LABELS: dict[str, str] = {
    "all": "Alla nivåer",
    "debug": "Debug",
    "info": "Info",
    "warning": "Varning",
    "error": "Fel",
}
# Antal parameterkolumner i operationsformulären. Sidan körs i full bredd, så
# ett fält per rad blir orimligt brett.
FORM_COLUMNS = 3

# Fältbredd per parameterkind. Talen i den här appen är små (antal filer,
# trösklar), men Streamlit döljer stegknapparna (-/+) för number_input under
# 7.5rem + stegknapparnas bredd (~148 px), så fälten måste vara strax över det.
FIELD_WIDTHS: dict[str, int] = {"int": 170, "float": 180}

# Rutnätets bredd i vikter per rad. Rader med smala fält får en tom spacer så
# att fälten hamnar intill varandra i stället för utspridda över hela sidan.
FORM_GRID = 12

# Rader med bara talfält får en fast pixelbredd: kolumnvikter är andelar av
# sidan och skulle sprida ut två smala fält över hela bredden. Etikettbredden
# uppskattas i px (14 px-etikett, ~7,5 px/tecken) så att titeln ryms på en rad.
LABEL_CHAR_PX = 7.5
ROW_GAP_PX = 16

# Formulärlayout per operation: rubrik (för underavsnitt i en flik), knapptext
# och etiketter. Fälten grupperas per sort (se GROUP_ORDER) och läggs i
# FORM_COLUMNS kolumner.
FORM_LAYOUT: dict[str, dict[str, Any]] = {
    "run-pipeline": {
        "button": "Kör pipeline",
        "labels": {
            "skip_wpu": "Hoppa över wpu",
            "skip_redo": "Hoppa över Surya",
            "skip_translate": "Hoppa över översättning",
            "with_llm": "Kör LLM-korrigering",
            "jobs": "Parallella processer",
            "test_limit": "Testläge: Antal filer att ladda ner",
        },
    },
    "merge-pages": {
        "labels": {"stem": "Dokument"},
    },
    "llm-correct": {
        "labels": {"test": "Textfil att rätta"},
    },
    "rescan-page": {
        "button": "Skanna om",
        "labels": {
            "pdf_stem": "Dokument",
            "page": "Sida",
            "engine": "Motor",
            "dpi": "Render-DPI",
            "reindex": "Indexera om dokumentet",
        },
    },
    "rescan-pages": {
        "button": "Skanna om",
        "labels": {
            "pdf_stem": "Bara dokument",
            "engine": "Motor",
            "profile": "LLM-profil",
            "empty_pages": "Bara tomma sidor",
            "threshold": "Poängtröskel",
            "source": "Källa",
            "max_pages": "Högst antal sidor",
            "dry_run": "Bara visa urvalet",
            "force": "Ersätt alltid",
            "reindex": "Indexera om dokumenten",
            "jobs": "Parallella dokument",
            "dpi": "Render-DPI",
        },
    },
    "unmask-redactions": {
        "button": "Härled maskeringar",
        "labels": {
            "profile": "LLM-profil",
            "limit": "Högst antal maskeringar",
            "pdf_stem": "Bara dokument",
            "dry_run": "Bara visa urvalet",
            "force": "Kör om redan behandlade",
            "web_search": "Tillåt webbsök",
            "web_search_profile": "Webbsöksprofil",
            "max_web_searches": "Webbsök per maskering",
            "max_turns": "Verktygsomgångar (max)",
        },
    },
}

# Fälten som syns direkt i kortet; övriga ligger hopfällda under *Fler inställningar*.
# Obligatoriska fält syns alltid (``is_main_field``).
MAIN_FIELDS: dict[str, tuple[str, ...]] = {
    "run-pipeline": ("skip_translate", "with_llm", "profile"),
    "ocr-pages": ("engine",),
    "merge-pages": ("all", "stem"),
    "merge-wpu": ("dry_run",),
    "rescan-page": ("engine", "profile"),
    "rescan-pages": ("empty_pages", "dry_run", "engine", "profile", "threshold", "max_pages"),
    "normalize": ("dry_run",),
    "llm-correct": ("dry_run", "profile"),
    "translate": ("dry_run", "profile", "limit"),
    "extract-entities": ("dry_run", "profile"),
    "extract-mordnatten": ("dry_run", "profile"),
    "verify-mordnatten": ("dry_run", "profile"),
    "graph-review-llm": ("profile",),
    "unmask-redactions": ("dry_run", "profile", "limit", "web_search"),
    "graph-sync": ("apply", "expected"),
    "neo4j-restore": ("file",),
}

# Formulärets fält grupperas per sort så att likartade fält hamnar intill
# varandra i stället för att blandas i ett rutnät.
GROUP_ALTERNATIVES = "Alternativ"
GROUP_SETTINGS = "Inställningar"
GROUP_PATHS = "Sökvägar"
GROUP_ORDER = (GROUP_ALTERNATIVES, GROUP_SETTINGS, GROUP_PATHS)

# Kort hjälptext per operation: vad avsnittet gör och hur det används. Visas
# till höger i sektionskortet. Nya admin-synliga operationer ska få en rad här.
@dataclass(frozen=True)
class SectionHelp:
    """Hjälp för ett avsnitt: en kort förklaring och en punkt per val.

    ``options`` nycklas på parameternamn så att etiketten i punktlistan blir
    exakt den användaren ser i formuläret (inkl. eventuell etikettöversättning).
    """

    text: str
    options: tuple[tuple[str, str], ...] = ()


# Kort hjälptext per operation: vad avsnittet gör och vad valen betyder. Visas
# till höger i sektionskortet. Nya admin-synliga operationer ska få en rad här.
OPERATION_HELP: dict[str, SectionHelp] = {
    "run-pipeline": SectionHelp(
        "Kör hela kedjan: nedladdning → OCR → kvalitet → översättning → vektorindex. Starta och följ körningen i panelen högst upp; hela loggen finns under Admin → Logg.",
        (
            ("skip_wpu", "Hämtar inte kompletterande PDF:er från wpu.nu."),
            ("skip_redo", "Snabbare körning, men svåra sidor får sämre text."),
            ("skip_translate", "Nya sidor på andra språk översätts annars till svenska med modellen som är vald för översättning i Admin → LLM-profiler. Är ingen vald, eller är modellservern avstängd, hoppas steget över."),
            ("with_llm", "Rättar sidor under score-tröskeln med vald LLM-konfiguration efter OCR:en."),
            ("profile", "Vilken LLM-konfiguration som används; skapas i Admin → LLM-profiler."),
            ("jobs", "Hur många filer som bearbetas samtidigt."),
            ("test_limit", "Begränsar körningen — bra för att prova flödet först."),
        ),
    ),
    "ocr": SectionHelp(
        "OCR:ar alla PDF:er — Tesseract först och Surya på sidor under tröskeln eller där Tesseract misslyckats.",
        (
            ("skip_redo", "Snabbare körning — svåra sidor behåller Tesseract-texten."),
            ("fallback_only", "Rör bara filer där Tesseract inte fick fram någon text."),
            ("redo_only", "Går förbi första OCR-varvet och kör bara Surya-steget."),
            ("no_update_pdf", "Behåller OCR-PDF:en som den är och skriver bara texten."),
            ("retry_failed", "Ger tidigare misslyckade filer ett nytt försök."),
            ("mode", "Vad redo-steget arbetar på: hela filer eller enbart sidor under tröskeln."),
            ("source", "Filer med inbäddat textlager, OCR:ade filer, eller alla."),
            ("surya_engine", "lines är den gamla radläsningen, layout läser rubriker, tabeller och sidhuvud och sparar även Markdown (kräver separat Surya 2-installation)."),
            ("jobs", "Hur många filer som bearbetas samtidigt."),
            ("per_file_jobs", "Hur många CPU-kärnor ocrmypdf får använda för en fil."),
            ("threshold", "Sidor under denna poäng OCR:as om med Surya."),
        ),
    ),
    "ocr-tesseract": SectionHelp(
        "OCR:ar nya och ändrade PDF:er med Tesseract och sparar status i state.db. Kör igen när nya filer laddats ner.",
        (
            ("retry_failed", "Ger tidigare misslyckade filer ett nytt försök."),
            ("retry_blacklist", "Släpper spärren på filer som spärrats efter upprepade fel."),
            ("langs", "Språkkod för Tesseract, t.ex. swe."),
            ("psm", "Sidsegmentering (0–13); 6 passar arkivsidor med löpande text."),
            ("jobs", "Hur många filer som OCR:as samtidigt."),
            ("per_file_jobs", "Hur många CPU-kärnor ocrmypdf får använda för en fil."),
            ("min_text_chars", "Filer med mindre text än så här räknas som textlösa och OCR:as om."),
            ("image_dpi", "Upplösning som används när en bild-OCR krävs."),
        ),
    ),
    "ocr-pages": SectionHelp(
        "OCR:ar en enskild PDF sida för sida med vald motor.",
        (
            ("engine", "tesseract är snabbast, surya bäst på svåra sidor, surya-layout läser även rubriker och tabeller och sparar Markdown (kräver separat Surya 2-installation), vision använder en bildmodell och detect-only letar bara maskeringar."),
            ("no_update_pdf", "Behåller OCR-PDF:en orörd."),
            ("no_detect_redactions", "Söker inte efter svarta maskeringsblock."),
            ("langs", "Språkkod för Tesseract, t.ex. swe."),
            ("dpi", "Upplösning när sidan renderas före OCR."),
            ("pages", "T.ex. 1,3,5-7. Tomt betyder alla sidor."),
            ("in", "Väljs ur PDF-arkivet (downloaded/files och downloaded/wpu_files)."),
        ),
    ),
    "rescan-page": SectionHelp(
        "Skannar om en enda sida och sparar den tidigare läsningen så att den kan återställas från Sidgranskning.",
        (
            ("reindex", "Uppdaterar sökindexet för dokumentet direkt efteråt, så att den nya texten och Markdown syns i Utredning."),
            ("pdf_stem", "Väljs bland alla dokument i state.db, även de som bara har hel-fils-OCR."),
            ("engine", "surya-layout läser rubriker, tabeller och blanketter och sparar Markdown (kräver separat Surya 2-installation), surya är den gamla radläsningen, tesseract är snabbast, vision använder macOS bildigenkänning och llm-vision låter en LLM-profil skriva av sidbilden som Markdown."),
            ("profile", "Bara för llm-vision: LLM-konfigurationen som läser sidbilden, med en bildmodell (OpenAI-kompatibel; Claude stöds inte ännu). Sidbilden skickas till profilens endpoint — en extern tjänst om den inte är localhost — och profilen testas med en provbild före omskanningen. Ignoreras för övriga motorer."),
            ("page", "Sidnumret i PDF:en, med början på 1."),
            ("dpi", "Upplösning när sidan renderas före OCR."),
        ),
    ),
    "rescan-pages": SectionHelp(
        "Skannar om alla sidor under poängtröskeln med vald motor och behåller den bättre läsningen; den sämre sparas i historiken (Sidgranskning) så att den kan återställas. Sidor som redan lästs med samma motor väljs inte igen.",
        (
            ("dry_run", "Skriver bara ut vilka sidor som skulle skannas om och ändrar ingenting — ett billigt sätt att se omfattningen innan en betald körning."),
            ("force", "Den nya läsningen blir gällande även när den får lägre eller lika poäng — poängen är en heuristik och ibland vet du bättre. Den gamla läsningen sparas i historiken och kan återställas i Sidgranskning. Sidor som redan lästs med samma motor hoppas ändå över."),
            ("pdf_stem", "Skannar om alla sidor i det valda dokumentet i stället för poängurvalet; tröskel och källa gäller då inte, men sidor som redan lästs med motorn hoppas över och Högst antal sidor gäller. Lämna tomt för poängurvalet."),
            ("reindex", "Uppdaterar sökindexet för de berörda dokumenten efteråt, så att nya läsningar syns i Utredning. Kvalitetspoängen räknas om ändå."),
            ("engine", "surya-layout läser rubriker, tabeller och blanketter (kräver separat Surya 2-installation), surya är den gamla radläsningen, tesseract är snabbast, vision använder macOS bildigenkänning och llm-vision låter en LLM-profil skriva av sidbilden som Markdown."),
            ("profile", "Bara för llm-vision: LLM-konfigurationen som läser sidbilderna, med en bildmodell (OpenAI-kompatibel; Claude stöds inte ännu). Sidbilderna skickas till profilens endpoint — en extern tjänst, med kostnad, om den inte är localhost. Ignoreras för övriga motorer."),
            ("source", "Begränsar urvalet till palme-filer eller wpu-filer; any tar båda."),
            ("empty_pages", "Läser sidorna som saknar läsbar text (bildsidor) i stället för dem med låg poäng. Den nya läsningen behålls bara om den har minst 30 bokstäver eller siffror och når poängtröskeln, så att brus ur foton inte hamnar i sökningen. Kan inte kombineras med ett valt dokument. Välj gärna tesseract, som är snabbast."),
            ("threshold", "Sidor med kvalitetspoäng under värdet skannas om (0–100). Bildsidor och sidor utan poäng utelämnas. Med Bara tomma sidor är det i stället den lägsta poäng som den nya läsningen måste nå."),
            ("max_pages", "Högst så många sidor, de sämsta först. 0 betyder alla — använd ett litet tal som kostnadsbroms för llm-vision."),
            ("jobs", "Hur många dokument som läses samtidigt med llm-vision eller tesseract. Övriga motorer tar ett dokument i taget."),
            ("dpi", "Upplösning när sidorna renderas före OCR."),
        ),
    ),
    "merge-pages": SectionHelp(
        "Slår ihop per-sida-texten till en textfil per dokument.",
        (
            ("stem", "Väljs bland de dokument som har per-sida-text i state.db."),
            ("all", "Kör hela arkivet i stället för en enskild stam."),
        ),
    ),
    "merge-wpu": SectionHelp(
        "Jämför wpu- och palme-versionen av samma dokument och behåller den med högst kvalitetspoäng. Förlorarens text- och OCR-filer raderas.",
        (
            ("dry_run", "Raderar ingenting, visar bara utfallet."),
            ("rebuild", "Jämför om alla dokument, även de som redan avgjorts."),
            ("margin", "Hur många poäng bättre wpu-texten måste vara för att ersätta palme-versionen."),
            ("jobs", "Hur många dokument som jämförs samtidigt."),
        ),
    ),
    "detect-redactions": SectionHelp(
        "Letar svarta maskeringsblock i OCR-bilderna och infogar [MASKAD] i texten. Resultatet söks fram med Bara maskerat i Sök.",
        (
            ("rebuild", "Tar även filer som redan kontrollerats."),
            ("rebuild_text", "Bygger om texten från OCR-PDF:erna."),
            ("jobs", "Hur många filer som analyseras samtidigt."),
            ("dpi", "Upplösning när sidorna renderas för analys (72 räcker för maskeringsblock)."),
        ),
    ),
    "quality": SectionHelp(
        "Poängsätter OCR-texten 0–100 och skriver resultatet till quality-tabellerna.",
        (
            ("per_page", "Skriver även poäng per sida — det Surya-redo och LLM-korrigeringen bygger på."),
            ("rebuild", "Bedömer om även filer som redan har poäng."),
            ("top", "Skriver de N sämsta filerna i loggen."),
            ("histogram", "Skriver hur poängen fördelar sig (dokument och sidor, 10 poäng per rad, med kumulativt antal under varje gräns) och poängen per OCR-motor och källtyp."),
            ("limit", "Begränsar körningen — bra för en snabb kontroll."),
        ),
    ),
    "translate": SectionHelp(
        "Översätter läsbara sidor på andra språk till svenska. Originaltexten ändras inte. "
        "Samma sida i flera dokument översätts en gång, och ett avbrutet jobb fortsätter där det slutade.",
        (
            ("profile", "Vilken LLM-konfiguration som används. En lokal modell är gratis och skickar inget från datorn."),
            ("dry_run", "Räknar sidorna per språk."),
            ("limit", "Bra för ett prov. 0 betyder alla sidor."),
            ("min_score", "Sidor med lägre sidpoäng är för dåligt lästa för att översättas."),
            ("retry_rejected", "Tar med sidor där svaret underkändes, till exempel efter byte av modell."),
            ("jobs", "En lokal modell bör få en sida i taget, annars kan minnet ta slut."),
        ),
    ),
    "llm-correct": SectionHelp(
        "Låter en LLM rätta sidor under score-tröskeln. Kör gärna en torrkörning först.",
        (
            ("profile", "Vilken LLM-konfiguration som används; skapas i Admin → LLM-profiler."),
            ("dry_run", "Räknar hur många sidor som skulle rättas."),
            ("threshold", "Sidor med lägre poäng än så här rättas."),
            ("test", "Väljs ur generated/text."),
            ("jobs", "Hur många sidor som rättas samtidigt."),
        ),
    ),
    "normalize": SectionHelp(
        "Städar OCR-texten regelbaserat (ligaturer, blanksteg, upprepade rader). Körs automatiskt av OCR-flödet men kan köras separat.",
        (
            ("dry_run", "Visar vad som skulle ändras utan att skriva."),
            ("stats", "Skriver statistik per fil i loggen."),
            ("rebuild", "Tar med alla filer, inte bara ändrade."),
        ),
    ),
    "build-user-words": SectionHelp(
        "Bygger Tesseracts användarordlista från OCR-texten så att namn och facktermer känns igen bättre.",
        (
            ("min_freq", "Ord som förekommer färre gånger hoppas över."),
            ("rebuild", "Bygger om hela listan från texten."),
        ),
    ),
    "ingest": SectionHelp(
        "Indexerar text i LanceDB för sökning och RAG. Bara nya och ändrade filer bearbetas.",
        (
            ("rebuild", "Bygger om hela indexet, även oförändrade filer."),
            ("limit", "Begränsar körningen (för test)."),
            ("chunk_chars", "Hur stora textutdrag som indexeras."),
            ("chunk_overlap", "Hur mycket intilliggande utdrag överlappar varandra."),
            ("model", "Måste vara samma modell som sökningen använder."),
            ("reindex_since", "Filändringar efter detta ISO-datum eller unix-tid indexeras om."),
        ),
    ),
    "extract-entities": SectionHelp(
        "Låter en LLM hitta personer, platser, organisationer och relationer per sida. Resultatet hamnar i doc_entities och granskas i nästa steg.",
        (
            ("profile", "Vilken LLM-konfiguration som används; skapas i Admin → LLM-profiler."),
            ("dry_run", "Visar hur många sidor som återstår."),
            ("limit", "Hur många dokument som körs denna omgång."),
            ("jobs", "Hur många sidor som bearbetas samtidigt."),
            ("timeout", "Max tid innan sidan hoppas över."),
        ),
    ),
    "graph-review": SectionHelp(
        "Kontrollerar det extraherade underlaget och flaggar tveksamma namn och relationer. Ändrar ingenting, bara rapporterar."
    ),
    "graph-review-llm": SectionHelp(
        "Tar fram förslag på förbättringar för flaggade poster, alltid med källbelägg. Förslagen hamnar i granskningskön och måste godkännas manuellt.",
        (
            ("profile", "Vilken LLM-konfiguration som används; skapas i Admin → LLM-profiler."),
            ("limit", "0 betyder alla återstående sidor."),
        ),
    ),
    "load-graph": SectionHelp(
        "Skriver det granskade underlaget till Neo4j så att grafen kan utforskas. Andra data i databasen lämnas orörda.",
        (
            ("uri", "Adressen till instansen — tom betyder lokal Neo4j."),
            ("user", "Neo4j-användare; standard är neo4j."),
            ("batch", "Antal rader per skrivning till Neo4j."),
        ),
    ),
    "load-documents": SectionHelp(
        "Läser in alla dokument och sidor med metadata, uppslag, hänvisningar och delar i Neo4j. Kunskapsgrafens kanter rörs inte. Körs också sist i Full pipeline.",
        (
            ("uri", "Adressen till instansen — tom betyder lokal Neo4j."),
            ("user", "Neo4j-användare; standard är neo4j."),
            ("batch", "Antal rader per skrivning till Neo4j."),
        ),
    ),
    "extract-mordnatten": SectionHelp(
        "Låter en LLM läsa utvalda sidor (urvalet i data/ontologi/urval.json: serier, sökfrågor, dokument och sidor) och plocka ut iakttagelser från mordnatten. Råsvaren sparas i state.db direkt. Citatet, vittnesnamnet och kopplingen till nyckelpersoner kontrolleras mot sidan; tider, händelse, plats, signalement och beskrivningar är modellens tolkning och når grafen som ogranskade observationer. Maskerade vittnen kopplas aldrig ihop och innehållet bakom en maskering gissas aldrig. Kräver att dokumentlagret är inläst (Ladda dokumentnoder).",
        (
            ("dry_run", "Visar hur många sidor som väljs och varför, de första sidorna och en kostnadsuppskattning ur profilens priser — utan LLM-anrop och utan att något skrivs. Kör den först."),
            ("force", "Extraherar om sidor med granskade observationer även när händelselistans namn/beskrivningar eller schemat ändrats; de granskade blir då inaktuella. Ogranskade sidor väljs om automatiskt vid en sådan ändring. Tar också med sidor som klippts av två gånger (upprepade fel). Sidor med oförändrad text, schemaversion och händelselista väljs aldrig om, inte ens med detta val — för att köra om efter byte av modell eller prompt höjs schemaversion i data/ontologi/schema.json."),
            ("load_only", "Hoppar över urval och LLM och läser in alla sparade råsvar i grafen igen — t.ex. när Neo4j var nere vid förra körningen."),
            ("profile", "Vilken LLM-konfiguration som läser sidorna; skapas i Admin → LLM-profiler. Sidtexten skickas till profilens tjänst, med kostnad per sida."),
            ("uri", "Adressen till instansen — tom betyder lokal Neo4j."),
            ("user", "Neo4j-användare; standard är neo4j."),
            ("max_pages", "Högst så många sidor per körning, i prioritetsordning (uttryckliga sidor före sökträffar före serier). Kostnadsbromsen; 0 använder urvalsfilens max_sidor."),
            ("jobs", "Hur många LLM-anrop som körs samtidigt."),
        ),
    ),
    "reset-mordnatten": SectionHelp(
        "Tömmer extraktionens rådata i state.db (extraktioner och felräknare) och mordnattens observationer, vittnen, maskerade uppgifter, observerade personer och egenskaper i grafen, med granskningsbeslut och kopplingar. Händelser, belägg, dokument, sidor, platser, nyckelpersoner och kunskapsgrafen rörs inte. Grafen töms först och state.db bara om det lyckades: svarar inte Neo4j avbryts körningen och ingenting tas bort. Kör Säkerhetskopiera granskning först om granskningen ska sparas — kopian är ett arkiv, besluten kan inte appliceras på en ny extraktion.",
        (
            ("uri", "Adressen till grafen som ska nollställas — tom betyder lokal Neo4j."),
            ("user", "Neo4j-användaren; lösenord hämtas ur miljön eller den lokala lösenordsfilen."),
        ),
    ),
    "verify-mordnatten": SectionHelp(
        "Låter en LLM kontrollera de ogranskade observationerna mot sidtexten: citatet måste stå på sidan och tolkningen bedöms mot källan. Varje svar sparas i state.db och kontrollen märker observationen som maskinkontrollerad, aldrig som granskad. Felandelen räknas per modell och kontrollversion; när den blir för hög spärras kombinationen och nya kontroller går till granskning i stället för att bli maskinkontrollerade. Kräver att mordnatten är extraherad och, för inläsning, att grafen är uppkopplad.",
        (
            ("dry_run", "Visar hur många observationer som väljs och en kostnadsuppskattning ur profilens priser — utan LLM-anrop och utan att något skrivs. Kör den först."),
            ("force", "Kontrollerar om även observationer som redan kontrollerats med samma modell och kontrollversion."),
            ("load_only", "Hoppar över LLM och läser bara in sparade kontroller i grafen igen."),
            ("profile", "Vilken LLM-konfiguration som kontrollerar observationerna; skapas i Admin → LLM-profiler. Sidtexten skickas till profilens tjänst, med kostnad per anrop."),
            ("max_observations", "Högst så många observationer per körning, kostnadsbromsen. 0 betyder ingen gräns: alla väljs, vilket kan bli dyrt. Kör Visa urval och kostnad först."),
            ("max_error_rate", "Högsta andel felaktiga svar innan modellen spärras, t.ex. 0,05 för fem procent. Nya kontroller får då utfallet till granskning och inget blir maskinkontrollerat."),
            ("min_judged", "Minsta antal bedömda svar innan felandelen börjar gälla, så att ett fåtal svar inte spärrar modellen."),
            ("uri", "Adressen till instansen — tom betyder lokal Neo4j."),
            ("user", "Neo4j-användare; standard är neo4j."),
            ("jobs", "Hur många LLM-anrop som körs samtidigt."),
        ),
    ),
    "neo4j-backup": SectionHelp(
        "Sparar granskningsbeslut, rättade tider och signalement, manuella personkopplingar och platser som en JSON-kopia. Råextraktionerna läses in separat när grafen byggs om.",
        (
            ("uri", "Adressen till grafen som ska säkerhetskopieras."),
            ("user", "Neo4j-användaren; lösenord hämtas ur miljön eller den lokala lösenordsfilen."),
        ),
    ),
    "neo4j-restore": SectionHelp(
        "Återställer kopians granskningsbeslut i en transaktion. Läs först in dokument och råextraktioner. Saknade eller inaktuella observationer hoppas över; de återskapas aldrig.",
        (
            ("uri", "Adressen till grafen där granskningen ska återställas."),
            ("user", "Neo4j-användaren; lösenord hämtas ur miljön eller den lokala lösenordsfilen."),
            ("file", "JSON-kopian som ska återställas, från katalogen generated/neo4j-backup."),
        ),
    ),
    "neo4j-start": SectionHelp(
        "Startar den lokala Neo4j-containern via podman. Första gången skapas container och lösenord automatiskt."
    ),
    "unmask-redactions": SectionHelp(
        "Låter en LLM gå igenom [MASKAD]-maskeringar och försöka härleda vad som döljs med hjälp av andra arkivdokument och, om påslaget, webbsök. Varje förslag kräver verifierade belägg och sparas i ett eget hypoteslager; källtext, sökindex, graf och vanliga svar ändras aldrig. Granska och godkänn eller avvisa i vyn Omaskning. Kör Bara visa urvalet först.",
        (
            ("profile", "Vilken LLM-konfiguration som undersöker maskeringarna; skapas i Admin → LLM-profiler. Sidtexten skickas till profilens tjänst, med kostnad per anrop."),
            ("limit", "Högst så många maskeringar per körning, i dokumentordning. 0 betyder alla återstående och kan bli dyrt — kör Bara visa urvalet först."),
            ("pdf_stem", "Begränsar körningen till ett dokument. Lämna tomt för alla dokument."),
            ("dry_run", "Visar hur många maskeringar som väljs, hur många som hoppas över, högsta antal webbsökningar och en kostnadsuppskattning ur profilens priser — utan LLM-anrop, webbsök eller skrivna körningsrader. Kör den först."),
            ("force", "Kör om maskeringar som redan behandlats med samma modell och promptversion, inklusive de som fått fel två gånger."),
            ("web_search", "Ger modellen verktyget web_search (av som standard eftersom varje sökning kostar). Kräver nyckel och webbsöksprofil enligt Admin → LLM-profiler."),
            ("web_search_profile", "Profilen som gör webbsökningen; tom använder standardprofilen för webbsök. Gäller bara när Tillåt webbsök är på."),
            ("max_web_searches", "Högst antal betalda webbsökningar per maskering (0–10). 0 stänger av webbsök för körningen."),
            ("max_turns", "Högst antal verktygsomgångar per maskering innan modellen tvingas lämna sitt slutgiltiga JSON-svar."),
        ),
    ),
    "neo4j-status": SectionHelp(
        "Visar om Neo4j-containern kör och vilken adress den svarar på."
    ),
    "neo4j-stop": SectionHelp(
        "Stoppar Neo4j-containern. Data ligger kvar till nästa start."
    ),
    "graph-sync": SectionHelp(
        "Jämför Neo4j med det granskade underlaget. Kör först utan 'Applicera uppdateringen' för att få en kontrollkod.",
        (
            ("uri", "Adressen till instansen — tom betyder lokal Neo4j."),
            ("user", "Neo4j-användare; standard är neo4j."),
            ("apply", "Utan den visas bara en förhandsvisning."),
            ("expected", "Måste anges exakt som förhandsvisningen visade."),
            ("adopt_legacy", "Engångsval för en graf importerad före ägarmärkningen."),
            ("reset_stale", "Behövs när en ny extraktion tagit bort poster."),
        ),
    ),
}

# Neo4j-operationerna har inga parametrar och visas därför som en gemensam
# sektion med en knapp per åtgärd i stället för tre separata kort.
NEO4J_BUTTONS: tuple[tuple[str, str], ...] = (
    ("neo4j-start", "Starta"),
    ("neo4j-stop", "Stopp"),
    ("neo4j-status", "Status"),
)
NEO4J_OPERATION_IDS: tuple[str, ...] = tuple(
    operation_id for operation_id, _ in NEO4J_BUTTONS
)
NEO4J_HEADING = "Neo4j"
NEO4J_HELP = SectionHelp(
    "Neo4j är den lokala grafdatabasen som grafen läser och skriver till. "
    "Starta den innan du laddar eller uppdaterar grafen.",
    (
        ("Starta", "Drar igång containern; första gången skapas den automatiskt med ett nytt lösenord."),
        ("Stopp", "Stänger av containern — data ligger kvar till nästa start."),
        ("Status", "Visar om containern kör och vilken adress den svarar på."),
    ),
)

# Filväljare: parametrar där användaren väljer en befintlig fil i stället för
# att skriva en sökväg. Nyckeln är (operation, parameter) och ``sources`` anger
# vilken katalog filen hämtas från — rätt katalog för funktionens syfte.
FILE_PICKERS: dict[tuple[str, str], dict[str, Any]] = {
    ("neo4j-restore", "file"): {
        "sources": ("generated/neo4j-backup",),
        "pattern": "granskning-*.json",
        "empty": "— välj säkerhetskopia —",
        "as": "path",
    },
    ("ocr-pages", "in"): {
        "sources": ("downloaded/files", "downloaded/wpu_files"),
        "pattern": "*.pdf",
        "empty": "— välj PDF —",
        "as": "path",
    },
    ("merge-pages", "stem"): {
        "sources": ("state:pdf_pages",),
        "pattern": "",
        "empty": "— välj dokument —",
        "as": "stem",
    },
    # Alla dokument ska kunna skannas om, även de utan per-sida-rader.
    ("rescan-page", "pdf_stem"): {
        "sources": ("state:pdf_files",),
        "pattern": "",
        "empty": "— välj dokument —",
        "as": "stem",
    },
    # Dokumentläget: alla dokument ska kunna väljas, som för rescan-page.
    ("rescan-pages", "pdf_stem"): {
        "sources": ("state:pdf_files",),
        "pattern": "",
        "empty": "— alla dokument (poängurval) —",
        "as": "stem",
    },
    ("llm-correct", "test"): {
        "sources": ("generated/text",),
        "pattern": "*.txt",
        "empty": "— välj textfil —",
        "as": "path",
    },
}

# Äldre modellstyrning som de namngivna LLM-profilerna ersätter. Flaggorna
# finns kvar i CLI:t men visas inte i adminformulären när profilen styr valet.
LEGACY_LLM_PARAMS = ("provider", "model", "base_url")

# Parametrar som bara är CLI-flaggor och aldrig blir fält i Admin-formuläret.
# rescan-page --restore-reading sätts av Sidgranskningens återställningsknapp.
ADMIN_HIDDEN_PARAMS: dict[str, tuple[str, ...]] = {
    "rescan-page": ("restore_reading",),
    "verify-mordnatten": ("revert", "model", "verify_version"),
}

# Värdet för systemloggen i källväljaren (felloggen, se errors_log.py).
SYSTEM_LOG_OPTION = "system"
# Streamlit-sidornas egen logg (web_log): citatlänkar, Sidgranskning m.m.
WEB_LOG_OPTION = "web"

# Lässfönster och visningstak: en jobblogg kan vara flera MB.
LOG_SCAN_LINES = 5000
LOG_SHOW_LINES = 300


def filter_log_lines(text: str, *, level: str = "all", query: str = "") -> list[str]:
    """Filtrera loggrader på nivå och fritext (skiftlägesokänsligt).

    Nivån läses ur ``[info]``/``[warning]``/``[error]``. Rader utan egen nivå
    (fortsättningsrader och felloggens rader) ärver föregående rads nivå, och
    felloggen räknas därför som ``error``.
    """
    needle = query.strip().casefold()
    kept: list[str] = []
    current = "error"
    for line in text.splitlines():
        match = _LOG_LEVEL_RE.search(line)
        if match:
            current = match.group(1).casefold()
            if current == "success":
                current = "info"
        if level != "all" and current != level:
            continue
        if needle and needle not in line.casefold():
            continue
        kept.append(line)
    return kept


def load_settings() -> dict[str, str]:
    """Läs sparad base-path och debug-inställning, annars projektroten/av."""
    settings: dict[str, str] = {BASE_KEY: str(ROOT), DEBUG_KEY: ""}
    if SETTINGS_FILE.exists():
        try:
            stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(stored, dict) and stored.get(BASE_KEY):
                settings[BASE_KEY] = str(stored[BASE_KEY])
            if isinstance(stored, dict):
                settings[DEBUG_KEY] = str(stored.get(DEBUG_KEY) or "")
        except (OSError, ValueError):
            pass
    return settings


def save_settings(settings: Mapping[str, str]) -> None:
    """Spara base-path och debug-inställning till generated/admin_settings.json."""
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(
        json.dumps(
            {
                BASE_KEY: settings.get(BASE_KEY, str(ROOT)),
                DEBUG_KEY: settings.get(DEBUG_KEY, ""),
            },
            indent=2, ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def apply_debug_logging(settings: Mapping[str, str]) -> bool:
    """Applicera sparad debug-inställning på processmiljön.

    Nya jobb ärver miljön från processen som startar dem, så växlingen i
    Logg-fliken styr vad som loggas. Pågående jobb påverkas inte.
    """
    import os

    from operations.context import DEBUG_ENV, debug_value_enabled

    enabled: bool = debug_value_enabled(settings.get(DEBUG_KEY))
    os.environ[DEBUG_ENV] = "1" if enabled else ""
    return enabled


PROMPT_WRITING_HELP = """**Så skriver du en systemprompt**

Systemprompten är modellens återkommande arbetsinstruktion. Skriv själva
utredningsfrågan i Utredning-fliken. Utgå gärna från standardtexten och ändra
en sak i taget: exempelvis svarslängd, disposition eller hur jämförelser görs.

- Skriv tydliga uppmaningar: ”Börja med ett kort svar” eller ”Skilj källuppgifter
  från egna tolkningar”. Undvik motstridiga krav som både ”var mycket kort” och
  ”redovisa alla detaljer”.
- Behåll kravet på källhänvisningar nära sakuppgifterna: `[Nr X, sida Y]`, med
  dokument-ID och sida från underlaget. Be modellen redovisa luckor och
  motsägelser, markera OCR-osäkerhet och aldrig fylla i maskeringar.
- Beskriv hur modellen ska arbeta, inte vilken slutsats den ska komma fram till.
  Skriv hellre ”Pröva uppgifter både för och emot hypotesen” än ”Visa att X är skyldig”.
- I MCP-läget bör en egen prompt beskriva `propose_leads`, som föreslår spår att
  gräva vidare i och en eventuell motfråga. Verktygets egen beskrivning räcker för
  att det ska fungera, men spåren blir bättre om prompten säger vad ett bra spår
  är: en lucka eller motsägelse i hämtat material, med belägg som exakt `source`
  och sida, och aldrig en gissning om maskerat innehåll.
- Om MCP-prompten använder `timeline`, `find_contradictions` eller
  `document_context`, be modellen läsa källsidan med `get_page` före citat,
  ange granskningsstatus och lämna maskade vittnen anonyma. Be den också
  redovisa en härledd tid som härledd (den räknas ur en händelse, källan anger
  inget klockslag) och ange vittnesnamnets källa; motsägelser i tid gäller bara
  uttalade klockslag.
- En egen sparad prompt **ersätter hela standardprompten**; den läggs inte till
  efteråt. Behåll därför de grundregler du vill använda. Prompttext kan inte
  lägga till verktyg eller ge åtkomst till nya datakällor.

**Prova ändringen:** ställ samma fråga före och efter och jämför källstöd,
osäkerheter och läsbarhet. För en pågående OpenAI/DeepSeek-chatt i MCP-läget,
välj **Ny konversation**. **Spara** gäller bara detta fält; **Återställ till
standard** tar bort din egen text för detta läge.
"""

# Kort lägesnamn i expander-rubriken; samma nycklar som PROMPT_MODE_HELP.
PROMPT_MODE_LABELS = {"rag": "RAG", "mcp": "MCP"}

PROMPT_MODE_HELP = {
    "rag": """**RAG: svara utifrån utdragen**

Modellen får sökutdrag tillsammans med frågan. Den kan inte själv söka vidare
eller anropa `search_archive` eller `get_page` i detta läge. Skriv därför regler
för hur utdragen ska användas och hur otillräckligt underlag ska redovisas.
Antalet träffar och sökmetoden väljer du i RAG-lägets **Sökinställningar** i
sidofältet.

**Exempel på en regel att lägga till i standardtexten:**

> Vid jämförelser, beskriv vad källorna är överens om och var de skiljer sig.
> Ange källa för varje uppgift och avsluta med vad utdragen inte kan avgöra.
""",
    "mcp": """**MCP: sök och läs med verktyg**

Du kan hänvisa till följande verktyg i instruktionerna. Du behöver inte
skriva programkod eller ange alla parametrar; modellen får verktygens schema.

- `search_archive`: söker textutdrag i arkivet. `query` är sökfrågan på svenska.
  `top_k=50` anger antal kandidater (5–50), `top_n=6` antal träffar (1–15).
  `hybrid=true` kombinerar vektor- och ordsökning när det stöds;
  `rerank=true` omrankar träffarna för relevans. Sökdjupet, rerankern, antalet
  träffar, antalet verktygsomgångar och taket för webbsökningar per fråga styrs
  av operatören i gränssnittet, så modellen behöver inte ange dem.
- `timeline`: visar tidsföljd med händelse, vittne, plats, granskningsstatus och källsida.
  En relativ tidsuppgift får en tid härledd ur en ankarhändelse, märkt
  `(härledd: …)`, och ett namn ur sidans OCR-text märks som obekräftat av titeln.
  `bara_granskade` begränsar till mänskligt granskade; maskinkontrollerade ingår inte.
- `find_contradictions`: visar par av motstridiga uppgifter och deras källsidor.
  Tider jämförs bara mellan uttalade klockslag, aldrig mellan härledda tider, och
  platser bara för samma vittne.
- `document_context`: visar ett dokuments uppslag, hänvisningar, delar och antal
  observationer per status. Använd exakt `source` från `search_archive`.

Be modellen läsa källsidan med `get_page` innan den citerar en uppgift ur grafen,
ange status **ogranskad** eller **maskinkontrollerad** när den gäller och aldrig
namnge ett maskat vittne. **Maskinkontrollerad** betyder kontrollerad av regler och
en andra modell, inte av människa; `bara_granskade` i `timeline` och
`find_contradictions` visar bara mänskligt granskade (godkända och rättade)
observationer, så maskinkontrollerade ingår inte.

- `get_page`: läser texten på en sida. `source` ska vara det exakta filnamnet
  från sökträffens `source`-rad, och `page` sidnumret räknat från 1. Raden visar
  filnamnet som en JSON-sträng; verktyget ska få strängens värde. Be modellen
  använda detta filnamn, inte gissa utifrån dokumentets titel.
- `web_search`: söker på nätet utanför arkivet och ger webbsidor med titel,
  adress och utdrag (`max_results` 3–10). Verktyget finns bara när **Tillåt
  webbsök** är påslaget i sökinställningarna. Det används både när materialet är
  otydligt (maskeringar, oläsliga namn, okända förkortningar) och för att
  kontrollera sådant som går att belägga utanför arkivet — ett företag, en
  adress, ett vapenmärke, en tidningsannons — även när arkivet svarar.
  Uppgifterna är inte arkivmaterial: be modellen märka dem
  `[webbkälla: domän, titel](url)` med adressen synlig och aldrig använda
  `[Nr X, sida Y]` för dem. Osäkerhet är alltid ett skäl att söka: tvekar
  modellen, eller ger materialet inget entydigt svar, ska den söka innan den
  svarar.
- `propose_leads`: föreslår spår att gräva vidare i och en eventuell motfråga
  (`leads`, `counter_question`). Modellen anropar det högst en gång per svar, som
  sista åtgärd efter att svaret är skrivet. Ett spår har `title`, `why`,
  `question` och `sources`; högst fyra per svar. Belägget i `sources` ska vara
  `source` exakt ur en sökträffs `source`-rad plus sida, aldrig en källa modellen
  inte läst. Motfrågan ställs bara när svaret beror på operatörens avsikt.
  Verktyget finns alltid i utredningsläget och kräver inget reglage.

Claude kan visa namnen med prefixet `mcp__arkiv__`, till exempel
`mcp__arkiv__timeline`, `mcp__arkiv__find_contradictions`,
`mcp__arkiv__document_context`, `mcp__arkiv__search_archive`, `mcp__arkiv__get_page`,
`mcp__arkiv__web_search` och `mcp__arkiv__propose_leads`. Sidläsningen ger
arkivtext. Grafverktygen ger observationer och dokumentrelationer med källor.
Verktygen har läsåtkomst till arkivet.

**Exempel på en regel att lägga till i standardtexten:**

> Sök med search_archive och variera söktermerna om underlaget är svagt.
> Läs sidkontext med get_page innan du drar slutsatser av ett oklart citat.
> Sök även efter motsägande uppgifter. Avsluta med ett källbelagt svar och
> kvarstående osäkerheter när fortsatta sökningar inte ger nytt underlag.
> Märk varje uppgift från web_search som [webbkälla: domän, titel](url) och säg
> att den kommer från nätet, inte från arkivet.
> Kontrollera firmor, adresser och andra samtida företeelser på nätet även när
> arkivet svarar, och redovisa vad webben bekräftar eller motsäger. Sök varje
> gång du är osäker eller materialet inte ger ett entydigt svar, och säg vad som
> fortfarande är osäkert. Frågor om nuläget — i dag, numera — söks alltid, och
> webbuppgiften dateras.

Undvik krav på att ”söka igenom hela arkivet”: sökträffarna är ett urval och
antalet verktygsomgångar är begränsat. Ett uteblivet fynd bevisar inte att
uppgiften saknas i arkivet.
""",
}


def load_prompts_form() -> dict[str, str]:
    """Sparade prompt-overrides (tom dict om inget sparats)."""
    # Mypy löser syskonmodulen prompts som Any under `--explicit-package-bases src`
    # (samma gäller db/config), så returtypen måste hävdas uttryckligen.
    return cast(dict[str, str], prompts.load_prompts())


def save_prompts_form(varden: Mapping[str, str]) -> None:
    """Spara prompt-overrides från Inställningar-formuläret."""
    prompts.save_prompts(varden)


def reset_prompts_form(nyckel: str | None = None) -> None:
    """Återställ en prompt (eller båda om nyckel utelämnas) till standard."""
    if nyckel is None:
        prompts.save_prompts({})
        return
    prompts.save_prompts({k: v for k, v in prompts.load_prompts().items() if k != nyckel})


def resolve_path_default(default: object, settings: Mapping[str, str]) -> object:
    """Om-rotar en standardväg under ROOT till base-path.

    Sökvägar under projektroten (downloaded/, generated/, tessdata/ …) löses mot
    den konfigurerade base-path. Sökvägar utanför ROOT och None lämnas orörda.
    """
    if default is None:
        return None
    try:
        rel = Path(str(default)).relative_to(ROOT)
    except ValueError:
        return str(default)
    base = Path(settings.get(BASE_KEY) or ROOT)
    return str(base / rel)


def get_settings() -> dict[str, str]:
    """Returnera systeminställningarna (session_state-cachat, initierat från fil)."""
    import streamlit as st

    if "admin_settings" not in st.session_state:
        st.session_state["admin_settings"] = load_settings()
    settings: dict[str, str] = st.session_state["admin_settings"]
    return settings


def render_settings_tab() -> None:
    """Rendera Inställningar-fliken: sökvägar och de redigerbara promptarna."""
    import streamlit as st

    settings = get_settings()
    st.subheader("Sökvägar")
    st.caption("Base-path som alla underkataloger (downloaded/, generated/, …) löses mot.")
    base = st.text_input(
        "Base-path",
        value=settings.get(BASE_KEY, str(ROOT)),
        key="setting_base",
    )
    st.caption(
        "Underkatalogerna är hårdkodade: "
        + ", ".join(rel for _, _, rel in SYSTEM_PATHS)
        + "."
    )
    if st.button("Spara inställningar", key="settings_save"):
        updated = {**get_settings(), BASE_KEY: base}
        save_settings(updated)
        st.session_state["admin_settings"] = updated
        st.session_state["_admin_settings_version"] = (
            st.session_state.get("_admin_settings_version", 0) + 1
        )
        st.success("Inställningar sparade.")

    st.divider()
    st.subheader("Promptar")
    st.caption(
        "Systempromptar för Utredning-sidans två lägen. Lämnas ett fält tomt "
        "används standardtexten. Ändringar gäller vid nästa fråga — i en pågående "
        "OpenAI/DeepSeek-chatt i MCP-läget först efter Ny konversation."
    )
    sparade = load_prompts_form()
    falt = (
        ("rag", "Fråga arkivet (RAG)", "Systemprompten som styr svaren i RAG-läget.",
         prompts.SYSTEM_PROMPT),
        ("mcp", "Utredningsläge (MCP)",
         "Systemprompten som styr utredningsassistenten i MCP-läget.",
         prompts.MCP_SYSTEM_PROMPT),
    )
    for nyckel, etikett, hjalp, standard in falt:
        with st.container(border=True):
            with st.expander(f"Skrivhjälp för {PROMPT_MODE_LABELS[nyckel]}"):
                st.markdown(PROMPT_WRITING_HELP)
                st.markdown(PROMPT_MODE_HELP[nyckel])
            text = st.text_area(
                etikett,
                value=sparade.get(nyckel, standard),
                height=200,
                key=f"prompt_{nyckel}",
                help=hjalp,
            )
            col_save, col_reset = st.columns(2)
            if col_save.button("Spara", key=f"prompt_{nyckel}_save"):
                # Behåll den andra promptens override; tomt fält rensar bara den egna.
                save_prompts_form({**load_prompts_form(), nyckel: text})
                st.success(f"{etikett}: sparad.")
            if col_reset.button("Återställ till standard", key=f"prompt_{nyckel}_reset"):
                reset_prompts_form(nyckel)
                # Widget-state överlever rerun — rensa den så fältet ritas med standardtexten.
                st.session_state.pop(f"prompt_{nyckel}", None)
                st.rerun()


def _ladda_llm_profiler_state() -> tuple[dict[str, dict], str]:
    """Hämta profiler och standardnamn till session state första gången sidan ritas.

    Returnerar profil-dicten (som ändras på plats vid borttagning) och standardnamnet.
    """
    import streamlit as st

    import config as llm_config

    if "llm_profiles" not in st.session_state:
        all_cfg = llm_config.load_all()
        st.session_state["llm_profiles"] = all_cfg["profiles"]
        st.session_state["llm_default"] = all_cfg["default"]
    profiles: dict[str, dict] = st.session_state["llm_profiles"]
    default_name: str = st.session_state["llm_default"]
    return profiles, default_name


def _synka_llm_urval(profiles: dict[str, dict], default_name: str) -> None:
    """Applicera väntande val och se till att det valda namnet finns bland profilerna."""
    import streamlit as st

    # Pending-val (från lägg till/ta bort) appliceras innan selectboxen renderas.
    pending = st.session_state.pop("llm_pending_selection", None)
    if pending in profiles:
        st.session_state["llm_selected"] = pending
    if "llm_selected" not in st.session_state or st.session_state["llm_selected"] not in profiles:
        st.session_state["llm_selected"] = default_name


def _render_llm_rubrik() -> None:
    """Rita rubriken, beskrivningen och eventuellt flashmeddelande från föregående sparning."""
    import streamlit as st

    st.subheader("LLM-konfigurationer")
    st.caption(
        "Varje konfiguration samlar namn, tjänst, modell och autentisering. "
        "Välj sedan konfiguration per sida eller operation."
    )

    flash = st.session_state.pop("llm_flash", None)
    if flash:
        st.success(flash)


def _llm_formulardata(
    profiles: dict[str, dict], selected: str, creating: bool
) -> tuple[str, dict]:
    """Returnera formulärets nyckelprefix och profilen som formuläret ska visa."""
    import streamlit as st

    import config as llm_config

    profile_key = (
        f"new_{st.session_state.get('llm_new_version', 0)}"
        if creating
        else selected
    )
    profile = dict(llm_config._DEFAULTS) if creating else profiles[selected]
    return profile_key, profile


def _render_llm_profilval(
    conn: sqlite3.Connection, profiles: dict[str, dict], default_name: str, creating: bool
) -> tuple[str, str]:
    """Rita väljaren med knapparna Ny och Ta bort och returnera valt namn och standardnamn.

    Borttagning ändrar profilerna på plats och kör om sidan, så standardnamnet
    returneras alltid i det skick som gäller efter körningen.
    """
    import streamlit as st

    import config as llm_config
    import db

    profile_names = list(profiles.keys())
    # vertical_alignment="bottom" lägger knapparna i nivå med dropdownen
    # i stället för med dess etikett.
    select_col, new_col, delete_col = st.columns([5, 1, 1], vertical_alignment="bottom")
    selected = select_col.selectbox(
        "Konfiguration",
        profile_names,
        key="llm_selected",
        disabled=creating,
        format_func=lambda name: f"{name} (standard)" if name == default_name else name,
    )
    if new_col.button("Ny", key="llm_new", use_container_width=True):
        st.session_state["llm_new_version"] = (
            st.session_state.get("llm_new_version", 0) + 1
        )
        st.session_state["llm_creating"] = True
        st.rerun()
    if delete_col.button(
        "Ta bort",
        key="llm_del",
        disabled=creating or len(profiles) <= 1,
        use_container_width=True,
    ):
        if len(profiles) <= 1:
            # Kan bara nås programmatiskt (knappen är inaktiverad när bara en
            # profil finns) — men next(iter(...)) nedan skulle krascha här.
            st.error("Den sista konfigurationen kan inte tas bort.")
            st.stop()
        del profiles[selected]
        next_name = next(iter(profiles))
        if selected == default_name:
            default_name = next_name
        llm_config.save_profiles(profiles, default_name)
        # Räknaren hör till profilen; annars ärver en ny profil med samma
        # namn den borttagnas token och kostnader.
        db.delete_llm_usage(conn, selected)
        st.session_state["llm_profiles"] = profiles
        st.session_state["llm_default"] = default_name
        st.session_state["llm_pending_selection"] = next_name
        st.session_state["llm_flash"] = f"'{selected}' borttagen."
        st.rerun()
    return selected, default_name


def _render_llm_namn_fält(
    profile_key: str,
    selected: str,
    default_name: str,
    creating: bool,
) -> tuple[str, bool]:
    """Rita namnfältet och kryssrutan för standardkonfiguration."""
    import streamlit as st

    name = st.text_input(
        "Namn",
        value="" if creating else selected,
        key=f"llm_name_{profile_key}",
        placeholder="Exempel: DeepSeek snabb",
    )
    make_default = st.checkbox(
        "Använd som standardkonfiguration",
        value=not creating and selected == default_name,
        key=f"llm_make_default_{profile_key}",
        disabled=not creating and selected == default_name,
        help=(
            "Standardkonfigurationen kan inte avmarkeras. Välj en annan "
            "konfiguration och markera den i stället."
            if not creating and selected == default_name
            else None
        ),
    )
    return name, make_default


def _render_llm_anvandning(conn: sqlite3.Connection, selected: str) -> None:
    """Visa ackumulerade token och kostnader för profilen (state.db).

    Samma siffra som Utrednings sidofält visar.
    """
    import streamlit as st

    import db
    import llm_usage

    usage = db.get_llm_usage(conn, selected)
    rad = llm_usage.format_summary(llm_usage.totals_from_row(usage))
    senast = f" · senast {usage['last_model']}" if usage["last_model"] else ""
    st.caption(f"Ackumulerat: {rad}{senast}")


def _render_llm_tjanst(profile: dict, profile_key: str) -> tuple[str, dict, dict]:
    """Rita väljaren för tjänst och returnera tjänstens namn, katalogpost och fältstandarder."""
    import streamlit as st

    import backends

    keys = list(backends.BACKENDS.keys())
    saved_name = profile.get("backend_name", keys[0])
    backend_name = st.selectbox(
        "Tjänst",
        keys,
        index=keys.index(saved_name) if saved_name in keys else 0,
        key=f"llm_backend_{profile_key}",
    )
    backend = backends.BACKENDS[backend_name]
    field_defaults = llm_form_defaults(profile, backend_name, backend)
    return backend_name, backend, field_defaults


def _render_llm_webbsok_standard(
    backend_name: str,
    backend: dict,
    field_defaults: dict,
    selected: str,
    profile_key: str,
    creating: bool,
) -> tuple[bool, str]:
    """Rita kryssrutan för webbsökens standardprofil.

    Förstahandsvalet: samma form som "Använd som standardkonfiguration" — en
    kryssruta per profil, applicerad när formuläret sparas. Bara profiler vars
    leverantör har en sök-API kan väljas; DeepSeek och custom-endpoints har ingen.
    Returnerar kryssrutans värde och den sparade standarden.
    """
    import streamlit as st

    import backends
    import config as llm_config

    sparad_sok_standard = llm_config.load_search_default()
    sokbar = backends.provider_from_endpoint(
        field_defaults["base_url"], backend["kind"]
    ) is not None
    make_web_search_default = st.checkbox(
        "Använd som standard för webbsök",
        value=not creating and selected == sparad_sok_standard,
        key=f"llm_web_search_default_{profile_key}",
        disabled=not sokbar,
        help=(
            "Profilen ligger då först och är förvald i **Sökmodell** i "
            "utredningslägets sökinställningar. Det är här man pekar ut en billig "
            "konfiguration för sökningarna — sökträffarna kommer från sökmotorn, "
            "inte från modellen. "
            + ("" if sokbar else
               f"**{backend_name}** har ingen sök-API, så den kan inte vara "
               "förstahandsval för webbsök.")
        ),
    )
    return make_web_search_default, sparad_sok_standard


def _render_llm_modell(
    backend: dict,
    backend_name: str,
    profile_key: str,
    field_defaults: dict,
    base_url_key: str,
    api_key_env_key: str,
) -> tuple[str, dict]:
    """Rita modellväljaren och returnera modellnamnet och hämtad prisinfo (tom om ingen).

    Modellkatalogen och priserna hämtas med fem minuters cache; nyckelvärdet
    används aldrig som cache-nyckel.
    """
    import os

    import streamlit as st

    import backends

    saved_model = field_defaults["model"]
    selected_base_url = str(
        st.session_state.get(base_url_key, field_defaults["base_url"])
    )
    selected_api_key_env = str(
        st.session_state.get(api_key_env_key, field_defaults["api_key_env"])
    ).strip()

    @st.cache_data(ttl=300, show_spinner=False)
    def _cached_provider_models(base_url: str, api_key_env: str) -> list[str]:
        """Hämta modellkatalog utan att använda nyckelvärdet som cache-nyckel."""
        return cast(
            list[str], backends.fetch_models(base_url, os.environ.get(api_key_env, ""))
        )

    @st.cache_data(ttl=300, show_spinner=False)
    def _cached_provider_pricing(base_url: str, api_key_env: str) -> dict[str, dict]:
        """Hämta prislista per modell utan att använda nyckelvärdet som cache-nyckel."""
        return cast(
            dict[str, dict],
            backends.fetch_model_pricing(base_url, os.environ.get(api_key_env, "")),
        )

    model_catalog = backends.available_models(
        {**backend, "base_url": selected_base_url},
        fetcher=lambda base_url, _api_key: _cached_provider_models(
            base_url, selected_api_key_env
        ),
    )
    model_pricing = (
        _cached_provider_pricing(selected_base_url, selected_api_key_env)
        if selected_base_url
        else {}
    )
    model_options, model_selection = llm_model_options(
        {"models": model_catalog}, saved_model
    )
    model_choice = st.selectbox(
        "Modell",
        model_options,
        index=model_options.index(model_selection),
        key=f"llm_model_choice_{profile_key}_{backend_name}",
        format_func=lambda m: format_model_option(m, model_pricing),
    )
    if model_choice == CUSTOM_MODEL_LABEL:
        model = st.text_input(
            "Eget modellnamn",
            value=saved_model if saved_model not in backend.get("models", []) else "",
            key=f"llm_custom_model_{profile_key}_{backend_name}",
        )
        return model, {}
    return model_choice, model_pricing.get(model_choice, {})


def _render_llm_priser(
    profile: dict,
    profile_key: str,
    backend_name: str,
    fetched_price: dict,
) -> tuple[float, float, float]:
    """Visa hämtade priser eller rita de tre manuella prisfälten.

    Returnerar input-, output- och cache-träffpriset i USD per 1M token.
    """
    import streamlit as st

    if fetched_price:
        # Escapad $ — två $ i samma markdown-block blir annars LaTeX-matte
        # hos Streamlit (samma gotcha som sidofältets kostnadsräknare).
        escaped_price_text = format_fetched_price(fetched_price).replace("$", "\\$")
        st.caption(
            f"✓ Pris hämtat automatiskt från {backend_name}: "
            f"{escaped_price_text}. Används för kostnadsräkningen i "
            "Utrednings sidofält och här intill."
        )
        return (
            fetched_price.get("input_price_usd", 0.0),
            fetched_price.get("output_price_usd", 0.0),
            fetched_price.get("cache_hit_price_usd", 0.0),
        )

    st.caption(
        "Priser (valfritt) — USD per 1M token. Används för kostnadsräkningen "
        "i Utrednings sidofält och här intill; tomt ger \"kostnad okänd\"."
    )
    price_defaults = profile if profile.get("backend_name") == backend_name else {}
    price_cols = st.columns(3)
    input_price = price_cols[0].number_input(
        "Input ($/1M)",
        min_value=0.0,
        value=float(price_defaults.get("input_price_usd") or 0.0),
        step=0.01,
        format="%.4f",
        key=f"llm_input_price_{profile_key}_{backend_name}",
        help="Pris för icke-cachade indata-token.",
    )
    output_price = price_cols[1].number_input(
        "Output ($/1M)",
        min_value=0.0,
        value=float(price_defaults.get("output_price_usd") or 0.0),
        step=0.01,
        format="%.4f",
        key=f"llm_output_price_{profile_key}_{backend_name}",
        help="Pris för genererade token.",
    )
    cache_hit_price = price_cols[2].number_input(
        "Cache-träff ($/1M)",
        min_value=0.0,
        value=float(price_defaults.get("cache_hit_price_usd") or 0.0),
        step=0.01,
        format="%.4f",
        key=f"llm_cache_hit_price_{profile_key}_{backend_name}",
        help=(
            "Pris för cachade indata-token (DeepSeek cachar automatiskt). "
            "Tomt = samma pris som Input."
        ),
    )
    return input_price, output_price, cache_hit_price


def _render_llm_avancerat(
    profile: dict,
    profile_key: str,
    backend_name: str,
    backend: dict,
    field_defaults: dict,
    base_url_key: str,
    api_key_env_key: str,
    fetched_price: dict,
) -> tuple[str, str, float, float, float]:
    """Rita de avancerade inställningarna: endpoint, nyckelvariabel och priser.

    Returnerar base URL, miljövariabelns namn och de tre priserna.
    """
    import streamlit as st

    with st.expander(
        "Avancerade inställningar",
        expanded=bool(backend.get("configurable")),
    ):
        base_url = st.text_input(
            "Base URL",
            value=field_defaults["base_url"],
            key=base_url_key,
            help="Endpoint för OpenAI-kompatibla tjänster; lämnas tom för Claude.",
        )
        api_key_env = st.text_input(
            "Miljövariabel för API-nyckel",
            value=field_defaults["api_key_env"],
            key=api_key_env_key,
            help="Endast variabelns namn sparas, aldrig själva API-nyckeln.",
        )
        input_price, output_price, cache_hit_price = _render_llm_priser(
            profile, profile_key, backend_name, fetched_price
        )
    return base_url, api_key_env, input_price, output_price, cache_hit_price


def _render_llm_modellinstallningar(
    profile: dict,
    profile_key: str,
    backend_name: str,
    backend: dict,
) -> dict:
    """Rita modellinställningarna (temperatur m.m.) för OpenAI-kompatibla tjänster.

    Returnerar fältens värden som nyckelord till ``llm_profile_payload``; tomt
    betyder modellens standard. Claude-vägen tar inga sådana parametrar, så där
    ritas inget.
    """
    import json

    import streamlit as st

    if backend.get("kind") != "openai":
        return {}
    # Inställningarna hör till tjänsten (extra_body är leverantörsspecifik).
    sparat = profile if profile.get("backend_name") == backend_name else {}
    har_varden = any(k in sparat for k in ("temperature", "top_p", "presence_penalty",
                                           "extra_body"))
    with st.expander("Modellinställningar", expanded=har_varden):
        st.caption(
            "Valfritt. Tomt fält = modellens eller serverns standard. Gäller "
            "mordnattsextraktionen, grafgranskningen och Utredning."
        )
        kolumner = st.columns(3)
        varden: dict = {}
        for kolumn, (falt, etikett, lagst, hogst, hjalp) in zip(kolumner, (
            ("temperature", "Temperatur", 0.0, 2.0,
             "Lägre = mer förutsägbart. Qwen4 utan tänkande: 0.7."),
            ("top_p", "Top-p", 0.01, 1.0, "Andel av sannolikhetsmassan som samplas. Qwen4 utan "
             "tänkande: 0.8."),
            ("presence_penalty", "Presence penalty", -2.0, 2.0,
             "Bromsar upprepningar (0–2). Qwen4 utan tänkande: 1.5."),
        ), strict=True):
            sparat_varde = sparat.get(falt)
            varden[falt] = kolumn.number_input(
                etikett,
                min_value=lagst,
                max_value=hogst,
                value=float(sparat_varde) if sparat_varde is not None else None,
                step=0.05,
                format="%.2f",
                placeholder="standard",
                key=f"llm_{falt}_{profile_key}_{backend_name}",
                help=hjalp,
            )
        sparad_extra = sparat.get("extra_body")
        varden["extra_body_text"] = st.text_area(
            "Extra parametrar (JSON)",
            value=json.dumps(sparad_extra, ensure_ascii=False, indent=2) if sparad_extra else "",
            key=f"llm_extra_body_{profile_key}_{backend_name}",
            placeholder='{"chat_template_kwargs": {"enable_thinking": false}}',
            help=(
                "Skickas som extra fält i anropet, t.ex. för att styra tänkandet. "
                "Formen beror på modell och tjänst: Qwen4/Gemma 4 i oMLX "
                '`{"chat_template_kwargs": {"enable_thinking": false}}`, OpenRouter '
                '`{"reasoning": {"effort": "low"}}`.'
            ),
        )
    return varden


def _visa_llm_nyckelstatus(
    placeholder: Any, api_key_env: str, backend: dict
) -> None:
    """Visa om API-nyckelns miljövariabel finns i processmiljön.

    En tom override betyder inte att kända molntjänster blir nyckelfria:
    runtime-konfigurationen faller då tillbaka till backend-katalogens env.
    """
    import os

    env_key = api_key_env.strip() or str(backend.get("env") or "").strip()
    if env_key:
        available = bool(os.environ.get(env_key))
        status = "är tillgänglig" if available else "saknas i processmiljön"
        placeholder.caption(
            f"{'✓' if available else '⚠'} API-nyckeln `{env_key}` {status}."
        )
    else:
        placeholder.caption("✓ Ingen API-nyckel krävs av den valda tjänsten.")


def _render_llm_spara(
    conn: sqlite3.Connection,
    profiles: dict[str, dict],
    default_name: str,
    selected: str,
    creating: bool,
    name: str,
    make_default: bool,
    make_web_search_default: bool,
    sparad_sok_standard: str,
    make_translate_default: bool,
    backend_name: str,
    backend: dict,
    model: str,
    base_url: str,
    api_key_env: str,
    prices: tuple[float, float, float],
    sampling: dict | None = None,
) -> None:
    """Rita spara- och avbrytknapparna och spara formuläret när Spara trycks.

    Namnbyte flyttar räknaren, och en ogiltig profil visas som fel utan att sparas.
    """
    import streamlit as st

    import config as llm_config
    import db

    input_price, output_price, cache_hit_price = prices
    profile_key = f"new_{st.session_state.get('llm_new_version', 0)}" if creating else selected
    save_col, cancel_col = st.columns([3, 1])
    save_label = "Skapa konfiguration" if creating else "Spara ändringar"
    if save_col.button(save_label, key=f"llm_save_{profile_key}", type="primary"):
        try:
            payload = llm_profile_payload(
                backend_name=backend_name,
                provider=backend["kind"],
                model=model,
                base_url=base_url,
                api_key_env=api_key_env,
                input_price_usd=input_price,
                output_price_usd=output_price,
                cache_hit_price_usd=cache_hit_price,
                **(sampling or {}),
            )
            updated, updated_default = apply_llm_profile_form(
                profiles,
                selected_name=None if creating else selected,
                entered_name=name,
                payload=payload,
                default_name=default_name,
                make_default=make_default,
            )
        except ValueError as exc:
            st.error(str(exc))
        else:
            saved_name = name.strip()
            llm_config.save_profiles(
                updated,
                updated_default,
                translate_default=apply_task_default_form(
                    saved_name=saved_name,
                    selected_name=None if creating else selected,
                    checked=make_translate_default,
                    current=llm_config.load_translate_default(),
                ),
                web_search_default=apply_task_default_form(
                    saved_name=saved_name,
                    selected_name=None if creating else selected,
                    checked=make_web_search_default,
                    current=sparad_sok_standard,
                ),
            )
            if not creating and saved_name != selected:
                # Räknaren följer med vid namnbyte i stället för att lämnas kvar.
                db.rename_llm_usage(conn, selected, saved_name)
            st.session_state["llm_profiles"] = updated
            st.session_state["llm_default"] = updated_default
            st.session_state["llm_creating"] = False
            st.session_state["llm_pending_selection"] = saved_name
            st.session_state["llm_flash"] = f"'{saved_name}' sparad."
            st.rerun()
    if creating and cancel_col.button("Avbryt", key=f"llm_cancel_{profile_key}"):
        st.session_state["llm_creating"] = False
        st.rerun()


def render_llm_settings() -> None:
    """Rendera namngivna LLM-konfigurationer som ett sammanhållet formulär.

    Man lägger till/redigerar namngivna konfigurationer och väljer sedan vilken
    som ska användas per sida/operation. Sparas till generated/llm_config.json.
    API-nycklar visas eller lagras inte — endast om miljövariabeln är tillgänglig.
    """
    import streamlit as st

    import config as llm_config
    import db

    conn = db.connect()
    db.init_schema(conn)

    profiles, default_name = _ladda_llm_profiler_state()

    _render_llm_rubrik()
    _synka_llm_urval(profiles, default_name)
    creating = bool(st.session_state.get("llm_creating", False))

    with st.container(border=True):
        selected, default_name = _render_llm_profilval(conn, profiles, default_name, creating)

        profile_key, profile = _llm_formulardata(profiles, selected, creating)
        name, make_default = _render_llm_namn_fält(
            profile_key, selected, default_name, creating
        )
        if not creating:
            _render_llm_anvandning(conn, selected)

        backend_name, backend, field_defaults = _render_llm_tjanst(profile, profile_key)
        make_web_search_default, sparad_sok_standard = _render_llm_webbsok_standard(
            backend_name, backend, field_defaults, selected, profile_key, creating
        )
        make_translate_default = st.checkbox(
            "Använd som standard för översättning",
            value=not creating and selected == llm_config.load_translate_default(),
            key=f"llm_translate_default_{profile_key}",
            help="Översätter sidor på andra språk till svenska när nya dokument läses in. "
                 "Är ingen konfiguration vald hoppas översättningen över. Sidtexten skickas "
                 "till konfigurationens tjänst; en lokal modell är gratis.",
        )

        base_url_key = f"llm_base_url_{profile_key}_{backend_name}"
        api_key_env_key = f"llm_api_key_env_{profile_key}_{backend_name}"
        model, fetched_price = _render_llm_modell(
            backend, backend_name, profile_key, field_defaults, base_url_key, api_key_env_key
        )

        credential_status = st.empty()

        base_url, api_key_env, input_price, output_price, cache_hit_price = _render_llm_avancerat(
            profile,
            profile_key,
            backend_name,
            backend,
            field_defaults,
            base_url_key,
            api_key_env_key,
            fetched_price,
        )
        _visa_llm_nyckelstatus(credential_status, api_key_env, backend)
        sampling = _render_llm_modellinstallningar(profile, profile_key, backend_name, backend)

        _render_llm_spara(
            conn,
            profiles,
            default_name,
            selected,
            creating,
            name,
            make_default,
            make_web_search_default,
            sparad_sok_standard,
            make_translate_default,
            backend_name,
            backend,
            model,
            base_url,
            api_key_env,
            (input_price, output_price, cache_hit_price),
            sampling,
        )


def llm_model_options(backend: Mapping[str, object], saved_model: str) -> tuple[list[str], str]:
    """Returnera kända modellval och bevara ett sparat eget modellnamn."""
    configured_models = backend.get("models")
    models = (
        [str(model) for model in configured_models]
        if isinstance(configured_models, (list, tuple))
        else []
    )
    options = [*models, CUSTOM_MODEL_LABEL]
    selected = saved_model if saved_model in models else CUSTOM_MODEL_LABEL
    return options, selected


_FETCHED_PRICE_LABELS: tuple[tuple[str, str], ...] = (
    ("input_price_usd", "Input"),
    ("output_price_usd", "Output"),
    ("cache_hit_price_usd", "Cache-träff"),
)


def format_price_usd(value: float) -> str:
    """Formatera ett USD-pris utan att runda eller visa onödiga nollor.

    30.0 → "30", 2.5 → "2.5", 0.035 → "0.035" — ``str()`` ger redan Pythons
    kortaste decimalrepresentation som rundtrippar exakt, så den enda
    efterbehandlingen som behövs är att klippa ett rent heltals ".0"."""
    text = str(float(value))
    return text[:-2] if text.endswith(".0") else text


def format_fetched_price(pricing: Mapping[str, float]) -> str:
    """Formatera ett hämtat prisobjekt (USD per 1M token) som kompakt text."""
    return " · ".join(
        f"{label} {format_price_usd(pricing[key])} $/1M"
        for key, label in _FETCHED_PRICE_LABELS
        if key in pricing
    )


def format_model_option(model: str, pricing: Mapping[str, Mapping[str, float]]) -> str:
    """Formatera en modell-rad för rullistan, med pris inline när det är känt.

    Håller valet (Streamlits ``format_func``) separat från det sparade
    modellnamnet — rullistan visar en dekorerad etikett, men ``model``-värdet
    som faktiskt sparas i profilen förblir leverantörens egna modell-id.
    """
    known = pricing.get(model)
    if not known:
        return model
    input_price = known.get("input_price_usd")
    output_price = known.get("output_price_usd")
    if input_price is None or output_price is None:
        return model
    return (
        f"{model} — in ${format_price_usd(input_price)} "
        f"/ out ${format_price_usd(output_price)} per 1M"
    )


def llm_form_defaults(
    profile: Mapping[str, object],
    backend_name: str,
    backend: Mapping[str, object],
) -> dict[str, str]:
    """Använd profilvärden tills tjänsten byts, då tjänstens defaults gäller."""
    same_backend = profile.get("backend_name") == backend_name
    source = profile if same_backend else backend
    return {
        "model": str(source.get("model") or backend.get("model") or ""),
        "base_url": str(source.get("base_url") or backend.get("base_url") or ""),
        "api_key_env": str(source.get("api_key_env") or backend.get("env") or "").strip(),
    }


def apply_task_default_form(
    *, saved_name: str, selected_name: str | None, checked: bool, current: str
) -> str:
    """Profilen för en uppgift (webbsök, översättning) efter ett sparat profilformulär.

    - Ett namnbyte följer med, annars pekar valet på en profil som inte finns.
    - Ikryssad ruta gör den här profilen till förstahandsval.
    - Urkryssad ruta tar bort valet, men bara om det var den här profilen.
    """
    if not selected_name and checked:
        return saved_name
    ny = saved_name if (selected_name and selected_name == current) else current
    if checked:
        return saved_name
    return "" if ny == saved_name else ny


def apply_llm_profile_form(
    profiles: Mapping[str, Mapping[str, object]],
    *,
    selected_name: str | None,
    entered_name: str,
    payload: Mapping[str, object],
    default_name: str,
    make_default: bool,
) -> tuple[dict[str, dict], str]:
    """Applicera skapa/redigera/namnbyte och standardval i ett enda steg."""
    name = entered_name.strip()
    if not name:
        raise ValueError("Ange ett namn på konfigurationen.")
    if name in profiles and name != selected_name:
        raise ValueError(f"Det finns redan en konfiguration som heter '{name}'.")

    updated = {profile_name: dict(profile) for profile_name, profile in profiles.items()}
    if selected_name is not None:
        updated.pop(selected_name)
    updated[name] = dict(payload)

    if make_default or selected_name == default_name:
        default_name = name
    return updated, default_name


def llm_profile_payload(
    *,
    backend_name: str,
    provider: str,
    model: str,
    base_url: str,
    api_key_env: str,
    input_price_usd: float | None = 0.0,
    output_price_usd: float | None = 0.0,
    cache_hit_price_usd: float | None = 0.0,
    temperature: float | None = None,
    top_p: float | None = None,
    presence_penalty: float | None = None,
    extra_body_text: str = "",
) -> dict:
    """Bygg den persistenta profilen utan hemliga API-nyckelvärden.

    Priser (USD per 1M token) sparas bara när de är satta; en tom ruta ska ge
    \"kostnad okänd\" i gränssnittet, inte en nollkostnad. Modellinställningarna
    sparas likaså bara när de är satta (tomt = modellens standard) och kontrolleras
    med ``config.sampling_from_profile``; ett fel värde ger ``ValueError``."""
    import config as llm_config

    payload: dict = {
        "backend_name": backend_name,
        "provider": provider,
        "model": model,
        "base_url": base_url,
        "api_key_env": api_key_env.strip(),
    }
    for key, value in (
        ("input_price_usd", input_price_usd),
        ("output_price_usd", output_price_usd),
        ("cache_hit_price_usd", cache_hit_price_usd),
    ):
        if value:
            payload[key] = float(value)
    for key, sampling_value in (
        ("temperature", temperature),
        ("top_p", top_p),
        ("presence_penalty", presence_penalty),
    ):
        if sampling_value is not None:
            payload[key] = float(sampling_value)
    extra_body = llm_config.extra_body_from_text(extra_body_text)
    if extra_body:
        payload["extra_body"] = extra_body
    llm_config.sampling_from_profile(payload)
    return payload


def numeric_input_bounds(
    name: str, kind: str
) -> tuple[int | float | None, int | float | None]:
    """Härled vettiga min/max-värden för en ``number_input``-widget.

    Antalsparametrar (jobs, batch, chunk-*) kräver positiva heltal, trösklar
    hålls inom 0–100 och DPI kräver ett positivt värde. Parametrar som använder
    0 som "ingen begränsning" (limit/test/top/min_freq) tillåter 0.
    """
    lowered = name.lower()
    if kind == "int":
        if "dpi" in lowered or lowered == "page":
            return 1, None
        if any(marker in lowered for marker in ("jobs", "batch", "chunk", "per_file")):
            return 1, None
        return 0, None
    if kind == "float" and "threshold" in lowered:
        return 0.0, 100.0
    return None, None


def choice_form_options(parameter) -> tuple[list[str], object]:
    """Returnera (etiketter, förvalt värde) för en choice-parameter.

    Choice-parametrar med default None får ett "oförändrad"-alternativ först,
    som mappar till None så värdet kan lämnas orört.
    """
    if parameter.default is None:
        return [UNCHANGED_CHOICE_LABEL, *parameter.choices], UNCHANGED_CHOICE_LABEL
    return list(parameter.choices), parameter.default


def normalize_choice_selection(parameter, selection: str) -> object:
    """Mappa en widget-etikett till parameterns faktiska värde."""
    if selection == UNCHANGED_CHOICE_LABEL:
        return None
    return selection


def missing_required_paths(definition, params: Mapping[str, object]) -> list[str]:
    """Returnera namnen på obligatoriska path-/textparametrar utan angivet värde.

    Ett tomt fält normaliseras annars till ``Path("")`` (cwd) respektive en tom
    sträng (t.ex. inget valt dokument) — det måste stoppas i formuläret i stället.
    """
    missing: list[str] = []
    for parameter in definition.parameters:
        if not parameter.required or parameter.kind not in ("path", "str"):
            continue
        value = params.get(parameter.name)
        if value is None or str(value).strip() in ("", "."):
            missing.append(parameter.name)
    return missing


# Filväljaren listar kataloger med tusentals filer och state.db-frågor; de
# cachas i en minut så att nya filer dyker upp utan att varje rendering läser om.
_CHOICE_CACHE: dict[object, tuple[float, list]] = {}
_CHOICE_TTL_SECONDS = 60.0


def _cached(key: object, build: Callable[[], list]) -> list:
    """Returnera ett cachat värde, eller bygg om det när TTL gått ut."""
    now = time.monotonic()
    cached = _CHOICE_CACHE.get(key)
    if cached is not None and now - cached[0] < _CHOICE_TTL_SECONDS:
        return list(cached[1])
    value = build()
    _CHOICE_CACHE[key] = (now, value)
    return list(value)


def _files_in(directory: str, pattern: str) -> list[str]:
    """Filnamn i en katalog (cachat — katalogerna kan ha tusentals filer)."""
    def build() -> list:
        path = Path(directory)
        if not path.is_dir():
            return []
        return sorted(entry.name for entry in path.glob(pattern) if entry.is_file())

    return _cached(("files", directory, pattern), build)


def _page_stems() -> list[str]:
    """Dokument med per-sida-text i state.db (underlag för merge)."""
    import os

    def build() -> list:
        from contextlib import closing

        import db as state_db

        with closing(state_db.connect()) as conn:
            state_db.init_schema(conn)
            return list(state_db.list_page_stems(conn))

    return _cached(("page_stems", os.environ.get("STATE_DB", "")), build)


def _document_stems() -> list[str]:
    """Dokumenten i ``pdf_files`` utom raderade dubbletter (underlag för omskanning av en sida)."""
    import os

    def build() -> list:
        from contextlib import closing

        import db as state_db

        with closing(state_db.connect()) as conn:
            state_db.init_schema(conn)
            from page_review import reviewable_documents

            stems: list[str] = reviewable_documents(
                state_db.list_documents_for_review(conn), ROOT
            )
            return stems

    return _cached(("document_stems", os.environ.get("STATE_DB", "")), build)


def file_choices(
    sources: tuple[str, ...], pattern: str, *, settings: Mapping[str, str],
) -> list[tuple[str, str]]:
    """(värde, etikett) för filerna i väljarens källor, sorterade på etikett."""
    choices: dict[str, str] = {}
    for source in sources:
        if source == "state:pdf_pages":
            for stem in _page_stems():
                choices.setdefault(stem, stem)
            continue
        if source == "state:pdf_files":
            for stem in _document_stems():
                choices.setdefault(stem, stem)
            continue
        directory = Path(str(resolve_path_default(ROOT / source, settings)))
        for name in _files_in(str(directory), pattern):
            choices.setdefault(str(directory / name), Path(name).stem)
    return sorted(choices.items(), key=lambda item: item[1].casefold())


def _render_file_picker(
    spec: Mapping[str, Any], *, label: str, widget_key: str, disabled: bool,
    settings: Mapping[str, str], help_text: str | None = None,
) -> str:
    """Välj en befintlig fil i stället för att skriva sökvägen."""
    import streamlit as st

    choices = file_choices(tuple(spec["sources"]), str(spec["pattern"]), settings=settings)
    options = ["", *[value for value, _ in choices]]
    labels = {"": str(spec["empty"]), **{value: text for value, text in choices}}
    current = str(st.session_state.get(widget_key) or "")
    selected = st.selectbox(
        label,
        options,
        index=options.index(current) if current in options else 0,
        format_func=lambda value: labels.get(value, value),
        disabled=disabled,
        key=widget_key,
        help=" ".join(filter(None, (help_text, f"{len(choices)} filer att välja mellan."))),
    )
    if not selected:
        return ""
    return Path(selected).stem if spec["as"] == "stem" else str(selected)


def _render_parameter(
    parameter, *, widget_key: str, version: int, disabled: bool, label: str,
    picker: Mapping[str, Any] | None = None, settings: Mapping[str, str] | None = None,
    help_text: str | None = None, default_profile: str = "",
) -> object:
    """Rendera en parameter och returnera dess värde; ``help_text`` visas bakom ?."""
    import streamlit as st

    if picker is not None:
        return _render_file_picker(
            picker, label=label, widget_key=widget_key, disabled=disabled,
            settings=settings or {}, help_text=help_text,
        )
    if parameter.name == "profile":
        import config as llm_config

        all_profiles = llm_config.load_all()
        profile_names = list(all_profiles["profiles"].keys())
        default_profile = default_profile or all_profiles["default"]
        return st.selectbox(
            label,
            profile_names,
            index=profile_names.index(default_profile),
            key=widget_key,
            disabled=disabled,
            help=help_text,
        )
    if parameter.kind == "bool":
        return st.checkbox(
            label, value=bool(parameter.default), disabled=disabled, key=widget_key,
            help=help_text,
        )
    if parameter.kind in ("int", "float"):
        min_value, max_value = numeric_input_bounds(parameter.name, parameter.kind)
        # Titeln ritas separat: ``width`` begränsar annars även etiketten, och
        # ett smalt fält skulle tvinga fram radbrytning i rubriken.
        st.markdown(
            f"<div style='font-size:0.875rem;line-height:1.4;"
            f"margin:0 0 0.25rem 0'>{html.escape(label)}</div>",
            unsafe_allow_html=True, help=help_text,
        )
        kind = "int" if parameter.kind == "int" else "float"
        value = int(parameter.default or 0) if kind == "int" else float(parameter.default or 0.0)
        if min_value is not None and value < min_value:
            # Obligatoriska tal utan default (t.ex. sidnummer) börjar på minvärdet.
            value = min_value
        return st.number_input(
            label, value=value, step=1 if kind == "int" else None,
            min_value=min_value, max_value=max_value, disabled=disabled,
            key=widget_key, width=FIELD_WIDTHS[kind], label_visibility="collapsed",
        )
    if parameter.kind == "choice":
        options, default_selection = choice_form_options(parameter)
        index = options.index(default_selection) if default_selection in options else 0
        selection = st.selectbox(
            label, options=options, index=index, disabled=disabled,
            key=widget_key, help=help_text,
        )
        return normalize_choice_selection(parameter, selection)
    if parameter.kind == "path" and parameter.required:
        # Specifik fil användaren måste ange (t.ex. --in för sid-OCR).
        return st.text_input(
            label, value=str(parameter.default or ""), disabled=disabled,
            key=f"{widget_key}__v{version}", help=help_text,
        )
    return st.text_input(
        label, value=str(parameter.default or ""), disabled=disabled, key=widget_key,
        help=help_text,
    )


def _visible_parameters(definition, key: str) -> list:
    """Synliga parametrar i registryordning; hemliga och villkorliga tas bort.

    En parameter kan vara villkorad (run-pipelinens LLM-profil visas först när
    ``with_llm`` är valt). Värdet läses ur widgetens session state — det är
    samma värde widgeten visar — med parameterns default som fallback.
    """
    import streamlit as st

    with_llm = next((p for p in definition.parameters if p.name == "with_llm"), None)
    profilen_syns = with_llm is None or bool(
        st.session_state.get(f"{key}__with_llm", with_llm.default)
    )
    har_profil = any(p.name == "profile" for p in definition.parameters)
    dolda = ADMIN_HIDDEN_PARAMS.get(definition.id, ())
    return [
        parameter for parameter in definition.parameters
        if not parameter.secret
        and parameter.name not in dolda
        and not (parameter.name == "profile" and not profilen_syns)
        and not (har_profil and parameter.name in LEGACY_LLM_PARAMS)
    ]


def field_weight(label: str) -> int:
    """Kolumnvikt för ett fält: ungefär så brett att etiketten ryms på en rad."""
    return max(2, min(6, len(label) // 10))


def label_width_px(label: str) -> int:
    """Uppskattad bredd för en etikett så att titeln inte radbryts.

    Marginalen (+16 px) är den luft etiketten får i sin kolumn.
    """
    return int(len(label) * LABEL_CHAR_PX) + 16


def is_numeric_row(row: list) -> bool:
    """True när raden bara innehåller talfält."""
    return bool(row) and all(parameter.kind in FIELD_WIDTHS for parameter in row)


def numeric_row_spec(row: list, labels: Mapping[str, str]) -> tuple[list[int], int]:
    """Kolumner (px) och radbredd för en rad med bara talfält.

    Varje kolumn är så bred att etiketten ryms och fältet får plats, så fälten
    hamnar intill varandra i stället för utspridda över sidan.
    """
    widths = [
        max(label_width_px(labels.get(parameter.name) or parameter.help),
            FIELD_WIDTHS[parameter.kind] + 8)
        for parameter in row
    ]
    # Kolumnerna delar (radbredd - mellanrum), så exakt ett mellanrum läggs på.
    return widths, sum(widths) + ROW_GAP_PX


def row_specs(row: list, labels: Mapping[str, str]) -> list[int]:
    """Kolumnvikter för en rad, med en spacer sist så att raden packas till vänster."""
    weights = [
        field_weight(labels.get(parameter.name) or parameter.help)
        for parameter in row
    ]
    spacer = FORM_GRID - sum(weights)
    return [*weights, spacer] if spacer > 0 else weights


PROFILE_LABEL = "LLM-konfiguration"


def parameter_label(parameter, labels: Mapping[str, str]) -> str:
    """Etiketten formuläret visar för en parameter."""
    if parameter.name == "profile":
        return PROFILE_LABEL
    return labels.get(parameter.name) or parameter.help


def parameter_group(parameter) -> str:
    """Avsnittet en parameter hör till."""
    if parameter.kind == "bool":
        return GROUP_ALTERNATIVES
    if parameter.kind == "path":
        return GROUP_PATHS
    return GROUP_SETTINGS


def form_field_order(parameters: list) -> list:
    """Parametrarna i samma ordning som formuläret visar dem."""
    ordered: list = []
    for group, group_parameters in parameter_groups(parameters):
        for row in group_rows(group, group_parameters):
            ordered.extend(row)
    return ordered


def _silent_parameters(parameters: list) -> set[str]:
    """Parametrar som injiceras tyst i stället för att bli ett eget fält.

    Hårdkodade/om-rotade sökvägar (t.ex. ``--root`` och ``--txt``) ägs av
    Inställningar och ska inte bli fält i formuläret.
    """
    return {
        parameter.name for parameter in parameters
        if parameter.kind == "path" and not parameter.required
    }


def form_fields(definition, *, key: str | None = None) -> list:
    """Fälten formuläret visar, i renderingsordning."""
    parameters = _visible_parameters(definition, key or definition.id)
    silent = _silent_parameters(parameters)
    return form_field_order([
        parameter for parameter in parameters if parameter.name not in silent
    ])


def is_main_field(operation_id: str, parameter) -> bool:
    """Syns fältet direkt, eller ligger det under *Fler inställningar*?"""
    return bool(parameter.required) or parameter.name in MAIN_FIELDS.get(operation_id, ())


def parameter_groups(parameters: list) -> list[tuple[str, list]]:
    """Gruppera formulärfälten i visningsordning; tomma grupper hoppas över.

    Registryordningen bevaras inom varje grupp.
    """
    grouped: dict[str, list] = {name: [] for name in GROUP_ORDER}
    for parameter in parameters:
        grouped[parameter_group(parameter)].append(parameter)
    return [(name, grouped[name]) for name in GROUP_ORDER if grouped[name]]


def group_rows(group: str, parameters: list) -> list[list]:
    """Radindelning inom en grupp.

    Kryssrutor får en egen rad var. Breda fält (val, text) läggs först i rader
    om ``FORM_COLUMNS``, sedan talfälten tillsammans i en kompakt rad — annars
    hamnar smala talfält med stora luckor bredvid breda fält.
    """
    if group == GROUP_ALTERNATIVES:
        return [[parameter] for parameter in parameters]
    wide = [parameter for parameter in parameters if parameter.kind not in FIELD_WIDTHS]
    narrow = [parameter for parameter in parameters if parameter.kind in FIELD_WIDTHS]
    rows = [wide[index:index + FORM_COLUMNS]
            for index in range(0, len(wide), FORM_COLUMNS)]
    rows += [narrow[index:index + FORM_COLUMNS]
             for index in range(0, len(narrow), FORM_COLUMNS)]
    return rows


def form_button_label(operation_id: str, fallback: str) -> str:
    """Knapptext för en operation; layouten kan korta den ('Hämta')."""
    return str(FORM_LAYOUT.get(operation_id, {}).get("button") or fallback)


def operation_help(operation_id: str) -> SectionHelp:
    """Hjälp för ett avsnitt, eller en tom hjälp."""
    return OPERATION_HELP.get(operation_id, SectionHelp(""))


def form_header(operation_id: str, fallback: str = "") -> str:
    """Rubrik för ett avsnitt i en flik.

    ``FORM_LAYOUT`` kan korta rubriken (t.ex. *Palmemordsarkivet* i stället för
    operationens etikett), annars används operationens etikett.
    """
    return str(FORM_LAYOUT.get(operation_id, {}).get("header") or fallback)


def latest_review_backup(folder: Path) -> Path | None:
    """Senaste tidsstämplade kopian i den om-rotade katalogen."""
    candidates = sorted(
        (p for p in folder.glob("granskning-*.json")
         if re.fullmatch(r"granskning-\d{8}-\d{6}\.json", p.name) and p.is_file()),
        reverse=True,
    )
    return candidates[0] if candidates else None


def render_operation_form(
    definition, *, disabled: bool = False, settings: Mapping[str, str] | None = None,
    heading: str = "",
) -> dict[str, object] | None:
    """Rendera ett Streamlit-formulär för en operation.

    Bara de viktigaste fälten (``MAIN_FIELDS``) syns direkt; resten är hopfällda.
    Parametrarna läggs i ett rutnät (``FORM_COLUMNS`` per rad) så att fälten inte
    blir onödigt breda på en sida i full bredd. Returnerar parametrarna som dict
    när användaren startar operationen, annars None. Riskoperationer kräver en
    bekräftelsecheckbox och obligatoriska path-parametrar måste ha ett värde
    innan startknappen aktiveras.
    """
    import streamlit as st

    settings = settings if settings is not None else get_settings()
    version = st.session_state.get("_admin_settings_version", 0)
    key = f"{definition.id}"

    layout = FORM_LAYOUT.get(definition.id, {})
    labels: Mapping[str, str] = layout.get("labels") or {}
    heading = heading or form_header(definition.id, definition.label)
    parameters = _visible_parameters(definition, key)
    # Hårdkodade/om-rotade sökvägar injiceras tyst — de ska inte bli ett fält.
    # dry_run/rebuild blir en radioknapp när layouten säger det.
    silent = _silent_parameters(parameters)
    params: dict[str, object] = {
        parameter.name: resolve_path_default(parameter.default, settings)
        for parameter in parameters if parameter.name in silent
    }
    editable = form_field_order([
        parameter for parameter in parameters if parameter.name not in silent
    ])

    help_info = operation_help(definition.id)
    meanings = dict(help_info.options)
    translate_default = ""
    if definition.id == "translate":
        import config as llm_config

        translate_default = llm_config.load_translate_default()

    def draw_fields(parameters_to_draw: list, *, headings: bool = False) -> None:
        groups = parameter_groups(parameters_to_draw)
        for group, group_parameters in groups:
            if headings and len(groups) > 1:
                st.markdown(f"##### {group}")
            for row in group_rows(group, group_parameters):
                if group == GROUP_ALTERNATIVES:
                    # En kryssruta per rad i full bredd: i en smal kolumn klipps texten.
                    columns = [st.container()]
                elif is_numeric_row(row):
                    widths, total = numeric_row_spec(row, labels)
                    columns = st.columns(widths, gap="small", width=total)
                else:
                    columns = st.columns(row_specs(row, labels))
                for parameter, column in zip(row, columns, strict=False):
                    with column:
                        params[parameter.name] = _render_parameter(
                            parameter, widget_key=f"{key}__{parameter.name}", version=version,
                            disabled=disabled,
                            label=parameter_label(parameter, labels),
                            picker=FILE_PICKERS.get((definition.id, parameter.name)),
                            settings=settings,
                            help_text=meanings.get(parameter.name),
                            default_profile=translate_default,
                        )

    # Ett kort per operation ger tydlig avgränsning mellan sektionerna.
    with st.container(border=True):
        st.subheader(heading)
        if help_info.text:
            st.caption(help_info.text)
        if definition.id == "neo4j-backup":
            folder = Path(str(params["out_dir"]))
            latest = latest_review_backup(folder)
            st.caption(f"Senaste kopian: {latest}" if latest else "Ingen säkerhetskopia finns ännu.")

        draw_fields([p for p in editable if is_main_field(definition.id, p)])
        folded = [p for p in editable if not is_main_field(definition.id, p)]
        if folded:
            with st.expander("Fler inställningar"):
                draw_fields(folded, headings=True)

        # Obligatoriska path-parametrar utan värde får inte skickas vidare —
        # ett tomt fält skulle normaliseras till Path("") (cwd).
        missing = missing_required_paths(definition, params)
        if missing and not disabled:
            named = [
                parameter_label(parameter, labels)
                for parameter in editable if parameter.name in missing
            ] or missing
            st.error(f"Välj ett värde för: {', '.join(named)}")

        confirmed = True
        if definition.confirmation:
            confirmed = st.checkbox(
                definition.confirmation, disabled=disabled, key=f"{key}__confirm",
            )

        clicked = st.button(
            form_button_label(definition.id, f"Starta {definition.label}"),
            disabled=disabled or not confirmed or bool(missing),
            key=f"{key}__start",
        )
    return params if clicked else None


def render_operation(definition, *, disabled: bool = False, heading: str = "") -> None:
    """Rita operationens kort och starta jobbet när användaren klickar."""
    import streamlit as st

    from operations.job_service import start_job

    params = render_operation_form(definition, disabled=disabled, heading=heading)
    if params is None:
        return
    try:
        start_job(definition.id, params)
    except Exception as exc:  # noqa: BLE001 — felet visas vid kortet
        st.error(f"Kunde inte starta: {exc}")
        return
    st.session_state["job_started_label"] = operation_label(definition.id)
    st.rerun(scope="app")


def render_job_panel() -> bool:
    """Pågående jobb eller senaste utfall, överst på Flöden och Admin.

    Returnerar True medan ett jobb körs, eftersom bara ett får köras åt gången.
    """
    import streamlit as st

    import db
    from operations.job_service import cancel_job, reconcile_active_job

    # Startbekräftelsen sparas till körningen efter st.rerun — annars hinner den
    # aldrig synas.
    started_label = st.session_state.pop("job_started_label", None)
    if started_label:
        st.toast(f"{started_label} startat")

    active = reconcile_active_job()
    if active is None:
        # Senaste avslutade jobbets utfall står kvar tills det döljs.
        conn = db.connect()
        db.init_schema(conn)
        latest_jobs = [dict(job) for job in db.list_admin_jobs(conn, limit=1)]
        conn.close()
        dismissed = st.session_state.setdefault("dismissed_job_results", set())
        finished = latest_finished_job(latest_jobs, dismissed=dismissed)
        if finished is None or is_old_success(finished):
            st.caption("Inget jobb körs.")
        elif render_job_result(finished):
            dismissed.add(str(finished["id"]))
            st.rerun()
        return False

    @st.fragment(run_every=2.0)
    def active_job_fragment() -> None:
        job = reconcile_active_job()
        if job is None:
            # Jobbet är klart: rita om hela sidan så resultatrutan visas.
            st.rerun(scope="app")
        render_active_job(job)
        if st.button("Avbryt", key="active_job_cancel"):
            cancel_job()
            st.rerun(scope="app")

    active_job_fragment()
    return active["status"] not in TERMINAL_JOB_STATUSES


def render_neo4j_section(*, disabled: bool = False) -> None:
    """Rendera Neo4j-sektionen: en knapp per åtgärd i ett gemensamt kort."""
    import streamlit as st

    from operations.job_service import start_job

    with st.container(border=True):
        st.subheader(NEO4J_HEADING)
        st.caption(NEO4J_HELP.text)
        meanings = dict(NEO4J_HELP.options)
        columns = st.columns(len(NEO4J_BUTTONS))
        for column, (operation_id, label) in zip(columns, NEO4J_BUTTONS, strict=True):
            clicked = column.button(
                label, disabled=disabled, key=f"{operation_id}__start",
                use_container_width=True, help=meanings[label],
            )
            if not clicked:
                continue
            try:
                start_job(operation_id, {})
            except (ValueError, RuntimeError, OSError, OperationFailed) as exc:
                st.error(f"Kunde inte starta: {exc}")
            else:
                # Visas som toast av jobbpanelen efter omritningen.
                st.session_state["job_started_label"] = operation_label(operation_id)
                st.rerun(scope="app")


def _read_job_log(job: Mapping[str, object]) -> str:
    from operations.job_service import read_log_tail

    log_path = job.get("log_path")
    return read_log_tail(Path(str(log_path)), lines=LOG_SCAN_LINES) if log_path else ""


def job_failure_text(job: Mapping[str, object]) -> str:
    """Felorsaken för Jobbhistoriken: loggens felrader, annars jobbets ``error``.

    Exitkoden ensam (``ocr-pages misslyckades (exitkod 1)``) säger inte varför.
    """
    return "; ".join(job_failure_reasons(_read_job_log(job))) or str(job.get("error") or "")


def render_active_job(job: Mapping[str, object]) -> None:
    """Rendera panelen för det aktiva jobbet.

    Utöver förloppet visas starttid, hur länge jobbet kört och de senaste
    loggraderna (utan debug), så att man ser att något händer även när
    operationen inte rapporterar något förlopp.
    """
    import streamlit as st

    from db import now

    status = format_job_status(str(job.get("status", "")))
    st.subheader(f"{operation_label(str(job.get('operation', '')))} — {status}")
    started = job.get("started_at") or job.get("created_at")
    meta = [f"`{str(job.get('id', ''))[:8]}`"]
    if _local_clock(started):
        meta.append(f"startad {_local_clock(started)}")
    elapsed = format_duration(started, now())
    if elapsed:
        meta.append(f"har kört {elapsed}")
    st.caption(" · ".join(meta))

    fraction = progress_fraction(job)
    if fraction is not None:
        st.progress(min(1.0, max(0.0, fraction)), text=str(job.get("message") or ""))
    elif job.get("current_step"):
        st.write(f"Steg: {job['current_step']}")

    if job.get("message"):
        st.caption(str(job["message"]))

    lines = recent_log_lines(_read_job_log(job), limit=ACTIVE_JOB_LOG_LINES)
    if lines:
        st.code("\n".join(lines), language=None)
    else:
        st.caption("Inga loggrader ännu.")


def render_job_result(job: Mapping[str, object]) -> bool:
    """Visa utfallet för ett avslutat jobb; True om användaren dolde det.

    Vid fel visas loggens ``[error]``-rader, eftersom jobbets ``error`` bara
    säger exitkoden (``ocr-pages misslyckades (exitkod 1)``) och inte varför.
    """
    import streamlit as st

    kind, headline = job_result_headline(job)
    lines = [f"**{headline}**"]
    if job.get("message"):
        lines.append(str(job["message"]))
    log_text = _read_job_log(job)
    if kind == "success":
        # Vad jobbet kom fram till står ofta bara i loggens sista rader.
        lines.extend(f"- {line}" for line in recent_log_lines(log_text, limit=JOB_RESULT_LOG_LINES))
    else:
        reasons = job_failure_reasons(log_text)
        if reasons:
            lines.extend(f"- {reason}" for reason in reasons)
        elif job.get("error"):
            lines.append(str(job["error"]))
        lines.append("Hela loggen finns under Admin → Logg.")
    # Markdown: $ i loggrader blir annars LaTeX hos Streamlit.
    body = "\n\n".join(line.replace("$", "\\$") for line in lines)
    getattr(st, kind)(body)
    # Under rutan: en smal kolumn bredvid trycker ihop knappen i ett smalt fönster.
    return bool(st.button("Dölj", key="job_result_dismiss", type="tertiary"))


def render_log_tab(jobs: Sequence[Mapping[str, object]]) -> None:
    """Visa systemets loggar i ett enda fönster.

    Källväljaren listar systemloggen (felloggen, som alla steg skriver till) och
    de senaste jobben. Förvalet är det jobb som körs — annars systemloggen.
    Fönstret uppdateras automatiskt medan ett jobb körs.
    """
    import streamlit as st

    from operations.job_service import read_log_tail

    by_id = {str(job.get("id")): job for job in jobs}
    active = next((job for job in jobs if job.get("active_slot") is not None), None)
    options = [SYSTEM_LOG_OPTION, WEB_LOG_OPTION, *by_id]
    default = str(active["id"]) if active else SYSTEM_LOG_OPTION

    settings = load_settings()
    apply_debug_logging(settings)
    errors_path = error_log_path()
    web_path = web_log_path()

    def label(value: str) -> str:
        job = by_id.get(value)
        if job:
            return job_option_labels([job])[0]
        return "Webbsidorna" if value == WEB_LOG_OPTION else "Systemlogg (nu)"

    # Auto-uppdatering bara medan ett jobb körs; annars är loggen statisk.
    @st.fragment(run_every=2.0 if active else None)
    def _render_log() -> None:
        if st.session_state.get("log_source") not in options:
            st.session_state["log_source"] = default

        # Filtren staplas i en smal kolumn så att loggfönstret får resten av
        # bredden i stället för att fyra fält delar på hela sidan.
        filters, window = st.columns([1, 4], gap="medium")
        with filters:
            source = st.selectbox(
                "Källa", options, format_func=label, key="log_source",
            )
            level = st.selectbox(
                "Nivå", tuple(LOG_LEVEL_LABELS),
                format_func=lambda value: LOG_LEVEL_LABELS[value], key="log_level",
            )
            query = st.text_input(
                "Sök i loggen", key="log_query",
                placeholder="t.ex. SKIP eller ett filnamn",
            )
            debug_on = st.toggle(
                "Debugloggning", value=debug_value_enabled(settings.get(DEBUG_KEY)),
                key="log_debug",
                help="Loggar beslut och avvikelser på debug-nivå. Gäller jobb som "
                     "startas efter växlingen och webbsidorna direkt.",
            )

        job = by_id.get(source)
        if job and job.get("log_path"):
            log_path = Path(str(job["log_path"]))
        else:
            log_path = web_path if source == WEB_LOG_OPTION else errors_path
        with window:
            if source == WEB_LOG_OPTION:
                st.caption(
                    "Webbsidorna — Utredning, Sidgranskning och citatlänkar; "
                    f"debugrader bara med Debugloggning på ({web_path})"
                )
            elif job is None:
                st.caption(f"Systemlogg — fel och avvikelser från alla steg ({errors_path})")
            else:
                status = format_job_status(str(job.get("status", "")))
                st.caption(f"Jobb: {job.get('operation')} · {status} · {log_path.name}")

            text = read_log_tail(log_path, lines=LOG_SCAN_LINES)
            if not text.strip():
                st.caption("Loggen är tom ännu.")
            else:
                lines = filter_log_lines(text, level=level, query=query)[-LOG_SHOW_LINES:]
                if lines:
                    st.code("\n".join(lines))
                else:
                    st.caption("Inga rader matchar filtret.")

        if debug_on != debug_value_enabled(settings.get(DEBUG_KEY)):
            updated = {**settings, DEBUG_KEY: "1" if debug_on else ""}
            save_settings(updated)
            apply_debug_logging(updated)
            settings.update(updated)
            st.rerun()

    _render_log()
