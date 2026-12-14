// Upload queue. Idempotent and restart-safe: all state is in the QueueStore, the audio stays in the file until the
// hub has confirmed every chunk and the finalize call. Call `tick()` as often as you like (it never runs twice
// at the same time); it does as much work as the network allows and schedules retries with backoff.
import { chunkAt, CHUNK_BYTES, pendingChunks } from "./chunks.ts";
import type { AudioFiles, Http, HttpResponse, QueueStore, Recording } from "./types.ts";

export type UploaderDeps = {
  store: QueueStore;
  http: Http;
  files: AudioFiles;
  sha256: (bytes: Uint8Array) => Promise<string>;
  now?: () => number;
  chunkBytes?: number;
  log?: (msg: string) => void;
};

export type UploaderStatus = {
  pending: number;
  uploadedTotal: number;
  online: boolean | null;
  lastError: string | null;
  revoked: boolean;
};

export class DeviceRevoked extends Error {}

/** 2 s, 4 s, 8 s … capped at 60 s. */
export function backoffMs(attempts: number): number {
  return Math.min(60_000, 2000 * 2 ** Math.max(0, attempts - 1));
}

function detail(r: HttpResponse): string {
  const j = r.json as { detail?: unknown } | null;
  return typeof j?.detail === "string" ? j.detail : JSON.stringify(j?.detail ?? r.status);
}

export class Uploader {
  private running = false;
  private readonly deps: Required<Omit<UploaderDeps, "log">> & { log: (m: string) => void };
  status: UploaderStatus = { pending: 0, uploadedTotal: 0, online: null, lastError: null, revoked: false };

  constructor(deps: UploaderDeps) {
    this.deps = { now: () => Date.now(), chunkBytes: CHUNK_BYTES, log: () => {}, ...deps };
  }

  async tick(): Promise<void> {
    if (this.running) return;
    this.running = true;
    try {
      let pending = 0;
      for (const rec of await this.deps.store.list()) {
        await this.process(rec);
        const cur = await this.deps.store.get(rec.rid);
        if (cur) pending += pendingChunks(cur.uploaded, await this.safeSize(cur.uri), cur.finalSize, this.deps.chunkBytes);
      }
      this.status.pending = pending;
    } catch (e) {
      if (e instanceof DeviceRevoked) {
        this.status.revoked = true;
        this.status.lastError = e.message;
      } else throw e;
    } finally {
      this.running = false;
    }
  }

  private async safeSize(uri: string): Promise<number> {
    try {
      return await this.deps.files.size(uri);
    } catch {
      return 0;
    }
  }

  private async save(rec: Recording, patch: Partial<Recording>): Promise<Recording> {
    Object.assign(rec, patch);
    await this.deps.store.put(rec);
    return rec;
  }

  private async retryLater(rec: Recording, why: string): Promise<void> {
    const attempts = rec.attempts + 1;
    this.status.online = false;
    this.status.lastError = why;
    this.deps.log(`retry ${rec.rid} in ${backoffMs(attempts)} ms: ${why}`);
    await this.save(rec, { attempts, nextAttemptAt: this.deps.now() + backoffMs(attempts), lastError: why });
  }

  private async call(rec: Recording, req: Parameters<Http>[0]): Promise<HttpResponse | null> {
    try {
      const r = await this.deps.http(req);
      if (r.status === 401) throw new DeviceRevoked("This device was revoked or the hub was reset: pair again.");
      if (r.status >= 500 || r.status === 429) {
        await this.retryLater(rec, `hub error ${r.status}`);
        return null;
      }
      this.status.online = true;
      return r;
    } catch (e) {
      if (e instanceof DeviceRevoked) throw e;
      await this.retryLater(rec, `network: ${(e as Error).message}`);
      return null;
    }
  }

