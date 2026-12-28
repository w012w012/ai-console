"""SQLite multi-tier telemetry and workload persistence for AI Console.

Tiers stored in ``data/telemetry.db`` (WAL mode, stdlib sqlite3 only):
1. ``samples_15s``: 15-second mean/peak/min aggregates (retained 48 hours).
2. ``samples_5m``:  5-minute rollups for 7d/30d trends (retained 30 days).
3. ``inference_runs`` / ``comfy_runs`` / ``workload_events``: persisted AI
   inference, image/video generation, and mode/alert event history (30 days).
4. ``settings``: persistent app key/value settings.
"""
from __future__ import annotations

import csv
import io
import sqlite3
import time
from collections import Counter
from pathlib import Path
from typing import Any

import config

#: Default database path: <project>/data/telemetry.db (overridable for tests).
DEFAULT_DB_PATH = Path(__file__).parent / "data" / "telemetry.db"
RETENTION_15S_S = 48 * 3600
RETENTION_5M_S = 30 * 86400
#: Kept as alias for compatibility (now 48h for 15s fine-grained samples).
RETENTION_S = RETENTION_15S_S

#: Original 13 average fields (always default to 0.0 when absent).
_LEGACY_AVG_FIELDS: tuple[str, ...] = (
    "cpu_pct",
    "cpu_temp_c",
    "ram_pct",
    "ram_used_gib",
    "gpu_temp_c",
    "gpu_power_w",
    "gpu_util_pct",
    "vram_used_mib",
    "vram_pct",
    "disk_temp_c",
    "disk_read_mb_s",
    "disk_write_mb_s",
    "disk_busy_pct",
)

#: Fields stored as 15s / 5m averages.
AVG_FIELDS: tuple[str, ...] = (
    *_LEGACY_AVG_FIELDS,
    "cpu_iowait_pct",
    "load1",
    "swap_used_gib",
    "swap_pct",
    "gpu_mem_util_pct",
    "gpu_vram_free_mib",
    "gpu_clock_sm_mhz",
    "gpu_fan_pct",
    "gpu_throttle_pct",
    "disk_read_iops",
    "disk_write_iops",
    "net_rx_mb_s",
    "net_tx_mb_s",
)

#: Original 5 peak fields (always default to 0.0 when absent).
_LEGACY_PEAK_FIELDS: tuple[str, ...] = (
    "gpu_temp_peak_c",
    "gpu_power_peak_w",
    "gpu_util_peak_pct",
    "vram_used_peak_mib",
    "cpu_pct_peak",
)

_PEAK_SOURCES: dict[str, str] = {
    "gpu_temp_peak_c": "gpu_temp_c",
    "gpu_power_peak_w": "gpu_power_w",
    "gpu_util_peak_pct": "gpu_util_pct",
    "vram_used_peak_mib": "vram_used_mib",
    "cpu_pct_peak": "cpu_pct",
    "gpu_mem_util_peak_pct": "gpu_mem_util_pct",
    "gpu_throttle_peak": "gpu_throttle_pct",
    "ram_used_peak_gib": "ram_used_gib",
    "disk_read_peak_mb_s": "disk_read_mb_s",
    "disk_write_peak_mb_s": "disk_write_mb_s",
    "disk_busy_peak_pct": "disk_busy_pct",
    "net_rx_peak_mb_s": "net_rx_mb_s",
    "net_tx_peak_mb_s": "net_tx_mb_s",
}

#: Peak fields tracked over each 15s / 5m window.
PEAK_FIELDS: tuple[str, ...] = tuple(_PEAK_SOURCES.keys())

_MIN_SOURCES: dict[str, str] = {
    "gpu_vram_free_min_mib": "gpu_vram_free_mib",
}

#: Minimum fields tracked over each window (e.g. lowest free VRAM).
MIN_FIELDS: tuple[str, ...] = tuple(_MIN_SOURCES.keys())

_LEGACY_FIELD_SET = set(_LEGACY_AVG_FIELDS) | set(_LEGACY_PEAK_FIELDS)

