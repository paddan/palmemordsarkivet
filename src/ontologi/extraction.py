"""Tolkning och kontroll av LLM-svaret för iakttagelser kring mordnatten.

Modulen är ren logik (inga LLM-anrop, ingen databas) och är grinden mot både
påhittade uppgifter och gissade namn bakom maskeringar:

* ett ``utdrag`` som inte står ordagrant på sidan förkastar hela observationen,
* ett vittnesnamn som inte står på sidan blir okänt,
* en platshållare (``[MASKAD]``, ``NN``, ``okänd`` …) blir ett maskat vittne
  utan namn — innehållet bakom en maskering gissas aldrig,
* ``kan_vara`` behålls bara mot nyckelpersoner vars alias står i utdraget,
* ett maskerat vittnes ``roll`` behålls bara om den står på sidan,
* tidsangivelsen (som delsträng), platsen, varje signalements ``varde_text``,
  ``osakerhet`` och vittnets ``roll`` (som hela ord, så att "40" inte träffar
  "1940") måste stå på sidan, annars tas de bort,
* ett klockslag godtas bara när tidsangivelsen är skriven med siffror och timmen
  (och minuterna när de inte är 00) står som tal i den; en relativ tid ("strax
  efter att filmen slutat") sparas som relation utan klockslag,
* ett signalements ``min``/``max`` behålls bara när talen står i ``varde_text``,
* vittnets slutliga namn bestäms av koden (``titelnamn.bestam_namn``): titelns
  stavning går före sidans OCR när namnen liknar varandra.

Namn och alias måste stå som hela ord. Fritextfälten (``beskrivning``,
``varde_text``, ``roll``, ``osakerhet``, ``tid_text``) är overifierad LLM-text
och får aldrig användas för identitet.

``parse_response`` returnerar ``ParsedPage``. Varje observation är en dict med
exakt dessa nycklar (senare uppgifter förlitar sig på formen)::

    index            0-baserad ordning bland de behållna observationerna
    tid_typ          "klockslag" | "relativ" | "saknas"
    tid_text         tidsangivelsen ordagrant ur sidan eller None
    tid_fran/till    "HH:MM" eller None (bara för klockslag)
    relation         {riktning, narhet, ankare} eller None (bara för relativ;
                     ankare är ett händelse-id eller None)
    plats            {namn_ra, kartplats_namn, lat, lon, match}
                     match: "exact" | "fuzzy" | "none"
    handelse_id      id ur ankarhändelserna eller None
    vittne           {namn, maskad, kategori, roll, namn_kalla, namn_ocr, osakert}
                     namn_kalla: "titel" | "sida" | "okänd"; namn_ocr är sidans
                     stavning när titelns namn gäller, annars None; osakert är
                     sant när titeln nämner någon annan än vittnet och inte avgör saken
    observerade      [{beskrivning,
                       signalement: [{typ, varde_text, min, max, enhet}],
                       kan_vara: [nyckelperson-id]}]
    utdrag           ordagrant citat ur sidan
    osakerhet        fritext eller None

Varningarna är korta svenska strängar med ett stabilt prefix före första
kolon (t.ex. ``citat saknas på sidan: …``) så att anropare kan gruppera dem.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from dataclasses import dataclass

import map_extract
from ontologi.citat import hitta_citat
from ontologi.config import NUMERISKA, SIGNALEMENT_TYPER, OntologiConfig
from ontologi.tider import NARHETER, RIKTNINGAR

log = logging.getLogger(__name__)

PLATSHALLARE_RE = re.compile(
    r"^\s*(\[\s*(maskad|maskerad|redacted)\s*\]|(n\.?\s?n\.?\s*)+|okän[dt]\b.*|x+(\s+x+)*)\s*$",
    re.IGNORECASE,
)
_HAKPARENTES_RE = re.compile(r"\[[^\]]*\]")
_MIN_UTDRAG_TECKEN = 20
_MIN_UTDRAG_ORD = 3
_MIN_NAMN = 3

_TID_RE = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
_TAL_RE = re.compile(r"\d+(?:[.,]\d+)?")
TIDTYPER = ("klockslag", "relativ", "saknas")
VITTNESKATEGORIER = ("namn", "adress", "telefon", "personnummer", "okänd")
_MAX_UTDRAG = 300

SYSTEM_PROMPT = """Du extraherar iakttagelser kring mordnatten (28 februari 1986) ur en enda sida \
ur utredningsmaterialet om mordet på Olof Palme.

