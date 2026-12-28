"""ComfyUI input/output media asset and workflow management for AI Console.

Features:
- multipart upload into ``input/`` (pure-Python parser, no python-multipart);
- copy ``output/`` images back into ``input/``;
- pure-Python PNG ``tEXt``/``iTXt``/``zTXt`` prompt/workflow metadata and MP4
  ``moov``/``mvhd``/``tkhd`` duration/resolution parsing;
- safe recycle bin (default delete moves files to ``ComfyUI/.ai-console-trash/``
  with an index; restore / purge / 7-day expiration);
- streaming ZIP via temporary file (no full BytesIO buffering).
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import struct
import tempfile
import time
import uuid
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from typing import Any, Literal
from urllib.parse import urlencode

import config

AssetScope = Literal["output", "input", "trash"]

COMFY_BASE = config.COMFY_BASE_DIR
BASE_DIRS: dict[str, Path] = {
    "output": COMFY_BASE / "output",
    "input": COMFY_BASE / "input",
}
WORKFLOWS_DIR = COMFY_BASE / "user" / "default" / "workflows"
TRASH_DIR = COMFY_BASE / ".ai-console-trash"
TRASH_INDEX = TRASH_DIR / "index.json"
TRASH_RETENTION_S = 7 * 24 * 3600

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
VIDEO_EXTS = {".mp4", ".webm", ".mov"}
ALLOWED_EXTS = IMAGE_EXTS | VIDEO_EXTS
PROTECTED_FILES: set[tuple[str, str]] = {("input", "example.png")}
MAX_ZIP_BYTES = 256 * 1024 * 1024
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_WORKFLOW_BYTES = 16 * 1024 * 1024


# ---------------------------------------------------------------------------
# Image / video metadata (pure Python)
# ---------------------------------------------------------------------------
def _read_image_size(path: Path) -> tuple[int | None, int | None]:
    """Read width and height from common image headers without external deps."""
    try:
        with path.open("rb") as fh:
            hdr = fh.read(65536)
        if len(hdr) < 16:
            return None, None
        if hdr[:8] == b"\x89PNG\r\n\x1a\n" and len(hdr) >= 24 and hdr[12:16] == b"IHDR":
            return struct.unpack(">II", hdr[16:24])
        if hdr[:6] in (b"GIF87a", b"GIF89a"):
            return struct.unpack("<HH", hdr[6:10])
        if hdr[:2] == b"BM" and len(hdr) >= 26:
            w, h = struct.unpack("<ii", hdr[18:26])
            return abs(w), abs(h)
        if hdr[:4] == b"RIFF" and hdr[8:12] == b"WEBP" and len(hdr) >= 30:
            chunk = hdr[12:16]
            if chunk == b"VP8 " and len(hdr) >= 30:
                w = struct.unpack("<H", hdr[26:28])[0] & 0x3FFF
                h = struct.unpack("<H", hdr[28:30])[0] & 0x3FFF
                return w, h
            if chunk == b"VP8L" and len(hdr) >= 25:
                bits = struct.unpack("<I", hdr[21:25])[0]
                return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
            if chunk == b"VP8X" and len(hdr) >= 30:
                w = int.from_bytes(hdr[24:27], "little") + 1
                h = int.from_bytes(hdr[27:30], "little") + 1
                return w, h
        if hdr[:2] == b"\xff\xd8":
            idx = 2
            n = len(hdr)
            while idx + 4 <= n:
                if hdr[idx] != 0xFF:
                    idx += 1
                    continue
                while idx < n and hdr[idx] == 0xFF:
                    idx += 1
                if idx >= n:
                    break
                marker = hdr[idx]
                idx += 1
                if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                    continue
                if idx + 2 > n:
                    break
                seg_len = struct.unpack(">H", hdr[idx:idx + 2])[0]
                if seg_len < 2:
                    break
                if marker in (
                    0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                    0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
                ):
                    if idx + 7 <= n:
                        h, w = struct.unpack(">HH", hdr[idx + 3:idx + 7])
                        return w, h
                    break
                idx += seg_len
    except Exception:
        pass
    return None, None


def _read_mp4_metadata(path: Path) -> dict[str, Any] | None:
    """Parse MP4 duration and resolution from ``moov``/``mvhd``/``tkhd`` atoms."""
    try:
        file_size = path.stat().st_size
        with path.open("rb") as fh:
            def find_box(start: int, end: int, name: bytes) -> tuple[int, int] | None:
                pos = start
                while pos + 8 <= end:
                    fh.seek(pos)
                    hdr = fh.read(8)
                    if len(hdr) < 8:
                        break
                    size, typ = struct.unpack(">I4s", hdr)
                    hdr_len = 8
                    if size == 1:
                        ext = fh.read(8)
                        if len(ext) < 8:
                            break
                        size = struct.unpack(">Q", ext)[0]
                        hdr_len = 16
                    elif size == 0:
                        size = end - pos
                    if size < hdr_len:
                        break
                    if typ == name:
                        return pos + hdr_len, pos + size
                    pos += size
                return None

            moov = find_box(0, file_size, b"moov")
            if not moov:
                return None
            ms, me = moov
            meta: dict[str, Any] = {"duration_s": None, "width": None, "height": None}

            mvhd = find_box(ms, me, b"mvhd")
            if mvhd:
                s, _e = mvhd
                fh.seek(s)
                ver = fh.read(1)[0]
                fh.read(3)  # flags
                if ver == 1:
                    fh.read(16)
                    ts, dur = struct.unpack(">IQ", fh.read(12))
                else:
                    fh.read(8)
                    ts, dur = struct.unpack(">II", fh.read(8))
                if ts:
                    meta["duration_s"] = round(dur / ts, 2)

            trak = find_box(ms, me, b"trak")
            while trak and (meta["width"] is None or meta["height"] is None):
                ts_, te_ = trak
                tkhd = find_box(ts_, te_, b"tkhd")
                if tkhd:
                    s, _e = tkhd
                    fh.seek(s)
                    ver = fh.read(1)[0]
                    fh.read(3)
                    if ver == 1:
                        fh.seek(s + 4 + 84)
                    else:
                        fh.seek(s + 4 + 72)
                    w_raw, h_raw = struct.unpack(">II", fh.read(8))
                    w = w_raw >> 16
                    h = h_raw >> 16
                    if w and h:
                        meta["width"], meta["height"] = w, h
                # next trak
                nxt = find_box(te_, me, b"trak")
                trak = nxt
            return meta
    except Exception:
        return None


def _read_png_text_chunks(path: Path) -> dict[str, str]:
    """Read PNG tEXt / iTXt / zTXt chunks into a keyword -> text mapping."""
    out: dict[str, str] = {}
    try:
        with path.open("rb") as fh:
            if fh.read(8) != b"\x89PNG\r\n\x1a\n":
                return out
            while True:
                hdr = fh.read(8)
                if len(hdr) < 8:
                    break
                length, ctype = struct.unpack(">I4s", hdr)
                if ctype in (b"tEXt", b"iTXt", b"zTXt"):
                    data = fh.read(length)
                    fh.read(4)  # CRC
                    try:
                        if ctype == b"tEXt":
                            key, _, val = data.partition(b"\x00")
                            out[key.decode("latin-1", "replace")] = val.decode("latin-1", "replace")
                        elif ctype == b"zTXt":
                            key, rest = data.split(b"\x00", 1)
                            if rest[:1] == b"\x00":
                                out[key.decode("latin-1", "replace")] = zlib.decompress(rest[1:]).decode("latin-1", "replace")
                        else:  # iTXt
                            key, rest = data.split(b"\x00", 1)
                            comp_flag = rest[0]
                            # rest[1] = compression method, rest[2:] = lang\0translated\0text
                            rest2 = rest[2:]
                            _lang, _, rest3 = rest2.partition(b"\x00")
                            _trans, _, text = rest3.partition(b"\x00")
                            if comp_flag == 1:
                                text_val = zlib.decompress(text).decode("utf-8", "replace")
                            else:
                                text_val = text.decode("utf-8", "replace")
                            out[key.decode("latin-1", "replace")] = text_val
                    except Exception:
                        pass
                else:
                    if ctype == b"IEND":
                        break
                    fh.seek(length + 4, 1)
    except Exception:
        pass
    return out


def _try_json(text: str | None) -> Any:
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        return None


def _summarize_prompt(prompt: Any) -> dict[str, Any] | None:
    """Extract positive/negative prompt, model, seed, steps, cfg, sampler."""
    if not isinstance(prompt, dict):
        return None
    positives: list[str] = []
    negatives: list[str] = []
    models: list[str] = []
    seeds: list[int] = []
    steps: list[int] = []
    cfgs: list[float] = []
    samplers: list[str] = []
    schedulers: list[str] = []
    model_keys = (
        "ckpt_name", "unet_name", "model_name", "lora_name", "clip_name", "vae_name",
        "dual_clip_name", "text_encoder_name", "control_net_name", "upscale_model",
        "clip_name1", "clip_name2",
    )
    for node in prompt.values():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
        meta = node.get("_meta") if isinstance(node.get("_meta"), dict) else {}
        title = str(meta.get("title") or "")
        for key in model_keys:
            v = inputs.get(key)
            if isinstance(v, str) and v.strip() and v.strip() not in models:
                models.append(v.strip())
        for key in ("seed", "noise_seed"):
            v = inputs.get(key)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and int(v) not in seeds:
                seeds.append(int(v))
        v = inputs.get("steps")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            if int(v) not in steps:
                steps.append(int(v))
        v = inputs.get("cfg")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            fv = round(float(v), 2)
            if fv not in cfgs:
                cfgs.append(fv)
        for key, dest in (("sampler_name", samplers), ("scheduler", schedulers)):
            v = inputs.get(key)
            if isinstance(v, str) and v.strip() and v.strip() not in dest:
                dest.append(v.strip())
        for key in ("text", "prompt"):
            v = inputs.get(key)
            if not (isinstance(v, str) and v.strip()):
                continue
            t = v.strip()
            low_title = title.lower()
            low_text = t.lower()[:200]
            if "negative" in low_title or "neg" in low_title or "负" in title:
                negatives.append(t)
            elif "positive" in low_title or "pos" in low_title or "正" in title:
                positives.append(t)
            elif any(k in low_text for k in (
                "blurry", "low quality", "watermark", "worst quality", "deformed", "bad anatomy",
            )) and not negatives:
                negatives.append(t)
            else:
                positives.append(t)

    def _dedupe(lst: list) -> list:
        seen = []
        for x in lst:
            if x not in seen:
                seen.append(x)
        return seen

    positives = _dedupe(positives)
    negatives = _dedupe(negatives)
    return {
        "positive": positives[0] if positives else None,
        "positive_all": positives[:6],
        "negative": negatives[0] if negatives else None,
        "negative_all": negatives[:6],
        "models": models[:8],
        "seed": seeds[0] if seeds else None,
        "steps": steps[0] if steps else None,
        "cfg": cfgs[0] if cfgs else None,
        "sampler": samplers[0] if samplers else None,
        "scheduler": schedulers[0] if schedulers else None,
    }


# ---------------------------------------------------------------------------
# Path validation
# ---------------------------------------------------------------------------
def _validate_rel_path(rel_path: str, allowed_exts: set[str] | None = None) -> tuple[str, PurePosixPath]:
    if not rel_path or "\x00" in rel_path or "\\" in rel_path or rel_path.startswith("/"):
        raise ValueError("非法文件路径")
    posix = PurePosixPath(rel_path)
    parts = posix.parts
    if not parts or any(part in ("", ".", "..") or part.startswith(".") for part in parts):
        raise ValueError("非法文件路径")
    if allowed_exts is not None and posix.suffix.lower() not in allowed_exts:
        raise ValueError("仅支持常见图片/视频文件 (.png/.jpg/.webp/.mp4/.webm)")
    return posix.as_posix(), posix


def resolve_asset_path(scope: str, rel_path: str) -> tuple[Path, str]:
    """Validate and resolve a relative image path safely inside output/ or input/."""
    if scope not in BASE_DIRS:
        raise ValueError(f"非法目录作用域: {scope}")
    norm_rel, _posix = _validate_rel_path(rel_path, ALLOWED_EXTS)
    root = BASE_DIRS[scope].resolve()
    target = (root / norm_rel).resolve()
    if target == root or not target.is_relative_to(root):
        raise ValueError("路径越界被拒绝")
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"文件不存在: {scope}/{norm_rel}")
    return target, norm_rel


def _unique_destination(directory: Path, filename: str) -> Path:
    """Return a non-existing path in ``directory``, adding ``_1``/``_2`` suffixes."""
    candidate = directory / filename
    if not candidate.exists():
        return candidate
    stem = Path(filename).stem
    suffix = Path(filename).suffix
    for i in range(1, 10000):
        candidate = directory / f"{stem}_{i}{suffix}"
        if not candidate.exists():
            return candidate
    raise ValueError("无法生成唯一的文件名")


def sanitize_filename(filename: str) -> str:
    """Return a safe basename (no separators, no leading dot, no control chars)."""
    name = (filename or "").replace("\\", "/").split("/")[-1].strip()
    name = "".join(ch for ch in name if ord(ch) >= 32 and ch not in '<>:"|?*')
    if not name or name in (".", "..") or name.startswith("."):
        raise ValueError("非法文件名")
    return name


def _item_from_path(
    scope: str, root: Path, resolved: Path, *, preview_prefix: str = "/api/assets/file"
) -> dict[str, Any]:
    rel = resolved.relative_to(root).as_posix()
    st = resolved.stat()
    ext = resolved.suffix.lower()
    media_type = "video" if ext in VIDEO_EXTS else "image"
    if media_type == "image":
        w, h = _read_image_size(resolved)
        duration_s = None
    else:
        mp4 = _read_mp4_metadata(resolved) or {}
        w, h = mp4.get("width"), mp4.get("height")
        duration_s = mp4.get("duration_s")
    protected = (scope, rel) in PROTECTED_FILES
    folder = PurePosixPath(rel).parent.as_posix()
    folder = "" if folder == "." else folder
    return {
        "scope": scope,
        "path": rel,
        "name": resolved.name,
        "folder": folder,
        "media_type": media_type,
        "ext": ext.lstrip(".").upper(),
        "size_bytes": st.st_size,
        "width": w,
        "height": h,
        "duration_s": duration_s,
        "mtime": int(st.st_mtime),
        "protected": protected,
        "preview_url": f"{preview_prefix}?{urlencode({'scope': scope, 'path': rel})}",
        "download_url": f"{preview_prefix}?{urlencode({'scope': scope, 'path': rel, 'download': 1})}",
    }


def _scan_scope(scope: str) -> tuple[list[dict[str, Any]], int]:
    root = BASE_DIRS[scope]
    if not root.is_dir():
        return [], 0

    resolved_root = root.resolve()
    items: list[dict[str, Any]] = []
    total_bytes = 0

    for dirpath, dirnames, filenames in os.walk(resolved_root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        cur = Path(dirpath)
        for fname in sorted(filenames):
            if fname.startswith("."):
                continue
            full = cur / fname
            if full.is_symlink() or not full.is_file():
                continue
            ext = full.suffix.lower()
            if ext not in ALLOWED_EXTS:
                continue
            resolved = full.resolve()
            if not resolved.is_relative_to(resolved_root):
                continue
            item = _item_from_path(scope, resolved_root, resolved)
            total_bytes += item["size_bytes"]
            items.append(item)

    return items, total_bytes


def list_assets_sync(scope: Literal["all", "output", "input"] = "all", query: str = "") -> dict[str, Any]:
    out_items, out_bytes = _scan_scope("output")
    in_items, in_bytes = _scan_scope("input")

    if scope == "output":
        selected = out_items
    elif scope == "input":
        selected = in_items
    else:
        selected = out_items + in_items

    q = query.strip().lower()
    if q:
        selected = [
            it for it in selected
            if q in it["name"].lower() or q in it["path"].lower() or q in it["scope"]
        ]

    selected.sort(key=lambda it: (it["mtime"], it["path"]), reverse=True)
    try:
        trash_count = len(_prune_expired_trash())
    except Exception:
        trash_count = 0

    return {
        "scope": scope,
        "query": query,
        "items": selected,
        "counts": {
            "output": len(out_items),
            "input": len(in_items),
            "total": len(out_items) + len(in_items),
            "trash": trash_count,
        },
        "sizes": {
            "output_bytes": out_bytes,
            "input_bytes": in_bytes,
            "total_bytes": out_bytes + in_bytes,
        },
    }


# ---------------------------------------------------------------------------
# Recycle bin (trash)
# ---------------------------------------------------------------------------
def _trash_load() -> list[dict[str, Any]]:
    try:
        if TRASH_INDEX.is_file():
            data = json.loads(TRASH_INDEX.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [x for x in data if isinstance(x, dict)]
    except Exception:
        pass
    return []


def _trash_save(items: list[dict[str, Any]]) -> None:
    TRASH_DIR.mkdir(parents=True, exist_ok=True)
    tmp = TRASH_INDEX.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, TRASH_INDEX)


def _trash_entry_path(entry: dict[str, Any]) -> Path | None:
    fname = entry.get("file")
    if not isinstance(fname, str) or not fname or "/" in fname or "\\" in fname or fname.startswith("."):
        return None
    root = TRASH_DIR.resolve()
    path = (root / fname).resolve()
    if not path.is_relative_to(root):
        return None
    return path


def _prune_expired_trash(now: float | None = None) -> list[dict[str, Any]]:
    now = now or time.time()
    items = _trash_load()
    kept: list[dict[str, Any]] = []
    changed = False
    readonly = bool(config.READONLY)
    for entry in items:
        deleted_at = float(entry.get("deleted_at") or 0)
        if deleted_at and now - deleted_at > TRASH_RETENTION_S:
            if not readonly:
                path = _trash_entry_path(entry)
                try:
                    if path and path.exists():
                        path.unlink()
                except OSError:
                    pass
                changed = True
            continue
        kept.append(entry)
    if changed and not readonly:
        _trash_save(kept)
    return kept


def list_trash_sync() -> dict[str, Any]:
    items = _prune_expired_trash()
    out: list[dict[str, Any]] = []
    total = 0
    for entry in sorted(items, key=lambda e: float(e.get("deleted_at") or 0), reverse=True):
        size = int(entry.get("size_bytes") or 0)
        total += size
        tid = entry.get("trash_id") or ""
        out.append({
            "trash_id": tid,
            "scope": entry.get("scope"),
            "path": entry.get("path"),
            "name": entry.get("name"),
            "size_bytes": size,
            "deleted_at": entry.get("deleted_at"),
            "media_type": entry.get("media_type") or "image",
            "ext": entry.get("ext"),
            "width": entry.get("width"),
            "height": entry.get("height"),
            "duration_s": entry.get("duration_s"),
            "node_count": entry.get("node_count"),
            "preview_url": f"/api/assets/trash/file?{urlencode({'trash_id': tid})}",
            "download_url": f"/api/assets/trash/file?{urlencode({'trash_id': tid, 'download': 1})}",
        })
    return {"items": out, "count": len(out), "total_bytes": total}


def resolve_trash_file(trash_id: str) -> tuple[Path, dict[str, Any]]:
    if not trash_id or not re.fullmatch(r"[a-f0-9]{8,64}", trash_id):
        raise ValueError("非法回收站 ID")
    for entry in _prune_expired_trash():
        if entry.get("trash_id") == trash_id:
            path = _trash_entry_path(entry)
            if path is None:
                raise ValueError("回收站索引损坏")
            if not path.exists() or not path.is_file():
                raise FileNotFoundError("回收站文件不存在")
            return path, entry
    raise FileNotFoundError("回收站项目不存在或已过期")


def delete_assets_sync(refs: list[tuple[str, str]]) -> dict[str, Any]:
    """Move assets into the recycle bin (default, reversible).

    Returns ``deleted`` entries (scope/path/trash_id) for API/UI compatibility.
    """
    seen: set[tuple[str, str]] = set()
    deleted: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    trashed_bytes = 0
    removed: list[dict[str, Any]] = []

    index = _prune_expired_trash()
    TRASH_DIR.mkdir(parents=True, exist_ok=True)

    for raw_scope, raw_path in refs:
        try:
            target, norm_rel = resolve_asset_path(raw_scope, raw_path)
        except (ValueError, FileNotFoundError) as exc:
            errors.append({"scope": raw_scope, "path": raw_path, "error": str(exc)})
            continue

        key = (raw_scope, norm_rel)
        if key in seen:
            continue
        seen.add(key)

        if key in PROTECTED_FILES:
            errors.append({
                "scope": raw_scope,
                "path": norm_rel,
                "error": f"{norm_rel} 为工作流默认占位图，已保护不可删除",
            })
            continue

        try:
            size = target.stat().st_size
            ext = target.suffix.lower()
            media_type = "video" if ext in VIDEO_EXTS else "image"
            item_meta = _item_from_path(raw_scope, BASE_DIRS[raw_scope].resolve(), target)
            trash_id = uuid.uuid4().hex[:16]
            fname = f"{trash_id}{ext}"
            dest = TRASH_DIR / fname
            if dest.exists():
                fname = f"{trash_id}_{uuid.uuid4().hex[:4]}{ext}"
                dest = TRASH_DIR / fname
            source = Path(target)
            try:
                source.replace(dest)
            except OSError:
                shutil.move(str(source), str(dest))
            index.append({
                "trash_id": trash_id,
                "scope": raw_scope,
                "path": norm_rel,
                "name": target.name,
                "size_bytes": size,
                "deleted_at": time.time(),
                "file": fname,
                "media_type": media_type,
                "ext": item_meta["ext"],
                "width": item_meta.get("width"),
                "height": item_meta.get("height"),
                "duration_s": item_meta.get("duration_s"),
            })
            trashed_bytes += size
            entry = {"scope": raw_scope, "path": norm_rel, "name": target.name, "size_bytes": size, "trash_id": trash_id}
            deleted.append(entry)
            removed.append(entry)
        except OSError as exc:
            errors.append({"scope": raw_scope, "path": norm_rel, "error": str(exc)})

    if removed:
        _trash_save(index)

    return {
        "ok": len(deleted) > 0,
        "deleted": deleted,
        "trashed_bytes": trashed_bytes,
        "freed_bytes": 0,
        "errors": errors,
    }


def restore_trash_sync(trash_ids: list[str]) -> dict[str, Any]:
    """Restore trash entries to their original scope/path (auto-renaming on conflict)."""
    items = _prune_expired_trash()
    by_id = {e.get("trash_id"): e for e in items}
    restored: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    remaining: list[dict[str, Any]] = []
    used_ids: set[str] = set()

    for tid in trash_ids:
        entry = by_id.get(tid)
        if entry is None:
            errors.append({"trash_id": tid, "error": "回收站项目不存在"})
            continue
        src = _trash_entry_path(entry)
        if src is None or not src.exists():
            errors.append({"trash_id": tid, "error": "回收站文件丢失"})
            used_ids.add(tid)
            continue
        scope = entry.get("scope")
        rel = entry.get("path") or ""
        try:
            if scope == "workflows":
                norm_rel, _posix = _validate_rel_path(rel, {".json"})
                root = _workflows_root().resolve()
            elif scope in BASE_DIRS:
                norm_rel, _posix = _validate_rel_path(rel, ALLOWED_EXTS)
                root = BASE_DIRS[scope].resolve()
            else:
                raise ValueError("非法目录作用域")
            dest = (root / norm_rel).resolve()
            if not dest.is_relative_to(root):
                raise ValueError("路径越界被拒绝")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest = _unique_destination(dest.parent, dest.name)
            try:
                shutil.move(str(src), str(dest))
            except OSError:
                os.replace(src, dest)
            new_rel = dest.relative_to(root).as_posix()
            restored.append({
                "trash_id": tid,
                "scope": scope,
                "path": new_rel,
                "name": dest.name,
                "size_bytes": float(entry.get("size_bytes") or 0),
                "renamed": new_rel != norm_rel,
            })
            used_ids.add(tid)
        except (ValueError, OSError) as exc:
            errors.append({"trash_id": tid, "error": str(exc)})

    remaining = [e for e in items if e.get("trash_id") not in used_ids]
    if restored:
        _trash_save(remaining)
    return {"ok": bool(restored), "restored": restored, "errors": errors}


def purge_trash_sync(trash_ids: list[str] | None = None, purge_all: bool = False) -> dict[str, Any]:
    """Permanently delete selected trash entries (or the whole bin)."""
    items = _prune_expired_trash()
    purged: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    freed = 0
    if purge_all:
        targets = list(items)
    else:
        wanted = set(trash_ids or [])
        targets = [e for e in items if e.get("trash_id") in wanted]
        missing = wanted - {e.get("trash_id") for e in targets}
        for tid in missing:
            errors.append({"trash_id": tid, "error": "回收站项目不存在"})

    used_ids: set[str] = set()
    for entry in targets:
        tid = entry.get("trash_id")
        path = _trash_entry_path(entry)
        try:
            if path and path.exists():
                size = path.stat().st_size
                path.unlink()
                freed += size
            purged.append({"trash_id": tid, "scope": entry.get("scope"), "path": entry.get("path")})
            used_ids.add(tid)
        except OSError as exc:
            errors.append({"trash_id": tid, "error": str(exc)})

    if purged:
        _trash_save([e for e in items if e.get("trash_id") not in used_ids])
    return {"ok": bool(purged), "purged": purged, "freed_bytes": freed, "errors": errors}


# ---------------------------------------------------------------------------
# Upload + to-input
# ---------------------------------------------------------------------------
def parse_multipart_form(body: bytes, content_type: str) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Minimal multipart/form-data parser (no python-multipart dependency)."""
    m = re.search(r'boundary=(?:"([^"]+)"|([^;\s]+))', content_type or "")
    if not m:
        raise ValueError("缺少 multipart boundary")
    boundary = (m.group(1) or m.group(2)).encode("latin-1")
    delim = b"--" + boundary
    fields: dict[str, str] = {}
    files: list[dict[str, Any]] = []
    parts = body.split(delim)
    for raw in parts[1:]:
        if raw.startswith(b"--"):
            break
        if raw.startswith(b"\r\n"):
            raw = raw[2:]
        if raw.endswith(b"\r\n"):
            raw = raw[:-2]
        if b"\r\n\r\n" not in raw:
            continue
        head, data = raw.split(b"\r\n\r\n", 1)
        headers: dict[str, str] = {}
        for line in head.split(b"\r\n"):
            if b":" in line:
                k, _, v = line.partition(b":")
                headers[k.decode("latin-1").strip().lower()] = v.decode("utf-8", "replace").strip()
        disp = headers.get("content-disposition", "")
        name_m = re.search(r'name="([^"]*)"', disp)
        if not name_m:
            continue
        name = name_m.group(1)
        fn_m = re.search(r'filename="([^"]*)"', disp)
        if fn_m is not None:
            files.append({
                "name": name,
                "filename": fn_m.group(1),
                "content_type": headers.get("content-type", "application/octet-stream"),
                "data": data,
            })
        else:
            fields[name] = data.decode("utf-8", "replace")
    return fields, files


