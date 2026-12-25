"""Slå ihop nästan lika utdrag ur olika dokument i en träfflista.

Samma handling finns ofta både på palmemordsarkivet.se och wpu.nu, i var sin
skanning och ibland med olika maskering. Utan sammanslagning fyller kopiorna
topp-N och tränger ut andra belägg. Ingenting tas bort ur indexet: den bäst
rankade träffen visas och får kopiorna i ``also_in``, så att de går att öppna och
citera.
"""

from __future__ import annotations

import re

_WORD_RE = re.compile(r"\w+")
MASK = "[MASKAD]"

# Andel gemensamma ordpar (av den kortare texten) för att räknas som samma text.
MIN_OVERLAP = 0.6
# En text som är mycket kortare än den andra är ett utdrag, inte en kopia.
MIN_SIZE_RATIO = 0.5
# Under så här många ordpar säger andelen för lite: då krävs identiska ord.
MIN_PAIRS = 8


def _words(text: str) -> tuple[str, ...]:
    return tuple(_WORD_RE.findall(text.replace(MASK, " ").lower()))


def _pairs(words: tuple[str, ...]) -> set[tuple[str, str]]:
    return set(zip(words, words[1:], strict=False))


def _same_text(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    pa, pb = _pairs(a), _pairs(b)
    small, large = sorted((len(pa), len(pb)))
    if small < MIN_PAIRS or small < MIN_SIZE_RATIO * large:
        return False
    return len(pa & pb) >= MIN_OVERLAP * small


def collapse_duplicates(hits: list[dict], top_n: int) -> list[dict]:
    """De ``top_n`` bästa träffarna med olika text; kopiorna läggs i ``also_in``.

    ``hits`` ska vara hela den rangordnade listan, så att platser som frigörs
    fylls på och även lågt rankade kopior hänvisas. Bara utdrag ur olika dokument
    slås ihop. Varje post i ``also_in`` har ``source``, ``page``, ``nr``, ``titel``
    och ``other_masking`` (antalet maskeringar skiljer sig). Indata ändras inte.
    """
    kept: list[tuple[dict, tuple[str, ...]]] = []
    for hit in hits:
        words = _words(str(hit.get("text") or ""))
        original = next(
            (k for k, other in kept
             if k.get("source") != hit.get("source") and _same_text(words, other)), None)
        if original is None:
            if len(kept) < top_n:
                kept.append(({**hit, "also_in": []}, words))
            continue
        copies = original["also_in"]
        place = (hit.get("source"), hit.get("page"))
        if place not in {(c["source"], c["page"]) for c in copies}:
            copies.append({
                **{key: hit.get(key) for key in ("source", "page", "nr", "titel")},
                "other_masking": str(hit.get("text") or "").count(MASK)
                != str(original.get("text") or "").count(MASK),
            })
    return [hit for hit, _ in kept]


def hit_sources(hits: list[dict]) -> set[str]:
    """Källfilnamnen i träffarna, även kopiornas (för att lösa citat)."""
    return {str(place["source"]) for hit in hits
            for place in (hit, *(hit.get("also_in") or [])) if place.get("source")}


def also_in_label(hit: dict) -> str:
    """``[Nr B, sida 2], [Nr C, sida 5] (annan maskering)``, eller tom sträng."""
    return ", ".join(
        f"[Nr {copy['nr']}, sida {copy['page']}]"
        + (" (annan maskering)" if copy.get("other_masking") else "")
        for copy in hit.get("also_in") or [])
