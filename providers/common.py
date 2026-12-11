"""Shared helpers: WAV I/O, latency statistics, delay estimation."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np


def read_wav(path: Path | str) -> tuple[np.ndarray, int]:
    """Read a 16-bit mono WAV. Returns (int16 samples, sample rate)."""
    with wave.open(str(path), "rb") as wf:
        if wf.getsampwidth() != 2 or wf.getnchannels() != 1:
            raise ValueError(f"{path}: expected 16-bit mono WAV")
        rate = wf.getframerate()
        data = wf.readframes(wf.getnframes())
    return np.frombuffer(data, dtype=np.int16), rate


def write_wav(path: Path | str, samples: np.ndarray, rate: int) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(np.asarray(samples, dtype=np.int16).tobytes())


def latency_stats(values_ms: list[float]) -> dict | None:
    if not values_ms:
        return None
    a = np.asarray(values_ms, dtype=np.float64)
    return {
        "avg": float(a.mean()),
        "p50": float(np.percentile(a, 50)),
        "p95": float(np.percentile(a, 95)),
        "max": float(a.max()),
    }


def estimate_delay_ms(inp: np.ndarray, out: np.ndarray, rate: int) -> float | None:
    """How far the output lags the input, by cross-correlation.

    Returns None when the two signals do not line up clearly enough to trust
    (for example when almost everything was suppressed).
    """
    n = min(len(inp), len(out), rate * 30)
    if n < rate // 2:
        return None
    x = inp[:n].astype(np.float64)
    y = out[:n].astype(np.float64)
    x -= x.mean()
    y -= y.mean()
    norm = float(np.sqrt((x * x).sum() * (y * y).sum()))
    if norm == 0:
        return None
    size = 1 << (2 * n - 1).bit_length()
    corr = np.fft.irfft(np.fft.rfft(y, size) * np.conj(np.fft.rfft(x, size)), size)
    max_lag = int(rate * 0.3)  # look for delays up to 300 ms
    min_lag = int(rate * 0.02)  # allow the output to lead by up to 20 ms
    window = np.concatenate([corr[-min_lag:], corr[: max_lag + 1]])
    peak = int(np.argmax(window))
    if window[peak] / norm < 0.15:
        return None
    return (peak - min_lag) * 1000.0 / rate
