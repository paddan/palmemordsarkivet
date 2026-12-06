"""Tester för citatmatchningen mot OCR-text (``ontologi.citat``).

Fallen är tagna ur riktiga avvisade citat (Qwen4 mot arkivets OCR-text): modellen
skriver av rätt, men sidan har avstavning, OCR-skräp och felläsningar.
"""
from __future__ import annotations

import pytest

from ontologi.citat import hitta_citat


def _sidtext(page: str, citat: str) -> str | None:
    span = hitta_citat(page, citat)
    return None if span is None else page[span[0]:span[1]]


def test_exact_match_returns_raw_span() -> None:
    page = "Förhör.\nJag stod på Sveavägen en stund.\nSlut."
    assert _sidtext(page, "jag stod på  Sveavägen en stund.") == \
        "Jag stod på Sveavägen en stund."


@pytest.mark.parametrize("page, citat, vantat", [
    # Avstavning vid radbrytning.
    ("han drar honom bakåt, som jag upp-\nfattade det, och han",
     "han drar honom bakåt, som jag uppfattade det",
     "han drar honom bakåt, som jag upp-\nfattade det"),
    ("ett par tre minu- ter innan skotten kommer.",
     "ett par tre minuter innan skotten kommer.",
     "ett par tre minu- ter innan skotten kommer."),
    # OCR-skräp mitt i texten.
    ("då gick ju människor ®& förbi där. Men det var",
     "då gick ju människor förbi där.",
     "då gick ju människor ®& förbi där."),
    ("men det fanns lj ingen kapuschong. Det",
     "men det fanns ingen kapuschong.",
     "men det fanns lj ingen kapuschong."),
    ("det ska e jag låta vara osakt",
     "det ska jag låta vara osakt",
     "det ska e jag låta vara osakt"),
    # Blanksteg före skiljetecken.
    ("jag ser när handen kommer upp , som han håller om, och sedan smäller det .",
     "jag ser när handen kommer upp, som han håller om, och sedan smäller det.",
     "jag ser när handen kommer upp , som han håller om, och sedan smäller det ."),
    # Enstaka OCR-felläsningar som modellen skrivit rätt.
    ("om han springer vid husvdggen eller vid bodarna",
     "om han springer vid husväggen eller vid bodarna",
     "om han springer vid husvdggen eller vid bodarna"),
    ("det ska jag låta vara osakt och s8 småningom så går hon",
     "det ska jag låta vara osakt och så småningom så går hon",
     "det ska jag låta vara osakt och s8 småningom så går hon"),
])
def test_tolerant_match_returns_page_text(page, citat, vantat) -> None:
    assert _sidtext(page, citat) == vantat


@pytest.mark.parametrize("page, citat", [
    # Två ställen på sidan ihopklippta med "..." är inget ordagrant citat.
    ("ser till så att han stannar kvar. Sedan väntar jag och lämnar mina "
     "personuppgifter. Och jag är kvar en stund.",
     "ser till så att han stannar kvar. ... jag är kvar en stund."),
    # En siffra får aldrig bytas: klockslag och antal ska stå som på sidan.
    ("Jag tittade på klockan, kl 23.20 gick jag hemifrån.",
     "Jag tittade på klockan, kl 23.25 gick jag hemifrån."),
    # Ett utelämnat riktigt ord (en negation) är en ändring av innehållet.
    ("jag såg inte mannen i ansiktet den kvällen",
     "jag såg mannen i ansiktet den kvällen"),
    # För många bokstavsbyten är ingen felläsning utan en omskrivning.
    ("han hade en mörk rock och en stickad mössa på huvudet",
     "han hade en svart kappa och en virkad mössa på huvudet"),
    # Står inte på sidan alls.
    ("Helt annan text om något annat.", "jag stod på Sveavägen en stund"),
    ("", "något"),
])
def test_no_match(page, citat) -> None:
    assert hitta_citat(page, citat) is None


def test_empty_quote_is_no_match() -> None:
    assert hitta_citat("text på sidan", "  ") is None
