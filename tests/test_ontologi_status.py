"""Statusvärdena bor bara i ``ontologi.status`` — inga spridda strängliteraler."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from ontologi import status

SRC = Path(__file__).resolve().parents[1] / "src"
_VARDEN = {status.OGRANSKAD, status.MASKINKONTROLLERAD, status.GODKAND,
           status.RATTAD, status.AVVISAD, status.INAKTUELL}
# Statusvärde inom citattecken i en Cypher-sträng, t.ex. ``o.status = 'ogranskad'``.
_CYPHER = re.compile("'(" + "|".join(sorted(_VARDEN)) + ")'")
# Vitlista: UI-etiketter där värdet visas för användaren, inte jämförs.
_VITLISTA: set[tuple[str, int]] = set()


def _traffar() -> list[str]:
    funna = []
    for path in sorted(SRC.rglob("*.py")):
        if path.name == "status.py" and path.parent.name == "ontologi":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            if node.value in _VARDEN or _CYPHER.search(node.value):
                rel = path.relative_to(SRC).as_posix()
                if (rel, node.lineno) not in _VITLISTA:
                    funna.append(f"{rel}:{node.lineno}: {node.value[:60]!r}")
    return funna


def test_no_status_literals_outside_status_module() -> None:
    assert _traffar() == []


def test_status_sets_are_consistent() -> None:
    assert {"ogranskad", "maskinkontrollerad", "godkänd", "rättad"} == status.AKTIVA
    assert {"godkänd", "rättad", "avvisad"} == status.MANSKLIGT_GRANSKADE
    assert {"godkänd", "rättad"} == status.MANSKLIGT_GODKANDA
    assert {"ogranskad", "maskinkontrollerad"} == status.OMEXTRAHERBARA
    assert status.MASKINKONTROLLERAD not in status.MANSKLIGT_GRANSKADE
