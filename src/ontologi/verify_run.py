"""Operationen ``verify-mordnatten``: regler + en andra modell → SQLite → Neo4j.

Flödet liknar ``run.py``: profilen löses före all LLM-kontakt, urvalet läser
``ogranskad`` ur grafen, varje svar sparas i ``ontology_verifications`` direkt
(SQLite är den beständiga kopian) och statusen projiceras till grafen efteråt.
Är grafen nere ligger raderna kvar och körningen lyckas med en varning;
``--load-only`` projicerar dem senare. Ett avklippt eller ogiltigt svar sparas
aldrig utan räknas i en felräknare (tak två försök). Nycklar och hela sidtexter
loggas aldrig.
"""
from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import db as state_db
import errors_log
from graph import viz
from ontologi import llm as _llm
from ontologi import queries, status, verify_graph, verify_llm, verify_quality, verify_rules
from ontologi.config import OntologiConfig, load_config
from ontologi.extraction import text_hash
from ontologi.run import _ctx as _make_ctx
from ontologi.run import _default_driver, _neo4j_fel, _page_texts, _resolve_profile
from operations.exceptions import OperationCancelled, OperationFailed

MAX_FORSOK = 2
_PROMPT_TOKEN = 1200
_SVAR_TOKEN = 700
_GRAF_NERE = "Grafen svarar inte — kör igen med --load-only när Neo4j är igång."
_TILL_GRANSKNING = "till_granskning"


@dataclass
class Deps:
    """Utbytbara beroenden; standardvärdena är de riktiga."""

    llm: Callable[[str, str, dict], Awaitable[tuple[str, dict]]] = _llm.call_page
    driver_factory: Callable[..., Any] = _default_driver
    password: Callable[[], str | None] = viz.resolve_password
    load_config: Callable[[], OntologiConfig] = load_config
    project: Callable[[Any, list[dict]], int] = verify_graph.project
    revert: Callable[[Any, list[str]], int] = verify_graph.revert
    fetch_observations: Callable[[Any], list[dict]] = queries.fetch_observations
    fetch_statuses: Callable[[Any, list[str]], dict[str, str]] = verify_quality.fetch_statuses


@dataclass
class _Resultat:
    sparade: list[str] = field(default_factory=list)
    utfall: Counter = field(default_factory=Counter)
    kostnad: float = 0.0
    kostnad_okand: bool = False
    misslyckade: int = 0
    fatal: str | None = None
    avbruten: OperationCancelled | None = None


@dataclass
class _Kandidat:
    rad: dict
    text: str
    extraktionsmodell: str


def _pris(llm_cfg: dict, usage: dict) -> float | None:
    """Kostnad i USD ur profilens priser (per 1M token), annars None."""
    p = llm_cfg.get("prices") or {}
    if "input" not in p or "output" not in p:
        return None
    return float((usage.get("input_tokens") or 0) * p["input"]
                 + (usage.get("output_tokens") or 0) * p["output"]) / 1_000_000


def _driver(deps: Deps, uri: str, user: str):
    """Öppna drivern; ``OperationFailed`` om lösenord saknas."""
    password = deps.password()
    if not password:
        raise OperationFailed("Neo4j-lösenord saknas. " + _GRAF_NERE)
    return deps.driver_factory(uri, auth=(user, password))


def _las_graf(deps: Deps, uri: str, user: str, draws: list[dict]
              ) -> tuple[list[dict], dict[str, str]]:
    """Observationer och statusar för de dragna; grafen måste svara för urvalet."""
    try:
        with _driver(deps, uri, user) as driver:
            driver.verify_connectivity()
            with driver.session() as session:
                rader = deps.fetch_observations(session)
                statusar = deps.fetch_statuses(
                    session, [d["observation_id"] for d in draws])
    except _neo4j_fel() as exc:
        raise OperationFailed(f"Observationerna kan inte läsas: {_GRAF_NERE} "
                              f"({type(exc).__name__})") from exc
    return rader, statusar


