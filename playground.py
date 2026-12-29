"""Built-in API playground.

Streams a test prompt through Strata's OpenAI-compatible endpoint from the
backend and measures time-to-first-token (TTFT) and generation speed (tok/s).
Optional image data URL exercises the multimodal (mmproj) path.
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx

import config
import mock_state


async def run_chat(
    prompt: str,
    image_data_url: str | None = None,
    max_tokens: int = 256,
    system: str | None = None,
) -> dict[str, Any]:
    if not prompt or not prompt.strip():
        raise ValueError("测试 Prompt 不能为空")
    if image_data_url and not image_data_url.startswith(("data:image/", "http://", "https://")):
        raise ValueError("image_data_url 仅支持 data:image/... 或 http(s) URL")

    if config.MOCK:
        await asyncio.sleep(0.35)
        text = f"[mock] 收到测试 Prompt：{prompt.strip()[:60]}。这是一段用于本地验证测试台的模拟流式响应，展示 TTFT 与 tok/s。"
        tokens = max(1, len(text) // 3)
        tokens_acc = 0
        for _ in range(tokens):
            tokens_acc += 1
            await asyncio.sleep(0.01)
        mock_model = (
            "nemochonk-nano-95b-uncensored (mock)"
            if mock_state.active_mode == "nemochonk"
            else "muse-glimmer-1.5-30b (mock)"
            if mock_state.active_mode == "glimmer"
            else "qwen4-35b-a3b (mock)"
        )
        return {
            "ok": True,
            "model": mock_model,
            "text": text,
            "reasoning": "",
            "ttft_s": 0.35,
            "tok_s": round(tokens / (0.01 * tokens), 1) if tokens else None,
            "tokens": tokens,
            "elapsed_s": round(0.35 + 0.01 * tokens, 2),
            "chunks": tokens,
            "usage": {"completion_tokens": tokens},
        }

    model = None
    try:
        async with httpx.AsyncClient(timeout=3.0) as hc:
            hr = await hc.get(f"{config.STRATA_URL}/health")
            if hr.status_code == 200:
                model = hr.json().get("model")
    except Exception:
        model = None
    model = model or "local-llm"

    if image_data_url:
        content: Any = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": image_data_url}},
        ]
    else:
        content = prompt
    messages: list[dict[str, Any]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": content})
    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
        "max_tokens": max(1, min(int(max_tokens), 4096)),
    }

    start = time.perf_counter()
    first_token_at: float | None = None
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    usage: dict[str, Any] | None = None
    chunk_tokens = 0
    timeout = httpx.Timeout(connect=5.0, read=180.0, write=30.0, pool=5.0)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", f"{config.STRATA_URL}/v1/chat/completions", json=payload) as resp:
                if resp.status_code >= 400:
                    raw = (await resp.aread()).decode("utf-8", "replace")[:500]
                    raise RuntimeError(f"Strata API 返回 {resp.status_code}: {raw}")
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                    except Exception:
                        continue
                    if not isinstance(chunk, dict):
                        continue
                    if isinstance(chunk.get("usage"), dict):
                        usage = chunk["usage"]
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    piece = delta.get("content")
                    rpiece = delta.get("reasoning_content") or delta.get("reasoning")
                    if piece:
                        content_parts.append(str(piece))
                    if rpiece:
                        reasoning_parts.append(str(rpiece))
                    if piece or rpiece:
                        if first_token_at is None:
                            first_token_at = time.perf_counter()
                        chunk_tokens += 1
    except httpx.HTTPError as exc:
        raise RuntimeError(f"请求 Strata API 失败: {exc}") from exc

    end = time.perf_counter()
    elapsed = end - start
    ttft = (first_token_at - start) if first_token_at is not None else None
    tokens = None
    if isinstance(usage, dict):
        tokens = usage.get("completion_tokens") or usage.get("output_tokens")
    if not tokens:
        tokens = chunk_tokens
    decode_s = (end - first_token_at) if first_token_at is not None else 0.0
    tok_s = round(tokens / decode_s, 2) if tokens and decode_s > 0 else None
    return {
        "ok": True,
        "model": model,
        "text": "".join(content_parts),
        "reasoning": "".join(reasoning_parts),
        "ttft_s": round(ttft, 3) if ttft is not None else None,
        "tok_s": tok_s,
        "tokens": tokens,
        "elapsed_s": round(elapsed, 2),
        "chunks": chunk_tokens,
        "usage": usage,
    }