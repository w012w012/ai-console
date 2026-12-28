"""Parsing / telemetry tests."""
from __future__ import annotations

import asyncio

import httpx


def test_decode_throttle_reasons():
    from telemetry import _decode_throttle_reasons

    all_reasons, warn = _decode_throttle_reasons("0x0000000000000424")
    assert "sw_power_cap" in warn and "sw_thermal_slowdown" in warn
    assert "gpu_idle" not in warn
    assert "sw_power_cap" in all_reasons

    all_idle, warn_idle = _decode_throttle_reasons("0x1")
    assert all_idle == ["gpu_idle"] and warn_idle == []
    assert _decode_throttle_reasons("garbage") == ([], [])


def test_gpu_parse_mock_nvidia_smi(monkeypatch):
    import config
    import telemetry

    monkeypatch.setattr(config, "MOCK", False)
    monkeypatch.setattr(telemetry, "_GPU_FIELD_CACHE", None)
    line = (
        "0, NVIDIA GeForce RTX 2080 Ti, 65, 180.5, 250, 280, 55, 40, "
        "16000, 22528, 1800, 7001, 4, 16, 620.73.04, 45, P2, 6528, "
        "0x0000000000000004"
    )
    monkeypatch.setattr(telemetry, "_run_sync", lambda cmd, timeout=3.0: (0, line))

    data = telemetry._collect_gpu_sync()
    assert data["available"] is True
    assert data["name"] == "NVIDIA GeForce RTX 2080 Ti"
    assert data["temp_c"] == 65.0
    assert data["vram_used_mib"] == 16000
    assert data["vram_free_mib"] == 6528
    assert data["fan_pct"] == 45
    assert data["pstate"] == "P2"
    assert data["throttle_active"] is True
    assert "sw_power_cap" in data["throttle_reasons"]


def test_gpu_fallback_without_event_reason_field(monkeypatch):
    import config
    import telemetry

    monkeypatch.setattr(config, "MOCK", False)
    monkeypatch.setattr(telemetry, "_GPU_FIELD_CACHE", None)

    fallback_line = (
        "0, RTX 2080 Ti, 60, 150, 250, 280, 30, 20, "
        "15000, 22528, 1700, 6800, 4, 16, 620.73.04, 40, P0, 7528"
    )

    def fake_run(cmd, timeout=3.0):
        query = next((a for a in cmd if a.startswith("--query-gpu=")), "")
        if "clocks_event_reasons.active" in query:
            return 1, ""
        return 0, fallback_line

    monkeypatch.setattr(telemetry, "_run_sync", fake_run)
    data = telemetry._collect_gpu_sync()
    assert data["available"] is True
    assert telemetry._GPU_FIELD_CACHE is not None
    assert "clocks_event_reasons.active" not in telemetry._GPU_FIELD_CACHE
    assert data["vram_free_mib"] == 7528
    assert data["throttle_reasons"] == []


