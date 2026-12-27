"""LLM-agenten för omaskning: verktygsloop för OpenAI och Claude."""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import sys
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import config as _llm_config
import llm_usage
import web_log
from unmasking.tools import (
    _ensure_rag_path,
    active_tools,
    run_tool,
    web_urls_from_text,
)
from unmasking.validation import (
    RESPONSE_SCHEMA,
    SYSTEM_PROMPT,
    build_format_prompt,
    build_user_prompt,
    format_error,
)

try:
    from openai import AsyncOpenAI
except ImportError:  # pragma: no cover — openai ingår i web-extra
    AsyncOpenAI = None  # type: ignore[assignment,misc]

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ResultMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    query,
)

log = web_log.get_logger("omaskning.agent")

ROOT = Path(__file__).resolve().parents[2]
MCP_SERVER = Path(__file__).resolve().parents[1] / "rag" / "mcp_server.py"
MAX_TOKENS = 4000
MAX_FORSOK = 4
VANTAN_S = (2, 4, 8)
_FATALA_STATUS = {401, 402, 403}
_KOMPLETTA_SLUT = {None, "stop", "end_turn", "stop_sequence", "tool_use"}
_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {"name": "omaskning", "schema": RESPONSE_SCHEMA},
}
# (server, modell) som avvisat schemat men svarat utan det; frågas utan schema framöver.
_UTAN_SCHEMA: set[tuple[str, str]] = set()
_CLAUDE_MILJO_NAMN = (
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "OPENROUTER_API_KEY",
    "OPENAI_API_KEY",
    "PATH",
    "HOME",
    "VIRTUAL_ENV",
    "NEO4J_URI",
    "NEO4J_USER",
    "EMBED_MODEL",
)


class AgentError(Exception):
    """Ett mål kunde inte behandlas av agenten."""


class AgentFatal(AgentError):
    """Nyckel, kredit eller kvot är slut — nya anrop ska stoppas."""


@dataclass
class AgentOutcome:
    """Resultatet av en agentkörning för ett mål."""

    text: str
    web_urls: set[str] = field(default_factory=set)
    web_searches: int = 0
    tool_calls: int = 0
    usage: dict[str, int] = field(default_factory=dict)
    cost_usd: float | None = None
    # Första svaret när det hade fel format och modellen fick frågan en gång till.
    rejected_text: str | None = None


async def _sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


def _status_code(exc: BaseException) -> int | None:
    status = getattr(exc, "status_code", None)
    if not isinstance(status, int):
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    return status if isinstance(status, int) else None


def _ar_natfel(exc: BaseException) -> bool:
    if isinstance(exc, (ConnectionError, TimeoutError, asyncio.TimeoutError)):
        return True
    namn = type(exc).__name__.lower()
    return "connection" in namn or "timeout" in namn


async def _with_retries(
    call: Callable[[], Awaitable[Any]], *, component: str
) -> Any:
    """Kör ett nätverksanrop med ontologi.llm-liknande felklassning."""
    for attempt in range(MAX_FORSOK):
        try:
            return await call()
        except (AgentFatal, AgentError):
            raise
        except Exception as exc:
            status = _status_code(exc)
            if status in _FATALA_STATUS:
                raise AgentFatal(
                    f"{component}: nyckel, kredit eller behörighet avvisades (HTTP {status})"
                ) from exc
            if status == 429:
                if attempt == MAX_FORSOK - 1:
                    raise AgentFatal(f"{component}: kvoten slut efter upprepade 429") from exc
                await _sleep(VANTAN_S[attempt])
                continue
            if (status is not None and status >= 500) or _ar_natfel(exc):
                if attempt == MAX_FORSOK - 1:
                    raise AgentError(
                        f"{component}: övergående fel efter {MAX_FORSOK} försök"
                    ) from exc
                await _sleep(VANTAN_S[attempt])
                continue
            raise AgentError(f"{component}: {type(exc).__name__}: {exc}") from exc
    raise AgentError(f"{component}: inget svar efter försök")


def _add_cost(total: float | None, value: float | None) -> float | None:
    if value is None:
        return total
    return (total or 0.0) + float(value)


def _prices(cfg: Mapping[str, object]) -> dict[str, float]:
    raw = cfg.get("prices")
    if not isinstance(raw, Mapping):
        return {}
    return {
        str(key): float(value)
        for key, value in raw.items()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    }


