"""Citatuppslag: matcha [Nr X, sida Y]-citat mot PDF:er och rendera länkar.

Ren logik utan Streamlit-beroenden — Utredning.py wrappar funktionerna med
st.cache_resource och tillhandahåller den cachade nr→PDF-mappingen.
"""

from __future__ import annotations

import base64
import html
import json
import re
from pathlib import Path
from urllib.parse import quote, urlencode

import web_log

log = web_log.get_logger("citations")

# Nr kan vara digitalt med valfritt antal led av "." eller "," (t.ex. 281,10
# eller 1322.7), men WPU-referenser skrivs ibland som dokumentprefix utan
# "Nr" (t.ex. Pol-1996-12-19). Valfria hakparenteser runt en träff
# konsumeras av regexen så Markdown-parsern inte manglar [<a>...</a>].
# Modellen avkortar ibland långa WPU-id med "…" eller "..." ("Pol-1986-03-02_
# E15-01…"); avkortningen fångas i ``trunc``/``rtrunc`` och id:t före den löses
# som prefix. Tillbakasyftningar ("[samma dokument, sida 2]", "[samma sida]")
# fångas i ``back`` och ärver föregående entydigt lösta hänvisning.
_TRUNC = r"(?:…|\.\.\.)"
CITE_RE = re.compile(
    # [Nr X, sida Y] — flera sidnummer i samma citat ("sida 103, 112")
    # hör också till träffen så inget sidnummer lämnas utanför länken.
    r"\[?(?:Nr\s+)?(?P<nr>[\w\-]+(?:[.,_][\w\-]+)*)(?P<trunc>" + _TRUNC + r")?"
    r",\s*sida\s*(?P<page>\d+(?:\s*,\s*\d+)*)\]?"
    # [Nr X] och [Nr X, "titel"] — referens till hela filen, utan sida.
    # Kräver hakparentes så löst tal i prosan inte blir en länk.
    r"|\[Nr\s+(?P<ref>[\w\-]+(?:[.,_][\w\-]+)*)(?P<rtrunc>" + _TRUNC + r")?"
    r"(?:,[^\[\]]*)?\]"
    # [samma dokument, sida Y], [samma källa], [samma sida]
    r"|\[(?i:samma)\s+(?P<back>dokument|källa|sida)"
    r"(?:,\s*sida\s*(?P<bpage>\d+(?:\s*,\s*\d+)*))?\]"
)

# Sökträffarnas source-rad i search_archive (format_context(include_source=True)).
_SOURCE_LINE_RE = re.compile(r"^source: (\".*\")\s*$", re.MULTILINE)


def _cite_nr(m: re.Match) -> str:
    """Citerat Nr (sida-lösa träffar hamnar i gruppen ``ref``)."""
    return str(m.group("nr") or m.group("ref"))


def _cite_truncated(m: re.Match) -> bool:
    """Sant när modellen avkortat dokument-id:t med "…" eller "..."."""
    return bool(m.group("trunc") or m.group("rtrunc"))


def _cite_page(m: re.Match) -> int | None:
    """Första sidnumret i citatet, eller None för en sida-lös referens.

    Citat kan lista flera sidor ("sida 103, 112"); länken öppnar den första."""
    raw = m.group("page") or m.group("bpage")
    return int(raw.split(",")[0]) if raw else None


def format_source_line(source: str) -> str:
    """Bygg den gemensamma källraden som get_page och citatlänkaren läser."""
    return "source: " + json.dumps(source, ensure_ascii=False)


def sources_from_tool_output(text: str) -> set[str]:
    """Källfilnamnen (``source``-raderna) i ett search_archive-svar.

    Utredningsläget har inga hämtade träffar i sidans process; källorna i
    verktygssvaren används i stället för att särskilja avkortade id."""
    sources: set[str] = set()
    for raw in _SOURCE_LINE_RE.findall(text):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(value, str) and value:
            sources.add(value)
    return sources