Regler:
- Extrahera bara iakttagelser som rör mordnatten: vem som såg, hörde eller gjorde \
något, var och när, och vad de observerade (personer, signalement, fordon).
- "utdrag" ska vara ett ordagrant citat ur sidan, högst 300 tecken. Det får inte \
omskrivas, rättas eller sammanfattas.
- NN, N.N., okänd, X och [MASKAD] är platshållare: de betyder maskerat eller okänt \
och är aldrig ett namn.
- Skriv ett vittnesnamn bara om det står på sidan, stavat som på sidan. Gissa aldrig \
ett namn.
- "talande_ar_forhord" är true bara när sidan är förhörspersonens egen berättelse \
(den förhörda talar själv om vad hen såg), annars false.
- Står det [MASKAD] där vittnet eller en uppgift skulle ha stått: sätt "maskad": true \
och lämna "namn" tomt. Gissa aldrig vad som döljs bakom en maskering.
- "handelse_id" får bara vara ett id ur händelselistan och bara när utdraget självt \
beskriver händelsen, annars null.
- "kan_vara" får bara innehålla id ur listan över nyckelpersoner, och bara när \
texten själv pekar ut personen (t.ex. "gärningsmannen"): ett id får anges bara när \
något av personens alias står i citatet. Annars lämnas den tom.
- Längd och ålder anges som intervall (min och max, enhet cm respektive år); \
övriga signalement har min och max null.
- "tid.text" är tidsangivelsen ordagrant ur sidan. Står ingen tid på sidan: \
"typ": "saknas" och övriga tidsfält null.
- "typ": "klockslag" bara när klockslaget står med siffror på sidan (t.ex. "kl 23.20"); \
"klockslag_fran"/"klockslag_till" anges då som HH:MM (24 timmar). Ett klockslag \
skrivet med ord ("kvart över elva") är inget klockslag.
- Relativ tid ("strax efter att filmen slutat"): "typ": "relativ" med "relation" \
(riktning, närhet och ankare = id ur händelselistan eller null). Räkna aldrig fram \
ett klockslag: "klockslag_fran" och "klockslag_till" är då null.
- Plats, signalement ("varde_text") och osäkerhet ska stå på sidan.
- Är du osäker: lämna fältet tomt. Fyll aldrig i det som inte står.
- Returnera bara JSON enligt svarsschemat i användarprompten, ingen annan text."""


def normalize_text(text: str) -> str:
    """Gemener och blanksteg hopvikta till ett mellanslag."""
    return re.sub(r"\s+", " ", text.lower()).strip()


def text_hash(page_text: str) -> str:
    """sha256-hex av den normaliserade sidtexten."""
    return hashlib.sha256(normalize_text(page_text).encode("utf-8")).hexdigest()


def build_prompt(page_text: str, cfg: OntologiConfig, *, titel: str | None = None) -> str:
    """Användarprompt: händelselista, nyckelpersoner och svarsschema före sidtexten.

    Händelserna listas utan tider, så att modellen inte räknar fram klockslag ur
    dem. Dokumentets titel (ur filnamnet) står före sidtexten när den finns.
    Schemat (``cfg.schema`` ur ``data/ontologi/schema.json``) skickas med
    ordagrant. Ändras prompten eller schemat ska ``schemaversion`` höjas, annars
    extraheras inga redan lästa sidor om.
    """
    handelser = "\n".join(f"- {h.id}: {h.namn} — {h.beskrivning}" for h in cfg.handelser)
    personer = "\n".join(f"- {p.id}: {p.namn}" for p in cfg.nyckelpersoner)
    return (
        f"Händelser (använd id i handelse_id):\n{handelser}\n\n"
        f"Nyckelpersoner (använd id i kan_vara):\n{personer}\n\n"
        "Svarsschema (JSON Schema). Svaret måste följa det exakt: ett JSON-objekt med "
        "nyckeln observationer, alla obligatoriska nycklar med, inga andra nycklar.\n"
        f"{json.dumps(cfg.schema, ensure_ascii=False)}\n\n"
        + (f"Dokumentets titel: {titel}\n\n" if titel else "")
        + f"Sidtext:\n{page_text}"
    )


@dataclass(frozen=True)
class ParsedPage:
    observationer: list[dict]
    varningar: list[str]


def _json_objekt(raw: str) -> object:
    """Plockar första JSON-objektet ur svaret (tål kodstaket och inledande text)."""
    start = raw.find("{")
    if start < 0:
        raise ValueError("inget JSON-objekt")
    try:
        obj, _ = json.JSONDecoder().raw_decode(raw[start:])
    except RecursionError as exc:
        # Djupt nästlad skräputdata; anroparna hanterar ValueError per sida.
        raise ValueError("för djupt nästlad JSON") from exc
    return obj


def _kort(text: object, n: int = 60) -> str:
    s = str(text).replace("\n", " ")
    return s if len(s) <= n else s[: n - 1] + "…"


def _ord_finns(norm: str, text_norm: str) -> bool:
    """Sant om ``norm`` står som hela ord i ``text_norm`` (båda normaliserade)."""
    return bool(norm) and re.search(rf"(?<!\w){re.escape(norm)}(?!\w)", text_norm) is not None


def _tal(varde: object) -> int | float | None:
    if isinstance(varde, bool) or not isinstance(varde, (int, float)):
        return None
    if isinstance(varde, float) and not math.isfinite(varde):
        return None
    return varde


def _ingen_tid() -> dict:
    return {
        "tid_typ": "saknas",
        "tid_text": None,
        "tid_fran": None,
        "tid_till": None,
        "relation": None,
    }


def _tal_i(text: str) -> list[str]:
    """Talen i texten som strängar, decimalkomma som punkt."""
    return [t.replace(",", ".") for t in _TAL_RE.findall(text)]


_MANADER = (
    "januari|februari|mars|april|maj|juni|juli|augusti|september|oktober|november|december"
)
# Datum tas bort innan tidsuttrycken söks: timmen får aldrig komma ur ett datum.
_DATUM_RE = re.compile(
    rf"\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}/\d{{1,2}}|\d{{1,2}}\s+(?:{_MANADER})", re.IGNORECASE
)
# Ett tidsuttryck: fristående timme (ev. efter kl/kl./klockan) med valfria minuter
# (HH.MM eller HH:MM), eller fyrsiffrig form HHMM.
_TIDSUTTRYCK_RE = re.compile(
    r"(?<![\w.:/-])(?:(\d{1,2})(?:[.:](\d{2}))?|(\d{2})(\d{2}))(?![\d]|[.:]\d)"
)
# "kl.23.20" och "klockan23" skrivs isär så att timmen blir fristående, och ett
# bindestreck mellan två klockslag ("23.20-23.25") blir ett intervall. Bara när
# vänstersidan är ett fullständigt HH.MM/HH:MM — "E-63-13" och liknande koder ska
# aldrig ge en fristående timme.
_KL_FORE_SIFFRA_RE = re.compile(r"\b(kl|klockan)\.?(?=\d)", re.IGNORECASE)
_TIDSINTERVALL_RE = re.compile(r"(?<![\w.:/-])(\d{1,2}[.:]\d{2})\s*-\s*(?=\d)")
_MINUTER_RE = re.compile(r"(?<![\w.:])(\d{1,2})\s+min(?:uter)?\b", re.IGNORECASE)


def _klockslag_i_text(klocka: str, text: str) -> bool:
    """Sant om klockslaget står som tidsuttryck i texten.

    Timmen måste stå som fristående tal 0–23 (ev. efter "kl", "kl." eller "klockan"),
    med valfria minuter (``HH.MM``/``HH:MM``), eller i fyrsiffrig form ``HHMM`` — aldrig
    inuti ett datum. Timmen godtas också tolv timmar lägre ("kl 11 på kvällen" för 23).
    Minuter utom 00 måste stå i samma tidsuttryck eller som "MM minuter".
    """
    hh, mm = klocka.split(":")
    timme, minut = int(hh), int(mm)
    timmar = {timme, timme - 12} if timme >= 12 else {timme}
    utan_datum = _DATUM_RE.sub(" ", text)
    utan_datum = _KL_FORE_SIFFRA_RE.sub(r"\1 ", utan_datum)
    utan_datum = _TIDSINTERVALL_RE.sub(r"\1 – ", utan_datum)
    minuter_i_text = {int(m) for m in _MINUTER_RE.findall(utan_datum)}
    for m in _TIDSUTTRYCK_RE.finditer(utan_datum):
        h_text, min_text = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        h = int(h_text)
        uttrycksminut = int(min_text) if min_text is not None else None
        if h > 23 or (uttrycksminut is not None and uttrycksminut > 59) or h not in timmar:
            continue
        if uttrycksminut == minut or (uttrycksminut is None
                                      and (minut == 0 or minut in minuter_i_text)):
            return True
    return False


def _tid(raw: object, sida_norm: str, cfg: OntologiConfig, varn: list[str]) -> dict:
    """Tidsfälten ur svarets ``tid``-objekt; bara det som står på sidan godtas.

    Ett klockslag kräver siffror i tidsangivelsen. En relativ tid sparas som
    relation utan klockslag: klockslag räknas aldrig fram här.
    """
    t = raw if isinstance(raw, dict) else {}
    typ = t.get("typ")
    if typ not in TIDTYPER or typ == "saknas":
        if typ not in TIDTYPER and typ is not None:
            varn.append(f"ogiltig tid: typ={_kort(typ)}")
        return _ingen_tid()
    text = _text_eller_none(t.get("text"))
    if text is None or not _ord_finns(normalize_text(text), sida_norm):
        varn.append(f"tid saknas på sidan: {_kort(text)}")
        return _ingen_tid()
    if typ == "klockslag":
        if not re.search(r"\d", text):
            varn.append(f"klockslag utan siffror: {_kort(text)}")
            return _ingen_tid()

        fran, till = t.get("klockslag_fran"), t.get("klockslag_till")
        # En ogiltig sida gör hela tiden ogiltig; bara en saknad (null) sida fylls.
        for namn, v in (("klockslag_fran", fran), ("klockslag_till", till)):
            if v is not None and not (isinstance(v, str) and _TID_RE.match(v)):
                varn.append(f"ogiltig tid: {namn}={_kort(v)}")
                return _ingen_tid()
        if fran and not till:
            till = fran
        elif till and not fran:
            fran = till
        if not fran or not till:
            if t.get("klockslag_fran") is None and t.get("klockslag_till") is None:
                varn.append(f"ogiltig tid: klockslag saknas för {_kort(text)}")
            return _ingen_tid()
        if fran > till:
            varn.append(f"omvänd tid: {fran} > {till}")
            return _ingen_tid()
        for klocka in {fran, till}:
            if not _klockslag_i_text(klocka, text):
                varn.append(f"klockslag står inte i texten: {klocka} i {_kort(text)}")
                return _ingen_tid()
        return {
            "tid_typ": "klockslag",
            "tid_text": text,
            "tid_fran": fran,
            "tid_till": till,
            "relation": None,
        }
    rel = t.get("relation")
    rel = rel if isinstance(rel, dict) else {}
    riktning, narhet = rel.get("riktning"), rel.get("narhet")
    if riktning not in RIKTNINGAR or narhet not in NARHETER:
        varn.append(f"ogiltig relation: {_kort(riktning)}/{_kort(narhet)}")
        return _ingen_tid()
    ankare = rel.get("ankare")
    if ankare is not None and (
        not isinstance(ankare, str) or ankare not in {h.id for h in cfg.handelser}
    ):
        varn.append(f"okänt ankare: {_kort(ankare)}")
        ankare = None
    return {
        "tid_typ": "relativ",
        "tid_text": text,
        "tid_fran": None,
        "tid_till": None,
        "relation": {"riktning": riktning, "narhet": narhet, "ankare": ankare},
    }


def _plats(raw: object, index: list[dict]) -> dict:
    namn = raw.strip() if isinstance(raw, str) and raw.strip() else None
    m = map_extract.match_place(namn or "", index)
    return {
        "namn_ra": namn,
        "kartplats_namn": m["place_name"],
        "lat": m["lat"],
        "lon": m["lon"],
        "match": m["place_match"],
    }


def _vittne(
    raw: object, page_text: str, sida_norm: str, titelnamn_: str | None, varn: list[str],
    *, titel: str | None = None,
) -> dict:
    """Vittnet: maskering först, sedan sidans namn och därefter kodens namnbeslut.

    Ett maskerat vittne får aldrig något namn, inte heller ur titeln.
    """
    # Sen import: titelnamn importerar normalize_text härifrån.
    from ontologi.titelnamn import (
        anger_vittne,
        annan_forhord,
        avviker_fran_titeln,
        bestam_namn,
        filnamnsvittne,
    )

    v = raw if isinstance(raw, dict) else {}
    talande = v.get("talande_ar_forhord") is True
    kategori = v.get("kategori")
    if kategori not in VITTNESKATEGORIER:
        kategori = "okänd"
    roll = v.get("roll")
    roll = roll.strip() if isinstance(roll, str) and roll.strip() else None
    namn = v.get("namn")
    namn = namn.strip() if isinstance(namn, str) else ""
    norm = normalize_text(namn)
    ut: dict = {
        "namn": None,
        "maskad": False,
        "kategori": kategori,
        "roll": roll,
        "namn_kalla": "okänd",
        "namn_ocr": None,
        "osakert": False,
    }
    if (
        v.get("maskad") is True
        or PLATSHALLARE_RE.match(namn)
        or any(t in norm for t in ("maskad", "masker", "redact"))
        or _HAKPARENTES_RE.search(namn)
    ):
        ut["maskad"] = True
    elif not any(c.isalpha() for c in namn) and namn:
        varn.append(f"namn saknar bokstäver: {_kort(namn)}")
    elif not namn:
        pass  # inget vittne angivet: okänt, inte maskerat
    elif len(norm) < _MIN_NAMN:
        varn.append(f"namn för kort: {_kort(namn)}")
    elif _ord_finns(norm, sida_norm):
        ut["namn"] = namn
    else:
        varn.append(f"namn saknas på sidan: {_kort(namn)}")
    # Rollen är fritext ur svaret och behålls bara när den står på sidan, med
    # ordgräns som namn. Ett maskerat vittnes roll kan dessutom bära det maskerade
    # namnet ("granne, Karin Ek").
    if roll is not None and not _ord_finns(normalize_text(roll), sida_norm):
        varn.append(f"roll saknas på sidan: {_kort(roll)}")
        ut["roll"] = None
    if ut["maskad"]:
        return ut
    ut["namn"], ut["namn_kalla"], ut["namn_ocr"] = bestam_namn(
        ut["namn"], talande, titelnamn_, sidtext=page_text
    )
    # Är den förhörda maskerad eller NN på sidan tar modellen gärna det enda utskrivna
    # namnet. Står vittnet i filnamnet gäller det, om sidan inte anger en annan förhörd.
    # Är titeln bara ett namn kan den gälla någon som andra berättar om: då fyller den ett
    # tomt namn men ersätter aldrig sidans, som i stället märks som osäkert nedan.
    fil = filnamnsvittne(titel)
    if fil and ((anger_vittne(titel) and avviker_fran_titeln(ut["namn"], titel))
                or (talande and ut["namn"] is None)):
        if (annan := annan_forhord(page_text, fil)) is None:
            if ut["namn"]:
                varn.append(f"vittnet ur filnamnet: {_kort(fil)} i stället för {_kort(ut['namn'])}")
            # namn_ocr lämnas tomt: sidans namn är en annan person, inte en felläsning.
            ut["namn"], ut["namn_kalla"], ut["namn_ocr"] = fil, "titel", None
        else:
            varn.append(f"filnamnets vittne används inte: sidan anger förhör med {_kort(annan)}")
    # Annars behålls namnet, men en människa ska avgöra vem iakttagelsen hör till.
    if avviker_fran_titeln(ut["namn"], titel):
        ut["osakert"] = True
        varn.append(f"osäkert vittne: titeln nämner någon annan än {_kort(ut['namn'])}")
    # Den talande är den förhörda men titeln gav inget namn som kunde användas
    # (ingen titel, initialer eller efternamnet saknas på sidan).
    if talande and ut["namn"] is None:
        orsak = "titeln saknar namn" if titelnamn_ is None else f"{_kort(titelnamn_)} används inte"
        varn.append(f"talande utan titelnamn: {orsak}")
    return ut


def _signalement(raw: object, varn: list[str]) -> dict | None:
    if not isinstance(raw, dict):
        return None
    typ = raw.get("typ")
    if typ not in SIGNALEMENT_TYPER:
        typ = "övrigt"
    varde = raw.get("varde_text")
    s = {
        "typ": typ,
        "varde_text": varde if isinstance(varde, str) else "",
        "min": None,
        "max": None,
        "enhet": None,
    }
    if typ in NUMERISKA:
        lo, hi = _tal(raw.get("min")), _tal(raw.get("max"))
        talen = {float(t) for t in _tal_i(str(s["varde_text"]))}
        saknade = [v for v in (lo, hi) if v is not None and float(v) not in talen]
        if saknade:
            varn.append(f"intervall står inte i texten: {typ} {lo}–{hi} i {_kort(s['varde_text'])}")
            lo = hi = None
        if lo is not None and hi is not None and lo > hi:
            varn.append(f"omvänt intervall: {typ} {lo}–{hi}")
            lo = hi = None
        s["min"], s["max"], s["enhet"] = lo, hi, NUMERISKA[typ]
    return s


def _pa_sidan(s: dict, sida_norm: str, varn: list[str]) -> bool:
    """Sant om signalementets ``varde_text`` står på sidan (som hela ord)."""
    if _ord_finns(normalize_text(s["varde_text"]), sida_norm):
        return True
    varn.append(f"signalement saknas på sidan: {s['typ']} {_kort(s['varde_text'])}")
    return False


def _observerade(
    raw: object, utdrag_norm: str, sida_norm: str, cfg: OntologiConfig, varn: list[str]
) -> list[dict]:
    ut: list[dict] = []
    for rad in raw if isinstance(raw, list) else []:
        if not isinstance(rad, dict):
            varn.append(f"ogiltig post: observerad {_kort(rad)}")
            continue
        sigraw = rad.get("signalement")
        sig = [
            s
            for s in (_signalement(x, varn) for x in (sigraw if isinstance(sigraw, list) else []))
            if s is not None and _pa_sidan(s, sida_norm, varn)
        ]
        onskade = rad.get("kan_vara")
        behall: list[str] = []
        for pid in onskade if isinstance(onskade, list) else []:
            person = next((p for p in cfg.nyckelpersoner if p.id == pid), None)
            if person is None:
                varn.append(f"kan_vara borttagen: okänt id {_kort(pid)}")
            elif not any(_ord_finns(normalize_text(a), utdrag_norm) for a in person.alias):
                varn.append(f"kan_vara borttagen: alias för {pid} saknas i utdraget")
            elif pid not in behall:
                behall.append(pid)
        beskr = rad.get("beskrivning")
        ut.append(
            {
                "beskrivning": beskr if isinstance(beskr, str) else "",
                "signalement": sig,
                "kan_vara": behall,
            }
        )
    return ut


def _text_eller_none(v: object) -> str | None:
    return v.strip() if isinstance(v, str) and v.strip() else None


def _plats_pa_sidan(raw: object, sida_norm: str, varn: list[str]) -> str | None:
    """Platsen om den står på sidan (som hela ord), annars None."""
    namn = _text_eller_none(raw)
    if namn is None or _ord_finns(normalize_text(namn), sida_norm):
        return namn
    varn.append(f"plats saknas på sidan: {_kort(namn)}")
    return None


def _osakerhet(raw: object, sida_norm: str, varn: list[str]) -> str | None:
    """Osäkerheten om den står på sidan (som hela ord), annars None."""
    text = _text_eller_none(raw)
    if text is None or _ord_finns(normalize_text(text), sida_norm):
        return text
    varn.append(f"osäkerhet saknas på sidan: {_kort(text)}")
    return None


def parse_response(
    raw: str,
    page_text: str,
    cfg: OntologiConfig,
    *,
    titel: str | None = None,
    arkiv: str = "palme",
) -> ParsedPage:
    """Tolkar och kontrollerar modellens svar mot sidtexten och konfigurationen.

    ``titel`` är dokumentets titel (ur filnamnet); det förhörda vittnets namn
    tolkas ur den med ``titelnamn`` och kan rätta sidans OCR-stavning.
    """
    from ontologi.titelnamn import titelnamn  # sen import, se _vittne

    varn: list[str] = []
    try:
        data = _json_objekt(raw)
    except ValueError as exc:
        return ParsedPage([], [f"ogiltigt svar: {_kort(exc)}"])
    lista = data.get("observationer") if isinstance(data, dict) else None
    if not isinstance(lista, list):
        return ParsedPage([], ["ogiltigt svar: observationer saknas eller är ingen lista"])

    sida_norm = normalize_text(page_text)
    plats_index = map_extract.build_place_index(cfg.platser)
    handelse_ids = {h.id for h in cfg.handelser}
    titelnamn_ = titelnamn(titel, arkiv)
    ut: list[dict] = []
    for i, o in enumerate(lista):
        if not isinstance(o, dict):
            varn.append(f"observation ignorerad: nr {i} är inget objekt")
            continue
        utdrag = o.get("utdrag")
        if not isinstance(utdrag, str) or not utdrag.strip():
            varn.append(f"citat saknas: observation {i} har inget utdrag")
            continue
        utdrag_norm = normalize_text(utdrag)
        if len(utdrag_norm) < _MIN_UTDRAG_TECKEN or len(utdrag_norm.split()) < _MIN_UTDRAG_ORD:
            varn.append(f"citat för kort: {_kort(utdrag)}")
            continue
        span = hitta_citat(page_text, utdrag)
        if span is None:
            varn.append(f"citat saknas på sidan: {_kort(utdrag)}")
            continue
        # Sidans egen text sparas, inte modellens avskrift: matchningen tål avstavning,
        # OCR-skräp och enstaka felläsningar, men det sparade citatet ska stå ordagrant
        # på sidan (källvyn markerar det med find_citat).
        sidans = " ".join(page_text[span[0]:span[1]].split())
        if normalize_text(sidans) != utdrag_norm:
            log.debug("utdrag ersatt med sidans text (%d -> %d tecken)", len(utdrag),
                      len(sidans))
        utdrag = sidans
        utdrag_norm = normalize_text(utdrag)
        if len(utdrag) > _MAX_UTDRAG:
            varn.append(f"långt citat: {len(utdrag)} tecken")
        tid = _tid(o.get("tid"), sida_norm, cfg, varn)
        hid = o.get("handelse_id")
        if hid is not None and (not isinstance(hid, str) or hid not in handelse_ids):
            varn.append(f"okänd händelse: {_kort(hid)}")
            hid = None
        ut.append(
            {
                "index": len(ut),
                **tid,
                "plats": _plats(_plats_pa_sidan(o.get("plats"), sida_norm, varn), plats_index),
                "handelse_id": hid,
                "vittne": _vittne(o.get("vittne"), page_text, sida_norm, titelnamn_, varn,
                                  titel=titel),
                "observerade": _observerade(
                    o.get("observerade"), utdrag_norm, sida_norm, cfg, varn
                ),
                "utdrag": utdrag,
                "osakerhet": _osakerhet(o.get("osakerhet"), sida_norm, varn),
            }
        )
    return ParsedPage(ut, varn)
