"""Det förhörda vittnets namn ur dokumenttiteln (rena funktioner, ingen I/O).

Titeln kommer ur filnamnet och har ofta rätt stavning där OCR:en på sidan har fel.
Hellre inget titelnamn än ett felaktigt: osäkra titlar ger `None`, och sidans namn
används då märkt som obekräftat.
"""

import re
from collections.abc import Sequence
from typing import Literal

from ontologi.extraction import normalize_text

NamnBeslut = tuple[str | None, Literal["titel", "sida", "okänd"], str | None]

_INLEDNING = {"förhör", "tillägg"}
# Gemena ord som pekar ut ett annat ämne än den förhörda och därför stoppar sökningen
# efter namnet. Övriga gemena ord före namnet (roll, "med", "och" …) hoppas över.
_STOPPORD = {"om", "angående", "gällande", "på", "av", "för"}
# Släkt-/relationsord: titeln handlar om någon i förhållande till en annan person.
_RELATION = {
    "till", "sambo", "mor", "far", "kollega", "bekant", "vän", "sekreterare",
    "make", "maka", "änka", "dotter", "son", "granne", "exfru", "kusin",
    "bror", "syster", "anknytning", "material", "personer", "sällskap",
}  # fmt: skip
_PARTIKLAR = {"von", "af", "van", "de", "der", "den", "la"}
_ROLLORD = {
    "löjtnant", "kapten", "major", "överste", "general", "kommissarie",
    "inspektör", "polis", "advokat", "doktor", "professor", "journalisten",
    "vittnet", "polismannen", "fru", "herr", "kriminalinspektör",
    "vapenhandlaren", "stugägare", "krinsp", "tco", "gmp-objekt",
}  # fmt: skip
_ROLLSUFFIX = (
    "vakten", "polisen", "mannen", "chauffören", "inspektör", "handlaren",
    "ägare", "innehavare", "minister", "sekreterare", "biträdet", "chaufför",
    "kommissarie", "direktör", "vakt", "man",
)  # fmt: skip
# Förnamn som slutar på en rollsuffix men inte är roller.
_INTE_ROLL = {"herman", "hermann", "roman", "norman", "osman", "othman", "ottoman"}
# Platser, organisationer och ord som avslutar namnet (och aldrig ingår i det).
_NAMNSTOPP = {
    "Taxi", "Korset", "Röda", "Restaurang", "Besökare", "Stockholm", "Borlänge",
    "Solna", "AB", "SAG", "Ny", "Grand", "Gamla", "Stan", "Sveavägen", "Scandic",
    "Järfälla", "Latin", "Malmskillnadsg", "Samuelsg", "CP", "SNF", "XXX", "Mon", "Cheri", "Mindre", "Smala",
}  # fmt: skip
# Ord som slutar på dessa är platser/organisationer och avslutar namnet.
_PLATSSUFFIX = (
    "gatan", "gränd", "vägen", "torget", "klubben", "förbundet", "kyrkan",
)  # fmt: skip
_FORBINDARE = {"och", "i", "samt", "om", "från", "på", "av", "med", "den", "vid", "ev"}
_STORA = "A-ZÅÄÖ"
_INITIALER_MED_PUNKT = re.compile(rf"^(?:[{_STORA}]\.)+$")
_INITIAL_RE = re.compile(rf"^(?:[{_STORA}]{{1,3}}|(?:[{_STORA}]\.)+)$")
_INITIAL_UTAN_PUNKT = re.compile(rf"^[{_STORA}]{{1,3}}$")
_NAMNORD = re.compile(r"^[\wÅÄÖåäö.\-]+$")
_VERSALER_S = re.compile(rf"^[{_STORA}]{{2,}}s$")
_MAX_NAMNORD = 3
_MAX_ORDLANGD = 14


def _versal(ord_: str) -> bool:
    return bool(ord_) and ord_[0].isupper()


