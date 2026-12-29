"""Serialized GPU mode / systemd switching controller for AI Console.

Behaviour:
- after ``systemctl stop`` waits until the unit is inactive AND GPU memory is
  actually released (``_wait_gpu_released``) instead of a blind 1.5s sleep;
- ``_wait_http`` fails fast when the unit goes ``failed``/``inactive`` and
  surfaces the last ``journalctl`` lines instead of waiting the full timeout;
- transition state records ``last_error`` / ``last_finished_at`` /
  ``last_target`` so other open pages can see failures via SSE;
- supports ``restart`` of the active (or a named) service;
- ``AI_CONSOLE_MOCK=1`` simulates a ~2 second switch without systemd/GPU.
"""
from __future__ import annotations

import asyncio
import time
import weakref
from typing import Literal

import httpx

import comfy_ws
import config
import mock_state

TargetMode = Literal["qwen4", "glimmer", "nemochonk", "comfyui", "stop", "restart"]

_switch_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()
_transition_state: dict[str, str | float | bool] = {
    "switching": False,
    "target": "",
    "message": "",
    "started_at": 0.0,
    "last_error": "",
    "last_finished_at": 0.0,
    "last_target": "",
}

_TARGET_DISPLAY = {
    "qwen4": ("Strata Qwen4 对话与推理模式", config.STRATA_URL),
    "glimmer": ("Strata Glimmer 1.5 30B 对话与编码模式", config.STRATA_URL),
    "nemochonk": ("Strata NemoChonk 95B 深度推理模式", config.STRATA_URL),
    "comfyui": ("ComfyUI 生图与视频模式", config.COMFY_URL),
}


def _units_map() -> dict[str, str]:
    return {
        "qwen4": config.STRATA_UNIT,
        "glimmer": config.STRATA_GLIMMER_UNIT,
        "nemochonk": config.STRATA_NEMOCHONK_UNIT,
        "comfyui": config.COMFY_UNIT,
    }


#: Generous timeout for ``systemctl start/stop/restart`` (> systemd TimeoutStopSec=60
#: on Strata units) so unpinning ~30-50 GiB of host RAM and VRAM does not fail prematurely.
SYSTEMCTL_TIMEOUT_S = 65.0


def _health_map() -> dict[str, tuple[str, float]]:
    return {
        "qwen4": (f"{config.STRATA_URL}/health", 240.0),
        "glimmer": (f"{config.STRATA_URL}/health", 240.0),
        "nemochonk": (f"{config.STRATA_URL}/health", 240.0),
        "comfyui": (f"{config.COMFY_URL}/api/system_stats", 90.0),
    }


def _get_switch_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _switch_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _switch_locks[loop] = lock
    return lock


def is_switch_locked() -> bool:
    try:
        loop = asyncio.get_running_loop()
        lock = _switch_locks.get(loop)
        return bool(lock and lock.locked())
    except RuntimeError:
        return bool(_transition_state.get("switching"))


def get_transition_state() -> dict[str, str | float | bool]:
    return dict(_transition_state)


def _set_message(msg: str) -> None:
    _transition_state["message"] = msg


async def _run_cmd(cmd: list[str], timeout: float = 8.0) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return 124, "", "timeout"
    return (
        proc.returncode if proc.returncode is not None else 1,
        (stdout or b"").decode("utf-8", "replace").strip(),
        (stderr or b"").decode("utf-8", "replace").strip(),
    )


async def _run_sudo_systemctl(action: str, unit: str) -> None:
    if config.MOCK:
        await asyncio.sleep(0.4)
        return
    rc, out, err = await _run_cmd(
        ["sudo", "-n", "/usr/bin/systemctl", action, unit],
        timeout=SYSTEMCTL_TIMEOUT_S,
    )
    if rc != 0:
        raise RuntimeError(f"systemctl {action} {unit} 失败: {err or out or f'exit {rc}'}")


async def _systemctl_is_active(unit: str) -> str:
    if config.MOCK:
        return "active"
    rc, out, _err = await _run_cmd(["systemctl", "is-active", unit])
    return (out or ("active" if rc == 0 else "inactive")).strip()


async def _journal_tail(unit: str, lines: int = 15) -> str:
    if config.MOCK:
        return "(mock) journal tail unavailable"
    rc, out, err = await _run_cmd(
        ["journalctl", "-u", unit, "-n", str(lines), "--no-pager"], timeout=6.0
    )
    text = out or err
    return text.strip()[-1600:] if text else ""


