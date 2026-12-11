# Voice Isolation Bench

Run one recording through **RNNoise**, **Krisp** and **Arctan Eigen**, then A/B the results side by side and score how much of the background each one removed.

![Voice Isolation Bench: the same 19-second clip processed by RNNoise, Krisp and Arctan Eigen, lined up for A/B listening](docs/screenshot.png)

Noise suppression and voice isolation are different jobs. A noise suppressor removes hums, fans and keyboard clicks. A voice isolator also removes *other people talking*, so it keeps only the speaker in front of the mic. This app puts an open-source noise suppressor next to two voice-isolation products, all on the same input. That makes the difference easy to hear.

## Results on a test clip

`samples/office-call-test.wav` is a 19-second scripted office call. One person talks to the mic, a second person talks in the background, and there is noise underneath. The three parts are in [`samples/stems/`](samples/stems/), and the clip is exactly their sum, so each tool's output can be scored against the clean voice.

### Listen

The four 16 kHz tracks from one run, the same ones the app plays:

[Original](samples/results/original.wav?raw=true) · [RNNoise](samples/results/rnnoise.wav?raw=true) · [Krisp](samples/results/krisp.wav?raw=true) · [Arctan Eigen](samples/results/arctan.wav?raw=true)

The quickest A/B is in the app: drop in the clip, run all three, and press <kbd>1</kbd>–<kbd>4</kbd> mid-sentence to switch tracks without losing your place.

![Spectrograms of the original clip and the three cleaned versions](docs/spectrograms.png)

### How much each one removed

Scored by [`scripts/score_isolation.py`](scripts/score_isolation.py) against the clip's separate parts:

| | Background voice left | Noise left | Main voice kept | Match to clean voice (SI-SDR) |
| --- | ---: | ---: | ---: | ---: |
| Original (no processing) | 0.0 dB | 0.0 dB | 0.0 dB | 11.6 dB |
| RNNoise | −44.3 dB | −43.1 dB | −0.7 dB | 12.1 dB |
| Krisp (`VIVA-pro`) | −55.9 dB | −51.5 dB | −0.6 dB | 16.4 dB |
| Arctan Eigen | −29.1 dB | −21.2 dB | −6.0 dB | 11.5 dB |

"Left" columns: lower is better. "Main voice kept": closer to 0 dB is better. SI-SDR: higher is better.

### Speed, with the network split out

RNNoise and Arctan ran on the laptop, while Krisp ran in Krisp's cloud. A single "latency" number would mix model time with network time, so the two are kept apart here:

| | Where it ran | Processing per frame (median / p95) | Network round trip (median) | Signal delay |
| --- | --- | ---: | ---: | ---: |
| RNNoise | This Mac (M3), 48 kHz, 10 ms frames | 0.51 / 0.88 ms | none, local | 20 ms |
| Arctan Eigen | This Mac, in Docker under x86 emulation, 16 kHz, 10 ms frames | 0.51 / 0.78 ms | none, local | 10 ms |
| Krisp | Krisp's cloud API, 32 kHz, 30 ms frames | too small to measure over this link | 264 ms (a bare ping took 278 ms) | 15 ms |

