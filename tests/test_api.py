"""API, auth/CSRF/readonly and end-to-end asset tests."""
from __future__ import annotations

import json

from helpers import make_multipart, make_png


def test_health_inventory_and_logs(client):
    assert client.get("/api/health").json()["status"] == "ok"

    inv = client.get("/api/inventory")
    assert inv.status_code == 200
    data = inv.json()
    assert "disk" in data and "qwen4_files" in data and "comfyui_files" in data

    r = client.get("/api/logs", params={"unit": "ai-console", "lines": 100})
    assert r.status_code == 200
    d = r.json()
    assert d["unit"] == "ai-console" and len(d["lines"]) >= 1
    assert client.get("/api/logs", params={"unit": "bogus"}).status_code == 422


def test_presets_and_mode_validation(client, tmp_path, monkeypatch):
    import config
    import mock_state

    r = client.get("/api/presets")
    assert r.status_code == 200
    d = r.json()
    ids = [p["id"] for p in d["presets"]]
    assert ids == ["comfyui", "qwen4", "glimmer", "nemochonk"]
    assert d["active_preset_id"] == "qwen4"

    assert client.post("/api/mode", json={}).status_code == 400
    assert client.post("/api/mode", json={"preset_id": "nope"}).status_code == 404

    r = client.post("/api/mode", json={"preset_id": "qwen4"})
    assert r.status_code == 200 and r.json()["ok"] is True

    # Switching between ComfyUI, Glimmer, NemoChonk and Qwen4 via presets.
    r = client.post("/api/mode", json={"preset_id": "comfyui"})
    assert r.status_code == 200 and r.json()["mode"] == "comfyui"
    assert client.get("/api/presets").json()["active_preset_id"] == "comfyui"

    r = client.post("/api/mode", json={"preset_id": "glimmer"})
    assert r.status_code == 200 and r.json()["mode"] == "glimmer"
    assert client.get("/api/presets").json()["active_preset_id"] == "glimmer"
    assert client.get("/api/overview").json()["strata"]["model_id"] == "muse-glimmer-1.5-30b (mock)"
    gl_logs = client.get("/api/logs", params={"unit": "strata-glimmer", "lines": 50})
    assert gl_logs.status_code == 200 and len(gl_logs.json()["lines"]) >= 1

    r = client.post("/api/mode", json={"preset_id": "nemochonk"})
    assert r.status_code == 200 and r.json()["mode"] == "nemochonk"
    assert client.get("/api/presets").json()["active_preset_id"] == "nemochonk"
    assert client.get("/api/overview").json()["strata"]["model_id"] == "nemochonk-nano-95b-uncensored (mock)"
    nc_logs = client.get("/api/logs", params={"unit": "strata-nemochonk", "lines": 50})
    assert nc_logs.status_code == 200 and len(nc_logs.json()["lines"]) >= 1

    r = client.post("/api/mode", json={"preset_id": "qwen4"})
    assert r.status_code == 200 and r.json()["mode"] == "qwen4"
    assert client.get("/api/presets").json()["active_preset_id"] == "qwen4"

    # Also verify preset strata_config_overrides engine when custom presets are configured.
    custom_presets = tmp_path / "presets.json"
    custom_presets.write_text(json.dumps({
        "version": 1,
        "presets": [
            {
                "id": "qwen4-balanced",
                "title": "Qwen4 均衡",
                "service_unit": "strata-qwen4.service",
                "target": "qwen4",
                "strata_config_overrides": {"mtp": True, "vram_reserve_mib": 576},
            },
            {
                "id": "qwen4-steady",
                "title": "Qwen4 稳态",
                "service_unit": "strata-qwen4.service",
                "target": "qwen4",
                "strata_config_overrides": {"mtp": False, "vram_reserve_mib": 576},
            },
        ],
    }), encoding="utf-8")
    monkeypatch.setattr(config, "PRESETS_PATH", custom_presets)

    mock_state.active_mode = "stopped"
    mock_state.strata_overrides = {"mtp": True, "vram_reserve_mib": 512}
    r = client.post("/api/mode", json={"preset_id": "qwen4-steady"})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert r.json()["mode"] == "qwen4"
    assert r.json()["applied_overrides"] == {"mtp": False, "vram_reserve_mib": 576}

    mock_state.active_mode = "comfyui"
    r = client.post("/api/mode", json={"preset_id": "qwen4-balanced"})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert r.json()["mode"] == "qwen4"
    assert client.get("/api/presets").json()["active_preset_id"] == "qwen4-balanced"


