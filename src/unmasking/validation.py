"""Prompt, JSON-tolkning och strikt validering av omaskningsförslag."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ontologi.citat import hitta_citat
from ontologi.extraction import PLATSHALLARE_RE
from ontologi.sidtext import page_text as _default_page_text
from redactions import MASK_TOKEN

PROMPT_VERSION = 2
KATEGORIER = ("namn", "adress", "telefon", "personnummer", "datum", "organisation", "annat")
SAKERHETER = ("hog", "medel", "lag")
MAX_VARDE_CHARS = 300
MAX_FORSLAG = 3
MIN_MOTIVERING_CHARS = 1

# Ett giltigt svar utan förslag. Lokala modeller utelämnar annars gärna den tomma listan.
EMPTY_EXAMPLE = '{"forslag":[],"inga_forslag_skal":"kort orsak"}'

SYSTEM_PROMPT = """\
Du försöker härleda vilket innehåll som döljs bakom en maskering ([MASKAD]) i
en svensk polis- eller utredningssida ur Palmemordsarkivet. Du lämnar bara
förslag till mänsklig granskning; du ändrar aldrig källtexten.

Regler:
- Varje förslag måste ha minst ett verifierbart belägg från verktygen.
  Använd egen minneskunskap, gissningar eller allmän kännedom som enda skäl
  är förbjudet. Hellre inget förslag och en kort orsak än en gissning.
- Använd search_archive och get_page för att söka i andra arkivdokument först.
  Om arkivet inte räcker, eller för att kontrollera en samtida företeelse, får
  du använda web_search när verktyget finns. Webbmaterial är inte arkivmaterial.
- Ett arkivbelägg ska anges med source (exakt filnamn från sökträffen), sida
  (1-baserat) och ett ordagrant citat som faktiskt står på den sidan.
  Maskeringens egen sida får inte användas som arkivbelägg.
- Ett webbelägg ska anges med url, titel och utdrag från en träff som
  web_search faktiskt returnerade. Kopior på wpu.nu räknas inte som
  självständigt belägg.
- Föreslå aldrig en platshållare ([MASKAD], NN, okänd, X eller liknande).
- Svara ENDAST med ett JSON-objekt enligt schemat nedan:
{"forslag":[{"varde":"föreslaget innehåll","kategori":"namn|adress|telefon|personnummer|datum|organisation|annat","sakerhet":"hog|medel|lag","motivering":"varför beläggen stödjer förslaget","belagg":[{"typ":"arkiv","source":"filnamn.txt","sida":1,"citat":"ordagrant utdrag"},{"typ":"webb","url":"https://...","titel":"...","utdrag":"..."}]}],"inga_forslag_skal":"kort orsak när inget förslag lämnas"}
- Listan "forslag" måste alltid finnas, även när den är tom. Så här ser ett
  svar utan förslag ut:
