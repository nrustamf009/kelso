// PMI Recorder for any phone browser (iPhone Safari, Android Chrome, others).
// Records with MediaRecorder in time slices; every slice is stored in IndexedDB before upload, then uploaded with
// retries; the hub concatenates the slices of one recording (kind "stream"). Survives Wi-Fi drops and page reloads.
// Phones stop browser microphones when the screen locks: the page keeps the screen awake and, if the microphone
// stops anyway, continues the same talk in a new recording that the hub joins to the first one.
// Recordings made with any other app can be uploaded as files through the same queue.
"use strict";

const params = new URLSearchParams(location.search);
const SLICE_MS = Math.max(1000, parseInt(params.get("slice") || "15000", 10));
const FILE_PART = Math.max(64 * 1024, parseInt(params.get("part") || String(4 * 1024 * 1024), 10));
const LS_TOKEN = "pmi.deviceToken";
const $ = (id) => document.getElementById(id);
const state = { token: localStorage.getItem(LS_TOKEN), me: null, rec: null, group: null, uploading: false,
                recorded: 0, uploaded: 0, waiting: 0, lastSeq: -1, levelDb: -90, online: navigator.onLine,
                finalized: 0, interruptions: 0 };
window.__recorder = state; // for automated tests
window.__recorderTest = { interrupt: () => interrupted("test"), recs: () => allRecs() };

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
const getRec = (rid) => tx("recordings", "readonly", (s) => s.get(rid));
// Read-modify-write in one transaction: the recorder, the uploader and Stop update the same record concurrently,
// so a whole-record put of a stale copy would lose `total` or `hold`.
const patchRec = (rid, change) => tx("recordings", "readwrite", (s) => {
  const g = s.get(rid);
  g.onsuccess = () => { if (g.result) s.put(Object.assign(g.result, typeof change === "function" ? change(g.result) : change)); };
});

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
  // Chrome/Android: webm+opus; Safari/iPhone: mp4 (AAC). Both concatenate byte-for-byte on the hub.
  const types = ["audio/webm;codecs=opus", "audio/mp4;codecs=mp4a.40.2", "audio/mp4", "audio/ogg;codecs=opus"];
  return types.find((t) => window.MediaRecorder && MediaRecorder.isTypeSupported(t)) || "";
}
function deviceName() {
  const ua = navigator.userAgent;
  if (/iPhone/.test(ua)) return "iPhone";
  if (/iPad/.test(ua)) return "iPad";
  if (/Android/.test(ua)) return "Android phone";
  return "phone";
}
const FILE_TYPES = { m4a: "audio/mp4", mp4: "video/mp4", mov: "video/quicktime", mp3: "audio/mpeg", wav: "audio/wav",
  aac: "audio/aac", ogg: "audio/ogg", opus: "audio/ogg", webm: "audio/webm", "3gp": "audio/3gpp", amr: "audio/amr",
  flac: "audio/flac" };
function fileMime(file) {
  const ext = (file.name.split(".").pop() || "").toLowerCase();
  return FILE_TYPES[ext] || (file.type || "application/octet-stream").split(";")[0];
}

// ---------- pairing ----------
async function pair(code, name) {
  const r = await fetch("/api/devices/pair", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code: code.trim().toUpperCase(), device_name: name || deviceName() }) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || `pairing failed (${r.status})`);
  state.token = j.token;
  localStorage.setItem(LS_TOKEN, j.token);
}

