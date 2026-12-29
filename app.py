"""FastAPI application for the AI Workstation Control Panel."""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import signal
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

import assets
import comfy_ws
import controller
import config
import mock_state
import playground
import presets
import strata_client
import storage
import telemetry

STATIC_DIR = Path(__file__).parent / "static"
_logger = logging.getLogger("ai_console.alerts")
_sampler_task: asyncio.Task | None = None
_latest_snapshot: dict | None = None
_latest_tick: dict | None = None
_prev_tick_sig: dict[str, str] = {}
shutdown_event = asyncio.Event()

#: Keys omitted from incremental SSE tick payloads (sent once in ``init``;
#: the frontend deep-merges ticks onto its last full snapshot).
_STATIC_SYSTEM_KEYS = {
    "hostname", "os", "kernel", "cpu_model", "cpu_cores", "cpu_threads",
    "turing_unlocked", "user",
}
_STATIC_DISK_KEYS = {"mount", "device", "total_bytes"}
_STATIC_GPU_KEYS = {
    "index", "name", "power_limit_w", "power_max_w", "driver_version",
    "pcie_gen", "pcie_width", "vram_total_mib",
}


def _build_tick(snapshot: dict) -> dict:
    """Build a compact incremental tick: omit history, duplicated sample,
    static system/GPU fields and unchanged heavy sections
    (``recent_requests`` / ``engine``) - frontend deep-merges onto init."""
    ov = {k: v for k, v in snapshot.items() if k not in ("history", "sample", "thresholds", "endpoints")}
    strata = dict(ov.get("strata") or {})
    recent_sig = json.dumps(strata.get("recent_requests"), sort_keys=True, ensure_ascii=False)
    if recent_sig == _prev_tick_sig.get("recent"):
        strata.pop("recent_requests", None)
        strata.pop("last_request", None)
    else:
        _prev_tick_sig["recent"] = recent_sig
    engine_sig = json.dumps(strata.get("engine"), sort_keys=True)
    if engine_sig == _prev_tick_sig.get("engine"):
        strata.pop("engine", None)
    else:
        _prev_tick_sig["engine"] = engine_sig
    # Mostly-static Strata descriptors are only needed in the initial snapshot.
    for key in (
        "engine_version", "kv_type", "mtp_spec", "prefill_cap",
        "images_supported", "max_context", "model_id",
    ):
        strata.pop(key, None)
    ov["strata"] = strata

    system = dict(ov.get("system") or {})
    for key in _STATIC_SYSTEM_KEYS:
        system.pop(key, None)
    disk = system.get("disk")
    if isinstance(disk, dict):
        system["disk"] = {k: v for k, v in disk.items() if k not in _STATIC_DISK_KEYS}
        system["disk"].pop("total_read_bytes", None)
        system["disk"].pop("total_write_bytes", None)
    ram = system.get("ram")
    if isinstance(ram, dict):
        ram = {k: v for k, v in ram.items() if k != "total_bytes"}
        system["ram"] = ram
    network = system.get("network")
    if isinstance(network, dict):
        network = {k: v for k, v in network.items() if k not in ("rx_total_bytes", "tx_total_bytes")}
        system["network"] = network
    ov["system"] = system

    gpu = dict(ov.get("gpu") or {})
    for key in _STATIC_GPU_KEYS:
        gpu.pop(key, None)
    procs_sig = json.dumps(gpu.get("processes"), sort_keys=True, ensure_ascii=False)
    if procs_sig == _prev_tick_sig.get("gpu_procs"):
        gpu.pop("processes", None)
    else:
        _prev_tick_sig["gpu_procs"] = procs_sig
    ov["gpu"] = gpu

    comfy = dict(ov.get("comfyui") or {})
    comfy.pop("version", None)
    comfy.pop("pytorch_version", None)
    images_sig = json.dumps(comfy.get("recent_images"), ensure_ascii=False)
    if images_sig == _prev_tick_sig.get("comfy_images"):
        comfy.pop("recent_images", None)
    else:
        _prev_tick_sig["comfy_images"] = images_sig
    ws_sig = json.dumps(comfy.get("ws"), sort_keys=True, ensure_ascii=False)
    if ws_sig == _prev_tick_sig.get("comfy_ws"):
        comfy.pop("ws", None)
    else:
        _prev_tick_sig["comfy_ws"] = ws_sig
    ov["comfyui"] = comfy

    ov["__partial"] = True
    ov["transition"] = controller.get_transition_state()
    return {
        "type": "tick",
        "sample": snapshot.get("sample"),
        "overview": ov,
        "_snapshot_ts": snapshot.get("timestamp"),
    }


def _remember_tick_signatures(snapshot: dict) -> None:
    strata = snapshot.get("strata") or {}
    comfy = snapshot.get("comfyui") or {}
    _prev_tick_sig.clear()
    _prev_tick_sig["recent"] = json.dumps(strata.get("recent_requests"), sort_keys=True, ensure_ascii=False)
    _prev_tick_sig["engine"] = json.dumps(strata.get("engine"), sort_keys=True)
    _prev_tick_sig["gpu_procs"] = json.dumps((snapshot.get("gpu") or {}).get("processes"), sort_keys=True, ensure_ascii=False)
    _prev_tick_sig["comfy_images"] = json.dumps(comfy.get("recent_images"), ensure_ascii=False)
    _prev_tick_sig["comfy_ws"] = json.dumps(comfy.get("ws"), sort_keys=True, ensure_ascii=False)
#: Serializes background sampler updates with SSE subscribers.
_data_cond: asyncio.Condition | None = None
_sample_seq = 0
_idle_task: asyncio.Task | None = None
_last_activity_at: float = time.time()
_last_seen_strata_req_time: float = 0.0
_last_seen_comfy_sig: str = ""
_recorded_mode: str = ""
_seen_infer_keys: set[str] = set()
_last_comfy_sync_at: float = 0.0
_prev_comfy_q_total: int = 0
_last_alert_event_at: dict[str, float] = {}


def _touch_activity() -> None:
    global _last_activity_at
    _last_activity_at = time.time()


