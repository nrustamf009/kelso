// The real uploader against a real hub (run by hub/tests/test_stage6_recorder_app.py, skipped otherwise).
// A real AAC-ADTS file "grows" like the phone's recording; the network drops and the app "crashes" midway.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { appendFileSync, readFileSync, writeFileSync, statSync, openSync, readSync, closeSync, rmSync, existsSync } from "node:fs";
import { it } from "node:test";

import { MemoryStore } from "../src/core/memoryStore.ts";
import type { AudioFiles, Http } from "../src/core/types.ts";
import { newRecording, recoverAfterCrash, Uploader } from "../src/core/uploader.ts";
import { flaky, prng } from "./helpers.ts";

const { HUB_URL, HUB_TOKEN, AUDIO_FILE, WORK_FILE, OUT_JSON, SCHEDULE_KEY } = process.env;

const nodeFiles: AudioFiles = {
  async size(uri) { return statSync(uri).size; },
  async read(uri, offset, length) {
    const fd = openSync(uri, "r");
    try {
      const b = Buffer.alloc(length);
      const n = readSync(fd, b, 0, length, offset);
      return new Uint8Array(b.subarray(0, n));
    } finally { closeSync(fd); }
  },
  async remove(uri) { if (existsSync(uri)) rmSync(uri); },
};

const nodeHttp: Http = async (req) => {
  const headers: Record<string, string> = { Authorization: `Bearer ${HUB_TOKEN}`, ...(req.headers ?? {}) };
  let body: string | Uint8Array<ArrayBuffer> | undefined;
  if (req.json !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(req.json); }
  else body = req.body as Uint8Array<ArrayBuffer> | undefined;
  const r = await fetch(`${HUB_URL}${req.path}`, { method: req.method, headers, body });
  const text = await r.text();
  return { status: r.status, json: text ? JSON.parse(text) : null };
};

it("uploads a growing ADTS file to the hub through drops and a crash", { skip: !HUB_URL }, async () => {
  const audio = readFileSync(AUDIO_FILE!);
  writeFileSync(WORK_FILE!, "");
  const store = new MemoryStore();
  const net = flaky(nodeHttp, { failRate: 0.2, rnd: prng(11) });
  const sha = async (b: Uint8Array) => createHash("sha256").update(b).digest("hex");
  const make = () => new Uploader({ store, http: net.http, files: nodeFiles, sha256: sha, chunkBytes: 32_768 });
  let up = make();
  const rid = crypto.randomUUID();
  await store.put(newRecording(rid, WORK_FILE!, SCHEDULE_KEY || null, new Date()));
  const step = 8000; // ~1 s of 64 kbit/s audio per step
  for (let off = 0; off < audio.length; off += step) {
    appendFileSync(WORK_FILE!, audio.subarray(off, off + step));
    const s = off / step;
    net.state.down = s >= 10 && s < 20;               // Wi-Fi pulled for 10 s
    if (s === 25) { up = make(); }                      // app process restarted (state survives in the store)
    for (const r of await store.list()) { r.nextAttemptAt = 0; await store.put(r); } // fast-forward backoff
    await up.tick();
  }
  net.state.down = false;
  await recoverAfterCrash(store, nodeFiles, null);     // recording stopped: close at final size
  for (let i = 0; i < 50 && (await store.list()).length; i++) {
    for (const r of await store.list()) { r.nextAttemptAt = 0; await store.put(r); }
    await up.tick();
  }
  assert.equal((await store.list()).length, 0, "queue drained");
  assert.equal(existsSync(WORK_FILE!), false, "local file deleted after confirmed upload");
  assert.ok(net.state.dropped > 0);
  writeFileSync(OUT_JSON!, JSON.stringify({ rid, dropped: net.state.dropped, size: audio.length }));
});
