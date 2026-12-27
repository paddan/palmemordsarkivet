"""Troliga felstavningar i den OCR-lästa texten, som hjälp för sökningen.

Texten ändras aldrig: i ett prov 2026-12-25 var ungefär vart tionde förslag fel eller
tveksamt ("vagnet" blev "vapnet"), och det kan ändra ett vittnesmål. Förslagen används
därför bara för att hitta fler sidor, och visas i läsvyn som just förslag.

Ett ord får ett förslag när det saknas i ordlistan, är ovanligt i arkivet och har ett enda
vanligt ord en bokstav bort. Namn, datum och nummer rörs inte.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path
from typing import Any

from page_quality import LANGUAGE_NAMES, detect_language, known_words

TABLE = "chunks_corrected"
_WORD_RE = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")
MIN_LENGTH = 6
# Så vanligt ska förslaget vara i arkivet, och så många gånger vanligare än felstavningen.
MIN_COUNT = 20
MIN_RATIO = 20
# Ett andra förslag som är minst en tiondel så vanligt gör ordet tvetydigt.
AMBIGUOUS_SHARE = 0.1
_COLUMNS = ["text", "source", "page", "chunk_idx", "nr", "titel"]


def _deletions(word: str) -> set[str]:
    return {word} | {word[:i] + word[i + 1:] for i in range(len(word))}


def _one_edit(a: str, b: str) -> bool:
    """Ett utbytt, tillagt eller borttaget tecken, eller två grannar som bytt plats."""
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                                  and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    short, long = sorted((a, b), key=len)
    return len(long) - len(short) == 1 and short in _deletions(long)


def build_corrections(texts: Iterable[str]) -> dict[str, str]:
    """Felstavat ord → troligt ord, ur svenska sidtexter. Tomt utan svensk ordlista."""
    lower: Counter[str] = Counter()
    capitalised: Counter[str] = Counter()
    for text in texts:
        for word in _WORD_RE.findall(text):
            (lower if word.islower() else capitalised)[word.lower()] += 1
    words = [w for w in lower if len(w) >= MIN_LENGTH - 1]
    known = known_words(words, "sv")
    if known is None:
        return {}
    suspects = [w for w in words if w not in known and len(w) >= MIN_LENGTH and "-" not in w
                and capitalised[w] <= lower[w]]
    for language in LANGUAGE_NAMES:
        if language != "sv":
            foreign = known_words(suspects, language) or set()
            suspects = [w for w in suspects if w not in foreign]
    index: defaultdict[str, set[str]] = defaultdict(set)
    for word in known:
        if lower[word] >= MIN_COUNT:
            for key in _deletions(word):
                index[key].add(word)
    out = {}
    for word in suspects:
        near = {k for key in _deletions(word) for k in index.get(key, ()) if _one_edit(word, k)}
        ranked = sorted(near, key=lambda k: (-lower[k], k))
        if not ranked or lower[ranked[0]] < MIN_RATIO * lower[word]:
            continue
        if len(ranked) > 1 and lower[ranked[1]] >= AMBIGUOUS_SHARE * lower[ranked[0]]:
            continue
        out[word] = ranked[0]
    return out


def misspelled(text: str, corrections: Mapping[str, str]) -> list[tuple[int, int, str]]:
    """``(start, slut, förslag)`` för varje trolig felstavning. Ord med versal är ofta namn."""
    return [(m.start(), m.end(), corrections[m.group()]) for m in _WORD_RE.finditer(text)
            if m.group() in corrections]


def save_corrections(path: Path, corrections: Mapping[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(corrections, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def load_corrections(path: Path) -> dict[str, str]:
    """Sparade förslag; tomt när filen saknas eller är trasig."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def corrections_for(text: str, corrections: dict[str, str]) -> dict[str, str]:
    """Förslagen när texten är svensk eller för kort att bedöma, annars inga."""
    return corrections if detect_language(text) in ("sv", None) else {}


def open_table(database: Any) -> Any | None:
    """Tabellen med rättad söktext, eller ``None`` innan den är byggd."""
    names = database.list_tables()
    return database.open_table(TABLE) if TABLE in getattr(names, "tables", names) else None


def refresh_table(database: Any, chunks: Any, corrections: dict[str, str],
                  sources: Collection[str] | None = None) -> int:
    """Bygg om tabellen, eller bara raderna för ``sources``. Returnerar antal rader i den.

    Tabellen har bara avsnitt med troliga felstavningar. ``text`` är originalet och
    ``search_text`` den rättade texten, som bara används av sökindexet.
    """
    import pyarrow as pa  # noqa: PLC0415 - läsvyn behöver inte pyarrow

    def quoted(names: Collection[str]) -> str:
        return ", ".join("'" + n.replace("'", "''") + "'" for n in sorted(names))

    query = chunks.search().select(_COLUMNS).limit(max(1, chunks.count_rows()))
    if sources is not None:
        query = query.where(f"source IN ({quoted(sources)})")
    rows = []
    for row in query.to_list():
        text = row["text"]
        found = misspelled(text, corrections_for(text, corrections))
        if not found:
            continue
        parts, end = [], 0
        for start, stop, suggestion in found:
            parts += [text[end:start], suggestion]
            end = stop
        rows.append({name: row[name] for name in _COLUMNS} | {
            "search_text": "".join([*parts, text[end:]]),
            "wrong": [text[a:b] for a, b, _ in found], "suggested": [s for *_, s in found]})
    schema = pa.schema([
        *[pa.field(n, pa.int32() if n in ("page", "chunk_idx") else pa.string())
          for n in _COLUMNS],
        pa.field("search_text", pa.string()),
        pa.field("wrong", pa.list_(pa.string())), pa.field("suggested", pa.list_(pa.string()))])
    table = open_table(database) if sources is not None else None
    if table is None:
        table = database.create_table(TABLE, schema=schema, mode="overwrite")
    elif sources:
        table.delete(f"source IN ({quoted(sources)})")
    if rows:
        table.add(pa.Table.from_pylist(rows, schema=schema))
    table.create_fts_index("search_text", replace=True, with_position=True)
    return int(table.count_rows())