def _rensa(ord_: str) -> tuple[str, bool]:
    """Ordet utan avslutande skiljetecken, och om ett skiljetecken avslutade frasen."""
    if _INITIALER_MED_PUNKT.match(ord_):
        return ord_, False  # J. och J.T. är initialer, inte meningsslut
    return ord_.rstrip(",;:."), ord_[-1:] in {",", ";", ":", "."}


def _rollord(ord_: str) -> bool:
    lag = ord_.lower()
    if lag in _INTE_ROLL:
        return False
    return lag in _ROLLORD or lag.endswith(_ROLLSUFFIX)


def _forbi_inledning(resten: list[str]) -> int | None:
    """Index för första namnordet efter gemena ord och datum, annars `None`."""
    for i, o in enumerate(resten):
        if _versal(o):
            return i
        ren = o.rstrip(",")
        if any(t.isdigit() for t in o):
            continue  # datum direkt efter "Förhör"
        if ren in _RELATION:
            return None
        if ren.isalpha() and ren.islower() and ren not in _STOPPORD:
            continue
        return None
    return None


def _kandidat(resten: list[str], start: int) -> list[str] | None:
    """Versalinledda ord från `start`, eller `None` när följden är tvetydig."""
    namn: list[str] = []
    nasta: str | None = None
    for j in range(start, len(resten)):
        kropp, slut = _rensa(resten[j])
        if not kropp or any(t.isdigit() for t in kropp):
            break
        if kropp in {"-", "–"}:
            return None  # "GH - Christer A": flera personer eller alias
        if kropp.lower() in _RELATION:
            nasta = kropp.lower()
            break
        if kropp in _NAMNSTOPP:
            break
        if kropp.lower().endswith(_PLATSSUFFIX):
            if len(namn) < 2:
                return None
            break
        if _versal(kropp) and _NAMNORD.match(kropp) and not kropp.startswith("-"):
            if kropp == "PM" or _VERSALER_S.match(kropp):
                return None
            if kropp.isalpha() and kropp.isupper() and len(kropp) > 3:
                return None
            namn.append(kropp.rstrip("-"))
        elif kropp in _PARTIKLAR and not slut:
            namn.append(kropp)
        else:
            nasta = kropp
            break
        if slut:
            break
        if j + 1 < len(resten):
            nasta = resten[j + 1].rstrip(",;:.")
    else:
        nasta = None
    while namn and namn[-1] in _PARTIKLAR:
        namn.pop()
    if not namn or (nasta and nasta.lower() in _RELATION):
        return None
    # Possessiv ("Lars Nilssons sambo"): namnet följs av ett gement ord.
    sista = namn[-1]
    if (
        nasta
        and sista.endswith("s")
        and not _INITIAL_RE.match(sista)
        and nasta.islower()
        and nasta not in _FORBINDARE
    ):
        return None
    if nasta == "på":
        return None  # "X på Grand": osäkert om X är den förhörda
    return namn


def titelnamn(titel: str | None, arkiv: str = "palme") -> str | None:
    """Det förhörda huvudvittnets namn ur titeln, annars `None`.

    Försiktig med flit: osäkra titlar (relationer, roller utan namn, flera personer,
    enstaka efternamn, platser) ger `None`.
    """
    if not titel or not titel.strip():
        return None
    text = re.sub(r"\.pdf\s*$", "", titel.strip(), flags=re.IGNORECASE)
    if ".pdf" in text.lower():
        return None
    if arkiv == "wpu" and " " not in text:
        text = text.replace("-", " ")
    ord_lista = text.split()
    start = next(
        (i for i, o in enumerate(ord_lista) if o.rstrip(",.:;").lower() in _INLEDNING),
        None,
    )
    if start is None:
        return None
    resten = ord_lista[start + 1 :]
    i = _forbi_inledning(resten)
    if i is None:
        return None
    namn = _kandidat(resten, i)
    if namn is None:
        return None
    # Inledande rollord (Löjtnant, Energiminister) hör inte till namnet.
    while len(namn) > 1 and _rollord(namn[0]):
        namn.pop(0)
    if _rollord(namn[0]):
        return None
    if len(namn) == 1 and not ar_initialer(namn[0]):
        return None  # en person har förnamn och efternamn
    # Initialer utan punkt står bara sist ("Christer A"); "WT Norra" är inget namn.
    if any(_INITIAL_UTAN_PUNKT.match(o) for o in namn[:-1]):
        return None
    if any(len(re.sub(r"\W", "", o)) > _MAX_ORDLANGD for o in namn):
        return None
    karna = [o for o in namn if o.lower() not in _PARTIKLAR and not _INITIALER_MED_PUNKT.match(o)]
    if len(karna) > _MAX_NAMNORD:
        return None
    return " ".join(namn)