def _observe_activity(snap: dict[str, Any], *, update_clock: bool = True) -> None:
    global _last_seen_strata_req_time, _last_seen_comfy_sig
    strata = snap.get("strata") or {}
    last_req = strata.get("last_request") or {}
    req_time = float(last_req.get("time") or 0.0)
    if req_time > _last_seen_strata_req_time:
        _last_seen_strata_req_time = req_time
        if update_clock:
            _touch_activity()

    comfy = snap.get("comfyui") or {}
    comfy_sig = json.dumps(
        {
            "recent": comfy.get("recent_images") or [],
            "executed": (comfy.get("ws") or {}).get("last_executed"),
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    if comfy_sig != _last_seen_comfy_sig:
        _last_seen_comfy_sig = comfy_sig
        if update_clock:
            _touch_activity()


async def _wake_sse_subscribers() -> None:
    if _data_cond is not None:
        async with _data_cond:
            _data_cond.notify_all()


async def _record_workload_telemetry(snap: dict[str, Any], *, is_initial: bool = False) -> None:
    """Persist mode changes, hardware alerts, Strata requests and ComfyUI jobs."""
    global _recorded_mode, _last_comfy_sync_at, _prev_comfy_q_total
    mode = str(snap.get("active_mode") or "")
    if mode:
        if not is_initial and _recorded_mode and mode != _recorded_mode:
            try:
                await asyncio.to_thread(
                    storage.record_workload_event,
                    "mode",
                    f"运行模式切换: {_recorded_mode} → {mode}",
                    mode,
                    "",
                )
            except Exception:
                pass
        _recorded_mode = mode

    # Persist Strata completed requests across restarts / mode switches.
    strata = snap.get("strata") or {}
    recent = strata.get("recent_requests") or []
    if recent:
        new_runs = []
        for r in recent:
            if not isinstance(r, dict) or not r.get("time"):
                continue
            rk = f"{r.get('id') or ''}:{round(float(r.get('time') or 0), 2)}"
            if rk not in _seen_infer_keys:
                new_runs.append(r)
        if new_runs:
            try:
                await asyncio.to_thread(storage.record_inference_runs, new_runs)
                for r in new_runs:
                    rk = f"{r.get('id') or ''}:{round(float(r.get('time') or 0), 2)}"
                    _seen_infer_keys.add(rk)
                if len(_seen_infer_keys) > 400:
                    _seen_infer_keys.clear()
            except Exception:
                pass

    # Periodically capture completed/failed ComfyUI jobs into SQLite.
    comfy = snap.get("comfyui") or {}
    q_total = int(comfy.get("queue_running") or 0) + int(comfy.get("queue_pending") or 0)
    queue_dropped = _prev_comfy_q_total > 0 and q_total == 0
    _prev_comfy_q_total = q_total
    now = time.time()
    if comfy.get("reachable") and (is_initial or queue_dropped or now - _last_comfy_sync_at >= 10.0):
        _last_comfy_sync_at = now
        try:
            cjobs = await _collect_comfy_jobs(limit=12)
            jobs = cjobs.get("jobs") or []
            if jobs:
                await asyncio.to_thread(storage.record_comfy_runs, jobs)
        except Exception:
            pass

    # Record deduplicated hardware threshold alerts (cooldown 300s per key).
    if not is_initial:
        gpu = snap.get("gpu") or {}
        sys_info = snap.get("system") or {}
        alerts_to_log: list[tuple[str, str, str]] = []
        strata_active = bool(strata.get("loaded")) or strata.get("live_state") not in (None, "idle")
        if strata_active and gpu.get("vram_free_mib") is not None and gpu["vram_free_mib"] < config.VRAM_FREE_WARN_MIB:
            alerts_to_log.append((
                "vram_low",
                f"显存余量偏低提示: 仅剩 {gpu['vram_free_mib']} MiB (< {config.VRAM_FREE_WARN_MIB} MiB)",
                f"mode={mode}",
            ))
        if gpu.get("available") and (gpu.get("temp_c") or 0) >= config.GPU_TEMP_WARN_C:
            alerts_to_log.append((
                "gpu_temp",
                f"GPU 高温告警: {gpu['temp_c']}°C (>= {config.GPU_TEMP_WARN_C}°C)",
                f"power={gpu.get('power_w')}W",
            ))
        if gpu.get("throttle_active") and gpu.get("throttle_reasons"):
            reasons = ", ".join(gpu["throttle_reasons"])
            alerts_to_log.append((
                "gpu_throttle",
                f"GPU 限频事件: {reasons}",
                f"temp={gpu.get('temp_c')}°C, power={gpu.get('power_w')}W",
            ))
        swap_used_mib = ((sys_info.get("swap") or {}).get("used_bytes") or 0) / (1024**2)
        if swap_used_mib > config.SWAP_USED_WARN_MIB:
            alerts_to_log.append((
                "swap_high",
                f"Swap 占用升高: {round(swap_used_mib)} MiB (> {config.SWAP_USED_WARN_MIB} MiB)",
                f"ram_pct={(sys_info.get('ram') or {}).get('pct')}%",
            ))
        for key, title, detail in alerts_to_log:
            if now - _last_alert_event_at.get(key, 0.0) >= 300.0:
                _last_alert_event_at[key] = now
                try:
                    await asyncio.to_thread(storage.record_workload_event, "alert", title, mode, detail, now)
                except Exception:
                    pass
                # Log to the ai-console journal as well.  Low VRAM headroom is
                # informational only (the model can still run normally), so it
                # is recorded in logs/events rather than shown as a UI alert.
                try:
                    if key == "vram_low":
                        _logger.warning("显存余量提示（仅记录，不作为界面告警）: %s (%s)", title, detail)
                    else:
                        _logger.warning("%s (%s)", title, detail)
                except Exception:
                    pass


async def _background_sampler(stop: asyncio.Event | None = None) -> None:
    global _latest_snapshot, _latest_tick, _sample_seq
    stop = stop or shutdown_event
    while not stop.is_set():
        try:
            snap = await telemetry.collect_overview(record_history=True)
            snap["transition"] = controller.get_transition_state()
            _observe_activity(snap, update_clock=True)
            await _record_workload_telemetry(snap, is_initial=False)
            tick = _build_tick(snap)
            if _data_cond is not None:
                async with _data_cond:
                    _latest_snapshot = snap
                    _latest_tick = tick
                    _sample_seq += 1
                    _data_cond.notify_all()
            else:
                _latest_snapshot = snap
                _latest_tick = tick
        except asyncio.CancelledError:
            raise
        except Exception:
            await asyncio.sleep(0.5)
        try:
            await asyncio.wait_for(stop.wait(), timeout=config.SAMPLE_INTERVAL_S)
        except asyncio.TimeoutError:
            pass


async def _idle_watcher(stop: asyncio.Event | None = None) -> None:
    """Idle auto-stop automation: stop GPU services after a quiet period."""
    stop = stop or shutdown_event
    while not stop.is_set():
        try:
            try:
                await asyncio.wait_for(stop.wait(), timeout=15.0)
                break
            except asyncio.TimeoutError:
                pass
            if stop.is_set():
                break
            settings = await asyncio.to_thread(
                storage.get_setting, "idle_auto_stop", {"enabled": False, "minutes": 30}
            )
            if not isinstance(settings, dict) or not settings.get("enabled"):
                _touch_activity()
                continue
            try:
                minutes = max(1, int(settings.get("minutes", 30)))
            except (TypeError, ValueError):
                minutes = 30
            snap = _latest_snapshot or {}
            mode = snap.get("active_mode")
            if mode not in ("qwen4", "glimmer", "nemochonk", "comfyui"):
                _touch_activity()
                continue
            strata = snap.get("strata") or {}
            comfy = snap.get("comfyui") or {}
            ws = comfy.get("ws") or {}
            ws_progress = ws.get("progress") or {}
            busy = (
                strata.get("live_state") not in (None, "idle")
                or (strata.get("live") or {}).get("state") not in (None, "idle")
                or int((strata.get("live") or {}).get("queued") or 0) > 0
                or int(comfy.get("queue_running") or 0) > 0
                or int(comfy.get("queue_pending") or 0) > 0
                or ws_progress.get("state") == "running"
                or bool((snap.get("transition") or {}).get("switching"))
            )
            if busy or controller.is_switch_locked():
                _touch_activity()
                continue
            if time.time() - _last_activity_at >= minutes * 60:
                _touch_activity()
                try:
                    await controller.switch_mode("stop")
                except Exception:
                    pass
        except asyncio.CancelledError:
            raise
        except Exception:
            await asyncio.sleep(1.0)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global shutdown_event, _sampler_task, _latest_snapshot, _latest_tick, _data_cond, _sample_seq, _idle_task
    global _recorded_mode, _last_comfy_sync_at, _prev_comfy_q_total
    _recorded_mode = ""
    _seen_infer_keys.clear()
    _last_comfy_sync_at = 0.0
    _prev_comfy_q_total = 0
    _last_alert_event_at.clear()
    shutdown_event = asyncio.Event()
    _data_cond = asyncio.Condition()
    loop = asyncio.get_running_loop()
    stop_event = shutdown_event

    def _trigger_shutdown_async() -> None:
        stop_event.set()
        if _data_cond is not None:
            loop.create_task(_wake_sse_subscribers())

    saved_sig_handlers: dict[int, Any] = {}
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                prev = signal.getsignal(sig)
                if callable(prev):
                    def _make_handler(orig):
                        def _on_signal(signum, frame):
                            try:
                                loop.call_soon_threadsafe(_trigger_shutdown_async)
                            except Exception:
                                stop_event.set()
                            orig(signum, frame)
                        return _on_signal
                    signal.signal(sig, _make_handler(prev))
                    saved_sig_handlers[sig] = prev
            except Exception:
                pass

    await asyncio.to_thread(storage.init_db)
    await _load_auth_settings()
    _latest_snapshot = await telemetry.collect_overview(record_history=True)
    _latest_snapshot["transition"] = controller.get_transition_state()
    _observe_activity(_latest_snapshot, update_clock=False)
    await _record_workload_telemetry(_latest_snapshot, is_initial=True)
    _remember_tick_signatures(_latest_snapshot)
    _latest_tick = _build_tick(_latest_snapshot)
    _touch_activity()
    if not config.MOCK:
        await comfy_ws.start()
    _sampler_task = asyncio.create_task(_background_sampler(stop_event))
    _idle_task = asyncio.create_task(_idle_watcher(stop_event))
    try:
        yield
    finally:
        for sig, prev in saved_sig_handlers.items():
            try:
                signal.signal(sig, prev)
            except Exception:
                pass
        stop_event.set()
        await _wake_sse_subscribers()
        if _sampler_task is not None:
            _sampler_task.cancel()
            try:
                await _sampler_task
            except asyncio.CancelledError:
                pass
        if _idle_task is not None:
            _idle_task.cancel()
            try:
                await _idle_task
            except asyncio.CancelledError:
                pass
        await comfy_ws.stop()
        await telemetry.close_client()


app = FastAPI(title="AI Workstation Console", version="1.0.0", lifespan=lifespan)


class ModeRequest(BaseModel):
    target: Literal["qwen4", "glimmer", "nemochonk", "comfyui", "stop", "restart"] | None = None
    service: Literal["qwen4", "glimmer", "nemochonk", "comfyui"] | None = None
    preset_id: str | None = Field(default=None, max_length=80)


class AssetRef(BaseModel):
    scope: Literal["output", "input"]
    path: str = Field(min_length=1, max_length=260)


class AssetBatchRequest(BaseModel):
    items: list[AssetRef] = Field(min_length=1, max_length=100)


class WorkflowRenameRequest(BaseModel):
    old_path: str = Field(min_length=1, max_length=260)
    new_name: str = Field(min_length=1, max_length=180)


class WorkflowSaveRequest(BaseModel):
    path: str = Field(min_length=1, max_length=260)
    content: str = Field(min_length=2, max_length=assets.MAX_WORKFLOW_BYTES)


class WorkflowDeleteRequest(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=100)


class TrashIdsRequest(BaseModel):
    trash_ids: list[str] = Field(default_factory=list, max_length=500)


class TrashPurgeRequest(BaseModel):
    trash_ids: list[str] = Field(default_factory=list, max_length=500)
    all: bool = False


class StrataConfigRequest(BaseModel):
    set: dict[str, Any]


class StrataSettingsRequest(BaseModel):
    defaults: dict[str, Any] | None = None


class StrataVramRequest(BaseModel):
    action: Literal["unload", "load", "vram"]
    reserve_mib: int | None = Field(default=None, ge=0)


class PlaygroundRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=8000)
    max_tokens: int = Field(default=256, ge=1, le=4096)
    image_data_url: str | None = Field(default=None, max_length=16 * 1024 * 1024)
    system: str | None = Field(default=None, max_length=2000)


class IdleAutomationRequest(BaseModel):
    enabled: bool
    minutes: int = Field(default=30, ge=1, le=1440)


class AuthLoginRequest(BaseModel):
    token: str = Field(min_length=1, max_length=512)


class AuthSettingsRequest(BaseModel):
    enabled: bool
    token: str | None = Field(default=None, max_length=512)


_AUTH_COOKIE = "ai_console_session"
_AUTH_SETTINGS_KEY = "auth"
_READONLY_ALLOW_POST = {
    "/api/auth/login", "/api/auth/logout", "/api/auth/settings",
    "/api/playground/chat", "/api/assets/zip",
}


def _session_cookie_value(token: str) -> str:
    return hmac.new(token.encode("utf-8"), b"ai-console-session-v1", "sha256").hexdigest()


def _is_authenticated(request: Request) -> bool:
    token = config.TOKEN
    if not token:
        return True
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        if hmac.compare_digest(auth[7:].strip(), token):
            return True
    cookie = request.cookies.get(_AUTH_COOKIE, "")
    if cookie and hmac.compare_digest(cookie, _session_cookie_value(token)):
        return True
    return False


async def _load_auth_settings() -> None:
    """Apply the manual auth switch persisted in SQLite, if one exists."""
    settings = await asyncio.to_thread(storage.get_setting, _AUTH_SETTINGS_KEY, None)
    if not isinstance(settings, dict) or "enabled" not in settings:
        return
    token = settings.get("token")
    if not isinstance(token, str):
        token = ""
    config.TOKEN = token if settings.get("enabled") else ""


def _same_origin(url: str, host_header: str) -> bool:
    host = (host_header or "").strip().lower()
    if not host:
        return False
    try:
        parsed = urlparse(url)
        return parsed.scheme in ("http", "https") and parsed.netloc.lower() == host
    except Exception:
        return False


class SecurityMiddleware:
    """Pure ASGI security middleware (avoids BaseHTTPMiddleware buffering/locking SSE streams)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path.startswith("/api/"):
            request = Request(scope)
            method = scope.get("method", "GET").upper()
            if method in ("POST", "PUT", "PATCH", "DELETE"):
                host_header = request.headers.get("host", "")
                origin = request.headers.get("origin")
                referer = request.headers.get("referer")
                if origin and not _same_origin(origin, host_header):
                    resp = JSONResponse(status_code=403, content={"ok": False, "error": "跨站请求被拒绝（Origin 校验失败）"})
                    await resp(scope, receive, send)
                    return
                if not origin and referer and not _same_origin(referer, host_header):
                    resp = JSONResponse(status_code=403, content={"ok": False, "error": "跨站请求被拒绝（Referer 校验失败）"})
                    await resp(scope, receive, send)
                    return
            if config.TOKEN and path not in ("/api/health", "/api/auth/login", "/api/auth/status", "/api/auth/logout"):
                if not _is_authenticated(request):
                    resp = JSONResponse(
                        status_code=401,
                        content={"ok": False, "error": "需要访问口令（未认证）", "auth_required": True},
                    )
                    await resp(scope, receive, send)
                    return
            if config.READONLY and method in ("POST", "PUT", "PATCH", "DELETE"):
                if path not in _READONLY_ALLOW_POST:
                    resp = JSONResponse(
                        status_code=403,
                        content={"ok": False, "error": "当前为只读模式，写操作已禁用", "readonly": True},
                    )
                    await resp(scope, receive, send)
                    return
        if path == "/" or path.startswith("/static/"):
            # Browsers must revalidate the HTML/JS/CSS so UI fixes take effect
            # immediately instead of running stale cached assets.
            async def _send_no_cache(message):
                if message.get("type") == "http.response.start":
                    headers = [
                        (k, v) for k, v in message.get("headers", [])
                        if k.lower() not in (b"cache-control", b"pragma", b"expires")
                    ]
                    headers.extend([
                        (b"cache-control", b"no-cache, no-store, must-revalidate"),
                        (b"pragma", b"no-cache"),
                        (b"expires", b"0"),
                    ])
                    message = {**message, "headers": headers}
                await send(message)

            await self.app(scope, receive, _send_no_cache)
            return
        await self.app(scope, receive, send)


app.add_middleware(SecurityMiddleware)


async def _cleanup_comfy_history(deleted_items: list[dict]) -> None:
    """Best-effort cleanup of matching ComfyUI /history entries when outputs are deleted."""
    deleted_outputs = {
        item["path"] for item in deleted_items if item.get("scope") == "output" and item.get("path")
    }
    if not deleted_outputs:
        return
    try:
        client = telemetry.get_client()
        r = await client.get(f"{telemetry.COMFY_URL}/api/history?max_items=200", timeout=1.5)
        if r.status_code != 200:
            return
        hist = r.json()
        if not isinstance(hist, dict):
            return
        to_remove: list[str] = []
        for prompt_id, entry in hist.items():
            outs = entry.get("outputs", {}) if isinstance(entry, dict) else {}
            matched = False
            for node_out in outs.values():
                if not isinstance(node_out, dict):
                    continue
                for media_key in ("images", "videos", "gifs"):
                    for media in node_out.get(media_key, []):
                        if not isinstance(media, dict) or media.get("type", "output") != "output":
                            continue
                        fname = media.get("filename") or ""
                        sub = (media.get("subfolder") or "").strip("/")
                        rel = f"{sub}/{fname}" if sub else fname
                        if rel in deleted_outputs:
                            matched = True
                            break
                    if matched:
                        break
                if matched:
                    break
            if matched:
                to_remove.append(prompt_id)
        if to_remove:
            await client.post(f"{telemetry.COMFY_URL}/api/history", json={"delete": to_remove}, timeout=1.5)
    except Exception:
        pass


@app.exception_handler(Exception)
async def global_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=500, content={"ok": False, "error": str(exc)})


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "ai-console"}


@app.get("/api/auth/status")
async def auth_status(request: Request):
    return {
        "ok": True,
        "auth_required": bool(config.TOKEN),
        "authenticated": _is_authenticated(request),
        "readonly": bool(config.READONLY),
    }


@app.post("/api/auth/login")
async def auth_login(payload: AuthLoginRequest):
    if not config.TOKEN:
        return {"ok": True, "auth_required": False, "authenticated": True}
    if not hmac.compare_digest(payload.token, config.TOKEN):
        return JSONResponse(status_code=401, content={"ok": False, "error": "访问口令错误"})
    resp = JSONResponse(content={"ok": True, "authenticated": True})
    resp.set_cookie(
        key=_AUTH_COOKIE,
        value=_session_cookie_value(config.TOKEN),
        httponly=True,
        samesite="lax",
        max_age=30 * 24 * 3600,
        path="/",
    )
    return resp


@app.post("/api/auth/logout")
async def auth_logout():
    resp = JSONResponse(content={"ok": True})
    resp.delete_cookie(key=_AUTH_COOKIE, path="/")
    return resp


@app.get("/api/auth/settings")
async def get_auth_settings():
    return {"ok": True, "enabled": bool(config.TOKEN)}


@app.post("/api/auth/settings")
async def set_auth_settings(payload: AuthSettingsRequest):
    current = await asyncio.to_thread(storage.get_setting, _AUTH_SETTINGS_KEY, {})
    if not isinstance(current, dict):
        current = {}
    saved_token = current.get("token")
    if not isinstance(saved_token, str):
        saved_token = ""
    supplied_token = (payload.token or "").strip()
    token = supplied_token or config.TOKEN or saved_token
    if payload.enabled and not token:
        return JSONResponse(
            status_code=400,
            content={"ok": False, "error": "启用登录口令前请先填写口令"},
        )
    settings = {"enabled": payload.enabled, "token": token}
    await asyncio.to_thread(storage.set_setting, _AUTH_SETTINGS_KEY, settings)
    # Keep the existing middleware simple: an empty effective token means
    # passwordless LAN access, while the saved token remains available.
    config.TOKEN = token if payload.enabled else ""
    return {"ok": True, "enabled": payload.enabled}


@app.get("/api/overview")
async def get_overview() -> dict:
    global _latest_snapshot
    # Single sampling source: return the background snapshot; only
    # collect once if the sampler has not produced anything yet.
    snap = _latest_snapshot
    if snap is None:
        snap = await telemetry.collect_overview(record_history=True)
        _latest_snapshot = snap
    snap["transition"] = controller.get_transition_state()
    return snap


@app.get("/api/history")
async def get_history(range: Literal["3m", "1h", "6h", "24h", "7d", "30d"] = "3m") -> dict:
    if range == "3m":
        samples = telemetry.get_history_snapshot()
        tier = "memory_2s"
    else:
        samples = await asyncio.to_thread(storage.query_history, range)
        tier = "samples_5m" if range in ("7d", "30d") else "samples_15s"
    summary = storage.summarize_samples(samples)
    return {"range": range, "tier": tier, "count": len(samples), "samples": samples, "summary": summary}


@app.get("/api/monitor/workloads")
async def get_monitor_workloads(
    range: Literal["3m", "1h", "6h", "24h", "7d", "30d"] = "24h",
    limit: int = Query(default=100, ge=10, le=500),
) -> dict:
    rk = "1h" if range == "3m" else range
    data = await asyncio.to_thread(storage.query_workloads, rk, limit)
    return {"ok": True, "requested_range": range, **data}


@app.get("/api/history/export")
async def export_history(
    range: Literal["3m", "1h", "6h", "24h", "7d", "30d"] = "24h",
    format: Literal["csv", "json"] = "csv",
):
    if range == "3m":
        samples = telemetry.get_history_snapshot()
    else:
        samples = await asyncio.to_thread(storage.query_history, range)
    if format == "json":
        payload = json.dumps(
            {
                "range": range,
                "count": len(samples),
                "summary": storage.summarize_samples(samples),
                "samples": samples,
            },
            ensure_ascii=False,
            indent=2,
        )
        return Response(
            content=payload,
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="ai-console-telemetry-{range}.json"'},
        )
    csv_text = storage.export_history_csv(samples)
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="ai-console-telemetry-{range}.csv"'},
    )


def _norm_preset_value(key: str, value: Any) -> Any:
    # Strata's mtp default (unset) means "on/as installed".
    if key == "mtp" and value is None:
        return True
    return value


_LLM_TARGETS = ("qwen4", "glimmer", "nemochonk")
_ALL_TARGETS = ("qwen4", "glimmer", "nemochonk", "comfyui")


async def _active_preset_id(data: dict[str, Any], active_mode: str | None) -> str | None:
    if active_mode not in _ALL_TARGETS:
        return None
    candidates = [p for p in data.get("presets", []) if p.get("target") == active_mode]
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]["id"]
    values: dict[str, Any] = {}
    try:
        cfg = await strata_client.get_config()
        values = {k.get("key"): k.get("value") for k in cfg.get("keys", []) if isinstance(k, dict)}
    except Exception:
        return candidates[0]["id"]
    best_id = candidates[0]["id"]
    best_score = (-1, -1)
    for p in candidates:
        overrides = p.get("strata_config_overrides") or {}
        matched = sum(
            1 for k, v in overrides.items()
            if _norm_preset_value(k, values.get(k)) == _norm_preset_value(k, v)
        )
        score = (1 if overrides and matched == len(overrides) else 0, matched)
        if score > best_score:
            best_score = score
            best_id = p["id"]
    return best_id


async def _switch_to_preset(preset: dict[str, Any]) -> dict[str, Any]:
    target = preset["target"]
    overrides = preset.get("strata_config_overrides") or {}
    active_mode = mock_state.active_mode if config.MOCK else (_latest_snapshot or {}).get("active_mode")
    if active_mode == "stopped" and config.MOCK:
        active_mode = "stopped"
    if target in _LLM_TARGETS and overrides:
        # Ensure Strata is running before calling :8080/config (avoids 502 when coming from another mode).
        started_now = None
        if active_mode != target:
            started_now = await controller.switch_mode(target)
            active_mode = target
        cfg = await strata_client.get_config()
        values = {k.get("key"): k.get("value") for k in cfg.get("keys", []) if isinstance(k, dict)}
        needs_change = any(
            _norm_preset_value(k, values.get(k)) != _norm_preset_value(k, v)
            for k, v in overrides.items()
        )
        if needs_change:
            await strata_client.set_config(overrides)
            result = await controller.switch_mode("restart", target)
            return {**result, "preset_id": preset["id"], "applied_overrides": overrides}
        if started_now is not None:
            return {**started_now, "preset_id": preset["id"]}
        return {"ok": True, "mode": target, "preset_id": preset["id"], "detail": f"已是预设 {preset['id']} 档位，无需切换"}
    if active_mode == target:
        return {"ok": True, "mode": target, "preset_id": preset["id"], "detail": f"已是预设 {preset['id']} 档位，无需切换"}
    result = await controller.switch_mode(target)
    return {**result, "preset_id": preset["id"]}


@app.post("/api/mode")
async def post_mode(payload: ModeRequest):
    global _latest_snapshot, _latest_tick
    _touch_activity()
    try:
        if payload.preset_id:
            preset = presets.get_preset(payload.preset_id)
            if preset is None:
                return JSONResponse(status_code=404, content={"ok": False, "error": f"未知预设: {payload.preset_id}"})
            result = await _switch_to_preset(preset)
        else:
            if not payload.target:
                return JSONResponse(status_code=400, content={"ok": False, "error": "需要 target 或 preset_id"})
            result = await controller.switch_mode(payload.target, payload.service)
        snap = await telemetry.collect_overview(record_history=False)
        snap["transition"] = controller.get_transition_state()
        _latest_snapshot = snap
        _latest_tick = _build_tick(snap)
        await _record_workload_telemetry(snap, is_initial=False)
        if payload.target == "restart":
            try:
                await asyncio.to_thread(
                    storage.record_workload_event,
                    "console",
                    f"服务重启: {result.get('mode') or payload.service or ''}",
                    str(snap.get("active_mode") or ""),
                    str(result.get("detail") or ""),
                )
            except Exception:
                pass
        return {**result, "overview": snap}
    except BlockingIOError as exc:
        return JSONResponse(status_code=409, content={"ok": False, "error": str(exc)})
    except TimeoutError as exc:
        return JSONResponse(status_code=504, content={"ok": False, "error": str(exc)})
    except strata_client.StrataControlError as exc:
        return _strata_error(exc)
    except RuntimeError as exc:
        try:
            await asyncio.to_thread(
                storage.record_workload_event,
                "console",
                "模式切换/重启失败",
                str((_latest_snapshot or {}).get("active_mode") or ""),
                str(exc)[:240],
            )
        except Exception:
            pass
        return JSONResponse(status_code=500, content={"ok": False, "error": str(exc)})


@app.get("/api/presets")
async def get_presets():
    data = presets.load_presets()
    active_mode = mock_state.active_mode if config.MOCK else (_latest_snapshot or {}).get("active_mode")
    active_preset = await _active_preset_id(data, active_mode)
    return {
        "ok": True,
        **data,
        "active_mode": active_mode,
        "active_preset_id": active_preset,
    }


@app.post("/api/playground/chat")
async def playground_chat(payload: PlaygroundRequest):
    _touch_activity()
    try:
        return await playground.run_chat(
            payload.prompt, payload.image_data_url, payload.max_tokens, payload.system
        )
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
    except RuntimeError as exc:
        return JSONResponse(status_code=502, content={"ok": False, "error": str(exc)})


@app.get("/api/automation/idle")
async def get_idle_automation():
    settings = await asyncio.to_thread(
        storage.get_setting, "idle_auto_stop", {"enabled": False, "minutes": 30}
    )
    if not isinstance(settings, dict):
        settings = {"enabled": False, "minutes": 30}
    return {
        "ok": True,
        "enabled": bool(settings.get("enabled")),
        "minutes": int(settings.get("minutes", 30)),
        "idle_s": round(time.time() - _last_activity_at, 1),
        "last_activity_at": _last_activity_at,
        "active_mode": (_latest_snapshot or {}).get("active_mode"),
    }


@app.post("/api/automation/idle")
async def set_idle_automation(payload: IdleAutomationRequest):
    global _last_activity_at
    settings = {"enabled": payload.enabled, "minutes": payload.minutes}
    await asyncio.to_thread(storage.set_setting, "idle_auto_stop", settings)
    _last_activity_at = time.time()
    return {"ok": True, **settings, "idle_s": 0.0}


# ---------------------------------------------------------------------------
# Strata control-plane - forwarded via httpx, no Origin header
# ---------------------------------------------------------------------------
def _strata_error(exc: strata_client.StrataControlError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"ok": False, "error": exc.message})


@app.get("/api/strata/config")
async def get_strata_config():
    try:
        data = await strata_client.get_config()
        return {"ok": True, **data}
    except strata_client.StrataControlError as exc:
        return _strata_error(exc)


@app.post("/api/strata/config")
async def post_strata_config(payload: StrataConfigRequest):
    _touch_activity()
    try:
        return {"ok": True, **(await strata_client.set_config(payload.set))}
    except strata_client.StrataControlError as exc:
        return _strata_error(exc)


@app.post("/api/strata/settings")
async def post_strata_settings(payload: StrataSettingsRequest):
    _touch_activity()
    try:
        return {"ok": True, **(await strata_client.set_settings(payload.defaults))}
    except strata_client.StrataControlError as exc:
        return _strata_error(exc)


@app.post("/api/strata/vram")
async def post_strata_vram(payload: StrataVramRequest):
    _touch_activity()
    try:
        return {"ok": True, **(await strata_client.vram_control(payload.action, payload.reserve_mib))}
    except strata_client.StrataControlError as exc:
        return _strata_error(exc)


# ---------------------------------------------------------------------------
# ComfyUI jobs / progress / controls
# ---------------------------------------------------------------------------
def _mock_comfy_jobs(limit: int) -> dict[str, Any]:
    mock_comfy = telemetry._mock_comfy()
    ws = mock_comfy.get("ws") or comfy_ws.get_state()
    running_now = bool(mock_comfy.get("reachable"))
    now_ms = int(time.time() * 1000)
    jobs: list[dict[str, Any]] = []
    if running_now:
        progress = ws.get("progress")
        jobs.append({
            "id": "mock-comfy-job-0001", "status": "in_progress", "priority": 0,
            "create_time": now_ms - 30000, "outputs_count": 0, "progress": progress,
        })
        jobs.append({
            "id": "mock-comfy-job-0002", "status": "pending", "priority": 1,
            "create_time": now_ms - 20000, "outputs_count": 0,
        })
    jobs.extend([
        {
            "id": "mock-comfy-job-done", "status": "completed", "priority": 0,
            "create_time": now_ms - 180000, "execution_start_time": now_ms - 175000,
            "execution_end_time": now_ms - 150000, "outputs_count": 1,
        },
        {
            "id": "mock-comfy-job-fail", "status": "failed", "priority": 0,
            "create_time": now_ms - 240000, "outputs_count": 0,
            "execution_error": {"message": "mock execution error"},
        },
    ])
    current = jobs[0] if running_now else None
    return {
        "reachable": running_now,
        "version": "0.50.0 (mock)",
        "queue_running": 1 if running_now else 0,
        "queue_pending": 1 if running_now else 0,
        "running": [j for j in jobs if j["status"] == "in_progress"],
        "pending": [j for j in jobs if j["status"] == "pending"],
        "jobs": jobs[:limit],
        "current_job": current,
        "progress": ws.get("progress") if running_now else None,
        "ws": ws,
    }


async def _collect_comfy_jobs(limit: int = 15) -> dict[str, Any]:
    ws = comfy_ws.get_state()
    if config.MOCK:
        return _mock_comfy_jobs(limit)
    client = telemetry.get_client()
    try:
        jobs_r, queue_r = await asyncio.gather(
            client.get(f"{config.COMFY_URL}/api/jobs?limit={limit}", timeout=4.0),
            client.get(f"{config.COMFY_URL}/api/queue", timeout=4.0),
            return_exceptions=True,
        )
    except Exception as exc:
        return {"reachable": False, "jobs": [], "running": [], "pending": [], "queue_running": 0, "queue_pending": 0, "current_job": None, "progress": None, "ws": ws, "error": str(exc)}
    if not (isinstance(jobs_r, httpx.Response) and jobs_r.status_code == 200):
        return {"reachable": False, "jobs": [], "running": [], "pending": [], "queue_running": 0, "queue_pending": 0, "current_job": None, "progress": None, "ws": ws}
    try:
        jobs_data = jobs_r.json()
    except Exception:
        jobs_data = {}
    ls = jobs_data.get("jobs") if isinstance(jobs_data, dict) else []
    if not isinstance(ls, list):
        ls = []
    queue: dict[str, Any] = {}
    if isinstance(queue_r, httpx.Response) and queue_r.status_code == 200:
        try:
            qj = queue_r.json()
            if isinstance(qj, dict):
                queue = qj
        except Exception:
            pass

    def _q_item(item: Any) -> dict[str, Any]:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            return {"id": item[1], "priority": item[0]}
        if isinstance(item, dict):
            return item
        return {}

    running_items = [_q_item(x) for x in (queue.get("queue_running") or [])]
    pending_items = [_q_item(x) for x in (queue.get("queue_pending") or [])]
    current: dict[str, Any] | None = None
    for j in ls:
        if isinstance(j, dict) and j.get("status") == "in_progress":
            current = dict(j)
            break
    progress = ws.get("progress") if isinstance(ws, dict) else None
    if current is not None:
        current["progress"] = progress if isinstance(progress, dict) and progress.get("prompt_id") == current.get("id") else None
    elif running_items:
        # ComfyUI /api/jobs may lag behind the queue; expose the running prompt id.
        current = {"id": running_items[0].get("id"), "status": "in_progress", "progress": None}
    return {
        "reachable": True,
        "queue_running": len(running_items),
        "queue_pending": len(pending_items),
        "running": running_items,
        "pending": pending_items,
        "jobs": ls[:limit],
        "current_job": current,
        "progress": progress,
        "ws": ws,
    }


async def _comfy_post(path: str, json_body: Any = None) -> JSONResponse:
    if config.MOCK:
        return JSONResponse(content={"ok": True, "mock": True, "path": path})
    url = f"{config.COMFY_URL}{path}"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=json_body if json_body is not None else {})
    except httpx.HTTPError as exc:
        return JSONResponse(status_code=502, content={"ok": False, "error": f"无法连接 ComfyUI: {exc}"})
    if resp.status_code >= 400:
        status = resp.status_code if resp.status_code < 500 else 502
        return JSONResponse(status_code=status, content={"ok": False, "error": (resp.text or f"HTTP {resp.status_code}")[:300]})
    try:
        data = resp.json()
    except Exception:
        data = {}
    return JSONResponse(content={"ok": True, "result": data})


@app.get("/api/comfyui/jobs")
async def get_comfyui_jobs(limit: int = Query(default=15, ge=1, le=50)):
    return await _collect_comfy_jobs(limit)


@app.post("/api/comfyui/interrupt")
async def post_comfyui_interrupt():
    _touch_activity()
    return await _comfy_post("/api/interrupt", {})


@app.post("/api/comfyui/queue/clear")
async def post_comfyui_queue_clear():
    _touch_activity()
    return await _comfy_post("/api/queue", {"clear": True})


@app.post("/api/comfyui/jobs/{job_id}/cancel")
async def post_comfyui_job_cancel(job_id: str):
    _touch_activity()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", job_id or ""):
        return JSONResponse(status_code=400, content={"ok": False, "error": "非法任务 ID"})
    return await _comfy_post(f"/api/jobs/{job_id}/cancel", {})


@app.get("/api/logs")
async def get_logs(
    unit: Literal["strata-qwen4", "strata-glimmer", "strata-nemochonk", "strata-engine", "comfyui", "kernel", "ai-console"] = "strata-qwen4",
    lines: int = Query(default=150, ge=20, le=500),
    q: str = Query(default="", max_length=120),
):
    data = await asyncio.to_thread(telemetry.collect_logs_sync, unit, lines, q)
    return data


@app.get("/api/inventory")
async def get_inventory():
    return await asyncio.to_thread(telemetry.collect_inventory_sync)


@app.get("/api/assets")
async def list_assets(
    scope: Literal["all", "output", "input"] = "all",
    q: str = Query(default="", max_length=120),
):
    return await asyncio.to_thread(assets.list_assets_sync, scope, q)


@app.get("/api/workflows")
async def list_workflows(q: str = Query(default="", max_length=120)):
    return await asyncio.to_thread(assets.list_workflows_sync, q)


@app.get("/api/workflows/file")
async def get_workflow_file(
    path: str = Query(min_length=1, max_length=260),
    download: bool = False,
):
    try:
        target, _norm = await asyncio.to_thread(assets.resolve_workflow_path, path)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
    except FileNotFoundError as exc:
        return JSONResponse(status_code=404, content={"ok": False, "error": str(exc)})
    if download:
        return FileResponse(target, filename=target.name, media_type="application/json")
    return FileResponse(target, media_type="application/json", headers={"Cache-Control": "no-cache"})


@app.post("/api/workflows/rename")
async def rename_workflow(payload: WorkflowRenameRequest):
    _touch_activity()
    try:
        return await asyncio.to_thread(assets.rename_workflow_sync, payload.old_path, payload.new_name)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
    except FileNotFoundError as exc:
        return JSONResponse(status_code=404, content={"ok": False, "error": str(exc)})
    except FileExistsError as exc:
        return JSONResponse(status_code=409, content={"ok": False, "error": str(exc)})


@app.post("/api/workflows/upload")
async def upload_workflow(request: Request):
    _touch_activity()
    ctype = request.headers.get("content-type", "")
    if "multipart/form-data" not in ctype:
        return JSONResponse(status_code=400, content={"ok": False, "error": "需要 multipart/form-data 上传"})
    max_body = assets.MAX_WORKFLOW_BYTES + 1024 * 1024
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and int(cl) > max_body:
        return JSONResponse(status_code=413, content={"ok": False, "error": "上传工作流超过 16 MiB 限制"})
    try:
        body = await request.body()
    except Exception as exc:
        return JSONResponse(status_code=400, content={"ok": False, "error": f"读取上传失败: {exc}"})
    if len(body) > max_body:
        return JSONResponse(status_code=413, content={"ok": False, "error": "上传工作流超过 16 MiB 限制"})
    try:
        fields, files = await asyncio.to_thread(assets.parse_multipart_form, body, ctype)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
    file_entry = next((f for f in files if f.get("name") == "file"), files[0] if files else None)
    if not file_entry:
        return JSONResponse(status_code=400, content={"ok": False, "error": "缺少上传文件字段 file"})
    subdir = fields.get("subdir") or request.query_params.get("subdir") or ""
    try:
        return await asyncio.to_thread(
            assets.upload_workflow_sync, file_entry.get("filename", ""), file_entry.get("data", b""), subdir
        )
    except ValueError as exc:
        status = 413 if "MiB" in str(exc) else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": str(exc)})


@app.post("/api/workflows/save")
async def save_workflow(payload: WorkflowSaveRequest):
    _touch_activity()
    try:
        return await asyncio.to_thread(assets.save_workflow_sync, payload.path, payload.content)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
    except FileNotFoundError as exc:
        return JSONResponse(status_code=404, content={"ok": False, "error": str(exc)})


@app.post("/api/workflows/delete")
async def delete_workflows(payload: WorkflowDeleteRequest):
    _touch_activity()
    res = await asyncio.to_thread(assets.delete_workflows_sync, payload.paths)
    if not res["deleted"] and res["errors"]:
        return JSONResponse(status_code=400, content={**res, "error": res["errors"][0]["error"]})
    return res


@app.get("/api/assets/file")
async def get_asset_file(
    scope: Literal["output", "input"],
    path: str = Query(min_length=1, max_length=260),
    download: bool = False,
):
    try:
        target, _norm = await asyncio.to_thread(assets.resolve_asset_path, scope, path)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
    except FileNotFoundError as exc:
        return JSONResponse(status_code=404, content={"ok": False, "error": str(exc)})

    if download:
        return FileResponse(target, filename=target.name)
    return FileResponse(target, headers={"Cache-Control": "no-cache"})


@app.post("/api/assets/delete")
async def delete_assets(payload: AssetBatchRequest):
    refs = [(item.scope, item.path) for item in payload.items]
    res = await asyncio.to_thread(assets.delete_assets_sync, refs)
    if res["deleted"]:
        await _cleanup_comfy_history(res["deleted"])
    if not res["deleted"] and res["errors"]:
        return JSONResponse(status_code=400, content={**res, "error": res["errors"][0]["error"]})
    return res


@app.post("/api/assets/upload")
async def upload_asset(request: Request):
    ctype = request.headers.get("content-type", "")
    if "multipart/form-data" not in ctype:
        return JSONResponse(status_code=400, content={"ok": False, "error": "需要 multipart/form-data 上传"})
    max_body = assets.MAX_UPLOAD_BYTES + 2 * 1024 * 1024
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and int(cl) > max_body:
        return JSONResponse(status_code=413, content={"ok": False, "error": "上传文件超过 50 MiB 限制"})
    try:
        body = await request.body()
    except Exception as exc:
        return JSONResponse(status_code=400, content={"ok": False, "error": f"读取上传失败: {exc}"})
    if len(body) > max_body:
        return JSONResponse(status_code=413, content={"ok": False, "error": "上传文件超过 50 MiB 限制"})
    try:
        fields, files = await asyncio.to_thread(assets.parse_multipart_form, body, ctype)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
    file_entry = next((f for f in files if f.get("name") == "file"), files[0] if files else None)
    if not file_entry:
        return JSONResponse(status_code=400, content={"ok": False, "error": "缺少上传文件字段 file"})
    subdir = fields.get("subdir") or request.query_params.get("subdir") or ""
    try:
        res = await asyncio.to_thread(
            assets.upload_assets_sync, file_entry.get("filename", ""), file_entry.get("data", b""), subdir
        )
        return res
    except ValueError as exc:
        status = 413 if "MiB" in str(exc) else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": str(exc)})


@app.post("/api/assets/to-input")
async def assets_to_input(payload: AssetBatchRequest):
    refs = [(item.scope, item.path) for item in payload.items]
    res = await asyncio.to_thread(assets.to_input_sync, refs)
    if not res["copied"] and res["errors"]:
        return JSONResponse(status_code=400, content={**res, "error": res["errors"][0]["error"]})
    return res


@app.get("/api/assets/metadata")
async def asset_metadata(
    scope: Literal["output", "input"],
    path: str = Query(min_length=1, max_length=260),
):
    try:
        return await asyncio.to_thread(assets.read_asset_metadata_sync, scope, path)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
    except FileNotFoundError as exc:
        return JSONResponse(status_code=404, content={"ok": False, "error": str(exc)})


@app.get("/api/assets/trash")
async def get_trash():
    return await asyncio.to_thread(assets.list_trash_sync)


@app.get("/api/assets/trash/file")
async def get_trash_file(
    trash_id: str = Query(min_length=8, max_length=64),
    download: bool = False,
):
    try:
        target, entry = await asyncio.to_thread(assets.resolve_trash_file, trash_id)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
    except FileNotFoundError as exc:
        return JSONResponse(status_code=404, content={"ok": False, "error": str(exc)})
    if download:
        return FileResponse(target, filename=entry.get("name") or target.name)
    return FileResponse(target, headers={"Cache-Control": "no-cache"})


@app.post("/api/assets/trash/restore")
async def restore_trash(payload: TrashIdsRequest):
    if not payload.trash_ids:
        return JSONResponse(status_code=400, content={"ok": False, "error": "需要指定 trash_ids"})
    res = await asyncio.to_thread(assets.restore_trash_sync, payload.trash_ids)
    if not res["restored"] and res["errors"]:
        return JSONResponse(status_code=400, content={**res, "error": res["errors"][0]["error"]})
    return res


@app.post("/api/assets/trash/purge")
async def purge_trash(payload: TrashPurgeRequest):
    if not payload.all and not payload.trash_ids:
        return JSONResponse(status_code=400, content={"ok": False, "error": "需要指定 trash_ids 或 all=true"})
    res = await asyncio.to_thread(assets.purge_trash_sync, payload.trash_ids, payload.all)
    if not res["purged"] and res["errors"]:
        return JSONResponse(status_code=400, content={**res, "error": res["errors"][0]["error"]})
    return res


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


@app.post("/api/assets/zip")
async def download_assets_zip(payload: AssetBatchRequest):
    refs = [(item.scope, item.path) for item in payload.items]
    try:
        tmp_path, count = await asyncio.to_thread(assets.build_zip_to_tempfile_sync, refs)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
    except FileNotFoundError as exc:
        return JSONResponse(status_code=404, content={"ok": False, "error": str(exc)})
    return FileResponse(
        tmp_path,
        media_type="application/zip",
        filename=f"comfyui-assets-{count}.zip",
        background=BackgroundTask(_unlink_quiet, tmp_path),
    )


async def sse_event_stream(request: Request):
    """SSE generator: first event is ``init`` (full snapshot + history), then
    incremental ``tick`` events with the latest sample and history-less overview."""
    global _sample_seq
    last_seq = -1
    first = True
    while True:
        if shutdown_event.is_set() or await request.is_disconnected():
            break
        if first:
            if _data_cond is not None:
                async with _data_cond:
                    snap = _latest_snapshot
                    last_seq = _sample_seq
            else:
                snap = _latest_snapshot
            if snap is None:
                snap = await telemetry.collect_overview(record_history=True)
            init_payload = {
                "type": "init",
                "overview": {**snap, "transition": controller.get_transition_state()},
                "sample": snap.get("sample") or (snap.get("history") or [None])[-1],
            }
            yield f"data: {json.dumps(init_payload, ensure_ascii=False)}\n\n"
            first = False
            continue

        # Wait for the next sampler tick via the Condition, bounded by a
        # timeout so we can poll for client disconnect / shutdown.
        timeout = max(1.0, config.SAMPLE_INTERVAL_S * 2.5)
        if _data_cond is not None:
            async with _data_cond:
                if _sample_seq == last_seq and not shutdown_event.is_set():
                    try:
                        await asyncio.wait_for(_data_cond.wait(), timeout=timeout)
                    except asyncio.TimeoutError:
                        pass
                last_seq = _sample_seq
        else:
            try:
                await asyncio.wait_for(shutdown_event.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                pass
        if shutdown_event.is_set():
            break
        if await request.is_disconnected():
            break
        snap = _latest_snapshot or {}
        if _latest_tick is not None and _latest_tick.get("_snapshot_ts") == snap.get("timestamp"):
            tick_payload = dict(_latest_tick)
            tick_payload["overview"] = dict(tick_payload.get("overview") or {})
        else:
            tick_payload = _build_tick(snap)
        tick_payload.pop("_snapshot_ts", None)
        tick_payload["sample"] = (
            tick_payload.get("sample") or snap.get("sample") or telemetry.get_latest_sample()
        )
        tick_payload["overview"]["transition"] = controller.get_transition_state()
        yield f"data: {json.dumps(tick_payload, ensure_ascii=False)}\n\n"


@app.get("/api/events")
async def sse_events(request: Request):
    return StreamingResponse(
        sse_event_stream(request),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")