def _cost_from_prices(usage: Mapping[str, int], prices: Mapping[str, float]) -> float | None:
    value = llm_usage.cost_usd(usage, prices)
    return float(value) if value is not None else None


def _openai_turn_cost(usage: object, cfg: Mapping[str, object]) -> float | None:
    provider = llm_usage.provider_cost(usage)
    if provider is not None:
        return float(provider)
    parsed = llm_usage.usage_from_openai(usage)
    if parsed is None:
        return None
    return _cost_from_prices(parsed, _prices(cfg))


def _record_openai_usage(
    totals: dict, response: object, cfg: Mapping[str, object]
) -> float | None:
    response_usage = getattr(response, "usage", None)
    llm_usage.add_usage(totals, llm_usage.usage_from_openai(response_usage), None)
    return _openai_turn_cost(response_usage, cfg)


async def _create_with_schema(client: Any, kwargs: dict[str, Any]) -> Any:
    """Anropa modellen med svarsschemat, eller utan det när servern inte stöder det."""
    key = (str(getattr(client, "base_url", "")), str(kwargs["model"]))
    if key in _UTAN_SCHEMA:
        return await client.chat.completions.create(**kwargs)
    try:
        return await client.chat.completions.create(**kwargs, response_format=_RESPONSE_FORMAT)
    except Exception as exc:
        if _status_code(exc) not in {400, 422}:
            raise
        # Felet kan ha en annan orsak. Då misslyckas även anropet utan schema.
        response = await client.chat.completions.create(**kwargs)
        _UTAN_SCHEMA.add(key)
        log.info("omaskning: %s på %s avvisade svarsschemat (%s) — körs utan",
                 key[1], key[0], str(exc)[:200])
        return response


async def _close_client(client: Any) -> None:
    close = getattr(client, "close", None)
    if not callable(close):
        return
    try:
        result = close()
        if inspect.isawaitable(result):
            await result
    except Exception as exc:  # pragma: no cover — stängning får inte fälla svaret
        log.debug("kunde inte stänga LLM-klienten: %s", type(exc).__name__)


def _set_web_search_runtime(web_search: bool, profile: str, max_searches: int) -> None:
    _ensure_rag_path()
    import mcp_server  # noqa: PLC0415

    mcp_server.set_web_search_profile(profile or None)
    if web_search and max_searches > 0:
        mcp_server.set_web_search_budget(max_searches)


