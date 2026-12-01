"""Delad LLM-backend-katalog — en sanning för Utredning-sidan och llm_config_cli.

Innehåller listan över valbara backends (Claude/OpenAI/DeepSeek/OpenRouter/oMLX/custom),
modell-filtret och hjälpfunktioner för att hämta tillgängliga modeller — och,
där leverantören anger det (t.ex. OpenRouter), deras pris — från en
OpenAI-kompatibel /v1/models-endpoint. Konsumeras av:

* ``Utredning.py`` — sidofältets backend-/modellval (cachar fetch via st.cache_data)
* ``admin_ui.py`` — profilformulärets modell- och prisfält (``fetch_model_pricing``)
* ``llm_config_cli.py`` — den interaktiva menyn (samma val utan webgränssnitt)
"""
from __future__ import annotations

from urllib.parse import urlsplit

# Värdnamn i en LLM-profil → den sök-API som hör till leverantören. Ligger här
# (och inte i mcp_server) så att både servern och adminformuläret kan avgöra om en
# profil alls kan söka, utan att dra in den tunga MCP-modulen.
SEARCH_PROVIDER_HOSTS: dict[str, str] = {
    "openrouter.ai": "openrouter",
    "api.openai.com": "openai",
    "api.anthropic.com": "anthropic",
}


def provider_from_endpoint(base_url: object, kind: object = None) -> str | None:
    """Sökleverantör ur en LLM-profols endpoint, eller None om den inte kan söka."""
    if str(kind or "").strip().lower() == "claude":
        return "anthropic"
    host = urlsplit(str(base_url or "")).netloc.lower().removeprefix("www.")
    return SEARCH_PROVIDER_HOSTS.get(host)


# Backend-katalog. ``kind`` matchar provider-nyckeln i generated/llm_config.json
# (claude/openai). ``models`` är den statiska fallback-listan; ``base_url``/``env``
# styr om live-modeller kan hämtas; ``configurable`` markerar backends där
# endpoint-URL och modellnamn matas in fritt.
BACKENDS: dict[str, dict] = {
    "Claude": {
        "kind": "claude",
        "model": "claude-opus-4-8",
        "models": [
            "claude-opus-4-8",
            "claude-opus-4-7",
            "claude-sonnet-4-6",
            "claude-haiku-4-5-20251001",
        ],
    },
    "OpenAI": {
        "kind": "openai",
        "model": "gpt-4o",
        "models": ["gpt-5", "gpt-5-mini", "gpt-4.1", "gpt-4.1-mini", "gpt-4o", "gpt-4o-mini", "o3", "o3-pro", "o4-mini"],
        "base_url": "https://api.openai.com/v1",
        "env": "OPENAI_API_KEY",
    },
    "DeepSeek": {
        "kind": "openai",
        # Dessa är de aktuella API-ID:n som DeepSeek publicerar. /v1/models
        # hämtas när endpointen går att nå; listan är bara reserv för offline.
        "model": "deepseek-v4-flash",
        "models": [
            "deepseek-v4-flash",
            "deepseek-v4-pro",
            "deepseek-v4-flash-vision-exp",
        ],
        "base_url": "https://api.deepseek.com/v1",
        "env": "DEEPSEEK_API_KEY",
    },
    "OpenRouter": {
        "kind": "openai",
        # Modellistan hämtas live från /v1/models — den publika endpointen kräver
        # ingen nyckel. Statiska listan är bara offline-reserv och default.
        "model": "openai/gpt-4o",
        "models": ["openai/gpt-4o"],
        "base_url": "https://openrouter.ai/api/v1",
        "env": "OPENROUTER_API_KEY",
    },
    "oMLX (lokal)": {
        "kind": "openai",
        # Listan är reserv för offline; /v1/models hämtas live när servern går
        # att nå. Modellerna är de som oMLX-servern annonserar.
        "model": "gemma-4-31B-it-qat-4bit",
        "models": [
            "gemma-4-31B-it-qat-4bit",
            "gemma-4-31B-it-qat-4bit:gemma4",
            "gemma-4-31B-it-qat-assistant-mxfp8",
            "Inkling-2-Mini-oQ4e-mtp",
            "Qwen3.8-Flash-Next-oQ2.5e-fp16-mtp",
        ],
        "base_url": "http://127.0.0.1:8000/v1",
        "env": "OMLX_API_KEY",
        "configurable": True,
    },
    "OpenAI-kompatibel (custom)": {
        "kind": "openai",
        "model": "llama3.1:8b",
        "models": ["llama3.1:8b"],
        "base_url": "http://localhost:1234/v1",
        "env": None,
        "configurable": True,
    },
}