def upload_assets_sync(filename: str, content: bytes, subdir: str = "") -> dict[str, Any]:
    """Save an uploaded reference asset into ``input/`` (never overwrites)."""
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValueError(f"单个文件超过 {MAX_UPLOAD_BYTES // (1024 * 1024)} MiB 限制")
    if not content:
        raise ValueError("空文件")
    safe_name = sanitize_filename(filename)
    if Path(safe_name).suffix.lower() not in ALLOWED_EXTS:
        raise ValueError("仅支持常见图片/视频文件 (.png/.jpg/.webp/.mp4/.webm)")
    sub = (subdir or "").strip().strip("/")
    rel_dir = ""
    if sub:
        norm_sub, _posix = _validate_rel_path(sub + "/placeholder.png", None)
        rel_dir = str(PurePosixPath(norm_sub).parent)
        if rel_dir == ".":
            rel_dir = ""
    root = BASE_DIRS["input"].resolve()
    root.mkdir(parents=True, exist_ok=True)
    target_dir = (root / rel_dir).resolve() if rel_dir else root
    if not target_dir.is_relative_to(root):
        raise ValueError("路径越界被拒绝")
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = _unique_destination(target_dir, safe_name)
    try:
        with dest.open("xb") as fh:
            fh.write(content)
    except FileExistsError:
        dest = _unique_destination(target_dir, safe_name)
        with dest.open("xb") as fh:
            fh.write(content)
    item = _item_from_path("input", root, dest.resolve())
    item["renamed"] = dest.name != safe_name
    return {"ok": True, "item": item}