async function loadMe() {
  const r = await api("/api/device/me");
  if (r.status === 401) { localStorage.removeItem(LS_TOKEN); state.token = null; return showPair("This phone was unpaired or the hub was reset. Pair again."); }
  if (!r.ok) throw new Error(`hub error ${r.status}`);
  state.me = await r.json();
  $("room-name").textContent = state.me.room_name;
  $("event-name").textContent = state.me.event;
  const sel = $("talk");
  const keep = sel.value;
  sel.innerHTML = "";
  for (const e of state.me.schedule) {
    const o = document.createElement("option");
    o.value = e.key;
    const t = new Date(e.start);
    o.textContent = `${t.toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit", timeZone: state.me.timezone })} · ${e.title}${e.speakers.length ? ` — ${e.speakers.join(", ")}` : ""}`;
    o.dataset.consent = e.consent_recording ? "1" : "0";
    o.dataset.allowed = e.recording_allowed ? "1" : "0";
    if (e.key === (keep || state.me.current_key)) o.selected = true;
    sel.appendChild(o);
  }
  const none = document.createElement("option");
  none.value = ""; none.textContent = "Not in the schedule (no consent on file)";
  sel.appendChild(none);
  onTalkChange();
  $("pair-card").hidden = true; $("rec-card").hidden = false; $("file-card").hidden = false;
}
function onTalkChange() {
  const o = $("talk").selectedOptions[0];
  $("consent-warning").hidden = !o || o.dataset.consent === "1";
  const blocked = !!o && o.value !== "" && o.dataset.allowed === "0";
  $("start").disabled = blocked;
  $("send-file").disabled = blocked || !$("file").files.length;
}
function showPair(msg) { const n = $("net"); n.textContent = "not paired"; n.className = "pill";
  $("pair-card").hidden = false; $("rec-card").hidden = true; $("file-card").hidden = true; $("pair-error").textContent = msg || ""; }

// ---------- recording ----------
// A "group" is one talk: normally one recording; after an interruption, the next recording joins the same group.
// Recordings of a group are finalized on the hub only when the talk is stopped, so the hub joins them into one session.
let media = null, recorder = null, audioCtx = null, analyser = null, wakeLock = null, startedAt = 0, timer = null;

// Keep the screen on while recording: the Wake Lock API (Android Chrome, iPhone Safari 16.4+), else a tiny muted
// looping video, which also keeps older iPhones awake. The lock is dropped by the OS when the page is hidden, so it
// is taken again whenever the page comes back.
async function keepAwake() {
  let how = null;
  try {
    if (navigator.wakeLock) {
      if (!wakeLock || wakeLock.released) {
        wakeLock = await navigator.wakeLock.request("screen");
        wakeLock.addEventListener("release", () => { if (recorder && document.visibilityState === "visible") keepAwake(); });
      }
      how = "lock";
    }
  } catch (_) { /* refused (battery saver, old browser): fall back to the video */ }
  if (!how) {
    try { await $("keepawake").play(); how = "video"; } catch (_) { /* autoplay refused */ }
  }
  state.awake = how;
  const a = $("awake");
  a.hidden = false;
  a.className = `awake ${how ? "ok" : "warn"}`;
  a.textContent = how ? "The screen stays on while recording."
    : "This phone may lock the screen: set Auto-Lock to Never, and keep this page open.";
}
function letSleep() {
  wakeLock?.release?.().catch(() => {});
  wakeLock = null;
  try { $("keepawake").pause(); } catch (_) { /* not playing */ }
  $("awake").hidden = true;
}

// While recording, the phone's Back gesture or button would leave the page (and close an installed app): keep a
// history entry and stay. The volunteer ends a talk with Stop.
function guardBack(on) {
  if (on && !history.state?.recording) history.pushState({ recording: true }, "", location.href);
}
window.addEventListener("popstate", () => {
  if (recorder || state.group) {
    history.pushState({ recording: true }, "", location.href);
    const a = $("awake"); a.hidden = false; a.className = "awake";
    a.textContent = "Still recording. Use Stop when the talk is over.";
    setTimeout(() => { if (recorder) keepAwake(); }, 4000); // back to the screen-on note
  }
});

