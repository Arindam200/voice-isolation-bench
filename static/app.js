const TRACKS = [
  { id: "original", name: "Original", kind: "Unprocessed recording" },
  { id: "rnnoise", name: "RNNoise", kind: "" },
  { id: "krisp", name: "Krisp", kind: "" },
  { id: "arctan", name: "Arctan Eigen", kind: "" },
];
const COLORS = { original: "#a1a1aa", rnnoise: "#f2a93b", krisp: "#8b8cff", arctan: "#45c4a0" };
const LOGOS = { rnnoise: "logos/xiph.png", krisp: "logos/krisp.svg", arctan: "logos/arctan.svg" };
const MAKERS = { rnnoise: "Xiph.Org", krisp: "Krisp", arctan: "Arctan AI" };
const MIC = '<svg viewBox="0 0 24 24" width="55%" height="55%" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3"/></svg>';
const PLAY = "M4 2.5v11l9-5.5z";
const PAUSE = "M3.5 2.5h3v11h-3zM9.5 2.5h3v11h-3z";
const BUCKETS = 1400;

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
};

// The tool's own mark on a light tile (all three marks are drawn for light backgrounds).
function logoTile(id, size) {
  const tile = el("span", "logo" + (size ? " " + size : ""));
  tile.dataset.logo = id;
  if (LOGOS[id]) {
    const img = el("img");
    img.src = LOGOS[id];
    img.alt = "";
    tile.append(img);
  } else {
    tile.classList.add("plain");
    tile.innerHTML = MIC;
  }
  return tile;
}

const state = { job: null, providers: {}, active: "original", scale: 1, tracks: {}, poll: null };
let audioCtx = null;

/* ---------- formatting ---------- */

function fmtMs(v) {
  if (v == null || Number.isNaN(v)) return "–";
  if (v >= 10000) return (v / 1000).toFixed(1) + " s";
  if (v >= 100) return Math.round(v) + " ms";
  if (v >= 1) return v.toFixed(1) + " ms";
  return v.toFixed(2) + " ms";
}
function fmtClock(s) {
  s = Math.max(0, s || 0);
  return Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0");
}

/* ---------- track rows ---------- */

function buildTracks() {
  const host = $("tracks");
  TRACKS.forEach((def, i) => {
    const row = el("div", "track");
    row.dataset.id = def.id;

    const idBox = el("div", "track-id");
    const name = el("div", "track-name");
    name.append(el("span", null, def.name), el("kbd", null, String(i + 1)));
    const kind = el("div", "track-kind", def.kind);
    const status = el("div", "status", def.id === "original" ? "Add a recording to start" : "");
    const progress = el("div", "progress");
    const fill = el("div");
    progress.append(fill);
    progress.hidden = true;
    const text = el("div", "track-text");
    text.append(name, kind, status, progress);
    idBox.append(logoTile(def.id), text);

    const view = el("div", "view");
    const canvas = el("canvas");
    const img = el("img");
    img.alt = def.name + " spectrogram";
    const head = el("div", "head");
    const placeholder = el("div", "placeholder", "No audio yet");
    view.append(canvas, img, head, placeholder);

    const actions = el("div", "track-actions");
    const listen = el("button", "btn small listen", "Listen");
    listen.type = "button";
    listen.disabled = true;
    const save = el("a", "btn small ghost", "Save");
    save.hidden = true;
    actions.append(listen);
    let run = null;
    if (def.id !== "original") {
      run = el("button", "btn small ghost", "Run");
      run.type = "button";
      run.disabled = true;
      run.addEventListener("click", () => runOne(def.id));
      actions.append(run);
    }
    actions.append(save);
    row.append(idBox, view, actions);
    host.append(row);

    const audio = new Audio();
    audio.preload = "auto";
    // The play button follows what the audio element is really doing.
    audio.addEventListener("play", () => { if (state.active === def.id) setPlayIcon(true); });
    ["pause", "ended"].forEach((n) => audio.addEventListener(n, () => { if (state.active === def.id) setPlayIcon(false); }));

    listen.addEventListener("click", () => activate(def.id, true));
    view.addEventListener("click", (e) => {
      const t = state.tracks[def.id];
      if (!state.job || !t.ready) return;
      const rect = view.getBoundingClientRect();
      const frac = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));
      activate(def.id, false);
      t.audio.currentTime = frac * (t.audio.duration || state.job.seconds);
    });

    state.tracks[def.id] = { def, row, kind, status, progress, fill, canvas, img, head, placeholder, listen, save, run, audio, peaks: null, ready: false, running: false, metrics: null };
  });
  markActive();
}

