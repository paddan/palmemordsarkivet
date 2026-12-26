"""Källtextkomponent för Mordnatten: hela sidans text med det citerade stycket markerat.

Delas av belägg och observationer. Arkivtexten escapas alltid (HTML och ``$``),
så ingen Markdown eller formel i OCR-texten tolkas av Streamlit.
"""
from __future__ import annotations

import html
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import streamlit as st

import citations
import web_log
from ontologi.config import ROOT
from ontologi.sidtext import TEXT_DIR, find_citat, page_text

log = web_log.get_logger("mordnatten")

# OCR-PDF:erna har textlager (behövs för att markera citatet) och går alltid
# först; originalen i downloaded/ används bara när OCR-kopian saknas.
_PDF_DIRS = (("generated", "ocr"), ("downloaded", "files"), ("downloaded", "wpu_files"))


@dataclass(frozen=True)
class Utdrag:
    """Sidan delad runt träffen; utan träff ligger hela sidan i ``fore``."""

    fore: str
    traff: str
    efter: str
    hittad: bool


def excerpt(page: str, citat: str) -> Utdrag:
    """Dela hela sidan i före/träff/efter kring citatet (inget klipps bort)."""
    span = find_citat(page, citat) if citat else None
    if span is None:
        return Utdrag(page, "", "", False)
    start, end = span
    return Utdrag(page[:start], page[start:end], page[end:], True)


def _esc(text: str) -> str:
    return html.escape(text).replace("$", "&#36;")


# Det gula är alltid det som ska kontrolleras: citatet i de flesta vyer, men namnet när
# ett namn granskas (Identiteter). Citatet får då en svag ram med etikett i stället.
# Ett <span> som ärver textfärgen, så att det går att läsa i både ljust och mörkt tema.
_CITAT_STIL = ("color: inherit; background: rgba(128, 128, 128, 0.18); "
               "border-bottom: 1px dotted rgba(128, 128, 128, 0.9)")
_ETIKETT_STIL = "font-size: 0.75em; opacity: 0.75; border: 1px solid; border-radius: 4px; padding: 0 4px"
_INITIAL = re.compile(r"^\w\.?$")


