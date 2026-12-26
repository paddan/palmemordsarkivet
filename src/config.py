"""Delad LLM-konfiguration med stöd för flera namngivna profiler.

Lagras i ``generated/llm_config.json`` som
``{"profiles": {namn: {backend_name, provider, model, base_url, api_key_env}},
"default": namn}``.
``load()``/``save()`` behålls bakåtkompatibla mot default-profilen så befintliga
konsumenter (llm_correct, extract_entities m.fl.) fortsätter fungera oförändrat.
"""
from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

import llm_usage

ROOT = Path(__file__).resolve().parents[1]
CONFIG_FILE = ROOT / "generated" / "llm_config.json"

_DEFAULTS: dict = {
    "backend_name": "Claude",
    "provider": "claude",
    "model": "claude-opus-4-8",
    "base_url": "",
}

DEFAULT_PROFILE_NAME = "Standard"
# Namnet på den profil som är förstahandsval för webbsök. Hör till LLM-konfigurationen
# (den väljs bland profilerna), inte till sökinställningarna.
SEARCH_DEFAULT_KEY = "web_search_default"
# Profilen som översätter sidor vid inläsningen. Tomt = ingen är vald.
TRANSLATE_DEFAULT_KEY = "translate_default"


def resolve_runtime_profile(
    profile: Mapping[str, object],
    catalog: Mapping[str, Mapping[str, object]],
    *,
    environ: Mapping[str, str] | None = None,
) -> dict:
    """Slå ihop sparad profil med backend-defaults och lös hemlighet via env.

    Bara miljövariabelns namn lagras i profilen. Kända backends fortsätter
    använda sin katalogdefinierade ``env`` när profilen saknar ``api_key_env``.
    """
    env = os.environ if environ is None else environ
    fallback_name = next(iter(catalog))
    requested_name = str(profile.get("backend_name") or fallback_name)
    if requested_name not in catalog:
        # Aldrig tyst falla tillbaka: en profil med borttaget/omdöpt backend-namn
        # skulle då köra mot fel LLM med fel modellnamn och kostnadsmodell.
        raise ValueError(
            f"Okänt LLM-backend {requested_name!r} i profilen. "
            f"Tillgängliga: {', '.join(repr(name) for name in catalog)}."
        )
    backend_name = requested_name
    backend = catalog[backend_name]
    api_key_env = str(profile.get("api_key_env") or backend.get("env") or "").strip()
    return {
        **backend,
        "backend_name": backend_name,
        "kind": str(backend.get("kind") or profile.get("provider") or ""),
        "model": str(profile.get("model") or backend.get("model") or ""),
        "base_url": str(profile.get("base_url") or backend.get("base_url") or ""),
        "api_key_env": api_key_env,
        "api_key": env.get(api_key_env, "") if api_key_env else "",
        # Priser hör till profilen (USD per 1M token); tomt = kostnaden okänd.
        "prices": llm_usage.prices_from_profile(profile),
        # Modellinställningar (temperatur m.m.); tomt = modellens/serverns standard.
        "sampling": sampling_from_profile(profile),
    }


# Valfria modellinställningar i en profil och deras tillåtna intervall (OpenAI-API:ets).
SAMPLING_RANGES: dict[str, tuple[float, float]] = {
    "temperature": (0.0, 2.0),
    "top_p": (0.0, 1.0),
    "presence_penalty": (-2.0, 2.0),
}
# Nycklarna som hör till tjänsten: behålls när tjänsten behålls, rensas vid tjänstebyte
# (``extra_body`` är leverantörsspecifik och skulle annars skickas till fel API).
PROFILE_SAMPLING_KEYS: tuple[str, ...] = (*SAMPLING_RANGES, "extra_body")