function setStatus(id, text, cls) {
  const t = state.tracks[id];
  t.status.textContent = text;
  t.status.className = "status" + (cls ? " " + cls : "");
  t.status.title = text;
}

function resetTrack(id) {
  const t = state.tracks[id];
  t.audio.pause();
  t.audio.removeAttribute("src");
  t.peaks = null;
  t.ready = false;
  t.metrics = null;
  t.listen.disabled = true;
  t.save.hidden = true;
  t.img.removeAttribute("src");
  t.placeholder.hidden = false;
  t.head.style.opacity = 0;
  draw(id);
}

function markActive() {
  for (const t of Object.values(state.tracks)) {
    const on = t.def.id === state.active && t.ready;
    t.row.classList.toggle("active", on);
    t.listen.textContent = on ? "Listening" : "Listen";
  }
}

/* ---------- waveforms ---------- */

async function loadTrackAudio(id, audioUrl, specUrl) {
  const t = state.tracks[id];
  const bust = "?t=" + Date.now();
  t.audio.src = audioUrl + bust;
  t.img.src = specUrl + bust;
  t.save.href = audioUrl;
  t.save.download = `${id}.wav`;
  t.save.hidden = false;
  t.ready = true;
  t.listen.disabled = false;
  t.placeholder.hidden = true;
  $("play").disabled = false;

  audioCtx = audioCtx || new AudioContext();
  const buf = await audioCtx.decodeAudioData(await (await fetch(audioUrl + bust)).arrayBuffer());
  const data = buf.getChannelData(0);
  const step = data.length / BUCKETS;
  const peaks = new Float32Array(BUCKETS * 2);
  let top = 0;
  for (let b = 0; b < BUCKETS; b++) {
    let lo = 0, hi = 0;
    const end = Math.min(data.length, Math.floor((b + 1) * step));
    for (let i = Math.floor(b * step); i < end; i++) {
      const v = data[i];
      if (v < lo) lo = v;
      if (v > hi) hi = v;
    }
    peaks[b * 2] = lo;
    peaks[b * 2 + 1] = hi;
    top = Math.max(top, hi, -lo);
  }
  t.peaks = peaks;
  if (id === "original") {
    // Every track is drawn against the original's loudest peak, so quieter output looks quieter.
    state.scale = top || 1;
    Object.keys(state.tracks).forEach(draw);
  } else {
    draw(id);
  }
  markActive();
}

function draw(id) {
  const t = state.tracks[id];
  const dpr = window.devicePixelRatio || 1;
  const w = t.canvas.clientWidth, h = t.canvas.clientHeight;
  if (!w || !h) return;
  t.canvas.width = w * dpr;
  t.canvas.height = h * dpr;
  const ctx = t.canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, w, h);
  const mid = h / 2;
  ctx.fillStyle = "rgba(255,255,255,.06)";
  ctx.fillRect(0, mid - 0.5, w, 1);
  if (!t.peaks) return;
  // Rounded bars, mirrored around the centre line: 2 px wide with a 1 px gap.
  const BAR = 2, GAP = 1;
  const gain = (mid - 3) / state.scale;
  ctx.fillStyle = COLORS[id];
  ctx.beginPath();
  for (let x = 0; x + BAR <= w; x += BAR + GAP) {
    const from = Math.floor((x / w) * BUCKETS), to = Math.max(from + 1, Math.floor(((x + BAR) / w) * BUCKETS));
    let amp = 0;
    for (let b = from; b < to && b < BUCKETS; b++) amp = Math.max(amp, t.peaks[b * 2 + 1], -t.peaks[b * 2]);
    const a = Math.max(0.75, Math.min(mid - 1, amp * gain));
    if (ctx.roundRect) ctx.roundRect(x, mid - a, BAR, a * 2, 1);
    else ctx.rect(x, mid - a, BAR, a * 2);
  }
  ctx.fill();
}