def namn_monster(namn: Sequence[str]) -> re.Pattern[str] | None:
    """Mönster för namnens ord (hela ord, skiftlägesokänsligt), eller ``None``.

    Varje ord matchas för sig så att ett efternamn hittas även när förnamnet
    saknas eller är förkortat på sidan; initialer och ord under tre tecken
    utelämnas, annars markeras vartannat ord på sidan.
    """
    ord_ = {w for n in namn for w in re.split(r"[\s,]+", n or "")
            if len(w) >= 3 and not _INITIAL.match(w)}
    if not ord_:
        return None
    alternativ = "|".join(re.escape(w) for w in sorted(ord_, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{alternativ})(?!\w)", re.IGNORECASE)


def _esc_namn(text: str, monster: re.Pattern[str] | None) -> str:
    """Escapa ``text`` och markera namnträffar; träffarna escapas också."""
    if monster is None:
        return _esc(text)
    delar: list[str] = []
    pos = 0
    for m in monster.finditer(text):
        delar.append(_esc(text[pos:m.start()]))
        delar.append(f'<mark class="palme-namn">{_esc(m.group())}</mark>')
        pos = m.end()
    delar.append(_esc(text[pos:]))
    return "".join(delar)


def namn_rader(page: str, monster: re.Pattern[str] | None) -> list[int]:
    """1-baserade radnummer där något av namnens ord står."""
    if monster is None:
        return []
    return [i for i, rad in enumerate(page.split("\n"), start=1) if monster.search(rad)]


def sammanhang(u: Utdrag, rader: int) -> tuple[Utdrag, bool]:
    """Klipp sidan till ``rader`` hela rader före och efter träffen.

    Ger det klippta utdraget och om något klipptes bort (markerat med ``…``).
    Utan träff returneras utdraget oförändrat — då finns inget att centrera kring.
    """
    if not u.hittad:
        return u, False
    fore = u.fore.split("\n")
    efter = u.efter.split("\n")
    # Raden där träffen börjar/slutar räknas inte: den visas alltid hel.
    klipp_fore = len(fore) > rader + 1
    klipp_efter = len(efter) > rader + 1
    ny_fore = ("…\n" if klipp_fore else "") + "\n".join(fore[-(rader + 1):])
    ny_efter = "\n".join(efter[:rader + 1]) + ("\n…" if klipp_efter else "")
    return Utdrag(ny_fore, u.traff, ny_efter, True), klipp_fore or klipp_efter


def _br(text: str) -> str:
    """Radbrytningar som ``<br>``: en tom rad avslutar annars HTML-blocket i CommonMark."""
    return text.replace("\r\n", "<br>").replace("\n", "<br>").replace("\r", "<br>")


def excerpt_html(u: Utdrag, namn: re.Pattern[str] | None = None) -> str:
    """HTML för rutan: escapad text, träffen i ``<mark>``, radbrytningar som ``<br>``.

    Resultatet innehåller inga tecken för radbrytning, så Markdown-tolkaren ser ett
    enda HTML-block; ``pre-wrap`` bevarar följder av blanksteg. Med ``namn``
    (se ``namn_monster``) är det namnens ord som blir gula, och citatet får en
    diskret markering med etiketten "Iakttagelsen".
    """
    mark = ""
    if u.hittad and namn is None:
        mark = f"<mark>{_esc(u.traff)}</mark>"
    elif u.hittad:
        mark = (f'<span style="{_ETIKETT_STIL}">Iakttagelsen</span> '
                f'<span class="palme-iakttagelse" style="{_CITAT_STIL}">{_esc_namn(u.traff, namn)}</span>')
    return _br(
        '<div class="palme-source" style="white-space: pre-wrap">'
        f"{_esc_namn(u.fore, namn)}{mark}{_esc_namn(u.efter, namn)}</div>"
    )


_RADSTART_LISTA = re.compile(r"^([ \t]*)([-+])", re.MULTILINE)
_RADSTART_NUMMER = re.compile(r"^([ \t]*\d+)([.)])", re.MULTILINE)


def markdown_text(text: str) -> str:
    """Escapa Markdown-specialtecken (och ``$``) i text som går till ``st.caption``.

    Även listmarkörer (``-``, ``+``, ``1.``) i början av en rad escapas, så att
    arkivtext aldrig blir en lista; ``>`` escapas överallt.
    """
    out = text.replace("\\", "\\\\")
    for ch in "*_[]#`$~<>|":
        out = out.replace(ch, "\\" + ch)
    out = _RADSTART_LISTA.sub(r"\1\\\2", out)
    return _RADSTART_NUMMER.sub(r"\1\\\2", out)


def pdf_for_stem(stem: str, root: Path) -> Path | None:
    """PDF:en för en exakt filstam, OCR-kopian först, annars None (gissa aldrig)."""
    if not stem:
        return None
    for parts in _PDF_DIRS:
        base = root.joinpath(*parts)
        pdf = base / f"{stem}.pdf"
        if pdf.is_file() and pdf.resolve().parent == base.resolve():
            return pdf
    return None


def render_source(
    stem: str,
    sida: int,
    citat: str,
    *,
    rubrik: str,
    text_dir: Path = TEXT_DIR,
    hojd: int = 260,
    root: Path = ROOT,
    namn: Sequence[str] = (),
    kontext_rader: int | None = None,
) -> None:
    """Rita rubrikrad, eventuell varning/caption och rutan med sidans text.

    ``namn`` markerar namnens ord på sidan (identitetsgranskning). Med
    ``kontext_rader`` visas citatet direkt med så många rader runt omkring, och
    hela sidan ligger i en hopfälld sektion under — annars hela sidan i rutan.
    """
    pdf = pdf_for_stem(stem, root)
    head = f"{rubrik} · sida {sida}"
    st.caption(markdown_text(head))
    if pdf is not None:
        st.markdown(citations.pdf_anchor(pdf, "Öppna PDF", page=sida, cite=citat or None),
                    unsafe_allow_html=True)
    else:
        st.caption("Källans PDF finns inte lokalt.")

    monster = namn_monster(namn)
    page = page_text(stem, sida, text_dir)
    if page is None:
        log.debug("Sidtext saknas: stam=%s sida=%s", stem, sida)
        st.warning("Sidans text saknas.")
        u = Utdrag(citat, "", "", False)
    else:
        u = excerpt(page, citat)
        if citat and not u.hittad:
            log.debug("Citatet hittas inte: stam=%s sida=%s", stem, sida)
            st.warning("Citatet hittas inte längre på sidan.")
        elif u.hittad:
            rad = u.fore.count("\n") + 1
            totalt = (u.fore + u.traff + u.efter).count("\n") + 1
            st.caption(f"{'Citatet' if monster is None else 'Iakttagelsen'} på rad {rad} av {totalt}")
        if monster is not None:
            rader = namn_rader(page, monster)
            log.debug("Namn på sidan: stam=%s sida=%s rader=%s", stem, sida, rader)
            if rader:
                st.caption("Namnet (gult) står på rad "
                           + ", ".join(str(r) for r in rader))
            else:
                st.caption("Namnet står inte på sidan.")
    if kontext_rader is not None and u.hittad:
        kort, klippt = sammanhang(u, kontext_rader)
        st.markdown(excerpt_html(kort, monster), unsafe_allow_html=True)
        if not klippt:
            return
        with st.expander("Hela sidan"), st.container(height=hojd):
            st.markdown(excerpt_html(u, monster), unsafe_allow_html=True)
        return
    with st.container(height=hojd):
        st.markdown(excerpt_html(u, monster), unsafe_allow_html=True)