- **Signal delay** is measured from the audio itself (how far the output lags the input), so it is the one number that compares all three directly. Krisp's 15 ms matches its published 15 ms algorithmic latency.
- **Krisp's processing time** is its round trip minus a bare WebSocket ping on the same connection. Here the audio came back about as fast as the ping, so Krisp's own share was lost in network jitter. The round trip depends on your distance to Krisp's servers, not on the model.
- **Running Krisp on your own machine:** Krisp also ships SDKs that run on-device or on your own servers ([Krisp Developers](https://developers.krisp.ai/)), which takes the network out entirely. This bench only uses the cloud API.
- Arctan ran under x86 emulation in Docker, which slows its timings but doesn't change its audio.

All of this comes from one short scripted clip, on an Apple M3, in December 2026. Run your own audio through it before you draw conclusions.

### Score your own run of the clip

```bash
uv run python scripts/score_isolation.py runs/<id>
```

It prints the isolation table and writes `runs/<id>/isolation_scores.json`. It only works on runs made from `samples/office-call-test.wav`, because it needs the clip's separate parts.

## Features

- **Drop a file or record from the mic.** WAV, MP3, M4A, WebM and video files all work. The browser's own noise suppression, echo cancellation and auto gain are switched off while recording, so the tools get the raw input.
- **A/B playback.** One transport for four tracks (original plus three tools). Press <kbd>1</kbd>–<kbd>4</kbd> to switch tracks without losing your place. <kbd>Space</kbd> plays and pauses.
- **Waveform and spectrogram views** for every track.
- **Latency, with network kept apart from processing**: time per frame (median and 95th percentile), signal delay, whole-clip time and setup cost. Krisp runs in the cloud, so its round trip is split into Krisp's own processing and the network trip.
- **Every run is saved** to `runs/<id>/`: the converted input, each tool's WAV, spectrograms and `results.json`.
- **A scripted test clip with its separate parts**, plus a script that scores how much of the background voice and noise each tool removed.

## The three tools

| Tool | Made by | How it runs here | Input it gets |
| --- | --- | --- | --- |
| [RNNoise](https://github.com/xiph/rnnoise) | Xiph.Org | Locally, through [`pyrnnoise`](https://pypi.org/project/pyrnnoise/) | 48 kHz mono, 10 ms frames |
| [Krisp](https://developers.krisp.ai/) | Krisp | Voice Isolation WebSocket API. `VIVA-pro` is the wideband model; set `KRISP_MODEL=VIVA-tel` for the 16 kHz one | 32 kHz mono, 30 ms frames, sent at real-time pace |
| [Arctan Eigen](https://www.arctan.ai/eigen) | Arctan AI | The `arctan-vi` Python SDK, natively or in Docker | 16 kHz mono (change with `ARCTAN_SAMPLE_RATE`), in the SDK's native block size |

## Quick start

You need:

- Python 3.12+ and [uv](https://docs.astral.sh/uv/)
- `ffmpeg` on your `PATH`
- A [Krisp API key](https://developers.krisp.ai/) for Krisp
- An [Arctan Eigen SDK key](https://www.arctan.ai/eigen) for Arctan. On macOS you also need [Docker Desktop](https://www.docker.com/products/docker-desktop/) running (see below)

RNNoise needs no key, so the app is useful even before you have the other two.

```bash
git clone https://github.com/Arindam200/voice-isolation-compare.git
cd voice-isolation-compare
cp .env.example .env          # then add KRISP_API_KEY and ARCTAN_SDK_KEY
uv run uvicorn app:app --port 8791
```

Open <http://localhost:8791>, drop in `samples/office-call-test.wav` (or your own clip) and press **Run all three**.

The cards at the top show which tools are ready and why the others are not. Keys are re-read from `.env` on every run, so you can add one without restarting the server.

### Configuration

| Variable | Required | What it does |
| --- | --- | --- |
| `KRISP_API_KEY` | For Krisp | API key from the Krisp Developers Portal (API Keys) |
| `ARCTAN_SDK_KEY` | For Arctan | Arctan Eigen SDK key. `ARCTAN_API_KEY` is accepted too |
| `KRISP_MODEL` | No | `VIVA-pro` (default, 32 kHz) or `VIVA-tel` (16 kHz) |
| `ARCTAN_SAMPLE_RATE` | No | Rate the Arctan input is converted to. Default `16000` |
| `KRISP_TOKEN_URL`, `KRISP_WS_URL` | No | Override Krisp's session-token and streaming endpoints |
| `ALLOWED_HOSTS` | No | Extra host names the server answers to, comma-separated, for opening it from another machine (with `--host 0.0.0.0`). By default it only answers `localhost` |

### Arctan on macOS

`arctan-vi` only ships builds for Linux x86-64 and Windows. On those systems, run `uv pip install arctan-vi` and the app runs the Arctan worker directly, with no Docker. On a Mac, the app builds a small `linux/amd64` image from [`docker/Dockerfile.arctan`](docker/Dockerfile.arctan) the first time Arctan runs, then runs the worker inside it. Your key is passed to the container as an environment variable and is never put on the command line.

On Apple Silicon that container runs under x86 emulation. The audio is identical, but Arctan's timings are slower than a native run would be. The page labels them when that happens.

## How the numbers are measured

- **Added latency per frame**: the time for one frame to come back cleaned. For RNNoise and Arctan this is compute time on your machine. For Krisp it is the network round trip from your machine (send a frame, receive the cleaned frame), so it includes your distance to Krisp's servers.
- **Krisp's share**: the speed chart splits Krisp's round trip into Krisp's own processing and the network trip. Krisp's share is the round trip minus a bare WebSocket ping, measured on the same connection throughout the stream. That makes it comparable to the local tools' compute time.
- **Signal delay**: how far the output audio lags the input, estimated by cross-correlation. This delay is built into each algorithm and comes on top of the per-frame time.
- **Whole clip**: time to process the full recording. Krisp is streamed in real time, so for Krisp this equals the clip length.
- **Setup**: model load. For Krisp it is the session-token request plus the WebSocket handshake.

RNNoise and Arctan never run at the same time, so they don't compete for CPU. Krisp streams in parallel with them.

Every track is played back at 16 kHz, the rate speech-to-text models take in. That way the listening test compares how well each tool isolated the voice, not the bandwidth of its output file. RNNoise still processes at 48 kHz, and its full-rate output is kept as `rnnoise.wav` next to the 16 kHz `rnnoise_play.wav`.

## What a run saves

```
runs/<id>/
├── upload.bin              # the file you dropped in, untouched
├── in48k.wav  in16k.wav    # converted input (48 kHz for RNNoise, 16 kHz for playback)
├── in_krisp.wav in_arctan.wav  # input at each cloud/SDK model's rate
├── rnnoise.wav  krisp.wav  arctan.wav  # each tool's output at its own rate
├── *_play.wav              # 16 kHz playback copies, for tools whose rate differs
├── original.png  rnnoise.png  krisp.png  arctan.png  # spectrograms
└── results.json            # every metric shown on the page
```

`runs/` is git-ignored.

## API

The page is a static frontend over a small FastAPI app. You can script against the same endpoints:

| Method | Path | Does |
| --- | --- | --- |
| `GET` | `/api/providers` | Lists the tools, whether each is ready, and why not |
| `POST` | `/api/jobs` | Uploads a file (multipart field `file`), converts it, returns a job id |
| `POST` | `/api/jobs/{id}/run/{provider}` | Runs one tool (`rnnoise`, `krisp` or `arctan`) and returns its metrics |
| `GET` | `/api/jobs/{id}/progress` | Progress (0–1) of the tools still running |
| `GET` | `/files/{id}/...` | Anything saved in that run's folder |

```bash
JOB=$(curl -s -F file=@samples/office-call-test.wav localhost:8791/api/jobs | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
curl -s -X POST localhost:8791/api/jobs/$JOB/run/rnnoise | python3 -m json.tool
```

Uploads are capped at 200 MB and 10 minutes of audio, and must be a plain audio or video container (WAV, MP3, MP4/M4A, WebM/MKV, Ogg, FLAC, AAC, AIFF and a few more). Playlist formats such as HLS are refused. The server only answers requests addressed to `localhost`, and refuses POSTs sent from other websites, so a page open in your browser can't spend your API credits.

## Project layout

```
.
├── app.py                      # FastAPI app: upload, convert, run each tool, save results
├── providers/
│   ├── common.py               # WAV I/O, latency stats, delay estimation
│   ├── rnnoise_provider.py     # RNNoise via pyrnnoise
│   ├── krisp_provider.py       # Krisp WebSocket client, real-time pacing, ping split
│   ├── arctan_provider.py      # runs the Arctan worker natively or in Docker
│   └── arctan_worker.py        # standalone worker (stdlib + numpy + arctan)
├── docker/Dockerfile.arctan    # linux/amd64 image for Arctan on macOS
├── static/                     # the page: index.html, app.js, style.css, logos
├── samples/
│   ├── office-call-test.wav    # 19 s test clip
│   ├── stems/                  # its parts: main.wav, background.wav, noise.wav
│   └── results/                # each tool's 16 kHz output from one run, for listening
└── scripts/score_isolation.py  # scores a run of the sample clip against its parts
```

## License

[MIT](LICENSE). The RNNoise, Krisp and Arctan logos in `static/logos/` belong to their owners and are used only to label each tool. Krisp and Arctan Eigen are commercial products with their own terms; this repo only calls them with your own keys.