// Second marks above the lanes, lined up with the waveform column.
function drawRuler(seconds) {
  const ruler = $("ruler");
  ruler.replaceChildren();
  if (!seconds) return;
  const step = seconds <= 16 ? 1 : seconds <= 40 ? 2 : seconds <= 100 ? 5 : 10;
  for (let s = 0; s <= seconds; s += step) {
    const frac = s / seconds;
    const tick = el("span", "tick" + (frac > 0.96 ? " end" : ""), fmtClock(s));
    tick.style.left = frac * 100 + "%";
    ruler.append(tick);
  }
}

/* ---------- transport ---------- */

function setPlayIcon(playing) {
  $("play-icon").setAttribute("d", playing ? PAUSE : PLAY);
  $("play").setAttribute("aria-label", playing ? "Pause" : "Play");
}

function activate(id, play) {
  const next = state.tracks[id];
  if (!next.ready) return;
  const prev = state.tracks[state.active];
  const wasPlaying = prev.ready && !prev.audio.paused;
  if (id !== state.active) {
    const at = prev.ready ? prev.audio.currentTime : 0;
    prev.audio.pause();
    state.active = id;
    try { next.audio.currentTime = at; } catch {}
  }
  if (play || wasPlaying) next.audio.play().catch(() => {});
  else setPlayIcon(false);
  markActive();
}

function togglePlay() {
  const t = state.tracks[state.active];
  if (!t.ready) return;
  if (t.audio.paused) {
    if (t.audio.ended) t.audio.currentTime = 0;
    t.audio.play().catch(() => {});
  } else {
    t.audio.pause();
  }
}

function tick() {
  const t = state.tracks[state.active];
  if (state.job && t.ready) {
    const total = t.audio.duration || state.job.seconds;
    const now = t.audio.currentTime || 0;
    $("time").textContent = `${fmtClock(now)} / ${fmtClock(total)}`;
    const frac = total ? Math.min(1, now / total) : 0;
    for (const other of Object.values(state.tracks)) {
      other.head.style.opacity = other.ready ? (other === t ? 1 : 0.3) : 0;
      other.head.style.left = `calc(${frac * 100}% - 1px)`;
    }
  }
  requestAnimationFrame(tick);
}

/* ---------- providers ---------- */

async function loadProviders() {
  const list = await (await fetch("/api/providers")).json();
  const lineup = $("lineup");
  lineup.replaceChildren();
  const ready = list.filter((p) => p.available).length;
  $("ready-count").textContent = `${ready} of ${list.length} tools ready`;
  for (const p of list) {
    state.providers[p.id] = p;
    const card = el("div", "engine");
    card.dataset.id = p.id;
    const top = el("div", "engine-top");
    const status = el("span", "engine-status " + (p.available ? "ok" : "off"));
    status.append(el("i"), el("span", null, p.available ? "Ready" : "Not ready"));
    top.append(el("span", "engine-name", p.name), status);
    const maker = MAKERS[p.id] === p.name ? "" : `by ${MAKERS[p.id]} · `;
    const body = el("div", "engine-body");
    body.append(top, el("div", "engine-kind", maker + p.kind), el("div", "engine-detail", p.detail));
    card.append(logoTile(p.id, "lg"), body);
    lineup.append(card);
    const t = state.tracks[p.id];
    t.kind.textContent = p.kind;
    if (!t.running && !t.metrics) setStatus(p.id, p.available ? "Ready" : p.detail, p.available ? "" : "err");
    t.run.disabled = !state.job || !p.available || t.running;
  }
}

/* ---------- input ---------- */

function showError(msg) {
  $("input-error").textContent = msg || "";
  $("input-error").hidden = !msg;
}

