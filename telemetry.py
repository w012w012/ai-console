"""Hardware, service, and inference telemetry collectors for AI Console.

All paths/URLs/thresholds come from :mod:`config`. When ``AI_CONSOLE_MOCK=1``
the collectors return simulated data so the console is fully interactive on a
machine without GPU/systemd.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import re
import subprocess
import time
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import psutil

import config
import comfy_ws
import mock_state
import storage

STRATA_URL = config.STRATA_URL
COMFY_URL = config.COMFY_URL
HOME = config.HOME
HISTORY_MAX = config.HISTORY_MAX

_history: deque[dict[str, Any]] = deque(maxlen=HISTORY_MAX)
_static_cache: dict[str, Any] | None = None
_client: httpx.AsyncClient | None = None
_prev_disk_io: tuple[float, Any] | None = None
_prev_net_io: tuple[float, str, Any] | None = None
_last_cpu_pct: float = 0.0
_last_cpu_iowait_pct: float = 0.0
_last_cpu_per_core: list[float] = []
_last_net_rates: dict[str, Any] = {"iface": "", "rx_mb_s": 0.0, "tx_mb_s": 0.0}
_latest_sample: dict[str, Any] | None = None
_agg_bucket: list[dict[str, Any]] = []
_last_agg_ts: float = 0.0
_GPU_FIELD_CACHE: list[str] | None = None
_last_gpu_procs: list[dict[str, Any]] = []
_last_gpu_procs_at: float = 0.0
_mock_t0 = time.time()
_last_disk_rates: dict[str, float] = {
    "read_mb_s": 0.0,
    "write_mb_s": 0.0,
    "read_iops": 0.0,
    "write_iops": 0.0,
    "busy_pct": 0.0,
}

_THROTTLE_BITS: dict[int, str] = {
    0x1: "gpu_idle",
    0x2: "applications_clocks_setting",
    0x4: "sw_power_cap",
    0x8: "hw_slowdown",
    0x10: "sync_boost",
    0x20: "sw_thermal_slowdown",
    0x40: "hw_thermal_slowdown",
    0x80: "hw_power_brake_slowdown",
    0x100: "display_clock_setting",
}
#: Throttle reason bits that indicate abnormal thermal / hardware throttling
#: (excludes gpu_idle 0x1 and normal GPU Boost sw_power_cap 0x4).
_THROTTLE_WARN_BITS = {0x8, 0x20, 0x40, 0x80}


def _decode_throttle_reasons(raw: str) -> tuple[list[str], list[str]]:
    """Decode ``clocks_event_reasons.active`` hex mask into reason names."""
    try:
        mask = int(str(raw).strip(), 0)
    except Exception:
        return [], []
    all_reasons = [name for bit, name in _THROTTLE_BITS.items() if mask & bit]
    warn_reasons = [name for bit, name in _THROTTLE_BITS.items() if mask & bit and bit in _THROTTLE_WARN_BITS]
    return all_reasons, warn_reasons


def get_latest_sample() -> dict[str, Any] | None:
    return dict(_latest_sample) if _latest_sample else None


def get_history_snapshot() -> list[dict[str, Any]]:
    return [dict(s) for s in _history]


def get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=2.0)
    return _client


async def close_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


def _run_sync(cmd: list[str], timeout: float = 3.0) -> tuple[int, str]:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return res.returncode, res.stdout.strip()
    except Exception:
        return 1, ""


def _read_static_info() -> dict[str, Any]:
    global _static_cache
    if _static_cache is not None:
        return _static_cache

    if config.MOCK:
        _static_cache = {
            "hostname": "macbook-mock",
            "os": "macOS (MOCK)",
            "kernel": "mock-kernel",
            "cpu_model": "Apple M-Series (Mock)",
            "cpu_cores": 10,
            "cpu_threads": 10,
            "turing_unlocked": False,
            "user": os.environ.get("USER", "dev"),
        }
        return _static_cache

    cpu_model = "Unknown CPU"
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip()
                break
    except Exception:
        pass

    kernel = os.uname().release
    hostname = os.uname().nodename
    os_name = "Linux"
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if line.startswith("PRETTY_NAME="):
                os_name = line.split("=", 1)[1].strip().strip('"')
                break
    except Exception:
        pass

    turing_unlocked = False
    try:
        cmdline = Path("/proc/cmdline").read_text()
        lsmod = Path("/proc/modules").read_text()
        turing_unlocked = ("turing_unlock.targets=" in cmdline) and ("turing_unlock " in lsmod)
    except Exception:
        pass

    _static_cache = {
        "hostname": hostname,
        "os": os_name,
        "kernel": kernel,
        "cpu_model": cpu_model,
        "cpu_cores": psutil.cpu_count(logical=False) or 4,
        "cpu_threads": psutil.cpu_count(logical=True) or 8,
        "turing_unlocked": turing_unlocked,
        "user": os.environ.get("USER") or "user",
    }
    return _static_cache


def _read_temperatures_sync() -> dict[str, float | None]:
    cpu_tctl = None
    cpu_tccd1 = None
    nvme_temp = None
    try:
        temps = psutil.sensors_temperatures() or {}
        for entry in temps.get("k10temp", []):
            if entry.label == "Tctl":
                cpu_tctl = round(float(entry.current), 1)
            elif entry.label == "Tccd1":
                cpu_tccd1 = round(float(entry.current), 1)
        if cpu_tctl is None:
            for key in ("zenpower", "coretemp", "cpu_thermal", "acpitz"):
                entries = temps.get(key) or []
                if not entries:
                    continue
                pkg = next((e for e in entries if "package" in (e.label or "").lower()), entries[0])
                cpu_tctl = round(float(pkg.current), 1)
                break
        for entry in temps.get("nvme", []):
            if entry.label == "Composite" or nvme_temp is None:
                nvme_temp = round(float(entry.current), 1)
    except Exception:
        pass
    return {"cpu_tctl_c": cpu_tctl, "cpu_tccd1_c": cpu_tccd1, "nvme_temp_c": nvme_temp}


def _pick_disk_counter(disk_counters: dict[str, Any]) -> tuple[str, Any]:
    if not disk_counters:
        return "disk", None
    pref = config.DISK_DEVICE
    if pref and pref in disk_counters:
        return pref, disk_counters[pref]
    skip_prefixes = ("loop", "ram", "zram", "dm-", "sr")
    candidates = [
        (name, c) for name, c in disk_counters.items()
        if not name.startswith(skip_prefixes)
    ]
    if not candidates:
        return next(iter(disk_counters.items()))
    whole = [
        (n, c) for n, c in candidates
        if not re.match(r"^(nvme\d+n\d+p\d+|sd[a-z]+\d+|vd[a-z]+\d+|hd[a-z]+\d+)$", n)
    ]
    pool = whole or candidates
    pool_map = dict(pool)
    if "nvme0n1" in pool_map:
        return "nvme0n1", pool_map["nvme0n1"]
    return max(pool, key=lambda kv: kv[1].read_bytes + kv[1].write_bytes)


def _collect_system_sync(update_disk_rate: bool = False) -> dict[str, Any]:
    global _prev_disk_io, _last_disk_rates
    static = _read_static_info()

    if config.MOCK:
        t = time.time() - _mock_t0
        return {
            **static,
            "cpu_pct": round(18 + 12 * math.sin(t / 7.0) + 4 * math.sin(t / 2.3), 1),
            "cpu_iowait_pct": round(max(0.0, 1.4 + 0.9 * math.sin(t / 6.0)), 1),
            "cpu_per_core": [round(max(1.0, min(98.0, 18 + 14 * math.sin(t / (3.5 + i * 0.6)))), 1) for i in range(10)],
            "cpu_temp_c": round(52 + 6 * math.sin(t / 11.0), 1),
            "cpu_tccd1_c": round(50 + 6 * math.sin(t / 11.0), 1),
            "load_avg": [1.2, 1.0, 0.9],
            "ram": {
                "total_bytes": 78 * 1024**3,
                "used_bytes": int(33 * 1024**3 + 2 * 1024**3 * math.sin(t / 13.0)),
                "available_bytes": int(44 * 1024**3),
                "pct": 42.3,
            },
            "disk": {
                "mount": "/",
                "device": "nvme0n1",
                "total_bytes": int(931.5 * 1024**3),
                "used_bytes": int(412 * 1024**3),
                "free_bytes": int(519.5 * 1024**3),
                "pct": 44.2,
                "temp_c": 41.0,
                "total_read_bytes": int(812 * 1024**3),
                "total_write_bytes": int(356 * 1024**3),
                "read_mb_s": round(max(0.0, 12 + 8 * math.sin(t / 3.0)), 2),
                "write_mb_s": round(max(0.0, 6 + 5 * math.sin(t / 4.0)), 2),
                "read_iops": round(max(0.0, 220 + 120 * math.sin(t / 5.0)), 1),
                "write_iops": round(max(0.0, 90 + 60 * math.sin(t / 6.0)), 1),
                "busy_pct": round(max(0.0, 9 + 6 * math.sin(t / 8.0)), 1),
            },
            "swap": {
                "total_bytes": 8 * 1024**3,
                "used_bytes": int((96 + 48 * math.sin(t / 17.0)) * 1024**2),
                "pct": round((96 + 48 * math.sin(t / 17.0)) / (8 * 1024) * 100, 2),
            },
            "network": {
                "iface": "enp5s0",
                "rx_mb_s": round(max(0.0, 2.4 + 1.6 * math.sin(t / 4.0)), 2),
                "tx_mb_s": round(max(0.0, 1.1 + 0.8 * math.sin(t / 5.0)), 2),
                "rx_total_bytes": int(12.4 * 1024**3),
                "tx_total_bytes": int(6.1 * 1024**3),
            },
            "uptime_s": int(time.time() - psutil.boot_time()),
        }

    # Single sampling source: only the background sampler (record_history=True
    # -> update_disk_rate=True) may call cpu_percent(interval=None); every other
    # call reuses the last sampled value so the sampling window stays intact.
    global _last_cpu_pct, _last_cpu_iowait_pct, _last_cpu_per_core
    if update_disk_rate:
        _last_cpu_pct = psutil.cpu_percent(interval=None)
        try:
            ct = psutil.cpu_times_percent(interval=None)
            _last_cpu_iowait_pct = round(float(getattr(ct, "iowait", 0.0) or 0.0), 1)
        except Exception:
            _last_cpu_iowait_pct = 0.0
        try:
            _last_cpu_per_core = [round(float(x), 1) for x in psutil.cpu_percent(interval=None, percpu=True)]
        except Exception:
            _last_cpu_per_core = []
    cpu_pct = _last_cpu_pct
    load1, load5, load15 = os.getloadavg()
    vm = psutil.virtual_memory()
    swap = psutil.swap_memory()
    try:
        disk = psutil.disk_usage(config.DISK_MOUNT)
    except Exception:
        disk = psutil.disk_usage("/")
    uptime_s = max(0, int(time.time() - psutil.boot_time()))
    temps = _read_temperatures_sync()

    # Physical block device IO (configurable or auto-detected)
    disk_counters = psutil.disk_io_counters(perdisk=True) or {}
    disk_dev, nvme_io = _pick_disk_counter(disk_counters)
    now_mono = time.monotonic()
    if update_disk_rate and nvme_io is not None:
        if _prev_disk_io is not None:
            prev_t, prev_c = _prev_disk_io
            dt = max(0.2, now_mono - prev_t)
            d_read = max(0, nvme_io.read_bytes - prev_c.read_bytes)
            d_write = max(0, nvme_io.write_bytes - prev_c.write_bytes)
            d_rcnt = max(0, nvme_io.read_count - prev_c.read_count)
            d_wcnt = max(0, nvme_io.write_count - prev_c.write_count)
            d_busy = max(0, getattr(nvme_io, "busy_time", 0) - getattr(prev_c, "busy_time", 0))
            _last_disk_rates = {
                "read_mb_s": round(d_read / (1024 * 1024) / dt, 2),
                "write_mb_s": round(d_write / (1024 * 1024) / dt, 2),
                "read_iops": round(d_rcnt / dt, 1),
                "write_iops": round(d_wcnt / dt, 1),
                "busy_pct": round(min(100.0, d_busy / (dt * 1000.0) * 100.0), 1),
            }
        _prev_disk_io = (now_mono, nvme_io)

    # Network throughput (configurable via AI_CONSOLE_NET_IFACE or auto-detected)
    global _prev_net_io, _last_net_rates
    try:
        net_all = psutil.net_io_counters(pernic=True) or {}
        nic = None
        if config.NET_IFACE and config.NET_IFACE in net_all:
            nic = config.NET_IFACE
        else:
            skip_nic_prefixes = ("lo", "docker", "br-", "veth", "virbr")
            candidates = [
                (name, c) for name, c in net_all.items()
                if not name.startswith(skip_nic_prefixes) and (c.bytes_recv + c.bytes_sent) > 0
            ]
            if not candidates:
                candidates = [(name, c) for name, c in net_all.items() if name != "lo"]
            if candidates:
                nic = max(candidates, key=lambda kv: kv[1].bytes_recv + kv[1].bytes_sent)[0]
        net_c = net_all.get(nic) if nic else None
        if update_disk_rate and nic and net_c is not None:
            if _prev_net_io is not None and _prev_net_io[1] == nic:
                prev_t, _prev_name, prev_c = _prev_net_io
                dt = max(0.2, now_mono - prev_t)
                _last_net_rates = {
                    "iface": nic,
                    "rx_mb_s": round(max(0, net_c.bytes_recv - prev_c.bytes_recv) / (1024 * 1024) / dt, 2),
                    "tx_mb_s": round(max(0, net_c.bytes_sent - prev_c.bytes_sent) / (1024 * 1024) / dt, 2),
                }
            elif _prev_net_io is None:
                _last_net_rates = {"iface": nic, "rx_mb_s": 0.0, "tx_mb_s": 0.0}
            _prev_net_io = (now_mono, nic, net_c)
        elif nic and net_c is not None:
            _last_net_rates = {"iface": nic, "rx_mb_s": _last_net_rates.get("rx_mb_s", 0.0), "tx_mb_s": _last_net_rates.get("tx_mb_s", 0.0)}
    except Exception:
        net_c = None

    return {
        **static,
        "cpu_pct": round(cpu_pct, 1),
        "cpu_iowait_pct": _last_cpu_iowait_pct,
        "cpu_per_core": list(_last_cpu_per_core),
        "cpu_temp_c": temps["cpu_tctl_c"],
        "cpu_tccd1_c": temps["cpu_tccd1_c"],
        "load_avg": [round(load1, 2), round(load5, 2), round(load15, 2)],
        "ram": {
            "total_bytes": vm.total,
            "used_bytes": vm.total - vm.available,
            "available_bytes": vm.available,
            "pct": round((vm.total - vm.available) / vm.total * 100, 1) if vm.total else 0.0,
        },
        "disk": {
            "mount": config.DISK_MOUNT,
            "device": disk_dev,
            "total_bytes": disk.total,
            "used_bytes": disk.used,
            "free_bytes": disk.free,
            "pct": round(disk.used / disk.total * 100, 1) if disk.total else 0.0,
            "temp_c": temps["nvme_temp_c"],
            "total_read_bytes": nvme_io.read_bytes if nvme_io else 0,
            "total_write_bytes": nvme_io.write_bytes if nvme_io else 0,
            **_last_disk_rates,
        },
        "swap": {
            "total_bytes": swap.total,
            "used_bytes": swap.used,
            "pct": round(swap.percent, 2) if swap.total else 0.0,
        },
        "network": {
            **_last_net_rates,
            "rx_total_bytes": net_c.bytes_recv if net_c is not None else 0,
            "tx_total_bytes": net_c.bytes_sent if net_c is not None else 0,
        },
        "uptime_s": uptime_s,
    }


def _collect_gpu_sync() -> dict[str, Any]:
    if config.MOCK:
        t = time.time() - _mock_t0
        return {
            "available": True,
            "index": 0,
            "name": "NVIDIA GeForce RTX 2080 Ti (Mock)",
            "temp_c": round(58 + 8 * math.sin(t / 9.0), 1),
            "power_w": round(120 + 40 * math.sin(t / 6.0), 1),
            "power_limit_w": 250.0,
            "power_max_w": 280.0,
            "power_pct": round((120 + 40 * math.sin(t / 6.0)) / 250.0 * 100, 1),
            "util_pct": round(max(0.0, min(100.0, 35 + 30 * math.sin(t / 5.0)))),
            "mem_util_pct": round(max(0.0, min(100.0, 20 + 15 * math.sin(t / 7.0)))),
            "vram_used_mib": int(18200 + 900 * math.sin(t / 8.0)),
            "vram_total_mib": 22528,
            "vram_free_mib": int(22528 - 18200 - 900 * math.sin(t / 8.0)),
            "vram_pct": round((18200 + 900 * math.sin(t / 8.0)) / 22528 * 100, 1),
            "clock_sm_mhz": 1785,
            "clock_mem_mhz": 7001,
            "pcie_gen": 3,
            "pcie_width": 16,
            "driver_version": "580.xx.xx (mock)",
            "fan_pct": 42,
            "pstate": "P2",
            "throttle_reasons": [],
            "throttle_reasons_all": [],
            "throttle_active": False,
        }

    fields = [
        "index",
        "name",
        "temperature.gpu",
        "power.draw",
        "power.limit",
        "power.max_limit",
        "utilization.gpu",
        "utilization.memory",
        "memory.used",
        "memory.total",
        "clocks.current.sm",
        "clocks.current.memory",
        "pcie.link.gen.current",
        "pcie.link.width.current",
        "driver_version",
        "fan.speed",
        "pstate",
        "memory.free",
        "clocks_event_reasons.active",
    ]
    global _GPU_FIELD_CACHE

    def _query_gpu(query_fields: list[str]) -> dict[str, str] | None:
        rc, out = _run_sync(
            ["nvidia-smi", f"--query-gpu={','.join(query_fields)}", "--format=csv,noheader,nounits"],
            timeout=3.0,
        )
        if rc != 0 or not out:
            return None
        parts = [p.strip() for p in out.splitlines()[0].split(",")]
        if len(parts) < len(query_fields):
            return None
        return {name: val for name, val in zip(query_fields, parts)}

    # Probe once: some drivers do not expose clocks_event_reasons.active.
    if _GPU_FIELD_CACHE is None:
        fallback = [f for f in fields if f != "clocks_event_reasons.active"]
        for candidate in (fields, fallback, fields[:15]):
            if _query_gpu(candidate) is not None:
                _GPU_FIELD_CACHE = candidate
                break
        if _GPU_FIELD_CACHE is None:
            return {"available": False}

    row = _query_gpu(_GPU_FIELD_CACHE)
    if row is None:
        return {"available": False}

    def fnum(val: str, default: float = 0.0) -> float:
        try:
            return float(val)
        except Exception:
            return default

    def inum(val: str, default: int = 0) -> int:
        try:
            return int(float(val))
        except Exception:
            return default

    mem_used = inum(row.get("memory.used", "0"))
    mem_total = inum(row.get("memory.total", "22528"), 22528)
    raw_free = row.get("memory.free")
    if raw_free is None or raw_free in ("[N/A]", "N/A", ""):
        vram_free = max(0, mem_total - mem_used)
    else:
        vram_free = inum(raw_free, max(0, mem_total - mem_used))
    pwr_draw = round(fnum(row.get("power.draw", "0")), 1)
    pwr_limit = round(fnum(row.get("power.limit", "250.0"), 250.0), 1)
    fan_raw = row.get("fan.speed")
    fan_pct = inum(fan_raw, -1) if fan_raw not in (None, "[N/A]", "N/A", "") else -1
    pstate = row.get("pstate")
    if pstate in (None, "[N/A]", "N/A", ""):
        pstate = None
    throttle_raw = row.get("clocks_event_reasons.active")
    all_reasons, warn_reasons = _decode_throttle_reasons(throttle_raw or "")
    return {
        "available": True,
        "index": inum(row.get("index", "0")),
        "name": row.get("name", "GPU"),
        "temp_c": round(fnum(row.get("temperature.gpu", "0")), 1),
        "power_w": pwr_draw,
        "power_limit_w": pwr_limit,
        "power_max_w": round(fnum(row.get("power.max_limit", "280.0"), 280.0), 1),
        "power_pct": round(pwr_draw / pwr_limit * 100, 1) if pwr_limit else 0.0,
        "util_pct": inum(row.get("utilization.gpu", "0")),
        "mem_util_pct": inum(row.get("utilization.memory", "0")),
        "vram_used_mib": mem_used,
        "vram_total_mib": mem_total,
        "vram_free_mib": vram_free,
        "vram_pct": round(mem_used / mem_total * 100, 1) if mem_total else 0.0,
        "clock_sm_mhz": inum(row.get("clocks.current.sm", "0")),
        "clock_mem_mhz": inum(row.get("clocks.current.memory", "0")),
        "pcie_gen": inum(row.get("pcie.link.gen.current", "0")),
        "pcie_width": inum(row.get("pcie.link.width.current", "0")),
        "driver_version": row.get("driver_version", ""),
        "fan_pct": fan_pct,
        "pstate": pstate,
        "throttle_reasons": warn_reasons,
        "throttle_reasons_all": all_reasons,
        "throttle_active": bool(warn_reasons),
    }


def _collect_gpu_procs_sync(force: bool = False) -> list[dict[str, Any]]:
    """Collect active GPU compute processes (throttled to reduce nvidia-smi overhead)."""
    global _last_gpu_procs, _last_gpu_procs_at
    if config.MOCK:
        mode = mock_state.active_mode
        if mode == "qwen4":
            return [{"pid": 4213, "name": "strata-server", "used_mib": 19216}]
        if mode == "comfyui":
            return [{"pid": 5102, "name": "python3 (ComfyUI)", "used_mib": 13420}]
        return []

    now_mono = time.monotonic()
    if _last_gpu_procs_at > 0.0 and (not force or now_mono - _last_gpu_procs_at < 4.0):
        return list(_last_gpu_procs)

    rc, out = _run_sync(
        ["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader,nounits"],
        timeout=3.0,
    )
    _last_gpu_procs_at = now_mono
    if rc != 0:
        return list(_last_gpu_procs)
    procs: list[dict[str, Any]] = []
    for line in out.splitlines():
        line = line.strip()
        if not line or "No running processes" in line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        try:
            pid = int(float(parts[0]))
            used_mib = int(float(parts[2]))
        except ValueError:
            continue
        raw_name = parts[1]
        short_name = Path(raw_name).name if raw_name else f"pid-{pid}"
        procs.append({"pid": pid, "name": short_name, "full_name": raw_name, "used_mib": used_mib})
    procs.sort(key=lambda p: p["used_mib"], reverse=True)
    _last_gpu_procs = procs
    return list(procs)


def _collect_services_sync() -> dict[str, str]:
    if config.MOCK:
        mode = mock_state.active_mode
        return {
            "strata_qwen4": "active" if mode == "qwen4" else "inactive",
            "strata_glimmer": "active" if mode == "glimmer" else "inactive",
            "strata_nemochonk": "active" if mode == "nemochonk" else "inactive",
            "comfyui": "active" if mode == "comfyui" else "inactive",
        }
    rc_q, st_q = _run_sync(["systemctl", "is-active", config.STRATA_UNIT])
    rc_g, st_g = _run_sync(["systemctl", "is-active", config.STRATA_GLIMMER_UNIT])
    rc_n, st_n = _run_sync(["systemctl", "is-active", config.STRATA_NEMOCHONK_UNIT])
    rc_c, st_c = _run_sync(["systemctl", "is-active", config.COMFY_UNIT])
    return {
        "strata_qwen4": st_q or ("active" if rc_q == 0 else "inactive"),
        "strata_glimmer": st_g or ("active" if rc_g == 0 else "inactive"),
        "strata_nemochonk": st_n or ("active" if rc_n == 0 else "inactive"),
        "comfyui": st_c or ("active" if rc_c == 0 else "inactive"),
    }


def _mock_strata() -> dict[str, Any]:
    t = time.time() - _mock_t0
    busy = (int(t) % 40) < 12
    live_state = "generating" if busy else "idle"
    generated = int(t * 30) if busy else 0
    max_tokens = 2048
    recent_requests = []
    for i in range(5):
        ts = int(_mock_t0) - 60 * (i + 1)
        recent_requests.append({
            "id": f"mockreq{i:02d}",
            "time": ts,
            "prompt_tokens": 1024 + i * 128,
            "reused_tokens": 768,
            "output_tokens": 256 + i * 32,
            "prefill_tok_s": round(2100 + i * 35.5, 1),
            "decode_tok_s": round(31.5 + i * 0.4, 1),
            "ttft_s": round(0.42 + i * 0.03, 2),
            "hit_rate_pct": round(72.0 + i * 1.5, 1),
            "mtp_accept_pct": round(64.0 + i * 2.0, 1),
            "drafts_accepted": 128 + i * 4,
            "drafts_offered": 200,
            "pcie_share_pct": round(12.5 + i * 0.8, 1),
            "duration_s": round(15.8 + i * 1.2, 1),
            "finish": "stop",
        })
    performance_history = [
        {"ts": r["time"], "decode_tok_s": r["decode_tok_s"], "prefill_tok_s": r["prefill_tok_s"]}
        for r in reversed(recent_requests)
    ]
    is_glimmer = mock_state.active_mode == "glimmer"
    is_nemochonk = mock_state.active_mode == "nemochonk"
    return {
        "reachable": True,
        "loaded": bool(mock_state.strata_loaded),
        "model_id": (
            "nemochonk-nano-95b-uncensored (mock)"
            if is_nemochonk
            else "muse-glimmer-1.5-30b (mock)"
            if is_glimmer
            else "qwen4-35b-a3b-ud-q4_k_m (mock)"
        ),
        "max_context": 262144,
        "images_supported": True,
        "vision_device": "gpu" if is_glimmer else "cpu",
        "engine_version": "0.1.96" if is_nemochonk else "0.1.94",
        "kv_type": "bf16" if is_nemochonk else "q8_0" if is_glimmer else "int8",
        "mtp_spec": 0 if is_nemochonk else 8 if is_glimmer else 3,
        "prefill_cap": 8192,
        "live_state": "generating" if busy else "idle",
        "live_phase": "decode" if busy else None,
        "live_tok_s": round(31 + 6 * math.sin(t / 3.0), 1) if busy else None,
        "last_request": {
            "time": time.time() - 45,
            "prompt_tokens": 1024,
            "reused_tokens": 768,
            "output_tokens": 512,
            "prefill_tok_s": 2410.5,
            "decode_tok_s": 33.2,
            "hit_rate_pct": 75.0,
            "ttft_s": 0.42,
            "duration_s": 15.8,
            "finish": "stop",
        },
        "engine": (
            {
                "arch": "nemochonk",
                "vram_free_mib": 400,
                "drafting": "off",
                "kv": "bf16",
            }
            if is_nemochonk
            else {
                "vram_free_mib": 3040,
                "drafting": "dflash2",
                "spec": 8,
                "kv": "q8_0",
            }
            if is_glimmer
            else {
                "expert_slots": 8351,
                "experts": 10240,
                "expert_cache_mib": 15629,
                "vram_free_mib": 667,
                "conversation_cache_mib": 11008,
                "conversation_cache_slots": 4,
                "pcie_frac": "0.25",
                "drafting": "mtp",
                "spec": 12,
                "arena_mib": 19216,
                "kv": "int8",
            }
        ),
        "live": {
            "state": live_state,
            "queued": 0,
            "phase": "decode" if busy else None,
            "prompt_read": 512 if busy else None,
            "prompt_total": 1024 if busy else None,
            "generated": generated if busy else None,
            "max_tokens": max_tokens if busy else None,
            "tok_s": round(31 + 6 * math.sin(t / 3.0), 1) if busy else None,
            "tok_s_mean": 30.2 if busy else None,
            "elapsed_s": round(t % 40, 1) if busy else None,
            "reused": 768 if busy else None,
        },
        "recent_requests": recent_requests,
        "performance_history": performance_history,
    }


def _mock_comfy() -> dict[str, Any]:
    running = mock_state.active_mode == "comfyui"
    t = time.time() - _mock_t0
    cycle = 45.0
    value = int((t % cycle) / cycle * 30) if running else 0
    pct = round(value / 30 * 100, 1) if running else 0.0
    ws_state = {
        "connected": running,
        "last_event_at": round(time.time(), 2) if running else 0.0,
        "client_id": "ai-console-mock",
        "executing": {"prompt_id": "mock-comfy-job-0001" if running else None, "node": "12" if running else None, "display_node": "12" if running else None},
        "progress": {"prompt_id": "mock-comfy-job-0001" if running else None, "node": "12" if running else None, "value": value if running else None, "max": 30 if running else None, "pct": pct if running else None, "state": "running" if running else None},
        "progress_nodes": {"12": {"node_id": "12", "value": value, "max": 30, "state": "running"}} if running else {},
        "execution_error": None,
        "last_executed": None,
        "queue_remaining": 2 if running else 0,
        "last_prompt_id": "mock-comfy-job-0001" if running else None,
        "error": "",
    }
    return {
        "reachable": running,
        "version": "0.50.0 (mock)",
        "pytorch_version": "2.9.0+cu128 (mock)",
        "queue_running": 1 if running else 0,
        "queue_pending": 1 if running else 0,
        "recent_images": ["mock_bench_00001_.png", "mock_video_00002_.mp4"] if running else [],
        "ws": ws_state,
        "current_job": {"id": "mock-comfy-job-0001", "status": "in_progress", "progress": pct} if running else None,
    }


def _read_strata_vision_device(arch: str | None = None, model_id: str | None = None) -> str:
    """Read active vision mode (`gpu` or `cpu`) from the matching Strata run config."""
    a_low = str(arch or "").lower()
    m_low = str(model_id or "").lower()
    is_nemochonk = "nemochonk" in a_low or "nemochonk" in m_low
    is_glimmer = "glimmer" in a_low or "glimmer" in m_low or "muse" in a_low
    cfg_path = (
        config.STRATA_NEMOCHONK_CONFIG_PATH
        if is_nemochonk
        else config.STRATA_GLIMMER_CONFIG_PATH
        if is_glimmer
        else config.STRATA_CONFIG_PATH
    )
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        return "cpu"
    args = [str(a) for a in (cfg.get("args") or [])]
    for i, tok in enumerate(args[:-1]):
        if tok == "--vision-mode" and args[i + 1].lower() in ("cpu", "gpu"):
            return args[i + 1].lower()
    for key in ("nemochonk_vision_device", "glimmer_vision_device", "vision_device"):
        val = str(cfg.get(key) or "").strip().lower()
        if val in ("cpu", "gpu"):
            return val
    vision = cfg.get("vision")
    if isinstance(vision, dict):
        val = str(vision.get("device") or vision.get("mode") or "").strip().lower()
        if val in ("cpu", "gpu"):
            return val
    return "cpu"


def _strata_performance_history(metrics: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert Strata's native one-second history arrays into chart samples."""
    history = metrics.get("history") or {}
    if not isinstance(history, dict):
        return []
    decode = history.get("tok_s") or []
    prefill = history.get("prefill_tok_s_mean") or []
    if not isinstance(decode, list) or not isinstance(prefill, list):
        return []
    count = max(len(decode), len(prefill))
    if not count:
        return []
    try:
        now = float(metrics.get("time") or time.time())
    except (TypeError, ValueError):
        now = time.time()

    def value(values: list[Any], index: int) -> float | None:
        if index >= len(values):
            return None
        raw = values[index]
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
            return None
        return round(float(raw), 3)

    return [
        {
            "ts": round(now - (count - 1 - i), 1),
            "decode_tok_s": value(decode, i),
            "prefill_tok_s": value(prefill, i),
        }
        for i in range(count)
    ]


