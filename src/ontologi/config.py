"""Ontologins konfiguration: läser och validerar filerna i ``data/ontologi/``.

Filerna är ägarens redigerbara underlag (ankarhändelser, nyckelpersoner,
urval, svarsschema). Laddaren höjer ``ValueError`` med filnamn och orsak så
att ett fel i en JSON-fil syns direkt i stället för att ge fel längre fram.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SIGNALEMENT_TYPER = ("längd", "ålder", "kroppsbyggnad", "hår", "klädsel", "färg", "övrigt")
NUMERISKA = {"längd": "cm", "ålder": "år"}

HANDELSER_FIL = "ankarhandelser.json"
MARGINAL_FIL = "tidsmarginaler.json"
MARGINAL_NYCKLAR = ("strax", "en stund", "obestämd")
# Fälten den andra modellen bedömer (delas av kontroll.json-valideringen och verify_llm).
KONTROLLFALT = ("tid", "handelse", "plats", "observerade", "signalement")

_TID = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


@dataclass(frozen=True)
class Belagg:
    """Ett källbelägg för en ankarhändelse: citat på en sida i ett dokument."""

    stem: str
    sida: int
    citat: str
    anteckning: str | None


@dataclass(frozen=True)
class Ankarhandelse:
    id: str
    namn: str
    ordning: int
    tid_fran: str
    tid_till: str
    beskrivning: str
    belagg: tuple[Belagg, ...] = ()


@dataclass(frozen=True)
class Nyckelperson:
    id: str
    namn: str
    alias: tuple[str, ...]


@dataclass(frozen=True)
class Urval:
    serier: tuple[str, ...]
    sokfragor: tuple[str, ...]
    stammar: tuple[str, ...]
    sidor: tuple[tuple[str, int], ...]
    max_sidor: int


@dataclass(frozen=True)
class OntologiConfig:
    schemaversion: int
    schema: dict
    handelser: tuple[Ankarhandelse, ...]
    nyckelpersoner: tuple[Nyckelperson, ...]
    urval: Urval
    platser: list[dict]
    tidsmarginaler: dict[str, tuple[int, int]] = field(default_factory=dict)
    # Den andra modellens prompttexter och svarsschema (kontroll.json).
    kontroll: dict = field(default_factory=dict)
    verify_version: int = 1

    @property
    def obelagda(self) -> tuple[str, ...]:
        """Id för ankarhändelser utan belägg, i filens ordning."""
        return tuple(h.id for h in self.handelser if not h.belagg)


def handelser_fingeravtryck(cfg: OntologiConfig) -> str:
    """sha256 över händelselistans id, namn och beskrivning, i filens ordning.

    Det är vad modellen klassar mot; tider och belägg ingår inte eftersom de inte
    når prompten. Ändras något här väljs redan extraherade sidor om automatiskt.
    """
    data = [[h.id, h.namn, h.beskrivning] for h in cfg.handelser]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode("utf-8")).hexdigest()


def _fel(fil: str, orsak: str) -> ValueError:
    return ValueError(f"{fil}: {orsak}")


def _las(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise _fel(path.name, "filen saknas") from None
    except json.JSONDecodeError as exc:
        raise _fel(path.name, f"ogiltig JSON ({exc})") from exc


def _objekt(fil: str, data: object, kravda: set[str], valfria: set[str] | None = None) -> dict:
    """Kräver ett objekt med exakt de kända nycklarna."""
    if not isinstance(data, dict):
        raise _fel(fil, "förväntade ett JSON-objekt")
    okanda = set(data) - kravda - (valfria or set())
    if okanda:
        raise _fel(fil, f"okänd nyckel: {sorted(okanda)[0]}")
    saknas = kravda - set(data)
    if saknas:
        raise _fel(fil, f"nyckeln saknas: {sorted(saknas)[0]}")
    return data


def _strang(fil: str, varde: object, namn: str) -> str:
    if not isinstance(varde, str) or not varde.strip():
        raise _fel(fil, f"{namn} måste vara en icke-tom sträng")
    return varde


def _strangar(fil: str, varde: object, namn: str) -> tuple[str, ...]:
    if not isinstance(varde, list) or not all(isinstance(x, str) and x.strip() for x in varde):
        raise _fel(fil, f"{namn} måste vara en lista med icke-tomma strängar")
    return tuple(varde)


def _tid(fil: str, varde: object, namn: str) -> str:
    if not isinstance(varde, str) or not _TID.match(varde):
        raise _fel(fil, f"{namn} måste vara på formen HH:MM (fick {varde!r})")
    return varde


def _belagg(fil: str, data: object, hid: str) -> tuple[Belagg, ...]:
    if not isinstance(data, list):
        raise _fel(fil, f"belagg måste vara en lista ({hid})")
    ut: list[Belagg] = []
    for rad in data:
        b = _objekt(fil, rad, {"stem", "sida", "citat"}, {"anteckning"})
        sida = b["sida"]
        if not isinstance(sida, int) or isinstance(sida, bool) or sida < 1:
            raise _fel(fil, f"sida i belägg måste vara ett heltal ≥ 1 ({hid}, fick {sida!r})")
        anteckning = b.get("anteckning")
        if anteckning is not None and not isinstance(anteckning, str):
            raise _fel(fil, f"anteckning i belägg måste vara en sträng eller null ({hid})")
        ut.append(
            Belagg(
                _strang(fil, b["stem"], f"stem i belägg ({hid})"),
                sida,
                _strang(fil, b["citat"], f"citat i belägg ({hid})"),
                anteckning,
            )
        )
    return tuple(ut)


def _handelser(fil: str, data: object) -> tuple[Ankarhandelse, ...]:
    rot = _objekt(fil, data, {"handelser"})
    lista = rot["handelser"]
    if not isinstance(lista, list) or not lista:
        raise _fel(fil, "handelser måste vara en icke-tom lista")
    ut: list[Ankarhandelse] = []
    sedda: set[str] = set()
    for rad in lista:
        h = _objekt(
            fil, rad, {"id", "namn", "ordning", "tid_fran", "tid_till", "beskrivning", "belagg"}
        )
        hid = _strang(fil, h["id"], "id")
        if hid in sedda:
            raise _fel(fil, f"dubblett-id: {hid}")
        sedda.add(hid)
        ordning = h["ordning"]
        if not isinstance(ordning, int) or isinstance(ordning, bool):
            raise _fel(fil, f"ordning måste vara ett heltal ({hid})")
        fran = _tid(fil, h["tid_fran"], f"tid_fran ({hid})")
        till = _tid(fil, h["tid_till"], f"tid_till ({hid})")
        if fran > till:
            raise _fel(fil, f"tid_fran {fran} är senare än tid_till {till} ({hid})")
        ut.append(
            Ankarhandelse(
                hid,
                _strang(fil, h["namn"], "namn"),
                ordning,
                fran,
                till,
                _strang(fil, h["beskrivning"], "beskrivning"),
                _belagg(fil, h["belagg"], hid),
            )
        )
    return tuple(ut)


def _nyckelpersoner(fil: str, data: object) -> tuple[Nyckelperson, ...]:
    rot = _objekt(fil, data, {"nyckelpersoner"})
    lista = rot["nyckelpersoner"]
    if not isinstance(lista, list) or not lista:
        raise _fel(fil, "nyckelpersoner måste vara en icke-tom lista")
    ut: list[Nyckelperson] = []
    sedda: set[str] = set()
    for rad in lista:
        p = _objekt(fil, rad, {"id", "namn", "alias"})
        pid = _strang(fil, p["id"], "id")
        if pid in sedda:
            raise _fel(fil, f"dubblett-id: {pid}")
        sedda.add(pid)
        ut.append(
            Nyckelperson(pid, _strang(fil, p["namn"], "namn"), _strangar(fil, p["alias"], "alias"))
        )
    return tuple(ut)


def _urval(fil: str, data: object) -> Urval:
    u = _objekt(fil, data, {"serier", "sokfragor", "stammar", "sidor", "max_sidor"})
    sidor_raw = u["sidor"]
    if not isinstance(sidor_raw, list):
        raise _fel(fil, "sidor måste vara en lista")
    sidor: list[tuple[str, int]] = []
    for s in sidor_raw:
        if (
            not isinstance(s, list)
            or len(s) != 2
            or not isinstance(s[0], str)
            or not isinstance(s[1], int)
            or isinstance(s[1], bool)
            or s[1] < 1
        ):
            raise _fel(fil, f"sidor ska vara [stam, sidnummer ≥ 1] (fick {s!r})")
        sidor.append((s[0], s[1]))
    mx = u["max_sidor"]
    if not isinstance(mx, int) or isinstance(mx, bool) or mx < 1:
        raise _fel(fil, f"max_sidor måste vara ett heltal ≥ 1 (fick {mx!r})")
    return Urval(
        _strangar(fil, u["serier"], "serier"),
        _strangar(fil, u["sokfragor"], "sokfragor"),
        _strangar(fil, u["stammar"], "stammar"),
        tuple(sidor),
        mx,
    )


def _heltal(varde: object) -> bool:
    return isinstance(varde, int) and not isinstance(varde, bool)


def _tidsmarginaler(fil: str, data: object) -> dict[str, tuple[int, int]]:
    """Minuter före/efter ankaret per närhet: exakt tre nycklar, 0 ≤ min ≤ max ≤ 240."""
    rot = _objekt(fil, data, {"marginaler"})
    m = rot["marginaler"]
    if not isinstance(m, dict):
        raise _fel(fil, "marginaler måste vara ett JSON-objekt")
    okanda = set(m) - set(MARGINAL_NYCKLAR)
    if okanda:
        raise _fel(fil, f"okänd marginal: {sorted(okanda)[0]}")
    ut: dict[str, tuple[int, int]] = {}
    for nyckel in MARGINAL_NYCKLAR:
        if nyckel not in m:
            raise _fel(fil, f"marginalen saknas: {nyckel}")
        v = m[nyckel]
        if not isinstance(v, list) or len(v) != 2 or not all(_heltal(x) for x in v):
            raise _fel(fil, f"{nyckel} måste vara [min, max] med heltal (fick {v!r})")
        if not 0 <= v[0] <= v[1] <= 240:
            raise _fel(fil, f"{nyckel} måste uppfylla 0 ≤ min ≤ max ≤ 240 (fick {v!r})")
        ut[nyckel] = (v[0], v[1])
    return ut


def _kontroll(fil: str, data: object) -> tuple[dict, int]:
    """Den andra modellens texter och schema; saknade nycklar ger ValueError."""
    k = _objekt(fil, data, {"verify_version", "system", "instruktion", "schema"})
    v = k["verify_version"]
    if not isinstance(v, int) or isinstance(v, bool) or v < 1:
        raise _fel(fil, f"verify_version måste vara ett positivt heltal (fick {v!r})")
    _strang(fil, k["system"], "system")
    _strang(fil, k["instruktion"], "instruktion")
    if not isinstance(k["schema"], dict):
        raise _fel(fil, "schema måste vara ett JSON-objekt")
    falt = k["schema"].get("falt")
    if not isinstance(falt, dict) or set(falt) != set(KONTROLLFALT):
        raise _fel(fil, f"schema.falt måste ha exakt fälten {', '.join(KONTROLLFALT)}")
    return k, v


def load_config(root: Path = ROOT) -> OntologiConfig:
    """Läser och validerar ontologins fyra filer samt kartans platser."""
    mapp = root / "data" / "ontologi"
    fil = "schema.json"
    sch = _objekt(fil, _las(mapp / fil), {"schemaversion", "schema"})
    version = sch["schemaversion"]
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise _fel(fil, f"schemaversion måste vara ett positivt heltal (fick {version!r})")
    if not isinstance(sch["schema"], dict):
        raise _fel(fil, "schema måste vara ett JSON-objekt")

    handelser = _handelser(HANDELSER_FIL, _las(mapp / HANDELSER_FIL))
    personer = _nyckelpersoner("nyckelpersoner.json", _las(mapp / "nyckelpersoner.json"))
    urval = _urval("urval.json", _las(mapp / "urval.json"))
    marginaler = _tidsmarginaler(MARGINAL_FIL, _las(mapp / MARGINAL_FIL))

    platser = _las(root / "data" / "karta" / "platser.json")
    if not isinstance(platser, list):
        raise _fel("platser.json", "förväntade en lista")
    kontroll, verify_version = _kontroll("kontroll.json", _las(mapp / "kontroll.json"))
    return OntologiConfig(version, sch["schema"], handelser, personer, urval, platser, marginaler,
                          kontroll=kontroll, verify_version=verify_version)