def test_probe_strata_parses_metrics(monkeypatch):
    import config
    import telemetry

    monkeypatch.setattr(config, "MOCK", False)
    health = {"loaded": True, "model": "qwen4-test", "max_context": 524288, "images": True}
    metrics = {
        "engine": {
            "version": "0.1.94", "kv": "int8", "mtp_max": 3, "prefill_cap": 8192,
            "expert_slots": 8351, "experts": 10240, "expert_cache_mib": 15629,
            "vram_free_mib": 667, "conversation_cache_mib": 11008,
            "conversation_cache_slots": 4, "pcie_frac": "0.25", "drafting": "mtp",
            "spec": 12, "arena_mib": 19216,
        },
        "live": {
            "state": "generating", "queued": 0, "phase": "decode",
            "prompt_read": 512, "prompt_total": 1024, "generated": 128,
            "max_tokens": 2048, "tok_s": 31.2, "tok_s_mean": 30.1,
            "elapsed_s": 4.2, "reused": 768,
        },
        "requests": [{
            "id": "r1", "time": 1000.0, "prompt_tokens": 1024, "prompt_ms": 500.0,
            "reused": 512, "output_tokens": 256, "decode_tok_s": 31.5,
            "hit_rate": 0.72, "first_engine_token_s": 0.42, "duration_s": 9.1,
            "finish": "stop", "drafts_accepted": 128, "drafts_offered": 200,
            "pcie_share": 0.125,
        }],
    }

    class FakeClient:
        async def get(self, url, **kwargs):
            if url.endswith("/health"):
                return httpx.Response(200, json=health)
            if url.endswith("/metrics"):
                return httpx.Response(200, json=metrics)
            return httpx.Response(404)

    monkeypatch.setattr(telemetry, "get_client", lambda: FakeClient())
    data = asyncio.run(telemetry._probe_strata())
    assert data["reachable"] is True and data["loaded"] is True
    assert data["model_id"] == "qwen4-test"
    assert data["engine"]["expert_slots"] == 8351
    assert data["engine"]["conversation_cache_mib"] == 11008
    assert data["engine"]["pcie_frac"] == "0.25"
    assert data["engine"]["drafting"] == "mtp"
    live = data["live"]
    assert live["state"] == "generating" and live["generated"] == 128
    assert live["prompt_read"] == 512 and live["prompt_total"] == 1024
    assert live["tok_s"] == 31.2 and live["elapsed_s"] == 4.2
    req = data["recent_requests"][0]
    assert req["prefill_tok_s"] == 2048.0
    assert req["hit_rate_pct"] == 72.0
    assert req["mtp_accept_pct"] == 64.0
    assert req["pcie_share_pct"] == 12.5
    assert req["ttft_s"] == 0.42
    assert data["last_request"]["mtp_accept_pct"] == 64.0


def test_inventory_marker_helpers(tmp_path):
    from pathlib import Path

    from telemetry import _dir_size_bytes, _is_marker_file

    assert _is_marker_file(Path("trunk.gguf.done")) is True
    assert _is_marker_file(Path("trunk.gguf.prepared.json")) is True
    assert _is_marker_file(Path(".hidden")) is True
    assert _is_marker_file(Path("trunk.gguf")) is False

    d = tmp_path / "mtp-rt"
    d.mkdir()
    (d / "experts.bin").write_bytes(b"x" * 10)
    (d / "dense.bin").write_bytes(b"y" * 5)
    (d / "other.bin").write_bytes(b"z" * 100)
    assert _dir_size_bytes(d, ("experts.bin", "dense.bin")) == 15
    assert _dir_size_bytes(d) == 115


