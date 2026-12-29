"""State machine, concurrency lock and SSE shutdown tests."""
from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import pytest


def test_concurrent_mode_switch_returns_409(client):
    def call():
        return client.post("/api/mode", json={"target": "stop"}).status_code

    with ThreadPoolExecutor(max_workers=2) as ex:
        futures = [ex.submit(call) for _ in range(2)]
        codes = sorted(f.result() for f in futures)
    assert codes == [200, 409]


def test_wait_http_fails_fast_on_unit_crash(monkeypatch):
    import controller

    monkeypatch.setattr(controller.config, "MOCK", False)

    async def failed_state(unit):
        return "failed"

    async def fake_tail(unit, lines=15):
        return "RuntimeError: CUDA out of memory while loading experts"

    monkeypatch.setattr(controller, "_systemctl_is_active", failed_state)
    monkeypatch.setattr(controller, "_journal_tail", fake_tail)

    ticks = iter([0.0, 1.0, 10.0, 11.0])

    def fake_monotonic():
        return next(ticks, 999.0)

    monkeypatch.setattr(controller.time, "monotonic", fake_monotonic)

    with pytest.raises(RuntimeError) as excinfo:
        asyncio.run(
            controller._wait_http(
                "http://127.0.0.1:1/health",
                timeout_s=60.0,
                unit="strata-qwen4.service",
            )
        )
    msg = str(excinfo.value)
    assert "服务启动失败" in msg
    assert "CUDA out of memory" in msg


def test_mode_returns_500_when_startup_fails(client, monkeypatch):
    import controller

    async def boom(target, service=None):
        raise RuntimeError("服务启动失败: strata-qwen4.service 状态为 failed")

    monkeypatch.setattr(controller, "switch_mode", boom)
    resp = client.post("/api/mode", json={"target": "qwen4"})
    assert resp.status_code == 500
    body = resp.json()
    assert body["ok"] is False and "服务启动失败" in body["error"]


def test_switch_mode_three_way_peers(monkeypatch):
    import controller

    monkeypatch.setattr(controller.config, "MOCK", False)
    calls = []

    async def fake_sudo(action, unit):
        calls.append((action, unit))

    async def fake_wait_gpu(units, timeout_s=20.0, idle_mib=1024):
        calls.append(("wait_gpu", tuple(units)))
        return True

    async def fake_wait_http(url, timeout_s=120.0, unit=""):
        calls.append(("wait_http", url, unit))

    monkeypatch.setattr(controller, "_run_sudo_systemctl", fake_sudo)
    monkeypatch.setattr(controller, "_wait_gpu_released", fake_wait_gpu)
    monkeypatch.setattr(controller, "_wait_http", fake_wait_http)

    res = asyncio.run(controller.switch_mode("glimmer"))
    assert res["ok"] is True and res["mode"] == "glimmer"
    stopped = {c[1] for c in calls if c[0] == "stop"}
    assert stopped == {"strata-qwen4.service", "strata-nemochonk.service", "comfyui.service"}
    assert ("start", "strata-glimmer.service") in calls
    assert any(c[0] == "wait_http" and c[2] == "strata-glimmer.service" for c in calls)

    calls.clear()
    res = asyncio.run(controller.switch_mode("nemochonk"))
    assert res["ok"] is True and res["mode"] == "nemochonk"
    stopped = {c[1] for c in calls if c[0] == "stop"}
    assert stopped == {"strata-qwen4.service", "strata-glimmer.service", "comfyui.service"}
    assert ("start", "strata-nemochonk.service") in calls
    assert any(c[0] == "wait_http" and c[2] == "strata-nemochonk.service" for c in calls)


def test_stop_waits_for_gpu_release_and_reports_timeout(monkeypatch):
    import controller

    monkeypatch.setattr(controller.config, "MOCK", False)
    calls = []

    async def fake_sudo(action, unit):
        calls.append(("systemctl", action, unit))

    async def fake_wait(units, timeout_s=20.0, idle_mib=1024):
        calls.append(("wait_gpu", tuple(units)))
        return True

    monkeypatch.setattr(controller, "_run_sudo_systemctl", fake_sudo)
    monkeypatch.setattr(controller, "_wait_gpu_released", fake_wait)
    result = asyncio.run(controller.switch_mode("stop"))
    assert result["ok"] is True
    assert any(call[0] == "wait_gpu" for call in calls)

    async def fake_wait_timeout(units, timeout_s=20.0, idle_mib=1024):
        return False

    monkeypatch.setattr(controller, "_wait_gpu_released", fake_wait_timeout)
    with pytest.raises(TimeoutError, match="显存未完全释放"):
        asyncio.run(controller.switch_mode("stop"))


def test_switch_mode_does_not_start_target_when_gpu_is_not_released(monkeypatch):
    import controller

    monkeypatch.setattr(controller.config, "MOCK", False)
    calls = []

    async def fake_sudo(action, unit):
        calls.append((action, unit))

    async def fake_wait(_units, timeout_s=20.0, idle_mib=1024):
        return False

    monkeypatch.setattr(controller, "_run_sudo_systemctl", fake_sudo)
    monkeypatch.setattr(controller, "_wait_gpu_released", fake_wait)
    with pytest.raises(TimeoutError, match="未启动目标服务"):
        asyncio.run(controller.switch_mode("glimmer"))
    assert not any(action == "start" for action, _unit in calls)