def ar_initialer(namn: str) -> bool:
    """Sant om något ord är initialer (`AA`, `GH`, `A`, `J.`, `J.T.`)."""
    return any(_INITIAL_RE.match(o) for o in namn.split())


def _avstand(a: str, b: str) -> int:
    """Levenshteinavstånd."""
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def _tak(x: str, y: str) -> int:
    return 1 if max(len(x), len(y)) <= 8 else 2


def _kort_ord(ord_: str) -> bool:
    """Initialer och ord på högst tre tecken, där ett tecken är hela skillnaden."""
    return bool(_INITIAL_RE.match(ord_)) or len(ord_) <= 3


def liknar(sidnamn: str, titelnamn: str) -> bool:
    """Samma person trots OCR-fel.

    Lika många ord; varje ordpar är lika eller skiljer högst ett tecken (ord upp till
    åtta tecken) respektive två (längre), och minst ett ordpar är exakt lika. Initialer
    och ord på högst tre tecken måste vara exakt lika ("Christer A"/"Christer B",
    "Jo"/"Bo", "Eva"/"Ewa" är olika personer). Lundgren och Lindgren räknas fortfarande
    som samma ord (OCR-avvägning).
    """
    a_orig, b_orig = sidnamn.split(), titelnamn.split()
    a = normalize_text(sidnamn).split()
    b = normalize_text(titelnamn).split()
    if not a or len(a) != len(b):
        return False
    for (x, y), (xo, yo) in zip(zip(a, b, strict=True), zip(a_orig, b_orig, strict=True),
                                strict=True):
        if x != y and (_kort_ord(xo) or _kort_ord(yo)):
            return False
    par = list(zip(a, b, strict=True))
    avstand = [_avstand(x, y) for x, y in par]
    return 0 in avstand and all(d <= _tak(x, y) for d, (x, y) in zip(avstand, par, strict=True))


def _efternamn_pa_sidan(titelnamn_: str, sidtext: str) -> bool:
    """Sant om titelnamnets sista ord (eller ett OCR-nära ord) finns på sidan.

    Ett efternamn på högst fyra tecken måste stå exakt ("Ek" bekräftas inte av "en").
    """
    sista = normalize_text(titelnamn_).split()[-1]
    ord_pa_sidan = set(re.findall(r"\w+", normalize_text(sidtext)))
    if len(sista) <= 4:
        return sista in ord_pa_sidan
    return any(_avstand(sista, o) <= _tak(sista, o) for o in ord_pa_sidan)


def bestam_namn(
    sidnamn: str | None,
    talande_ar_forhord: bool,
    titelnamn_: str | None,
    sidtext: str | None = None,
) -> NamnBeslut:
    """Slutligt namn, varifrån det kom och sidans (OCR-)stavning när titeln gäller.

    Initialer ur titeln kan bekräfta ett liknande sidnamn men ersätter aldrig ett
    annat namn. Finns ett (avvikande) sidnamn gäller det. Att den talande är den förhörda räcker bara när
    titelnamnets efternamn också finns på sidan (`sidtext`); annars kan titeln
    gälla någon annan än den som talar.
    """
    if sidnamn and titelnamn_ and liknar(sidnamn, titelnamn_):
        return (titelnamn_, "titel", sidnamn)
    if (
        talande_ar_forhord
        and not sidnamn
        and titelnamn_
        and not ar_initialer(titelnamn_)
        and sidtext is not None
        and _efternamn_pa_sidan(titelnamn_, sidtext)
    ):
        return (titelnamn_, "titel", sidnamn)
    if sidnamn:
        return (sidnamn, "sida", None)
    return (None, "okänd", None)


