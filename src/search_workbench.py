"""Söksidans träffar: stavningsvarianter, gruppering per dokument och utdrag."""

from __future__ import annotations

import html
import re
from collections.abc import Iterable, Mapping

from page_quality import TRANSLATION_MARK_RE


def _matched_misspellings(hit: dict, query: str) -> list[str]:
    """Troliga felstavningar i avsnittet vars förslag är något av frågans ord."""
    pattern = _query_words(query)
    return [wrong for wrong, suggestion in (hit.get("misspelled") or {}).items()
            if pattern is not None and pattern.match(suggestion)]


def _query_words(query: str, extra: Iterable[str] = ()) -> re.Pattern[str] | None:
    """Mönster för frågans ord, även som ordbörjan. Korta ord ("på") markeras inte."""
    words = {w for w in re.findall(r"[\w-]+", query) if len(w) > 2} | set(extra)
    if not words:
        return None
    longest_first = sorted(words, key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(map(re.escape, longest_first)) + ")", re.IGNORECASE)


def marked_excerpt(hit: dict, query: str, max_chars: int = 420) -> str:
    """Utdrag kring frågans första ord som escapad HTML, med orden i ``<mark>``."""
    text = re.sub(r"\s+", " ", str(hit.get("text") or "")).strip()
    # Märkningen av en maskinöversättning ska synas även när utdraget börjar längre in.
    mark = TRANSLATION_MARK_RE.match(text)
    text = text[mark.end():] if mark else text
    pattern = _query_words(query, _matched_misspellings(hit, query))
    first = pattern.search(text) if pattern else None
    start = 0
    if first and first.end() > max_chars:
        start = text.rfind(" ", 0, max(0, first.start() - max_chars // 3)) + 1
    end = start + max_chars
    piece = text[start:end]
    parts = [html.escape(mark.group(), quote=False)] if mark else []
    if start:
        parts.append("…")
    last = 0
    for match in pattern.finditer(piece) if pattern else ():
        parts += [html.escape(piece[last:match.start()], quote=False),
                  f"<mark>{html.escape(match.group(), quote=False)}</mark>"]
        last = match.end()
    parts.append(html.escape(piece[last:], quote=False))
    if end < len(text):
        parts.append("…")
    return "".join(parts)


def _fold(text: str) -> str:
    """Gemener med dubblerade bokstäver hopslagna: Jeppsson och Jeppson blir lika.
    Siffror rörs inte, så dokumentnummer förblir exakta."""
    return re.sub(r"([^\W\d_])\1+", r"\1", text.casefold())


def spelling_variants(query: str, labels: Iterable[str]) -> list[str]:
    """Andra stavningar av frågans ord som förekommer i arkivets egna titlar."""
    words = {w.casefold() for w in re.findall(r"[^\W\d_]{4,}", query)}
    folded = {_fold(w) for w in words}
    archive = {w.casefold() for label in labels for w in re.findall(r"[^\W\d_]{4,}", label)}
    return sorted(w for w in archive - words if _fold(w) in folded)


def title_matches(query: str, labels: Mapping[str, str]) -> list[str]:
    """Dokument vars titel innehåller alla frågans ord, oavsett dubbelteckning."""
    words = _fold(query).split()
    return [stem for stem, label in labels.items()
            if all(word in _fold(f"{label} {stem}") for word in words)]


def group_by_document(hits: list[dict], titles: list[str]) -> list[dict]:
    """En post per dokument av text- och titelträffar, bäst först.

    Varje sida tas med en gång, med sitt bästa avsnitt.
    Listorna vägs ihop på plats (RRF), så dokument med träff i båda hamnar överst.
    Titlar som redan visas som kopia av en textträff tas inte med."""
    docs: dict[str, dict] = {}
    scores: dict[str, float] = {}
    copies: set[str] = set()
    for hit in hits:
        stem = str(hit["source"]).removesuffix(".txt")
        if stem not in docs:
            scores[stem] = 1 / (60 + len(docs))
            docs[stem] = {"stem": stem, "in_title": False, "hits": []}
        if all(hit["page"] != shown["page"] for shown in docs[stem]["hits"]):
            docs[stem]["hits"].append(hit)
        copies |= {str(c["source"]).removesuffix(".txt") for c in hit.get("also_in") or []}
    for rank, stem in enumerate(titles):
        if stem not in docs:
            if stem in copies:
                continue
            docs[stem] = {"stem": stem, "in_title": False, "hits": []}
        docs[stem]["in_title"] = True
        scores[stem] = scores.get(stem, 0.0) + 1 / (60 + rank)
    return sorted(docs.values(), key=lambda doc: -scores[doc["stem"]])


def match_reason(doc: dict, query: str) -> str:
    """Varför dokumentet finns i träfflistan, i ord."""
    pattern = _query_words(query)
    in_text = pattern is not None and any(
        pattern.search(str(hit.get("text") or "")) for hit in doc["hits"])
    if doc["in_title"]:
        return "Träff i titel och text" if in_text else "Träff i titeln"
    if in_text:
        return "Träff i texten"
    wrong = dict.fromkeys(w for hit in doc["hits"] for w in _matched_misspellings(hit, query))
    if wrong:
        return f"Träff på trolig felstavning: {', '.join(wrong)}"
    return "Liknande innehåll, sökordet finns inte i avsnittet"
