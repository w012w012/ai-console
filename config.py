"""Centralized, environment-driven configuration for AI Console.

All modules (telemetry / controller / assets / app) read their runtime
settings from here (or a ``.env`` file in the project root) instead of
hard-coding local paths, hosts, devices, or thresholds.

Set ``AI_CONSOLE_MOCK=1`` to run the whole console with simulated data on a
machine without GPU / systemd (e.g. local macOS/Windows development).
"""
from __future__ import annotations

import os
from pathlib import Path


def _load_dotenv() -> None:
    """Load ``<project>/.env`` if present without overriding shell env or pytest."""
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("AI_CONSOLE_SKIP_DOTENV") == "1":
        return
    env_file = Path(__file__).resolve().parent / ".env"
    if not env_file.is_file():
        return
    try:
        for raw in env_file.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
                val = val[1:-1]
            if key:
                os.environ.setdefault(key, val)
    except OSError:
        pass


_load_dotenv()


def _env_str(name: str, default: str) -> str:
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value if value else default


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env_str(name, str(default)))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env_str(name, str(default)))
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env_str(name, "1" if default else "0").lower()
    return raw in ("1", "true", "yes", "on")


def _auto_detect_strata_config(
    home: Path,
    pattern: str = "strata-qwen4*.json",
    fallback_pattern: str = "strata-*.json",
    default_name: str = "strata.json",
) -> Path:
    default = home / "Strata/terminal" / default_name
    term_dir = home / "Strata/terminal"
    if term_dir.is_dir():
        for pat in (pattern, fallback_pattern, "*.json"):
            if not pat:
                continue
            candidates = sorted(term_dir.glob(pat))
            if candidates:
                return candidates[0]
    return default


# --- Runtime mode -----------------------------------------------------------
#: When True, telemetry returns simulated data and the controller simulates
#: service transitions (~2s) so the UI is fully interactive without a GPU.
MOCK = _env_bool("AI_CONSOLE_MOCK", False)

# --- Paths & service endpoints ----------------------------------------------
HOME = Path(_env_str("AI_CONSOLE_HOME", str(Path.home())))
STRATA_URL = _env_str("STRATA_URL", "http://127.0.0.1:8080").rstrip("/")
COMFY_URL = _env_str("COMFY_URL", "http://127.0.0.1:8188").rstrip("/")
#: Optional public base URLs shown in UI links/snippets (empty = derive from browser host + port).
STRATA_PUBLIC_URL = _env_str("STRATA_PUBLIC_URL", "").rstrip("/")
COMFY_PUBLIC_URL = _env_str("COMFY_PUBLIC_URL", "").rstrip("/")

STRATA_UNIT = _env_str("STRATA_UNIT", "strata-qwen4.service")
STRATA_GLIMMER_UNIT = _env_str("STRATA_GLIMMER_UNIT", "strata-glimmer.service")
STRATA_NEMOCHONK_UNIT = _env_str("STRATA_NEMOCHONK_UNIT", "strata-nemochonk.service")
COMFY_UNIT = _env_str("COMFY_UNIT", "comfyui.service")
CONSOLE_UNIT = _env_str("AI_CONSOLE_UNIT", "ai-console.service")

#: Strata server config JSON & log paths (override via env for custom setups).
_strata_cfg_env = os.environ.get("STRATA_CONFIG_PATH", "").strip()
STRATA_CONFIG_PATH = Path(_strata_cfg_env) if _strata_cfg_env else _auto_detect_strata_config(HOME)

_strata_log_env = os.environ.get("STRATA_LOG_PATH", "").strip()
STRATA_LOG_PATH = (
    Path(_strata_log_env)
    if _strata_log_env
    else STRATA_CONFIG_PATH.with_suffix(".log")
)

_glimmer_cfg_env = os.environ.get("STRATA_GLIMMER_CONFIG_PATH", "").strip()
STRATA_GLIMMER_CONFIG_PATH = (
    Path(_glimmer_cfg_env)
    if _glimmer_cfg_env
    else _auto_detect_strata_config(HOME, "strata-glimmer*.json", "", "strata-glimmer-sc117-ud-q4_k_xl.json")
)