def _projicera(rader: list[dict], deps: Deps, uri: str, user: str, ctx) -> bool:
    """Projicera sparade kontroller; False (med varning) om grafen inte svarar."""
    if not rader:
        return True
    password = deps.password()
    if not password:
        ctx.log("Neo4j-lösenord saknas. " + _GRAF_NERE, level="warning")
        return False
    try:
        with deps.driver_factory(uri, auth=(user, password)) as driver:
            driver.verify_connectivity()
            with driver.session() as session:
                n = deps.project(session, rader)
    except _neo4j_fel() as exc:
        ctx.log(f"{_GRAF_NERE} ({type(exc).__name__})", level="warning")
        return False
    ctx.log(f"projicerade {n} av {len(rader)} maskinkontrollerade observationer",
            level="info" if n else "debug")
    return True


def _gallande(version: int, ids: set[str] | None = None) -> list[dict]:
    """Ej återkallade kontroller med utfallet maskinkontrollerad för versionen.

    Bara en version projiceras: en äldre som sade ``maskinkontrollerad`` får inte
    överstyra en nyare (samma regel som ``run._project``).
    """
    with closing(state_db.connect()) as conn:
        state_db.init_schema(conn)
        alla = state_db.list_ontology_verifications(conn)
    return [r for r in alla
            if r["outcome"] == status.MASKINKONTROLLERAD and not r["revoked_at"]
            and r["verify_version"] == version
            and (ids is None or r["observation_id"] in ids)]


def _urval(rader: list[dict], texter: dict[str, list[str]], cfg: OntologiConfig,
           *, force: bool, ctx) -> tuple[list[_Kandidat], Counter]:
    """Kandidater och antal bortvalda per skäl (debugrad per bortvald post)."""
    with closing(state_db.connect()) as conn:
        state_db.init_schema(conn)
        extraktioner = {(r["pdf_stem"], r["sida"]): r
                        for r in state_db.list_ontology_extractions(conn)}
        klara = state_db.verified_observation_ids(conn, cfg.verify_version)
        fel = state_db.list_verification_failures(conn)
    skal: Counter = Counter()
    valda: list[_Kandidat] = []
    for r in sorted(rader, key=lambda x: x["id"]):
        if r.get("status") != status.OGRANSKAD:
            continue
        oid = r["id"]
        try:
            text = texter[r["stem"]][int(r["sida"]) - 1]
        except (KeyError, IndexError):
            text = None
        ex = extraktioner.get((r["stem"], r["sida"]))
        if text is None or ex is None or ex["text_hash"] != text_hash(text):
            skal["ändrad text"] += 1
            ctx.log(f"hoppar {oid}: sidtexten saknas eller har ändrats sedan extraktionen",
                    level="debug")
        elif oid in klara and not force:
            skal["redan kontrollerad"] += 1
            ctx.log(f"hoppar {oid}: redan kontrollerad (version {cfg.verify_version})",
                    level="debug")
        elif fel.get((oid, cfg.verify_version), {}).get("attempts", 0) >= MAX_FORSOK:
            skal["felräknartak"] += 1
            ctx.log(f"hoppar {oid}: {MAX_FORSOK} misslyckade försök", level="debug")
        else:
            valda.append(_Kandidat(r, text, ex["model"] or ""))
    return valda, skal


def _utan_samma_modell(valda: list[_Kandidat], modell: str, skal: Counter,
                       ctx) -> list[_Kandidat]:
    """Ta bort poster som modellen själv extraherade; fel om inget blir kvar."""
    kvar = [k for k in valda if not verify_llm.same_model(k.extraktionsmodell, modell)]
    if valda and not kvar:
        raise OperationFailed(
            f"Kontrollmodellen är samma som extraktionsmodellen ({modell!r}) för alla "
            f"{len(valda)} kandidater — välj en annan profil.")
    if len(valda) != len(kvar):
        skal["samma modell"] = len(valda) - len(kvar)
        for k in valda:
            if k not in kvar:
                ctx.log(f"hoppar {k.rad['id']}: samma modell ({modell!r}) extraherade posten",
                        level="debug")
        ctx.log(f"{skal['samma modell']} observationer hoppades över: samma modell "
                "extraherade dem.", level="warning")
    return kvar


