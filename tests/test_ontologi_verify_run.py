"""Tester för operationen verify-mordnatten (``ontologi.verify_run``).

LLM och Neo4j ersätts alltid med fakes — inget test når nätet.
"""
from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

import pytest
from neo4j.exceptions import ServiceUnavailable
from test_ontologi_run import RecordingSink, _ctx, _FakeDriver

import db
from ontologi import run as orun
from ontologi import status
from ontologi import verify_run as vrun
from ontologi.config import load_config
from ontologi.extraction import text_hash
from ontologi.llm import LlmFatal, LlmTruncated
from operations.exceptions import OperationFailed

STAM = "Dok 1 — förhör"
SIDA = ("Vittnet berättade att hon gick längs Sveavägen vid Dekorima när hon "
        "hörde två skott och såg en man springa mot Tunnelgatan.")
CITAT = "hörde två skott"


def test_cli_flags() -> None:
    """Genvägen ``scripts/verify_mordnatten.py`` exponerar kontrollflaggorna."""
    import os
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    res = subprocess.run(
        [sys.executable, str(root / "scripts" / "verify_mordnatten.py"), "--help"],
        capture_output=True, text=True, timeout=120, env=env,
    )
    assert res.returncode == 0, res.stderr
    assert "--max-error-rate" in res.stdout
    assert "--revert" in res.stdout


def _obs(n: int, **over) -> dict:
    rad = {"id": f"obs-{n}", "status": status.OGRANSKAD, "utdrag": SIDA[:60],
           "stem": STAM, "sida": 1, "osakerhet": "", "tid_fran": None, "tid_till": None,
           "plats": None, "handelse": None, "vittne": {"typ": "okänd"}, "observerade": []}
    rad.update(over)
    return rad


def _svar(utfall: str = "stämmer") -> str:
    falt = {n: {"utfall": utfall, "motivering": "ok", "citat": CITAT, "forslag": None}
            for n in ("tid", "handelse", "plats", "observerade", "signalement")}
    return json.dumps({"falt": falt}, ensure_ascii=False)


class _Llm:
    def __init__(self):
        self.svar = _svar()
        self.fel: BaseException | None = None
        self.fatal_vid: int | None = None
        self.anrop = 0

    async def __call__(self, prompt, system, cfg):
        self.anrop += 1
        if self.fatal_vid == self.anrop:
            raise LlmFatal("HTTP 401")
        if self.fel:
            raise self.fel
        return self.svar, {"input_tokens": 1000, "output_tokens": 100}


@pytest.fixture
def m(tmp_path: Path, monkeypatch):
    text_dir = tmp_path / "text"
    text_dir.mkdir()
    (text_dir / f"{STAM}.txt").write_text(SIDA + "\f", encoding="utf-8")
    cfg = load_config()
    profil = {"backend_name": "OpenAI", "model": "gpt-test",
              "api_key_env": "PALME_TEST_ONTOLOGI_KEY",
              "input_price_usd": 1.0, "output_price_usd": 4.0}
    monkeypatch.setattr(orun._llm_config, "load_profile", lambda name: dict(profil))
    monkeypatch.setenv("PALME_TEST_ONTOLOGI_KEY", "hemlig-nyckel")
    fellogg: list[tuple] = []
    monkeypatch.setattr(vrun.errors_log, "log_error", lambda *a, **k: fellogg.append(a))
    with closing(db.connect()) as conn:
        db.init_schema(conn)
        db.upsert_ontology_extraction(conn, {
            "pdf_stem": STAM, "sida": 1, "text_hash": text_hash(SIDA), "schemaversion": 1,
            "profile": "X", "model": "extraktor", "raw": "{}",
            "parsed": {"observationer": []}, "n_observationer": 0})
    projicerade: list[list[dict]] = []
    aterkallade: list[list[str]] = []
    llm = _Llm()
    deps = vrun.Deps(
        llm=llm, driver_factory=lambda uri, auth: _FakeDriver(),
        password=lambda: "pw", load_config=lambda: cfg,
        project=lambda s, rader: projicerade.append(list(rader)) or len(rader),
        revert=lambda s, ids: aterkallade.append(list(ids)) or len(ids),
        fetch_observations=lambda s: [_obs(1)], fetch_statuses=lambda s, ids: {},
    )
    return {"text_dir": text_dir, "deps": deps, "llm": llm, "proj": projicerade,
            "revert": aterkallade, "profil": profil, "cfg": cfg, "fellogg": fellogg}


