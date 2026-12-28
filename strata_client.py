"""Server-side control client for Strata.

Strata's own-page guard rejects cross-origin browser control requests on
``/config``, ``/settings``, ``/unload``, ``/load`` and ``/v1/vram``. All
control calls therefore originate from this backend via ``httpx`` with **no**
``Origin`` header, which Strata treats as a local non-browser client.

Only the documented config keys whitelisted here may be modified through the
console; everything else is left untouched.
"""
from __future__ import annotations

import asyncio
from typing import Any

import httpx

import config
import mock_state

#: Config keys the console is allowed to change (subset of Strata's editable keys).
ALLOWED_CONFIG_KEYS: set[str] = {
    "vram_reserve_mib",
    "mtp",
    "reasoning_budget_tokens",
    "sampling.temperature",
    "sampling.top_p",
    "sampling.top_k",
    "sampling.min_p",
    "idle_unload_s",
    "conversation_cache_gb",
    "anthropic_thinking",
}

#: Keys accepted by POST /settings defaults (Chat sampling defaults).
ALLOWED_SETTINGS_KEYS: set[str] = {
    "temperature",
    "top_p",
    "top_k",
    "min_p",
    "seed",
    "repetition_penalty",
    "presence_penalty",
    "frequency_penalty",
    "penalty_last_n",
}