async function setFile(file) {
  showError("");
  Object.keys(state.tracks).forEach(resetTrack);
  state.active = "original";
  state.job = null;
  drawRuler(0);
  setPlayIcon(false);
  $("speed").hidden = true;
  $("speed-empty").hidden = false;
  $("loaded").hidden = false;
  $("loaded-name").textContent = file.name;
  $("loaded-meta").textContent = "Converting…";
  $("run-all").disabled = true;
  setStatus("original", "Converting…");

  const body = new FormData();
  body.append("file", file);
  const resp = await fetch("/api/jobs", { method: "POST", body });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    $("loaded").hidden = true;
    setStatus("original", "Add a recording to start");
    showError(data.detail || "Upload failed");
    return;
  }
  state.job = data;
  drawRuler(data.seconds);
  $("loaded-meta").textContent = `${data.seconds.toFixed(1)} s · converted to mono WAV`;
  $("run-all").disabled = false;
  setStatus("original", `${data.seconds.toFixed(1)} s`, "done");
  await loadTrackAudio("original", data.audio_url, data.spectrogram_url);
  await loadProviders();
}

function clearAll() {
  Object.keys(state.tracks).forEach(resetTrack);
  state.job = null;
  drawRuler(0);
  state.active = "original";
  setPlayIcon(false);
  $("play").disabled = true;
  $("time").textContent = "0:00 / 0:00";
  $("loaded").hidden = true;
  $("speed").hidden = true;
  $("speed-empty").hidden = false;
  $("file").value = "";
  setStatus("original", "Add a recording to start");
  markActive();
  loadProviders();
}

/* ---------- recording ---------- */

const rec = { recorder: null, stream: null, chunks: [], started: 0, timer: null, ctx: null };

async function toggleRecord() {
  if (rec.recorder) return rec.recorder.stop();
  showError("");
  try {
    rec.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1 },
    });
  } catch (err) {
    return showError("Microphone not available: " + err.message);
  }
  const mime = ["audio/webm;codecs=opus", "audio/mp4"].find((m) => MediaRecorder.isTypeSupported(m));
  rec.recorder = new MediaRecorder(rec.stream, { mimeType: mime, audioBitsPerSecond: 256000 });
  rec.chunks = [];
  rec.recorder.ondataavailable = (e) => e.data.size && rec.chunks.push(e.data);
  rec.recorder.onstop = () => {
    const type = rec.recorder.mimeType || "audio/webm";
    const blob = new Blob(rec.chunks, { type });
    rec.stream.getTracks().forEach((t) => t.stop());
    clearInterval(rec.timer);
    rec.ctx && rec.ctx.close();
    rec.recorder = rec.ctx = null;
    $("rec-btn").classList.remove("live");
    $("rec-label").textContent = "Record from microphone";
    $("meter-fill").style.width = "0";
    const stamp = new Date().toISOString().slice(11, 19).replaceAll(":", "");
    setFile(new File([blob], `recording-${stamp}.${type.includes("mp4") ? "m4a" : "webm"}`, { type }));
  };

  rec.ctx = new AudioContext();
  const analyser = rec.ctx.createAnalyser();
  analyser.fftSize = 1024;
  rec.ctx.createMediaStreamSource(rec.stream).connect(analyser);
  const buf = new Float32Array(analyser.fftSize);
  rec.started = performance.now();
  rec.timer = setInterval(() => {
    analyser.getFloatTimeDomainData(buf);
    let peak = 0;
    for (const v of buf) peak = Math.max(peak, Math.abs(v));
    $("meter-fill").style.width = Math.min(100, peak * 140) + "%";
    $("rec-label").textContent = "Stop · " + fmtClock((performance.now() - rec.started) / 1000);
  }, 60);
  $("rec-btn").classList.add("live");
  rec.recorder.start();
}

/* ---------- running ---------- */