async def _probe_strata() -> dict[str, Any]:
    if config.MOCK:
        if mock_state.active_mode not in ("qwen4", "glimmer", "nemochonk"):
            return {"reachable": False}
        return _mock_strata()
    client = get_client()
    try:
        health_r, metrics_r = await asyncio.gather(
            client.get(f"{STRATA_URL}/health"),
            client.get(f"{STRATA_URL}/metrics"),
            return_exceptions=True,
        )
        health = health_r.json() if isinstance(health_r, httpx.Response) and health_r.status_code == 200 else None
        metrics = metrics_r.json() if isinstance(metrics_r, httpx.Response) and metrics_r.status_code == 200 else None
        if not health:
            return {"reachable": False}

        eng = (metrics or {}).get("engine", {}) or {}
        live = (metrics or {}).get("live", {}) or {}
        reqs = (metrics or {}).get("requests", []) or []
        last_req = reqs[0] if reqs else None

        last_summary = None
        if last_req:
            prompt_tok = last_req.get("prompt_tokens") or 0
            prompt_ms = last_req.get("prompt_ms") or 0.0
            prefill_tps = round(prompt_tok / (prompt_ms / 1000.0), 1) if prompt_ms > 0 and prompt_tok > 0 else None
            last_summary = {
                "time": last_req.get("time"),
                "prompt_tokens": prompt_tok,
                "reused_tokens": last_req.get("reused") or 0,
                "output_tokens": last_req.get("output_tokens") or 0,
                "prefill_tok_s": prefill_tps,
                "decode_tok_s": last_req.get("decode_tok_s"),
                "hit_rate_pct": round((last_req.get("hit_rate") or 0.0) * 100, 1),
                "ttft_s": round(last_req.get("first_engine_token_s") or 0.0, 2),
                "duration_s": last_req.get("duration_s"),
                "finish": last_req.get("finish"),
                "mtp_accept_pct": (
                    round((last_req.get("drafts_accepted") or 0) / last_req.get("drafts_offered") * 100, 1)
                    if last_req.get("drafts_offered") else None
                ),
                "pcie_share_pct": (
                    round((last_req.get("pcie_share") or 0.0) * 100, 1)
                    if last_req.get("pcie_share") is not None else None
                ),
            }

        recent_requests: list[dict[str, Any]] = []
        for r in reqs[:15]:
            if not isinstance(r, dict):
                continue
            prompt_tok = r.get("prompt_tokens") or 0
            prompt_ms = r.get("prompt_ms") or 0.0
            prefill_tps = round(prompt_tok / (prompt_ms / 1000.0), 1) if prompt_ms > 0 and prompt_tok > 0 else None
            offered = r.get("drafts_offered") or 0
            accepted = r.get("drafts_accepted") or 0
            recent_requests.append({
                "id": r.get("id"),
                "time": r.get("time"),
                "prompt_tokens": prompt_tok,
                "reused_tokens": r.get("reused") or 0,
                "output_tokens": r.get("output_tokens") or 0,
                "prefill_tok_s": prefill_tps,
                "decode_tok_s": r.get("decode_tok_s"),
                "ttft_s": round(r.get("first_engine_token_s") or 0.0, 2) if r.get("first_engine_token_s") is not None else None,
                "hit_rate_pct": round((r.get("hit_rate") or 0.0) * 100, 1) if r.get("hit_rate") is not None else None,
                "mtp_accept_pct": round(accepted / offered * 100, 1) if offered else None,
                "drafts_accepted": accepted,
                "drafts_offered": offered,
                "pcie_share_pct": round((r.get("pcie_share") or 0.0) * 100, 1) if r.get("pcie_share") is not None else None,
                "duration_s": r.get("duration_s"),
                "finish": r.get("finish"),
            })

        kv_display = eng.get("kv")
        if not kv_display and eng.get("kv_global"):
            kv_display = f"{eng.get('kv_global')} (swa:{eng.get('kv_swa')})" if eng.get("kv_swa") else eng.get("kv_global")
        if not kv_display and str(eng.get("arch") or "").lower() == "nemochonk":
            kv_display = "bf16 (elastic)"

        engine_detail = {
            "arch": eng.get("arch"),
            "expert_slots": eng.get("expert_slots"),
            "experts": eng.get("experts"),
            "expert_cache_mib": eng.get("expert_cache_mib"),
            "vram_free_mib": eng.get("vram_free_mib"),
            "conversation_cache_mib": eng.get("conversation_cache_mib"),
            "conversation_cache_slots": eng.get("conversation_cache_slots"),
            "pcie_frac": eng.get("pcie_frac"),
            "drafting": eng.get("drafting"),
            "spec": eng.get("spec"),
            "arena_mib": eng.get("arena_mib"),
            "kv": kv_display,
            "kv_global": eng.get("kv_global"),
            "kv_swa": eng.get("kv_swa"),
        }
        live_detail = {
            "state": live.get("state") or "idle",
            "queued": live.get("queued") or 0,
            "phase": live.get("phase"),
            "prompt_read": live.get("prompt_read"),
            "prompt_total": live.get("prompt_total"),
            "generated": live.get("generated"),
            "max_tokens": live.get("max_tokens"),
            "tok_s": live.get("tok_s"),
            "tok_s_mean": live.get("tok_s_mean"),
            "elapsed_s": live.get("elapsed_s"),
            "reused": live.get("reused"),
        }

        return {
            "reachable": True,
            "loaded": bool(health.get("loaded")),
            "model_id": health.get("model"),
            "max_context": health.get("max_context"),
            "images_supported": bool(health.get("images")),
            "vision_device": _read_strata_vision_device(eng.get("arch"), health.get("model")),
            "engine_version": eng.get("version") or "0.1.94",
            "kv_type": kv_display or "int8",
            "mtp_spec": eng.get("mtp_max"),
            "prefill_cap": eng.get("prefill_cap"),
            "live_state": live.get("state") or "idle",
            "live_phase": live.get("phase"),
            "live_tok_s": live.get("tok_s"),
            "last_request": last_summary,
            "engine": engine_detail,
            "live": live_detail,
            "recent_requests": recent_requests,
            "performance_history": _strata_performance_history(metrics or {}),
        }
    except Exception:
        return {"reachable": False}