def _kor(m, **kw):
    sink = RecordingSink()
    args = dict(profile="Test", max_observations=0, dry_run=False, force=False,
                load_only=False, revert=False, model="", verify_version=None,
                max_error_rate=0.05, min_judged=20, jobs=2, uri="bolt://t:1",
                user="neo4j", text_dir=m["text_dir"])
    args.update(kw)
    rc = vrun.run_verify_mordnatten(**args, context=_ctx(sink), deps=m["deps"])
    return rc, sink


def _rader(**kw) -> list[dict]:
    with closing(db.connect()) as conn:
        db.init_schema(conn)
        return db.list_ontology_verifications(conn, **kw)


def test_dry_run_makes_no_llm_calls(m):
    rc, sink = _kor(m, dry_run=True)
    assert rc == 0
    assert m["llm"].anrop == 0
    assert _rader() == []
    assert "uppskattad kostnad" in sink.text()
    assert "1 observationer valda" in sink.text()


def test_dry_run_without_prices_says_cost_unknown(m):
    m["profil"].pop("input_price_usd")
    _, sink = _kor(m, dry_run=True)
    assert "kostnad okänd" in sink.text()


def test_unknown_profile_fails_before_llm(m, monkeypatch):
    def saknas(name):
        raise KeyError(name)

    monkeypatch.setattr(orun._llm_config, "load_profile", saknas)
    with pytest.raises(OperationFailed):
        _kor(m)
    assert m["llm"].anrop == 0


def test_same_model_skipped_and_all_same_fails(m):
    m["deps"].fetch_observations = lambda s: [_obs(1), _obs(2, sida=2)]
    (m["text_dir"] / f"{STAM}.txt").write_text(SIDA + "\f" + SIDA + "\f", encoding="utf-8")
    with closing(db.connect()) as conn:
        db.upsert_ontology_extraction(conn, {
            "pdf_stem": STAM, "sida": 2, "text_hash": text_hash(SIDA), "schemaversion": 1,
            "profile": "X", "model": "openai/GPT-test", "raw": "{}",
            "parsed": {"observationer": []}, "n_observationer": 0})
    rc, sink = _kor(m)
    assert rc == 0
    assert [r["observation_id"] for r in _rader()] == ["obs-1"]
    assert any(lvl == "warning" and "samma modell" in t for lvl, t in sink.rader)
    m["profil"]["model"] = "extraktor"
    m["deps"].fetch_observations = lambda s: [_obs(1)]
    with pytest.raises(OperationFailed, match="samma som extraktionsmodellen"):
        _kor(m, force=True)


def test_passing_observation_saved_and_projected(m):
    rc, _ = _kor(m)
    assert rc == 0
    (rad,) = _rader()
    assert rad["outcome"] == status.MASKINKONTROLLERAD
    assert rad["reasons"] == ""
    assert rad["model"] == "gpt-test"
    assert rad["cost_usd"] == pytest.approx((1000 * 1.0 + 100 * 4.0) / 1e6)
    assert [r["observation_id"] for r in m["proj"][0]] == ["obs-1"]


def test_rule_failure_goes_to_review_with_reasons(m):
    m["deps"].fetch_observations = lambda s: [_obs(1, osakerhet="oklart")]
    m["llm"].svar = _svar("stämmer_inte")
    _kor(m)
    (rad,) = _rader()
    assert m["llm"].anrop == 1
    assert rad["outcome"] == vrun._TILL_GRANSKNING
    assert "osakerhet" in rad["reasons"] and "fält: tid" in rad["reasons"]
    assert rad["verdict"]["falt"]["tid"]["utfall"] == "stämmer_inte"
    assert m["proj"] == []


def test_truncated_not_saved_counts_failure(m):
    m["llm"].fel = LlmTruncated("avklippt")
    rc, _ = _kor(m)
    assert rc == 1
    assert _rader() == []
    with closing(db.connect()) as conn:
        fel = db.list_verification_failures(conn)
    assert fel[("obs-1", 1)]["attempts"] == 1
    assert m["fellogg"] == [("verify-mordnatten", "obs-1", "avklippt")]
    _kor(m)
    assert m["llm"].anrop == 2
    _, sink = _kor(m)  # felräknartaket nått: ingen tredje försök
    assert m["llm"].anrop == 2
    assert "'felräknartak': 1" in sink.text()


def test_fatal_stops_and_raises_after_projecting(m):
    m["deps"].fetch_observations = lambda s: [_obs(1), _obs(2)]
    m["llm"].fatal_vid = 2
    with pytest.raises(OperationFailed, match="avbröt"):
        _kor(m, jobs=1)
    assert len(_rader()) == 1
    assert len(m["proj"]) == 1 and len(m["proj"][0]) == 1
    assert len(m["fellogg"]) == 1 and m["fellogg"][0][0] == "verify-mordnatten"
    assert "HTTP 401" in m["fellogg"][0][2]