async def _openai_agent(
    *,
    target: Mapping[str, object],
    page_text: str,
    meta: Mapping[str, object] | None,
    cfg: Mapping[str, object],
    web_search: bool,
    web_search_profile: str,
    max_web_searches: int,
    max_turns: int,
    text_dir: Path | None,
) -> AgentOutcome:
    if AsyncOpenAI is None:  # pragma: no cover
        raise AgentError("openai-paketet saknas — installera web-extra")
    del text_dir
    web_allowed = bool(web_search and max_web_searches > 0)
    _set_web_search_runtime(web_allowed, web_search_profile, max_web_searches)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": build_user_prompt(target, page_text, meta)},
    ]
    usage_totals: dict[str, int] = {"calls": 0, "input": 0, "output": 0, "cache_hit": 0}
    web_urls: set[str] = set()
    web_searches = 0
    tool_calls = 0
    cost_total: float | None = None
    rejected_text: str | None = None
    client = AsyncOpenAI(
        api_key=str(cfg.get("api_key") or "local"),
        base_url=str(cfg.get("base_url") or "") or None,
        max_retries=0,
    )
    try:
        for turn in range(max_turns + 1):
            if turn == max_turns:
                messages.append({
                    "role": "user",
                    "content": (
                        "Tursgränsen är nådd. Svara nu med slutgiltig JSON enligt "
                        "schemat och det underlag du redan har, utan fler verktygsanrop."
                    ),
                })
                kwargs: dict[str, Any] = {
                    "model": cfg["model"],
                    "messages": messages,
                    "max_tokens": MAX_TOKENS,
                    "tool_choice": "none",
                    **_llm_config.sampling_kwargs(cfg),
                }
            else:
                tools_now = active_tools(web_allowed and web_searches < max_web_searches)
                kwargs = {
                    "model": cfg["model"],
                    "messages": messages,
                    "max_tokens": MAX_TOKENS,
                    "tools": tools_now,
                    **_llm_config.sampling_kwargs(cfg),
                }
            async def _create(kwargs: dict[str, Any] = kwargs) -> Any:
                return await _create_with_schema(client, kwargs)

            response = await _with_retries(
                _create,
                component="omaskning.openai",
            )
            cost_total = _add_cost(
                cost_total, _record_openai_usage(usage_totals, response, cfg)
            )
            choice = response.choices[0]
            message = choice.message
            finish = getattr(choice, "finish_reason", None)
            tool_calls_now = getattr(message, "tool_calls", None) or []
            if turn < max_turns and finish == "tool_calls" and tool_calls_now:
                assistant_calls = []
                for tc in tool_calls_now:
                    fn = getattr(tc, "function", None)
                    if fn is None:
                        continue
                    assistant_calls.append({
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": fn.name,
                            "arguments": fn.arguments,
                        },
                    })
                messages.append({
                    "role": "assistant",
                    "content": getattr(message, "content", None),
                    "tool_calls": assistant_calls,
                })
                for tc in tool_calls_now:
                    fn = getattr(tc, "function", None)
                    if fn is None:
                        continue
                    tool_calls += 1
                    name = str(fn.name)
                    try:
                        arguments = json.loads(fn.arguments) if fn.arguments else {}
                        if not isinstance(arguments, dict):
                            arguments = {}
                    except (json.JSONDecodeError, TypeError):
                        arguments = {}
                        result_text = "Ogiltiga verktygsargument (JSON gick inte att tolka)."
                        cost = None
                    else:
                        if name == "web_search":
                            if not (web_allowed and web_searches < max_web_searches):
                                result_text = (
                                    "Webbsökningen är inte tillgänglig (avstängd eller "
                                    "budgeten är slut)."
                                )
                                cost = None
                            else:
                                web_searches += 1
                                result_text, cost = run_tool(
                                    name, arguments, web_search=True, urls=web_urls
                                )
                                web_urls.update(web_urls_from_text(result_text))
                        else:
                            result_text, cost = run_tool(
                                name, arguments, web_search=web_allowed, urls=web_urls
                            )
                    cost_total = _add_cost(cost_total, cost)
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": result_text,
                    })
                continue
            if finish not in _KOMPLETTA_SLUT:
                raise AgentError(f"LLM-svaret avklippt ({finish})")
            if turn == max_turns and finish == "tool_calls":
                raise AgentError("modellen begärde verktyg efter tursgränsen")
            text = str(getattr(message, "content", None) or "")
            reason = format_error(text)
            if reason is not None:
                rejected_text = text
                messages += [
                    {"role": "assistant", "content": text or "(tomt svar)"},
                    {"role": "user", "content": build_format_prompt(reason)},
                ]
                retry_kwargs: dict[str, Any] = {
                    "model": cfg["model"],
                    "messages": messages,
                    "max_tokens": MAX_TOKENS,
                    "tool_choice": "none",
                    **_llm_config.sampling_kwargs(cfg),
                }

                async def _create_again(kwargs: dict[str, Any] = retry_kwargs) -> Any:
                    return await _create_with_schema(client, kwargs)

                response = await _with_retries(_create_again, component="omaskning.openai")
                cost_total = _add_cost(
                    cost_total, _record_openai_usage(usage_totals, response, cfg)
                )
                text = str(getattr(response.choices[0].message, "content", None) or "")
            return AgentOutcome(
                text=text,
                rejected_text=rejected_text,
                web_urls=web_urls,
                web_searches=web_searches,
                tool_calls=tool_calls,
                usage=usage_totals,
                cost_usd=cost_total,
            )
    finally:
        await _close_client(client)
    raise AgentError("agentloopen avslutades utan svar")


def _web_search_key_env(profile_name: str) -> str:
    try:
        profiles = _llm_config.load_all()
        profile = (profiles.get("profiles") or {}).get(profile_name)
        if not isinstance(profile, Mapping):
            return ""
        from backends import BACKENDS  # noqa: PLC0415

        resolved = _llm_config.resolve_runtime_profile(profile, BACKENDS)
        return str(resolved.get("api_key_env") or "")
    except Exception:
        return ""


