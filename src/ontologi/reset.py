"""Operationen reset-mordnatten: töm mordnattens extraktion i grafen och state.db.

Rör aldrig dokumentlagret, händelser, belägg, kartplatser, nyckelpersoner eller
kunskapsgrafen — bara råextraktionerna, felräknarna och extraktionens grafnoder.
Grafen töms först; state.db töms bara om grafen lyckades, så att inget halvt
tömt läge (råsvar borta, noder kvar) kan uppstå.
"""
from __future__ import annotations

from contextlib import closing

import db as state_db
import errors_log
from ontologi.load_graph import reset_ontology_graph
from ontologi.run import Deps, _ctx, _neo4j_fel
from operations.exceptions import OperationFailed

_INGET_BORTTAGET = "Neo4j svarar inte — ingenting har tagits bort. Kör igen när Neo4j är igång."


def _avbryt(ctx, orsak: str) -> OperationFailed:
    """Logga varför grafen inte gick att nå och ge felet som avbryter körningen."""
    ctx.log(f"{orsak} — ingenting har tagits bort (varken grafen eller state.db).",
            level="error")
    errors_log.log_error("reset-mordnatten", "neo4j", orsak)
    return OperationFailed(_INGET_BORTTAGET)


def run_reset_mordnatten(*, uri: str, user: str, context=None,
                         deps: Deps | None = None) -> int:
    """Töm grafen och sedan state.db-tabellerna. Returnerar exitkod 0.

    Saknas lösenordet eller svarar inte Neo4j höjs ``OperationFailed`` innan
    något har tagits bort.
    """
    ctx = _ctx(context)
    deps = deps or Deps()
    password = deps.password()
    if not password:
        raise _avbryt(ctx, "Neo4j-lösenord saknas")
    try:
        with deps.driver_factory(uri, auth=(user, password)) as driver:
            driver.verify_connectivity()
            with driver.session() as session:
                antal = reset_ontology_graph(session)
    except _neo4j_fel() as exc:
        raise _avbryt(ctx, f"Grafen svarar inte ({type(exc).__name__}: {exc})") from exc
    for etikett, n in antal.items():
        ctx.log(f"Grafen: {n} {etikett} borttagna.")

    with closing(state_db.connect()) as conn:
        state_db.init_schema(conn)
        extraktioner, fel = state_db.clear_ontology_extractions(conn)
    ctx.log(f"state.db: {extraktioner} extraktioner och {fel} felräknare borttagna.")
    return 0