def test_unexpected_error_counts_failure(m):
    m["llm"].fel = ValueError("bugg")
    rc, _ = _kor(m)
    assert rc == 1 and _rader() == []
    with closing(db.connect()) as conn:
        assert db.list_verification_failures(conn)[("obs-1", 1)]["attempts"] == 1
    assert "oväntat fel ValueError" in m["fellogg"][0][2]


def test_blocked_other_model_does_not_block(m):
    draws = [{"observation_id": f"d{i}", "seed": "s", "model": "annan-modell",
              "verify_version": m["cfg"].verify_version} for i in range(20)]
    draws += [{"observation_id": f"e{i}", "seed": "s", "model": "gpt-test",
               "verify_version": m["cfg"].verify_version + 1} for i in range(20)]
    with closing(db.connect()) as conn:
        db.record_sample_draws(conn, draws)
    m["deps"].fetch_statuses = lambda s, ids: {i: status.RATTAD for i in ids}
    _kor(m)
    (rad,) = _rader()
    assert rad["outcome"] == status.MASKINKONTROLLERAD


def test_revert_graph_down_fails_and_revokes_nothing(m):
    _kor(m)

    def ner(s, ids):
        raise ServiceUnavailable("nere")

    m["deps"].revert = ner
    with pytest.raises(OperationFailed):
        _kor(m, revert=True, model="gpt-test")
    assert len(_rader()) == 1


def test_revert_is_idempotent_and_resets_graph_again(m):
    _kor(m)
    _kor(m, revert=True, model="gpt-test")
    _kor(m, revert=True, model="gpt-test")
    assert m["revert"] == [["obs-1"], ["obs-1"]]


def test_neo4j_down_keeps_rows_returns_zero(m):
    def ner(s, rader):
        raise ServiceUnavailable("nere")

    m["deps"].project = ner
    rc, sink = _kor(m)
    assert rc == 0
    assert len(_rader()) == 1
    assert any(lvl == "warning" for lvl, _ in sink.rader)


def test_blocked_combination_records_but_does_not_set(m):
    draws = [{"observation_id": f"d{i}", "seed": "s", "model": "gpt-test",
              "verify_version": m["cfg"].verify_version} for i in range(20)]
    with closing(db.connect()) as conn:
        db.record_sample_draws(conn, draws)
    m["deps"].fetch_statuses = lambda s, ids: {i: status.RATTAD for i in ids}
    _kor(m)
    (rad,) = _rader()
    assert rad["outcome"] == vrun._TILL_GRANSKNING
    assert "spärrad: felandel 100 %" in rad["reasons"]
    assert m["proj"] == []


def test_revert_revokes_and_resets(m):
    _kor(m)
    m["llm"].anrop = 0
    rc, _ = _kor(m, revert=True, model="gpt-test")
    assert rc == 0 and m["llm"].anrop == 0
    assert _rader() == []
    assert m["revert"] == [["obs-1"]]


def test_load_only_projects_saved_machine_checked(m):
    _kor(m)
    m["proj"].clear()
    rc, _ = _kor(m, load_only=True)
    assert rc == 0
    assert [r["observation_id"] for r in m["proj"][0]] == ["obs-1"]


def test_changed_text_hash_not_selected(m):
    (m["text_dir"] / f"{STAM}.txt").write_text(SIDA + " Ny mening.\f", encoding="utf-8")
    rc, sink = _kor(m)
    assert rc == 0
    assert m["llm"].anrop == 0
    assert "ändrad text" in sink.text()


def test_already_verified_skipped_unless_forced(m):
    _kor(m)
    _kor(m)
    assert m["llm"].anrop == 1
    _kor(m, force=True)
    assert m["llm"].anrop == 2


def test_normal_run_projects_rows_saved_by_earlier_run(m):
    _kor(m)  # sparar obs-1 och projicerar
    m["proj"].clear()
    m["deps"].fetch_observations = lambda s: []  # inget nytt urval i nästa körning
    rc, _ = _kor(m)
    assert rc == 0 and m["llm"].anrop == 1
    assert [r["observation_id"] for r in m["proj"][0]] == ["obs-1"]


def test_failure_counter_write_error_does_not_abort(m, monkeypatch):
    import sqlite3

    def last(*a, **k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(vrun.state_db, "record_verification_failure", last)
    m["llm"].fel = ValueError("bugg")
    rc, sink = _kor(m)
    assert rc == 1 and _rader() == []
    assert any("kunde inte spara felräknaren" in str(a[2]) for a in m["fellogg"])
    assert "kunde inte spara felräknaren" in sink.text()
