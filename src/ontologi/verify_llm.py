"""Den andra modellen: prompt, tolkning och validering av kontrollsvaret.

Modellen bedömer en observations fält (tid, händelse, plats, observerade,
signalement) mot källsidan. Allt den påstår kontrolleras: ett citat som inte
står på sidan gör fältet till ``kan_inte_avgöra``, och ett förslag med okänt id
eller ogiltigt klockslag släpps.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

import web_log
from ontologi.config import _TID, KONTROLLFALT, OntologiConfig
from ontologi.extraction import _json_objekt, _ord_finns, normalize_text
from ontologi.llm import LlmPageError
from ontologi.load_graph import slug

log = web_log.get_logger("ontologi.verify_llm")

FALT = KONTROLLFALT
UTFALL = ("stämmer", "stämmer_inte", "kan_inte_avgöra")
FORSLAGSFALT = ("tid", "handelse", "plats")


def normalize_model(model: str) -> str:
    """Modellnamn utan leverantörsprefix (allt till och med sista ``/``), gemener."""
    return model.rsplit("/", 1)[-1].strip().lower()


def same_model(a: str, b: str) -> bool:
    """Sant när två modellnamn pekar på samma modell."""
    return normalize_model(a) == normalize_model(b)


def place_catalog(cfg: OntologiConfig) -> dict[str, str]:
    """Platsregistrets id -> namn, med samma id som grafens ``Kartplats``."""
    ut: dict[str, str] = {}
    for plats in cfg.platser:
        namn = plats.get("name") if isinstance(plats, dict) else None
        if isinstance(namn, str) and slug(namn):
            ut.setdefault(slug(namn), namn)
    return ut


@dataclass(frozen=True)
class Verdict:
    falt: dict[str, dict]
    alla_stammer: bool
    forslag: dict[str, str]


def observation_payload(row: dict) -> dict:
    """Det modellen får se av en observationsrad (uttrycklig tillåtelselista).

    Interna id:n, status, granskningstid, vittnen, stam och kandidatkopplingar
    skickas aldrig.
    """
    def namn(d: object) -> dict | None:
        if not isinstance(d, dict):
            return None
        return {"id": d.get("id"), "namn": d.get("namn")}

    personer = []
    for p in row.get("observerade") or []:
        if not isinstance(p, dict):
            continue
        personer.append({
            "beskrivning": p.get("beskrivning"),
            "signalement": [
                {k: s.get(k) for k in ("typ", "varde_text", "min", "max", "enhet")}
                for s in p.get("signalement") or [] if isinstance(s, dict)],
        })
    relation = row.get("relation")
    return {"utdrag": row.get("utdrag"), "tid_typ": row.get("tid_typ"),
            "tid_fran": row.get("tid_fran"), "tid_till": row.get("tid_till"),
            "tid_text": row.get("tid_text"),
            # Tidsmodellen (schema v2): en relativ tid är modellens tolkning och ska
            # också bedömas; den härledda tiden skickas aldrig (den är inte en källuppgift).
            "relation": {k: relation.get(k) for k in ("riktning", "narhet", "ankare")}
            if isinstance(relation, dict) else None,
            "handelse": namn(row.get("handelse")), "plats": namn(row.get("plats")),
            "observerade": personer}


def build_prompt(row: dict, page_text: str, cfg: OntologiConfig) -> str:
    """Användarprompt: instruktion, händelse- och platskataloger, schema, observation och sida."""
    kontroll = cfg.kontroll
    handelser = "\n".join(f"- {h.id}: {h.namn}" for h in cfg.handelser)
    platser = "\n".join(f"- {pid}: {namn}" for pid, namn in place_catalog(cfg).items())
    observation = json.dumps(observation_payload(row), ensure_ascii=False)
    return (
        f"{kontroll.get('instruktion', '')}\n\n"
        f"Händelser (använd id i förslag för handelse):\n{handelser}\n\n"
        f"Platser (använd id i förslag för plats):\n{platser}\n\n"
        "Svarsschema. Svaret måste följa det exakt: ett JSON-objekt med nyckeln falt "
        "och alla fem fälten.\n"
        f"{json.dumps(kontroll.get('schema', {}), ensure_ascii=False)}\n\n"
        f"Observation att kontrollera:\n{observation}\n\n"
        f"Sidtext:\n{page_text}"
    )


def _forslag(falt: str, varde: object, cfg: OntologiConfig) -> str | None:
    """Ett förslag som klarar sin kontroll, annars None (och släpps)."""
    if not isinstance(varde, str) or not varde.strip():
        return None
    v = varde.strip()
    if falt == "tid":
        return v if _TID.match(v) else None
    if falt == "handelse":
        return v if any(h.id == v for h in cfg.handelser) else None
    if falt == "plats":
        return v if v in place_catalog(cfg) else None
    return None


def parse_verdict(text: str, page_text: str, cfg: OntologiConfig) -> Verdict:
    """Tolkar och kontrollerar modellens svar; ``LlmPageError`` vid ogiltig JSON/schema."""
    try:
        obj = _json_objekt(text)
    except ValueError as exc:
        raise LlmPageError(f"ogiltig JSON i kontrollsvaret: {exc}") from exc
    falt_raw = obj.get("falt") if isinstance(obj, dict) else None
    if not isinstance(falt_raw, dict) or set(falt_raw) != set(FALT):
        raise LlmPageError("kontrollsvaret saknar nyckeln falt med exakt de fem fälten")
    sida = normalize_text(page_text)
    falt: dict[str, dict] = {}
    forslag: dict[str, str] = {}
    for namn in FALT:
        f = falt_raw[namn]
        if not isinstance(f, dict) or f.get("utfall") not in UTFALL:
            raise LlmPageError(f"fältet {namn}: ogiltigt utfall")
        motivering, citat = f.get("motivering", ""), f.get("citat", "")
        if not isinstance(motivering, str) or not isinstance(citat, str):
            raise LlmPageError(f"fältet {namn}: motivering och citat måste vara text")
        utfall = f["utfall"]
        if utfall != "kan_inte_avgöra":
            norm = normalize_text(citat)
            if not _ord_finns(norm, sida):
                log.debug("fältet %s: citatet står inte på sidan, blir kan_inte_avgöra", namn)
                motivering = f"{motivering} [citatet fanns inte på sidan]".strip()
                utfall = "kan_inte_avgöra"
        fs = None
        if utfall == "stämmer_inte" and namn in FORSLAGSFALT:
            fs = _forslag(namn, f.get("forslag"), cfg)
            if fs is None and f.get("forslag") not in (None, ""):
                log.debug("fältet %s: förslaget %r släpptes (okänt id eller ogiltigt värde)",
                          namn, f.get("forslag"))
        if fs is not None:
            forslag[namn] = fs
        falt[namn] = {"utfall": utfall, "motivering": motivering, "citat": citat,
                      "forslag": fs}
    return Verdict(falt, all(v["utfall"] == "stämmer" for v in falt.values()), forslag)
