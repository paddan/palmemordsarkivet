"""Statusvärden för mordnattens observationer och länkar — enda platsen för dem.

Livscykeln för en observation: ``ogranskad`` → (``maskinkontrollerad``) →
``godkänd``/``rättad``/``avvisad``, och ``inaktuell`` när en ny extraktion
ersatt den. ``maskinkontrollerad`` är ett maskinellt utlåtande, inte en
mänsklig granskning: den räknas som aktiv, men aldrig som granskad och den
tas bort av en ny extraktion precis som ``ogranskad``.

Andra moduler importerar konstanterna härifrån; Cypher får statuslistor som
``$parametrar`` i stället för inbakade strängar.
"""
from __future__ import annotations

import re

OGRANSKAD = "ogranskad"
MASKINKONTROLLERAD = "maskinkontrollerad"
GODKAND = "godkänd"
RATTAD = "rättad"
AVVISAD = "avvisad"
INAKTUELL = "inaktuell"

# Statusar som räknas med i vyer, tidslinje och analyser.
AKTIVA = frozenset({OGRANSKAD, MASKINKONTROLLERAD, GODKAND, RATTAD})
# Mänskliga beslut (det som säkerhetskopian och stickprovet räknar).
MANSKLIGT_GRANSKADE = frozenset({GODKAND, RATTAD, AVVISAD})
# Det ``bara_granskade`` filtrerar på: bekräftade observationer.
MANSKLIGT_GODKANDA = frozenset({GODKAND, RATTAD})
# Statusar som en ny extraktion får ta bort (inget mänskligt beslut förloras).
OMEXTRAHERBARA = frozenset({OGRANSKAD, MASKINKONTROLLERAD})
# Statusar som döljs i vyer om inte inaktuella uttryckligen efterfrågas.
UTESLUTNA = frozenset({AVVISAD, INAKTUELL})
# Beslut på identitetslänkar (KAN_VARA, SAMMA_PERSON, SAMMA_UPPGIFT).
LANKBESLUT = frozenset({GODKAND, AVVISAD})


# Etiketter där en observations status visas för användaren. ``maskinkontrollerad``
# får en egen etikett som aldrig kan läsas som en mänsklig granskning.
ETIKETTER = {
    OGRANSKAD: "○ att granska",
    MASKINKONTROLLERAD: "◐ maskinkontrollerad – inte mänskligt granskad",
    GODKAND: "✓ godkänd",
    RATTAD: "✓ rättad",
    AVVISAD: "✗ avvisad",
    INAKTUELL: "inaktuell",
}


def etikett(status: object) -> str:
    """Visningstext för en status; ett okänt värde visas som det är."""
    return ETIKETTER.get(str(status), str(status))


def lista(statusar) -> list[str]:
    """Sorterad lista att skicka som Cypher-parameter."""
    return sorted(statusar)


_NAMN = {k: v for k, v in globals().items()
         if k.isupper() and isinstance(v, str | frozenset)}


def cypher(text: str) -> str:
    """Byt ``@NAMN`` i en Cypher-text mot statusvärdet (eller listan) i Cypher-syntax.

    ``@OGRANSKAD`` blir ``'ogranskad'`` och ``@UTESLUTNA`` blir
    ``['avvisad', 'inaktuell']``. Cypher har inget ``@``, så token kan inte
    krocka med frågan. Ett okänt namn är ett programmeringsfel (``KeyError``).
    """
    def ersatt(m) -> str:
        varde = _NAMN[m.group(1)]
        if isinstance(varde, str):
            return f"'{varde}'"
        return "[" + ", ".join(f"'{v}'" for v in sorted(varde)) + "]"

    return _TOKEN.sub(ersatt, text)


_TOKEN = re.compile(r"@([A-Z_]+)")
