"""Shared simulated state for ``AI_CONSOLE_MOCK=1`` mode."""
from __future__ import annotations

#: Current simulated service mode: "qwen4" | "glimmer" | "comfyui" | "stopped".
active_mode = "qwen4"

#: Simulated Strata config overrides (key -> value) persisted during MOCK runs.
strata_overrides: dict = {"mtp": True, "vram_reserve_mib": 576}
#: Simulated Strata loaded state (hot unload/load in MOCK mode).
strata_loaded = True
