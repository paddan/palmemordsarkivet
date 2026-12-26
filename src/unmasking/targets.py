"""Hitta [MASKAD]-mål i gällande sidtext och välj vilka som ska undersökas."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ontologi.sidtext import split_pages
from redactions import MASK_TOKEN

CONTEXT_CHARS = 400
_MASK_RE = re.compile(re.escape(MASK_TOKEN))


def _int_value(value: object) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value)
    raise TypeError("väntade ett heltal")


def page_hash(page_text: str) -> str:
    """sha256-hex över exakt sidtext; ändrad sida ger nytt mål."""
    return hashlib.sha256(page_text.encode("utf-8")).hexdigest()


def discover_targets(text_dir: Path) -> list[dict[str, Any]]:
    """Hitta alla [MASKAD] i ``*.txt`` under ``text_dir``.

    Sidorna delas som i ingest (``\\f``); varje mål får 0-baserat ``mask_index``
    per sida och ett sammanhang på högst ``CONTEXT_CHARS`` tecken före/efter.
    """
    targets: list[dict[str, Any]] = []
    root = Path(text_dir)
    if not root.is_dir():
        return targets
    for path in sorted(root.glob("*.txt")):
        text = path.read_text(encoding="utf-8", errors="replace")
        for page_num, page in enumerate(split_pages(text), start=1):
            digest = page_hash(page)
            for mask_index, match in enumerate(_MASK_RE.finditer(page)):
                targets.append({
                    "pdf_stem": path.stem,
                    "page_num": page_num,
                    "mask_index": mask_index,
                    "page_hash": digest,
                    "context_before": page[max(0, match.start() - CONTEXT_CHARS):match.start()],
                    "context_after": page[match.end():match.end() + CONTEXT_CHARS],
                })
    return targets


def target_fingerprint(
    target: Mapping[str, object], *, profile: str, model: str, prompt_version: int
) -> str:
    """Fingeravtryck för (sidhash, profil, modell, promptversion)."""
    raw = "\x1f".join((
        str(target.get("page_hash") or ""),
        str(profile or ""),
        str(model or ""),
        str(int(prompt_version)),
    ))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def select_targets(
    targets: Sequence[Mapping[str, object]],
    *,
    fingerprints: Mapping[int, str],
    latest_results: Mapping[int, Mapping[str, object]],
    error_counts: Mapping[int, int],
    limit: int,
    pdf_stem: str = "",
    force: bool = False,
) -> tuple[list[Mapping[str, object]], dict[str, int]]:
    """Välj mål som återstår att behandla, deterministiskt i insorterad ordning.

    Hoppar över mål med färdigt resultat för samma fingeravtryck och mål som
    failat två gånger med samma fingeravtryck (tills ``force``). ``limit=0``
    betyder alla valda.
    """
    skipped = {"dokumentfilter": 0, "redan_behandlade": 0, "upprepade_fel": 0}
    selected: list[Mapping[str, object]] = []
    for target in targets:
        if pdf_stem and str(target.get("pdf_stem") or "") != pdf_stem:
            skipped["dokumentfilter"] += 1
            continue
        if not force:
            target_id = _int_value(target.get("id"))
            result = latest_results.get(target_id)
            fingerprint = fingerprints.get(target_id, "")
            if (
                result is not None
                and str(result.get("fingerprint") or "") == fingerprint
            ):
                status = str(result.get("status") or "")
                if status in {"forslag", "inga_forslag"}:
                    skipped["redan_behandlade"] += 1
                    continue
                if status == "fel" and int(error_counts.get(target_id, 0)) >= 2:
                    skipped["upprepade_fel"] += 1
                    continue
        selected.append(target)
    if limit > 0:
        selected = selected[:limit]
    return selected, skipped