async function startRecording(group) {
  setError("");
  const mime = pickMime();
  try {
    media = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false,
      autoGainControl: false, channelCount: 1 } });
  } catch (e) { setError(`Microphone not available: ${e.message}`); return false; }
  const rid = uuid();
  const key = group ? group.key : ($("talk").value || null);
  state.group = group || { id: uuid(), key, startedAt: Date.now() };
  const rec = { rid, group: state.group.id, schedule_key: key, mime: (mime || "audio/webm").split(";")[0], kind: "stream",
                started_at: new Date().toISOString(), created: false, total: null, hold: true, finalized: false };
  await putRec(rec);
  state.rec = rec; state.recorded = 0; state.lastSeq = -1;
  const mr = new MediaRecorder(media, mime ? { mimeType: mime, audioBitsPerSecond: 64000 } : {});
  recorder = mr;
  let seq = 0;
  let pending = Promise.resolve();
  mr.ondataavailable = (ev) => {
    if (!ev.data || ev.data.size === 0) return;
    const s = seq++;
    pending = pending.then(async () => {
      const buf = await ev.data.arrayBuffer();
      await putChunk({ rid, seq: s, sha: await sha256(buf), blob: new Blob([buf], { type: rec.mime }) });
      state.recorded = s + 1; state.lastSeq = s;
      await refreshCounts();
      kickUploader();
    });
  };
  mr.onstop = () => {
    // the last dataavailable fires before onstop: wait until every slice is stored, then close this recording
    pending = pending.then(async () => { rec.total = seq; await patchRec(rid, { total: seq }); kickUploader(); });
  };
  mr.onerror = () => interrupted("recorder error");
  media.getAudioTracks().forEach((t) => t.addEventListener("ended", () => interrupted("microphone stopped")));
  mr.start(SLICE_MS);
  startedAt = startedAt && group ? startedAt : Date.now();
  meter(media);
  await keepAwake();
  guardBack(true);
  $("start").hidden = true; $("start-hint").hidden = true; $("stop").hidden = false; $("clock").hidden = false; $("talk").disabled = true;
  $("resume-banner").hidden = true; $("rec-state").hidden = false; document.body.classList.add("is-recording");
  clearInterval(timer);
  timer = setInterval(() => { $("clock").textContent = fmt((Date.now() - state.group.startedAt) / 1000); }, 500);
  heartbeat();
  setTimeout(heartbeat, 3000); // first real sound level for the Home page
  return true;
}

function releaseMic() {
  if (recorder && recorder.state !== "inactive") { try { recorder.stop(); } catch (_) { /* already stopped */ } }
  media?.getTracks().forEach((t) => t.stop());
  try { audioCtx?.close(); } catch (_) { /* closed */ }
  analyser = null;
  recorder = null; media = null;
}

// The microphone stopped without the volunteer pressing Stop (screen lock, call, OS). Close this part, keep the talk open.
async function interrupted(why) {
  if (!recorder) return;
  state.interruptions++;
  releaseMic();
  clearInterval(timer);
  $("stop-sheet").hidden = true;
  $("rec-state").hidden = true; document.body.classList.remove("is-recording");
  setError(`Recording interrupted (${why}).`);
  if (document.visibilityState === "visible") await resumeRecording();
  else $("resume-banner").hidden = false;
}

async function resumeRecording() {
  const g = state.group || (await openGroups())[0];
  if (!g) return;
  if (!(await startRecording(g))) $("resume-banner").hidden = false;
}

async function stopRecording() {
  if (recorder) state.durationMs = Date.now() - startedAt;
  const group = state.group;
  releaseMic();
  letSleep();
  clearInterval(timer);
  $("stop-sheet").hidden = true;
  $("start").hidden = false; $("start-hint").hidden = false; $("stop").hidden = true; $("talk").disabled = false; $("resume-banner").hidden = true;
  $("rec-state").hidden = true; document.body.classList.remove("is-recording");
  state.group = null;
  if (group) await finishGroup(group.id);
  heartbeat();
}

/** End of the talk: let the uploader finalize every recording of the group. */
async function finishGroup(groupId) {
  // wait for the stopped recorder to store its last slice and set `total`
  for (let i = 0; i < 50; i++) {
    const recs = (await allRecs()).filter((r) => r.group === groupId);
    if (recs.every((r) => r.total !== null)) break;
    await new Promise((r) => setTimeout(r, 100));
  }
  for (const r of (await allRecs()).filter((x) => x.group === groupId)) {
    const stored = (await allChunks()).filter((c) => c.rid === r.rid).length;
    await patchRec(r.rid, (cur) => ({ hold: false, total: cur.total !== null ? cur.total : stored + (cur.sent || 0) }));
  }
  kickUploader();
}

/** Talks interrupted before a reload: recordings still on hold and no recorder running. */
async function openGroups() {
  const groups = new Map();
  for (const r of await allRecs()) {
    if (r.hold && r.group && !groups.has(r.group)) groups.set(r.group, { id: r.group, key: r.schedule_key, startedAt: Date.parse(r.started_at) });
  }
  return [...groups.values()];
}

