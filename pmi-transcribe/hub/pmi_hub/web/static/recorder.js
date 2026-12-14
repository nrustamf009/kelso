// PMI Transcribe web recorder (laptops, Chrome/Edge/Firefox).
// Records with MediaRecorder in time slices, stores every slice in IndexedDB first, then uploads with
// retries. The hub concatenates the slices of one recording (kind "stream"). Survives Wi-Fi drops and
// page reloads (pending chunks are uploaded on the next visit).
"use strict";

const params = new URLSearchParams(location.search);
const SLICE_MS = Math.max(1000, parseInt(params.get("slice") || "15000", 10));
const LS_TOKEN = "pmi.deviceToken";
const $ = (id) => document.getElementById(id);
const state = { token: localStorage.getItem(LS_TOKEN), me: null, rec: null, uploading: false,
                recorded: 0, uploaded: 0, waiting: 0, lastSeq: -1, levelDb: -90, online: navigator.onLine };
window.__recorder = state; // for automated tests

// ---------- IndexedDB ----------
let dbp = null;
function db() {
  if (!dbp) dbp = new Promise((resolve, reject) => {
    const r = indexedDB.open("pmi-recorder", 1);
    r.onupgradeneeded = () => {
      r.result.createObjectStore("chunks", { keyPath: ["rid", "seq"] });
      r.result.createObjectStore("recordings", { keyPath: "rid" });
    };
    r.onsuccess = () => resolve(r.result);
    r.onerror = () => reject(r.error);
  });
  return dbp;
}
async function tx(store, mode, fn) {
  const d = await db();
  return new Promise((resolve, reject) => {
    const t = d.transaction(store, mode);
    const out = fn(t.objectStore(store));
    t.oncomplete = () => resolve(out && out.result !== undefined ? out.result : out);
    t.onerror = () => reject(t.error);
  });
}
const putChunk = (c) => tx("chunks", "readwrite", (s) => s.put(c));
const delChunk = (rid, seq) => tx("chunks", "readwrite", (s) => s.delete([rid, seq]));
const allChunks = () => tx("chunks", "readonly", (s) => s.getAll());
const putRec = (r) => tx("recordings", "readwrite", (s) => s.put(r));
const delRec = (rid) => tx("recordings", "readwrite", (s) => s.delete(rid));
const allRecs = () => tx("recordings", "readonly", (s) => s.getAll());

// ---------- helpers ----------
function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40; b[8] = (b[8] & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}
async function sha256(buf) {
  const d = await crypto.subtle.digest("SHA-256", buf);
  return [...new Uint8Array(d)].map((x) => x.toString(16).padStart(2, "0")).join("");
}
function api(path, opts = {}) {
  const headers = Object.assign({ Authorization: `Bearer ${state.token}` }, opts.headers || {});
  return fetch(path, Object.assign({}, opts, { headers }));
}
function setError(msg) { $("last-error").textContent = msg || ""; }
function fmt(s) { const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, x = Math.floor(s % 60);
  return [h, m, x].map((v) => String(v).padStart(2, "0")).join(":"); }
async function refreshCounts() {
  const chunks = await allChunks();
  state.waiting = chunks.length;
  $("n-rec").textContent = state.recorded; $("n-up").textContent = state.uploaded; $("n-wait").textContent = state.waiting;
}
function pickMime() {
  const types = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4"];
  return types.find((t) => window.MediaRecorder && MediaRecorder.isTypeSupported(t)) || "";
}

// ---------- pairing ----------
async function pair(code, name) {
  const r = await fetch("/api/devices/pair", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code, device_name: name || "laptop" }) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || `pairing failed (${r.status})`);
  state.token = j.token;
  localStorage.setItem(LS_TOKEN, j.token);
}