def test_post_mode_maps_strata_control_error(client, tmp_path, monkeypatch):
    import config
    import strata_client

    custom_presets = tmp_path / "presets.json"
    custom_presets.write_text(json.dumps({
        "version": 1,
        "presets": [{
            "id": "qwen4-steady",
            "title": "Qwen4 稳态",
            "service_unit": "strata-qwen4.service",
            "target": "qwen4",
            "strata_config_overrides": {"mtp": False},
        }],
    }), encoding="utf-8")
    monkeypatch.setattr(config, "PRESETS_PATH", custom_presets)

    async def fail_cfg():
        raise strata_client.StrataControlError(502, "Strata offline")

    monkeypatch.setattr(strata_client, "get_config", fail_cfg)
    r = client.post("/api/mode", json={"preset_id": "qwen4-steady"})
    assert r.status_code == 502
    assert r.json()["ok"] is False and "Strata offline" in r.json()["error"]


def test_strata_control_endpoints_mock(client):
    d = client.get("/api/strata/config").json()
    assert d["ok"] is True
    keys = {k["key"]: k for k in d["keys"]}
    assert "vram_reserve_mib" in keys and "mtp" in keys

    r = client.post("/api/strata/config", json={"set": {"not_allowed": 1}})
    assert r.status_code == 400

    r = client.post("/api/strata/config", json={"set": {"vram_reserve_mib": 576}})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["restart_required"] is True

    assert client.post("/api/strata/settings", json={"defaults": {"temperature": 0.7}}).status_code == 200
    assert client.post("/api/strata/settings", json={"defaults": {"bogus": 1}}).status_code == 400

    r = client.post("/api/strata/vram", json={"action": "unload"})
    assert r.status_code == 200 and r.json()["status"] == "unloaded"
    r = client.post("/api/strata/vram", json={"action": "load"})
    assert r.status_code == 200 and r.json()["status"] == "loaded"
    r = client.post("/api/strata/vram", json={"action": "vram", "reserve_mib": 576})
    assert r.status_code == 200 and r.json()["ok"] is True


def test_comfyui_jobs_and_controls_mock(client):
    import mock_state

    mock_state.active_mode = "comfyui"
    d = client.get("/api/comfyui/jobs").json()
    assert d["reachable"] is True
    assert d["queue_running"] == 1 and d["queue_pending"] == 1
    assert d["current_job"]["id"] == "mock-comfy-job-0001"
    assert any(j["status"] == "completed" for j in d["jobs"])
    assert any(j["status"] == "failed" for j in d["jobs"])

    assert client.post("/api/comfyui/interrupt").status_code == 200
    assert client.post("/api/comfyui/queue/clear").status_code == 200
    assert client.post("/api/comfyui/jobs/mock-comfy-job-0001/cancel").status_code == 200
    assert client.post("/api/comfyui/jobs/bad%2Fid/cancel").status_code in (400, 404)

    mock_state.active_mode = "qwen4"
    d2 = client.get("/api/comfyui/jobs").json()
    assert d2["reachable"] is False


def test_comfyui_routes_use_api_prefix(client, monkeypatch):
    import asyncio
    import httpx
    import app as app_module
    import config
    import telemetry

    called_urls: list[tuple[str, str]] = []

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            called_urls.append(("GET", url))
            if "/api/jobs" in url:
                return httpx.Response(200, json={"jobs": []})
            if "/api/queue" in url:
                return httpx.Response(200, json={"queue_running": [], "queue_pending": []})
            if "/api/history" in url:
                return httpx.Response(200, json={"p1": {"outputs": {"9": {"images": [{"filename": "a.png", "subfolder": "", "type": "output"}]}}}})
            return httpx.Response(404)

        async def post(self, url, **kwargs):
            called_urls.append(("POST", url))
            return httpx.Response(200, json={"ok": True})

    fake = FakeClient()
    monkeypatch.setattr(config, "MOCK", False)
    monkeypatch.setattr(telemetry, "get_client", lambda: fake)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: fake)

    assert client.get("/api/comfyui/jobs").status_code == 200
    assert client.post("/api/comfyui/interrupt").status_code == 200
    assert client.post("/api/comfyui/queue/clear").status_code == 200
    asyncio.run(app_module._cleanup_comfy_history([{"scope": "output", "path": "a.png"}]))

    paths = [(m, "/" + u.split("://", 1)[1].split("/", 1)[1]) for m, u in called_urls]
    assert ("GET", "/api/jobs?limit=15") in paths
    assert ("GET", "/api/queue") in paths
    assert ("POST", "/api/interrupt") in paths
    assert ("POST", "/api/queue") in paths
    assert ("GET", "/api/history?max_items=200") in paths
    assert ("POST", "/api/history") in paths


