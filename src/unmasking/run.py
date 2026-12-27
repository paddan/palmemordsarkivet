"""Körning av LLM-härledd omaskning: urval, agentanrop, validering och sparning."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

import config as _llm_config
import db as state_db
import llm_usage
import web_log
from backends import BACKENDS
from ontologi.sidtext import page_text as _page_text
from operations.context import ensure_terminal_context
from operations.exceptions import OperationCancelled, OperationFailed
from unmasking.agent import AgentFatal, run_agent
from unmasking.targets import (
    discover_targets,
    select_targets,
    target_fingerprint,
)
from unmasking.tools import _ensure_rag_path, ensure_search_backend
from unmasking.validation import (
    PROMPT_VERSION,
    UnmaskFormatError,
    format_error,
    parse_response,
    validate_response,
)

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TEXT_DIR = ROOT / "generated" / "text"
_PROMPT_TOKEN = 1500
_SVAR_TOKEN = 1500
_UTDRAG_CHARS = 200
log = web_log.get_logger("omaskning")


def _int_value(value: object) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value)
    raise TypeError("väntade ett heltal")


def _excerpt(text: str) -> str:
    """Början av modellens svar på en rad, för loggen."""
    flat = " ".join(text.split())
    if not flat:
        return "(tomt svar)"
    return flat if len(flat) <= _UTDRAG_CHARS else f"{flat[:_UTDRAG_CHARS]}…"


def _price_map(cfg: Mapping[str, object]) -> dict[str, float]:
    raw = cfg.get("prices")
    if not isinstance(raw, Mapping):
        return {}
    return {
        str(key): float(value)
        for key, value in raw.items()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    }


def _resolve_profile(profile: str) -> tuple[str, dict[str, Any]]:
    try:
        if profile:
            name = profile
            saved = _llm_config.load_profile(profile)
        else:
            all_cfg = _llm_config.load_all()
            name = str(all_cfg["default"])
            saved = all_cfg["profiles"][name]
        cfg = _llm_config.resolve_runtime_profile(saved, BACKENDS)
    except (KeyError, ValueError, TypeError) as exc:
        raise OperationFailed(str(exc)) from exc
    if cfg.get("kind") not in {"claude", "openai"}:
        raise OperationFailed(f"LLM-backenden {cfg.get('kind')!r} stöds inte.")
    return name, cfg


def _web_search_profile_target(profile_name: str) -> tuple[str, str]:
    """(leverantör, nyckelnamn) för vald webbprofil eller auto/standard."""
    _ensure_rag_path()
    import mcp_server  # noqa: PLC0415

    if profile_name:
        profiles = _llm_config.load_all().get("profiles") or {}
        saved = profiles.get(profile_name)
        if not isinstance(saved, Mapping):
            raise OperationFailed(f"Okänd webbsöksprofil {profile_name!r}.")
        try:
            resolved = _llm_config.resolve_runtime_profile(saved, BACKENDS)
        except ValueError as exc:
            raise OperationFailed(str(exc)) from exc
        provider = mcp_server.provider_from_endpoint(
            resolved.get("base_url"), resolved.get("kind")
        )
        if provider not in mcp_server.WEB_SEARCH_PROVIDERS:
            raise OperationFailed(
                f"Webbsöksprofilen {profile_name!r} saknar en sök-API."
            )
        key_env = str(
            resolved.get("api_key_env") or mcp_server.PROVIDER_KEYS.get(provider, "")
        )
        return provider, key_env
    preferred = os.environ.get(mcp_server.WEB_SEARCH_PROVIDER_ENV, "").strip() or None
    provider = mcp_server.resolve_web_search_provider(preferred, preferred=preferred)
    return provider, str(mcp_server.PROVIDER_KEYS.get(provider, ""))


def _estimate_cost(
    selected: Sequence[Mapping[str, object]],
    text_dir: Path,
    cfg: Mapping[str, object],
) -> float | None:
    prices = _price_map(cfg)
    if not prices:
        return None
    input_tokens = 0
    output_tokens = 0
    for target in selected:
        page = _page_text(
            str(target["pdf_stem"]), _int_value(target["page_num"]), text_dir
        ) or ""
        input_tokens += len(page) // 4 + _PROMPT_TOKEN
        output_tokens += _SVAR_TOKEN
    value = llm_usage.cost_usd(
        {"input": input_tokens, "output": output_tokens}, prices
    )
    return float(value) if value is not None else None


def _sync_selection_inputs(
    conn,
    discovered: Sequence[Mapping[str, object]],
    *,
    profile_name: str,
    model: str,
) -> tuple[list[dict[str, Any]], dict[int, str]]:
    existing = {
        (
            t["pdf_stem"], _int_value(t["page_num"]), _int_value(t["mask_index"]),
            t["page_hash"],
        ): t
        for t in state_db.list_unmask_targets(conn, active_only=False)
    }
    targets: list[dict[str, Any]] = []
    for index, item in enumerate(discovered):
        key = (
            str(item["pdf_stem"]), _int_value(item["page_num"]),
            _int_value(item["mask_index"]), str(item["page_hash"]),
        )
        found = existing.get(key)
        target = dict(item)
        target["id"] = _int_value(found["id"]) if found is not None else -(index + 1)
        targets.append(target)
    fingerprints = {
        _int_value(t["id"]): target_fingerprint(
            t, profile=profile_name, model=model, prompt_version=PROMPT_VERSION
        )
        for t in targets
    }
    return targets, fingerprints


def _choose_targets(
    conn,
    targets: Sequence[Mapping[str, object]],
    fingerprints: Mapping[int, str],
    *,
    limit: int,
    pdf_stem: str,
    force: bool,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    latest: dict[int, Mapping[str, object]] = {}
    errors: dict[int, int] = {}
    for target in targets:
        target_id = _int_value(target["id"])
        if target_id <= 0:
            continue
        fp = fingerprints.get(target_id, "")
        result = state_db.get_unmask_target_result(conn, target_id, fp)
        if result is not None:
            latest[target_id] = result
        errors[target_id] = state_db.count_unmask_target_errors(conn, target_id, fp)
    chosen, skipped = select_targets(
        targets,
        fingerprints=fingerprints,
        latest_results=latest,
        error_counts=errors,
        limit=limit,
        pdf_stem=pdf_stem,
        force=force,
    )
    return [dict(target) for target in chosen], skipped


def run_unmask(
    *,
    profile: str = "",
    limit: int = 25,
    pdf_stem: str = "",
    dry_run: bool = False,
    force: bool = False,
    web_search: bool = False,
    web_search_profile: str = "",
    max_web_searches: int = 2,
    max_turns: int = 6,
    text_dir: Path = DEFAULT_TEXT_DIR,
    context=None,
) -> int:
    """Kör omaskningen och returnera exitkod (0 lyckad, 1 per-målsfel utan förslag)."""
    if limit < 0:
        raise OperationFailed("limit får inte vara negativt.")
    if max_turns < 1:
        raise OperationFailed("max_turns måste vara minst 1 turer per maskering.")
    if not 0 <= max_web_searches <= 10:
        raise OperationFailed(
            "max_web_searches måste vara mellan 0 och 10 webbsökningar per maskering."
        )
    profile_name, cfg = _resolve_profile(profile)
    model = str(cfg.get("model") or "")
    ctx = ensure_terminal_context(context)
    if _llm_config.missing_api_key(cfg):
        message = (
            f"Miljövariabeln {cfg.get('api_key_env')} saknas för LLM-profilen {profile_name!r}."
        )
        if dry_run:
            ctx.log(f"Torrkörning: {message}", level="warning")
        else:
            raise OperationFailed(message)
    effective_web_profile = web_search_profile or _llm_config.load_search_default()
    if web_search and max_web_searches > 0:
        provider, key_env = _web_search_profile_target(effective_web_profile)
        if not key_env or not os.environ.get(key_env, "").strip():
            message = (
                f"Webbsök kräver nyckeln {key_env or '?'} i miljön (leverantör: {provider})."
            )
            if dry_run:
                ctx.log(f"Torrkörning: {message}", level="warning")
            else:
                raise OperationFailed(message)
    if not dry_run:
        try:
            ensure_search_backend()
        except RuntimeError as exc:
            raise OperationFailed(str(exc)) from exc

    text_dir = Path(text_dir)
    if not text_dir.is_dir():
        raise OperationFailed(f"Textkatalogen finns inte: {text_dir}")
    discovered = discover_targets(text_dir)
    with closing(state_db.connect()) as conn:
        state_db.init_schema(conn)
        targets, fingerprints = _sync_selection_inputs(
            conn, discovered, profile_name=profile_name, model=model
        )
        selected, skipped = _choose_targets(
            conn, targets, fingerprints, limit=limit, pdf_stem=pdf_stem, force=force,
        )
        if dry_run:
            skipped_text = ", ".join(
                f"{key} {value}" for key, value in skipped.items() if value
            ) or "inga"
            ctx.log(
                f"Torrkörning: {len(selected)} maskeringar valda; hoppade över: "
                f"{skipped_text}."
            )
            max_web = (
                len(selected) * max_web_searches if web_search else 0
            )
            estimate = _estimate_cost(selected, text_dir, cfg)
            kostnad = (
                f"uppskattad kostnad ${estimate:.2f}"
                if estimate is not None else "kostnad okänd"
            )
            ctx.log(
                f"Torrkörning: högst {max_web} webbsökningar; {kostnad}. Ingenting skrivs."
            )
            return 0
        if not selected:
            ctx.log(f"Omaskning: inga återstående maskeringar att behandla ({skipped}).")
            return 0

        state_db.sync_unmask_targets(conn, discovered)
        active = {
            (
                t["pdf_stem"], _int_value(t["page_num"]), _int_value(t["mask_index"]),
                t["page_hash"],
            ): t
            for t in state_db.list_unmask_targets(conn)
        }
        for target in selected:
            key = (
                str(target["pdf_stem"]), _int_value(target["page_num"]),
                _int_value(target["mask_index"]), str(target["page_hash"]),
            )
            found = active.get(key)
            if found is not None:
                target["id"] = _int_value(found["id"])
        fingerprints = {
            _int_value(t["id"]): target_fingerprint(
                t, profile=profile_name, model=model, prompt_version=PROMPT_VERSION
            )
            for t in selected
        }
        params = {
            "profile": profile_name, "limit": limit, "pdf_stem": pdf_stem,
            "force": force, "web_search": web_search,
            "web_search_profile": effective_web_profile,
            "max_web_searches": max_web_searches, "max_turns": max_turns,
            "text_dir": str(text_dir),
        }
        run_id = state_db.create_unmask_run(
            conn, profile=profile_name, model=model, prompt_version=PROMPT_VERSION,
            params=params, selected_targets=len(selected),
        )
        ctx.log(
            f"Härleder {len(selected)} maskeringar med profilen {profile_name!r} "
            f"({model}); hoppade över: {skipped}."
        )
        processed = 0
        suggestions_count = 0
        errors_count = 0
        web_searches_total = 0
        cost_total: float | None = None
        cost_unknown = False
        fatal_error: str | None = None
        status = "succeeded"
        note = ""
        try:
            for index, target in enumerate(selected, start=1):
                ctx.check_cancelled()
                target_id = _int_value(target["id"])
                fp = fingerprints[target_id]
                stem = str(target["pdf_stem"])
                page_num = _int_value(target["page_num"])
                mask_index = _int_value(target["mask_index"])
                page = _page_text(stem, page_num, text_dir)
                processed += 1
                if not page or not page.strip():
                    reason = "sidtexten kunde inte läsas"
                    state_db.record_unmask_result(
                        conn, run_id=run_id, target_id=target_id, fingerprint=fp,
                        status="fel", reason=reason,
                    )
                    errors_count += 1
                    ctx.log(
                        f"omaskning: {stem} s.{page_num} mål {mask_index}: {reason}",
                        level="warning",
                    )
                    continue
                meta = state_db.get_document_meta(conn, stem)
                outcome = None
                try:
                    outcome = asyncio.run(run_agent(
                        target=dict(target), page_text=page, meta=meta, cfg=cfg,
                        web_search=web_search,
                        web_search_profile=effective_web_profile,
                        max_web_searches=max_web_searches, max_turns=max_turns,
                        text_dir=text_dir,
                    ))
                except AgentFatal as exc:
                    fatal_error = str(exc)
                    state_db.record_unmask_result(
                        conn, run_id=run_id, target_id=target_id, fingerprint=fp,
                        status="fel", reason=fatal_error,
                    )
                    errors_count += 1
                    ctx.log(
                        f"omaskning: {stem} s.{page_num} mål {mask_index}: {fatal_error}",
                        level="error",
                    )
                    break
                except Exception as exc:
                    reason = str(exc) or type(exc).__name__
                    state_db.record_unmask_result(
                        conn, run_id=run_id, target_id=target_id, fingerprint=fp,
                        status="fel", reason=reason,
                    )
                    errors_count += 1
                    ctx.log(
                        f"omaskning: {stem} s.{page_num} mål {mask_index}: {reason}",
                        level="warning",
                    )
                    continue
                if outcome is None:  # pragma: no cover
                    continue
                usage = outcome.usage if isinstance(outcome.usage, Mapping) else {}
                input_tokens = int(usage.get("input") or 0)
                output_tokens = int(usage.get("output") or 0)
                cache_hit = int(usage.get("cache_hit") or 0)
                state_db.add_llm_usage(
                    conn, profile=profile_name, model=model,
                    input_tokens=input_tokens, output_tokens=output_tokens,
                    cache_hit_tokens=cache_hit, cost=outcome.cost_usd,
                )
                web_searches_total += int(outcome.web_searches or 0)
                if outcome.cost_usd is not None:
                    cost_total = (cost_total or 0.0) + float(outcome.cost_usd)
                else:
                    cost_unknown = True
                if outcome.rejected_text is not None:
                    ctx.log(
                        f"omaskning: {stem} s.{page_num} mål {mask_index}: modellen svarade i "
                        f"fel format ({format_error(outcome.rejected_text)}) och fick frågan en "
                        f"gång till. Svaret började: {_excerpt(outcome.rejected_text)}",
                        level="warning",
                    )
                try:
                    data = parse_response(outcome.text)
                    valid, reason = validate_response(
                        data, target=target, text_dir=text_dir,
                        web_urls=set(outcome.web_urls),
                    )
                except UnmaskFormatError as exc:
                    reason = f"modellen svarade i fel format ({exc})"
                    state_db.record_unmask_result(
                        conn, run_id=run_id, target_id=target_id, fingerprint=fp,
                        status="fel", reason=reason,
                        web_searches=int(outcome.web_searches or 0),
                        cost_usd=outcome.cost_usd,
                    )
                    errors_count += 1
                    ctx.log(
                        f"omaskning: {stem} s.{page_num} mål {mask_index}: {reason}, "
                        f"maskeringen hoppades över. Svaret började: {_excerpt(outcome.text)}",
                        level="warning",
                    )
                    continue
                if valid:
                    state_db.record_unmask_result(
                        conn, run_id=run_id, target_id=target_id, fingerprint=fp,
                        status="forslag", reason="",
                        web_searches=int(outcome.web_searches or 0),
                        cost_usd=outcome.cost_usd,
                    )
                    state_db.save_unmask_suggestions(
                        conn, run_id=run_id, target_id=target_id, suggestions=valid,
                    )
                    suggestions_count += len(valid)
                    ctx.log(
                        f"omaskning: {stem} s.{page_num} mål {mask_index}: "
                        f"{len(valid)} förslag sparat"
                    )
                else:
                    state_db.record_unmask_result(
                        conn, run_id=run_id, target_id=target_id, fingerprint=fp,
                        status="inga_forslag", reason=reason or "inga förslag",
                        web_searches=int(outcome.web_searches or 0),
                        cost_usd=outcome.cost_usd,
                    )
                    ctx.log(
                        f"omaskning: {stem} s.{page_num} mål {mask_index}: inget förslag "
                        f"({reason})"
                    )
                ctx.progress(
                    index, len(selected), f"{stem} sida {page_num} maskering {mask_index}",
                )
        except OperationCancelled:
            status = "cancelled"
            note = "avbruten"
            state_db.finish_unmask_run(
                conn, run_id, status=status, processed_targets=processed,
                suggestions=suggestions_count, errors=errors_count,
                cost_usd=cost_total, web_searches=web_searches_total, note=note,
            )
            raise
        if fatal_error is not None:
            status = "failed"
            note = fatal_error
        elif cost_unknown:
            note = "kostnad ofullständig"
        state_db.finish_unmask_run(
            conn, run_id, status=status, processed_targets=processed,
            suggestions=suggestions_count, errors=errors_count,
            cost_usd=cost_total, web_searches=web_searches_total, note=note,
        )
        estimat = "kostnad okänd" if cost_unknown else f"${cost_total or 0.0:.4f}"
        ctx.log(
            f"Omaskning klar: {processed} mål behandlade, {suggestions_count} förslag, "
            f"{errors_count} fel, {estimat}, {web_searches_total} webbsökningar."
        )
        if fatal_error is not None:
            raise OperationFailed(
                f"LLM-tjänsten avbröt körningen: {fatal_error}. "
                f"{suggestions_count} förslag sparades."
            )
        return 1 if errors_count and suggestions_count == 0 else 0