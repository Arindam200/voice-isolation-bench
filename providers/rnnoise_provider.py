"""RNNoise (Xiph), run locally through the pyrnnoise bindings.

RNNoise only works on 48 kHz audio in 10 ms frames (480 samples).
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

import numpy as np

from .common import latency_stats, read_wav, write_wav

SAMPLE_RATE = 48000


def available() -> tuple[bool, str]:
    try:
        import pyrnnoise.rnnoise  # noqa: F401
    except Exception as exc:  # missing wheel or native library
        return False, f"pyrnnoise failed to load: {exc}"
    return True, "Runs on this machine"


def run(in_path: Path, out_path: Path, progress: Callable[[float], None]) -> dict:
    from pyrnnoise import rnnoise

    samples, rate = read_wav(in_path)
    if rate != SAMPLE_RATE:
        raise ValueError(f"RNNoise needs 48 kHz input, got {rate} Hz")
    frame = rnnoise.FRAME_SIZE
    total = len(samples)
    n_frames = -(-total // frame)
    padded = np.zeros(n_frames * frame, dtype=np.int16)
    padded[:total] = samples

    t0 = time.perf_counter()
    state = rnnoise.create()
    setup_ms = (time.perf_counter() - t0) * 1000

    out = np.empty_like(padded)
    per_frame: list[float] = []
    speech: list[float] = []
    t_start = time.perf_counter()
    try:
        for i in range(n_frames):
            chunk = padded[i * frame : (i + 1) * frame]
            t = time.perf_counter()
            denoised, prob = rnnoise.process_mono_frame(state, chunk)
            per_frame.append((time.perf_counter() - t) * 1000)
            out[i * frame : (i + 1) * frame] = denoised
            speech.append(float(prob))
            if i % 200 == 0:
                progress(i / n_frames)
    finally:
        rnnoise.destroy(state)
    process_ms = (time.perf_counter() - t_start) * 1000

    write_wav(out_path, out[:total], rate)
    audio_ms = total * 1000 / rate
    return {
        "sample_rate": rate,
        "frame_ms": frame * 1000 / rate,
        "frames": n_frames,
        "setup_ms": setup_ms,
        "process_ms": process_ms,
        "rtf": process_ms / audio_ms if audio_ms else None,
        "paced": False,
        "frame_latency_ms": latency_stats(per_frame),
        "latency_kind": "compute, on this machine",
        "where": "local",
        "notes": [f"Speech detected in {100 * float(np.mean(np.asarray(speech) > 0.5)):.0f}% of frames"],
    }