async def _probe_comfyui() -> dict[str, Any]:
    if config.MOCK:
        return _mock_comfy()
    client = get_client()
    try:
        stats_r, queue_r, hist_r = await asyncio.gather(
            client.get(f"{COMFY_URL}/api/system_stats"),
            client.get(f"{COMFY_URL}/api/queue"),
            client.get(f"{COMFY_URL}/api/history?max_items=5"),
            return_exceptions=True,
        )
        if not (isinstance(stats_r, httpx.Response) and stats_r.status_code == 200):
            return {"reachable": False, "ws": comfy_ws.get_state()}

        stats = stats_r.json()
        queue = queue_r.json() if isinstance(queue_r, httpx.Response) and queue_r.status_code == 200 else {}
        hist = hist_r.json() if isinstance(hist_r, httpx.Response) and hist_r.status_code == 200 else {}

        running = len(queue.get("queue_running", []))
        pending = len(queue.get("queue_pending", []))
        recent_images: list[str] = []
        if isinstance(hist, dict):
            for _pid, item in list(hist.items())[:5]:
                outs = item.get("outputs", {})
                for node_out in outs.values():
                    for img in node_out.get("images", []):
                        if img.get("filename"):
                            recent_images.append(img["filename"])

        sys_info = stats.get("system", {})
        return {
            "reachable": True,
            "version": sys_info.get("comfyui_version"),
            "pytorch_version": sys_info.get("pytorch_version"),
            "queue_running": running,
            "queue_pending": pending,
            "recent_images": recent_images[:5],
            "ws": comfy_ws.get_state(),
        }
    except Exception:
        return {"reachable": False, "ws": comfy_ws.get_state()}


