"""Hitta ett citat i en OCR-sida trots avstavning, skräptecken och enstaka felläsningar.

Modellen skriver av sidan ordagrant men "läser" som en människa: den fogar ihop
avstavade ord (``upp- fattade`` → ``uppfattade``), hoppar över OCR-skräp
(``®&``, ``lj``, ett ensamt ``e``), skriver ``upp,`` där OCR gav ``upp ,`` och
rättar ibland en uppenbar felläsning (``husvdggen`` → ``husväggen``). En ren
strängjämförelse avvisade därför de flesta riktiga citat.

``hitta_citat`` jämför i stället en *kanonisk* form av sidan och citatet — samma
normalisering på båda sidor — och tillåter därefter högst några enstaka
bokstavsbyten. Resultatet är positionen i den råa sidtexten, så att anroparen
sparar sidans egen text och citatet därmed alltid står ordagrant på sidan.

Det som avsiktligt *inte* matchar: stycken som klippts ihop med "...", ett
utelämnat riktigt ord (t.ex. en negation) och ändrade siffror (klockslag, antal).
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

_SKILJETECKEN = re.compile(r"^[,.;:!?]+$")
_VOKALER = set("aeiouyåäöéü")
# Högst så här många bokstavsbyten per påbörjat hundratal tecken i citatet.
_BYTEN_PER_100 = 1


def _ar_skrap(token: str) -> bool:
    """OCR-skräp som modellen rimligen hoppar över: inga bokstäver eller siffror,
    ett ensamt tecken (``e``) eller ett kort ord utan vokaler (``lj``).

    Ensamma siffror räknas aldrig som skräp — de kan vara ett antal eller en tid.
    Rena skiljetecken hanteras för sig (de fästs vid föregående ord).
    """
    if _SKILJETECKEN.match(token):
        return False
    alnum = [c for c in token if c.isalnum()]
    if not alnum:
        return True
    if len(token) == 1:
        return not token.isdigit()
    return len(token) <= 3 and token.isalpha() and not (set(token) & _VOKALER)


def _kanonisk(text: str) -> tuple[str, list[int]]:
    """Kanonisk form och, per tecken, index i ``text``.

    Gemener; ett blanksteg mellan ord; skräptoken borttagna; skiljetecken utan
    blanksteg före; avstavning (bokstav-``-`` + radbrytning/blanksteg + bokstav)
    hopfogad. Blankstegets index är nästa ords start.
    """
    tecken: list[str] = []
    index: list[int] = []
    for m in re.finditer(r"\S+", text):
        token = m.group()
        if _ar_skrap(token.lower()):
            continue
        if tecken:
            avstavat = (tecken[-1] == "-" and len(tecken) >= 2 and tecken[-2].isalpha()
                        and token[0].isalpha())
            if avstavat:
                tecken.pop()
                index.pop()
            elif not _SKILJETECKEN.match(token):
                tecken.append(" ")
                index.append(m.start())
        for i, c in enumerate(token):
            for lag in c.lower():
                tecken.append(lag)
                index.append(m.start() + i)
    return "".join(tecken), index


def _span(index: list[int], pos: int, langd: int) -> tuple[int, int]:
    return index[pos], index[pos + langd - 1] + 1


def hitta_citat(page: str, citat: str) -> tuple[int, int] | None:
    """Start och slut i den råa ``page`` för ``citat``, eller ``None``."""
    sokt, _ = _kanonisk(citat)
    if not sokt:
        return None
    sida, index = _kanonisk(page)
    pos = sida.find(sokt)
    if pos >= 0:
        return _span(index, pos, len(sokt))

    # Enstaka felläsningar: samma längd, bara bokstäver bytta, och aldrig en siffra
    # eller ett blanksteg i citatet — klockslag och ordgränser ska stå som på sidan.
    if not sida:
        return None
    a, b, storlek = SequenceMatcher(None, sida, sokt, autojunk=False).find_longest_match(
        0, len(sida), 0, len(sokt))
    start = a - b
    if storlek == 0 or start < 0 or start + len(sokt) > len(sida):
        return None
    fonster = sida[start:start + len(sokt)]
    byten = [(s, c) for s, c in zip(fonster, sokt, strict=True) if s != c]
    tak = _BYTEN_PER_100 * (1 + len(sokt) // 100)
    if not byten or len(byten) > tak:
        return None
    if any(not c.isalpha() or s == " " for s, c in byten):
        return None
    return _span(index, start, len(sokt))