async function loadMe() {
  const r = await api("/api/device/me");
  if (r.status === 401) { localStorage.removeItem(LS_TOKEN); state.token = null; return showPair("This device was revoked or the hub was reset. Pair again."); }
  if (!r.ok) throw new Error(`hub error ${r.status}`);
  state.me = await r.json();
  $("room-name").textContent = state.me.room_name;
  const sel = $("talk");
  sel.innerHTML = "";
  for (const e of state.me.schedule) {
    const o = document.createElement("option");
    o.value = e.key;
    const t = new Date(e.start);
    o.textContent = `${t.toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit", timeZone: state.me.timezone })} · ${e.title} — ${e.speakers.join(", ")}`;
    o.dataset.consent = e.consent_recording ? "1" : "0";
    o.dataset.allowed = e.recording_allowed ? "1" : "0";
    if (e.key === state.me.current_key) o.selected = true;
    sel.appendChild(o);
  }
  const none = document.createElement("option");
  none.value = ""; none.textContent = "Other / unscheduled (no consent on file)";
  sel.appendChild(none);
  onTalkChange();
  $("pair-card").hidden = true; $("rec-card").hidden = false;
}
function onTalkChange() {
  const o = $("talk").selectedOptions[0];
  $("consent-warning").hidden = !o || o.dataset.consent === "1";
  $("start").disabled = !!o && o.value !== "" && o.dataset.allowed === "0";
}
function showPair(msg) { $("pair-card").hidden = false; $("rec-card").hidden = true; $("pair-error").textContent = msg || ""; }

// ---------- recording ----------
let media = null, recorder = null, audioCtx = null, analyser = null, wakeLock = null, startedAt = 0, timer = null;

async function startRecording() {
  setError("");
  const mime = pickMime();
  try {
    media = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false,
      autoGainControl: false, channelCount: 1 } });
  } catch (e) { setError(`Microphone not available: ${e.message}`); return; }
  const rid = uuid();
  const key = $("talk").value || null;
  const rec = { rid, schedule_key: key, mime: (mime || "audio/webm").split(";")[0], kind: "stream",
                started_at: new Date().toISOString(), created: false, total: null, finalized: false };
  await putRec(rec);
  state.rec = rec; state.recorded = 0; state.lastSeq = -1;
  recorder = new MediaRecorder(media, mime ? { mimeType: mime, audioBitsPerSecond: 64000 } : {});
  let seq = 0;
  recorder.ondataavailable = async (ev) => {
    if (!ev.data || ev.data.size === 0) return;
    const s = seq++;
    const buf = await ev.data.arrayBuffer();
    await putChunk({ rid, seq: s, sha: await sha256(buf), blob: new Blob([buf], { type: rec.mime }) });
    state.recorded = s + 1; state.lastSeq = s;
    await refreshCounts();
    kickUploader();
  };
  recorder.onstop = async () => {
    // the final dataavailable fires before onstop; give the async handler time to store it
    setTimeout(async () => { rec.total = seq; await putRec(rec); kickUploader(); }, 500);
  };
  recorder.start(SLICE_MS);
  startedAt = Date.now();
  meter(media);
  try { wakeLock = await navigator.wakeLock?.request("screen"); } catch (_) { /* optional */ }
  $("start").hidden = true; $("stop").hidden = false; $("clock").hidden = false; $("talk").disabled = true;
  timer = setInterval(() => { $("clock").textContent = fmt((Date.now() - startedAt) / 1000); }, 500);
  heartbeat();
}

function stopRecording() {
  if (recorder) state.durationMs = Date.now() - startedAt;
  if (recorder && recorder.state !== "inactive") recorder.stop();
  media?.getTracks().forEach((t) => t.stop());
  audioCtx?.close();
  wakeLock?.release?.();
  clearInterval(timer);
  $("start").hidden = false; $("stop").hidden = true; $("talk").disabled = false;
  recorder = null; media = null;
  heartbeat();
}

function meter(stream) {
  audioCtx = new AudioContext();
  analyser = audioCtx.createAnalyser();
  analyser.fftSize = 2048;
  audioCtx.createMediaStreamSource(stream).connect(analyser);
  const data = new Float32Array(analyser.fftSize);
  const tick = () => {
    if (!analyser || audioCtx.state === "closed") return;
    analyser.getFloatTimeDomainData(data);
    let sum = 0; for (const v of data) sum += v * v;
    const db = 20 * Math.log10(Math.sqrt(sum / data.length) || 1e-6);
    state.levelDb = Math.max(-90, db);
    $("level").style.width = `${Math.min(100, Math.max(0, (db + 60) / 60 * 100))}%`;
    requestAnimationFrame(tick);
  };
  tick();
}

// ---------- uploads ----------
let backoff = 1000;
function kickUploader() { if (!state.uploading) uploadLoop(); }