# ── Vem titeln handlar om ────────────────────────────────────────────────────

_VERSALORD = r"[A-ZÅÄÖÉ][^\W\d_]+(?:-[A-ZÅÄÖÉ][^\W\d_]+)*"
_VITTNET_RE = re.compile(rf"\b(?:[Vv]ittnet|[Tt]rafikvakt)\s+({_VERSALORD}(?:\s+{_VERSALORD}){{0,2}})")
_FORHOR_RE = re.compile(rf"förhör\s+(?:med\s+)?({_VERSALORD}(?:\s+{_VERSALORD}){{0,2}})",
                        re.UNICODE)
_BETECKNING_RE = re.compile(r"\d|^[A-ZÅÄÖ]{1,4}$")


def titelperson(titel: str | None) -> str | None:
    """Personen som titeln handlar om, eller ``None``.

    Tillåtande till skillnad från ``titelnamn``: resultatet är bara ett förslag och en
    varning till granskaren och sätter aldrig ett namn på egen hand.
    """
    if not titel or not titel.strip():
        return None
    if (namn := titelnamn(titel)) is not None:
        return str(namn)
    text = titel.replace("_", " ").strip()
    if " " not in text:
        text = text.replace("-", " ")
    for monster in (_VITTNET_RE, _FORHOR_RE):
        if m := monster.search(text):
            return m.group(1)
    # Titeln är bara ett namn, eventuellt med beteckning och en OCR-/filnamnsrest.
    ord_ = text.split()
    if "PM" in ord_:
        return None
    ord_ = [o for o in ord_ if not _BETECKNING_RE.search(o)]
    namn_ord: list[str] = []
    for o in ord_:
        if not re.fullmatch(_VERSALORD, o):
            break
        namn_ord.append(o)
    rest = ord_[len(namn_ord):]
    if not 2 <= len(namn_ord) <= 3 or len(rest) > 1 or any(len(o) > 3 for o in rest):
        return None
    return " ".join(namn_ord)


def _namnord(namn: str) -> list[str]:
    return [o for o in re.findall(r"[^\W\d_]+", normalize_text(namn)) if len(o) >= 3]


def _delar_namnord(x: str, y: str) -> bool:
    return any(a == b or (min(len(a), len(b)) > 3 and _avstand(a, b) <= _tak(a, b))
               for a in _namnord(x) for b in _namnord(y))


def avviker_fran_titeln(namn: str | None, titel: str | None) -> bool:
    """Sant när titeln nämner en person som inte delar något namnord med ``namn``.

    Ett ord räknas som samma trots enstaka felläsningar ("Viklund" ~ "Wiklund").
    """
    person = titelperson(titel)
    if not namn or person is None:
        return False
    return not _delar_namnord(namn, person)


# ── Vittnet ur filnamnet ─────────────────────────────────────────────────────

_VITTNE_FULLT_RE = re.compile(rf"\bvittnet\s+({_VERSALORD}(?:\s+{_VERSALORD}){{1,2}})(.*)",
                              re.IGNORECASE)
_FORHOR_FULLT_RE = re.compile(rf"förhör\s+(?:med\s+)?({_VERSALORD}(?:\s+{_VERSALORD}){{1,2}})(.*)",
                              re.IGNORECASE)
