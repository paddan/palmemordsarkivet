"""Deterministiska regler för maskinkontrollen av mordnattens observationer.

Sex regler utan LLM (``utdrag``, ``motsagelse``, ``osakerhet``, ``tid``,
``plats``, ``maskad_roll``). Reglerna är rena funktioner över en observationsrad
från ``queries.fetch_observations``; en regel som faller stoppar inte kontrollen
utan ger människan ett skäl att visa i granskningen.

``osakerhet`` fäller regeln så fort den är icke-tom. Platsregistret
(``platser.json``) har inga alias i dag: bara namnet och dess delar vid " / "
räknas, så förkortningar i utdraget går till mänsklig granskning. Namnen
jämförs som hela ord.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ontologi.extraction import _ord_finns, normalize_text

REGLER = ("utdrag", "motsagelse", "osakerhet", "tid", "plats", "maskad_roll")

_TID_RE = re.compile(r"^\s*(\d{1,2})[.:]?(\d{2})")


@dataclass(frozen=True)
class RuleResult:
    regel: str
    ok: bool
    skal: str


def _tid_monster(tid: object) -> re.Pattern[str] | None:
    """Mönster för ett klockslag ``HH:MM`` (lagras som sträng "HH:MM").

    Godkända former: ``23.21``/``23:21`` (även med sekunder, ``23.21.30``) och
    ``kl 2321``/``kl. 23 21`` (utan skiljetecken eller med blanksteg krävs
    ``kl``). Träffar inne i datum (``1986.02.28``) och längre siffror räknas inte.
    """
    if not isinstance(tid, str):
        return None
    m = _TID_RE.match(tid)
    if not m:
        return None
    timme, minut = int(m.group(1)), m.group(2)
    h = rf"0?{timme}"
    framfor = r"(?<![\d.:])"
    efter = r"(?!\d)(?![.:]\d{4})"
    med_tecken = rf"{framfor}{h}[.:]{minut}{efter}"
    med_kl = rf"\bkl\.?\s*{h}\s?[.:]?\s?{minut}{efter}"
    return re.compile(f"(?:{med_kl})|(?:{med_tecken})")


def _tid_regel(row: dict, utdrag: str) -> RuleResult:
    """Tiden måste stå i utdraget; en tid någon annanstans på sidan räcker inte."""
    tider = [t for t in (row.get("tid_fran"), row.get("tid_till")) if t]
    if not tider:
        return RuleResult("tid", True, "ingen tid")
    text = utdrag.lower()
    for tid in tider:
        monster = _tid_monster(tid)
        if monster is None:
            return RuleResult("tid", False, f"tiden {tid!r} kunde inte tolkas som klockslag")
        if not monster.search(text):
            return RuleResult("tid", False, f"tiden {tid} står inte i utdraget")
    return RuleResult("tid", True, "tiden finns i utdraget")


def _plats_namn(plats: dict, platser: list[dict]) -> set[str]:
    """Platsens namn, namndelar vid snedstreck och alias ur registret.

    ``platser.json`` har bara ``name`` (delar vid " / " fungerar som alias);
    en post får också ha en lista ``alias``.
    """
    namn = {plats.get("namn") or ""}
    for p in platser:
        if p.get("name") == plats.get("namn"):
            namn.add(p["name"])
            namn.update(a for a in p.get("alias", []) if isinstance(a, str))
    delar: set[str] = set()
    for n in namn:
        delar.update(d.strip() for d in n.split("/"))
    return {normalize_text(n) for n in namn | delar if n.strip()}


def _plats_regel(row: dict, utdrag_norm: str, platser: list[dict]) -> RuleResult:
    plats = row.get("plats")
    if not plats or not plats.get("namn"):
        return RuleResult("plats", True, "ingen plats")
    namn = _plats_namn(plats, platser)
    if any(_ord_finns(n, utdrag_norm) for n in namn):
        return RuleResult("plats", True, "platsnamn eller alias står i utdraget")
    return RuleResult("plats", False, f"platsen {plats['namn']!r} (eller alias) står inte i utdraget")


def check_rules(
    row: dict, page_text: str, contradictions: list[dict], platser: list[dict]
) -> list[RuleResult]:
    """Kör de sex reglerna och ger ett resultat per regel i fast ordning.

    Ett vittne som inläsningen märkt som osäkert ger dessutom ``osakert_vittne``, så att
    observationen går till människan och aldrig blir maskinkontrollerad.
    """
    utdrag = row.get("utdrag") or ""
    utdrag_norm = normalize_text(utdrag)
    sida_norm = normalize_text(page_text)
    oid = row.get("id")

    res: list[RuleResult] = []
    pa_sidan = bool(utdrag_norm) and utdrag_norm in sida_norm
    res.append(
        RuleResult("utdrag", pa_sidan, "utdraget står på sidan" if pa_sidan else "utdraget saknas på sidan")
    )

    mot = [c for c in contradictions if oid in (c.get("a"), c.get("b"))]
    res.append(
        RuleResult(
            "motsagelse",
            not mot,
            "ingen motsägelse" if not mot else f"ingår i motsägelse: {mot[0].get('skal', '')}",
        )
    )

    osak = (row.get("osakerhet") or "").strip()
    res.append(RuleResult("osakerhet", not osak, "ingen osäkerhet markerad" if not osak else f"osäkerhet: {osak}"))

    res.append(_tid_regel(row, utdrag))
    res.append(_plats_regel(row, utdrag_norm, platser))

    vittne = row.get("vittne") or {}
    roll = vittne.get("roll")
    if vittne.get("typ") == "maskad" and roll and not _ord_finns(normalize_text(roll), sida_norm):
        res.append(RuleResult("maskad_roll", False, f"maskerat vittnes roll {roll!r} saknas på sidan"))
    else:
        res.append(RuleResult("maskad_roll", True, "ingen maskerad roll att kontrollera"))
    if vittne.get("osakert"):
        res.append(RuleResult("osakert_vittne", False, "dokumentets titel nämner någon annan än vittnet"))
    return res


def rules_pass(results: list[RuleResult]) -> bool:
    """Sant när alla regler gick igenom."""
    return all(r.ok for r in results)