def _claude_env(
    *, web_search: bool, web_search_profile: str, max_web_searches: int
) -> dict[str, str]:
    _ensure_rag_path()
    import mcp_server  # noqa: PLC0415

    env: dict[str, str] = {
        "DB_DIR": os.environ.get("DB_DIR", str(ROOT / "generated" / "lancedb")),
    }
    for key in _CLAUDE_MILJO_NAMN:
        if os.environ.get(key):
            env[key] = os.environ[key]
    if web_search and max_web_searches > 0:
        env[mcp_server.ENV_WEB_SEARCH_BUDGET] = str(max(1, min(max_web_searches, 20)))
        if web_search_profile:
            env[mcp_server.ENV_WEB_SEARCH_PROFILE] = web_search_profile
            key_env = _web_search_key_env(web_search_profile)
            if key_env and os.environ.get(key_env):
                env[key_env] = os.environ[key_env]
    return env


def _tool_result_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(getattr(block, "text", block)) for block in content
        )
    return str(content or "")


async def _consume_claude(
    prompt: str, options: ClaudeAgentOptions, state: dict[str, Any], prices: Mapping[str, float]
) -> None:
    text_parts: list[str] = []
    tool_names: dict[str, str] = {}
    async for message in query(prompt=prompt, options=options):
        if isinstance(message, AssistantMessage):
            blocks = list(message.content or [])
            had_tool = any(isinstance(block, ToolUseBlock) for block in blocks)
            for block in blocks:
                if isinstance(block, ToolUseBlock):
                    tool_names[block.id] = block.name
                    state["tool_calls"] += 1
                    if block.name == "mcp__arkiv__web_search":
                        state["web_searches"] += 1
                elif isinstance(block, TextBlock) and not had_tool:
                    text_parts.append(block.text)
            if had_tool:
                text_parts.clear()
        elif isinstance(message, UserMessage):
            content = message.content if isinstance(message.content, list) else []
            for block in content:
                if not isinstance(block, ToolResultBlock):
                    continue
                if tool_names.get(block.tool_use_id) == "mcp__arkiv__web_search":
                    state["web_urls"].update(
                        web_urls_from_text(_tool_result_text(block.content))
                    )
        elif isinstance(message, ResultMessage):
            state["session_id"] = message.session_id or state["session_id"]
            usage = llm_usage.usage_from_claude(getattr(message, "usage", None))
            llm_usage.add_usage(state["usage"], usage, None)
            total_cost = getattr(message, "total_cost_usd", None)
            if isinstance(total_cost, (int, float)) and not isinstance(total_cost, bool):
                state["cost"] = _add_cost(state["cost"], float(total_cost))
            elif usage and (usage.get("input") or usage.get("output")):
                state["cost"] = _add_cost(
                    state["cost"], llm_usage.cost_usd(usage, dict(prices))
                )
            if message.is_error:
                status = getattr(message, "api_error_status", None)
                if status in _FATALA_STATUS:
                    raise AgentFatal(
                        f"omaskning.claude: behörighet avvisades (HTTP {status})"
                    )
                subtype = str(getattr(message, "subtype", "") or "")
                if subtype in {"max_turns", "error_max_turns"}:
                    state["max_turns"] = True
                else:
                    raise AgentError(f"Claude-anropet misslyckades ({subtype})")
            else:
                stop = getattr(message, "stop_reason", None)
                if stop not in _KOMPLETTA_SLUT:
                    raise AgentError(f"Claude-svaret avklippt ({stop})")
    state["text"] = "".join(text_parts)


def _new_claude_state() -> dict[str, Any]:
    return {
        "text": "",
        "web_urls": set(),
        "web_searches": 0,
        "tool_calls": 0,
        "usage": {"calls": 0, "input": 0, "output": 0, "cache_hit": 0},
        "cost": None,
        "session_id": None,
        "max_turns": False,
    }


def _merge_claude_state(into: dict[str, Any], other: dict[str, Any], prices: Mapping[str, float]) -> None:
    into["web_urls"].update(other["web_urls"])
    into["web_searches"] += other["web_searches"]
    into["tool_calls"] += other["tool_calls"]
    for key in ("calls", "input", "output", "cache_hit"):
        into["usage"][key] = int(into["usage"].get(key, 0)) + int(
            other["usage"].get(key, 0)
        )
    into["cost"] = _add_cost(into["cost"], other["cost"])
    if other["text"]:
        into["text"] = other["text"]
    if other["session_id"]:
        into["session_id"] = other["session_id"]