async function runOne(id) {
  const t = state.tracks[id];
  if (!state.job || t.running) return;
  const job = state.job;
  t.running = true;
  t.run.disabled = true;
  t.fill.style.width = "0";
  t.progress.hidden = false;
  setStatus(id, id === "krisp" ? "Streaming at real-time pace…" : "Processing…");
  startPolling();
  let data;
  try {
    data = await (await fetch(`/api/jobs/${job.id}/run/${id}`, { method: "POST" })).json();
  } catch (err) {
    data = { ok: false, error: "Request failed: " + err.message };
  }
  t.running = false;
  t.progress.hidden = true;
  if (state.job !== job) return; // the recording was replaced while this ran
  t.run.disabled = false;
  t.run.textContent = "Re-run";
  if (!data.ok) {
    t.metrics = null;
    setStatus(id, data.error || "Failed", "err");
  } else {
    t.metrics = data;
    const lat = data.frame_latency_ms, srv = data.server_latency_ms;
    const done = srv
      ? (srv.p50 >= 1 ? `Done · ${fmtMs(srv.p50)} on Krisp` : `Done · ${fmtMs(lat.p50)} round trip`)
      : lat ? `Done · ${fmtMs(lat.p50)} per frame` : "Done";
    setStatus(id, done, "done");
    await loadTrackAudio(id, data.audio_url, data.spectrogram_url);
  }
  renderSpeed();
}

async function runAll() {
  await loadProviders();
  const ids = Object.values(state.providers).filter((p) => p.available).map((p) => p.id);
  if (!ids.length) return showError("No tool is ready. Check the status chips at the top.");
  $("run-all").disabled = true;
  await Promise.all(ids.map(runOne));
  $("run-all").disabled = false;
}

function startPolling() {
  if (state.poll) return;
  state.poll = setInterval(async () => {
    const running = Object.values(state.tracks).filter((t) => t.running);
    if (!running.length || !state.job) {
      clearInterval(state.poll);
      state.poll = null;
      return;
    }
    try {
      const prog = await (await fetch(`/api/jobs/${state.job.id}/progress`)).json();
      for (const t of running) if (prog[t.def.id] != null) t.fill.style.width = prog[t.def.id] * 100 + "%";
    } catch {}
  }, 400);
}

/* ---------- speed ---------- */