def sampling_from_profile(profile: Mapping[str, object]) -> dict:
    """Profilens modellinställningar, kontrollerade; höjer ``ValueError`` vid fel värde.

    Ett fel värde ska stoppa körningen före första anropet i stället för att ge
    HTTP 400 på varje sida eller tyst ignoreras.
    """
    ut: dict = {}
    for falt, (lagst, hogst) in SAMPLING_RANGES.items():
        varde = profile.get(falt)
        if varde is None:
            continue
        if isinstance(varde, bool) or not isinstance(varde, (int, float)):
            raise ValueError(f"{falt} måste vara ett tal, inte {varde!r}.")
        if not lagst <= varde <= hogst or (falt == "top_p" and varde == 0):
            raise ValueError(f"{falt} {varde} ligger utanför {lagst}–{hogst}.")
        ut[falt] = float(varde)
    extra = profile.get("extra_body")
    if extra is not None:
        if not isinstance(extra, dict):
            raise ValueError("extra_body måste vara ett JSON-objekt.")
        if extra:
            ut["extra_body"] = dict(extra)
    return ut


def extra_body_from_text(text: str) -> dict | None:
    """Tolka Admins JSON-fält för ``extra_body``; tomt ger ``None``."""
    if not text.strip():
        return None
    try:
        varde = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Extra parametrar är inte giltig JSON: {exc.msg} (rad {exc.lineno}).") \
            from exc
    if not isinstance(varde, dict):
        raise ValueError("Extra parametrar måste vara ett JSON-objekt, t.ex. {\"nyckel\": 1}.")
    return varde


def sampling_kwargs(cfg: Mapping[str, object], *, extra_body: Mapping | None = None) -> dict:
    """Argument till ``chat.completions.create`` ur en upplöst profil.

    Gäller bara OpenAI-kompatibla backends (Claude-vägen har inga sådana parametrar).
    ``extra_body`` från anroparen slås ihop med profilens; profilens värde vinner vid
    samma nyckel, eftersom det är operatörens uttryckliga val för just den modellen.
    """
    if cfg.get("kind") != "openai":
        return {}
    sampling = cfg.get("sampling")
    sampling = sampling if isinstance(sampling, Mapping) else {}
    ut = {k: v for k, v in sampling.items() if k != "extra_body"}
    body = {**(extra_body or {}), **(sampling.get("extra_body") or {})}
    if body:
        ut["extra_body"] = body
    return ut


# Lokala OpenAI-kompatibla servrar (oMLX, LM Studio, Ollama) körs utan nyckel;
# klienterna skickar då en platshållare ("local").
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def is_local_endpoint(base_url: str) -> bool:
    """Sant när ``base_url`` pekar på den egna maskinen."""
    return (urlsplit(base_url or "").hostname or "") in LOCAL_HOSTS


def missing_api_key(cfg: Mapping[str, object]) -> bool:
    """Sant när en OpenAI-kompatibel profil behöver en nyckel som saknas i miljön.

    En lokal endpoint kräver ingen nyckel även om katalogen anger en
    miljövariabel (oMLX:s ``OMLX_API_KEY`` behövs bara om servern har en satt).
    """
    if cfg.get("kind") != "openai" or not cfg.get("api_key_env") or cfg.get("api_key"):
        return False
    return not is_local_endpoint(str(cfg.get("base_url") or ""))


def profile_cache_key(name: str, profile: Mapping[str, object]) -> tuple[str, str, str, str]:
    """Stabil identitet för resultat som beror på vald LLM-profil."""
    return (
        name,
        str(profile.get("backend_name") or ""),
        str(profile.get("model") or ""),
        str(profile.get("base_url") or ""),
    )


