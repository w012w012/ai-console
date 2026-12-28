"""ComfyUI websocket observer.

Maintains a reconnecting backend connection to ComfyUI ``:8188/ws`` and
captures ``executing`` / ``progress`` / ``progress_state`` / ``executed`` /
``execution_error`` events. State is exposed via :func:`get_state` and is
included in the telemetry overview / SSE stream.

Note on ComfyUI 0.50.0 routing: node-level websocket events are addressed to
the ``client_id`` of the client that submitted the prompt. A passive observer
receives broadcast events (e.g. jobs submitted without a ``client_id``). For
jobs submitted from the ComfyUI web UI, job-level state (queue / /api/jobs)
is still available via polling in :mod:`app`."""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any

import config

try:  # pragma: no cover - optional dependency handled gracefully
    import websockets
except Exception:  # pragma: no cover
    websockets = None  # type: ignore[assignment]

_state: dict[str, Any] = {
    "connected": False,
    "last_event_at": 0.0,
    "client_id": "",
    "executing": {"prompt_id": None, "node": None, "display_node": None},
    "progress": {"prompt_id": None, "node": None, "value": None, "max": None, "pct": None, "state": None},
    "progress_nodes": {},
    "execution_error": None,
    "last_executed": None,
    "queue_remaining": None,
    "last_prompt_id": None,
    "error": "",
}

_task: asyncio.Task | None = None
_stop_event: asyncio.Event | None = None
_wake_event: asyncio.Event | None = None


def poke() -> None:
    """Wake the reconnect backoff sleep immediately (e.g. after ComfyUI starts)."""
    if _wake_event is not None:
        _wake_event.set()


def get_state() -> dict[str, Any]:
    return json.loads(json.dumps(_state))


def reset_state() -> None:
    _state.update({
        "connected": False,
        "last_event_at": 0.0,
        "executing": {"prompt_id": None, "node": None, "display_node": None},
        "progress": {"prompt_id": None, "node": None, "value": None, "max": None, "pct": None, "state": None},
        "progress_nodes": {},
        "execution_error": None,
        "last_executed": None,
        "queue_remaining": None,
        "last_prompt_id": None,
        "error": "",
    })


def _ws_url() -> str:
    base = config.COMFY_URL
    if base.startswith("https://"):
        base = "wss://" + base[len("https://"):]
    elif base.startswith("http://"):
        base = "ws://" + base[len("http://"):]
    return f"{base}/ws?clientId={_state['client_id']}"