async def collect_overview(record_history: bool = False) -> dict[str, Any]:
    global _latest_sample, _last_agg_ts
    sys_info, gpu_info, gpu_procs, services, strata, comfy = await asyncio.gather(
        asyncio.to_thread(_collect_system_sync, record_history),
        asyncio.to_thread(_collect_gpu_sync),
        asyncio.to_thread(_collect_gpu_procs_sync, record_history),
        asyncio.to_thread(_collect_services_sync),
        _probe_strata(),
        _probe_comfyui(),
    )
    if gpu_info.get("available"):
        gpu_info["processes"] = gpu_procs

    active_targets = [
        name
        for name, key in (
            ("qwen4", "strata_qwen4"),
            ("glimmer", "strata_glimmer"),
            ("nemochonk", "strata_nemochonk"),
            ("comfyui", "comfyui"),
        )
        if services.get(key) == "active"
    ]
    if len(active_targets) > 1:
        active_mode = "conflict"
    elif len(active_targets) == 1:
        active_mode = active_targets[0]
    else:
        active_mode = "stopped"

    fan_raw = gpu_info.get("fan_pct")
    gpu_fan = int(fan_raw) if fan_raw is not None and int(fan_raw) >= 0 else None
    swap_info = sys_info.get("swap") or {}
    net_info = sys_info.get("network") or {}
    load_avg = sys_info.get("load_avg") or [0.0]

    sample = {
        "ts": round(time.time(), 1),
        "active_mode": active_mode,
        "cpu_pct": sys_info["cpu_pct"],
        "cpu_iowait_pct": sys_info.get("cpu_iowait_pct", 0.0),
        "load1": load_avg[0],
        "cpu_temp_c": sys_info.get("cpu_temp_c") or 0.0,
        "ram_pct": sys_info["ram"]["pct"],
        "ram_used_gib": round(sys_info["ram"]["used_bytes"] / (1024**3), 2),
        "swap_used_gib": round((swap_info.get("used_bytes") or 0) / (1024**3), 3),
        "swap_pct": swap_info.get("pct", 0.0),
        "gpu_temp_c": gpu_info.get("temp_c", 0.0),
        "gpu_power_w": gpu_info.get("power_w", 0.0),
        "gpu_util_pct": gpu_info.get("util_pct", 0),
        "gpu_mem_util_pct": gpu_info.get("mem_util_pct", 0),
        "vram_used_mib": gpu_info.get("vram_used_mib", 0),
        "vram_pct": gpu_info.get("vram_pct", 0.0),
        "gpu_vram_free_mib": gpu_info.get("vram_free_mib"),
        "gpu_clock_sm_mhz": gpu_info.get("clock_sm_mhz", 0),
        "gpu_fan_pct": gpu_fan,
        "gpu_throttle_pct": 100.0 if gpu_info.get("throttle_active") else 0.0,
        "disk_temp_c": sys_info["disk"].get("temp_c") or 0.0,
        "disk_read_mb_s": sys_info["disk"].get("read_mb_s", 0.0),
        "disk_write_mb_s": sys_info["disk"].get("write_mb_s", 0.0),
        "disk_busy_pct": sys_info["disk"].get("busy_pct", 0.0),
        "disk_read_iops": sys_info["disk"].get("read_iops", 0.0),
        "disk_write_iops": sys_info["disk"].get("write_iops", 0.0),
        "net_rx_mb_s": net_info.get("rx_mb_s", 0.0),
        "net_tx_mb_s": net_info.get("tx_mb_s", 0.0),
    }
    if record_history:
        _history.append(sample)
        _latest_sample = sample
        # 15s aggregation -> SQLite
        _agg_bucket.append(sample)
        now = time.time()
        if _last_agg_ts == 0.0:
            _last_agg_ts = now
        elif now - _last_agg_ts >= 15.0:
            bucket = list(_agg_bucket)
            _agg_bucket.clear()
            _last_agg_ts = now
            try:
                agg = storage.aggregate_samples(bucket)
                await asyncio.to_thread(storage.insert_aggregate, agg, now)
            except Exception:
                pass
    else:
        _latest_sample = sample

    strata_parsed = urlparse(config.STRATA_URL)
    comfy_parsed = urlparse(config.COMFY_URL)
    return {
        "timestamp": sample["ts"],
        "active_mode": active_mode,
        "sample": sample,
        "system": sys_info,
        "gpu": gpu_info,
        "services": services,
        "strata": strata,
        "comfyui": comfy,
        "history": list(_history),
        "endpoints": {
            "strata_port": strata_parsed.port or (443 if strata_parsed.scheme == "https" else 8080),
            "comfy_port": comfy_parsed.port or (443 if comfy_parsed.scheme == "https" else 8188),
            "strata_public_url": config.STRATA_PUBLIC_URL,
            "comfy_public_url": config.COMFY_PUBLIC_URL,
        },
        "thresholds": {
            "vram_free_warn_mib": config.VRAM_FREE_WARN_MIB,
            "gpu_temp_warn_c": config.GPU_TEMP_WARN_C,
            "disk_free_warn_gib": config.DISK_FREE_WARN_GIB,
            "swap_used_warn_mib": config.SWAP_USED_WARN_MIB,
        },
    }