""" + EMPTY_EXAMPLE + "\n"


def _object(required: list[str], **properties: object) -> dict[str, object]:
    return {"type": "object", "properties": properties, "required": required}


_TEXT = {"type": "string"}
# Samma form som i systeminstruktionen, för servrar som kan tvinga fram den.
RESPONSE_SCHEMA = _object(
    ["forslag"],
    forslag={"type": "array", "items": _object(
        ["varde", "kategori", "sakerhet", "motivering", "belagg"],
        varde=_TEXT,
        kategori={"type": "string", "enum": list(KATEGORIER)},
        sakerhet={"type": "string", "enum": list(SAKERHETER)},
        motivering=_TEXT,
        belagg={"type": "array", "items": _object(
            ["typ"],
            typ={"type": "string", "enum": ["arkiv", "webb"]},
            source=_TEXT, sida={"type": "integer"}, citat=_TEXT,
            url=_TEXT, titel=_TEXT, utdrag=_TEXT,
        )},
    )},
    inga_forslag_skal=_TEXT,
)


class UnmaskFormatError(ValueError):
    """Modellens svar gick inte att tolka som det förväntade JSON-schemat."""


def _int_value(value: object) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value)
    raise TypeError("väntade ett heltal")


def build_user_prompt(
    target: Mapping[str, object],
    page_text: str,
    meta: Mapping[str, object] | None = None,
) -> str:
    """Användarprompt med målmarkering, sammanhang, metadata och hela sidtexten."""
    mask_index = _int_value(target.get("mask_index") or 0)
    matches = list(re.finditer(re.escape(MASK_TOKEN), page_text))
    marked = page_text
    if 0 <= mask_index < len(matches):
        match = matches[mask_index]
        marked = (
            page_text[:match.start()]
            + f"[[MÅL {mask_index}: {MASK_TOKEN}]]"
            + page_text[match.end():]
        )
    meta_text = json.dumps(dict(meta or {}), ensure_ascii=False, sort_keys=True)
    return (
        "Undersök följande maskering och försök härleda vad som döljs bakom den.\n\n"
        f"Dokument: {target.get('pdf_stem')} — {target.get('page_num')} — "
        f"maskering {mask_index}.\n"
        f"Sammanhang före: {target.get('context_before') or ''}\n"
        f"Sammanhang efter: {target.get('context_after') or ''}\n"
        f"Dokumentmetadata: {meta_text}\n\n"
        "Sidtexten (markören [[MÅL n: [MASKAD]]] visar målet och är bara en markering, "
        "inte text som ska citeras eller föreslås):\n"
        f"{marked}\n\n"
        "Svara bara med JSON enligt systeminstruktionen."
    )


def parse_response(raw: str) -> dict[str, Any]:
    """Tolka modellens svar till ett JSON-objekt med ``forslag`` som lista.

    Ett svar med bara en orsak i ``inga_forslag_skal`` betyder att inget förslag lämnas.
    """
    text = raw if isinstance(raw, str) else ""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise UnmaskFormatError("svaret innehåller inget JSON-objekt")
    try:
        data = json.loads(text[start:end + 1])
    except (json.JSONDecodeError, TypeError, RecursionError) as exc:
        raise UnmaskFormatError(f"ogiltig JSON i svaret: {exc}") from exc
    if isinstance(data, dict) and "forslag" not in data:
        skal = data.get("inga_forslag_skal")
        if isinstance(skal, str) and skal.strip():
            return {"forslag": [], **data}
    if not isinstance(data, dict) or not isinstance(data.get("forslag"), list):
        raise UnmaskFormatError("svaret saknar listan forslag")
    return data


def format_error(raw: str) -> str | None:
    """Vad som är fel med svarets format, eller ``None`` när det går att tolka."""
    try:
        parse_response(raw)
    except UnmaskFormatError as exc:
        return str(exc)
    return None


def build_format_prompt(reason: str) -> str:
    """Uppföljningen när svaret inte följde schemat."""
    return (
        f"Ditt svar gick inte att använda: {reason}. Svara igen med ENDAST ett JSON-objekt "
        "enligt schemat i systeminstruktionen och det underlag du redan har, utan fler "
        'verktygsanrop. Nyckeln "forslag" måste finnas och vara en lista. Har du inget '
        f"förslag svarar du {EMPTY_EXAMPLE}."
    )


def _excluded_web_domain(url: str) -> bool:
    rag_dir = str(Path(__file__).resolve().parents[1] / "rag")
    if rag_dir not in sys.path:
        sys.path.insert(0, rag_dir)
    import mcp_server  # noqa: PLC0415

    return bool(mcp_server.excluded_domain(url))


def _valid_varde(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    varde = value.strip()
    if not varde or len(varde) > MAX_VARDE_CHARS:
        return None
    if MASK_TOKEN.casefold() in varde.casefold() or PLATSHALLARE_RE.match(varde):
        return None
    return varde


def _valid_archive_evidence(
    evidence: Mapping[str, object],
    *,
    target: Mapping[str, object],
    text_dir: Path | None,
    page_lookup: Callable[[str, int, Path | None], str | None],
) -> dict[str, Any] | None:
    source_raw = evidence.get("source")
    citat_raw = evidence.get("citat")
    sida_raw = evidence.get("sida")
    if not isinstance(source_raw, str) or not isinstance(citat_raw, str):
        return None
    if isinstance(sida_raw, bool) or not isinstance(sida_raw, (int, str)):
        return None
    try:
        sida = int(sida_raw)
    except (TypeError, ValueError):
        return None
    if sida < 1:
        return None
    source = source_raw.strip()
    citat = citat_raw.strip()
    if not source or not citat:
        return None
    stem = source[:-4] if source.endswith(".txt") else source
    if not stem or any(part in stem for part in ("/", "\\", "..")):
        return None
    if stem == str(target.get("pdf_stem")) and sida == _int_value(
        target.get("page_num") or 0
    ):
        return None
    page = page_lookup(stem, sida, text_dir)
    if not page or hitta_citat(page, citat) is None:
        return None
    return {"typ": "arkiv", "source": source, "page": sida, "citat": citat}


def _valid_web_evidence(
    evidence: Mapping[str, object], *, web_urls: set[str]
) -> dict[str, Any] | None:
    url_raw = evidence.get("url")
    if not isinstance(url_raw, str):
        return None
    url = url_raw.strip()
    if not url or url not in web_urls:
        return None
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    if _excluded_web_domain(url):
        return None
    titel = evidence.get("titel")
    utdrag = evidence.get("utdrag")
    return {
        "typ": "webb",
        "url": url,
        "titel": titel.strip() if isinstance(titel, str) else "",
        "utdrag": utdrag.strip() if isinstance(utdrag, str) else "",
    }


def validate_response(
    data: Mapping[str, object],
    *,
    target: Mapping[str, object],
    text_dir: Path | None,
    web_urls: set[str],
    page_lookup: Callable[[str, int, Path | None], str | None] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Validera förslag och belägg; returnerar ``(giltiga förslag, orsak)``."""
    forslag_raw = data.get("forslag") if isinstance(data, Mapping) else None
    if not isinstance(forslag_raw, list):
        raise UnmaskFormatError("svaret saknar listan forslag")
    lookup = page_lookup or _default_page_text
    accepted: list[dict[str, Any]] = []
    seen: dict[str, dict[str, Any]] = {}
    for item in forslag_raw:
        if not isinstance(item, Mapping):
            continue
        varde = _valid_varde(item.get("varde"))
        kategori = item.get("kategori")
        sakerhet = item.get("sakerhet")
        motivering = item.get("motivering")
        if (
            varde is None
            or kategori not in KATEGORIER
            or sakerhet not in SAKERHETER
            or not isinstance(motivering, str)
            or len(motivering.strip()) < MIN_MOTIVERING_CHARS
        ):
            continue
        belagg_raw = item.get("belagg")
        if not isinstance(belagg_raw, list):
            continue
        evidence: list[dict[str, Any]] = []
        for raw_evidence in belagg_raw:
            if not isinstance(raw_evidence, Mapping):
                continue
            typ = raw_evidence.get("typ")
            if typ == "arkiv":
                valid = _valid_archive_evidence(
                    raw_evidence, target=target, text_dir=text_dir, page_lookup=lookup
                )
            elif typ == "webb":
                valid = _valid_web_evidence(raw_evidence, web_urls=web_urls)
            else:
                valid = None
            if valid is not None and valid not in evidence:
                evidence.append(valid)
        if not evidence:
            continue
        key = " ".join(varde.split()).casefold()
        if key in seen:
            existing = seen[key]
            for ev in evidence:
                if ev not in existing["evidence"]:
                    existing["evidence"].append(ev)
            continue
        if len(accepted) >= MAX_FORSLAG:
            continue
        suggestion = {
            "varde": varde,
            "kategori": str(kategori),
            "sakerhet": str(sakerhet),
            "motivering": motivering.strip(),
            "evidence": evidence,
        }
        accepted.append(suggestion)
        seen[key] = suggestion

    if accepted:
        return accepted, ""
    reason = data.get("inga_forslag_skal") if isinstance(data, Mapping) else None
    if isinstance(reason, str) and reason.strip():
        return [], reason.strip()
    return [], "inga giltiga förslag efter validering"