def _beslut(regler: list[verify_rules.RuleResult], verdict: verify_llm.Verdict,
            sparrad: bool, andel: float) -> tuple[str, str]:
    """Utfall och skäl: maskinkontrollerad bara om allt håller och inte spärrad."""
    skal: list[str] = []
    fel_regler = [r.regel for r in regler if not r.ok]
    if fel_regler:
        skal.append("regler: " + ", ".join(fel_regler))
    fel_falt = [f for f, v in verdict.falt.items() if v["utfall"] != "stämmer"]
    if fel_falt:
        skal.append("fält: " + ", ".join(fel_falt))
    if sparrad:
        skal.append(f"spärrad: felandel {andel * 100:.0f} %")
    return (_TILL_GRANSKNING if skal else status.MASKINKONTROLLERAD), "; ".join(skal)


async def _kontrollera(kandidater: list[_Kandidat], cfg: OntologiConfig, llm_cfg: dict,
                       profil: str, deps: Deps, jobs: int, sparrad: bool, andel: float,
                       motsagelser: list[dict], conn, ctx) -> _Resultat:
    res = _Resultat()
    sem = asyncio.Semaphore(max(1, jobs))
    totalt, klara = len(kandidater), 0
    modell = llm_cfg.get("model") or ""
    system = cfg.kontroll.get("system", "")
    ctx.progress(0, totalt, f"Kontroll 0/{totalt} observationer")

    async def en(k: _Kandidat) -> None:
        nonlocal klara
        async with sem:
            if res.fatal or res.avbruten:
                return
            try:
                ctx.check_cancelled()
            except OperationCancelled as exc:
                res.avbruten = exc
                return
            oid = k.rad["id"]
            try:
                regler = verify_rules.check_rules(k.rad, k.text, motsagelser, cfg.platser)
                raw, usage = await deps.llm(
                    verify_llm.build_prompt(k.rad, k.text, cfg), system, llm_cfg)
                verdict = verify_llm.parse_verdict(raw, k.text, cfg)
                utfall, skal = _beslut(regler, verdict, sparrad, andel)
                kostnad = _pris(llm_cfg, usage)
                state_db.upsert_ontology_verification(conn, {
                    "observation_id": oid, "pdf_stem": k.rad["stem"],
                    "sida": int(k.rad["sida"]), "text_hash": text_hash(k.text),
                    "extraction_schemaversion": cfg.schemaversion,
                    "verify_version": cfg.verify_version, "profile": profil,
                    "model": modell,
                    "rules": {r.regel: {"ok": r.ok, "skal": r.skal} for r in regler},
                    "verdict": {"falt": verdict.falt, "alla_stammer": verdict.alla_stammer,
                                "forslag": verdict.forslag},
                    "outcome": utfall, "reasons": skal, "cost_usd": kostnad,
                })
                state_db.clear_verification_failure(conn, oid, cfg.verify_version)
            except _llm.LlmFatal as exc:
                res.fatal = res.fatal or str(exc)
                ctx.log(f"{oid}: {exc} — inga fler anrop.", level="error")
                errors_log.log_error("verify-mordnatten", oid, f"{exc} — inga fler anrop")
            except _llm.LlmPageError as exc:
                res.misslyckade += 1
                forsok = state_db.record_verification_failure(
                    conn, oid, cfg.verify_version, modell, str(exc))
                ctx.log(f"{oid}: {exc} (försök {forsok})", level="warning")
                errors_log.log_error("verify-mordnatten", oid, str(exc))
            except Exception as exc:  # noqa: BLE001 — ett postfel ska inte fälla körningen
                res.misslyckade += 1
                orsak = f"oväntat fel {type(exc).__name__}: {exc}"
                try:
                    state_db.record_verification_failure(
                        conn, oid, cfg.verify_version, modell, orsak)
                except Exception as exc2:  # noqa: BLE001 — t.ex. låst SQLite
                    sek = f"kunde inte spara felräknaren: {type(exc2).__name__}: {exc2}"
                    ctx.log(f"{oid}: {sek}", level="warning")
                    errors_log.log_error("verify-mordnatten", oid, sek)
                ctx.log(f"{oid}: {orsak}", level="error")
                errors_log.log_error("verify-mordnatten", oid, orsak)
            else:
                res.sparade.append(oid)
                res.utfall[utfall] += 1
                if kostnad is None:
                    res.kostnad_okand = True
                else:
                    res.kostnad += kostnad
                ctx.log(f"{oid}: {utfall}" + (f" ({skal})" if skal else ""), level="debug")
            klara += 1
            ctx.progress(klara, totalt, f"Kontroll {klara}/{totalt} observationer "
                         f"({klara * 100 // totalt} %) · {res.misslyckade} misslyckade")

    await asyncio.gather(*(en(k) for k in kandidater))
    return res