def collect_logs_sync(unit: str, lines: int = 150, query: str = "") -> dict[str, Any]:
    lines = max(20, min(lines, 500))

    if config.MOCK:
        t = time.time()
        fake = {
            "strata-qwen4": [
                "Dec 28 09:00:01 ai-host systemd[1]: Started Strata LLM server.",
                "Dec 28 09:00:19 ai-host strata[4213]: engine ready, vram reserve 512 MiB",
                "Dec 28 09:12:44 ai-host strata[4213]: request done prompt=1024 out=512 decode=33.2tok/s",
                "Dec 28 09:13:02 ai-host strata[4213]: idle, experts cached 18.1 GiB",
            ],
            "strata-glimmer": [
                "Dec 28 15:20:01 ai-host systemd[1]: Started Strata Glimmer 1.5 30B server.",
                "Dec 28 15:20:15 ai-host strata-glimmer[5120]: ready: ctx=262144 kv=q8_0 dflash=on draft_k=8 vision=gpu",
            ],
            "strata-nemochonk": [
                "Dec 29 09:30:01 ai-host systemd[1]: Started Strata NemoChonk 95B server.",
                "Dec 29 09:30:22 ai-host strata-nemochonk[6120]: ready: ctx=262144 tier=hybrid vision=cpu",
            ],
            "strata-engine": [
                "[engine] prefill 1024 tokens in 425ms (2410 tok/s)",
                "[engine] MTP speculative: 3 offered / 2 accepted",
                "[engine] decode 33.2 tok/s mean, kv int8 resident",
            ],
            "comfyui": [
                "Got prompt 6f2c... in 0.42s",
                "Prompt executed in 7.31 seconds",
                "Loaded checkpoint qwen_image_2.1_turbo_int8.safetensors",
            ],
            "kernel": [
                "[0.000000] Linux version 6.11.0-25-generic",
                "[12.384] nvidia 0000:01:00.0: Direct firmware load failed",
                "[88.201] turing_unlock: FP16 unlock enabled",
            ],
            "ai-console": [
                "INFO:     Started server process [12345]",
                "WARNING:  slow SSE client detected",
                "ERROR:    example error line for highlight test",
                "INFO:     Application startup complete.",
            ],
        }.get(unit, ["(mock log)"])
        rows = fake
        if query:
            q_low = query.lower()
            rows = [ln for ln in rows if q_low in ln.lower()]
        return {"unit": unit, "lines": rows}

    if unit == "strata-qwen4":
        cmd = ["journalctl", "-u", config.STRATA_UNIT, "-n", str(lines), "--no-pager"]
    elif unit == "strata-glimmer":
        cmd = ["journalctl", "-u", config.STRATA_GLIMMER_UNIT, "-n", str(lines), "--no-pager"]
    elif unit == "strata-nemochonk":
        cmd = ["journalctl", "-u", config.STRATA_NEMOCHONK_UNIT, "-n", str(lines), "--no-pager"]
    elif unit == "strata-engine":
        rc_n, st_n = _run_sync(["systemctl", "is-active", config.STRATA_NEMOCHONK_UNIT])
        rc_g, st_g = _run_sync(["systemctl", "is-active", config.STRATA_GLIMMER_UNIT])
        nemo_active = (st_n or ("active" if rc_n == 0 else "inactive")) == "active"
        glimmer_active = (st_g or ("active" if rc_g == 0 else "inactive")) == "active"
        candidates = (
            [config.STRATA_NEMOCHONK_LOG_PATH, config.STRATA_LOG_PATH, config.STRATA_GLIMMER_LOG_PATH]
            if nemo_active
            else [config.STRATA_GLIMMER_LOG_PATH, config.STRATA_LOG_PATH, config.STRATA_NEMOCHONK_LOG_PATH]
            if glimmer_active
            else [config.STRATA_LOG_PATH, config.STRATA_GLIMMER_LOG_PATH, config.STRATA_NEMOCHONK_LOG_PATH]
        )
        log_path = next((p for p in candidates if p.is_file()), None)
        if log_path is not None:
            raw = log_path.read_text(errors="replace").splitlines()[-lines:]
            if query:
                q_low = query.lower()
                raw = [ln for ln in raw if q_low in ln.lower()]
            return {"unit": unit, "lines": raw}
        return {"unit": unit, "lines": []}
    elif unit == "comfyui":
        cmd = ["journalctl", "-u", config.COMFY_UNIT, "-n", str(lines), "--no-pager"]
    elif unit == "ai-console":
        cmd = ["journalctl", "-u", config.CONSOLE_UNIT, "-n", str(lines), "--no-pager"]
    elif unit == "kernel":
        cmd = ["journalctl", "-k", "-b", "-n", str(lines), "--no-pager"]
    else:
        raise ValueError("Unsupported log unit")

    rc, out = _run_sync(cmd, timeout=5.0)
    rows = out.splitlines() if rc == 0 and out else []
    if query:
        q_low = query.lower()
        rows = [ln for ln in rows if q_low in ln.lower()]
    return {"unit": unit, "lines": rows}