_glimmer_log_env = os.environ.get("STRATA_GLIMMER_LOG_PATH", "").strip()
STRATA_GLIMMER_LOG_PATH = (
    Path(_glimmer_log_env)
    if _glimmer_log_env
    else STRATA_GLIMMER_CONFIG_PATH.with_suffix(".log")
)

_nemochonk_cfg_env = os.environ.get("STRATA_NEMOCHONK_CONFIG_PATH", "").strip()
STRATA_NEMOCHONK_CONFIG_PATH = (
    Path(_nemochonk_cfg_env)
    if _nemochonk_cfg_env
    else _auto_detect_strata_config(HOME, "strata-nemochonk*.json", "", "strata-nemochonk-abiray-iq3_xxs.json")
)

_nemochonk_log_env = os.environ.get("STRATA_NEMOCHONK_LOG_PATH", "").strip()
STRATA_NEMOCHONK_LOG_PATH = (
    Path(_nemochonk_log_env)
    if _nemochonk_log_env
    else STRATA_NEMOCHONK_CONFIG_PATH.with_suffix(".log")
)

#: Optional Strata model / engine directories for inventory view (empty = auto-discover).
_strata_model_env = os.environ.get("STRATA_MODEL_DIR", "").strip()
STRATA_MODEL_DIR = Path(_strata_model_env) if _strata_model_env else None
_strata_engine_env = os.environ.get("STRATA_ENGINE_DIR", "").strip()
STRATA_ENGINE_DIR = Path(_strata_engine_env) if _strata_engine_env else None

_env_comfy_base = os.environ.get("COMFY_BASE_DIR")
if MOCK and not _env_comfy_base:
    # Local mock mode: use the bundled sample asset tree so every tab works.
    COMFY_BASE_DIR = Path(__file__).parent / "data" / "mock-comfy"
else:
    COMFY_BASE_DIR = Path(_env_str("COMFY_BASE_DIR", str(HOME / "ComfyUI")))

# --- Host hardware monitoring targets ---------------------------------------
#: Disk mountpoint and block device to monitor (empty device = auto-detect).
DISK_MOUNT = _env_str("AI_CONSOLE_DISK_MOUNT", "/")
DISK_DEVICE = _env_str("AI_CONSOLE_DISK_DEVICE", "")
#: Network interface to monitor (empty = auto-detect main non-loopback NIC).
NET_IFACE = _env_str("AI_CONSOLE_NET_IFACE", "")

# --- Telemetry tuning --------------------------------------------------------
#: In-memory fine-grained history depth (2s per sample -> ~3 minutes).
HISTORY_MAX = _env_int("HISTORY_MAX", 90)
#: Background sampler interval in seconds.
SAMPLE_INTERVAL_S = _env_float("SAMPLE_INTERVAL_S", 2.0)
#: Warn when free VRAM drops below this while Strata is running (MiB).
VRAM_FREE_WARN_MIB = _env_int("VRAM_FREE_WARN_MIB", 512)
#: Warn when GPU temperature reaches this threshold (°C).
GPU_TEMP_WARN_C = _env_int("GPU_TEMP_WARN_C", 78)
#: Warn when disk free space drops below this threshold (GiB).
DISK_FREE_WARN_GIB = _env_float("DISK_FREE_WARN_GIB", 50.0)
#: Warn when swap usage exceeds this threshold (MiB).
SWAP_USED_WARN_MIB = _env_int("SWAP_USED_WARN_MIB", 512)

#: Optional SQLite telemetry DB path (default: <project>/data/telemetry.db).
TELEMETRY_DB_PATH_STR = _env_str("TELEMETRY_DB_PATH", "")
TELEMETRY_DB_PATH = Path(TELEMETRY_DB_PATH_STR) if TELEMETRY_DB_PATH_STR else None

#: Config-driven service presets registry.
PRESETS_PATH = Path(
    _env_str("AI_CONSOLE_PRESETS_PATH", str(Path(__file__).resolve().parent / "presets.json"))
)

# --- Security ---------------------------------------------------------------
#: Optional access token. Empty = LAN passwordless.
TOKEN = _env_str("AI_CONSOLE_TOKEN", "")
#: Read-only mode: block all state-changing write endpoints.
READONLY = _env_bool("AI_CONSOLE_READONLY", False)
