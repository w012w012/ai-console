"""Security-boundary and metadata tests for assets.py."""
from __future__ import annotations

import json
import time

import pytest

from helpers import make_mp4, make_multipart, make_png


# ---------------------------------------------------------------------------
# Path traversal / protected files / extensions
# ---------------------------------------------------------------------------
def test_path_traversal_and_invalid_inputs_rejected(asset_env):
    assets, base, out_dir, in_dir = asset_env
    (out_dir / "good.png").write_bytes(make_png())
    (out_dir / "bad.txt").write_text("x")
    (out_dir / "link.png").symlink_to(in_dir / "example.png")

    bad_paths = [
        "../input/example.png",
        "/etc/passwd",
        "good.png\x00.png",
        "..\\input\\example.png",
        "bad.txt",
        "link.png",  # symlink escape
        "good.png/../good.png",
    ]
    for p in bad_paths:
        with pytest.raises(ValueError):
            assets.resolve_asset_path("output", p)

    with pytest.raises(ValueError):
        assets.resolve_asset_path("trash", "good.png")
    with pytest.raises(FileNotFoundError):
        assets.resolve_asset_path("output", "missing.png")


def test_protected_example_cannot_be_deleted(asset_env):
    assets, base, out_dir, in_dir = asset_env
    res = assets.delete_assets_sync([("input", "example.png")])
    assert res["deleted"] == []
    assert res["errors"] and "保护" in res["errors"][0]["error"]
    assert (in_dir / "example.png").exists()


# ---------------------------------------------------------------------------
# Recycle bin: move -> list -> restore -> purge
# ---------------------------------------------------------------------------
def test_delete_moves_to_trash_restore_and_purge(asset_env):
    assets, base, out_dir, in_dir = asset_env
    (out_dir / "pic.png").write_bytes(make_png())

    res = assets.delete_assets_sync([("output", "pic.png")])
    assert res["ok"] and res["deleted"][0]["trash_id"]
    assert not (out_dir / "pic.png").exists()

    listed = assets.list_trash_sync()
    assert listed["count"] == 1 and listed["items"][0]["path"] == "pic.png"
    tid = listed["items"][0]["trash_id"]
    preview, entry = assets.resolve_trash_file(tid)
    assert preview.exists() and entry["scope"] == "output"

    restored = assets.restore_trash_sync([tid])
    assert restored["ok"] and restored["restored"][0]["path"] == "pic.png"
    assert (out_dir / "pic.png").exists()
    assert assets.list_trash_sync()["count"] == 0

    res2 = assets.delete_assets_sync([("output", "pic.png")])
    assert res2["ok"]
    purged = assets.purge_trash_sync(purge_all=True)
    assert purged["ok"] and purged["purged"]
    assert assets.list_trash_sync()["count"] == 0
    assert not (out_dir / "pic.png").exists()


def test_restore_renames_on_conflict(asset_env):
    assets, base, out_dir, in_dir = asset_env
    (out_dir / "pic.png").write_bytes(make_png())
    assets.delete_assets_sync([("output", "pic.png")])
    (out_dir / "pic.png").write_bytes(make_png(width=8, height=8))

    tid = assets.list_trash_sync()["items"][0]["trash_id"]
    restored = assets.restore_trash_sync([tid])
    assert restored["ok"]
    item = restored["restored"][0]
    assert item["path"] == "pic_1.png" and item["renamed"] is True
    assert (out_dir / "pic.png").exists() and (out_dir / "pic_1.png").exists()


def test_trash_prunes_items_older_than_7_days(asset_env):
    assets, base, out_dir, in_dir = asset_env
    (out_dir / "old.png").write_bytes(make_png())
    assets.delete_assets_sync([("output", "old.png")])
    index = json.loads(assets.TRASH_INDEX.read_text(encoding="utf-8"))
    index[0]["deleted_at"] = time.time() - 8 * 86400
    assets.TRASH_INDEX.write_text(json.dumps(index), encoding="utf-8")

    listed = assets.list_trash_sync()
    assert listed["count"] == 0
    assert not (assets.TRASH_DIR / index[0]["file"]).exists()


# ---------------------------------------------------------------------------
# Upload / to-input
# ---------------------------------------------------------------------------
def test_upload_validation_and_no_overwrite(asset_env, monkeypatch):
    assets, base, out_dir, in_dir = asset_env

    res = assets.upload_assets_sync("ref.png", make_png(), "refs/sub")
    assert res["ok"] and res["item"]["path"] == "refs/sub/ref.png"
    assert (in_dir / "refs" / "sub" / "ref.png").exists()

    # Uploading example.png must never overwrite the protected placeholder.
    res2 = assets.upload_assets_sync("example.png", make_png(width=3, height=3), "")
    assert res2["ok"] and res2["item"]["path"] == "example_1.png"
    assert (in_dir / "example.png").read_bytes() == b"protected-placeholder"

    # Path components in the filename are stripped to a safe basename.
    res3 = assets.upload_assets_sync("../trav.png", make_png(), "")
    assert res3["item"]["path"] == "trav.png"

    with pytest.raises(ValueError):
        assets.upload_assets_sync("evil.exe", b"x", "")
    with pytest.raises(ValueError):
        assets.upload_assets_sync("a.png", b"x", "../escape")

    monkeypatch.setattr(assets, "MAX_UPLOAD_BYTES", 10)
    with pytest.raises(ValueError):
        assets.upload_assets_sync("big.png", make_png(), "")