# ---------------------------------------------------------------------------
# Inventory
# ---------------------------------------------------------------------------

#: Files that are download/state markers rather than model assets.
_INVENTORY_MARKER_SUFFIXES = (".done", ".prepared.json")


def _is_marker_file(path: Path) -> bool:
    name = path.name
    if name.startswith("."):
        return True
    if name.endswith(_INVENTORY_MARKER_SUFFIXES):
        return True
    return False


def _dir_size_bytes(directory: Path, names: tuple[str, ...] | None = None) -> int:
    total = 0
    try:
        for p in directory.iterdir():
            if names is not None and p.name not in names:
                continue
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _load_strata_referenced_paths() -> set[str]:
    """Parse configured Strata JSON files (Qwen4 + Glimmer + NemoChonk) and collect referenced paths."""
    refs: set[str] = set()

    def _collect(value: Any) -> None:
        if isinstance(value, str):
            if value.startswith("/"):
                refs.add(value)
        elif isinstance(value, dict):
            for v in value.values():
                _collect(v)
        elif isinstance(value, list):
            for v in value:
                _collect(v)

    for cfg_path in (config.STRATA_CONFIG_PATH, config.STRATA_GLIMMER_CONFIG_PATH, config.STRATA_NEMOCHONK_CONFIG_PATH):
        try:
            cfg = json.loads(cfg_path.read_text())
        except Exception:
            continue
        _collect(cfg.get("args", []))
        _collect(cfg.get("args_written", []))
        _collect(cfg.get("tokenizer"))
        _collect(cfg.get("log"))
        _collect(cfg.get("cwd"))
        vision = cfg.get("vision")
        if isinstance(vision, dict):
            for key in ("exe", "mmproj", "model"):
                _collect(vision.get(key))
        for key in ("qwen4_mtp", "glimmer_draft", "glimmer_mmproj", "nemochonk_vision", "nemochonk_dmtp5"):
            _collect(cfg.get(key))
    return refs