def _uppskatta(kandidater: list[_Kandidat], llm_cfg: dict) -> str:
    p = llm_cfg.get("prices") or {}
    if "input" not in p or "output" not in p:
        return "kostnad okänd"
    summa = sum((len(k.text) / 4 + _PROMPT_TOKEN) * p["input"] / 1_000_000
                + _SVAR_TOKEN * p["output"] / 1_000_000 for k in kandidater)
    return f"uppskattad kostnad ${summa:.2f}"


def _aterkalla(model: str, version: int, deps: Deps, uri: str, user: str, ctx) -> int:
    """Återkalla en modells kontroller i state.db och återställ dem i grafen."""
    # Grafen återställs först och med alla maskinkontrollerade rader, även redan
    # återkallade, så att ett avbrutet försök kan upprepas (idempotent).
    with closing(state_db.connect()) as conn:
        state_db.init_schema(conn)
        ids = sorted({r["observation_id"] for r in
                      state_db.list_ontology_verifications(conn, include_revoked=True)
                      if r["model"] == model and r["verify_version"] == version
                      and r["outcome"] == status.MASKINKONTROLLERAD})
    ctx.log(f"Återkallar {len(ids)} kontroller från modellen {model!r} (version {version}).",
            level="debug")
    if ids:
        try:
            with _driver(deps, uri, user) as driver:
                driver.verify_connectivity()
                with driver.session() as session:
                    n = deps.revert(session, ids)
        except _neo4j_fel() as exc:
            raise OperationFailed(
                f"Återkallningen avbröts, inget ändrades i state.db: {_GRAF_NERE} "
                f"({type(exc).__name__})") from exc
        ctx.log(f"Återställde {n} observationer till ogranskad i grafen.")
    with closing(state_db.connect()) as conn:
        state_db.init_schema(conn)
        revoked = state_db.revoke_verifications(conn, model, version)
    ctx.log(f"Återkallade {len(revoked)} kontroller i state.db.")
    return 0


