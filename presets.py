"""Config-driven service preset registry for AI Console.

``presets.json`` lists the switchable service presets. Each preset defines its
systemd unit, health endpoint, estimated VRAM and optional Strata config
overrides applied before starting the service.
"""
from __future__ import annotations

import json
from typing import Any

import config


def _derive_target(unit: str) -> str:
    low = (unit or "").lower()
    if "nemochonk" in low:
        return "nemochonk"
    if "glimmer" in low or "muse" in low:
        return "glimmer"
    if "strata" in low or "qwen" in low:
        return "qwen4"
    if "comfy" in low:
        return "comfyui"
    return ""


def load_presets() -> dict[str, Any]:
    try:
        raw = json.loads(config.PRESETS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"version": 0, "presets": []}
    if not isinstance(raw, dict):
        return {"version": 0, "presets": []}
    presets: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw.get("presets") or []:
        if not isinstance(item, dict):
            continue
        pid = str(item.get("id") or "").strip()
        if not pid or pid in seen:
            continue
        unit = str(item.get("service_unit") or "").strip()
        target = str(item.get("target") or _derive_target(unit))
        if not unit or target not in ("qwen4", "glimmer", "nemochonk", "comfyui"):
            continue
        seen.add(pid)
        overrides = item.get("strata_config_overrides")
        if not isinstance(overrides, dict):
            overrides = {}
        presets.append({
            "id": pid,
            "title": str(item.get("title") or pid),
            "desc": str(item.get("desc") or ""),
            "service_unit": unit,
            "target": target,
            "port": item.get("port"),
            "health_url": item.get("health_url") or "",
            "vram_est_mib": item.get("vram_est_mib"),
            "icon": item.get("icon") or "⚙️",
            "strata_config_overrides": overrides,
        })
    return {"version": raw.get("version", 1), "presets": presets}


def get_preset(preset_id: str) -> dict[str, Any] | None:
    for p in load_presets().get("presets", []):
        if p.get("id") == preset_id:
            return p
    return None