function meter(stream) {
  try {
    audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    analyser = audioCtx.createAnalyser();
    analyser.fftSize = 2048;
    audioCtx.createMediaStreamSource(stream).connect(analyser);
  } catch (_) { return; }
  const data = new Float32Array(analyser.fftSize);
  const a = analyser;
  const tick = () => {
    if (analyser !== a || audioCtx.state === "closed") return;
    a.getFloatTimeDomainData(data);
    let sum = 0; for (const v of data) sum += v * v;
    const db = 20 * Math.log10(Math.sqrt(sum / data.length) || 1e-6);
    state.levelDb = Math.max(-90, db);
    state.levelPeak = Math.max(state.levelPeak ?? -90, state.levelDb); // loudest since the last heartbeat
    $("level").style.width = `${Math.min(100, Math.max(0, (db + 60) / 60 * 100))}%`;
    requestAnimationFrame(tick);
  };
  tick();
}

// ---------- file upload (recordings made with any other app) ----------
async function queueFile() {
  const file = $("file").files[0];
  if (!file) return;
  const key = $("talk").value || null;
  const mime = fileMime(file);
  const rid = uuid();
  const total = Math.max(1, Math.ceil(file.size / FILE_PART));
  $("send-file").disabled = true;
  $("file-status").textContent = `Preparing ${file.name}…`;
  try {
    await putRec({ rid, group: uuid(), schedule_key: key, mime, kind: "stream", name: file.name,
                   started_at: new Date(file.lastModified || Date.now()).toISOString(), created: false,
                   total: null, hold: false, finalized: false });
    for (let seq = 0; seq < total; seq++) {
      const blob = file.slice(seq * FILE_PART, (seq + 1) * FILE_PART);
      const buf = await blob.arrayBuffer();
      await putChunk({ rid, seq, sha: await sha256(buf), blob: new Blob([buf], { type: mime }) });
      $("file-status").textContent = `Saved ${seq + 1} of ${total} parts on this phone…`;
    }
    await patchRec(rid, { total });
    $("file-status").textContent = `${file.name}: uploading ${total} part(s). You can keep this page open or come back later.`;
    $("file").value = "";
  } catch (e) {
    $("file-status").textContent = `Could not read the file: ${e.message}`;
  }
  await refreshCounts();
  kickUploader();
}

// ---------- uploads ----------
let backoff = 1000;
function kickUploader() { if (!state.uploading) uploadLoop(); }

async function uploadLoop() {
  state.uploading = true;
  try {
    for (;;) {
      const recs = (await allRecs()).sort((a, b) => a.started_at.localeCompare(b.started_at));
      const chunks = (await allChunks()).sort((a, b) => a.seq - b.seq);
      let did = false;
      for (const rec of recs) {
        if (!rec.created) {
          const r = await api(`/api/recordings/${rec.rid}`, { method: "PUT", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ schedule_key: rec.schedule_key, mime: rec.mime, kind: rec.kind, started_at: rec.started_at,
                                   group_id: rec.group }) });
          if (r.status === 401) { releaseMic(); return showPair("This phone was unpaired: pair again. Your recordings are kept."); }
          if (r.status === 403 || r.status === 400) { setError((await r.json()).detail); continue; }
          if (!r.ok) throw new Error(`create recording: ${r.status}`);
          await patchRec(rec.rid, { created: true }); did = true;
        }
        for (const c of chunks.filter((x) => x.rid === rec.rid)) {
          const r = await api(`/api/recordings/${rec.rid}/chunks/${c.seq}`, { method: "PUT",
            headers: { "X-Chunk-Sha256": c.sha, "Content-Type": "application/octet-stream" }, body: c.blob });
          if (r.status === 401) { releaseMic(); return showPair("This phone was unpaired: pair again. Your recordings are kept."); }
          if (r.ok) {
            await delChunk(rec.rid, c.seq);
            await patchRec(rec.rid, (cur) => ({ sent: (cur.sent || 0) + 1 }));
            state.uploaded++; did = true; await refreshCounts(); continue;
          }
          if (r.status === 409) { setError(`Part ${c.seq} conflicts with the hub copy; kept on the phone.`); continue; }
          throw new Error(`upload part ${c.seq}: ${r.status}`);
        }
        const left = (await allChunks()).filter((x) => x.rid === rec.rid).length;
        const cur = await getRec(rec.rid); // fresh copy: Stop may have released it meanwhile
        if (cur && cur.total !== null && left === 0 && !cur.hold) {
          if (cur.total === 0) { await delRec(rec.rid); did = true; continue; } // nothing was recorded
          const r = await api(`/api/recordings/${rec.rid}/finalize`, { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ chunk_count: cur.total }) });
          if (r.ok) {
            await delRec(rec.rid); did = true; state.finalized++;
            if (rec.name) $("file-status").textContent = `${rec.name}: uploaded. It appears on the hub in a few minutes.`;
          } else if (r.status === 409) { setError(`Hub is missing parts ${JSON.stringify((await r.json()).detail.missing)}.`); }
          else throw new Error(`finalize: ${r.status}`);
        }
      }
      if (!did) break;
    }
    backoff = 1000;
    setNet(true);
  } catch (e) {
    setNet(false);
    setError(`Offline or hub unreachable — recordings are safe on this phone. Retrying… (${e.message})`);
    setTimeout(kickUploader, backoff);
    backoff = Math.min(30000, backoff * 2);
  } finally {
    state.uploading = false;
    await refreshCounts();
    if (state.waiting === 0 && !recorder && state.online) setError("");
  }
}