def test_sse_generator_init_tick_and_shutdown():
    import app as app_module

    had_loop_objects = (
        app_module.shutdown_event,
        app_module._data_cond,
        app_module._sample_seq,
        app_module._latest_snapshot,
        app_module._latest_tick,
    )

    async def scenario():
        app_module.shutdown_event = asyncio.Event()
        app_module._data_cond = asyncio.Condition()
        app_module._sample_seq = 0
        app_module._latest_tick = None
        app_module._latest_snapshot = {
            "timestamp": 1.0,
            "sample": {"ts": 1.0, "cpu_pct": 5.0},
            "history": [{"ts": 1.0, "cpu_pct": 5.0}],
            "active_mode": "qwen4",
        }

        class FakeRequest:
            async def is_disconnected(self):
                return False

        gen = app_module.sse_event_stream(FakeRequest())
        first = await asyncio.wait_for(gen.__anext__(), timeout=2.0)
        assert first.startswith("data: ")
        init = json.loads(first[len("data: "):].strip())
        assert init["type"] == "init"
        assert "history" in init["overview"]

        # Simulate a new sampler tick and notify subscribers.
        app_module._sample_seq += 1
        async with app_module._data_cond:
            app_module._data_cond.notify_all()
        second = await asyncio.wait_for(gen.__anext__(), timeout=2.0)
        tick = json.loads(second[len("data: "):].strip())
        assert tick["type"] == "tick"
        assert "history" not in tick["overview"]
        assert tick["overview"].get("__partial") is True
        assert tick["sample"]["ts"] == 1.0

        # Trigger shutdown: the generator must terminate promptly.
        app_module.shutdown_event.set()
        async with app_module._data_cond:
            app_module._data_cond.notify_all()
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(gen.__anext__(), timeout=2.0)

    try:
        asyncio.run(scenario())
    finally:
        (
            app_module.shutdown_event,
            app_module._data_cond,
            app_module._sample_seq,
            app_module._latest_snapshot,
            app_module._latest_tick,
        ) = had_loop_objects


def test_build_tick_is_compact_and_deltas_heavy_sections():
    import copy

    import app as app_module

    snap = {
        "timestamp": 123.0,
        "active_mode": "qwen4",
        "sample": {"ts": 123.0, "cpu_pct": 10.0},
        "history": [{"ts": i, "cpu_pct": 10.0, "pad": "x" * 100} for i in range(90)],
        "system": {
            "hostname": "h", "os": "o", "kernel": "k", "cpu_model": "m",
            "cpu_cores": 6, "cpu_threads": 12, "turing_unlocked": False,
            "user": "u", "cpu_pct": 10.0, "ram": {"pct": 1.0},
            "disk": {"mount": "/", "device": "nvme0n1", "total_bytes": 1000, "pct": 1.0},
        },
        "gpu": {
            "available": True, "name": "RTX", "driver_version": "x", "temp_c": 40.0,
            "vram_total_mib": 22528, "vram_used_mib": 1000, "fan_pct": 30,
        },
        "services": {"strata_qwen4": "active", "comfyui": "inactive"},
        "strata": {
            "reachable": True,
            "engine": {"vram_free_mib": 640, "drafting": "mtp"},
            "live": {"state": "idle"},
            "recent_requests": [{"id": i, "prompt_tokens": 100} for i in range(15)],
        },
        "comfyui": {"reachable": False},
        "thresholds": {"vram_free_warn_mib": 512},
    }
    app_module._prev_tick_sig.clear()
    app_module._remember_tick_signatures(snap)
    tick1 = app_module._build_tick(snap)
    full_size = len(json.dumps(snap, ensure_ascii=False).encode())
    tick_size = len(json.dumps(tick1, ensure_ascii=False).encode())
    assert tick_size < full_size / 3
    assert tick1["overview"]["__partial"] is True
    assert "history" not in tick1["overview"] and "sample" not in tick1["overview"]
    assert "hostname" not in tick1["overview"]["system"]
    assert "recent_requests" not in tick1["overview"]["strata"]
    assert "engine" not in tick1["overview"]["strata"]

    snap2 = copy.deepcopy(snap)
    snap2["timestamp"] = 124.0
    snap2["strata"]["recent_requests"].append({"id": 99})
    tick2 = app_module._build_tick(snap2)
    assert "recent_requests" in tick2["overview"]["strata"]


def test_sudo_systemctl_uses_generous_timeout_for_heavy_unmap(monkeypatch):
    import controller

    monkeypatch.setattr(controller.config, "MOCK", False)
    seen_timeouts = []

    async def fake_run_cmd(cmd, timeout=8.0):
        seen_timeouts.append((cmd, timeout))
        return 0, "", ""

    monkeypatch.setattr(controller, "_run_cmd", fake_run_cmd)
    asyncio.run(controller._run_sudo_systemctl("stop", "strata-nemochonk.service"))
    assert len(seen_timeouts) == 1
    assert seen_timeouts[0][1] >= 60.0


def test_switch_mode_llm_readiness_timeouts(monkeypatch):
    import controller

    monkeypatch.setattr(controller.config, "MOCK", False)
    waits = {}

    async def fake_sudo(action, unit):
        return None

    async def fake_wait_gpu(units, timeout_s=20.0, idle_mib=1024):
        return True

    async def fake_wait_http(url, timeout_s=120.0, unit=""):
        waits[unit] = timeout_s

    monkeypatch.setattr(controller, "_run_sudo_systemctl", fake_sudo)
    monkeypatch.setattr(controller, "_wait_gpu_released", fake_wait_gpu)
    monkeypatch.setattr(controller, "_wait_http", fake_wait_http)

    for target in ("qwen4", "glimmer", "nemochonk"):
        asyncio.run(controller.switch_mode(target))

    assert waits["strata-qwen4.service"] >= 240.0
    assert waits["strata-glimmer.service"] >= 240.0
    assert waits["strata-nemochonk.service"] >= 240.0