def resolve_truncated(
    prefix: str, mapping: dict[str, Path], known_sources: set[str] | None = None
) -> Path | None:
    """Lös ett avkortat id ("Pol-…-E15-A…") till en PDF, eller None.

    Avkortningen kan ske mitt i ett ord, så alla stammar som börjar med
    prefixet är kandidater. Bara ett entydigt prefix (efter avsmalning mot
    hämtade källor) ger en PDF — ett tvetydigt får aldrig gissas fram."""
    seen: dict[str, Path] = {}
    for key, path in mapping.items():
        if key.startswith(prefix):
            seen.setdefault(str(path), path)
    cands = sorted(seen.values(), key=lambda p: p.stem)
    if known_sources and len(cands) > 1:
        narrowed = [p for p in cands if f"{p.stem}.txt" in known_sources]
        if narrowed:
            cands = narrowed
    if len(cands) == 1:
        return cands[0]
    if cands:
        log.debug(
            "avkortat id %r är tvetydigt (%d kandidater, t.ex. %s) — lämnas som text",
            prefix, len(cands), ", ".join(p.stem for p in cands[:3]),
        )
    else:
        log.debug("avkortat id %r matchar ingen PDF — lämnas som text", prefix)
    return None


# generated/ocr/ skriver över downloaded/-katalogerna → föredras (har OCR-textlager)
PDF_DIRS = ("downloaded/files", "downloaded/wpu_files", "generated/ocr")

_LINK_STYLE = (
    "display:inline-block;padding:1px 6px;margin:0 2px;"
    "border:1px solid rgba(128,128,128,0.4);border-radius:6px;"
    "font-size:0.82em;background:rgba(128,128,128,0.12);"
    "color:inherit;text-decoration:none;"
    "font-family:ui-monospace,SFMono-Regular,monospace;"
)


def build_nr_to_pdf(root: Path) -> dict[str, Path]:
    """Bygg nr → PDF-sökväg från filsystemet (ocr/ föredras framför files/)."""
    mapping: dict[str, Path] = {}
    for d in PDF_DIRS:
        folder = root / d
        if not folder.is_dir():
            continue
        for pdf in folder.glob("*.pdf"):
            nr = pdf.stem.split(" — ")[0].strip()
            if nr:
                mapping[nr] = pdf
                # WPU-filer kan ha "_-_"-separerade suffix (t.ex. "_-_total_version_nr_0").
                # Registrera prefixet som alternativ nyckel för att matcha äldre index-poster.
                if "_-_" in nr:
                    prefix = nr.split("_-_")[0]
                    if prefix and prefix not in mapping:
                        mapping[prefix] = pdf
    return mapping


def resolve_nr_all(nr: str, mapping: dict[str, Path]) -> list[Path]:
    """Returnera alla PDF-kandidater för ett citerat Nr.

    Modellen förkortar ibland långa WPU-nr genom att klippa bort det
    titel-liknande suffixet (t.ex. citerar "Pol-...-04-C" fast stammen är
    "Pol-...-04-C_Förhör-Jan-Stocklassa"). Vid avsaknad av exakt träff faller
    vi tillbaka på prefix-matchning. Två olika dokument kan dela samma
    dokument-ID-prefix (t.ex. "...EA9982-00-B" finns i två filer) — då
    returneras båda och callern får särskilja eller länka till var och en.
    """
    if nr in mapping:
        return [mapping[nr]]
    # Dedup på sökväg men behåll stabil ordning för deterministisk rendering.
    seen: dict[str, Path] = {}
    for key, path in mapping.items():
        # WPU-stammar med ett Pol-dokument-ID kan ha titeln direkt efter ID:t
        # ("...HRdomenChrister..."), utan avskiljare. För sådana referenser
        # är ett Pol-prefix med understreck tillräckligt specifikt. Vanliga
        # nummer behåller spärren mot att "28" felmatchar "281".
        joined_wpu_title = nr.startswith("Pol-") and "_" in nr
        if key.startswith(nr) and (
            joined_wpu_title or not key[len(nr):len(nr) + 1].isalnum()
        ):
            seen.setdefault(str(path), path)
    return sorted(seen.values(), key=lambda p: p.stem)