function renderSpeed() {
  const done = TRACKS.map((d) => state.tracks[d.id]).filter((t) => t.metrics);
  $("speed").hidden = !done.length;
  $("speed-empty").hidden = !!done.length;
  if (!done.length) return;

  const withLat = done.filter((t) => t.metrics.frame_latency_ms);
  const scale = Math.max(...withLat.map((t) => t.metrics.frame_latency_ms.p95), 0.001);

  const bars = $("bars");
  bars.replaceChildren(el("p", "bars-caption", "Median time for one frame of audio to come back cleaned; the white tick is the 95th percentile. RNNoise and Arctan run on this machine, so their bar is compute time. Krisp runs in the cloud, so its bar is split: solid is Krisp's own processing (round trip minus a bare network ping), striped is the network trip from this machine."));
  for (const t of withLat) {
    const lat = t.metrics.frame_latency_ms, srv = t.metrics.server_latency_ms;
    const row = el("div", "bar-row");
    const label = el("span", "bar-label");
    label.append(logoTile(t.def.id, "sm"), el("span", null, t.def.name));
    const track = el("div", "bar-track");
    const own = srv ? srv.p50 : lat.p50;
    const fill = el("div", "bar-fill");
    fill.style.width = (own / scale) * 100 + "%";
    fill.style.background = COLORS[t.def.id];
    track.append(fill);
    const val = el("span", "bar-val", fmtMs(own));
    if (srv) {
      const net = el("div", "bar-net");
      net.style.left = (own / scale) * 100 + "%";
      net.style.width = ((lat.p50 - own) / scale) * 100 + "%";
      net.style.setProperty("--c", COLORS[t.def.id]);
      track.append(net);
      if (own >= 1) val.append(el("small", null, `+ ${fmtMs(lat.p50 - own)} network`));
      else {
        val.textContent = fmtMs(lat.p50);
        val.append(el("small", null, "almost all network"));
      }
    }
    const p95 = el("div", "bar-p95");
    p95.style.left = `calc(${Math.min(100, (lat.p95 / scale) * 100)}% - 2px)`;
    track.append(p95);
    row.append(label, track, val);
    bars.append(row);
  }

  const body = $("speed-body");
  const notes = $("notes");
  body.replaceChildren();
  notes.replaceChildren();
  for (const t of done) {
    const m = t.metrics, lat = m.frame_latency_ms, srv = m.server_latency_ms;
    const tr = el("tr");
    const tool = el("td");
    const name = el("div", "tool");
    name.append(logoTile(t.def.id, "sm"), el("span", null, t.def.name));
    tool.append(name, el("small", null, { local: "On this machine", cloud: "Cloud API", container: "Docker container" }[m.where] || ""));

    const cell = (main, sub) => {
      const td = el("td", "num", main);
      if (sub) td.append(el("small", null, sub));
      return td;
    };
    const speed = m.paced
      ? "streamed at real-time pace"
      : m.rtf ? (m.rtf < 1 ? `${(1 / m.rtf).toFixed(m.rtf > 0.1 ? 1 : 0)}× faster than real time` : `${m.rtf.toFixed(1)}× slower than real time`) : "";
    tr.append(
      tool,
      srv
        ? (srv.p50 >= 1
          ? cell(`${fmtMs(srv.p50)} / ${fmtMs(srv.p95)}`, `on Krisp's side · full round trip ${fmtMs(lat.p50)} incl. ${fmtMs(m.network_ping_ms)} network ping`)
          : cell(`${fmtMs(lat.p50)} / ${fmtMs(lat.p95)}`, `full round trip · a bare ping takes ${fmtMs(m.network_ping_ms)}, so Krisp's own share is too small to measure`))
        : cell(lat ? `${fmtMs(lat.p50)} / ${fmtMs(lat.p95)}` : "–", m.latency_kind),
      cell(m.signal_delay_ms == null ? "–" : fmtMs(Math.max(0, m.signal_delay_ms)), m.signal_delay_ms == null ? "could not align" : ""),
      m.paced ? cell("Live stream", "real time, like a call") : cell(fmtMs(m.process_ms), speed),
      cell(fmtMs(m.setup_ms)),
      cell(`${m.sample_rate / 1000} kHz / ${+m.frame_ms.toFixed(1)} ms`, `${m.frames} frames`),
    );
    body.append(tr);

    const provider = state.providers[t.def.id];
    const li = el("li");
    li.append(el("b", null, t.def.name + ": "), [provider && provider.claim, ...(m.notes || [])].filter(Boolean).join(" · "));
    notes.append(li);
  }
  $("folder").textContent = state.job ? `Audio, spectrograms and results.json are saved in ${state.job.folder}` : "";
}

/* ---------- wiring ---------- */

buildTracks();
loadProviders();
requestAnimationFrame(tick);

$("file").addEventListener("change", (e) => e.target.files[0] && setFile(e.target.files[0]));
const drop = $("drop");
["dragenter", "dragover"].forEach((n) => drop.addEventListener(n, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((n) => drop.addEventListener(n, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => e.dataTransfer.files[0] && setFile(e.dataTransfer.files[0]));
$("rec-btn").addEventListener("click", toggleRecord);
$("run-all").addEventListener("click", runAll);
$("clear").addEventListener("click", clearAll);
$("play").addEventListener("click", togglePlay);

document.querySelectorAll(".seg button").forEach((btn) =>
  btn.addEventListener("click", () => {
    document.querySelectorAll(".seg button").forEach((b) => b.classList.toggle("on", b === btn));
    $("tracks").classList.toggle("spec", btn.dataset.view === "spec");
    if (btn.dataset.view === "wave") Object.keys(state.tracks).forEach(draw);
  }),
);

document.addEventListener("keydown", (e) => {
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  const tag = e.target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA") return;
  if (e.code === "Space") {
    // Space is always the transport, even with a button focused (Enter still presses buttons).
    e.preventDefault();
    togglePlay();
  } else if (e.key >= "1" && e.key <= "4") {
    activate(TRACKS[+e.key - 1].id, false);
  }
});

let resizeTimer;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => Object.keys(state.tracks).forEach(draw), 120);
});
window.addEventListener("focus", loadProviders);