def to_input_sync(refs: list[tuple[str, str]]) -> dict[str, Any]:
    """Copy selected output images into ``input/`` (auto-renamed on conflict)."""
    copied: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    input_root = BASE_DIRS["input"].resolve()
    input_root.mkdir(parents=True, exist_ok=True)
    for raw_scope, raw_path in refs:
        try:
            target, norm_rel = resolve_asset_path(raw_scope, raw_path)
        except (ValueError, FileNotFoundError) as exc:
            errors.append({"scope": raw_scope, "path": raw_path, "error": str(exc)})
            continue
        key = (raw_scope, norm_rel)
        if key in seen:
            continue
        seen.add(key)
        if raw_scope != "output":
            errors.append({"scope": raw_scope, "path": raw_path, "error": "仅支持将 output/ 中的图片复制到 input/"})
            continue
        if target.suffix.lower() not in IMAGE_EXTS:
            errors.append({"scope": raw_scope, "path": raw_path, "error": "仅支持图片文件复制到 input/"})
            continue
        try:
            dest = (input_root / norm_rel).resolve()
            if not dest.is_relative_to(input_root):
                raise ValueError("路径越界被拒绝")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest = _unique_destination(dest.parent, dest.name)
            shutil.copy2(target, dest)
            item = _item_from_path("input", input_root, dest.resolve())
            item["source"] = {"scope": raw_scope, "path": norm_rel}
            item["renamed"] = dest.name != PurePosixPath(norm_rel).name
            copied.append(item)
        except (ValueError, OSError) as exc:
            errors.append({"scope": raw_scope, "path": raw_path, "error": str(exc)})
    return {"ok": bool(copied), "copied": copied, "errors": errors}