def handle_message(raw: str | dict[str, Any]) -> None:
    """Update observer state from a decoded ComfyUI websocket message."""
    if isinstance(raw, str):
        try:
            msg = json.loads(raw)
        except Exception:
            return
    elif isinstance(raw, dict):
        msg = raw
    else:
        return
    if not isinstance(msg, dict):
        return
    event = msg.get("type")
    data = msg.get("data")
    if not isinstance(data, dict):
        data = {}
    _state["last_event_at"] = round(time.time(), 2)

    if event == "status":
        status = data.get("status")
        if isinstance(status, dict):
            exec_info = status.get("exec_info")
            if isinstance(exec_info, dict) and "queue_remaining" in exec_info:
                _state["queue_remaining"] = exec_info.get("queue_remaining")
    elif event == "execution_start":
        pid = data.get("prompt_id")
        _state["executing"] = {"prompt_id": pid, "node": None, "display_node": None}
        _state["last_prompt_id"] = pid
        _state["progress"] = {"prompt_id": pid, "node": None, "value": None, "max": None, "pct": None, "state": "starting"}
        _state["progress_nodes"] = {}
        _state["execution_error"] = None
    elif event == "executing":
        node = data.get("node")
        pid = data.get("prompt_id")
        if node is None:
            _state["executing"] = {"prompt_id": pid, "node": None, "display_node": None}
            if _state["progress"].get("prompt_id") == pid:
                _state["progress"]["state"] = "finished"
        else:
            _state["executing"] = {
                "prompt_id": pid,
                "node": node,
                "display_node": data.get("display_node", node),
            }
            if pid:
                _state["last_prompt_id"] = pid
            if _state["progress"].get("prompt_id") != pid:
                _state["progress"] = {"prompt_id": pid, "node": node, "value": None, "max": None, "pct": None, "state": "running"}
            else:
                _state["progress"]["node"] = node
                _state["progress"]["state"] = "running"
    elif event == "progress":
        value = data.get("value")
        maximum = data.get("max")
        pid = data.get("prompt_id")
        node = data.get("node") or _state["executing"].get("node")
        pct = None
        try:
            if maximum:
                pct = round(float(value) / float(maximum) * 100.0, 1)
        except Exception:
            pct = None
        _state["progress"] = {
            "prompt_id": pid,
            "node": node,
            "value": value,
            "max": maximum,
            "pct": pct,
            "state": "running",
        }
        _state["progress_nodes"][str(node)] = {
            "node_id": node,
            "value": value,
            "max": maximum,
            "state": "running",
        }
    elif event == "progress_state":
        pid = data.get("prompt_id")
        nodes = data.get("nodes")
        if isinstance(nodes, dict):
            _state["progress_nodes"] = nodes
            running = [n for n in nodes.values() if isinstance(n, dict) and n.get("state") == "running"]
            if running:
                n = running[-1]
                try:
                    pct = round(float(n.get("value") or 0) / float(n.get("max") or 1) * 100.0, 1)
                except Exception:
                    pct = None
                _state["progress"] = {
                    "prompt_id": pid,
                    "node": n.get("node_id") or n.get("display_node_id"),
                    "value": n.get("value"),
                    "max": n.get("max"),
                    "pct": pct,
                    "state": n.get("state") or "running",
                }
            elif _state["progress"].get("prompt_id") == pid and _state["progress"].get("state") == "running":
                _state["progress"]["state"] = "finished"
    elif event == "executed":
        _state["last_executed"] = {
            "prompt_id": data.get("prompt_id"),
            "node": data.get("node"),
            "ts": _state["last_event_at"],
        }
    elif event == "execution_error":
        _state["execution_error"] = {
            "prompt_id": data.get("prompt_id"),
            "node_id": data.get("node_id"),
            "node_type": data.get("node_type"),
            "exception_type": data.get("exception_type"),
            "exception_message": data.get("exception_message"),
            "ts": _state["last_event_at"],
        }
        _state["progress"]["state"] = "error"
        _state["executing"] = {"prompt_id": data.get("prompt_id"), "node": None, "display_node": None}
    elif event in ("execution_success", "execution_interrupted"):
        pid = data.get("prompt_id")
        _state["executing"] = {"prompt_id": pid, "node": None, "display_node": None}
        if _state["progress"].get("prompt_id") == pid:
            _state["progress"]["state"] = "finished" if event == "execution_success" else "interrupted"


async def _listen(stop: asyncio.Event) -> None:
    if websockets is None:
        _state["connected"] = False
        _state["error"] = "websockets 未安装，无法监听 ComfyUI 进度事件"
        return
    backoff_s = 3.0
    while not stop.is_set():
        url = _ws_url()
        try:
            async with websockets.connect(url, ping_interval=20, ping_timeout=20, max_size=2**22) as ws:
                _state["connected"] = True
                _state["error"] = ""
                backoff_s = 3.0
                while not stop.is_set():
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                    except asyncio.TimeoutError:
                        continue
                    if isinstance(raw, (bytes, bytearray)):
                        continue
                    handle_message(raw)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _state["connected"] = False
            _state["error"] = str(exc)[:220]
            backoff_s = min(20.0, backoff_s * 1.8) if _state["error"] else 3.0
        finally:
            _state["connected"] = False
        if stop.is_set():
            break
        wake = _wake_event
        if wake is not None:
            wake.clear()
            done, pending = await asyncio.wait(
                [asyncio.create_task(stop.wait()), asyncio.create_task(wake.wait())],
                timeout=backoff_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for t in pending:
                t.cancel()
            for t in done:
                t.exception()
            if wake.is_set():
                backoff_s = 3.0
        else:
            try:
                await asyncio.wait_for(stop.wait(), timeout=backoff_s)
            except asyncio.TimeoutError:
                pass


async def start() -> None:
    global _task, _stop_event, _wake_event
    if _task is not None and not _task.done():
        return
    _state["client_id"] = f"ai-console-{uuid.uuid4().hex[:12]}"
    _stop_event = asyncio.Event()
    _wake_event = asyncio.Event()
    _task = asyncio.create_task(_listen(_stop_event), name="comfyui-ws-observer")


async def stop() -> None:
    global _task, _stop_event, _wake_event
    if _stop_event is not None:
        _stop_event.set()
    if _wake_event is not None:
        _wake_event.set()
    if _task is not None:
        _task.cancel()
        try:
            await _task
        except (asyncio.CancelledError, Exception):
            pass
    _task = None
    _stop_event = None
    _wake_event = None
    _state["connected"] = False