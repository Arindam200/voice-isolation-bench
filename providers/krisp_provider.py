"""Krisp Voice Isolation, over its real-time WebSocket API.

Protocol (developers-docs.krisp.ai):
  1. POST the API key to the token endpoint to get a short-lived session key.
  2. Open the WebSocket with that session key, send a JSON hello, wait for "ready".
  3. Send 16-bit mono PCM in exactly 30 ms binary messages, at real-time pace.

Model: VIVA-pro, the wideband model, which the API runs at 32 kHz only. The public docs
(checked 2026-12-11) list just VIVA-tel at 8 or 16 kHz, but the Developers Portal offers
VIVA-pro and the server accepts it at 32000 Hz. Set KRISP_MODEL=VIVA-tel for the 16 kHz model.
  4. Cleaned audio comes back as binary messages, one per frame sent.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Callable

import httpx
import numpy as np
import websockets

from .common import latency_stats, read_wav, write_wav

FRAME_MS = 30
# The sample rate each model accepts over the API.
MODEL_RATES = {"VIVA-pro": 32000, "VIVA-tel": 16000}


def model() -> str:
    return os.getenv("KRISP_MODEL", "VIVA-pro")


def sample_rate() -> int:
    return MODEL_RATES.get(model(), 16000)


def _token_url() -> str:
    return os.getenv("KRISP_TOKEN_URL", "https://api.developers.krisp.ai/v2/sdk/tokens/session")


def _ws_url() -> str:
    return os.getenv("KRISP_WS_URL", "wss://streaming.krisp.ai/voice-isolation")


def available() -> tuple[bool, str]:
    if not os.getenv("KRISP_API_KEY"):
        return False, "Add KRISP_API_KEY to .env"
    return True, "API key found"


async def _session_token(client: httpx.AsyncClient) -> str:
    resp = await client.post(
        _token_url(),
        headers={"Authorization": f"api-key {os.environ['KRISP_API_KEY']}"},
        json={"usage_type": "viva", "expiration_ttl": 5},
    )
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if resp.status_code >= 400 or body.get("code") not in (0, None):
        code = body.get("error_code") or resp.status_code
        raise RuntimeError(f"Krisp token request failed ({code}): {body.get('message', resp.text[:200])}")
    return body["data"]["session_key"]


async def run(in_path: Path, out_path: Path, progress: Callable[[float], None]) -> dict:
    samples, rate = read_wav(in_path)
    sr = sample_rate()
    frame_bytes = sr * FRAME_MS // 1000 * 2
    if rate != sr:
        raise ValueError(f"Krisp {model()} expects {sr // 1000} kHz input, got {rate} Hz")
    pcm = samples.tobytes()
    n_frames = -(-len(pcm) // frame_bytes)
    pcm = pcm.ljust(n_frames * frame_bytes, b"\x00")
    model_id = model()

    t0 = time.perf_counter()
    async with httpx.AsyncClient(timeout=30) as client:
        token = await _session_token(client)
    token_ms = (time.perf_counter() - t0) * 1000

    send_ts: list[float] = []
    recv: list[tuple[float, int]] = []  # (time, cumulative bytes received)
    chunks: list[bytes] = []
    server_error: list[str] = []
    request_id = None
    setup_ms = 0.0
    ping_samples: list[float] = []

    try:
        async with websockets.connect(
            _ws_url(),
            additional_headers={"Authorization": f"api-key {token}"},
            max_size=2**20,
        ) as ws:
            await ws.send(json.dumps({"model": model_id, "sample_rate": sr, "suppression_level": 100}))
            hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=15))
            if hello.get("type") != "ready":
                raise RuntimeError(_describe(hello))
            request_id = hello.get("request_id")
            setup_ms = (time.perf_counter() - t0) * 1000

            async def pinger() -> None:
                # Ping all through the stream, not before it: right after "ready" Krisp can be slow to
                # answer pings (455 ms against a 267 ms audio round trip on 2026-12-11), and the
                # network's share should be measured under the same conditions as the audio.
                while True:
                    await asyncio.sleep(0.5)
                    try:
                        pong = await ws.ping()
                        ping_samples.append(await asyncio.wait_for(pong, timeout=3) * 1000)
                    except Exception:
                        return

            async def receiver() -> None:
                got = 0
                async for msg in ws:
                    if isinstance(msg, bytes):
                        got += len(msg)
                        recv.append((time.perf_counter(), got))
                        chunks.append(msg)
                    else:
                        data = json.loads(msg)
                        if data.get("type") == "error":
                            server_error.append(_describe(data))
                            return

            recv_task = asyncio.create_task(receiver())
            ping_task = asyncio.create_task(pinger())
            start = time.perf_counter()
            for i in range(n_frames):
                # Absolute schedule, so sleep jitter does not accumulate.
                delay = start + i * FRAME_MS / 1000 - time.perf_counter()
                if delay > 0:
                    await asyncio.sleep(delay)
                if recv_task.done():
                    break
                send_ts.append(time.perf_counter())
                await ws.send(pcm[i * frame_bytes : (i + 1) * frame_bytes])
                if i % 20 == 0:
                    progress(i / n_frames)

            # Give the tail of the stream up to 3 s to arrive, then hang up.
            deadline = time.perf_counter() + 3
            want = len(send_ts) * frame_bytes
            while time.perf_counter() < deadline and not recv_task.done():
                if recv and recv[-1][1] >= want:
                    break
                await asyncio.sleep(0.02)
            ping_task.cancel()
            await ws.close()
            await asyncio.gather(recv_task, ping_task, return_exceptions=True)
    except websockets.exceptions.ConnectionClosed as exc:
        if not server_error:
            code = exc.rcvd.code if exc.rcvd else "no close frame"
            reason = (exc.rcvd.reason if exc.rcvd else "") or "no reason given"
            raise RuntimeError(f"Krisp closed the connection ({code}): {reason}") from exc
    except websockets.exceptions.InvalidStatus as exc:
        raise RuntimeError(f"Krisp refused the WebSocket (HTTP {exc.response.status_code})") from exc

    if server_error:
        raise RuntimeError(server_error[0])
    if not chunks:
        raise RuntimeError("Krisp returned no audio")

    # Latency for frame i = when its last byte came back, minus when it was sent.
    latencies: list[float] = []
    j = 0
    for i, sent_at in enumerate(send_ts):
        need = (i + 1) * frame_bytes
        while j < len(recv) and recv[j][1] < need:
            j += 1
        if j == len(recv):
            break
        latencies.append((recv[j][0] - sent_at) * 1000)

    ping_ms = sorted(ping_samples)[len(ping_samples) // 2] if ping_samples else None
    out = np.frombuffer(b"".join(chunks), dtype=np.int16)
    write_wav(out_path, out[: len(samples)], sr)
    audio_ms = len(samples) * 1000 / sr
    process_ms = (recv[-1][0] - send_ts[0]) * 1000
    notes = [f"Model {model_id} at {sr // 1000} kHz"]
    stats = latency_stats(latencies)
    if ping_ms is not None and stats:
        rest = stats["p50"] - ping_ms
        if rest >= 1:
            notes.append(f"Network ping to Krisp during the stream: median {ping_ms:.0f} ms over {len(ping_samples)} pings, which leaves about {rest:.0f} ms of the per-frame figure on Krisp's side")
        else:
            notes.append(f"Network ping to Krisp during the stream: median {ping_ms:.0f} ms over {len(ping_samples)} pings. Audio came back as fast as a bare ping, so Krisp's own processing is too small to measure over this connection")
    if len(latencies) < len(send_ts):
        notes.append(f"{len(send_ts) - len(latencies)} of {len(send_ts)} frames never came back")
    if request_id:
        notes.append(f"Request {request_id}")
    return {
        "sample_rate": sr,
        "frame_ms": FRAME_MS,
        "frames": len(send_ts),
        "setup_ms": setup_ms,
        "process_ms": process_ms,
        "rtf": process_ms / audio_ms if audio_ms else None,
        "paced": True,
        "frame_latency_ms": stats,
        "network_ping_ms": ping_ms,
        "network_ping_min_ms": min(ping_samples) if ping_samples else None,
        # The round trip minus a bare ping: the part of each frame's time spent on Krisp's side.
        "server_latency_ms": _minus(stats, ping_ms),
        "latency_kind": "network round trip from this machine",
        "where": "cloud",
        "notes": notes,
    }


def _minus(stats: dict | None, ping_ms: float | None) -> dict | None:
    if not stats or ping_ms is None:
        return None
    return {k: max(0.0, v - ping_ms) for k, v in stats.items()}


def _describe(msg: dict) -> str:
    err = msg.get("error") or {}
    if err:
        return f"Krisp error {err.get('code', '?')}: {err.get('message', '')}".strip()
    return f"Unexpected reply from Krisp: {json.dumps(msg)[:200]}"