# ---------------------------------------------------------------------------
# Asset metadata endpoint
# ---------------------------------------------------------------------------
def read_asset_metadata_sync(scope: str, path: str) -> dict[str, Any]:
    target, norm_rel = resolve_asset_path(scope, path)
    ext = target.suffix.lower()
    base = {"scope": scope, "path": norm_rel, "name": target.name, "ext": ext.lstrip(".").upper()}
    if ext == ".png":
        chunks = _read_png_text_chunks(target)
        prompt = _try_json(chunks.get("prompt"))
        workflow = _try_json(chunks.get("workflow"))
        summary = _summarize_prompt(prompt)
        w, h = _read_image_size(target)
        return {
            **base,
            "media_type": "image",
            "width": w,
            "height": h,
            "prompt": prompt,
            "workflow": workflow,
            "summary": summary,
            "chunk_keys": sorted(chunks.keys()),
            "has_metadata": bool(prompt or workflow),
        }
    if ext in VIDEO_EXTS:
        mp4 = _read_mp4_metadata(target) or {}
        return {
            **base,
            "media_type": "video",
            "width": mp4.get("width"),
            "height": mp4.get("height"),
            "duration_s": mp4.get("duration_s"),
            "prompt": None,
            "workflow": None,
            "summary": None,
            "has_metadata": False,
        }
    w, h = _read_image_size(target)
    return {
        **base,
        "media_type": "image",
        "width": w,
        "height": h,
        "prompt": None,
        "workflow": None,
        "summary": None,
        "has_metadata": False,
    }