async def _claude_agent(
    *,
    target: Mapping[str, object],
    page_text: str,
    meta: Mapping[str, object] | None,
    cfg: Mapping[str, object],
    web_search: bool,
    web_search_profile: str,
    max_web_searches: int,
    max_turns: int,
    text_dir: Path | None,
) -> AgentOutcome:
    del text_dir
    web_allowed = bool(web_search and max_web_searches > 0)
    env = _claude_env(
        web_search=web_allowed,
        web_search_profile=web_search_profile,
        max_web_searches=max_web_searches,
    )
    allowed = ["mcp__arkiv__search_archive", "mcp__arkiv__get_page"]
    if web_allowed:
        allowed.append("mcp__arkiv__web_search")
    model = str(cfg.get("model") or "")
    options = ClaudeAgentOptions(
        system_prompt=SYSTEM_PROMPT,
        model=model,
        mcp_servers={
            "arkiv": {
                "command": sys.executable,
                "args": [str(MCP_SERVER)],
                "env": env,
            }
        },
        allowed_tools=allowed,
        max_turns=max_turns,
        setting_sources=[],
    )
    prices = _prices(cfg)
    user_prompt = build_user_prompt(target, page_text, meta)
    state = _new_claude_state()

    async def run_turn(prompt: str, turn_options: ClaudeAgentOptions) -> dict[str, Any]:
        turn_state = _new_claude_state()

        async def _consume() -> None:
            await _consume_claude(prompt, turn_options, turn_state, prices)

        await _with_retries(
            _consume,
            component="omaskning.claude",
        )
        return turn_state

    first = await run_turn(user_prompt, options)
    _merge_claude_state(state, first, prices)

    async def final_answer(prompt: str) -> None:
        """Ett sista svar i samma session, utan verktyg."""
        followup_options = ClaudeAgentOptions(
            system_prompt=SYSTEM_PROMPT,
            model=model,
            allowed_tools=[],
            max_turns=1,
            setting_sources=[],
            resume=state["session_id"],
        )
        _merge_claude_state(state, await run_turn(prompt, followup_options), prices)

    if first["max_turns"]:
        log.debug(
            "omaskning: tursgräns nådd för %s s.%s mål %s — ber om slutgiltig JSON",
            target.get("pdf_stem"), target.get("page_num"), target.get("mask_index"),
        )
        await final_answer(
            "Tursgränsen är nådd. Svara nu med slutgiltig JSON enligt schemat "
            "och det underlag du redan har, utan fler verktygsanrop."
        )
    rejected_text: str | None = None
    reason = format_error(str(state["text"] or ""))
    # Utan session skulle uppföljningen sakna hela underlaget.
    if reason is not None and state["session_id"]:
        rejected_text = str(state["text"] or "")
        await final_answer(build_format_prompt(reason))
    return AgentOutcome(
        rejected_text=rejected_text,
        text=str(state["text"] or ""),
        web_urls=set(state["web_urls"]),
        web_searches=int(state["web_searches"]),
        tool_calls=int(state["tool_calls"]),
        usage=state["usage"],
        cost_usd=state["cost"],
    )


async def run_agent(
    *,
    target: Mapping[str, object],
    page_text: str,
    meta: Mapping[str, object] | None,
    cfg: Mapping[str, object],
    web_search: bool,
    web_search_profile: str,
    max_web_searches: int,
    max_turns: int,
    text_dir: Path | None,
) -> AgentOutcome:
    """Kör en agentomgång för ett mål och returnera modellens råsvar."""
    if str(cfg.get("kind") or "") == "claude":
        return await _claude_agent(
            target=target, page_text=page_text, meta=meta, cfg=cfg,
            web_search=web_search, web_search_profile=web_search_profile,
            max_web_searches=max_web_searches, max_turns=max_turns, text_dir=text_dir,
        )
    return await _openai_agent(
        target=target, page_text=page_text, meta=meta, cfg=cfg,
        web_search=web_search, web_search_profile=web_search_profile,
        max_web_searches=max_web_searches, max_turns=max_turns, text_dir=text_dir,
    )