def test_parse_multipart_form():
    import assets

    body, ctype = make_multipart(
        {"subdir": "refs"},
        [("file", "a.png", make_png(), "image/png")],
        boundary="xyz-boundary",
    )
    fields, files = assets.parse_multipart_form(body, ctype)
    assert fields["subdir"] == "refs"
    assert files[0]["filename"] == "a.png"
    assert files[0]["data"].startswith(b"\x89PNG")


def test_to_input_copies_images_with_unique_name(asset_env):
    assets, base, out_dir, in_dir = asset_env
    (out_dir / "gen.png").write_bytes(make_png())
    res = assets.to_input_sync([("output", "gen.png")])
    assert res["ok"] and res["copied"][0]["path"] == "gen.png"
    assert (in_dir / "gen.png").exists()
    # second copy auto-renames
    res2 = assets.to_input_sync([("output", "gen.png")])
    assert res2["copied"][0]["path"] == "gen_1.png"
    # videos are rejected
    (out_dir / "clip.mp4").write_bytes(make_mp4())
    bad = assets.to_input_sync([("output", "clip.mp4")])
    assert not bad["ok"] and bad["errors"]


# ---------------------------------------------------------------------------
# ZIP size limit
# ---------------------------------------------------------------------------
def test_zip_size_limit(asset_env, monkeypatch):
    assets, base, out_dir, in_dir = asset_env
    (out_dir / "big.png").write_bytes(make_png())

    monkeypatch.setattr(assets, "MAX_ZIP_BYTES", 4)
    with pytest.raises(ValueError, match="256 MiB"):
        assets.build_zip_to_tempfile_sync([("output", "big.png")])

    monkeypatch.setattr(assets, "MAX_ZIP_BYTES", 10_000_000)
    tmp_path, count = assets.build_zip_to_tempfile_sync([("output", "big.png")])
    try:
        assert count == 1 and tmp_path.exists() and tmp_path.stat().st_size > 0
    finally:
        tmp_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# PNG / MP4 metadata parsing
# ---------------------------------------------------------------------------
def test_png_metadata_and_summary(asset_env):
    assets, base, out_dir, in_dir = asset_env
    prompt = {
        "3": {"class_type": "KSampler", "inputs": {"seed": 123, "steps": 8, "cfg": 2.5, "sampler_name": "euler", "scheduler": "simple"}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "a cat"}, "_meta": {"title": "Positive Prompt"}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": "blurry, low quality"}, "_meta": {"title": "Negative Prompt"}},
        "8": {"class_type": "UNETLoader", "inputs": {"unet_name": "qwen_image_2.1_turbo_int8.safetensors"}},
    }
    png = make_png(
        16,
        9,
        text_chunks={"prompt": json.dumps(prompt)},
        itxt_chunks={"workflow": json.dumps({"nodes": []})},
        ztxt_chunks={"comment": "hello ztxt"},
    )
    (out_dir / "meta.png").write_bytes(png)

    chunks = assets._read_png_text_chunks(out_dir / "meta.png")
    assert json.loads(chunks["prompt"])["6"]["inputs"]["text"] == "a cat"
    assert json.loads(chunks["workflow"]) == {"nodes": []}
    assert chunks["comment"] == "hello ztxt"

    meta = assets.read_asset_metadata_sync("output", "meta.png")
    assert meta["width"] == 16 and meta["height"] == 9
    summary = meta["summary"]
    assert summary["positive"] == "a cat"
    assert summary["negative"] == "blurry, low quality"
    assert summary["seed"] == 123
    assert summary["steps"] == 8
    assert summary["cfg"] == 2.5
    assert summary["sampler"] == "euler"
    assert "qwen_image_2.1_turbo_int8.safetensors" in summary["models"]


def test_mp4_metadata_and_listing(asset_env):
    assets, base, out_dir, in_dir = asset_env
    (out_dir / "clip.mp4").write_bytes(make_mp4(12.5, 1000, 1280, 720))

    meta = assets.read_asset_metadata_sync("output", "clip.mp4")
    assert meta["media_type"] == "video"
    assert meta["duration_s"] == 12.5
    assert meta["width"] == 1280 and meta["height"] == 720

    listed = assets.list_assets_sync("output")
    assert listed["counts"]["output"] == 1
    item = listed["items"][0]
    assert item["duration_s"] == 12.5
    assert item["width"] == 1280 and item["height"] == 720