# ---------------------------------------------------------------------------
# ZIP download
# ---------------------------------------------------------------------------
def build_zip_to_tempfile_sync(refs: list[tuple[str, str]]) -> tuple[Path, int]:
    """Write selected assets to a temporary ZIP file (streamed by FileResponse)."""
    seen: set[tuple[str, str]] = set()
    total_size = 0
    file_count = 0
    fd, tmp_name = tempfile.mkstemp(prefix="ai-console-assets-", suffix=".zip")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with zipfile.ZipFile(tmp_path, mode="w", compression=zipfile.ZIP_STORED) as zf:
            for raw_scope, raw_path in refs:
                target, norm_rel = resolve_asset_path(raw_scope, raw_path)
                key = (raw_scope, norm_rel)
                if key in seen:
                    continue
                seen.add(key)
                size = target.stat().st_size
                if total_size + size > MAX_ZIP_BYTES:
                    raise ValueError("打包总大小超过 256 MiB 限制，请分批下载")
                total_size += size
                zf.write(target, arcname=f"{raw_scope}/{norm_rel}")
                file_count += 1
        if file_count == 0:
            raise ValueError("没有可打包的有效媒体文件")
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return tmp_path, file_count


def build_zip_sync(refs: list[tuple[str, str]]) -> tuple[bytes, int]:
    """Backward-compatible bytes builder (prefer build_zip_to_tempfile_sync)."""
    tmp_path, count = build_zip_to_tempfile_sync(refs)
    try:
        return tmp_path.read_bytes(), count
    finally:
        tmp_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# ComfyUI workflows management (list / download / rename)