async def _gpu_compute_apps() -> list[tuple[int, int]]:
    """Return (pid, used_mib) of current GPU compute processes."""
    if config.MOCK:
        return []
    rc, out, _err = await _run_cmd(
        ["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
        timeout=4.0,
    )
    apps: list[tuple[int, int]] = []
    if rc != 0 or not out:
        return apps
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            apps.append((int(float(parts[0])), int(float(parts[1]))))
        except ValueError:
            continue
    return apps


async def _wait_gpu_released(units: str | list[str] | tuple[str, ...], timeout_s: float = 20.0, idle_mib: int = 1024) -> bool:
    """Wait until ``units`` are inactive and GPU compute memory is released.

    Returns True when released, False on timeout. Callers must handle False
    instead of reporting that GPU memory was released unconditionally.
    """
    if config.MOCK:
        await asyncio.sleep(0.3)
        return True
    unit_list = [units] if isinstance(units, str) else list(units)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        states = await asyncio.gather(*(_systemctl_is_active(u) for u in unit_list))
        if any(s in ("active", "activating", "deactivating", "reloading") for s in states):
            await asyncio.sleep(1.0)
            continue
        apps = await _gpu_compute_apps()
        total_mib = sum(mib for _pid, mib in apps)
        if not apps or total_mib < idle_mib:
            return True
        await asyncio.sleep(1.0)
    return False


async def _wait_http(url: str, timeout_s: float = 120.0, unit: str = "") -> None:
    """Poll an HTTP health URL; fail fast if the backing systemd unit dies."""
    if config.MOCK:
        await asyncio.sleep(1.2)
        return
    deadline = time.monotonic() + timeout_s
    started = time.monotonic()
    async with httpx.AsyncClient(timeout=2.0) as client:
        while time.monotonic() < deadline:
            try:
                r = await client.get(url)
                if r.status_code == 200:
                    if url.endswith("/health"):
                        data = r.json()
                        if data.get("loaded") is True:
                            return
                    else:
                        return
            except Exception:
                pass

            if unit and not config.MOCK and time.monotonic() - started > 5.0:
                state = await _systemctl_is_active(unit)
                if state in ("failed", "inactive"):
                    tail = await _journal_tail(unit, 15)
                    hint = f"\n--- journalctl -u {unit} -n 15 ---\n{tail}" if tail else ""
                    raise RuntimeError(
                        f"服务启动失败: {unit} 状态为 {state}，提前中止等待。{hint}"
                    )
            await asyncio.sleep(1.5)
    raise TimeoutError(f"等待服务就绪超时: {url}")


def _resolve_restart_unit(service: str | None) -> str:
    units = _units_map()
    if service in units:
        return units[service]
    raise ValueError(f"未知重启目标: {service}")


async def _active_unit_async() -> str | None:
    """Return the unit when a single managed GPU service is active, else None."""
    units = list(_units_map().values())
    states = await asyncio.gather(*(_systemctl_is_active(u) for u in units))
    active = [u for u, st in zip(units, states) if st == "active"]
    return active[0] if len(active) == 1 else None


async def switch_mode(target: TargetMode, service: str | None = None) -> dict[str, str | bool]:
    lock = _get_switch_lock()
    if lock.locked():
        raise BlockingIOError("已有模型切换操作正在进行，请稍候")

    units = _units_map()
    health_map = _health_map()
    async with lock:
        _transition_state.update({
            "switching": True,
            "target": target,
            "message": "正在执行服务切换...",
            "started_at": time.time(),
            "last_error": "",
        })
        try:
            if target == "stop":
                _set_message("正在停止全部模型服务...")
                await asyncio.gather(*(_run_sudo_systemctl("stop", u) for u in units.values()))
                _set_message("正在等待 GPU 显存释放...")
                released = await _wait_gpu_released(list(units.values()))
                if not released:
                    raise TimeoutError("全部模型服务已停止，但 GPU 显存未完全释放")
                result = {"ok": True, "mode": "stopped", "detail": "已停止全部 GPU 模型服务，显存已释放"}
                if config.MOCK:
                    mock_state.active_mode = "stopped"
            elif target == "restart":
                unit = _resolve_restart_unit(service) if service else await _active_unit_async()
                if not unit:
                    raise RuntimeError("restart 需要指定目标服务（qwen4/glimmer/nemochonk/comfyui），且当前没有单独运行的服务")
                name = next((k for k, u in units.items() if u == unit), service or "qwen4")
                health_url, timeout_s = health_map[name]
                _set_message(f"正在重启 {name} 服务 ({unit})...")
                await _run_sudo_systemctl("restart", unit)
                _set_message(f"等待 {name} 服务就绪...")
                await _wait_http(health_url, timeout_s=timeout_s, unit=unit)
                if name == "comfyui":
                    comfy_ws.poke()
                result = {"ok": True, "mode": name, "detail": f"已重启 {name} 服务"}
                if config.MOCK:
                    mock_state.active_mode = name
            elif target in units:
                peers = [u for k, u in units.items() if k != target]
                target_unit = units[target]
                health_url, timeout_s = health_map[target]
                label, url_hint = _TARGET_DISPLAY.get(target, (target, ""))
                _set_message(f"正在停止其他模型服务并释放显存...")
                await asyncio.gather(*(_run_sudo_systemctl("stop", u) for u in peers))
                released = await _wait_gpu_released(peers)
                if not released:
                    raise TimeoutError("其他模型服务已停止，但 GPU 显存未完全释放，未启动目标服务")
                _set_message(f"正在启动 {label} ({target_unit})...")
                await _run_sudo_systemctl("start", target_unit)
                _set_message(f"等待 {target} 服务就绪...")
                await _wait_http(health_url, timeout_s=timeout_s, unit=target_unit)
                if target == "comfyui":
                    comfy_ws.poke()
                result = {"ok": True, "mode": target, "detail": f"已切换至{label} ({url_hint})"}
                if config.MOCK:
                    mock_state.active_mode = target
            else:
                raise ValueError(f"未知目标模式: {target}")

            return result
        except Exception as exc:
            _transition_state["last_error"] = str(exc)
            raise
        finally:
            _transition_state.update({
                "switching": False,
                "target": "",
                "message": "",
                "started_at": 0.0,
                "last_finished_at": time.time(),
                "last_target": target,
            })