def load_all() -> dict:
    """Returnera profilkatalogen, standardprofilen och webbsökets förstahandsval."""
    profiles: dict[str, dict] = {}
    default = DEFAULT_PROFILE_NAME
    stored: dict = {}

    if CONFIG_FILE.exists():
        try:
            laddad = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            stored = laddad if isinstance(laddad, dict) else {}
            if isinstance(stored, dict) and isinstance(stored.get("profiles"), dict) and stored["profiles"]:
                for name, profile in stored["profiles"].items():
                    profiles[name] = {**_DEFAULTS, **profile}
                default = stored.get("default", next(iter(profiles)))
            elif isinstance(stored, dict):
                # Migrera gammalt en-profil-format.
                profiles[DEFAULT_PROFILE_NAME] = {**_DEFAULTS, **stored}
        except (OSError, ValueError):
            pass

    if not profiles:
        profiles[DEFAULT_PROFILE_NAME] = dict(_DEFAULTS)

    if default not in profiles:
        default = next(iter(profiles))

    return {
        "profiles": profiles,
        "default": default,
        SEARCH_DEFAULT_KEY: str(stored.get(SEARCH_DEFAULT_KEY) or ""),
        TRANSLATE_DEFAULT_KEY: str(stored.get(TRANSLATE_DEFAULT_KEY) or ""),
    }


def load() -> dict:
    """Returnera default-profilens config (bakåtkompatibel med gammalt format)."""
    all_cfg = load_all()
    cfg: dict = all_cfg["profiles"].get(all_cfg["default"], dict(_DEFAULTS))
    return cfg


def load_profile(name: str | None = None) -> dict:
    """Returnera namngiven profil eller default-profilen när ``name`` saknas.

    Ett explicit profilnamn måste finnas. Att annars tyst återgå till Claude
    skulle kunna skicka ett jobb till fel LLM och fel kostnadsmodell.
    """
    all_cfg = load_all()
    name = name or all_cfg["default"]
    profiles: dict[str, dict] = all_cfg["profiles"]
    if name not in profiles:
        available = ", ".join(repr(profile_name) for profile_name in profiles)
        raise ValueError(
            f"Okänd LLM-konfiguration {name!r}. Tillgängliga: {available}."
        )
    return profiles[name]


def save(cfg: dict) -> None:
    """Spara ``cfg`` som default-profilens config (bakåtkompatibel)."""
    all_cfg = load_all()
    all_cfg["profiles"][all_cfg["default"]] = cfg
    _write(all_cfg)


def save_profiles(
    profiles: dict[str, dict], default: str, web_search_default: str | None = None,
    translate_default: str | None = None,
) -> None:
    """Spara hela profilkatalogen och default-namnet.

    ``web_search_default`` och ``translate_default`` bevaras orörda när de inte
    anges — de sätts i LLM-formuläret och får inte nollas av att en profil sparas.
    """
    if web_search_default is None:
        web_search_default = load_all().get(SEARCH_DEFAULT_KEY, "")
    if translate_default is None:
        translate_default = load_all().get(TRANSLATE_DEFAULT_KEY, "")
    _write(
        {
            "profiles": profiles,
            "default": default,
            SEARCH_DEFAULT_KEY: web_search_default,
            TRANSLATE_DEFAULT_KEY: translate_default,
        }
    )


def load_search_default() -> str:
    """Profilnamnet som är förstahandsval för webbsök ('' = auto)."""
    namn = str(load_all().get(SEARCH_DEFAULT_KEY) or "").strip()
    # En borttagen eller omdöpt profil får inte bli ett dött förstahandsval.
    return namn if namn in load_all()["profiles"] else ""


def save_search_default(name: str) -> None:
    """Sätt (eller rensa med tom sträng) förstahandsvalet för webbsök."""
    all_cfg = load_all()
    all_cfg[SEARCH_DEFAULT_KEY] = str(name or "").strip()
    _write(all_cfg)


def load_translate_default() -> str:
    """Profilen som är vald för översättning ('' = ingen, eller en borttagen profil)."""
    all_cfg = load_all()
    name = all_cfg[TRANSLATE_DEFAULT_KEY].strip()
    return name if name in all_cfg["profiles"] else ""


def save_translate_default(name: str) -> None:
    """Sätt (eller rensa med tom sträng) profilen för översättning."""
    all_cfg = load_all()
    all_cfg[TRANSLATE_DEFAULT_KEY] = str(name or "").strip()
    _write(all_cfg)


def _write(all_cfg: dict) -> None:
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(
        json.dumps(all_cfg, indent=2, ensure_ascii=False), encoding="utf-8"
    )