function setNet(ok) { state.online = ok; if (!state.token) return; const n = $("net"); n.textContent = ok ? "Connected" : "Offline · saving on phone";
  n.className = `pill ${ok ? "ok" : "rec"}`; }

async function heartbeat() {
  if (!state.token) return;
  let battery = null;
  try { const b = await navigator.getBattery?.(); if (b) battery = b.level; } catch (_) { /* n/a */ }
  const peak = state.levelPeak; state.levelPeak = null;
  try {
    await api("/api/device/heartbeat", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ recording_id: state.rec?.rid || null, last_seq: state.lastSeq >= 0 ? state.lastSeq : null,
        level_db: recorder && peak != null ? Math.round(peak) : null, battery, queue_len: state.waiting, is_recording: !!recorder }) });
  } catch (_) { /* offline: next beat */ }
}

// ---------- boot ----------
window.addEventListener("load", async () => {
  if (!window.isSecureContext) $("insecure-warning").hidden = false;
  $("pair-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { await pair($("pair-code").value, $("device-name").value); await loadMe(); }
    catch (e) { $("pair-error").textContent = e.message; }
  });
  $("unpair").addEventListener("click", () => {
    if (recorder) return;
    if (!window.confirm("Unpair this phone? Recordings still waiting stay on the phone.")) return;
    localStorage.removeItem(LS_TOKEN); state.token = null; showPair();
  });
  $("talk").addEventListener("change", onTalkChange);
  $("file").addEventListener("change", onTalkChange);
  $("send-file").addEventListener("click", queueFile);
  $("start").addEventListener("click", () => startRecording(null));
  // Stop asks first, on the page (no system dialog): a pocket tap must not end a talk
  $("stop").addEventListener("click", () => { $("stop-sheet").hidden = false; $("stop").hidden = true; $("stop-cancel").focus(); });
  $("stop-cancel").addEventListener("click", () => { $("stop-sheet").hidden = true; $("stop").hidden = !recorder; });
  $("stop-confirm").addEventListener("click", () => stopRecording());
  $("resume").addEventListener("click", resumeRecording);
  $("finish").addEventListener("click", async () => {
    for (const g of await openGroups()) await finishGroup(g.id);
    state.group = null;
    letSleep();
    $("resume-banner").hidden = true; $("start").hidden = false; $("start-hint").hidden = false; $("stop").hidden = true;
    $("talk").disabled = false;
  });
  window.addEventListener("online", kickUploader);
  window.addEventListener("beforeunload", (ev) => { if (recorder || state.waiting) { ev.preventDefault(); ev.returnValue = ""; } });
  document.addEventListener("visibilitychange", async () => {
    if (document.visibilityState !== "visible") return;
    kickUploader();
    if (recorder) {
      const track = media?.getAudioTracks()[0];
      if (recorder.state !== "recording" || !track || track.readyState === "ended") await interrupted("screen was locked");
      else await keepAwake();
    }
  });
  setInterval(heartbeat, 10000);
  setInterval(kickUploader, 15000);
  const code = document.querySelector("main").dataset.pair;
  try {
    if (code && !state.token) { await pair(code, deviceName()); }
    if (code) history.replaceState(null, "", "/recorder");
    if (state.token) await loadMe(); else showPair();
  } catch (e) { showPair(e.message); }
  const open = await openGroups();
  if (state.token && open.length) {
    state.group = open[0];
    $("talk").value = open[0].key || "";
    $("resume-banner").hidden = false;
  }
  await refreshCounts();
  kickUploader();
});