_NUMERIC_COLUMNS: tuple[str, ...] = ("ts", *AVG_FIELDS, *PEAK_FIELDS, *MIN_FIELDS)
_COLUMNS: tuple[str, ...] = (*_NUMERIC_COLUMNS, "active_mode")

RANGE_SECONDS: dict[str, int] = {
    "1h": 3600,
    "6h": 6 * 3600,
    "24h": 24 * 3600,
    "7d": 7 * 86400,
    "30d": 30 * 86400,
}


def db_path() -> Path:
    override = config.TELEMETRY_DB_PATH
    return override if override else DEFAULT_DB_PATH


def _connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_columns(conn: sqlite3.Connection, table: str, expected: list[tuple[str, str]]) -> None:
    """Add any missing columns on existing tables (safe online migration)."""
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for name, col_type in expected:
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {col_type}")


def _dominant_mode(items: list[dict[str, Any]]) -> str:
    modes = [str(it.get("active_mode") or "").strip() for it in items if it.get("active_mode")]
    if not modes:
        return ""
    counts = Counter(modes)
    top_count = max(counts.values())
    for m in reversed(modes):
        if counts[m] == top_count:
            return m
    return modes[-1]


def _sample_column_defs() -> list[tuple[str, str]]:
    defs: list[tuple[str, str]] = [(name, "REAL") for name in _NUMERIC_COLUMNS]
    defs.append(("active_mode", "TEXT DEFAULT ''"))
    return defs


