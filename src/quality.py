#!/usr/bin/env python3
"""
Bedöm OCR-kvalitet per textfil. Skriver resultat till SQLite-state (tabellerna
``quality`` och ``quality_pages``) via ``db.record_quality`` /
``db.record_quality_page``.

Tar hänsyn till om originalet hade textlager — sidor som extraherats
direkt med pdftotext (utan OCR) markeras som 'text-layer' och får inte
samma straff som Tesseract-skräp.

Kör:
    python quality.py            # alla filer som behöver bedömas
    python quality.py --rebuild  # om-bedöm alla
    python quality.py --top 30   # visa även värsta 30 i terminalen
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

try:
    from errors_log import log_error
except Exception:  # pragma: no cover
    def log_error(component: str, item: str, message: str) -> None:
        pass

import db as state_db

ROOT = Path(os.environ.get("ROOT") or Path(__file__).resolve().parents[1])
TEXT_DIR = Path(os.environ.get("TEXT_DIR") or (ROOT / "generated" / "text"))
FILES_DIR = Path(os.environ.get("FILES_DIR") or (ROOT / "downloaded" / "files"))
MIN_TEXT_CHARS = int(os.environ.get("MIN_TEXT_CHARS", "200"))  # samma tröskel som scripts/ocr.py
WARM_FILES = 500  # filer vars ord slås upp i ordlistan i ett svep
MIN_PAGE_ALNUM = 30  # sidor med färre alfanumeriska tecken = bildsida, hoppa re-OCR

VOWELS = set("aeiouyåäöAEIOUYÅÄÖ")
PUNCT = set('.,;:!?"\'()-—–…/\\[]{}<>')
WORD_RE = re.compile(r"\S+")
ALPHA_WORD_RE = re.compile(r"[A-Za-zÅÄÖåäö\-]+")

# Vikter för score_text(). Justera här för att kalibrera bedömningen.
# Formeln: score = 100 - sum(ratio * weight) för varje dimension.
WEIGHT_JUNK = 200         # 50 % skräptecken → -100 p
WEIGHT_SHORT_WORD = 80    # korta ord (≤2 tecken) — vanligt i OCR-brus
WEIGHT_LONG_WORD = 100    # långa ord (≥18 tecken) — troligen hopklistrade
WEIGHT_DIGIT_MIXED = 150  # bokstäver+siffror i samma token — OCR-fel
VOWEL_TARGET = 0.40       # idealvokaltäthet för svenska
WEIGHT_VOWEL = 100        # avvikelse från VOWEL_TARGET
WEIGHT_HUNSPELL = 60      # andel icke-svenska ord enligt hunspell

_hunspell_available: bool | None = None  # cachat resultat


def has_hunspell_swe() -> bool:
    global _hunspell_available
    if _hunspell_available is not None:
        return _hunspell_available
    if not shutil.which("hunspell"):
        _hunspell_available = False
        return False
    try:
        out = subprocess.run(
            ["hunspell", "-D"], input=b"", capture_output=True, timeout=10
        )
        _hunspell_available = b"sv_SE" in out.stderr or b"sv_SE" in out.stdout
    except subprocess.SubprocessError:
        _hunspell_available = False
    return _hunspell_available


_text_layer_cache: dict[tuple[str, Path], bool] = {}


def original_had_text(stem: str, files_dir: Path = FILES_DIR) -> bool:
    key = (stem, files_dir)
    if key in _text_layer_cache:
        return _text_layer_cache[key]
    pdf = files_dir / f"{stem}.pdf"
    if not pdf.exists():
        _text_layer_cache[key] = False
        return False
    try:
        out = subprocess.run(
            ["pdftotext", "-q", "-layout", str(pdf), "-"],
            capture_output=True, timeout=60,
        )
    except (subprocess.SubprocessError, FileNotFoundError):
        _text_layer_cache[key] = False
        return False
    chars = sum(1 for c in out.stdout.decode("utf-8", errors="replace") if not c.isspace())
    result = chars > MIN_TEXT_CHARS
    _text_layer_cache[key] = result
    return result


def hunspell_pct(words: list[str]) -> float | None:
    """Andel ord hunspell godkänner som svenska."""
    if not words:
        return None
    if len(words) > 50_000:
        return None
    try:
        out = subprocess.run(
            ["hunspell", "-d", "sv_SE", "-l"],
            input="\n".join(words).encode("utf-8"),
            capture_output=True, timeout=120,
        )
    except subprocess.SubprocessError:
        return None
    bad = set(out.stdout.decode("utf-8", errors="replace").split())
    return (len(words) - sum(1 for w in words if w in bad)) / len(words)


def score_text(text: str, use_hunspell: bool) -> dict:
    chars = len(text)
    if chars == 0:
        return {"chars": 0, "score": 0.0}

    junk = sum(1 for c in text if not (c.isalnum() or c.isspace() or c in PUNCT))
    tokens = WORD_RE.findall(text)
    if not tokens:
        return {"chars": chars, "score": 0.0}

    words = ALPHA_WORD_RE.findall(text)
    short = sum(1 for w in words if len(w) <= 2)
    long_ = sum(1 for w in words if len(w) >= 18)
    digit_mixed = sum(
        1 for t in tokens
        if re.search(r"\d", t) and re.search(r"[A-Za-zÅÄÖåäö]", t)
    )
    letters = sum(1 for c in text if c.isalpha())
    vowels = sum(1 for c in text if c in VOWELS)
    vowel_ratio = vowels / letters if letters else 0.0
    real_words = [w for w in words if len(w) > 2]
    avg_len = sum(len(w) for w in real_words) / len(real_words) if real_words else 0.0

    # Nyckeltalen räknas ut i egna variabler så att typen blir float både i
    # resultatdicten och i den sammanvägda poängen nedan.
    junk_ratio = round(junk / chars, 3)
    short_word_ratio = round(short / max(len(words), 1), 3)
    long_word_ratio = round(long_ / max(len(words), 1), 3)
    digit_in_word_ratio = round(digit_mixed / max(len(tokens), 1), 3)
    avg_word_len = round(avg_len, 2)
    vowel_ratio = round(vowel_ratio, 3)

    out = {
        "chars": chars,
        "tokens": len(tokens),
        "junk_ratio": junk_ratio,
        "short_word_ratio": short_word_ratio,
        "long_word_ratio": long_word_ratio,
        "digit_in_word_ratio": digit_in_word_ratio,
        "avg_word_len": avg_word_len,
        "vowel_ratio": vowel_ratio,
        "pct_swe": None,
    }

    if use_hunspell:
        pct = hunspell_pct(words)
        out["pct_swe"] = round(pct, 3) if pct is not None else None

    # Sammanvägd 0–100 (högre = bättre). Vikter definierade som konstanter ovan.
    score = 100.0
    score -= junk_ratio * WEIGHT_JUNK
    score -= short_word_ratio * WEIGHT_SHORT_WORD
    score -= long_word_ratio * WEIGHT_LONG_WORD
    score -= digit_in_word_ratio * WEIGHT_DIGIT_MIXED
    score -= abs(vowel_ratio - VOWEL_TARGET) * WEIGHT_VOWEL
    if out["pct_swe"] is not None:
        score -= (1 - out["pct_swe"]) * WEIGHT_HUNSPELL
    out["score"] = round(max(0.0, min(100.0, score)), 1)
    return out


def _ctx(context):
    """Returnera ``context`` eller en terminal-context för förgrundskörning."""
    if context is not None:
        return context
    from operations.context import ensure_terminal_context

    return ensure_terminal_context(None)


def run_quality(
    *,
    top: int | None,
    limit: int | None,
    histogram: bool = False,
    per_page: bool,
    text_dir: Path,
    files_dir: Path,
    rebuild: bool,
    files_from: Path | None,
    context=None,
) -> int:
    """Bedöm OCR-kvalitet och skriv till quality-/quality_pages-tabellerna."""
    ctx = _ctx(context)

    if not text_dir.exists():
        ctx.log(f"Saknar {text_dir}/", level="error")
        return 1

    use_hunspell = has_hunspell_swe()
    if not use_hunspell:
        ctx.log(
            "hunspell + sv_SE-ordlista saknas — hoppar över ordbokskontroll. "
            "Installera: brew install hunspell, lägg sedan sv_SE.{aff,dic} i ~/Library/Spelling/",
            level="error",
        )

    files_all = sorted(text_dir.glob("*.txt"))
    if not files_all:
        ctx.log(f"Inga .txt-filer i {text_dir}/", level="error")
        return 1
    if limit:
        files_all = files_all[: limit]

    conn = state_db.connect()
    state_db.init_schema(conn)

    # Filurval: --rebuild = alla; --files-from = listan; annars db-delta.
    if rebuild:
        files_to_score = files_all
    elif files_from is not None:
        listed_names: set[str] = set()
        for line in Path(files_from).read_text(encoding="utf-8").splitlines():
            name = line.strip()
            if name:
                listed_names.add(name if name.endswith(".txt") else name + ".txt")
        files_to_score = [f for f in files_all if f.name in listed_names]
    else:
        needing = set(state_db.files_needing_quality(conn))
        files_to_score = []
        for f in files_all:
            row = state_db.get_pdf_file(conn, f.stem)
            if row is None or row["text_mtime"] is None or f.stem in needing:
                files_to_score.append(f)

    if not files_to_score:
        ctx.log(f"Alla {len(files_all)} filer aktuella i quality-tabellen — inget att göra.")
        if top:
            _log_worst_from_db(ctx, conn, top)
        if histogram:
            _log_histogram(ctx, conn)
        return 0

    prefix = f"Bedömer {len(files_to_score)} filer"
    if len(files_to_score) < len(files_all):
        prefix += f" ({len(files_all) - len(files_to_score)} oförändrade hoppas över)"
    prefix += "…"
    ctx.log(prefix)

    from page_quality import is_image_page, score_page, warm_dictionary  # noqa: PLC0415 - cirkulär

    t0 = time.monotonic()
    new_rows: list[dict] = []  # för terminal-stats nedan

    for i, f in enumerate(files_to_score, 1):
        ctx.check_cancelled()
        ctx.progress(i, len(files_to_score), f.name)
        if per_page and i % WARM_FILES == 1:
            warm_dictionary(p.read_text(encoding="utf-8", errors="replace")
                            for p in files_to_score[i - 1:i - 1 + WARM_FILES] if p.is_file())
        if i % 10 == 0 or i == len(files_to_score):
            elapsed = time.monotonic() - t0
            rate = i / elapsed if elapsed else 0
            eta = int((len(files_to_score) - i) / rate) if rate else 0
            eta_s = f"{eta // 60}m{eta % 60:02d}s"
            ctx.log(f"{prefix} {i}/{len(files_to_score)} eta {eta_s}")
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            ctx.log(f"  SKIP {f.name}: {e}", level="error")
            log_error("quality", f.name, str(e))
            continue
        scored = score_text(text, use_hunspell)
        source_type = "text-layer" if original_had_text(f.stem, files_dir) else "ocr"
        if not (files_dir / f"{f.stem}.pdf").exists():
            # Utan originalet går textlagret inte att pröva: behåll det som redan är känt.
            source_type = state_db.quality_source_type(conn, f.stem) or source_type
        text_mtime = f.stat().st_mtime

        row = state_db.get_pdf_file(conn, f.stem)
        if row is None:
            source = state_db.source_for_path(f, root=ROOT)
            state_db.upsert_pdf_file(
                conn, pdf_stem=f.stem, source=source, pdf_path=str(f),
            )
            state_db.mark_merged(conn, f.stem, text_mtime=f.stat().st_mtime)
        elif row["text_mtime"] is None:
            state_db.touch_text_mtime(conn, f.stem, text_mtime=text_mtime)

        extras = {k: scored.get(k) for k in (
            "pct_swe", "junk_ratio", "short_word_ratio", "long_word_ratio",
            "digit_in_word_ratio", "avg_word_len", "vowel_ratio",
        )}
        extras["source_type"] = source_type

        try:
            state_db.record_quality(
                conn, pdf_stem=f.stem,
                score=scored["score"], chars=scored["chars"],
                text_mtime=text_mtime, extras=extras,
            )
        except Exception as e:  # noqa: BLE001
            ctx.log(f"  SKIP {f.name}: db: {e}", level="error")
            log_error("quality", f.name, f"db: {e}")
            continue

        if per_page:
            pages = text.split("\f") if "\f" in text else [text]
            for p_idx, page_text in enumerate(pages, start=1):
                p_scored = score_page(page_text)
                image_page = is_image_page(page_text)
                state_db.record_quality_page(
                    conn, pdf_stem=f.stem, page_num=p_idx,
                    score=(100.0 if image_page else p_scored["score"]),
                    chars=p_scored.get("chars"),
                    image_page=image_page,
                    payload=p_scored,
                )

        scored["file"] = f.name
        scored["source"] = source_type
        new_rows.append(scored)

    ctx.log(f"\nSkrev {len(new_rows)} rader till quality-tabellen.")

    ocr = [r for r in new_rows if r.get("source") == "ocr"]
    txt = [r for r in new_rows if r.get("source") == "text-layer"]
    ctx.log("\nNya/uppdaterade filer:")
    ctx.log(f"  text-layer (original hade text):  {len(txt)}")
    ctx.log(f"  ocr (Tesseract):                  {len(ocr)}")
    if ocr:
        s = sorted(float(r["score"]) for r in ocr)
        ctx.log(f"  OCR median-score: {s[len(s) // 2]}")
        ctx.log(f"  OCR sidor med score < 50: {sum(1 for x in s if x < 50)}")
        ctx.log(f"  OCR sidor med score < 30: {sum(1 for x in s if x < 30)}")

    if top:
        if new_rows:
            rows_to_display = sorted(new_rows, key=lambda r: float(r.get("score") or 0))
            ctx.log(f"\nVärsta {top} (av nya/uppdaterade):")
            for r in rows_to_display[: top]:
                pct = r.get("pct_swe")
                swe = f"swe={float(pct):.0%}" if pct not in (None, "") else "swe=?"
                ctx.log(f"  {float(r['score']):5.1f}  [{r.get('source', '?'):10}] {swe:10}  {r['file'][:90]}")
        else:
            _log_worst_from_db(ctx, conn, top)

    if histogram:
        _log_histogram(ctx, conn)

    return 0


def _log_histogram(ctx, conn) -> None:
    """Skriv poängfördelningen i 10-poängsintervall för dokument och sidor,
    med kumulativ kolumn ("under övre gräns") så trösklar kan läsas av direkt."""
    for pages in (False, True):
        buckets, images = state_db.quality_histogram(conn, pages=pages)
        counts = dict(buckets)
        total = sum(counts.values())
        kind = "sidor" if pages else "dokument"
        extra = f", {images} bildsidor utelämnade" if pages else ""
        ctx.log(f"\nKvalitetsfördelning — {kind} ({total} st{extra}):")
        if not total:
            ctx.log("  (inga poängsatta rader — kör med --per-page för sidpoäng)" if pages
                    else "  (inga poängsatta rader)")
            continue
        ctx.log(f"  {'poäng':<8}{'antal':>8}{'andel':>9}   {'under':<6}{'kumulativt':>12}")
        cumulative = 0
        for b in range(10):
            n = counts.get(b, 0)
            cumulative += n
            label = "90–100" if b == 9 else f"{b * 10}–{b * 10 + 9}"
            under = "≤ 100" if b == 9 else f"< {(b + 1) * 10}"
            ctx.log(f"  {label:<8}{n:>8}{100 * n / total:>8.1f}%   {under:<6}"
                    f"{cumulative:>7} {100 * cumulative / total:>5.1f}%")
        ctx.log(f"histogram {kind}: {buckets}", level="debug")

    _log_grouped(ctx, "Poäng per OCR-motor — sidor (bildsidor utelämnade)", "motor",
                 [(ENGINE_LABELS.get(r["engine"], r["engine"]), r["score"])
                  for r in state_db.page_scores_by_engine(conn) if not r["image_page"]])
    ctx.log("  tesseract = hel fil eller omskannad sida, textlager = PDF:ens egen text "
            "(ingen OCR), llm = LLM-rättad OCR-text.")
    ctx.log("  Jämför inte motorerna rakt av: Surya körs bara på sidor Tesseract läste "
            "dåligt, och en omskannad sida räknas bara under motorn som vann.")
    _log_grouped(ctx, "Poäng per källtyp — dokument", "källtyp",
                 [(r["source_type"], r["score"])
                  for r in state_db.document_scores_by_source(conn)])


# Visningsnamn för ``pdf_pages.engine``: radbaserad Surya lagras som ``surya``.
ENGINE_LABELS = {"surya": "surya-lines"}

# Gränserna i tabellerna per motor/källtyp: antal med poäng under varje gräns.
_GROUP_LIMITS = (10, 30, 50, 70, 90)


def _log_grouped(ctx, title: str, key_label: str, rows: list[tuple[str, float]]) -> None:
    """Skriv antal, median, medel och antal under varje gräns per grupp."""
    groups: dict[str, list[float]] = {}
    for key, score in rows:
        groups.setdefault(key, []).append(float(score))
    ctx.log(f"\n{title}:")
    if not groups:
        ctx.log("  (inga poängsatta rader)")
        return
    width = max(len(key_label), *(len(k) for k in groups)) + 2
    head = "".join(f"{'< ' + str(g):>13}" for g in _GROUP_LIMITS)  # 7 + 5 + "%"
    ctx.log(f"  {key_label:<{width}}{'antal':>8}{'median':>8}{'medel':>8}{head}")
    for key, scores in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        scores.sort()
        n = len(scores)
        mid = n // 2
        median = scores[mid] if n % 2 else (scores[mid - 1] + scores[mid]) / 2
        cells = ""
        for g in _GROUP_LIMITS:
            under = sum(1 for s in scores if s < g)
            cells += f"{under:>7}{100 * under / n:>5.1f}%"
        ctx.log(f"  {key:<{width}}{n:>8}{median:>8.1f}{sum(scores) / n:>8.1f}{cells}")


def _log_worst_from_db(ctx, conn, top: int) -> None:
    """Skriv de ``top`` sämsta raderna ur quality-tabellen till loggen."""
    ctx.log(f"\nVärsta {top} (från quality-tabellen):")
    for r in state_db.list_worst_quality(conn, top):
        pct = r["pct_swe"]
        swe = f"swe={float(pct):.0%}" if pct is not None else "swe=?"
        src = r["source_type"] or "?"
        ctx.log(f"  {float(r['score']):5.1f}  [{src:10}] {swe:10}  {r['pdf_stem']}.txt"[:120])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--top", type=int, help="visa även värsta N i terminalen")
    ap.add_argument("--histogram", action="store_true",
                    help="visa poängfördelningen (dokument och sidor) i 10-poängsintervall")
    ap.add_argument("--limit", type=int, help="bara N första filerna (för testkörning)")
    ap.add_argument("--per-page", action="store_true",
                    help="bedöm även per sida och skriv till quality_pages-tabellen")
    ap.add_argument("--text-dir", default=str(TEXT_DIR),
                    help=f"katalog med .txt-filer (default: {TEXT_DIR})")
    ap.add_argument("--files-dir", default=str(FILES_DIR),
                    help=f"katalog med original-PDF:er (default: {FILES_DIR})")
    ap.add_argument("--rebuild", action="store_true",
                    help="ignorera inkrementell delta och kör om alla filer")
    ap.add_argument("--files-from", default="",
                    help="bedöm bara filer listade i FILE (ett filnamn per rad)")
    args = ap.parse_args()

    return run_quality(
        top=args.top,
        limit=args.limit,
        histogram=args.histogram,
        per_page=args.per_page,
        text_dir=Path(args.text_dir),
        files_dir=Path(args.files_dir),
        rebuild=args.rebuild,
        files_from=Path(args.files_from) if args.files_from else None,
    )


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nAvbrutet.", file=sys.stderr)
        sys.exit(130)
