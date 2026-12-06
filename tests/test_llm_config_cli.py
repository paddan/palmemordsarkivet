"""Tester för llm_config_cli — visa/sätta LLM-konfig utan webgränssnittet."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import config  # noqa: E402
import llm_config_cli  # noqa: E402


def test_resolve_runtime_profile_uses_selected_model_and_secret_env() -> None:
    profile = {
        "backend_name": "OpenAI-kompatibel",
        "provider": "openai",
        "model": "privat-modell",
        "base_url": "https://llm.example/v1",
        "api_key_env": "PRIVATE_LLM_TOKEN",
    }
    catalog = {
        "OpenAI-kompatibel": {
            "kind": "openai",
            "model": "fallback",
            "base_url": "http://localhost:11434/v1",
            "env": None,
        }
    }

    runtime = config.resolve_runtime_profile(
        profile, catalog, environ={"PRIVATE_LLM_TOKEN": "hemlig"}
    )

    assert runtime["model"] == "privat-modell"
    assert runtime["api_key"] == "hemlig"
    assert runtime["api_key_env"] == "PRIVATE_LLM_TOKEN"


def test_resolve_runtime_profile_keeps_known_backend_env_compatible() -> None:
    profile = {
        "backend_name": "OpenAI",
        "provider": "openai",
        "model": "gpt-test",
        "base_url": "",
    }
    catalog = {
        "OpenAI": {
            "kind": "openai",
            "model": "gpt-default",
            "base_url": "https://api.openai.com/v1",
            "env": "OPENAI_API_KEY",
        }
    }

    runtime = config.resolve_runtime_profile(
        profile, catalog, environ={"OPENAI_API_KEY": "bakåtkompatibel"}
    )

    assert runtime["api_key"] == "bakåtkompatibel"
    assert runtime["api_key_env"] == "OPENAI_API_KEY"


def test_resolve_runtime_profile_exposes_profile_prices() -> None:
    """Räknaren i Utredning behöver profilens priser (USD per 1M token)."""
    profile = {
        "backend_name": "DeepSeek",
        "model": "deepseek-v4-flash",
        "input_price_usd": 0.14,
        "output_price_usd": 0.28,
        "cache_hit_price_usd": 0.0028,
    }
    catalog = {
        "DeepSeek": {
            "kind": "openai",
            "model": "deepseek-v4-flash",
            "base_url": "https://api.deepseek.com/v1",
            "env": "DEEPSEEK_API_KEY",
        }
    }

    runtime = config.resolve_runtime_profile(profile, catalog, environ={})

    assert runtime["prices"] == {"input": 0.14, "output": 0.28, "cache_hit": 0.0028}
    # Utan priser ska nyckeln vara tom, inte ärva någon annan profils siffror.
    utan = config.resolve_runtime_profile(
        {"backend_name": "DeepSeek"}, catalog, environ={}
    )
    assert utan["prices"] == {}


def test_profile_cache_key_changes_with_selected_profile() -> None:
    profile_a = {"backend_name": "Claude", "model": "claude-a", "base_url": ""}
    profile_b = {"backend_name": "Claude", "model": "claude-b", "base_url": ""}

    assert config.profile_cache_key("A", profile_a) != config.profile_cache_key("B", profile_b)


def test_load_profile_rejects_unknown_explicit_name(tmp_path, monkeypatch) -> None:
    _patch_cfg(tmp_path, monkeypatch)
    config.CONFIG_FILE.write_text(
        json.dumps(
            {
                "profiles": {"Standard": {}, "Snabb": {}},
                "default": "Standard",
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Okänd LLM-konfiguration 'Saknas'.*"):
        config.load_profile("Saknas")


def _patch_cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "llm_config.json")


def _stored_profile(tmp_path) -> dict:
    stored = json.loads((tmp_path / "llm_config.json").read_text(encoding="utf-8"))
    return stored["profiles"][stored["default"]]


def test_show_without_file_uses_defaults(tmp_path, monkeypatch, capsys) -> None:
    _patch_cfg(tmp_path, monkeypatch)
    assert llm_config_cli.main([]) == 0
    out = capsys.readouterr().out
    assert "claude" in out
    assert "ingen sparad konfig" in out


def test_set_model_persists(tmp_path, monkeypatch, capsys) -> None:
    _patch_cfg(tmp_path, monkeypatch)
    assert llm_config_cli.main(["--model", "claude-haiku-4-5-20251001"]) == 0
    stored = _stored_profile(tmp_path)
    assert stored["model"] == "claude-haiku-4-5-20251001"
    assert stored["provider"] == "claude"


def test_provider_switch_resets_model_to_default(tmp_path, monkeypatch, capsys) -> None:
    _patch_cfg(tmp_path, monkeypatch)
    llm_config_cli.main(["--model", "claude-opus-4-8"])
    assert llm_config_cli.main(["--provider", "openai"]) == 0
    stored = _stored_profile(tmp_path)
    assert stored["provider"] == "openai"
    assert stored["model"] == "gpt-4o-mini"
    assert stored["backend_name"] == "OpenAI"


def test_provider_switch_with_model_keeps_it(tmp_path, monkeypatch) -> None:
    _patch_cfg(tmp_path, monkeypatch)
    llm_config_cli.main(["--provider", "openai", "--model", "deepseek-chat",
                         "--base-url", "https://api.deepseek.com/v1"])
    stored = _stored_profile(tmp_path)
    assert stored["model"] == "deepseek-chat"
    assert stored["base_url"] == "https://api.deepseek.com/v1"


def test_set_model_keeps_profile_prices(tmp_path, monkeypatch, capsys) -> None:
    """CLI:ns meny skriver om profilen — priserna får inte tappas på vägen."""
    _patch_cfg(tmp_path, monkeypatch)
    config.CONFIG_FILE.write_text(
        json.dumps(
            {
                "profiles": {
                    "Standard": {
                        "backend_name": "Claude",
                        "provider": "claude",
                        "model": "claude-opus-4-8",
                        "base_url": "",
                        "input_price_usd": 5.0,
                        "output_price_usd": 25.0,
                    }
                },
                "default": "Standard",
            }
        ),
        encoding="utf-8",
    )

    assert llm_config_cli.main(["--model", "claude-haiku-4-5-20251001"]) == 0

    stored = _stored_profile(tmp_path)
    assert stored["model"] == "claude-haiku-4-5-20251001"
    assert stored["input_price_usd"] == 5.0
    assert stored["output_price_usd"] == 25.0


def test_provider_switch_drops_prices_for_old_service(tmp_path, monkeypatch, capsys) -> None:
    """Priserna hör till tjänsten: ett tjänstebyte får inte ärva dem."""
    _patch_cfg(tmp_path, monkeypatch)
    config.CONFIG_FILE.write_text(
        json.dumps(
            {
                "profiles": {
                    "Standard": {
                        "backend_name": "Claude",
                        "provider": "claude",
                        "model": "claude-opus-4-8",
                        "base_url": "",
                        "input_price_usd": 5.0,
                    }
                },
                "default": "Standard",
            }
        ),
        encoding="utf-8",
    )

    assert llm_config_cli.main(["--provider", "openai"]) == 0

    assert "input_price_usd" not in _stored_profile(tmp_path)


def test_invalid_provider_exits_2(tmp_path, monkeypatch, capsys) -> None:
    _patch_cfg(tmp_path, monkeypatch)
    assert llm_config_cli.main(["--provider", "gemini"]) == 2


def test_reset_removes_file(tmp_path, monkeypatch) -> None:
    _patch_cfg(tmp_path, monkeypatch)
    llm_config_cli.main(["--model", "x"])
    assert (tmp_path / "llm_config.json").exists()
    assert llm_config_cli.main(["--reset"]) == 0
    assert not (tmp_path / "llm_config.json").exists()


def test_reset_with_other_flags_exits_2(tmp_path, monkeypatch) -> None:
    _patch_cfg(tmp_path, monkeypatch)
    assert llm_config_cli.main(["--reset", "--model", "x"]) == 2


def _reader(answers):
    """Fejkad input() som matar svar i tur och ordning."""
    it = iter(answers)

    def read(_prompt=""):
        return next(it)

    return read


def test_menu_selects_backend_and_model(tmp_path, monkeypatch) -> None:
    _patch_cfg(tmp_path, monkeypatch)
    import backends
    monkeypatch.setattr(backends, "fetch_models", lambda base_url, api_key: [])
    names = list(backends.BACKENDS)
    deepseek_idx = names.index("DeepSeek") + 1
    # Backend = DeepSeek, modell = nr 2 (deepseek-v4-pro ur statisk fallback).
    read = _reader([str(deepseek_idx), "2"])
    assert llm_config_cli.run_menu(read=read, out=lambda *_: None) == 0
    stored = _stored_profile(tmp_path)
    assert stored["backend_name"] == "DeepSeek"
    assert stored["provider"] == "openai"
    assert stored["model"] == "deepseek-v4-pro"
    assert stored["base_url"] == "https://api.deepseek.com/v1"


def test_menu_custom_model_name(tmp_path, monkeypatch) -> None:
    _patch_cfg(tmp_path, monkeypatch)
    import backends
    names = list(backends.BACKENDS)
    claude_idx = names.index("Claude") + 1
    n_models = len(backends.BACKENDS["Claude"]["models"])
    # Claude, sedan "skriv eget namn"-alternativet (sista numret), sedan namnet.
    read = _reader([str(claude_idx), str(n_models + 1), "claude-future-9"])
    assert llm_config_cli.run_menu(read=read, out=lambda *_: None) == 0
    stored = _stored_profile(tmp_path)
    assert stored["backend_name"] == "Claude"
    assert stored["provider"] == "claude"
    assert stored["model"] == "claude-future-9"


def test_menu_default_backend_on_empty_input(tmp_path, monkeypatch) -> None:
    _patch_cfg(tmp_path, monkeypatch)
    import backends
    # Spara först en config så default blir den, tryck Enter (tomt) på båda valen.
    llm_config_cli.main(["--provider", "openai", "--model", "gpt-4o-mini"])
    monkeypatch.setattr(backends, "fetch_models", lambda base_url, api_key: [])
    read = _reader(["", ""])
    assert llm_config_cli.run_menu(read=read, out=lambda *_: None) == 0
    stored = _stored_profile(tmp_path)
    assert stored["backend_name"] == "OpenAI"
    assert stored["model"] == "gpt-4o-mini"


def test_menu_backend_switch_does_not_reuse_old_endpoint(tmp_path, monkeypatch) -> None:
    """Regression: ett backendbyte fick tidigare med sig den gamla profilens URL."""
    _patch_cfg(tmp_path, monkeypatch)
    config.CONFIG_FILE.write_text(
        json.dumps(
            {
                "profiles": {
                    "Standard": {
                        "backend_name": "OpenAI-kompatibel (custom)",
                        "provider": "openai",
                        "model": "llama3.1:8b",
                        "base_url": "http://localhost:9999/v1",
                        "api_key_env": "PRIVATE_LLM_TOKEN",
                    }
                },
                "default": "Standard",
            }
        ),
        encoding="utf-8",
    )
    import backends
    monkeypatch.setattr(backends, "fetch_models", lambda base_url, api_key: [])
    names = list(backends.BACKENDS)
    openai_idx = names.index("OpenAI") + 1
    read = _reader([str(openai_idx), "1"])

    assert llm_config_cli.run_menu(read=read, out=lambda *_: None) == 0

    stored = _stored_profile(tmp_path)
    assert stored["backend_name"] == "OpenAI"
    assert stored["base_url"] == "https://api.openai.com/v1"
    assert "api_key_env" not in stored


def test_menu_keeps_env_and_url_without_asking_for_key(tmp_path, monkeypatch) -> None:
    """Samma backend: URL och api_key_env bevaras och nyckeln läses ur miljön."""
    _patch_cfg(tmp_path, monkeypatch)
    config.CONFIG_FILE.write_text(
        json.dumps(
            {
                "profiles": {
                    "Standard": {
                        "backend_name": "OpenAI-kompatibel (custom)",
                        "provider": "openai",
                        "model": "llama3.1:8b",
                        "base_url": "http://localhost:9999/v1",
                        "api_key_env": "PRIVATE_LLM_TOKEN",
                    }
                },
                "default": "Standard",
            }
        ),
        encoding="utf-8",
    )
    import backends
    sedda: dict[str, str] = {}

    def fake_fetch(base_url, api_key):
        sedda["base_url"] = base_url
        sedda["api_key"] = api_key
        return []

    monkeypatch.setattr(backends, "fetch_models", fake_fetch)
    monkeypatch.setenv("PRIVATE_LLM_TOKEN", "hemlig")
    prompts: list[str] = []

    def read(prompt=""):
        prompts.append(prompt)
        return ""

    assert llm_config_cli.run_menu(read=read, out=lambda *_: None) == 0

    stored = _stored_profile(tmp_path)
    assert stored["base_url"] == "http://localhost:9999/v1"
    assert stored["api_key_env"] == "PRIVATE_LLM_TOKEN"
    assert stored["model"] == "llama3.1:8b"
    assert sedda == {"base_url": "http://localhost:9999/v1", "api_key": "hemlig"}
    assert not any("API-nyckel" in prompt for prompt in prompts)


def test_noarg_non_tty_still_prints_config(tmp_path, monkeypatch, capsys) -> None:
    # Pytest-stdin är ingen TTY → no-arg ska skriva ut config, inte starta meny.
    _patch_cfg(tmp_path, monkeypatch)
    assert llm_config_cli.main([]) == 0
    assert "claude" in capsys.readouterr().out


def test_menu_handles_eof_gracefully(tmp_path, monkeypatch) -> None:
    # Ctrl-D (EOFError) vid en prompt ska ge ren avbrytning, inte traceback.
    _patch_cfg(tmp_path, monkeypatch)

    def read(_prompt=""):
        raise EOFError

    assert llm_config_cli.run_menu(read=read, out=lambda *_: None) == 1


def test_run_llm_config_logs_through_context(tmp_path, monkeypatch) -> None:
    # Som admin-jobb ska statusutskrifterna gå via ctx.log (jobbloggen),
    # inte försvinna i processens stdout.
    _patch_cfg(tmp_path, monkeypatch)
    logs: list[str] = []

    class FakeCtx:
        def log(self, message: str, *, level: str = "info") -> None:
            logs.append(message)

    assert llm_config_cli.run_llm_config(
        provider="openai", model=None, base_url=None, reset=False, context=FakeCtx()
    ) == 0
    assert any("Provider bytt" in msg for msg in logs)
    assert any("provider:  openai" in msg for msg in logs)
    assert any("model:     gpt-4o-mini" in msg for msg in logs)


def test_resolve_runtime_profile_rejects_unknown_backend_name() -> None:
    """Regression: okänt backend-namn fick tidigare tyst köra mot Claude.

    Annars skickas ett jobb till fel LLM med fel modellnamn och kostnad.
    """
    profile = {
        "backend_name": "Borttagen backend",
        "provider": "openai",
        "model": "gpt-test",
        "base_url": "https://llm.example/v1",
    }
    catalog = {
        "Claude": {"kind": "claude", "model": "claude-opus", "base_url": "", "env": None},
    }

    with pytest.raises(ValueError, match="Borttagen backend"):
        config.resolve_runtime_profile(profile, catalog, environ={})


@pytest.mark.parametrize("url, lokal", [
    ("http://127.0.0.1:8000/v1", True),
    ("http://localhost:1234/v1", True),
    ("http://LOCALHOST:1234/v1", True),
    ("http://[::1]:8000/v1", True),
    ("https://openrouter.ai/api/v1", False),
    ("http://192.168.1.10:8000/v1", False),
    ("", False),
])
def test_is_local_endpoint(url, lokal) -> None:
    assert config.is_local_endpoint(url) is lokal


@pytest.mark.parametrize("cfg, saknas", [
    # Lokal endpoint: nyckeln behövs inte även om katalogen anger en variabel.
    ({"kind": "openai", "api_key_env": "OMLX_API_KEY", "api_key": "",
      "base_url": "http://127.0.0.1:8000/v1"}, False),
    # Fjärr-endpoint utan nyckel avvisas.
    ({"kind": "openai", "api_key_env": "OMLX_API_KEY", "api_key": "",
      "base_url": "http://192.168.1.10:8000/v1"}, True),
    ({"kind": "openai", "api_key_env": "OPENAI_API_KEY", "api_key": "",
      "base_url": ""}, True),
    ({"kind": "openai", "api_key_env": "OPENAI_API_KEY", "api_key": "x",
      "base_url": ""}, False),
    ({"kind": "openai", "api_key_env": "", "api_key": "", "base_url": ""}, False),
    # Claude-vägen har egen nyckelhantering.
    ({"kind": "claude", "api_key_env": "ANTHROPIC_API_KEY", "api_key": "",
      "base_url": ""}, False),
])
def test_missing_api_key(cfg, saknas) -> None:
    assert config.missing_api_key(cfg) is saknas