def test_workflows_list_and_safe_rename(asset_env):
    assets, base, _out_dir, _in_dir = asset_env
    wf_dir = assets.WORKFLOWS_DIR
    (wf_dir / "qwen_t2i.json").write_text(json.dumps({"nodes": [{"id": 1}, {"id": 2}]}), encoding="utf-8")
    (wf_dir / "other.json").write_text(json.dumps({"1": {"class_type": "KSampler"}}), encoding="utf-8")
    (wf_dir / "ignore.txt").write_text("x", encoding="utf-8")
    sub = wf_dir / "sub"
    sub.mkdir()
    (sub / "nested.json").write_text(json.dumps({"nodes": [{"id": 1}]}), encoding="utf-8")

    res = assets.list_workflows_sync()
    assert res["count"] == 3
    by_path = {it["path"]: it for it in res["items"]}
    assert by_path["qwen_t2i.json"]["node_count"] == 2
    assert by_path["other.json"]["node_count"] == 1
    assert by_path["sub/nested.json"]["folder"] == "sub"

    # Rename preserving .json and version dot (e.g. qwen2.1_fast -> qwen2.1_fast.json).
    renamed = assets.rename_workflow_sync("qwen_t2i.json", "qwen2.1_fast")
    assert renamed["ok"] is True and renamed["new_path"] == "qwen2.1_fast.json"
    assert not (wf_dir / "qwen_t2i.json").exists()
    assert (wf_dir / "qwen2.1_fast.json").exists()

    # Renaming inside subfolder stays in the same subfolder.
    nested_ren = assets.rename_workflow_sync("sub/nested.json", "nested_v2.json")
    assert nested_ren["new_path"] == "sub/nested_v2.json"
    assert (sub / "nested_v2.json").exists()

    # Conflict does not overwrite target.
    with pytest.raises(FileExistsError):
        assets.rename_workflow_sync("qwen2.1_fast.json", "other")
    assert (wf_dir / "qwen2.1_fast.json").exists() and (wf_dir / "other.json").exists()

    # Traversal / illegal names rejected.
    for bad in ("../escape.json", "a\\b.json", ".hidden.json", "qwen2.1_fast.txt"):
        with pytest.raises(ValueError):
            assets.resolve_workflow_path(bad)
    with pytest.raises(FileNotFoundError):
        assets.resolve_workflow_path("missing/b.json")
    with pytest.raises(ValueError):
        assets.rename_workflow_sync("qwen2.1_fast.json", "../evil.json")
    with pytest.raises(FileNotFoundError):
        assets.rename_workflow_sync("missing.json", "x.json")


def test_workflows_upload_save_and_trash_restore(asset_env):
    assets, _base, _out_dir, _in_dir = asset_env
    wf_dir = assets.WORKFLOWS_DIR

    # Upload valid JSON workflow (auto-renames on duplicate instead of overwriting).
    payload = json.dumps({"nodes": [{"id": 1, "type": "UNETLoader"}]}).encode("utf-8")
    up1 = assets.upload_workflow_sync("demo.json", payload, "custom")
    assert up1["ok"] and up1["item"]["path"] == "custom/demo.json" and up1["item"]["renamed"] is False
    up2 = assets.upload_workflow_sync("demo.json", payload, "custom")
    assert up2["ok"] and up2["item"]["path"] == "custom/demo_1.json" and up2["item"]["renamed"] is True

    # Invalid JSON / non-dict / non-.json rejected.
    with pytest.raises(ValueError):
        assets.upload_workflow_sync("bad.json", b"{not valid json", "")
    with pytest.raises(ValueError):
        assets.upload_workflow_sync("arr.json", b"[1, 2, 3]", "")
    with pytest.raises(ValueError):
        assets.upload_workflow_sync("bad.txt", b"{}", "")
    with pytest.raises(ValueError):
        assets.upload_workflow_sync("demo.json", b"{}", "../escape")

    # Edit / save workflow content atomically.
    updated = json.dumps({"nodes": [{"id": 1}, {"id": 2}, {"id": 3}]}, indent=2)
    saved = assets.save_workflow_sync("custom/demo.json", updated)
    assert saved["ok"] and saved["item"]["node_count"] == 3
    with pytest.raises(ValueError):
        assets.save_workflow_sync("custom/demo.json", "{broken")

    # Delete moves to shared trash and restore puts it back into workflows/.
    del_res = assets.delete_workflows_sync(["custom/demo.json"])
    assert del_res["ok"] and del_res["deleted"][0]["scope"] == "workflows"
    assert not (wf_dir / "custom" / "demo.json").exists()
    trash = assets.list_trash_sync()
    assert trash["count"] == 1 and trash["items"][0]["media_type"] == "workflow"
    tid = trash["items"][0]["trash_id"]

    restored = assets.restore_trash_sync([tid])
    assert restored["ok"] and restored["restored"][0]["scope"] == "workflows"
    assert restored["restored"][0]["path"] == "custom/demo.json"
    assert (wf_dir / "custom" / "demo.json").exists()