def _file_entry(path: Path, role: str, notes: str = "") -> dict[str, Any] | None:
    if not path.is_file():
        return None
    st = path.stat()
    return {
        "name": path.name,
        "path": str(path),
        "role": role,
        "size_bytes": st.st_size,
        "notes": notes,
    }


def _mock_inventory() -> dict[str, Any]:
    base = HOME
    qwen_files = [
        {"name": "model-trunk-UD-Q4_K_M.gguf", "path": str(base / "Strata-data/models/llm/model-trunk-UD-Q4_K_M.gguf"), "role": "主权重 (UD-Q4_K_M)", "size_bytes": int(17.9 * 1024**3), "notes": "4-bit 动态量化主干 · 当前已挂载"},
        {"name": "model-ple-Q8_0.gguf", "path": str(base / "x"), "role": "PLE 词嵌入表 (Q8_0)", "size_bytes": int(1.1 * 1024**3), "notes": "高精度复用 · 当前已挂载"},
        {"name": "mtp-rt/", "path": str(base / "mtp-rt"), "role": "MTP 投机解码头", "size_bytes": int(0.9 * 1024**3), "notes": "spec=3 · experts.bin + dense.bin · 当前已挂载"},
        {"name": "mmproj-BF16.gguf", "path": str(base / "y"), "role": "视觉编码器 (CPU)", "size_bytes": int(1.3 * 1024**3), "notes": "支持图文理解 · 当前已挂载"},
        {"name": "expert-profile-40x256.bin", "path": str(base / "z"), "role": "MoE 专家热度分布", "size_bytes": 40960, "notes": "40层×256专家 · 当前已挂载"},
    ]
    comfy_files = [
        {"name": "qwen_image_2.1_turbo_int8.safetensors", "path": "/x", "role": "扩散主模型", "size_bytes": int(7.4 * 1024**3), "notes": "图像生成主力 (INT8)"},
        {"name": "minimax_h3_fl2v_int8.safetensors", "path": "/x", "role": "扩散主模型", "size_bytes": int(12.1 * 1024**3), "notes": "视频主干 (INT8)"},
        {"name": "qwen3vl_8b.Q8_0.gguf", "path": "/x", "role": "文本编码器", "size_bytes": int(8.6 * 1024**3), "notes": "多模态文本编码器"},
        {"name": "qwen_image_2.1_vae_fp32.safetensors", "path": "/x", "role": "VAE 解码器", "size_bytes": int(0.3 * 1024**3), "notes": "图像 VAE (--fp32-vae)"},
    ]
    return {
        "qwen4_files": qwen_files,
        "comfyui_files": comfy_files,
        "workflows": ["qwen-image-2.1-turbo.json", "minimax-h3-fl2v.json", "minimax-h3-i2v.json", "qwen2.1-edit.json"],
        "recent_outputs": [
            {"name": "bench_turbo_00001_.png", "size_bytes": int(2.1 * 1024**2), "mtime": int(time.time()) - 3600},
            {"name": "video/h3_test_00002_.mp4", "size_bytes": int(18 * 1024**2), "mtime": int(time.time()) - 7200},
        ],
        "strata_engine": {"dir": str(base / "engine"), "present": True, "version": "0.1.94", "cuda": "13.0", "archs": "75+"},
        "area_totals": {"diffusion_models": int(26 * 1024**3), "text_encoders": int(12 * 1024**3), "loras": int(1.2 * 1024**3), "vae": int(0.9 * 1024**3)},
        "disk": _collect_disk_usage_sync(),
    }


