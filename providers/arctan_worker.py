"""Runs one WAV through Arctan Eigen (the `arctan-vi` SDK) and prints timings.

Standalone on purpose (stdlib + numpy + arctan only): arctan-vi ships Linux
x86-64 and Windows builds, so on a Mac this file runs inside a container.

Usage: python arctan_worker.py in.wav out.wav
Reads ARCTAN_SDK_KEY from the environment. Prints "PROGRESS <0..1>" lines and
one final "RESULT <json>" line.
"""

from __future__ import annotations

import json
import sys
import time
import wave

import numpy as np


def main(src: str, dst: str) -> dict:
    import arctan

    with wave.open(src, "rb") as wf:
        rate = wf.getframerate()
        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
    audio = pcm.astype(np.float32) / 32768.0

    t0 = time.perf_counter()
    model = arctan.Model()
    optimal = getattr(model, "optimal_sample_rate", None)
    optimal = optimal() if callable(optimal) else optimal
    config = arctan.ProcessorConfig(sample_rate=rate, num_channels=1)
    processor = arctan.Processor(model, config=config)
    setup_ms = (time.perf_counter() - t0) * 1000

    block = _block_size(arctan, model, config, rate)
    n_blocks = -(-len(audio) // block)
    padded = np.zeros(n_blocks * block, dtype=np.float32)
    padded[: len(audio)] = audio
    out = np.empty_like(padded)
    per_frame: list[float] = []

    t_start = time.perf_counter()
    try:
        for i in range(n_blocks):
            frame = padded[i * block : (i + 1) * block].reshape(1, block)
            t = time.perf_counter()
            enhanced = processor.process(frame)
            per_frame.append((time.perf_counter() - t) * 1000)
            out[i * block : (i + 1) * block] = np.asarray(enhanced, dtype=np.float32).reshape(-1)[:block]
            if i % 100 == 0:
                print(f"PROGRESS {i / n_blocks:.3f}", flush=True)
    finally:
        processor.close()
        model.close()
    process_ms = (time.perf_counter() - t_start) * 1000

    clipped = np.clip(out[: len(audio)] * 32768.0, -32768, 32767).astype(np.int16)
    with wave.open(dst, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(clipped.tobytes())

    a = np.asarray(per_frame)
    audio_ms = len(audio) * 1000 / rate
    return {
        "sample_rate": rate,
        "frame_ms": block * 1000 / rate,
        "frames": n_blocks,
        "setup_ms": setup_ms,
        "process_ms": process_ms,
        "rtf": process_ms / audio_ms if audio_ms else None,
        "frame_latency_ms": {
            "avg": float(a.mean()),
            "p50": float(np.percentile(a, 50)),
            "p95": float(np.percentile(a, 95)),
            "max": float(a.max()),
        },
        "sdk_version": getattr(arctan, "__version__", None),
        "optimal_sample_rate": optimal,
    }


def _block_size(arctan, model, config, rate: int) -> int:
    """The SDK's native block size at this sample rate."""
    n = getattr(config, "num_frames", None)
    if n:
        return int(n)
    try:
        best = arctan.ProcessorConfig.optimal(model)
        if best.num_frames and best.sample_rate:
            return max(1, round(best.num_frames * rate / best.sample_rate))
    except Exception:
        pass
    return rate // 100  # 10 ms


if __name__ == "__main__":
    try:
        print("RESULT " + json.dumps(main(sys.argv[1], sys.argv[2])), flush=True)
    except Exception as exc:
        print("ERROR " + json.dumps({"type": type(exc).__name__, "message": str(exc)}), flush=True)
        sys.exit(1)