def _citation_pdfs(match: re.Match, mapping: dict[str, Path],
                   known_sources: set[str] | None) -> list[Path]:
    """Lös källorna likadant för PDF-länken och grafens dokument."""
    nr = _cite_nr(match)
    if _cite_truncated(match):
        pdf = resolve_truncated(nr, mapping, known_sources)
        return [pdf] if pdf else []
    candidates = resolve_nr_all(nr, mapping)
    if known_sources and len(candidates) > 1:
        narrowed = [pdf for pdf in candidates if f"{pdf.stem}.txt" in known_sources]
        if narrowed:
            return narrowed
    return candidates


def extract_cited_pages(
    answer: str, mapping: dict[str, Path], known_sources: set[str] | None = None,
) -> set[tuple[str, int]]:
    """Behåll alla sidangivelser som kan knytas till exakt ett dokument."""
    pages: set[tuple[str, int]] = set()
    previous: Path | None = None
    for match in CITE_RE.finditer(answer):
        if not match.group("back"):
            pdfs = _citation_pdfs(match, mapping, known_sources)
            previous = pdfs[0] if len(pdfs) == 1 else None
        numbers = match.group("page") or match.group("bpage")
        if previous is None or not numbers:
            continue
        for number in numbers.split(","):
            value = number.strip()
            if len(value) <= 9 and (page := int(value)) > 0:
                pages.add((previous.stem, page))
    return pages


def extract_cited_sources(answer: str, mapping: dict[str, Path],
                          known_sources: set[str] | None = None) -> list[dict]:
    """Bygg källlistan ur svarets unika Nr-citat."""
    seen: dict[str, dict] = {}
    for m in CITE_RE.finditer(answer):
        if m.group("back"):
            continue  # tillbakasyftning — dokumentet finns redan i listan
        nr = _cite_nr(m)
        page = _cite_page(m)
        for pdf in _citation_pdfs(m, mapping, known_sources):
            stem = pdf.stem
            if stem in seen:
                continue
            parts = [p.strip() for p in stem.split(" — ")]
            seen[stem] = {
                "source": stem + ".txt",
                "page": page,
                "nr": nr,
                "titel": parts[1] if len(parts) > 1 else stem,
            }
    return list(seen.values())


# Citatet i adressen kortas vid ett ordslut; markeringen gäller då citatets början.
CITE_MAX_CHARS = 400


def encode_cite(cite: str) -> str:
    """``cite``-parametern: citatet (kortat) som base64 utan utfyllnad."""
    text = " ".join(cite.split())
    if len(text) > CITE_MAX_CHARS:
        text = text[:CITE_MAX_CHARS].rsplit(" ", 1)[0]
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def pdf_anchor(
    pdf: Path, label: str, title: str = "Öppna PDF", page: int | None = None,
    cite: str | None = None,
) -> str:
    """HTML-länk till PDF-handlern som öppnar PDF:en i ny webbläsarflik.

    Handlern körs på sidan som renderar citatet och laddas i den gömda
    ``pdf_opener``-iframen. ``label`` ska redan vara HTML-säker. Med ``cite``
    (och sida) öppnar handlern en kopia där citatet är markerat.
    """
    token = base64.urlsafe_b64encode(str(pdf).encode()).decode().rstrip("=")
    page_param = f"&page={page}" if page and page > 0 else ""
    if page_param and cite and cite.strip():
        page_param += f"&cite={encode_cite(cite)}"
    return (
        f'<a href="?pdf={token}{page_param}" target="pdf_opener" '
        f'style="{_LINK_STYLE}" title="{html.escape(title, quote=True)}">{label}</a>'
    )