def _collect_disk_usage_sync() -> dict[str, Any]:
    """Lightweight disk-usage-only collector (no cpu_percent / IO sampling)."""
    if config.MOCK:
        return {
            "mount": config.DISK_MOUNT,
            "device": config.DISK_DEVICE or "nvme0n1",
            "total_bytes": int(931.5 * 1024**3),
            "used_bytes": int(412 * 1024**3),
            "free_bytes": int(519.5 * 1024**3),
            "pct": 44.2,
        }
    try:
        disk = psutil.disk_usage(config.DISK_MOUNT)
    except Exception:
        disk = psutil.disk_usage("/")
    disk_counters = psutil.disk_io_counters(perdisk=True) or {}
    disk_dev, _ = _pick_disk_counter(disk_counters)
    return {
        "mount": config.DISK_MOUNT,
        "device": disk_dev,
        "total_bytes": disk.total,
        "used_bytes": disk.used,
        "free_bytes": disk.free,
        "pct": round(disk.used / disk.total * 100, 1) if disk.total else 0.0,
    }


def _resolve_strata_model_dirs(referenced: set[str]) -> list[Path]:
    if config.STRATA_MODEL_DIR and config.STRATA_MODEL_DIR.is_dir():
        return [config.STRATA_MODEL_DIR]
    dirs: list[Path] = []
    seen: set[Path] = set()

    def _add(path: Path) -> None:
        try:
            key = path.resolve()
        except OSError:
            key = path
        if path.is_dir() and key not in seen:
            seen.add(key)
            dirs.append(path)

    for ref in sorted(referenced):
        p = Path(ref)
        if p.suffix.lower() in (".gguf", ".safetensors", ".bin") and p.parent.is_dir():
            _add(p.parent)
    models_root = HOME / "Strata-data/models"
    if models_root.is_dir():
        for sub in sorted(d for d in models_root.iterdir() if d.is_dir()):
            _add(sub)
    return dirs


def _resolve_strata_engine_dir() -> Path | None:
    if config.STRATA_ENGINE_DIR:
        return config.STRATA_ENGINE_DIR
    comp_root = HOME / ".local/share/strata/components"
    if comp_root.is_dir():
        builds = sorted(comp_root.rglob("BUILD.json"), reverse=True)
        if builds:
            return builds[0].parent
    return None


def collect_inventory_sync() -> dict[str, Any]:
    if config.MOCK:
        return _mock_inventory()

    referenced = _load_strata_referenced_paths()

    def _mounted_note(base_note: str, path: Path) -> str:
        mounted = str(path) in referenced
        if mounted:
            return f"{base_note} · 当前已挂载" if base_note else "当前已挂载"
        return f"{base_note} · 未在当前配置引用（可评估清理）" if base_note else "未在当前配置引用（可评估清理）"

    qwen_files: list[dict[str, Any]] = []
    model_dirs = _resolve_strata_model_dirs(referenced)

    glimmer_vis_label = _read_strata_vision_device("muse-glimmer", "glimmer").upper()
    nemo_vis_label = _read_strata_vision_device("nemochonk", "nemochonk").upper()

    def _strata_file_meta(dir_name: str, fname: str) -> tuple[str, str]:
        low = fname.lower()
        dlow = dir_name.lower()
        is_nemo = "nemochonk" in dlow or "nemochonk" in low
        is_glimmer = "glimmer" in dlow or "glimmer" in low
        tag = "[NemoChonk] " if is_nemo else "[Glimmer] " if is_glimmer else "[Qwen4] " if ("qwen" in dlow or "qwen" in low) else ""
        if "dflash" in low:
            return f"{tag}DFlash-2 投机草稿模型", "投机加速"
        if "mmproj" in low or ("vision" in low and low.endswith(".strata")):
            vis_dev = nemo_vis_label if is_nemo else glimmer_vis_label if is_glimmer else "CPU"
            return f"{tag}视觉编码器 ({vis_dev})", "支持图文理解"
        if "expert-profile" in low:
            return f"{tag}MoE 专家热度分布", ""
        if "ple" in low or "00002-of-00002" in low:
            return f"{tag}PLE / 辅助分片权重", "高精度复用"
        if "00001-of-00002" in low:
            return f"{tag}主权重分片 1/2", ""
        if "trunk" in low or low.endswith(".gguf"):
            return f"{tag}Strata 主模型权重", "量化主干"
        return f"{tag}模型附件", ""

    for qwen_dir in model_dirs:
        for p in sorted(qwen_dir.iterdir()):
            if _is_marker_file(p):
                continue
            if p.is_dir():
                if p.name == "mtp-rt":
                    total = _dir_size_bytes(p, ("experts.bin", "dense.bin"))
                    qwen_files.append({
                        "name": f"{p.name}/",
                        "path": str(p),
                        "role": "[Qwen4] MTP 投机解码头",
                        "size_bytes": total,
                        "notes": _mounted_note("experts.bin + dense.bin", p),
                    })
                continue
            if not p.is_file():
                continue
            role, note = _strata_file_meta(qwen_dir.name, p.name)
            entry = _file_entry(p, role, _mounted_note(note, p))
            if entry:
                qwen_files.append(entry)

    comfy_files: list[dict[str, Any]] = []
    area_totals: dict[str, int] = {}
    comfy_models = config.COMFY_BASE_DIR / "models"
    scan_dirs = [
        ("diffusion_models", "扩散主模型"),
        ("text_encoders", "文本编码器"),
        ("loras", "加速 LoRA / 适配器"),
        ("vae", "VAE 解码器"),
        ("checkpoints", "整合 checkpoints"),
        ("unet", "UNet 主干"),
        ("clip", "CLIP 文本/视觉编码器"),
        ("controlnet", "ControlNet 控制器"),
        ("upscale_models", "放大模型"),
    ]

    def _comfy_note(fname: str) -> str:
        low = fname.lower()
        if "turbo" in low and "int8" in low:
            return "Turbo INT8"
        if "turbo" in low and ("bf16" in low or "fp16" in low):
            return "Turbo FP16/BF16"
        if "int8" in low:
            return "INT8 量化模型"
        if "vae" in low and "fp32" in low:
            return "VAE FP32"
        if "lora" in low or "2step" in low or "4step" in low:
            return "加速 LoRA"
        return ""

    for sub, role in scan_dirs:
        d = comfy_models / sub
        if not d.is_dir():
            continue
        area_total = 0
        for p in sorted(d.iterdir()):
            if not p.is_file() or _is_marker_file(p):
                continue
            ext = p.suffix.lower()
            try:
                size = p.stat().st_size
            except OSError:
                continue
            area_total += size
            if ext in (".safetensors", ".gguf", ".pth", ".pt", ".ckpt", ".bin"):
                entry = _file_entry(p, role, _comfy_note(p.name))
                if entry:
                    comfy_files.append(entry)
        if area_total > 0:
            area_totals[sub] = area_total

    workflows: list[str] = []
    wf_dir = config.COMFY_BASE_DIR / "user/default/workflows"
    if wf_dir.is_dir():
        workflows = sorted(p.name for p in wf_dir.glob("*.json"))

    outputs_dir = config.COMFY_BASE_DIR / "output"
    recent_outputs: list[dict[str, Any]] = []
    if outputs_dir.is_dir():
        imgs = sorted(
            [p for p in outputs_dir.rglob("*") if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".mp4", ".webm")],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:12]
        for p in imgs:
            recent_outputs.append({
                "name": p.name,
                "size_bytes": p.stat().st_size,
                "mtime": int(p.stat().st_mtime),
            })

    engine_dir = _resolve_strata_engine_dir()
    engine_build = {}
    if engine_dir and (engine_dir / "BUILD.json").is_file():
        try:
            engine_build = json.loads((engine_dir / "BUILD.json").read_text())
        except Exception:
            pass

    return {
        "qwen4_files": qwen_files,
        "comfyui_files": comfy_files,
        "workflows": workflows,
        "recent_outputs": recent_outputs,
        "strata_engine": {
            "dir": str(engine_dir) if engine_dir else "",
            "present": bool(engine_dir and engine_dir.is_dir()),
            **engine_build,
        },
        "area_totals": area_totals,
        "disk": _collect_disk_usage_sync(),
    }
