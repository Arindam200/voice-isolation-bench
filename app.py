"""Voice isolation bench: one recording through RNNoise, Krisp and Arctan Eigen.

Run:  uv run uvicorn app:app --port 8791   (then open http://localhost:8791)
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from providers import arctan_provider, krisp_provider, rnnoise_provider
from providers.common import estimate_delay_ms, read_wav

ROOT = Path(__file__).resolve().parent
RUNS = ROOT / "runs"
RUNS.mkdir(exist_ok=True)
ENV_FILE = ROOT / ".env"
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
MAX_SECONDS = 10 * 60
# Every track is played back at the rate speech-to-text models take in, so a listener
# compares how well each tool isolated the voice, not how bright its output file is.
PLAYBACK_RATE = 16000
# Containers an upload may be in (as ffprobe names them). Anything else is refused: playlist
# formats such as HLS or ffconcat make ffmpeg open other files or URLs named inside them.
UPLOAD_FORMATS = {
    "wav", "w64", "mp3", "mov", "mp4", "m4a", "matroska", "webm", "ogg", "flac",
    "aac", "aiff", "caf", "amr", "au", "avi", "asf",
}
FFMPEG_TIMEOUT = 300
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

PROVIDERS = {
    "rnnoise": {
        "name": "RNNoise",
        "kind": "Open source, runs locally",
        "claim": "Noise suppression, not built for competing voices",
        "module": rnnoise_provider,
        "input": "in48k.wav",
    },
    "krisp": {
        "name": "Krisp",
        "kind": "Voice Isolation API, cloud WebSocket",
        "claim": "Vendor figure: 15 ms algorithmic latency, runs on CPU",
        "module": krisp_provider,
        "input": "in_krisp.wav",
    },
    "arctan": {
        "name": "Arctan Eigen",
        "kind": "Voice isolation SDK",
        "claim": "Python SDK ships Linux and Windows builds only",
        "module": arctan_provider,
        "input": "in_arctan.wav",
    },
}

app = FastAPI(title="Voice Isolation Bench")
progress: dict[tuple[str, str], float] = {}
local_cpu = asyncio.Lock()  # RNNoise and Arctan never overlap, so they don't steal each other's CPU


@app.middleware("http")
async def local_only(request, call_next):
    # The server spends your API credits, so it only answers requests addressed to this
    # machine (stops DNS rebinding) and refuses POSTs sent from another site's page (CSRF).
    allowed = LOCAL_HOSTS | {h.strip().lower() for h in os.getenv("ALLOWED_HOSTS", "").split(",") if h.strip()}
    host = request.headers.get("host", "")
    if urlsplit("//" + host).hostname not in allowed:
        return JSONResponse({"detail": f"Host {host!r} not allowed. Add it to ALLOWED_HOSTS."}, status_code=403)
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin and urlsplit(origin).netloc != host:
        return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def revalidate_page_assets(request, call_next):
    # The page's own HTML, CSS and JS are always revalidated, so edits show up on reload.
    response = await call_next(request)
    if not request.url.path.startswith(("/files/", "/api/")):
        response.headers["Cache-Control"] = "no-cache"
    return response


def _load_env() -> None:
    """Re-read .env, so keys added while the server runs are picked up."""
    load_dotenv(ENV_FILE, override=True)
    # Accept the Arctan key under either name.
    if not os.getenv("ARCTAN_SDK_KEY") and os.getenv("ARCTAN_API_KEY"):
        os.environ["ARCTAN_SDK_KEY"] = os.environ["ARCTAN_API_KEY"]


def _job_dir(job_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", job_id):
        raise HTTPException(404, "Unknown job")
    path = RUNS / job_id
    if not path.is_dir():
        raise HTTPException(404, "Unknown job")
    return path


def _ffmpeg(*args: str) -> None:
    done = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", *args],
        capture_output=True, text=True, timeout=FFMPEG_TIMEOUT,
    )
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip()[-300:] or "ffmpeg failed")


def _check_upload(src: Path) -> None:
    """Refuse anything that isn't a plain audio or video container."""
    done = subprocess.run(
        ["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-show_entries", "format=format_name",
         "-of", "default=nw=1:nk=1", str(src)],
        capture_output=True, text=True, timeout=60,
    )
    names = set(done.stdout.strip().split(","))
    if done.returncode != 0 or not names & UPLOAD_FORMATS:
        raise RuntimeError("not an audio or video file this app accepts")


def _to_wav(src: Path, dst: Path, rate: int) -> None:
    _ffmpeg("-protocol_whitelist", "file", "-i", str(src), "-vn", "-ac", "1", "-ar", str(rate), "-c:a", "pcm_s16le", str(dst))