def run_verify_mordnatten(
    *, profile: str, max_observations: int, dry_run: bool, force: bool, load_only: bool,
    revert: bool, model: str, verify_version: int | None, max_error_rate: float,
    min_judged: int, jobs: int, uri: str, user: str, text_dir: Path, context=None,
    deps: Deps | None = None,
) -> int:
    """Maskinkontrollera ogranskade observationer. Returnerar exitkod."""
    ctx = _make_ctx(context)
    deps = deps or Deps()
    if jobs < 1:
        raise OperationFailed("Antalet parallella anrop måste vara minst 1.")
    if max_observations < 0:
        raise OperationFailed("Max antal observationer får inte vara negativt.")
    try:
        cfg = deps.load_config()
    except ValueError as exc:
        raise OperationFailed(f"Ontologins konfiguration är ogiltig: {exc}") from exc
    if verify_version is not None and verify_version != cfg.verify_version and not revert:
        raise OperationFailed(
            f"Kontrollversionen är {cfg.verify_version}, inte {verify_version}.")
    version = verify_version if verify_version is not None else cfg.verify_version

    if revert:
        if not model:
            raise OperationFailed("--revert kräver --model.")
        return _aterkalla(model, version, deps, uri, user, ctx)
    if load_only:
        rader = _gallande(version)
        ctx.log(f"Bara projektion: {len(rader)} maskinkontrollerade kontroller i state.db.")
        _projicera(rader, deps, uri, user, ctx)
        return 0

    profil: str = ""
    llm_cfg: dict = {}
    try:
        profil, llm_cfg = _resolve_profile(profile)
    except OperationFailed as exc:
        if not dry_run:
            raise
        ctx.log(f"Torrkörning: {exc}", level="warning")
    modell = llm_cfg.get("model") or ""

    with closing(state_db.connect()) as conn:
        state_db.init_schema(conn)
        draws = state_db.list_sample_draws(conn)
    rader, statusar = _las_graf(deps, uri, user, draws)
    rates = verify_quality.error_rates(draws, statusar)
    sparrade = verify_quality.blocked(rates, max_error_rate=max_error_rate,
                                      min_judged=min_judged)
    stammar = {r["stem"] for r in rader if r.get("status") == status.OGRANSKAD}
    texter = _page_texts(stammar, Path(text_dir), ctx)
    kandidater, skal = _urval(rader, texter, cfg, force=force, ctx=ctx)
    if modell:
        kandidater = _utan_samma_modell(kandidater, modell, skal, ctx)
    if max_observations > 0:
        kandidater = kandidater[:max_observations]

    nyckel = (modell, cfg.verify_version)
    andel = rates.get(nyckel, {}).get("andel", 0.0)
    if sparrade:
        ctx.log(f"Spärrade kombinationer (modell, version): {sorted(sparrade)} — "
                "nya kontroller får utfallet till_granskning.", level="warning")
    if dry_run:
        ctx.log(f"Torrkörning: {len(kandidater)} observationer valda; bortvalda: "
                + (", ".join(f"{k} {v}" for k, v in skal.items()) or "inga") + ".")
        ctx.log(f"Torrkörning: {_uppskatta(kandidater, llm_cfg)}. Ingenting skrivs.")
        return 0

    ctx.log(f"Kontrollerar {len(kandidater)} observationer med profilen {profil!r} "
            f"({modell}), {jobs} parallella anrop.")
    motsagelser = queries.find_contradictions(rader, cfg)
    with closing(state_db.connect()) as conn:
        state_db.init_schema(conn)
        res = asyncio.run(_kontrollera(
            kandidater, cfg, llm_cfg, profil, deps, jobs, nyckel in sparrade, andel,
            motsagelser, conn, ctx))

    pc = ctx.without_cancellation() if res.avbruten else ctx
    # Alla gällande maskinkontrollerade rader, inte bara körningens: en tidigare
    # körning som dog före projektionen tas igen här (projektionen är idempotent).
    _projicera(_gallande(cfg.verify_version), deps, uri, user, pc)
    kostnad = "kostnad okänd" if res.kostnad_okand else f"${res.kostnad:.4f}"
    ctx.log(f"Maskinkontroll: {len(res.sparade)} sparade "
            f"({', '.join(f'{k} {v}' for k, v in res.utfall.items()) or 'inga'}), "
            f"{res.misslyckade} misslyckade, {kostnad}; bortvalda: "
            f"{dict(skal) or 'inga'}; spärrade: {sorted(sparrade) or 'inga'}.")
    if res.misslyckade:
        ctx.log(f"{res.misslyckade} observationer misslyckades och tas om vid nästa körning.",
                level="warning")
    if res.avbruten:
        raise res.avbruten
    if res.fatal:
        raise OperationFailed(f"LLM-tjänsten avbröt körningen: {res.fatal}. "
                              f"{len(res.sparade)} kontroller sparades och projicerades.")
    return 1 if res.misslyckade and not res.sparade else 0