# Första ordet i titlar som består av versalord men gäller en handling, inte en person.
# Framtaget ur arkivets alla filnamn; ett okänt handlingsord får läggas till här.
_HANDLINGSORD = {
    "aftonbladet", "ambassaden", "andra", "angående", "anmälan", "ayid", "bankgirots",
    "beslagsprotokoll", "beträffance", "beträffande", "biobesökare", "blyisotopanalys", "brev",
    "brevtips", "dagordning", "dagsprotokoll", "deltagare", "diverse", "dnr", "dykoperation",
    "erkännande", "erkännanden", "fotokonfrontation", "fotosamling", "frågeformulär", "förfrågan",
    "förhör", "gamla", "genomsökning", "grandvittne", "heine", "husrannsakan", "husransakan",
    "iakttagelse", "iakttagelser", "info", "intervju", "johannesgatan", "juristkomissionen",
    "klagomål", "komplettering", "kondoleansbok", "kondoleansböcker", "konferensprotokoll",
    "konfrontation", "konstgallerier", "kontakt", "kontrollåtgärd", "korrespondens", "kriminella",
    "kvinna", "kvinnligt", "mail", "medlemslistor", "möte", "mötesprotokoll", "ny", "okänd", "om",
    "oxen", "personblad", "pol", "poliser", "polisman", "polspan", "pressmeddelande", "promemoria",
    "protokoll", "rapport", "redovisning", "rekonstruktion", "remiss", "restaurang",
    "riksdagskandidat", "sambopar", "samtal", "slagning", "slutredovisning", "slutsats",
    "societas", "span", "spaningsuppslag", "statskupp", "sture-östra", "sveriges", "sydafrika",
    "synpunkter", "sångerskan", "sällskap", "taxiförare", "telefonavlyssning", "telefonsamtal",
    "telefontips", "tillägg", "tiłlägg", "tips", "trafikövervakare", "tågvakt", "uppföljning",
    "uppslag", "utredningsanteckningar", "vallning", "vapen", "vapentips", "varning", "vit",
    "vittne", "vittnen", "volvo", "väktare",
}  # fmt: skip


# Ord efter ett namn som beskriver handlingen eller personen och inte hör till namnet.
_NAMNSVANS = {
    "ambulansförare", "bokmanuskript", "expo", "fantombild", "frilansfotograf",
    "industriarbetare", "maskningsvariant", "mockfjärdsrevolvern", "pm", "polis", "skiss", "sverigepartiet",
    "taxichauför", "tingsrätten", "österrike",
}  # fmt: skip


def _avslutar_namnet(ord_: str) -> bool:
    lag = ord_.lower()
    return (ord_ in _NAMNSTOPP or lag in _HANDLINGSORD | _NAMNSVANS | _RELATION
            or lag.endswith(_PLATSSUFFIX))


def _fullt_namn(kandidat: str, resten: str) -> str | None:
    """En persons för- och efternamn, eller ``None`` när det är tveksamt vem som avses."""
    ord_, foljd = kandidat.split(), resten.split()
    n = next((i for i, o in enumerate(ord_) if _avslutar_namnet(o)), len(ord_))
    namn, foljd = ord_[:n], ord_[n:] + foljd
    delar = {d.lower() for o in namn for d in o.split("-")}
    if len(namn) < 2 or _rollord(namn[0]) or delar & (_HANDLINGSORD | _NAMNSVANS):
        return None
    if namn[-1].endswith(("ströms", "sons", "bergs")):
        return None  # genitiv: titeln gäller något som hör till personen
    if any(o.isupper() for o in namn):
        return None  # initialer och beteckningar
    if not foljd:
        return " ".join(namn)
    nasta = foljd[0].strip(",.;:()").lower()
    if nasta in _RELATION or nasta == "mfl":
        return None
    if nasta in {"och", "samt"} and any(o[0].isupper() and not o.isupper() for o in foljd[1:3]):
        return None  # två personer
    # "Stig Engströms exfru", "Mårten Palmes Fantombild": genitiv följd av det titeln gäller.
    if namn[-1].endswith("s") and nasta.isalpha() and nasta not in _FORBINDARE:
        return None
    # "Alms ter": filnamnet har brutit namnet. "… Lundqvist Algot Åsell": flera personer.
    if nasta not in _FORBINDARE and nasta.isalpha() and (
            (foljd[0].islower() and (len(nasta) <= 3 or len(foljd) == 1 and len(nasta) <= 5))
            or (foljd[0][0].isupper() and not _avslutar_namnet(foljd[0].strip(",.;:()")))):
        return None
    return " ".join(namn)