def _spectrogram(wav: Path, png: Path) -> None:
    # Everything is drawn at 16 kHz so the pictures share a 0-8 kHz frequency axis.
    _ffmpeg("-i", str(wav), "-lavfi", "aresample=16000,showspectrumpic=s=1600x260:legend=0:color=magma:drange=90", str(png))


@app.get("/api/providers")
def providers() -> list[dict]:
    _load_env()
    out = []
    for pid, meta in PROVIDERS.items():
        ok, detail = meta["module"].available()
        out.append({"id": pid, "name": meta["name"], "kind": meta["kind"], "claim": meta["claim"], "available": ok, "detail": detail})
    return out


@app.post("/api/jobs")
async def create_job(file: UploadFile) -> dict:
    job_id = uuid.uuid4().hex[:12]
    job = RUNS / job_id
    job.mkdir()
    upload = job / "upload.bin"
    size = 0
    with upload.open("wb") as fh:
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                raise HTTPException(413, "File is larger than 200 MB")
            fh.write(chunk)

    def prepare() -> float:
        _check_upload(upload)
        _to_wav(upload, job / "in48k.wav", 48000)
        samples, rate = read_wav(job / "in48k.wav")
        seconds = len(samples) / rate
        if seconds < 0.5:
            raise RuntimeError("The recording is shorter than half a second")
        if seconds > MAX_SECONDS:
            raise RuntimeError("The recording is longer than 10 minutes")
        _to_wav(upload, job / "in16k.wav", 16000)
        _spectrogram(job / "in48k.wav", job / "original.png")
        return seconds

    try:
        seconds = await asyncio.to_thread(prepare)
    except Exception as exc:
        raise HTTPException(400, f"Could not read that audio: {exc}") from exc

    (job / "results.json").write_text(json.dumps({"source": file.filename, "seconds": seconds, "providers": {}}, indent=2))
    return {
        "id": job_id,
        "name": file.filename,
        "seconds": seconds,
        "audio_url": f"/files/{job_id}/in16k.wav",
        "spectrogram_url": f"/files/{job_id}/original.png",
        "folder": str(job),
    }


@app.post("/api/jobs/{job_id}/run/{provider_id}")
async def run_provider(job_id: str, provider_id: str) -> dict:
    job = _job_dir(job_id)
    meta = PROVIDERS.get(provider_id)
    if meta is None:
        raise HTTPException(404, "Unknown provider")
    _load_env()
    module = meta["module"]
    ok, detail = module.available()
    if not ok:
        return {"provider": provider_id, "ok": False, "error": detail}

    key = (job_id, provider_id)
    progress[key] = 0.0

    def tick(fraction: float) -> None:
        progress[key] = fraction

    in_path = job / meta["input"]
    out_path = job / f"{provider_id}.wav"
    started = time.perf_counter()
    try:
        if provider_id in ("arctan", "krisp"):
            # Each gets the upload converted straight to the rate its model takes (Krisp VIVA-pro: 32 kHz).
            await asyncio.to_thread(_to_wav, job / "upload.bin", in_path, module.sample_rate())
        if provider_id == "krisp":
            metrics = await module.run(in_path, out_path, tick)
        else:
            async with local_cpu:
                metrics = await asyncio.to_thread(module.run, in_path, out_path, tick)

        def finish() -> None:
            inp, rate = read_wav(in_path)
            out, _ = read_wav(out_path)
            metrics["signal_delay_ms"] = estimate_delay_ms(inp, out, rate)
            _spectrogram(out_path, job / f"{provider_id}.png")
            if rate != PLAYBACK_RATE:
                _to_wav(out_path, job / f"{provider_id}_play.wav", PLAYBACK_RATE)

        await asyncio.to_thread(finish)
    except Exception as exc:
        progress.pop(key, None)
        return {"provider": provider_id, "ok": False, "error": str(exc) or type(exc).__name__}

    progress.pop(key, None)
    play_name = f"{provider_id}_play.wav" if (job / f"{provider_id}_play.wav").exists() else f"{provider_id}.wav"
    metrics.update(
        provider=provider_id,
        ok=True,
        wall_ms=(time.perf_counter() - started) * 1000,
        audio_url=f"/files/{job_id}/{play_name}",
        spectrogram_url=f"/files/{job_id}/{provider_id}.png",
    )
    results_file = job / "results.json"
    results = json.loads(results_file.read_text())
    results["providers"][provider_id] = metrics
    results_file.write_text(json.dumps(results, indent=2))
    return metrics


@app.get("/api/jobs/{job_id}/progress")
def job_progress(job_id: str) -> dict:
    _job_dir(job_id)
    return {pid: frac for (jid, pid), frac in progress.items() if jid == job_id}


app.mount("/files", StaticFiles(directory=RUNS), name="files")
app.mount("/", StaticFiles(directory=ROOT / "static", html=True), name="static")