async function uploadLoop() {
  state.uploading = true;
  try {
    for (;;) {
      const recs = await allRecs();
      const chunks = (await allChunks()).sort((a, b) => a.seq - b.seq);
      let did = false;
      for (const rec of recs) {
        if (!rec.created) {
          const r = await api(`/api/recordings/${rec.rid}`, { method: "PUT", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ schedule_key: rec.schedule_key, mime: rec.mime, kind: rec.kind, started_at: rec.started_at }) });
          if (r.status === 403) { setError((await r.json()).detail); await delRec(rec.rid); continue; }
          if (!r.ok) throw new Error(`create recording: ${r.status}`);
          rec.created = true; await putRec(rec); did = true;
        }
        for (const c of chunks.filter((x) => x.rid === rec.rid)) {
          const r = await api(`/api/recordings/${rec.rid}/chunks/${c.seq}`, { method: "PUT",
            headers: { "X-Chunk-Sha256": c.sha, "Content-Type": "application/octet-stream" }, body: c.blob });
          if (r.status === 401) { stopRecording(); return showPair("Device revoked: pair again."); }
          if (r.ok) { await delChunk(rec.rid, c.seq); state.uploaded++; did = true; await refreshCounts(); continue; }
          if (r.status === 409) { setError(`Chunk ${c.seq} conflicts with the hub copy; kept locally.`); continue; }
          throw new Error(`upload chunk ${c.seq}: ${r.status}`);
        }
        const left = (await allChunks()).filter((x) => x.rid === rec.rid).length;
        if (rec.total !== null && left === 0 && !rec.finalized) {
          const r = await api(`/api/recordings/${rec.rid}/finalize`, { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ chunk_count: rec.total }) });
          if (r.ok) { await delRec(rec.rid); did = true; state.finalized = (state.finalized || 0) + 1; }
          else if (r.status === 409) { setError(`Hub is missing chunks ${JSON.stringify((await r.json()).detail.missing)}.`); }
          else throw new Error(`finalize: ${r.status}`);
        }
      }
      if (!did) break;
    }
    backoff = 1000;
    setNet(true);
  } catch (e) {
    setNet(false);
    setError(`Offline or hub unreachable — chunks are safe on this laptop. Retrying… (${e.message})`);
    setTimeout(kickUploader, backoff);
    backoff = Math.min(30000, backoff * 2);
  } finally {
    state.uploading = false;
    await refreshCounts();
    if (state.waiting === 0 && !recorder) setError("");
  }
}

function setNet(ok) { state.online = ok; const n = $("net"); n.textContent = ok ? "hub connected" : "offline — saving locally";
  n.className = `pill ${ok ? "ok" : "rec"}`; }

async function heartbeat() {
  if (!state.token) return;
  let battery = null;
  try { const b = await navigator.getBattery?.(); if (b) battery = b.level; } catch (_) { /* n/a */ }
  try {
    await api("/api/device/heartbeat", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ recording_id: state.rec?.rid || null, last_seq: state.lastSeq >= 0 ? state.lastSeq : null,
        level_db: recorder ? Math.round(state.levelDb) : null, battery, queue_len: state.waiting, is_recording: !!recorder }) });
  } catch (_) { /* offline: next beat */ }
}

// ---------- boot ----------
window.addEventListener("load", async () => {
  if (/iPhone|iPad|iPod/.test(navigator.userAgent)) $("ios-warning").hidden = false;
  if (!window.isSecureContext) $("insecure-warning").hidden = false;
  $("pair-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { await pair($("pair-code").value, $("device-name").value); await loadMe(); }
    catch (e) { $("pair-error").textContent = e.message; }
  });
  $("unpair").addEventListener("click", () => { if (recorder) return; localStorage.removeItem(LS_TOKEN); state.token = null; showPair(); });
  $("talk").addEventListener("change", onTalkChange);
  $("start").addEventListener("click", startRecording);
  $("stop").addEventListener("click", stopRecording);
  window.addEventListener("online", kickUploader);
  window.addEventListener("beforeunload", (ev) => { if (recorder || state.waiting) { ev.preventDefault(); ev.returnValue = ""; } });
  document.addEventListener("visibilitychange", async () => {
    if (document.visibilityState === "visible" && recorder && !wakeLock) {
      try { wakeLock = await navigator.wakeLock?.request("screen"); } catch (_) { /* optional */ }
    }
  });
  setInterval(heartbeat, 10000);
  setInterval(kickUploader, 15000);
  const code = document.querySelector("main").dataset.pair;
  try {
    if (code && !state.token) { await pair(code, `laptop ${navigator.platform || ""}`.trim()); }
    if (code) history.replaceState(null, "", "/recorder");
    if (state.token) await loadMe(); else showPair();
  } catch (e) { showPair(e.message); }
  await refreshCounts();
  kickUploader();
});