  private async process(rec: Recording): Promise<void> {
    if (rec.finalized) {
      await this.deps.files.remove(rec.uri).catch(() => {});
      await this.deps.store.remove(rec.rid);
      return;
    }
    if (rec.blocked || this.deps.now() < rec.nextAttemptAt) return;
    const base = `/api/recordings/${rec.rid}`;

    if (rec.finalSize === 0) { // stopped before any audio was written
      await this.deps.files.remove(rec.uri).catch(() => {});
      await this.deps.store.remove(rec.rid);
      return;
    }

    if (!rec.created) {
      const size = await this.safeSize(rec.uri);
      if (size === 0 && rec.finalSize === null) return; // nothing to send yet
      const r = await this.call(rec, { method: "PUT", path: base, json: {
        schedule_key: rec.scheduleKey, mime: rec.mime, kind: "stream", started_at: rec.startedAt } });
      if (!r) return;
      if (r.status === 200 || r.status === 201) rec = await this.save(rec, { created: true });
      else return void (await this.save(rec, { blocked: `hub refused the recording: ${detail(r)}` }));
    }

    for (;;) {
      const size = await this.safeSize(rec.uri);
      const range = chunkAt(rec.uploaded, size, rec.finalSize, this.deps.chunkBytes);
      if (!range) break;
      const bytes = await this.deps.files.read(rec.uri, range.offset, range.length);
      if (bytes.length !== range.length) {
        await this.save(rec, { blocked: `local file is shorter than expected (chunk ${range.seq})` });
        return;
      }
      const sha = await this.deps.sha256(bytes);
      const r = await this.call(rec, { method: "PUT", path: `${base}/chunks/${range.seq}`, body: bytes,
        headers: { "X-Chunk-Sha256": sha, "Content-Type": "application/octet-stream" } });
      if (!r) return;
      if (r.status === 200 || r.status === 201) {
        rec = await this.save(rec, { uploaded: range.seq + 1, attempts: 0, nextAttemptAt: 0, lastError: null });
        this.status.uploadedTotal++;
        this.status.lastError = null;
        continue;
      }
      if (r.status === 422) { // corrupted in transit: retry
        await this.retryLater(rec, `chunk ${range.seq}: ${detail(r)}`);
        return;
      }
      if (r.status === 409 && /finalized/.test(detail(r))) { // hub already has the whole recording
        await this.save(rec, { finalized: true });
        return;
      }
      await this.save(rec, { blocked: `chunk ${range.seq}: ${detail(r)}` });
      return;
    }

    if (rec.finalSize === null) return;
    const total = Math.ceil(rec.finalSize / this.deps.chunkBytes);
    if (rec.uploaded < total) return;
    const r = await this.call(rec, { method: "POST", path: `${base}/finalize`, json: { chunk_count: total } });
    if (!r) return;
    if (r.status === 200) {
      await this.save(rec, { finalized: true });
      await this.deps.files.remove(rec.uri).catch(() => {});
      await this.deps.store.remove(rec.rid);
      this.deps.log(`finalized ${rec.rid} (${total} chunks)`);
      return;
    }
    if (r.status === 409) { // the hub lost chunks (e.g. restored from backup): resend from the first missing one
      const missing = (r.json as { detail?: { missing?: number[] } })?.detail?.missing ?? [];
      const first = missing.length ? Math.min(...missing) : 0;
      await this.save(rec, { uploaded: Math.min(rec.uploaded, first) });
      return;
    }
    await this.save(rec, { blocked: `finalize: ${detail(r)}` });
  }
}

export function newRecording(rid: string, uri: string, scheduleKey: string | null, startedAt: Date,
                             mime = "audio/aac"): Recording {
  return { rid, uri, scheduleKey, mime, startedAt: startedAt.toISOString(), created: false, uploaded: 0,
           finalSize: null, finalized: false, blocked: null, attempts: 0, nextAttemptAt: 0, lastError: null };
}

/** After an app crash the recorder is gone but the file is intact: close the recording at its current size. */
export async function recoverAfterCrash(store: QueueStore, files: AudioFiles, activeRid: string | null): Promise<number> {
  let n = 0;
  for (const rec of await store.list()) {
    if (rec.finalSize === null && rec.rid !== activeRid) {
      let size = 0;
      try { size = await files.size(rec.uri); } catch { /* file gone */ }
      rec.finalSize = size;
      await store.put(rec);
      n++;
    }
  }
  return n;
}