def anger_vittne(titel: str | None) -> bool:
    """Sant när titeln själv säger att det är ett förhör eller ett vittne.

    En titel som bara är ett namn kan lika gärna gälla en misstänkt eller någon som
    andra berättar om, och får därför inte ersätta sidans vittne.
    """
    return bool(titel and re.search(r"förhör|vittne", titel, re.IGNORECASE))


def filnamnsvittne(titel: str | None) -> str | None:
    """Personens fullständiga namn när titeln kan säga vem som berättar, annars ``None``.

    Användarens regel: ett vittne som står i filnamnet är alltid rätt. Titlar som bara
    handlar om en person ("Angående X", "Trafikvakt X på …") räknas inte dit. Är titeln
    bara ett namn avgör ``anger_vittne`` om det får gå före sidans namn.
    """
    if not titel or not titel.strip():
        return None
    text = titel.replace("_", " ").strip()
    if " " not in text:
        text = text.replace("-", " ")
    # titelnamn kan hoppa över roller ("statsrådet Hans Dahlgren"); namnet prövas likadant.
    strikt = titelnamn(titel)
    if strikt and strikt in text and (namn := _fullt_namn(strikt, text.split(strikt, 1)[1])):
        return namn
    for monster in (_VITTNE_FULLT_RE, _FORHOR_FULLT_RE):
        for m in monster.finditer(text):
            # Mönstret skiftar inte på skiftläge; ta bara orden som verkligen är versala.
            ord_ = m.group(1).split()
            n = next((i for i, o in enumerate(ord_) if not re.fullmatch(_VERSALORD, o)), len(ord_))
            if n >= 2:
                return _fullt_namn(" ".join(ord_[:n]), " ".join(ord_[n:]) + m.group(2))
    person = titelperson(titel)
    if person is None or len(person.split()) < 2 or re.search(r"förhör|vittne|trafikvakt", text, re.I):
        return None
    return _fullt_namn(person, text.split(person, 1)[-1])


_BRUTET_RE = re.compile(r"\b([A-ZÅÄÖÉ][a-zåäöé]{2,}) ([a-zåäöé]{1,5})\b")


def laga_titlar(titlar: Sequence[str]) -> list[str]:
    """Laga ord där filnamnet tappat å, ä eller ö ("Alms ter" → "Almsäter").

    Bara när exakt ett sådant ord står helt i någon annan titel; annars lämnas titeln.
    """
    kanda = {o for t in titlar for o in re.findall(r"[^\W\d_]+", t)}

    def laga(m: re.Match[str]) -> str:
        traffar = [o for b in "åäö" if (o := m[1] + b + m[2]) in kanda]
        return traffar[0] if len(traffar) == 1 else m[0]

    return [_BRUTET_RE.sub(laga, t) for t in titlar]


_ANNAN_FORHORD_RE = re.compile(rf"(?i:förhör(?:et)?\s+(?:hållet\s+)?med)\s+(?:(?i:vittnet|fru|herr)\s+)?"
                               rf"({_VERSALORD}\s+{_VERSALORD})")


def annan_forhord(sidtext: str, namn: str) -> str | None:
    """En annan person än ``namn`` som sidan uttryckligen anger som förhörd."""
    for m in _ANNAN_FORHORD_RE.finditer(sidtext):
        ord_ = m.group(1).split()
        # Versala ord och korta rester är blankettrubriker och OCR-skräp.
        if any(o.isupper() or o.lower().startswith("förhör") for o in ord_):
            continue
        kandidat = " ".join(ord_)
        if not _delar_namnord(kandidat, namn):
            return kandidat
    return None