# ---------------------------------------------------------------------------
def _workflows_root() -> Path:
    return WORKFLOWS_DIR


def resolve_workflow_path(rel_path: str) -> tuple[Path, str]:
    """Validate and resolve a workflow JSON path safely inside WORKFLOWS_DIR."""
    norm_rel, posix = _validate_rel_path(rel_path, None)
    if posix.suffix.lower() != ".json":
        raise ValueError("仅支持 .json 工作流文件")
    root = _workflows_root().resolve()
    target = (root / norm_rel).resolve()
    if target == root or not target.is_relative_to(root):
        raise ValueError("路径越界被拒绝")
    if target.is_symlink() or not target.exists() or not target.is_file():
        raise FileNotFoundError(f"工作流不存在: {norm_rel}")
    return target, norm_rel


def _read_workflow_node_count(path: Path) -> int | None:
    try:
        obj = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return None
    if isinstance(obj, dict):
        nodes = obj.get("nodes")
        if isinstance(nodes, list):
            return len(nodes)
        # API prompt format: dict of node_id -> {"class_type": ...}
        api_nodes = [v for v in obj.values() if isinstance(v, dict) and "class_type" in v]
        if api_nodes:
            return len(api_nodes)
    return None


def _workflow_item(root: Path, resolved: Path) -> dict[str, Any]:
    rel = resolved.relative_to(root).as_posix()
    st = resolved.stat()
    folder = PurePosixPath(rel).parent.as_posix()
    folder = "" if folder == "." else folder
    stem = resolved.name[:-5] if resolved.name.lower().endswith(".json") else resolved.stem
    return {
        "path": rel,
        "name": resolved.name,
        "stem": stem,
        "folder": folder,
        "size_bytes": st.st_size,
        "mtime": int(st.st_mtime),
        "node_count": _read_workflow_node_count(resolved),
        "download_url": f"/api/workflows/file?{urlencode({'path': rel, 'download': 1})}",
    }