def test_gpu_procs_parse_and_storage_migration(tmp_path, monkeypatch):
    import sqlite3
    import time
    import config
    import storage
    import telemetry

    monkeypatch.setattr(config, "MOCK", False)
    monkeypatch.setattr(telemetry, "_last_gpu_procs_at", 0.0)
    monkeypatch.setattr(telemetry, "_last_gpu_procs", [])
    monkeypatch.setattr(
        telemetry,
        "_run_sync",
        lambda cmd, timeout=3.0: (0, "123, /usr/bin/strata-server, 18432\n456, /usr/bin/python3, 512"),
    )
    procs = telemetry._collect_gpu_procs_sync(force=True)
    assert len(procs) == 2
    assert procs[0] == {"pid": 123, "name": "strata-server", "full_name": "/usr/bin/strata-server", "used_mib": 18432}

    # Verify online SQLite migration on legacy samples_15s DB + 5m backfill.
    db_file = tmp_path / "legacy_telemetry.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        """CREATE TABLE samples_15s (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL, cpu_pct REAL, cpu_temp_c REAL, ram_pct REAL, ram_used_gib REAL,
            gpu_temp_c REAL, gpu_power_w REAL, gpu_util_pct REAL, vram_used_mib REAL,
            vram_pct REAL, disk_temp_c REAL, disk_read_mb_s REAL, disk_write_mb_s REAL,
            disk_busy_pct REAL, gpu_temp_peak_c REAL, gpu_power_peak_w REAL,
            gpu_util_peak_pct REAL, vram_used_peak_mib REAL, cpu_pct_peak REAL
        )"""
    )
    now = time.time()
    conn.execute(
        "INSERT INTO samples_15s (ts, cpu_pct, gpu_temp_c, gpu_temp_peak_c) VALUES (?, ?, ?, ?)",
        (now - 600, 12.5, 55.0, 58.0),
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(config, "TELEMETRY_DB_PATH", db_file)
    storage.init_db()

    # Backfill populated samples_5m for 7d/30d queries and kept legacy 15s row.
    h1 = storage.query_history("1h")
    assert len(h1) == 1
    assert h1[0]["cpu_pct"] == 12.5
    assert h1[0]["gpu_vram_free_mib"] is None

    h7d = storage.query_history("7d")
    assert len(h7d) == 1
    assert h7d[0]["gpu_temp_peak_c"] == 58.0

    # Insert new rich 15s aggregate and ensure 5m rollup updates immediately.
    agg = storage.aggregate_samples([
        {
            "active_mode": "qwen4", "cpu_pct": 25.0, "ram_used_gib": 34.0,
            "gpu_temp_c": 62.0, "gpu_vram_free_mib": 700, "net_rx_mb_s": 2.5,
        },
        {
            "active_mode": "qwen4", "cpu_pct": 35.0, "ram_used_gib": 36.0,
            "gpu_temp_c": 68.0, "gpu_vram_free_mib": 480, "net_rx_mb_s": 4.5,
        },
    ])
    assert agg["active_mode"] == "qwen4"
    assert agg["gpu_vram_free_min_mib"] == 480.0
    assert agg["ram_used_peak_gib"] == 36.0
    storage.insert_aggregate(agg, ts=now - 10)
    h30d = storage.query_history("30d")
    assert len(h30d) == 2
    assert h30d[-1]["gpu_vram_free_min_mib"] == 480.0
    summary = storage.summarize_samples(h30d)
    assert summary["gpu_vram_free_min_mib"] == 480.0
    assert summary["mode_breakdown"].get("qwen4") == 100.0


def test_generic_hardware_detection_and_dotenv(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import config
    import telemetry

    # 1. Disk counter skips loop/ram/partition when whole physical disk exists
    class FakeCounter:
        def __init__(self, r, w):
            self.read_bytes = r
            self.write_bytes = w

    monkeypatch.setattr(config, "DISK_DEVICE", "")
    dev, _ = telemetry._pick_disk_counter({
        "loop0": FakeCounter(999999, 0),
        "sda1": FakeCounter(5000, 5000),
        "sda": FakeCounter(5000, 5000),
    })
    assert dev == "sda"

    monkeypatch.setattr(config, "DISK_DEVICE", "sda1")
    dev2, _ = telemetry._pick_disk_counter({"sda": FakeCounter(5000, 5000), "sda1": FakeCounter(100, 100)})
    assert dev2 == "sda1"

    # 2. Temperature reader supports Intel coretemp cleanly
    monkeypatch.setattr(
        telemetry.psutil,
        "sensors_temperatures",
        lambda: {
            "coretemp": [SimpleNamespace(label="Core 0", current=48.0), SimpleNamespace(label="Package id 0", current=54.3)],
            "nvme": [SimpleNamespace(label="Composite", current=39.5)],
        },
        raising=False,
    )
    temps = telemetry._read_temperatures_sync()
    assert temps["cpu_tctl_c"] == 54.3 and temps["nvme_temp_c"] == 39.5

    # 3. Dotenv parser sets absent vars without overriding existing env
    env_file = tmp_path / ".env"
    env_file.write_text('FOO_TEST="bar_val"\nALREADY_SET=ignored\n', encoding="utf-8")
    monkeypatch.delenv("FOO_TEST", raising=False)
    monkeypatch.setenv("ALREADY_SET", "keep_me")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(config, "__file__", str(tmp_path / "config.py"))
    config._load_dotenv()
    import os
    assert os.environ.get("FOO_TEST") == "bar_val"
    assert os.environ.get("ALREADY_SET") == "keep_me"