# Modellnamn som filtreras bort ur en /v1/models-lista (embedding/ljud/bild m.m.).
MODEL_SKIP_SUBSTRINGS = {
    "embedding", "tts", "whisper", "dall", "instruct",
    "realtime", "audio", "transcription", "moderation",
    "babbage", "davinci", "search",
    # OpenRouter: :batch-slugarna går bara mot /api/beta/batches, inte chat
    # completions — valbara i listan skulle de ge "no endpoints found".
    ":batch",
}


def _get_json(url: str, headers: dict[str, str]) -> dict | None:
    """GET url och tolka JSON-svaret, eller None vid fel.

    Delas av fetch_models och fetch_model_pricing — båda läser samma
    /v1/models-endpoint. Använder httpx om det finns, annars stdlib urllib.
    """
    import json as _json
    from typing import cast

    try:
        import httpx
        resp = httpx.get(url, headers=headers, timeout=5.0)
        resp.raise_for_status()
        return cast(dict, resp.json())
    except ImportError:
        import urllib.request
        req = urllib.request.Request(url)
        for k, v in headers.items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return cast(dict, _json.loads(r.read()))
        except Exception:
            return None
    except Exception:
        return None


def fetch_models(base_url: str, api_key: str) -> list[str]:
    """Hämta tillgängliga modeller från en OpenAI-kompatibel /v1/models-endpoint.

    Returnerar en sorterad lista med modell-id, eller [] vid fel/saknad endpoint.
    """
    url = base_url.rstrip("/") + "/models"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    data = _get_json(url, headers)
    if data is None:
        return []
    return sorted(m["id"] for m in data.get("data", []))


# Pricing-nycklar i ett OpenRouter-liknande pricing-objekt (USD per token) →
# motsvarande fält i en LLM-profil (USD per 1M token).
_PRICING_FIELD_MAP = {
    "prompt": "input_price_usd",
    "completion": "output_price_usd",
    "input_cache_read": "cache_hit_price_usd",
}


def fetch_model_pricing(base_url: str, api_key: str) -> dict[str, dict[str, float]]:
    """Hämta pris per modell från /v1/models, omräknat till USD per 1M token.

    Vissa OpenAI-kompatibla endpoints (t.ex. OpenRouter) anger ett pricing-objekt
    per modell med USD per token. Leverantörer som inte gör det (OpenAI, DeepSeek)
    eller modeller utan tolkningsbar prisdata utelämnas helt ur resultatet, så
    Admin kan falla tillbaka på manuell inmatning för dem.
    """
    url = base_url.rstrip("/") + "/models"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    data = _get_json(url, headers)
    if data is None:
        return {}

    from decimal import Decimal, InvalidOperation

    pricing: dict[str, dict[str, float]] = {}
    for entry in data.get("data", []):
        model_id = entry.get("id")
        raw_pricing = entry.get("pricing")
        if not model_id or not isinstance(raw_pricing, dict):
            continue
        parsed: dict[str, float] = {}
        for raw_key, payload_key in _PRICING_FIELD_MAP.items():
            value = raw_pricing.get(raw_key)
            if value is None:
                continue
            try:
                # Decimal på råsträngen i stället för float(value) * 1_000_000
                # — den binära flyttalsmultiplikationen gav brus som
                # 0.19999999999999998 i stället för 0.2 för vissa priser.
                parsed[payload_key] = float(Decimal(str(value)) * 1_000_000)
            except (TypeError, ValueError, InvalidOperation):
                continue
        if parsed:
            pricing[model_id] = parsed
    return pricing


def available_models(backend: dict, api_key: str = "", fetcher=None) -> list[str]:
    """Returnera valbara modeller för en backend.

    Har backenden en /v1/models-endpoint (``base_url`` satt) hämtas live-listan
    via ``fetcher`` (default fetch_models), brusmodeller filtreras bort med
    MODEL_SKIP_SUBSTRINGS, och vid tomt/fel-resultat faller vi tillbaka på den
    statiska ``models``-listan. Backends utan ``base_url`` (t.ex. Claude)
    returnerar alltid sin statiska lista. ``fetcher`` låter Utredning-sidan skicka in sin
    st.cache_data-cachade variant så /v1/models inte slås upp på varje rerun.
    """
    static = list(backend.get("models", []))
    if not backend.get("base_url"):
        return static
    fetched = (fetcher or fetch_models)(backend["base_url"], api_key)
    fetched = sorted(
        m for m in fetched
        if not any(s in m.lower() for s in MODEL_SKIP_SUBSTRINGS)
    )
    return fetched or static
