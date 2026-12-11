"""Arctan Eigen, through the `arctan-vi` Python SDK.

The SDK has Linux x86-64 and Windows builds only. Where it imports, the worker
runs as a plain subprocess. On a Mac it runs in a linux/amd64 container, which
on Apple Silicon means x86 emulation: the audio is the same, the timings are not.
"""

from __future__ import annotations

import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
WORKER = HERE / "arctan_worker.py"
DOCKERFILE = HERE.parent / "docker" / "Dockerfile.arctan"
IMAGE = "voice-isolation-compare-arctan"


def sample_rate() -> int:
    return int(os.getenv("ARCTAN_SAMPLE_RATE", "16000"))


def _mode() -> str | None:
    if importlib.util.find_spec("arctan") is not None:
        return "native"
    if shutil.which("docker"):
        return "docker"
    return None


def _emulated() -> bool:
    return _mode() == "docker" and platform.machine().lower() in ("arm64", "aarch64")


def available() -> tuple[bool, str]:
    mode = _mode()
    if mode is None:
        return False, "arctan-vi has no build for this OS and Docker was not found"
    if not os.getenv("ARCTAN_SDK_KEY"):
        return False, "Add ARCTAN_SDK_KEY to .env"
    if mode == "docker":
        # Having the docker CLI is not enough: the run fails unless the daemon is up.
        try:
            up = subprocess.run(["docker", "info"], capture_output=True, timeout=5).returncode == 0
        except subprocess.TimeoutExpired:
            up = False
        if not up:
            return False, "Start Docker Desktop: Arctan runs in a Linux container on a Mac"
        return True, "Runs in a Linux container" + (" (x86 emulation)" if _emulated() else "")
    return True, "Runs on this machine"


def _ensure_image() -> None:
    found = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True)
    if found.returncode == 0:
        return
    build = subprocess.run(
        ["docker", "build", "--platform", "linux/amd64", "-t", IMAGE, "-f", str(DOCKERFILE), str(DOCKERFILE.parent)],
        capture_output=True,
        text=True,
    )
    if build.returncode != 0:
        raise RuntimeError("Could not build the Arctan container: " + build.stderr.strip()[-400:])


def run(in_path: Path, out_path: Path, progress: Callable[[float], None]) -> dict:
    mode = _mode()
    if mode == "native":
        cmd = [sys.executable, str(WORKER), str(in_path), str(out_path)]
    elif mode == "docker":
        _ensure_image()
        job_dir = in_path.parent.resolve()
        cmd = [
            "docker", "run", "--rm", "--platform", "linux/amd64",
            "-e", "ARCTAN_SDK_KEY",  # value is taken from this process, never put on the command line
            "-v", f"{job_dir}:/data",
            "-v", f"{HERE}:/app:ro",
            IMAGE, "python", "/app/arctan_worker.py", f"/data/{in_path.name}", f"/data/{out_path.name}",
        ]
    else:
        raise RuntimeError("arctan-vi is not installed and Docker is not available")

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    result: dict | None = None
    error: dict | None = None
    assert proc.stdout is not None
    for line in proc.stdout:
        kind, _, rest = line.strip().partition(" ")
        if kind == "PROGRESS":
            progress(float(rest))
        elif kind == "RESULT":
            result = json.loads(rest)
        elif kind == "ERROR":
            error = json.loads(rest)
    stderr = proc.stderr.read() if proc.stderr else ""
    proc.wait()

    if error:
        raise RuntimeError(f"Arctan {error['type']}: {error['message']}")
    if proc.returncode != 0 or result is None:
        raise RuntimeError("Arctan worker failed: " + (stderr.strip()[-400:] or f"exit code {proc.returncode}"))

    notes = []
    if result.get("sdk_version"):
        notes.append(f"arctan-vi {result['sdk_version']}")
    optimal = result.get("optimal_sample_rate")
    if optimal and optimal != result["sample_rate"]:
        notes.append(f"SDK prefers {optimal} Hz; set ARCTAN_SAMPLE_RATE={optimal} to match")
    emulated = _emulated()
    if emulated:
        notes.append("Timed under x86 emulation in Docker, so slower than a native Linux or Windows run")
    result.update(
        paced=False,
        latency_kind="compute, " + ("emulated x86 in Docker" if emulated else "on this machine"),
        where="container" if mode == "docker" else "local",
        emulated=emulated,
        notes=notes,
    )
    return result