def test_playground_mock(client):
    r = client.post("/api/playground/chat", json={"prompt": "你好，测试一下", "max_tokens": 32})
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] is True
    assert d["ttft_s"] is not None and d["tok_s"] is not None
    assert d["tokens"] and d["tokens"] > 0
    assert "测试一下" in d["text"]

    assert client.post("/api/playground/chat", json={"prompt": "", "max_tokens": 8}).status_code == 422
    r = client.post(
        "/api/playground/chat",
        json={"prompt": "看图", "max_tokens": 8, "image_data_url": "file:///etc/passwd"},
    )
    assert r.status_code == 400


def test_idle_automation_persistence(client):
    d = client.get("/api/automation/idle").json()
    assert d["ok"] is True and d["enabled"] is False and d["minutes"] == 30

    r = client.post("/api/automation/idle", json={"enabled": True, "minutes": 45})
    assert r.status_code == 200 and r.json()["enabled"] is True
    d2 = client.get("/api/automation/idle").json()
    assert d2["enabled"] is True and d2["minutes"] == 45

    r = client.post("/api/automation/idle", json={"enabled": False, "minutes": 30})
    assert r.status_code == 200


def test_token_auth_cookie_bearer_and_csrf(client, monkeypatch):
    import config

    monkeypatch.setattr(config, "TOKEN", "s3cret")
    monkeypatch.setattr(config, "READONLY", False)

    assert client.get("/api/health").status_code == 200
    status = client.get("/api/auth/status").json()
    assert status["auth_required"] is True and status["authenticated"] is False

    assert client.get("/api/overview").status_code == 401
    assert client.get("/api/assets").status_code == 401
    assert client.get("/api/events").status_code == 401

    r = client.post("/api/auth/login", json={"token": "wrong"}, headers={"Origin": "http://testserver"})
    assert r.status_code == 401

    r = client.post("/api/auth/login", json={"token": "s3cret"}, headers={"Origin": "http://testserver"})
    assert r.status_code == 200
    assert "ai_console_session" in client.cookies
    assert client.cookies["ai_console_session"] != "s3cret"

    # Reject Origin: null and empty host bypasses.
    import app as app_module
    assert app_module._same_origin("null", "") is False
    assert app_module._same_origin("http://testserver", "") is False

    assert client.get("/api/overview").status_code == 200
    assert client.get("/api/overview", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    client.cookies.clear()
    assert client.get("/api/overview", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/overview", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    # Re-establish the cookie session for the remaining CSRF assertions.
    r = client.post("/api/auth/login", json={"token": "s3cret"}, headers={"Origin": "http://testserver"})
    assert r.status_code == 200

    # CSRF: cross-origin POST rejected even with a valid cookie.
    r = client.post("/api/mode", json={"target": "stop"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    # Same-origin POST is allowed.
    r = client.post("/api/mode", json={"target": "stop"}, headers={"Origin": "http://testserver"})
    assert r.status_code == 200

    # Logout clears the session cookie.
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/overview").status_code == 401


def test_manual_auth_settings_toggle_and_persist(client, monkeypatch):
    import config
    import storage

    monkeypatch.setattr(config, "TOKEN", "")
    monkeypatch.setattr(config, "READONLY", False)
    origin = {"Origin": "http://testserver"}

    assert client.get("/api/auth/settings").json()["enabled"] is False
    assert client.post("/api/auth/settings", json={"enabled": True}, headers=origin).status_code == 400
    r = client.post(
        "/api/auth/settings", json={"enabled": True, "token": "manual-secret"}, headers=origin
    )
    assert r.status_code == 200 and r.json()["enabled"] is True
    assert client.get("/api/overview").status_code == 401
    assert client.post(
        "/api/auth/login", json={"token": "manual-secret"}, headers=origin
    ).status_code == 200

    # Disabling requires the current authenticated session and preserves the token.
    r = client.post("/api/auth/settings", json={"enabled": False}, headers=origin)
    assert r.status_code == 200 and r.json()["enabled"] is False
    assert storage.get_setting("auth") == {"enabled": False, "token": "manual-secret"}
    client.cookies.clear()
    assert client.get("/api/overview").status_code == 200

    # Re-enabling without a token reuses the saved token.
    r = client.post("/api/auth/settings", json={"enabled": True}, headers=origin)
    assert r.status_code == 200
    assert client.get("/api/overview").status_code == 401
    assert client.post(
        "/api/auth/login", json={"token": "manual-secret"}, headers=origin
    ).status_code == 200


def test_readonly_blocks_writes(client, tmp_path, monkeypatch):
    import config

    monkeypatch.setattr(config, "READONLY", True)
    monkeypatch.setattr(config, "TOKEN", "")

    assert client.get("/api/auth/status").json()["readonly"] is True
    assert client.get("/api/overview").status_code == 200

    assert client.post("/api/mode", json={"target": "stop"}).status_code == 403
    assert client.post("/api/strata/config", json={"set": {"vram_reserve_mib": 576}}).status_code == 403
    assert client.post("/api/strata/vram", json={"action": "unload"}).status_code == 403
    assert client.post("/api/assets/delete", json={"items": [{"scope": "input", "path": "example.png"}]}).status_code == 403
    assert client.post("/api/comfyui/interrupt").status_code == 403
    assert client.post("/api/automation/idle", json={"enabled": True, "minutes": 30}).status_code == 403
    assert client.post("/api/workflows/rename", json={"old_path": "a.json", "new_name": "b.json"}).status_code == 403
    assert client.post("/api/workflows/save", json={"path": "a.json", "content": "{}"}).status_code == 403
    assert client.post("/api/workflows/delete", json={"paths": ["a.json"]}).status_code == 403
    wf_body, wf_ctype = make_multipart({}, [("file", "a.json", b"{}", "application/json")])
    assert client.post("/api/workflows/upload", content=wf_body, headers={"Content-Type": wf_ctype}).status_code == 403

    # Read-only mode must not physically prune expired trash files during GETs.
    import time
    from helpers import make_png
    import app as app_module
    (out_dir := tmp_path / "ro_out").mkdir(exist_ok=True)
    (in_dir := tmp_path / "ro_in").mkdir(exist_ok=True)
    import assets
    monkeypatch.setattr(assets, "BASE_DIRS", {"output": out_dir, "input": in_dir})
    monkeypatch.setattr(assets, "TRASH_DIR", tmp_path / ".ro-trash")
    monkeypatch.setattr(assets, "TRASH_INDEX", tmp_path / ".ro-trash" / "index.json")
    (out_dir / "old.png").write_bytes(make_png())
    monkeypatch.setattr(config, "READONLY", False)
    assets.delete_assets_sync([("output", "old.png")])
    idx = json.loads(assets.TRASH_INDEX.read_text(encoding="utf-8"))
    idx[0]["deleted_at"] = time.time() - 8 * 86400
    assets.TRASH_INDEX.write_text(json.dumps(idx), encoding="utf-8")

    monkeypatch.setattr(config, "READONLY", True)
    assert client.get("/api/assets").status_code == 200
    assert client.get("/api/assets/trash").json()["count"] == 0
    assert (assets.TRASH_DIR / idx[0]["file"]).exists()

    # Short Strata request between idle_watcher polls refreshes activity timestamp.
    app_module._last_seen_strata_req_time = 100.0
    app_module._last_activity_at = 1.0
    app_module._observe_activity({"strata": {"last_request": {"time": 200.0}}, "comfyui": {}}, update_clock=True)
    assert app_module._last_activity_at > 1.0

    # Read-only playground (no state change) remains available.
    assert client.post("/api/playground/chat", json={"prompt": "hi", "max_tokens": 8}).status_code == 200


def test_assets_api_end_to_end(client, asset_env, monkeypatch):
    import app as app_module

    assets, base, out_dir, in_dir = asset_env

    async def _noop_cleanup(_items):
        return None

    monkeypatch.setattr(app_module, "_cleanup_comfy_history", _noop_cleanup)

    prompt = {
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "api cat"}, "_meta": {"title": "Positive Prompt"}},
        "3": {"class_type": "KSampler", "inputs": {"seed": 7, "steps": 4, "cfg": 1.5, "sampler_name": "euler"}},
    }
    png = make_png(8, 8, text_chunks={"prompt": json.dumps(prompt)})
    (out_dir / "out.png").write_bytes(png)

    listed = client.get("/api/assets").json()
    assert listed["counts"]["output"] == 1 and listed["counts"]["input"] == 1

    meta = client.get("/api/assets/metadata", params={"scope": "output", "path": "out.png"}).json()
    assert meta["summary"]["positive"] == "api cat" and meta["summary"]["seed"] == 7

    # Upload multipart image into input/refs/.
    body, ctype = make_multipart({"subdir": "refs"}, [("file", "up.png", png, "image/png")])
    r = client.post("/api/assets/upload", content=body, headers={"Content-Type": ctype})
    assert r.status_code == 200
    assert r.json()["item"]["path"] == "refs/up.png"
    assert (in_dir / "refs" / "up.png").exists()

    # Illegal extension upload rejected.
    body2, ctype2 = make_multipart({}, [("file", "evil.exe", b"x", "application/octet-stream")])
    r = client.post("/api/assets/upload", content=body2, headers={"Content-Type": ctype2})
    assert r.status_code == 400

    # Copy output image back into input/.
    r = client.post("/api/assets/to-input", json={"items": [{"scope": "output", "path": "out.png"}]})
    assert r.status_code == 200 and r.json()["copied"][0]["path"] == "out.png"

    # Delete moves to trash; preview; restore.
    r = client.post("/api/assets/delete", json={"items": [{"scope": "output", "path": "out.png"}]})
    assert r.status_code == 200
    tid = r.json()["deleted"][0]["trash_id"]
    trash = client.get("/api/assets/trash").json()
    assert trash["count"] == 1
    assert trash["items"][0]["download_url"].endswith("download=1")
    assert client.get("/api/assets/trash/file", params={"trash_id": tid}).status_code == 200
    assert client.get("/api/assets/trash/file", params={"trash_id": tid, "download": 1}).status_code == 200

    r = client.post("/api/assets/trash/restore", json={"trash_ids": [tid]})
    assert r.status_code == 200 and r.json()["restored"][0]["path"] == "out.png"

    # Delete again and purge permanently.
    r = client.post("/api/assets/delete", json={"items": [{"scope": "output", "path": "out.png"}]})
    assert r.status_code == 200
    r = client.post("/api/assets/trash/purge", json={"all": True})
    assert r.status_code == 200 and r.json()["purged"]
    assert client.get("/api/assets/trash").json()["count"] == 0

    # Protected file cannot be deleted.
    r = client.post("/api/assets/delete", json={"items": [{"scope": "input", "path": "example.png"}]})
    assert r.status_code == 400

    # ZIP download (single file) still works and streams a real zip.
    zip_items = [{"scope": "input", "path": "example.png"}]
    r = client.post("/api/assets/zip", json={"items": zip_items})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/zip")
    assert r.content[:2] == b"PK"

    # Workflows list, download and rename APIs.
    wf_dir = assets.WORKFLOWS_DIR
    (wf_dir / "t2i_default.json").write_text(json.dumps({"nodes": [{"id": 1}, {"id": 2}, {"id": 3}]}), encoding="utf-8")
    (wf_dir / "existing.json").write_text(json.dumps({"nodes": []}), encoding="utf-8")

    wf_list = client.get("/api/workflows").json()
    assert wf_list["count"] == 2
    assert client.get("/api/workflows/file", params={"path": "t2i_default.json", "download": 1}).status_code == 200

    ren = client.post("/api/workflows/rename", json={"old_path": "t2i_default.json", "new_name": "t2i_v2"})
    assert ren.status_code == 200 and ren.json()["new_path"] == "t2i_v2.json"
    assert (wf_dir / "t2i_v2.json").exists()

    conflict = client.post("/api/workflows/rename", json={"old_path": "t2i_v2.json", "new_name": "existing.json"})
    assert conflict.status_code == 409

    bad = client.post("/api/workflows/rename", json={"old_path": "t2i_v2.json", "new_name": "../bad.json"})
    assert bad.status_code == 400

    # Upload, edit/save, delete (to trash), and restore workflow via API.
    wf_json = json.dumps({"nodes": [{"id": 1}, {"id": 2}]}).encode("utf-8")
    ubody, uctype = make_multipart({"subdir": "pack"}, [("file", "uploaded.json", wf_json, "application/json")])
    ur = client.post("/api/workflows/upload", content=ubody, headers={"Content-Type": uctype})
    assert ur.status_code == 200 and ur.json()["item"]["path"] == "pack/uploaded.json"

    bad_ubody, bad_uctype = make_multipart({}, [("file", "bad.json", b"{invalid", "application/json")])
    assert client.post("/api/workflows/upload", content=bad_ubody, headers={"Content-Type": bad_uctype}).status_code == 400

    sr = client.post("/api/workflows/save", json={"path": "pack/uploaded.json", "content": json.dumps({"nodes": [{"id": 1}]})})
    assert sr.status_code == 200 and sr.json()["item"]["node_count"] == 1
    assert client.post("/api/workflows/save", json={"path": "pack/uploaded.json", "content": "not-json"}).status_code == 400

    dr = client.post("/api/workflows/delete", json={"paths": ["pack/uploaded.json"]})
    assert dr.status_code == 200 and dr.json()["deleted"][0]["scope"] == "workflows"
    assert not (wf_dir / "pack" / "uploaded.json").exists()
    w_tid = dr.json()["deleted"][0]["trash_id"]
    rr = client.post("/api/assets/trash/restore", json={"trash_ids": [w_tid]})
    assert rr.status_code == 200 and rr.json()["restored"][0]["path"] == "pack/uploaded.json"
    assert (wf_dir / "pack" / "uploaded.json").exists()


def test_full_monitor_history_workloads_and_export(client):
    import storage

    # 1. Overview exposes extended telemetry + GPU process list + CPU per-core
    ov = client.get("/api/overview").json()
    assert ov["gpu"]["available"] is True
    assert ov["gpu"]["processes"] and ov["gpu"]["processes"][0]["name"] == "strata-server"
    assert ov["endpoints"]["strata_port"] == 8080 and ov["endpoints"]["comfy_port"] == 8188
    assert "cpu_iowait_pct" in ov["system"]
    assert "gpu_vram_free_mib" in ov["sample"]
    assert "net_rx_mb_s" in ov["sample"]

    # 2. Switch mode -> ComfyUI runs & mode transition event persist into SQLite
    r = client.post("/api/mode", json={"target": "comfyui"})
    assert r.status_code == 200

    # 3. History endpoints (3m memory + 1h/7d/30d SQLite tiers + summary)
    h3m = client.get("/api/history", params={"range": "3m"}).json()
    assert h3m["tier"] == "memory_2s" and h3m["count"] >= 1
    assert "summary" in h3m and "mode_breakdown" in h3m["summary"]

    # Insert an aggregate so 1h / 7d / 30d DB queries return data cleanly
    agg = storage.aggregate_samples([ov["sample"]])
    storage.insert_aggregate(agg)
    for rk, expected_tier in (("1h", "samples_15s"), ("7d", "samples_5m"), ("30d", "samples_5m")):
        hd = client.get("/api/history", params={"range": rk}).json()
        assert hd["tier"] == expected_tier and hd["count"] >= 1
        assert hd["samples"][0]["active_mode"] in ("qwen4", "comfyui")

    # 4. Persisted workload history (Strata runs + ComfyUI runs + mode events + DB stats)
    wl = client.get("/api/monitor/workloads", params={"range": "24h"}).json()
    assert wl["ok"] is True
    assert wl["inference_summary"]["count"] >= 5
    assert wl["comfy_summary"]["count"] >= 2
    assert any(e["kind"] == "mode" and "comfyui" in e["title"] for e in wl["events"])
    assert wl["storage_stats"]["retention_15s_hours"] == 48
    assert wl["storage_stats"]["retention_5m_days"] == 30

    # 5. CSV & JSON export
    csv_resp = client.get("/api/history/export", params={"range": "3m", "format": "csv"})
    assert csv_resp.status_code == 200
    assert "gpu_vram_free_mib" in csv_resp.text
    assert "net_rx_mb_s" in csv_resp.text

    json_resp = client.get("/api/history/export", params={"range": "7d", "format": "json"})
    assert json_resp.status_code == 200
    jd = json_resp.json()
    assert jd["range"] == "7d" and jd["count"] >= 1


def test_low_vram_logged_as_notice_while_hard_alerts_still_alert(caplog, monkeypatch):
    """Low VRAM headroom is persisted/logged only; real faults remain alerts."""
    import asyncio
    import logging

    import app as app_module
    import storage

    recorded: list[dict] = []

    def fake_record(kind, title, mode, detail, ts=None):
        recorded.append({"kind": kind, "title": title, "mode": mode, "detail": detail})

    monkeypatch.setattr(storage, "record_workload_event", fake_record)
    monkeypatch.setattr(app_module, "_last_alert_event_at", {})
    monkeypatch.setattr(app_module, "_recorded_mode", "nemochonk")
    monkeypatch.setattr(app_module, "_last_comfy_sync_at", 0.0)
    monkeypatch.setattr(app_module, "_prev_comfy_q_total", 0)

    def make_snap(temp_c: float = 22.0, throttle: bool = False) -> dict:
        return {
            "active_mode": "nemochonk",
            "strata": {"loaded": True, "live_state": "idle", "recent_requests": []},
            "comfyui": {"reachable": False, "queue_running": 0, "queue_pending": 0},
            "gpu": {
                "available": True, "vram_free_mib": 120, "temp_c": temp_c,
                "throttle_active": throttle,
                "throttle_reasons": ["hw_thermal_slowdown"] if throttle else [],
                "power_w": 20.0,
            },
            "system": {"swap": {"used_bytes": 0}, "ram": {"pct": 50.0}},
        }

    with caplog.at_level(logging.WARNING, logger="ai_console.alerts"):
        # Low VRAM while model is healthy: recorded once (300s dedupe),
        # message is a notice, not a UI-level error.
        asyncio.run(app_module._record_workload_telemetry(make_snap(), is_initial=False))
        asyncio.run(app_module._record_workload_telemetry(make_snap(), is_initial=False))
        assert len(recorded) == 1
        assert recorded[0]["kind"] == "alert"
        assert "显存余量偏低提示" in recorded[0]["title"]

        msgs = [r.getMessage() for r in caplog.records if r.name == "ai_console.alerts"]
        assert len(msgs) == 1 and "显存余量提示" in msgs[0] and "不作为界面告警" in msgs[0]

        # Genuine thermal/throttle faults must still be recorded as alerts and logged.
        asyncio.run(app_module._record_workload_telemetry(make_snap(temp_c=85.0, throttle=True), is_initial=False))

    titles = [r["title"] for r in recorded]
    assert any("GPU 高温告警" in t for t in titles)
    assert any("GPU 限频事件" in t for t in titles)
    msgs = [r.getMessage() for r in caplog.records if r.name == "ai_console.alerts"]
    assert any("GPU 高温告警" in m for m in msgs)
    assert any("GPU 限频事件" in m for m in msgs)


def test_ui_assets_are_cache_busted_and_vram_nagging_is_gone(client):
    """HTML/JS/CSS must revalidate so fixes reach browsers immediately."""
    home = client.get("/")
    assert home.status_code == 200
    assert "no-store" in home.headers.get("cache-control", "")
    assert "/static/app.js?v=" in home.text
    assert "/static/styles.css?v=" in home.text
    for required in (
        "Strata 推理性能",
        'id="strata-decode-badge"',
        'id="strata-prefill-badge"',
        'id="gpu-vram-text"',
        'id="gpu-pwr-text"',
        'id="gpu-util-text"',
    ):
        assert required in home.text

    js = client.get("/static/app.js")
    assert js.status_code == 200
    assert "no-store" in js.headers.get("cache-control", "")
    body = js.text
    for forbidden in (
        "显存紧绷",
        "余量警戒",
        "存在回落系统内存掉速风险",
        "一键设 vram_reserve_mib",
    ):
        assert forbidden not in body
    # Genuine hardware faults still raise visible alerts.
    assert "GPU 温度" in body and "GPU 出现热/硬件限频" in body
    css = client.get("/static/styles.css")
    assert css.status_code == 200 and "no-store" in css.headers.get("cache-control", "")
