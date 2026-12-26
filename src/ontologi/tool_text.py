"""Formatterar ontologins läsresultat för Utrednings verktyg."""

from citations import format_source_line
from ontologi.status import OGRANSKAD

GRAF_INLEDNING = (
    "Kunskapsgrafen pekar ut var uppgifter står — läs sidan med get_page innan du citerar."
)
MAX_RADER = 40


def _en_rad(text: str) -> str:
    # Fritext får inte bilda source-rader som citatlänkaren tolkar som källor.
    return " ".join(text.split())


def _tid(row: dict) -> str:
    """Effektiv tid; en härledd tid märks alltid med sin härledning."""
    if "tid_eff_fran" in row:
        start, end = row.get("tid_eff_fran"), row.get("tid_eff_till")
    else:
        start, end = row.get("tid_fran"), row.get("tid_till")
    tid = "–".join(dict.fromkeys(t for t in (start, end) if t))
    if not tid:
        return row.get("tid_text") or "okänd"
    if row.get("tid_harledd") and (h := row.get("harledning")) is not None:
        tid += f" (härledd: {h.riktning} {h.ankare_namn}, {h.narhet})"
    return tid


def _vittne(row: dict) -> str:
    """Maskade vittnen förblir anonyma; ett namn ur sidans OCR-text märks."""
    vittne = row.get("vittne") or {}
    if vittne.get("typ") == "maskad":
        namn = "maskat vittne"
        if kategori := vittne.get("kategori"):
            namn += f" ({kategori})"
        return namn
    uppgivet: str | None = vittne.get("namn")
    if not uppgivet:
        return "okänt vittne"
    if vittne.get("osakert"):
        return f"{uppgivet} (osäkert vittne: dokumentets titel nämner någon annan)"
    if vittne.get("namn_kalla") == "sida":
        return f"{uppgivet} (namn ur OCR-text, ej bekräftat av titeln)"
    return uppgivet


def _observation(row: dict) -> str:
    """En uppgift med granskningsstatus och en exakt, maskningssäker källa."""
    tid = _tid(row)
    namn = _vittne(row)
    handelse = (row.get("handelse") or {}).get("namn") or "okänd"
    plats = (row.get("plats") or {}).get("namn") or row.get("plats_ra") or "okänd"
    utdrag = _en_rad(row.get("utdrag") or "")[:300]
    return "\n".join((
        _en_rad(f"tid: {tid} · händelse: {handelse} · vittne: {namn} · plats: {plats}"),
        _en_rad(f"status: {row.get('status') or OGRANSKAD}"),
        f"utdrag: {utdrag}",
        format_source_line(f"{row['stem']}.txt"),
        f"sida: {row['sida']}",
    ))


def format_timeline(rows: list[dict], *, rubrik: str) -> str:
    """Skriv tidslinjen med högst MAX_RADER observationer."""
    blocks = [GRAF_INLEDNING, rubrik]
    blocks.extend(_observation(row) for row in rows[:MAX_RADER])
    if not rows:
        blocks.append("Inga observationer matchar urvalet.")
    if len(rows) > MAX_RADER:
        blocks.append(f"… och {len(rows) - MAX_RADER} observationer till "
                      "(förfina med händelse eller tidsintervall).")
    return "\n\n".join(blocks)


def format_contradictions(pairs: list[dict], rows_by_id: dict[str, dict]) -> str:
    """Skriv båda uppgifterna för varje motsägelse med källa och status."""
    blocks = [GRAF_INLEDNING, "Motsägelser"]
    for pair in pairs[:MAX_RADER]:
        a, b = (rows_by_id[pair[key]] for key in ("a", "b"))
        blocks.append(f"{pair['slag']}: {pair['skal']}\n{_observation(a)}\n\n{_observation(b)}")
    if not pairs:
        blocks.append("Inga motsägelser matchar urvalet.")
    if len(pairs) > MAX_RADER:
        blocks.append(f"… och {len(pairs) - MAX_RADER} motsägelser till (förfina urvalet).")
    return "\n\n".join(blocks)


_RELATION_LABELS = {
    "hanvisar_ut": "Hänvisar till",
    "hanvisar_in": "Hänvisas till från",
    "forälder": "Förälder",
    "del": "Del",
}


def format_document_context(ctx: dict) -> str:
    """Skriv dokumentets grafkontext med exakta källor för de relaterade dokumenten."""
    doc = ctx["document"]
    header = " · ".join(str(value) for key in ("nr", "titel") if (value := doc.get(key)))
    source = format_source_line(f"{doc['stem']}.txt")
    blocks = [GRAF_INLEDNING, f"{_en_rad(header or doc['stem'])}\n{source}"]
    for row in ctx["relations"][:MAX_RADER]:
        kind = row.get("kind")
        if kind == "uppslag":
            blocks.append(f"Uppslag: {row['kod']} ({row['antal_andra']} andra dokument)")
        elif kind in _RELATION_LABELS:
            stem = row["stem"]
            header = _en_rad(f"{_RELATION_LABELS[kind]}: {row.get('namn') or stem}")
            blocks.append(f"{header}\n{format_source_line(f'{stem}.txt')}")
    if len(ctx["relations"]) > MAX_RADER:
        blocks.append(f"… och {len(ctx['relations']) - MAX_RADER} relationer till.")
    counts = ctx["status_counts"]
    status = ", ".join(f"{key}: {counts[key]}" for key in sorted(counts))
    blocks.append(f"Observationer per status: {status or 'inga'}")
    return "\n\n".join(blocks)
