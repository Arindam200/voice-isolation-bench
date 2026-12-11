"""Score a saved run of the sample clip against the clip's separate parts.

The sample `samples/office-call-test.wav` is the sum of three stems in
`samples/stems/`: the main speaker, a second person talking in the background,
and noise. Because the parts are known, each tool's output can be measured
against them. Everything is compared at 16 kHz, the rate the page plays back at.

- Background voice left: output energy in the stretches where only the
  background person talks, relative to the input there (more negative = removed more).
- Noise left: the same, for stretches where nobody talks.
- Main voice kept: output energy relative to input while the main speaker talks
  (close to 0 dB = the main voice was not turned down).
- Match to clean voice (SI-SDR): how close the output is to the main speaker
  alone, ignoring overall level. Higher is better. The unprocessed mix is the baseline.

Usage:
    uv run python scripts/score_isolation.py runs/<id>

Only works on runs made from samples/office-call-test.wav. Writes
runs/<id>/isolation_scores.json and prints a table.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
MIX = ROOT / "samples" / "office-call-test.wav"
STEMS = ROOT / "samples" / "stems"
TOOLS = (("rnnoise", "RNNoise"), ("krisp", "Krisp"), ("arctan", "Arctan Eigen"))
SR = 16000
FRAME = SR // 50  # 20 ms


def read(path: Path) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, dtype=np.float32).astype(np.float64)


def frame_energy(x: np.ndarray) -> np.ndarray:
    n = len(x) // FRAME
    return (x[: n * FRAME].reshape(n, FRAME) ** 2).mean(axis=1)


def dilate(mask: np.ndarray, k: int = 5) -> np.ndarray:
    """Pad activity by k frames (100 ms) so word tails don't count as silence."""
    out = mask.copy()
    for s in range(1, k + 1):
        out[s:] |= mask[:-s]
        out[:-s] |= mask[s:]
    return out


def align(y: np.ndarray, ref: np.ndarray, length: int, max_ms: int = 300) -> tuple[np.ndarray, float]:
    """Shift y back by its delay against ref (coarse search, then refine)."""
    m = int(SR * max_ms / 1000)
    n = min(len(y), len(ref))
    best, lag_best = -np.inf, 0
    for lag in range(0, m, 8):
        c = np.dot(y[lag:n], ref[: n - lag])
        if c > best:
            best, lag_best = c, lag
    for lag in range(max(0, lag_best - 8), lag_best + 9):
        c = np.dot(y[lag:n], ref[: n - lag])
        if c > best:
            best, lag_best = c, lag
    out = np.zeros(length)
    seg = y[lag_best : lag_best + length]
    out[: len(seg)] = seg
    return out, lag_best * 1000 / SR


def main(job: Path) -> None:
    main_v, bg_v, mix = read(STEMS / "main.wav"), read(STEMS / "background.wav"), read(MIX)
    length = len(mix)
    em, eb = frame_energy(main_v), frame_energy(bg_v)
    main_on = em > em.max() * 10 ** (-40 / 10)
    bg_on = eb > eb.max() * 10 ** (-40 / 10)
    main_pad = dilate(main_on)
    bg_only = bg_on & ~main_pad
    silence = ~dilate(bg_on) & ~main_pad
    mix_energy = frame_energy(mix)

    def rel_db(y: np.ndarray, mask: np.ndarray) -> float:
        ey, ex = frame_energy(y)[: len(mask)], mix_energy[: len(mask)]
        return float(10 * np.log10(ey[mask].sum() / ex[mask].sum()))

    def si_sdr(est: np.ndarray, mask: np.ndarray) -> float:
        idx = np.repeat(mask, FRAME)[:length]
        e, r = est[: len(idx)][idx], main_v[: len(idx)][idx]
        target = (np.dot(e, r) / np.dot(r, r)) * r
        return float(10 * np.log10(np.sum(target**2) / np.sum((e - target) ** 2)))

    rows = [("Original (no processing)", mix, 0.0)]
    for pid, name in TOOLS:
        play = job / f"{pid}_play.wav"
        path = play if play.exists() else job / f"{pid}.wav"
        if path.exists():
            y, lag = align(read(path), mix, length)
            rows.append((name, y, lag))

    print(f"Frames: main talking {main_on.mean():.0%}, background only {bg_only.mean():.0%}, nobody talking {silence.mean():.0%}\n")
    print(f"{'':26}{'Background voice left':>22}{'Noise left':>13}{'Main voice kept':>17}{'Match to clean voice':>22}{'Delay':>8}")
    result = {}
    for name, y, lag in rows:
        r = {
            "bg_left_db": rel_db(y, bg_only),
            "noise_left_db": rel_db(y, silence),
            "main_kept_db": rel_db(y, main_on),
            "si_sdr_db": si_sdr(y, main_on),
            "delay_ms": lag,
        }
        result[name] = r
        print(
            f"{name:26}{r['bg_left_db']:>19.1f} dB{r['noise_left_db']:>10.1f} dB"
            f"{r['main_kept_db']:>14.1f} dB{r['si_sdr_db']:>19.1f} dB{r['delay_ms']:>6.0f}ms"
        )
    (job / "isolation_scores.json").write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python scripts/score_isolation.py runs/<id>")
    main(Path(sys.argv[1]))
