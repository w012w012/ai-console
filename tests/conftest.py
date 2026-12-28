"""Shared pytest fixtures for the ai-console test suite.

Tests always run in MOCK mode with isolated temporary directories; no GPU,
systemd or production paths are touched.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

# Must be set before importing config/app: MOCK mode, no auth/readonly by default.
os.environ["AI_CONSOLE_MOCK"] = "1"
os.environ.pop("AI_CONSOLE_TOKEN", None)
os.environ.pop("AI_CONSOLE_READONLY", None)
os.environ.pop("AI_CONSOLE_PRESETS_PATH", None)

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_globals():
    """Reset mock/simulated state between tests."""
    import config
    import controller
    import mock_state

    mock_state.active_mode = "qwen4"
    mock_state.strata_overrides = {"mtp": True, "vram_reserve_mib": 576}
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(config, "TOKEN", "")
    monkeypatch.setattr(config, "READONLY", False)
    controller._transition_state.update({
        "switching": False,
        "target": "",
        "message": "",
        "started_at": 0.0,
        "last_error": "",
        "last_finished_at": 0.0,
        "last_target": "",
    })
    try:
        yield
    finally:
        monkeypatch.undo()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """FastAPI TestClient with isolated SQLite DB and MOCK mode."""
    from fastapi.testclient import TestClient

    import app as app_module
    import config

    monkeypatch.setattr(config, "TELEMETRY_DB_PATH", tmp_path / "telemetry.db")
    app_module._latest_snapshot = None
    with TestClient(app_module.app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture()
def asset_env(tmp_path, monkeypatch):
    """Isolated ComfyUI output/input/trash tree for asset tests."""
    import assets

    base = tmp_path / "ComfyUI"
    out_dir = base / "output"
    in_dir = base / "input"
    wf_dir = base / "user" / "default" / "workflows"
    out_dir.mkdir(parents=True)
    in_dir.mkdir(parents=True)
    wf_dir.mkdir(parents=True)
    (in_dir / "example.png").write_bytes(b"protected-placeholder")

    monkeypatch.setattr(assets, "COMFY_BASE", base)
    monkeypatch.setattr(assets, "BASE_DIRS", {"output": out_dir, "input": in_dir})
    monkeypatch.setattr(assets, "WORKFLOWS_DIR", wf_dir)
    monkeypatch.setattr(assets, "TRASH_DIR", base / ".ai-console-trash")
    monkeypatch.setattr(assets, "TRASH_INDEX", base / ".ai-console-trash" / "index.json")
    return assets, base, out_dir, in_dir
