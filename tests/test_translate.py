"""Översättning av sidor till svenska: urval, kontroll, lagring och körning."""
from __future__ import annotations

import json

import pytest

import db
import translate
from ontologi.llm import LlmFatal, LlmPageError

ENGLISH = ("The witness said that he was walking on the street when he heard two shots and saw "
           "a man who had been standing by the wall run up the stairs with his coat open.")
SWEDISH = ("Vittnet sade att han gick på gatan när han hörde två skott och såg en man som hade "
           "stått vid väggen springa uppför trappan med rocken öppen.")
NORWEGIAN = ("Vitnet sa at han gikk på gaten da han hørte to skudd og så en mann som hadde stått "
             "ved veggen og ikke var kjent for ham, og han løp etter mannen med en gang.")


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("STATE_DB", str(tmp_path / "state.db"))
    c = db.connect()
    db.init_schema(c)
    yield c
    c.close()


def _doc(conn, text_dir, stem: str, pages: list[tuple[str, str | None, float, float]]) -> None:
    """Sidor som (text, språk, poäng, slingandel)."""
    text_dir.mkdir(exist_ok=True)
    (text_dir / f"{stem}.txt").write_text("\f".join(p[0] for p in pages), encoding="utf-8")
    for n, (text, language, score, loop) in enumerate(pages, 1):
        db.record_quality_page(conn, pdf_stem=stem, page_num=n, score=score, chars=len(text), image_page=False,
                               payload={"language": language, "loop_share": loop})
    conn.commit()


def _run(tmp_path, monkeypatch, reply, **kwargs):
    calls: list[tuple[str, str]] = []

    async def llm(prompt, system, cfg):
        calls.append((prompt, system))
        out = reply(prompt, len(calls)) if callable(reply) else reply
        if isinstance(out, Exception):
            raise out
        return out, {}

    monkeypatch.setattr(translate, "resolve_profile",
                        lambda name: ("lokal", {"kind": "openai", "model": "m"}))
    params = {"profile": "", "min_score": 60.0, "limit": 0, "jobs": 1, "dry_run": False,
              "retry_rejected": False, "text_dir": tmp_path / "text", "llm": llm}
    return translate.run_translate(**(params | kwargs)), calls


# --- Kontrollen ---------------------------------------------------------------

def test_good_translation_is_accepted() -> None:
    assert translate.rejection_reason(ENGLISH, SWEDISH) is None


@pytest.mark.parametrize("original, translated, reason", [
    (ENGLISH, "", "tom"),
    (ENGLISH, NORWEGIAN, "språk"),
    (ENGLISH, ENGLISH, "språk"),
    (ENGLISH + " [MASKAD]", SWEDISH, "maskering"),
    (ENGLISH, SWEDISH + " [MASKAD]", "maskering"),
    (ENGLISH, "Vittnet hörde skott.", "längd"),
    (ENGLISH, SWEDISH + " och han såg en man på gatan" * 12, "slinga"),
])
def test_bad_translation_is_rejected(original, translated, reason) -> None:
    assert reason in (translate.rejection_reason(original, translated) or "")


def test_key_ignores_spacing_and_case_but_not_words() -> None:
    assert translate.text_key("The  Man\nran") == translate.text_key("the man ran")
    assert translate.text_key("the man ran") != translate.text_key("the men ran")


def test_long_page_is_split_between_paragraphs_without_losing_text() -> None:
    text = "\n\n".join(f"Paragraph {n} " + "word " * 100 for n in range(20))
    parts = translate.split_text(text, 2000)
    assert len(parts) > 1 and max(map(len, parts)) <= 2000
    assert "".join("".join(parts).split()) == "".join(text.split())


def test_long_line_is_split_too() -> None:
    parts = translate.split_text("word " * 2000, 2000)
    assert max(map(len, parts)) <= 2000 and "".join(parts).split() == ["word"] * 2000


# --- Körningen ----------------------------------------------------------------

def test_only_readable_foreign_pages_are_translated_once(conn, tmp_path, monkeypatch) -> None:
    text = tmp_path / "text"
    _doc(conn, text, "a", [(ENGLISH, "en", 95, 0), (SWEDISH, "sv", 95, 0),
                           ("list " + ENGLISH, None, 95, 0), ("bad " + ENGLISH, "en", 40, 0),
                           ("loop " + ENGLISH, "en", 70, 0.2)])
    _doc(conn, text, "kopia", [(ENGLISH.upper(), "en", 95, 0)])

    rc, calls = _run(tmp_path, monkeypatch, SWEDISH)

    assert (rc, len(calls)) == (0, 1)
    assert "engelska" in calls[0][1]
    row = db.get_translation(conn, translate.text_key(ENGLISH))
    assert (row["status"], row["text"], row["language"], row["profile"]) == (
        "ok", SWEDISH, "en", "lokal")
    assert translate.page_translation(conn, ENGLISH)["text"] == SWEDISH
    assert translate.page_translation(conn, "changed " + ENGLISH) is None

    _, again = _run(tmp_path, monkeypatch, SWEDISH)
    assert again == []