READER_PATH = "/" + quote("Läs")
# En namngiven flik: läsvyn öppnas bredvid svaret och återanvänds av nästa citat.
READER_TARGET = "palme_las"


def reader_params(source: str, page: int | None = None) -> dict[str, str]:
    """Query-parametrar som öppnar ``source`` (stam eller textfil) i läsvyn."""
    return {"doc": source.removesuffix(".txt"), "page": str(int(page) if page else 1)}


def reader_anchor(
    pdf: Path, label: str, title: str = "Läs sidan", page: int | None = None,
) -> str:
    """HTML-länk som öppnar dokumentet i läsvyn, i en egen flik så att svaret
    ligger kvar. ``label`` ska redan vara HTML-säker."""
    href = html.escape(f"{READER_PATH}?{urlencode(reader_params(pdf.stem, page))}", quote=True)
    return (
        f'<a href="{href}" target="{READER_TARGET}" '
        f'style="{_LINK_STYLE}" title="{html.escape(title, quote=True)}">{label}</a>'
    )


def linkify_citations(
    text: str,
    mapping: dict[str, Path],
    known_sources: set[str] | None = None,
) -> str:
    """Förvandla "Nr X, sida Y" till små inline-knappar som öppnar sidan i läsvyn.
    Fungerar i både RAG- och MCP-läge — slår upp nr → PDF via ``mapping``.

    ``known_sources`` (källfilnamn som faktiskt hämtades för svaret, finns bara
    i RAG-läge) används för att särskilja när ett nr-prefix matchar flera filer.
    Återstår fler än en kandidat renderas en länk per fil så användaren kan välja.

    Ett avkortat id ("…") länkas bara när prefixet är entydigt, och
    "[samma dokument, sida Y]"/"[samma sida]" ärver närmast föregående
    hänvisning när den gav exakt en PDF — annars förblir de text.
    """
    # Senast entydigt lösta hänvisning (PDF, sida) för tillbakasyftningar.
    # Nollställs av en olöst eller tvetydig hänvisning, så "samma dokument"
    # aldrig hoppar över den och pekar på en äldre källa.
    prev: tuple[Path, int | None] | None = None

    def _anchor(pdf: Path, label: str, title: str, page: int | None) -> str:
        return reader_anchor(pdf, label, title, page=page)

    def repl(m: re.Match) -> str:
        nonlocal prev
        label = html.escape(m.group(0), quote=False)
        if m.group("back"):
            if prev is None:
                log.debug("tillbakasyftning %r utan entydig föregående källa — text", m.group(0))
                return label
            pdf, prev_page = prev
            page = _cite_page(m)
            if page is None and m.group("back") == "sida":
                page = prev_page
            prev = (pdf, page if page is not None else prev_page)
            return _anchor(pdf, label, "Läs sidan", page)
        nr = _cite_nr(m)
        page = _cite_page(m)
        cands = _citation_pdfs(m, mapping, known_sources)
        if not cands:
            prev = None
            return label
        if len(cands) == 1:
            prev = (cands[0], page)
            return _anchor(cands[0], label, "Läs sidan", page)
        prev = None
        # Genuint tvetydigt nr (flera dokument delar prefix): en länk per fil,
        # märkt med den särskiljande titeldelen ur stammen.
        links = []
        for pdf in cands:
            suffix = pdf.stem[len(nr):].lstrip("_- ") or pdf.stem
            links.append(
                _anchor(pdf, html.escape(suffix[:30], quote=False), pdf.stem, page)
            )
        return f"{label} ({' '.join(links)})"

    parts: list[str] = []
    last = 0
    for m in CITE_RE.finditer(text):
        parts.append(html.escape(text[last:m.start()], quote=False))
        parts.append(repl(m))
        last = m.end()
    parts.append(html.escape(text[last:], quote=False))
    return "".join(parts)