class StrataControlError(Exception):
    """Error raised when a Strata control call fails (carries HTTP status)."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _extract_error(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        err = body.get("error") if isinstance(body, dict) else None
        if isinstance(err, dict):
            return str(err.get("message") or err)
        if isinstance(err, str):
            return err
        return str(body)[:400]
    except Exception:
        return (resp.text or "").strip()[:400] or f"HTTP {resp.status_code}"


def _map_status(code: int) -> int:
    if code in (400, 401, 403, 404, 409, 413, 415, 429, 503):
        return code
    if code >= 500:
        return 502
    return code


async def _request(method: str, path: str, json_body: Any = None, timeout: float = 30.0) -> dict[str, Any]:
    url = f"{config.STRATA_URL}{path}"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.request(method, url, json=json_body)
    except httpx.HTTPError as exc:
        raise StrataControlError(502, f"无法连接 Strata ({url}): {exc}") from exc
    if resp.status_code >= 400:
        msg = _extract_error(resp)
        if resp.status_code == 409:
            msg = msg or "Strata 正忙（有推理任务运行中），请稍后重试"
        raise StrataControlError(_map_status(resp.status_code), msg)
    try:
        data = resp.json()
    except Exception:
        data = {"raw": resp.text}
    if not isinstance(data, dict):
        data = {"data": data}
    return data


async def get_config() -> dict[str, Any]:
    """Aggregate ``GET /config`` and ``GET /settings`` from Strata."""
    if config.MOCK:
        mock_values = {
            "vram_reserve_mib": 512,
            "mtp": True,
            "reasoning_budget_tokens": None,
            "sampling.temperature": None,
            "sampling.top_p": None,
            "sampling.top_k": None,
            "sampling.min_p": None,
            "idle_unload_s": None,
            "conversation_cache_gb": 8,
            "anthropic_thinking": "model",
        }
        mock_values.update(mock_state.strata_overrides)
        keys = [{"key": k, "value": v, "help": "(mock)", "kind": "number" if isinstance(v, (int, float)) and not isinstance(v, bool) else "bool" if isinstance(v, bool) else "enum" if k == "anthropic_thinking" else "string"} for k, v in mock_values.items()]
        for k in keys:
            if k["key"] == "anthropic_thinking":
                k["choices"] = ["model", "on_request"]
        return {
            "file": "strata-config.json",
            "keys": keys,
            "note": "Saved to the run config; used from the next start of the model. (mock)",
            "settings": {"shared": False, "defaults": {}},
            "editable_keys": sorted(ALLOWED_CONFIG_KEYS),
            "allowed_settings_keys": sorted(ALLOWED_SETTINGS_KEYS),
        }
    base = config.STRATA_URL
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            cfg_r, set_r = await asyncio.gather(
                client.get(f"{base}/config"),
                client.get(f"{base}/settings"),
                return_exceptions=True,
            )
    except Exception as exc:
        raise StrataControlError(502, f"无法连接 Strata: {exc}") from exc

    if isinstance(cfg_r, Exception):
        raise StrataControlError(502, f"读取 Strata /config 失败: {cfg_r}")
    if cfg_r.status_code >= 400:
        raise StrataControlError(_map_status(cfg_r.status_code), _extract_error(cfg_r))
    try:
        cfg_data = cfg_r.json()
    except Exception:
        cfg_data = {}

    settings_data: dict[str, Any] = {"shared": False, "defaults": {}}
    if isinstance(set_r, httpx.Response) and set_r.status_code == 200:
        try:
            settings_data = set_r.json()
        except Exception:
            pass
    elif isinstance(set_r, httpx.Response) and set_r.status_code >= 400:
        settings_data = {"error": _extract_error(set_r)}

    # Keep only editable keys we manage, but preserve their metadata (help/kind/choices).
    keys = [
        k for k in (cfg_data.get("keys") or [])
        if isinstance(k, dict) and k.get("key") in ALLOWED_CONFIG_KEYS
    ]
    return {
        "file": cfg_data.get("file"),
        "keys": keys,
        "note": cfg_data.get("note"),
        "settings": settings_data,
        "editable_keys": sorted(ALLOWED_CONFIG_KEYS),
        "allowed_settings_keys": sorted(ALLOWED_SETTINGS_KEYS),
    }


async def set_config(changes: dict[str, Any]) -> dict[str, Any]:
    """Forward a whitelisted config change to ``POST /config``."""
    if not isinstance(changes, dict) or not changes:
        raise StrataControlError(400, "请求体需要非空的 {\"set\": {...}}")
    unknown = sorted(k for k in changes if k not in ALLOWED_CONFIG_KEYS)
    if unknown:
        raise StrataControlError(400, f"不支持的配置项: {', '.join(unknown)}")
    if config.MOCK:
        mock_state.strata_overrides.update(changes)
        return {
            "file": "strata-config.json",
            "changed": sorted(changes),
            "restart_required": True,
            "hint": "配置已保存（mock），需重启 Strata 服务后生效",
        }
    result = await _request("POST", "/config", {"set": changes})
    changed = result.get("changed") or []
    return {
        **result,
        "changed": changed,
        "restart_required": bool(changed),
        "hint": "配置已保存，需重启 Strata 服务 (strata-qwen4) 后生效" if changed else "配置未发生变化",
    }


async def set_settings(defaults: dict[str, Any] | None) -> dict[str, Any]:
    """Forward session default sampling parameters to ``POST /settings``."""
    if defaults is not None:
        if not isinstance(defaults, dict):
            raise StrataControlError(400, '请求体需要 {"defaults": {...}} 或 {"defaults": null}')
        unknown = sorted(k for k in defaults if k not in ALLOWED_SETTINGS_KEYS)
        if unknown:
            raise StrataControlError(400, f"不支持的默认采样参数: {', '.join(unknown)}")
    if config.MOCK:
        return {
            "shared": bool(defaults),
            "defaults": defaults or {},
            "hint": "设置已立即生效（mock）" if defaults else "已恢复为各客户端自行设置（mock）",
        }
    result = await _request("POST", "/settings", {"defaults": defaults})
    return {**result, "hint": "设置已立即生效（对未显式传参的 API 请求）" if defaults else "已恢复为各客户端自行设置"}


async def vram_control(action: str, reserve_mib: int | None = None) -> dict[str, Any]:
    """Hot unload/load the model or adjust elastic VRAM reserve."""
    if config.MOCK:
        if action not in ("unload", "load", "vram"):
            raise StrataControlError(400, f"未知操作: {action}")
        if action == "unload":
            mock_state.strata_loaded = False
            return {"action": action, "status": "unloaded", "hint": "已触发模型热卸载（服务进程保留，mock）"}
        if action == "load":
            mock_state.strata_loaded = True
            return {"action": action, "status": "loaded", "hint": "已触发模型热加载（mock）"}
        return {"action": action, "status": "ok", "reserve_mib": reserve_mib, "hint": f"mock: {action} 成功"}
    if action == "unload":
        result = await _request("POST", "/unload", {})
        return {"action": action, **result, "hint": "已触发模型热卸载（服务进程保留）"}
    if action == "load":
        result = await _request("POST", "/load", {})
        return {"action": action, **result, "hint": "已触发模型热加载"}
    if action == "vram":
        if reserve_mib is not None:
            if isinstance(reserve_mib, bool) or not isinstance(reserve_mib, int) or reserve_mib < 0:
                raise StrataControlError(400, "reserve_mib 需为 >= 0 的整数或 null")
        result = await _request("POST", "/v1/vram", {"reserve_mib": reserve_mib}, timeout=60.0)
        return {"action": action, "reserve_mib": reserve_mib, **result}
    raise StrataControlError(400, f"未知操作: {action}")