def test_rejected_answer_is_retried_then_stored_as_rejected(conn, tmp_path, monkeypatch) -> None:
    _doc(conn, tmp_path / "text", "a", [(ENGLISH, "en", 95, 0)])

    _, calls = _run(tmp_path, monkeypatch, NORWEGIAN)
    assert len(calls) == translate.MAX_TRIES
    assert db.get_translation(conn, translate.text_key(ENGLISH))["status"] == "rejected"
    assert translate.page_translation(conn, ENGLISH) is None

    assert _run(tmp_path, monkeypatch, SWEDISH)[1] == []
    assert len(_run(tmp_path, monkeypatch, SWEDISH, retry_rejected=True)[1]) == 1
    assert translate.page_translation(conn, ENGLISH)["text"] == SWEDISH


def test_second_try_can_succeed(conn, tmp_path, monkeypatch) -> None:
    _doc(conn, tmp_path / "text", "a", [(ENGLISH, "en", 95, 0)])
    _run(tmp_path, monkeypatch, lambda _p, n: NORWEGIAN if n == 1 else SWEDISH)
    assert translate.page_translation(conn, ENGLISH)["text"] == SWEDISH


def test_dry_run_and_limit(conn, tmp_path, monkeypatch) -> None:
    _doc(conn, tmp_path / "text", "a", [(ENGLISH, "en", 95, 0), ("Also " + ENGLISH, "en", 95, 0)])
    assert _run(tmp_path, monkeypatch, SWEDISH, dry_run=True)[1] == []
    assert len(_run(tmp_path, monkeypatch, SWEDISH, limit=1)[1]) == 1


def test_page_error_continues_and_is_not_stored(conn, tmp_path, monkeypatch) -> None:
    _doc(conn, tmp_path / "text", "a", [(ENGLISH, "en", 95, 0), ("Also " + ENGLISH, "en", 95, 0)])
    rc, _ = _run(tmp_path, monkeypatch,
                 lambda _p, n: LlmPageError("HTTP 500") if n == 1 else SWEDISH)
    assert rc == 1
    assert len(db.translation_statuses(conn)) == 1


def test_fatal_error_stops_the_run(conn, tmp_path, monkeypatch) -> None:
    from operations.exceptions import OperationFailed

    _doc(conn, tmp_path / "text", "a", [(f"{n} " + ENGLISH, "en", 95, 0) for n in "xyz"])
    with pytest.raises(OperationFailed, match="HTTP 401"):
        _run(tmp_path, monkeypatch, LlmFatal("HTTP 401"))


def test_unreachable_server_stops_after_a_few_pages(conn, tmp_path, monkeypatch) -> None:
    from operations.exceptions import OperationFailed

    _doc(conn, tmp_path / "text", "a", [(f"w{c} " + ENGLISH, "en", 95, 0) for c in "abcdefghij"])
    calls = []

    def fail(_prompt, n):
        calls.append(n)
        return LlmPageError("nätfel")

    with pytest.raises(OperationFailed, match="i rad"):
        _run(tmp_path, monkeypatch, fail)
    assert len(calls) == translate.MAX_ERRORS_IN_ROW


def test_migration_20_creates_the_table(tmp_path) -> None:
    c = db.connect(tmp_path / "gammal.db")
    try:
        db.init_schema(c)
        c.execute("DROP TABLE translations")
        c.execute("DELETE FROM schema_version")
        c.execute("INSERT INTO schema_version(version, applied_at) VALUES (19, 'x')")
        c.commit()
        db.init_schema(c)
        assert db.schema_version(c) == db.SCHEMA_VERSION
        db.save_translation(c, text_key="k", language="en", status="ok", text="t", reason=None,
                            profile="p", model="m")
        assert json.dumps(dict(db.get_translation(c, "k")))
    finally:
        c.close()


# --- Sökindex -----------------------------------------------------------------

def test_saved_translation_marks_every_document_with_the_text_for_reindexing(
        conn, tmp_path, monkeypatch) -> None:
    text = tmp_path / "text"
    _doc(conn, text, "a", [(ENGLISH, "en", 95, 0)])
    _doc(conn, text, "kopia", [(ENGLISH.upper(), "en", 95, 0)])
    _doc(conn, text, "svensk", [(SWEDISH, "sv", 95, 0)])
    for stem in ("a", "kopia", "svensk"):
        db.record_ingest(conn, pdf_stem=stem, text_mtime=1.0, chunks=1)
    conn.commit()

    _run(tmp_path, monkeypatch, SWEDISH)

    assert [r["pdf_stem"] for r in db.list_ingested_mtimes(conn)] == ["svensk"]


def test_rejected_translation_does_not_trigger_reindexing(conn, tmp_path, monkeypatch) -> None:
    _doc(conn, tmp_path / "text", "a", [(ENGLISH, "en", 95, 0)])
    db.record_ingest(conn, pdf_stem="a", text_mtime=1.0, chunks=1)
    conn.commit()

    _run(tmp_path, monkeypatch, ENGLISH)

    assert len(db.list_ingested_mtimes(conn)) == 1


def test_empty_profile_uses_the_translation_default(tmp_path, monkeypatch) -> None:
    import config

    path = tmp_path / "llm_config.json"
    local = {"provider": "openai", "model": "m", "base_url": "http://127.0.0.1:1/v1"}
    path.write_text(json.dumps({"profiles": {"Dyr": {}, "Lokal": local}, "default": "Dyr",
                                "translate_default": "Lokal"}), encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_FILE", path)
    assert translate.resolve_profile("")[0] == "Lokal"