def list_workflows_sync(query: str = "") -> dict[str, Any]:
    root_dir = _workflows_root()
    if not root_dir.is_dir():
        return {"items": [], "count": 0, "total_bytes": 0}
    resolved_root = root_dir.resolve()
    items: list[dict[str, Any]] = []
    total_bytes = 0
    for dirpath, dirnames, filenames in os.walk(resolved_root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        cur = Path(dirpath)
        for fname in sorted(filenames):
            if fname.startswith(".") or not fname.lower().endswith(".json"):
                continue
            full = cur / fname
            if full.is_symlink() or not full.is_file():
                continue
            resolved = full.resolve()
            if not resolved.is_relative_to(resolved_root):
                continue
            item = _workflow_item(resolved_root, resolved)
            total_bytes += item["size_bytes"]
            items.append(item)

    q = query.strip().lower()
    if q:
        items = [it for it in items if q in it["name"].lower() or q in it["path"].lower()]
    items.sort(key=lambda it: it["path"].lower())
    return {"items": items, "count": len(items), "total_bytes": total_bytes}


def rename_workflow_sync(old_path: str, new_name: str) -> dict[str, Any]:
    """Rename a ComfyUI workflow JSON inside its current folder without overwriting."""
    src, norm_old = resolve_workflow_path(old_path)
    root = _workflows_root().resolve()

    if not new_name or "\x00" in new_name or "/" in new_name or "\\" in new_name:
        raise ValueError("新文件名不能包含路径分隔符或非法字符")
    safe_name = sanitize_filename(new_name)
    if not safe_name.lower().endswith(".json"):
        safe_name = f"{safe_name}.json"
    if safe_name == ".json" or len(safe_name) > 180:
        raise ValueError("非法工作流文件名")

    dest = (src.parent / safe_name).resolve()
    if dest == root or not dest.is_relative_to(root):
        raise ValueError("路径越界被拒绝")
    norm_new = dest.relative_to(root).as_posix()
    if norm_new == norm_old:
        return {"ok": True, "unchanged": True, "old_path": norm_old, "new_path": norm_new, "item": _workflow_item(root, src)}
    if dest.exists():
        raise FileExistsError(f"目标工作流已存在: {norm_new}")

    try:
        os.link(src, dest)
        src.unlink()
    except OSError:
        if dest.exists():
            raise FileExistsError(f"目标工作流已存在: {norm_new}")
        src.rename(dest)

    return {
        "ok": True,
        "unchanged": False,
        "old_path": norm_old,
        "new_path": norm_new,
        "item": _workflow_item(root, dest),
    }


def _validate_workflow_json(raw_text: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw_text)
    except Exception as exc:
        raise ValueError(f"工作流 JSON 格式无效: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("工作流顶层必须是 JSON 对象 ({...})")
    return parsed


def upload_workflow_sync(filename: str, content: bytes, subdir: str = "") -> dict[str, Any]:
    """Upload a ComfyUI workflow JSON into ``WORKFLOWS_DIR`` (never overwrites)."""
    if len(content) > MAX_WORKFLOW_BYTES:
        raise ValueError(f"单个工作流超过 {MAX_WORKFLOW_BYTES // (1024 * 1024)} MiB 限制")
    if not content:
        raise ValueError("空工作流文件")
    safe_name = sanitize_filename(filename)
    if not safe_name.lower().endswith(".json") or safe_name == ".json":
        raise ValueError("仅支持 .json 工作流文件")
    if len(safe_name) > 180:
        raise ValueError("非法工作流文件名")
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("工作流文件必须是 UTF-8 编码的 JSON") from exc
    _validate_workflow_json(text)

    sub = (subdir or "").strip().strip("/")
    rel_dir = ""
    if sub:
        norm_sub, _posix = _validate_rel_path(sub + "/placeholder.json", None)
        rel_dir = str(PurePosixPath(norm_sub).parent)
        if rel_dir == ".":
            rel_dir = ""
    root = _workflows_root().resolve()
    root.mkdir(parents=True, exist_ok=True)
    target_dir = (root / rel_dir).resolve() if rel_dir else root
    if not target_dir.is_relative_to(root):
        raise ValueError("路径越界被拒绝")
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = _unique_destination(target_dir, safe_name)
    try:
        with dest.open("xb") as fh:
            fh.write(content)
    except FileExistsError:
        dest = _unique_destination(target_dir, safe_name)
        with dest.open("xb") as fh:
            fh.write(content)
    item = _workflow_item(root, dest.resolve())
    item["renamed"] = dest.name != safe_name
    return {"ok": True, "item": item}


def save_workflow_sync(rel_path: str, content: str) -> dict[str, Any]:
    """Validate and atomically overwrite an existing workflow JSON file."""
    target, norm_rel = resolve_workflow_path(rel_path)
    raw = (content or "").encode("utf-8")
    if not raw.strip():
        raise ValueError("工作流内容不能为空")
    if len(raw) > MAX_WORKFLOW_BYTES:
        raise ValueError(f"工作流大小超过 {MAX_WORKFLOW_BYTES // (1024 * 1024)} MiB 限制")
    _validate_workflow_json(content)

    root = _workflows_root().resolve()
    fd, tmp_name = tempfile.mkstemp(prefix=".wf-", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return {"ok": True, "path": norm_rel, "item": _workflow_item(root, target.resolve())}


def delete_workflows_sync(paths: list[str]) -> dict[str, Any]:
    """Move selected workflows into the shared recycle bin (7-day retention)."""
    seen: set[str] = set()
    deleted: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    trashed_bytes = 0

    index = _prune_expired_trash()
    TRASH_DIR.mkdir(parents=True, exist_ok=True)
    root = _workflows_root().resolve()

    for raw_path in paths:
        try:
            target, norm_rel = resolve_workflow_path(raw_path)
        except (ValueError, FileNotFoundError) as exc:
            errors.append({"path": raw_path, "error": str(exc)})
            continue
        if norm_rel in seen:
            continue
        seen.add(norm_rel)
        try:
            size = target.stat().st_size
            item_meta = _workflow_item(root, target)
            trash_id = uuid.uuid4().hex[:16]
            fname = f"{trash_id}.json"
            dest = TRASH_DIR / fname
            try:
                target.replace(dest)
            except OSError:
                shutil.move(str(target), str(dest))
            index.append({
                "trash_id": trash_id,
                "scope": "workflows",
                "path": norm_rel,
                "name": target.name,
                "size_bytes": size,
                "deleted_at": time.time(),
                "file": fname,
                "media_type": "workflow",
                "ext": "JSON",
                "node_count": item_meta.get("node_count"),
            })
            trashed_bytes += size
            deleted.append({"scope": "workflows", "path": norm_rel, "name": target.name, "size_bytes": size, "trash_id": trash_id})
        except OSError as exc:
            errors.append({"path": norm_rel, "error": str(exc)})

    if deleted:
        _trash_save(index)
    return {
        "ok": len(deleted) > 0,
        "deleted": deleted,
        "trashed_bytes": trashed_bytes,
        "errors": errors,
    }
