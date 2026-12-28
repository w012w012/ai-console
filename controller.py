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

TargetMode = Literal["qwen4", "comfyui", "stop", "restart"]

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

_UNIT_BY_TARGET = {
    "qwen4": config.STRATA_UNIT,
    "comfyui": config.COMFY_UNIT,
}
_HEALTH_URL_BY_TARGET = {
    "qwen4": f"{config.STRATA_URL}/health",
    "comfyui": f"{config.COMFY_URL}/api/system_stats",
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
    rc, out, err = await _run_cmd(["sudo", "-n", "/usr/bin/systemctl", action, unit])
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


async def _wait_gpu_released(unit: str, timeout_s: float = 20.0, idle_mib: int = 1024) -> bool:
    """Wait until ``unit`` is inactive and GPU compute memory is released.

    Returns True when released, False on timeout (caller proceeds anyway).
    """
    if config.MOCK:
        await asyncio.sleep(0.3)
        return True
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        state = await _systemctl_is_active(unit)
        if state in ("active", "activating", "deactivating", "reloading"):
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
    if service in _UNIT_BY_TARGET:
        return _UNIT_BY_TARGET[service]
    raise ValueError(f"未知重启目标: {service}")


async def _active_unit_async() -> str | None:
    """Return the unit of whichever service is currently active (None if both/neither)."""
    q = await _systemctl_is_active(config.STRATA_UNIT)
    c = await _systemctl_is_active(config.COMFY_UNIT)
    if q == "active" and c != "active":
        return config.STRATA_UNIT
    if c == "active" and q != "active":
        return config.COMFY_UNIT
    return None


async def switch_mode(target: TargetMode, service: str | None = None) -> dict[str, str | bool]:
    lock = _get_switch_lock()
    if lock.locked():
        raise BlockingIOError("已有模型切换操作正在进行，请稍候")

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
                await asyncio.gather(
                    _run_sudo_systemctl("stop", config.STRATA_UNIT),
                    _run_sudo_systemctl("stop", config.COMFY_UNIT),
                )
                result = {"ok": True, "mode": "stopped", "detail": "已停止全部 GPU 模型服务，显存已释放"}
                if config.MOCK:
                    mock_state.active_mode = "stopped"
            elif target == "restart":
                unit = _resolve_restart_unit(service) if service else await _active_unit_async()
                if not unit:
                    raise RuntimeError("restart 需要指定目标服务（qwen4/comfyui），且当前没有单独运行的服务")
                name = "qwen4" if unit == config.STRATA_UNIT else "comfyui"
                _set_message(f"正在重启 {name} 服务 ({unit})...")
                await _run_sudo_systemctl("restart", unit)
                _set_message(f"等待 {name} 服务就绪...")
                await _wait_http(_HEALTH_URL_BY_TARGET[name], timeout_s=150.0 if name == "qwen4" else 90.0, unit=unit)
                if name == "comfyui":
                    comfy_ws.poke()
                result = {"ok": True, "mode": name, "detail": f"已重启 {name} 服务"}
                if config.MOCK:
                    mock_state.active_mode = name
            elif target == "comfyui":
                _set_message("正在停止 Qwen4 并释放显存...")
                await _run_sudo_systemctl("stop", config.STRATA_UNIT)
                await _wait_gpu_released(config.STRATA_UNIT)
                _set_message("正在启动 ComfyUI 生图服务...")
                await _run_sudo_systemctl("start", config.COMFY_UNIT)
                _set_message("等待 ComfyUI API 就绪...")
                await _wait_http(f"{config.COMFY_URL}/api/system_stats", timeout_s=90.0, unit=config.COMFY_UNIT)
                comfy_ws.poke()
                result = {"ok": True, "mode": "comfyui", "detail": f"已切换至 ComfyUI 生图与视频模式 ({config.COMFY_URL})"}
                if config.MOCK:
                    mock_state.active_mode = "comfyui"
            elif target == "qwen4":
                _set_message("正在停止 ComfyUI 并释放显存...")
                await _run_sudo_systemctl("stop", config.COMFY_UNIT)
                await _wait_gpu_released(config.COMFY_UNIT)
                _set_message("正在启动 Strata LLM 服务并加载模型权重...")
                await _run_sudo_systemctl("start", config.STRATA_UNIT)
                _set_message("等待模型加载完毕...")
                await _wait_http(f"{config.STRATA_URL}/health", timeout_s=150.0, unit=config.STRATA_UNIT)
                result = {"ok": True, "mode": "qwen4", "detail": f"已切换至 Strata 对话与推理模式 ({config.STRATA_URL})"}
                if config.MOCK:
                    mock_state.active_mode = "qwen4"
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
