"""Modellinställningar per LLM-profil: temperatur, top_p, presence_penalty och extra_body."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import config  # noqa: E402
import llm_config_cli  # noqa: E402
from backends import BACKENDS  # noqa: E402

LOKAL = {"backend_name": "oMLX (lokal)", "model": "Qwen4-35B-A3B-oQ6e-mtp",
         "base_url": "http://127.0.0.1:8000/v1"}


def test_unset_sampling_sends_nothing() -> None:
    cfg = config.resolve_runtime_profile(LOKAL, BACKENDS, environ={})
    assert cfg["sampling"] == {}
    assert config.sampling_kwargs(cfg) == {}


def test_profile_sampling_reaches_the_request() -> None:
    profil = dict(LOKAL, temperature=0.7, top_p=0.8, presence_penalty=1.5,
                  extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    cfg = config.resolve_runtime_profile(profil, BACKENDS, environ={})
    assert config.sampling_kwargs(cfg) == {
        "temperature": 0.7, "top_p": 0.8, "presence_penalty": 1.5,
        "extra_body": {"chat_template_kwargs": {"enable_thinking": False}},
    }


def test_caller_extra_body_is_merged_and_profile_wins() -> None:
    profil = dict(LOKAL, extra_body={"usage": {"include": False}, "a": 1})
    cfg = config.resolve_runtime_profile(profil, BACKENDS, environ={})
    kwargs = config.sampling_kwargs(cfg, extra_body={"usage": {"include": True}, "b": 2})
    assert kwargs["extra_body"] == {"usage": {"include": False}, "a": 1, "b": 2}


def test_caller_extra_body_alone_is_passed_through() -> None:
    cfg = config.resolve_runtime_profile(LOKAL, BACKENDS, environ={})
    assert config.sampling_kwargs(cfg, extra_body={"b": 2}) == {"extra_body": {"b": 2}}


def test_claude_profile_gets_no_openai_parameters() -> None:
    cfg = config.resolve_runtime_profile(
        {"backend_name": "Claude", "model": "claude-x", "temperature": 0.2}, BACKENDS, environ={})
    assert config.sampling_kwargs(cfg) == {}


@pytest.mark.parametrize("falt, varde", [
    ("temperature", 2.5), ("temperature", -0.1), ("top_p", 0.0), ("top_p", 1.5),
    ("presence_penalty", 2.5), ("temperature", "0.7"), ("temperature", True),
    ("extra_body", "{}"), ("extra_body", [1, 2]),
])
def test_invalid_values_are_rejected(falt, varde) -> None:
    with pytest.raises(ValueError, match=falt):
        config.resolve_runtime_profile(dict(LOKAL, **{falt: varde}), BACKENDS, environ={})


def test_extra_body_from_text_parses_and_validates() -> None:
    assert config.extra_body_from_text("") is None
    assert config.extra_body_from_text("  ") is None
    assert config.extra_body_from_text('{"reasoning": {"effort": "low"}}') == {
        "reasoning": {"effort": "low"}}
    with pytest.raises(ValueError, match="JSON"):
        config.extra_body_from_text("{trasig")
    with pytest.raises(ValueError, match="objekt"):
        config.extra_body_from_text("[1]")


# --- CLI:t behandlar inställningarna som priserna -----------------------------------------


def _skriv(tmp_path, monkeypatch, profil: dict) -> None:
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "llm_config.json")
    config.CONFIG_FILE.write_text(
        json.dumps({"profiles": {"Standard": profil}, "default": "Standard"}), encoding="utf-8")


def _sparad() -> dict:
    return json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))["profiles"]["Standard"]


def test_cli_model_change_keeps_sampling(tmp_path, monkeypatch, capsys) -> None:
    _skriv(tmp_path, monkeypatch, {"backend_name": "Claude", "provider": "claude",
                                   "model": "claude-opus-4-8", "base_url": "",
                                   "temperature": 0.3, "extra_body": {"a": 1}})
    assert llm_config_cli.main(["--model", "claude-haiku-4-5-20251001"]) == 0
    assert _sparad()["temperature"] == 0.3
    assert _sparad()["extra_body"] == {"a": 1}


def test_cli_provider_switch_drops_sampling(tmp_path, monkeypatch, capsys) -> None:
    _skriv(tmp_path, monkeypatch, {"backend_name": "Claude", "provider": "claude",
                                   "model": "claude-opus-4-8", "base_url": "",
                                   "temperature": 0.3, "extra_body": {"a": 1}})
    assert llm_config_cli.main(["--provider", "openai"]) == 0
    assert "temperature" not in _sparad()
    assert "extra_body" not in _sparad()