def _backfill_5m_from_15s(conn: sqlite3.Connection) -> None:
    """One-time rollup of existing samples_15s rows when samples_5m is empty."""
    c5 = int(conn.execute("SELECT COUNT(*) FROM samples_5m").fetchone()[0])
    if c5 > 0:
        return
    rows = conn.execute("SELECT * FROM samples_15s ORDER BY ts ASC").fetchall()
    if not rows:
        return
    buckets: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        d = dict(row)
        bts = (int(float(d["ts"])) // 300) * 300
        buckets.setdefault(bts, []).append(d)
    for bts in sorted(buckets):
        chunk = buckets[bts]
        merged = _merge_aggregated_records(chunk)
        _upsert_5m_row(conn, bts, merged)


def init_db() -> None:
    conn = _connect()
    try:
        col_defs = _sample_column_defs()
        cols_sql = ", ".join(f"{name} {ctype}" for name, ctype in col_defs)
        conn.execute(
            f"CREATE TABLE IF NOT EXISTS samples_15s (id INTEGER PRIMARY KEY AUTOINCREMENT, {cols_sql})"
        )
        _ensure_columns(conn, "samples_15s", col_defs)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_samples_ts ON samples_15s(ts)")

        conn.execute(
            f"CREATE TABLE IF NOT EXISTS samples_5m (id INTEGER PRIMARY KEY AUTOINCREMENT, bucket_ts INTEGER UNIQUE, {cols_sql})"
        )
        _ensure_columns(conn, "samples_5m", [("bucket_ts", "INTEGER UNIQUE"), *col_defs])
        conn.execute("CREATE INDEX IF NOT EXISTS idx_samples_5m_ts ON samples_5m(ts)")

        conn.execute(
            """CREATE TABLE IF NOT EXISTS workload_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                kind TEXT NOT NULL,
                mode TEXT DEFAULT '',
                title TEXT NOT NULL,
                detail TEXT DEFAULT ''
            )"""
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_events_ts ON workload_events(ts)")

        conn.execute(
            """CREATE TABLE IF NOT EXISTS inference_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_key TEXT UNIQUE NOT NULL,
                ts REAL NOT NULL,
                prompt_tokens INTEGER DEFAULT 0,
                reused_tokens INTEGER DEFAULT 0,
                output_tokens INTEGER DEFAULT 0,
                prefill_tok_s REAL,
                decode_tok_s REAL,
                ttft_s REAL,
                hit_rate_pct REAL,
                mtp_accept_pct REAL,
                pcie_share_pct REAL,
                duration_s REAL,
                finish TEXT DEFAULT ''
            )"""
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_infer_ts ON inference_runs(ts)")

        conn.execute(
            """CREATE TABLE IF NOT EXISTS comfy_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT UNIQUE NOT NULL,
                ts REAL NOT NULL,
                status TEXT NOT NULL,
                duration_s REAL,
                outputs_count INTEGER DEFAULT 0,
                error_msg TEXT DEFAULT ''
            )"""
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_comfy_ts ON comfy_runs(ts)")

        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
        _backfill_5m_from_15s(conn)
        conn.commit()
    finally:
        conn.close()


def aggregate_samples(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute mean, peak, min and dominant mode over a bucket of 2s samples."""
    out: dict[str, Any] = {}
    for field in AVG_FIELDS:
        vals = [float(s[field]) for s in samples if s.get(field) is not None]
        if vals:
            out[field] = round(sum(vals) / len(vals), 3)
        else:
            out[field] = 0.0 if field in _LEGACY_FIELD_SET else None

    for peak_field, src_field in _PEAK_SOURCES.items():
        vals = [float(s[src_field]) for s in samples if s.get(src_field) is not None]
        if vals:
            out[peak_field] = round(max(vals), 2)
        else:
            out[peak_field] = 0.0 if peak_field in _LEGACY_FIELD_SET else None

    for min_field, src_field in _MIN_SOURCES.items():
        vals = [float(s[src_field]) for s in samples if s.get(src_field) is not None]
        out[min_field] = round(min(vals), 2) if vals else None

    out["active_mode"] = _dominant_mode(samples)
    return out


def _merge_aggregated_records(chunk: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge already-aggregated rows (e.g. samples_15s -> samples_5m or query downsampling)."""
    out: dict[str, Any] = {"ts": float(chunk[-1]["ts"])}
    for field in AVG_FIELDS:
        vals = [float(c[field]) for c in chunk if c.get(field) is not None]
        if vals:
            out[field] = round(sum(vals) / len(vals), 3)
        else:
            out[field] = 0.0 if field in _LEGACY_FIELD_SET else None

    for peak_field, src_field in _PEAK_SOURCES.items():
        vals = [
            float(c[peak_field]) if c.get(peak_field) is not None else float(c[src_field])
            for c in chunk
            if (c.get(peak_field) is not None or c.get(src_field) is not None)
        ]
        if vals:
            out[peak_field] = round(max(vals), 2)
        else:
            out[peak_field] = 0.0 if peak_field in _LEGACY_FIELD_SET else None

    for min_field, src_field in _MIN_SOURCES.items():
        vals = [
            float(c[min_field]) if c.get(min_field) is not None else float(c[src_field])
            for c in chunk
            if (c.get(min_field) is not None or c.get(src_field) is not None)
        ]
        out[min_field] = round(min(vals), 2) if vals else None

    out["active_mode"] = _dominant_mode(chunk)
    return out


def _upsert_5m_row(conn: sqlite3.Connection, bucket_ts: int, agg: dict[str, Any]) -> None:
    cols = ("bucket_ts", *_COLUMNS)
    values = [bucket_ts, agg.get("ts", float(bucket_ts))]
    values.extend(agg.get(col) for col in _COLUMNS[1:])
    placeholders = ", ".join("?" for _ in cols)
    col_sql = ", ".join(cols)
    update_sql = ", ".join(f"{col} = excluded.{col}" for col in _COLUMNS)
    conn.execute(
        f"INSERT INTO samples_5m ({col_sql}) VALUES ({placeholders}) "
        f"ON CONFLICT(bucket_ts) DO UPDATE SET {update_sql}",
        values,
    )


def insert_aggregate(agg: dict[str, Any], ts: float | None = None) -> None:
    ts = round(ts if ts is not None else time.time(), 1)
    values = [
        ts,
        *(agg.get(col, 0.0 if col in _LEGACY_FIELD_SET else None) for col in AVG_FIELDS),
        *(agg.get(col, 0.0 if col in _LEGACY_FIELD_SET else None) for col in PEAK_FIELDS),
        *(agg.get(col) for col in MIN_FIELDS),
        str(agg.get("active_mode") or ""),
    ]
    placeholders = ", ".join("?" for _ in _COLUMNS)
    col_sql = ", ".join(_COLUMNS)
    conn = _connect()
    try:
        conn.execute(f"INSERT INTO samples_15s ({col_sql}) VALUES ({placeholders})", values)

        # Roll up the current 5-minute bucket into samples_5m for 7d/30d retention.
        bucket_ts = (int(ts) // 300) * 300
        rows = conn.execute(
            "SELECT * FROM samples_15s WHERE ts >= ? AND ts < ? ORDER BY ts ASC",
            (float(bucket_ts), float(bucket_ts + 300)),
        ).fetchall()
        if rows:
            merged = _merge_aggregated_records([dict(r) for r in rows])
            _upsert_5m_row(conn, bucket_ts, merged)

        now = time.time()
        conn.execute("DELETE FROM samples_15s WHERE ts < ?", (now - RETENTION_15S_S,))
        conn.execute("DELETE FROM samples_5m WHERE ts < ?", (now - RETENTION_5M_S,))
        conn.commit()
    finally:
        conn.close()


def _format_record(r: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"ts": r["ts"], "active_mode": r.get("active_mode") or ""}
    for f in AVG_FIELDS:
        v = r.get(f)
        out[f] = v if v is not None else (0.0 if f in _LEGACY_FIELD_SET else None)
    for f in PEAK_FIELDS:
        v = r.get(f)
        out[f] = v if v is not None else (0.0 if f in _LEGACY_FIELD_SET else None)
    for f in MIN_FIELDS:
        out[f] = r.get(f)
    return out


def query_history(range_key: str, max_points: int = 360) -> list[dict[str, Any]]:
    """Return aggregated telemetry history for 1h / 6h / 24h / 7d / 30d."""
    if range_key not in RANGE_SECONDS:
        raise ValueError(f"Unsupported range: {range_key}")
    table = "samples_5m" if range_key in ("7d", "30d") else "samples_15s"
    start = time.time() - RANGE_SECONDS[range_key]
    conn = _connect()
    try:
        rows = conn.execute(
            f"SELECT * FROM {table} WHERE ts >= ? ORDER BY ts ASC",
            (start,),
        ).fetchall()
    finally:
        conn.close()

    records = [dict(row) for row in rows]
    if not records:
        return []
    if len(records) <= max_points:
        return [_format_record(r) for r in records]

    bucket = max(1, (len(records) + max_points - 1) // max_points)
    out: list[dict[str, Any]] = []
    for i in range(0, len(records), bucket):
        chunk = records[i:i + bucket]
        out.append(_merge_aggregated_records(chunk))
    return out


def summarize_samples(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute range summary metrics (max/min/avg + mode breakdown) across any sample list."""
    if not samples:
        return {"count": 0, "mode_breakdown": {}}

    def _vals(field: str) -> list[float]:
        return [float(s[field]) for s in samples if s.get(field) is not None]

    def _peak_vals(peak_field: str, fallback_field: str) -> list[float]:
        vals: list[float] = []
        for s in samples:
            v = s.get(peak_field)
            if v is None:
                v = s.get(fallback_field)
            if v is not None:
                vals.append(float(v))
        return vals

    def _min_vals(min_field: str, fallback_field: str) -> list[float]:
        vals: list[float] = []
        for s in samples:
            v = s.get(min_field)
            if v is None:
                v = s.get(fallback_field)
            if v is not None:
                vals.append(float(v))
        return vals

    gpu_temps = _peak_vals("gpu_temp_peak_c", "gpu_temp_c")
    gpu_temps_avg = _vals("gpu_temp_c")
    gpu_pwrs = _peak_vals("gpu_power_peak_w", "gpu_power_w")
    gpu_pwrs_avg = _vals("gpu_power_w")
    gpu_utils = _peak_vals("gpu_util_peak_pct", "gpu_util_pct")
    mem_utils = _peak_vals("gpu_mem_util_peak_pct", "gpu_mem_util_pct")
    vram_max = _peak_vals("vram_used_peak_mib", "vram_used_mib")
    vram_free_min = _min_vals("gpu_vram_free_min_mib", "gpu_vram_free_mib")
    thr_vals = _vals("gpu_throttle_pct")
    cpu_peaks = _peak_vals("cpu_pct_peak", "cpu_pct")
    cpu_temps = _vals("cpu_temp_c")
    ram_peaks = _peak_vals("ram_used_peak_gib", "ram_used_gib")
    swap_vals = _vals("swap_used_gib")
    disk_r = _peak_vals("disk_read_peak_mb_s", "disk_read_mb_s")
    disk_w = _peak_vals("disk_write_peak_mb_s", "disk_write_mb_s")
    disk_b = _peak_vals("disk_busy_peak_pct", "disk_busy_pct")
    net_rx = _peak_vals("net_rx_peak_mb_s", "net_rx_mb_s")
    net_tx = _peak_vals("net_tx_peak_mb_s", "net_tx_mb_s")

    mode_counts = Counter(str(s.get("active_mode") or "unknown") for s in samples if s.get("active_mode"))
    mode_total = sum(mode_counts.values())
    mode_breakdown = (
        {k: round(v / mode_total * 100, 1) for k, v in mode_counts.most_common()}
        if mode_total > 0 else {}
    )

    return {
        "count": len(samples),
        "start_ts": samples[0].get("ts"),
        "end_ts": samples[-1].get("ts"),
        "gpu_temp_max_c": round(max(gpu_temps), 1) if gpu_temps else None,
        "gpu_temp_avg_c": round(sum(gpu_temps_avg) / len(gpu_temps_avg), 1) if gpu_temps_avg else None,
        "gpu_power_max_w": round(max(gpu_pwrs), 1) if gpu_pwrs else None,
        "gpu_power_avg_w": round(sum(gpu_pwrs_avg) / len(gpu_pwrs_avg), 1) if gpu_pwrs_avg else None,
        "gpu_util_max_pct": round(max(gpu_utils), 1) if gpu_utils else None,
        "gpu_mem_util_max_pct": round(max(mem_utils), 1) if mem_utils else None,
        "gpu_vram_used_max_mib": round(max(vram_max), 0) if vram_max else None,
        "gpu_vram_free_min_mib": round(min(vram_free_min), 0) if vram_free_min else None,
        "gpu_throttle_avg_pct": round(sum(thr_vals) / len(thr_vals), 2) if thr_vals else 0.0,
        "cpu_pct_max": round(max(cpu_peaks), 1) if cpu_peaks else None,
        "cpu_temp_max_c": round(max(cpu_temps), 1) if cpu_temps else None,
        "ram_used_max_gib": round(max(ram_peaks), 2) if ram_peaks else None,
        "swap_used_max_gib": round(max(swap_vals), 2) if swap_vals else None,
        "disk_read_max_mb_s": round(max(disk_r), 2) if disk_r else None,
        "disk_write_max_mb_s": round(max(disk_w), 2) if disk_w else None,
        "disk_busy_max_pct": round(max(disk_b), 1) if disk_b else None,
        "net_rx_max_mb_s": round(max(net_rx), 2) if net_rx else None,
        "net_tx_max_mb_s": round(max(net_tx), 2) if net_tx else None,
        "mode_breakdown": mode_breakdown,
    }


def record_workload_event(
    kind: str,
    title: str,
    mode: str = "",
    detail: str = "",
    ts: float | None = None,
) -> None:
    now = round(ts if ts is not None else time.time(), 2)
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO workload_events (ts, kind, mode, title, detail) VALUES (?, ?, ?, ?, ?)",
            (now, kind, mode, title, detail),
        )
        conn.execute("DELETE FROM workload_events WHERE ts < ?", (time.time() - RETENTION_5M_S,))
        conn.commit()
    finally:
        conn.close()


def record_inference_runs(runs: list[dict[str, Any]]) -> int:
    """Persist new completed Strata inference requests (deduplicated by id + time)."""
    if not runs:
        return 0
    inserted = 0
    conn = _connect()
    try:
        for r in runs:
            req_id = str(r.get("id") or "")
            ts = float(r.get("time") or 0.0)
            if ts <= 0.0:
                continue
            run_key = f"{req_id}:{round(ts, 2)}"
            cur = conn.execute(
                """INSERT OR IGNORE INTO inference_runs (
                    run_key, ts, prompt_tokens, reused_tokens, output_tokens,
                    prefill_tok_s, decode_tok_s, ttft_s, hit_rate_pct,
                    mtp_accept_pct, pcie_share_pct, duration_s, finish
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_key,
                    ts,
                    int(r.get("prompt_tokens") or 0),
                    int(r.get("reused_tokens") or 0),
                    int(r.get("output_tokens") or 0),
                    r.get("prefill_tok_s"),
                    r.get("decode_tok_s"),
                    r.get("ttft_s"),
                    r.get("hit_rate_pct"),
                    r.get("mtp_accept_pct"),
                    r.get("pcie_share_pct"),
                    r.get("duration_s"),
                    str(r.get("finish") or ""),
                ),
            )
            if cur.rowcount > 0:
                inserted += 1
        conn.execute("DELETE FROM inference_runs WHERE ts < ?", (time.time() - RETENTION_5M_S,))
        conn.commit()
    finally:
        conn.close()
    return inserted


def record_comfy_runs(jobs: list[dict[str, Any]]) -> int:
    """Persist terminal ComfyUI jobs (completed / failed / cancelled)."""
    if not jobs:
        return 0
    inserted = 0
    conn = _connect()
    try:
        for j in jobs:
            status = str(j.get("status") or "")
            if status not in ("completed", "failed", "cancelled"):
                continue
            job_id = str(j.get("id") or "").strip()
            if not job_id:
                continue
            end_ms = j.get("execution_end_time") or j.get("create_time") or 0
            ts = round(float(end_ms) / 1000.0, 2) if float(end_ms) > 1e11 else float(end_ms or time.time())
            dur = j.get("execution_duration")
            if dur is None and j.get("execution_start_time") and j.get("execution_end_time"):
                dur = round((float(j["execution_end_time"]) - float(j["execution_start_time"])) / 1000.0, 2)
            err = j.get("execution_error")
            err_msg = str(err.get("message") if isinstance(err, dict) else (err or ""))[:240]
            cur = conn.execute(
                """INSERT OR IGNORE INTO comfy_runs (
                    job_id, ts, status, duration_s, outputs_count, error_msg
                ) VALUES (?, ?, ?, ?, ?, ?)""",
                (job_id, ts, status, dur, int(j.get("outputs_count") or 0), err_msg),
            )
            if cur.rowcount > 0:
                inserted += 1
        conn.execute("DELETE FROM comfy_runs WHERE ts < ?", (time.time() - RETENTION_5M_S,))
        conn.commit()
    finally:
        conn.close()
    return inserted


def get_storage_stats() -> dict[str, Any]:
    path = db_path()
    db_bytes = path.stat().st_size if path.is_file() else 0
    conn = _connect()
    try:
        rows_15s = int(conn.execute("SELECT COUNT(*) FROM samples_15s").fetchone()[0])
        rows_5m = int(conn.execute("SELECT COUNT(*) FROM samples_5m").fetchone()[0])
        rows_infer = int(conn.execute("SELECT COUNT(*) FROM inference_runs").fetchone()[0])
        rows_comfy = int(conn.execute("SELECT COUNT(*) FROM comfy_runs").fetchone()[0])
        rows_events = int(conn.execute("SELECT COUNT(*) FROM workload_events").fetchone()[0])
    except Exception:
        rows_15s = rows_5m = rows_infer = rows_comfy = rows_events = 0
    finally:
        conn.close()
    return {
        "db_path": str(path),
        "db_bytes": db_bytes,
        "rows_15s": rows_15s,
        "rows_5m": rows_5m,
        "rows_inference": rows_infer,
        "rows_comfy": rows_comfy,
        "rows_events": rows_events,
        "retention_15s_hours": round(RETENTION_15S_S / 3600),
        "retention_5m_days": round(RETENTION_5M_S / 86400),
    }


def query_workloads(range_key: str = "24h", limit: int = 100) -> dict[str, Any]:
    sec = RANGE_SECONDS.get(range_key, 24 * 3600)
    start = time.time() - sec
    limit = max(10, min(limit, 500))
    conn = _connect()
    try:
        inf_rows = [
            dict(r) for r in conn.execute(
                "SELECT * FROM inference_runs WHERE ts >= ? ORDER BY ts DESC LIMIT ?",
                (start, limit),
            ).fetchall()
        ]
        comfy_rows = [
            dict(r) for r in conn.execute(
                "SELECT * FROM comfy_runs WHERE ts >= ? ORDER BY ts DESC LIMIT ?",
                (start, limit),
            ).fetchall()
        ]
        event_rows = [
            dict(r) for r in conn.execute(
                "SELECT * FROM workload_events WHERE ts >= ? ORDER BY ts DESC LIMIT ?",
                (start, limit),
            ).fetchall()
        ]
    finally:
        conn.close()

    def _avg(rows: list[dict[str, Any]], key: str, digits: int = 1) -> float | None:
        vals = [float(r[key]) for r in rows if r.get(key) is not None]
        return round(sum(vals) / len(vals), digits) if vals else None

    inf_summary = {
        "count": len(inf_rows),
        "total_output_tokens": sum(int(r.get("output_tokens") or 0) for r in inf_rows),
        "avg_decode_tok_s": _avg(inf_rows, "decode_tok_s", 1),
        "avg_prefill_tok_s": _avg(inf_rows, "prefill_tok_s", 1),
        "avg_ttft_s": _avg(inf_rows, "ttft_s", 2),
        "avg_hit_rate_pct": _avg(inf_rows, "hit_rate_pct", 1),
        "avg_mtp_accept_pct": _avg(inf_rows, "mtp_accept_pct", 1),
    }
    comfy_completed = [r for r in comfy_rows if r.get("status") == "completed"]
    comfy_summary = {
        "count": len(comfy_rows),
        "completed": len(comfy_completed),
        "failed": sum(1 for r in comfy_rows if r.get("status") == "failed"),
        "avg_duration_s": _avg(comfy_completed, "duration_s", 1),
    }

    return {
        "range": range_key,
        "inference_runs": inf_rows,
        "inference_summary": inf_summary,
        "comfy_runs": comfy_rows,
        "comfy_summary": comfy_summary,
        "events": event_rows,
        "storage_stats": get_storage_stats(),
    }


def export_history_csv(samples: list[dict[str, Any]]) -> str:
    cols = ("ts", "active_mode", *AVG_FIELDS, *PEAK_FIELDS, *MIN_FIELDS)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(cols)
    for row in samples:
        writer.writerow([row.get(c, "") for c in cols])
    return buf.getvalue()


def record_count() -> int:
    try:
        conn = _connect()
        try:
            return int(conn.execute("SELECT COUNT(*) FROM samples_15s").fetchone()[0])
        finally:
            conn.close()
    except Exception:
        return 0


# ---------------------------------------------------------------------------
# Persistent app settings (JSON values) - used by idle auto-stop automation
# ---------------------------------------------------------------------------
def get_setting(key: str, default: Any = None) -> Any:
    import json

    try:
        conn = _connect()
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            if row is None:
                return default
            return json.loads(row[0])
        finally:
            conn.close()
    except Exception:
        return default


def set_setting(key: str, value: Any) -> None:
    import json

    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )
        conn.commit()
    finally:
        conn.close()
