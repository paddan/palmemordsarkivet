"""Språk och kvalitetspoäng för en enskild sida.

``quality.score_text`` räknar tecken: datum, diarienummer, förkortningar och
blankettfält drar ner poängen fast sidan är rätt läst, och påhittade ord kan ge hög
poäng. ``score_page`` rensar bort det som inte är löptext och räknar i stället hur
många av orden som finns i en ordlista för sidans språk. Går det inte att avgöra
(för få ord, eller ingen ordlista) används ``score_text`` på den rensade texten.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Iterable
from pathlib import Path

from quality import ALPHA_WORD_RE, MIN_PAGE_ALNUM, has_hunspell_swe, score_text

ROOT = Path(os.environ.get("ROOT") or Path(__file__).resolve().parents[1])
MASK_TOKEN = "[MASKAD]"

# --- Språk ---------------------------------------------------------------------

# Vanliga småord per språk. De överlever dålig OCR bättre än långa ord.
_FUNCTION_WORDS = {
    "sv": "och att det som en på är av för med den till inte han var jag om ett men de så "
          "hade från vid har hon skulle kan när sig efter eller mot under över",
    "en": "the of and to in that was is for it with as his on be at by he had not are but "
          "from or have an they which you were she there been would",
    "no": "og det som på er av for med til ikke han var jeg om et men de så hadde fra ved "
          "har hun skulle kan når seg etter eller mot under over",
    "da": "og at det som på er af for med til ikke han var jeg om et men de så havde fra "
          "ved har hun skulle kan når sig efter eller mod under over",
    "de": "der die und das ist nicht ein eine zu den mit sich auf für von dem des im auch "
          "als wie bei nach wird war haben sind oder aber",
    "af": "die en van het nie dat ek is hy was vir met wat om te sy aan op hulle ons jy sal "
          "maar toe daar ook deur",
    "fr": "le la les de des et est une que dans pour qui sur pas il au par avec ce plus ne "
          "sont du",
}
FUNCTION_WORDS = {code: frozenset(words.split()) for code, words in _FUNCTION_WORDS.items()}
LANGUAGE_NAMES = {"sv": "svenska", "en": "engelska", "no": "norska", "da": "danska",
                  "de": "tyska", "af": "afrikaans", "fr": "franska"}
# Inleder varje översatt avsnitt i sökindexet, så att ingen läsare tar det för källtexten.
TRANSLATION_MARK_RE = re.compile(r"^\[Maskinöversatt från [^\]]+\] ")
# Tesseracts modellnamn; ordlistorna för andra språk än svenska hämtas ur modellerna.
TESSERACT_LANGS = {"sv": "swe", "en": "eng", "no": "nor", "da": "dan", "de": "deu",
                   "af": "afr", "fr": "fra"}

MIN_LANGUAGE_WORDS = 20
MIN_FUNCTION_WORD_SHARE = 0.10


def detect_language(text: str) -> str | None:
    """Språkkod för sidan, eller ``None`` när texten är för kort eller mest är listor."""
    words = [w.lower() for w in ALPHA_WORD_RE.findall(text.replace(MASK_TOKEN, " "))]
    if len(words) < MIN_LANGUAGE_WORDS:
        return None
    share = {code: sum(w in known for w in words) / len(words)
             for code, known in FUNCTION_WORDS.items()}
    best = max(share, key=lambda code: share[code])
    return best if share[best] >= MIN_FUNCTION_WORD_SHARE else None


# --- Rensning -------------------------------------------------------------------

_NUMBERS = re.compile(
    r"\b(?:\d{2,4}[-/.]\d{1,2}[-/.]\d{1,4}"         # 1986-02-28, 28/2 1986
    r"|\d{6,8}(?:-\d{4})?"                         # 860228, personnummer
    r"|\d{1,2}[.:]\d{2}(?:[.:]\d{2})?"             # 23.21
    r"|[A-ZÅÄÖ]{1,4}[- ]?\d{2,6}(?:[-/]\d+)*(?:-[A-Z])?"  # EAD2501, DH-15683-01-A
    r"|\d+[a-zåäö]{1,2}|[A-ZÅÄÖ]{1,2}\d{1,3}|\d+)\b")
_ABBREVIATIONS = re.compile(
    r"\b(?:kl|ca|bl|a|dvs|t|ex|f|d|v|s|k|m|fl|nr|tel|tfn|sid|st|osv|resp|ang|enl|forts|"
    r"krinsp|krkom|insp|kk|rkp|rps|avd|rot|fd|pga|mm|upp|avs|beg|jfr|mfl|tv|pm|öp)\b\.?",
    re.IGNORECASE)


def strip_form_noise(text: str) -> str:
    """Texten utan maskeringar, datum, klockslag, diarienummer och vanliga förkortningar."""
    return _ABBREVIATIONS.sub(" ", _NUMBERS.sub(" ", text.replace(MASK_TOKEN, " ")))


# --- Slingor --------------------------------------------------------------------

_MAX_LOOP_PERIOD = 8
MIN_LOOP_TOKENS = 20


def loop_share(text: str) -> float:
    """Andel av sidan som är samma ord om och om igen ("of the state of the state …").

    Så ser det ut när en OCR-modell fastnar och hittar på text. Orden är riktiga, så
    ordlistan märker det inte.
    """
    tokens = text.replace(MASK_TOKEN, " ").lower().split()
    looping: set[int] = set()
    for period in range(1, _MAX_LOOP_PERIOD + 1):
        start = period
        for i in range(period, len(tokens) + 1):
            if i < len(tokens) and tokens[i] == tokens[i - period]:
                continue
            run = range(start - period, i)
            if len(run) >= MIN_LOOP_TOKENS + period and any(
                    c.isalpha() for t in tokens[run.start:run.start + period] for c in t):
                looping.update(run)
            start = i + 1
    return len(looping) / len(tokens) if tokens else 0.0


# --- Ordlistor ------------------------------------------------------------------

_lock = threading.Lock()
_swedish: dict[str, bool] = {}
_wordlists: dict[str, frozenset[str] | None] = {}


def _known_swedish(words: Iterable[str]) -> set[str] | None:
    if not has_hunspell_swe():
        return None
    unique = set(words)
    with _lock:
        new = sorted(unique - _swedish.keys())
        if new:
            try:
                out = subprocess.run(["hunspell", "-d", "sv_SE", "-l"],
                                     input="\n".join(new).encode("utf-8"),
                                     capture_output=True, timeout=120)
            except (subprocess.SubprocessError, OSError):
                return None
            unknown = set(out.stdout.decode("utf-8", errors="replace").split())
            _swedish.update((w, w not in unknown) for w in new)
        return {w for w in unique if _swedish[w]}


def _extract_wordlist(language: str) -> frozenset[str] | None:
    """Ordlistan i Tesseracts språkmodell, eller ``None`` när verktyg eller modell saknas."""
    code = TESSERACT_LANGS[language]
    model = ROOT / "tessdata" / f"{code}.traineddata"
    if not model.exists() or not (shutil.which("combine_tessdata")
                                  and shutil.which("dawg2wordlist")):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        prefix, out = f"{tmp}/{code}.", Path(tmp, "words.txt")
        try:
            subprocess.run(["combine_tessdata", "-u", str(model), prefix],
                           capture_output=True, timeout=60)
            for kind in ("lstm-", ""):
                dawg = Path(f"{prefix}{kind}word-dawg")
                if dawg.exists():
                    subprocess.run(["dawg2wordlist", f"{prefix}{kind}unicharset", str(dawg),
                                    str(out)], capture_output=True, timeout=60)
                    break
        except (subprocess.SubprocessError, OSError):
            return None
        if not out.exists():
            return None
        return frozenset(out.read_text(encoding="utf-8", errors="replace").lower().split()) or None


def _known_in(words: Iterable[str], language: str) -> set[str] | None:
    with _lock:
        if language not in _wordlists:
            _wordlists[language] = _extract_wordlist(language)
        wordlist = _wordlists[language]
    return None if wordlist is None else {w for w in words if w in wordlist}


def known_words(words: Iterable[str], language: str | None) -> set[str] | None:
    """Orden som finns i ordlistan, eller ``None`` när språket saknar ordlista här.

    Svenska godkänns alltid: blanketterna är svenska även när innehållet inte är det.
    """
    words = set(words)
    swedish = _known_swedish(words)
    if language is None or language == "sv":
        return swedish
    foreign = _known_in(words, language)
    return None if foreign is None else foreign | (swedish or set())


def warm_dictionary(texts: Iterable[str]) -> None:
    """Slå upp alla ord i ``texts`` i ett svep, i stället för en hunspell-process per sida."""
    _known_swedish({w for text in texts for w in judged_words(text)})


# --- Poängen --------------------------------------------------------------------

MIN_JUDGED_WORDS = 10
# 80 % kända ord ger 70 poäng, omskanningens tröskel: där börjar texten vara svårläst.
WEIGHT_UNKNOWN = 150
# En sida med en slinga är påhittad och hamnar alltid under omskanningens tröskel.
LOOP_MAX_SCORE = 50


def is_image_page(text: str) -> bool:
    """Sant när sidan saknar läsbar text (maskeringar räknas inte som text)."""
    return bool(sum(1 for c in text.replace(MASK_TOKEN, "") if c.isalnum()) < MIN_PAGE_ALNUM)


def judged_words(text: str) -> list[str]:
    """Orden som prövas mot ordlistan: gemena ord om minst tre bokstäver, alltså inte namn."""
    words = (w.strip("-") for w in ALPHA_WORD_RE.findall(strip_form_noise(text)))
    return [w for w in words if len(w) >= 3 and not w[0].isupper()]


def score_page(text: str) -> dict:
    """Poäng 0–100 för en sida, med ``language``, ``known_words`` och ``loop_share``."""
    out: dict = max(score_text(text, use_hunspell=False),
              score_text(strip_form_noise(text), use_hunspell=False),
              key=lambda scored: scored["score"])
    out["chars"] = len(text)
    out["language"] = language = detect_language(text)
    out["known_words"] = None
    words = judged_words(text)
    if len(words) >= MIN_JUDGED_WORDS:
        known = known_words(words, language)
        if known is not None:
            share = sum(w in known for w in words) / len(words)
            out["known_words"] = round(share, 3)
            out["score"] = round(max(0.0, 100.0 - (1 - share) * WEIGHT_UNKNOWN), 1)
    out["loop_share"] = round(loop_share(text), 3)
    if out["loop_share"]:
        out["score"] = round(min(out["score"], LOOP_MAX_SCORE * (1 - out["loop_share"])), 1)
    return out
