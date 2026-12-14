// Test doubles: an in-memory "growing file", a flaky network and a fake hub with the real hub's chunk semantics.
import { createHash } from "node:crypto";

import type { AudioFiles, Http, HttpRequest, HttpResponse } from "../src/core/types.ts";

export const sha256 = async (b: Uint8Array) => createHash("sha256").update(b).digest("hex");

export class MemFiles implements AudioFiles {
  readonly data = new Map<string, Uint8Array>();
  append(uri: string, bytes: Uint8Array) {
    const old = this.data.get(uri) ?? new Uint8Array();
    const n = new Uint8Array(old.length + bytes.length);
    n.set(old);
    n.set(bytes, old.length);
    this.data.set(uri, n);
  }
  async size(uri: string) {
    const d = this.data.get(uri);
    if (!d) throw new Error("no such file");
    return d.length;
  }
  async read(uri: string, offset: number, length: number) {
    return (this.data.get(uri) ?? new Uint8Array()).slice(offset, offset + length);
  }
  async remove(uri: string) {
    this.data.delete(uri);
  }
}

type HubRec = { chunks: Map<number, { sha: string; bytes: Uint8Array }>; finalized: boolean; scheduleKey: string | null };

export class FakeHub {
  readonly recs = new Map<string, HubRec>();
  revoked = false;
  blockKeys = new Set<string>();
  calls = 0;

  joined(rid: string): Uint8Array {
    const r = this.recs.get(rid)!;
    const parts = [...r.chunks.entries()].sort((a, b) => a[0] - b[0]).map(([, c]) => c.bytes);
    const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
    let o = 0;
    for (const p of parts) { out.set(p, o); o += p.length; }
    return out;
  }

  http: Http = async (req: HttpRequest): Promise<HttpResponse> => {
    this.calls++;
    if (this.revoked) return { status: 401, json: { detail: "revoked" } };
    const m = req.path.match(/^\/api\/recordings\/([^/]+)(?:\/(chunks)\/(\d+)|\/(finalize))?$/);
    if (!m) return { status: 404, json: null };
    const [, rid, , seqS, fin] = m;
    if (!seqS && !fin) {
      const body = req.json as { schedule_key: string | null };
      if (body.schedule_key && this.blockKeys.has(body.schedule_key)) return { status: 403, json: { detail: "no consent" } };
      const existed = this.recs.has(rid);
      if (!existed) this.recs.set(rid, { chunks: new Map(), finalized: false, scheduleKey: body.schedule_key });
      return { status: existed ? 200 : 201, json: { id: rid } };
    }
    const rec = this.recs.get(rid);
    if (!rec) return { status: 404, json: { detail: "unknown recording" } };
    if (seqS) {
      const seq = Number(seqS);
      const bytes = req.body!;
      const sha = await sha256(bytes);
      if (sha !== req.headers?.["X-Chunk-Sha256"]) return { status: 422, json: { detail: "sha256 mismatch" } };
      const have = rec.chunks.get(seq);
      if (rec.finalized) return { status: 409, json: { detail: "recording already finalized" } };
      if (have) return have.sha === sha ? { status: 200, json: {} } : { status: 409, json: { detail: "different chunk" } };
      rec.chunks.set(seq, { sha, bytes: bytes.slice() });
      return { status: 201, json: {} };
    }
    const count = (req.json as { chunk_count: number }).chunk_count;
    const missing = [...Array(count).keys()].filter((i) => !rec.chunks.has(i));
    if (missing.length) return { status: 409, json: { detail: { missing } } };
    rec.finalized = true;
    return { status: 200, json: { finalized: true } };
  };
}

/** Wraps an Http: while `down` is true every call throws like an offline phone; `failRate` drops random calls. */
export function flaky(inner: Http, opts: { failRate?: number; rnd?: () => number } = {}) {
  const state = { down: false, failRate: opts.failRate ?? 0, dropped: 0 };
  const rnd = opts.rnd ?? Math.random;
  const http: Http = async (req) => {
    if (state.down || rnd() < state.failRate) {
      state.dropped++;
      // half of the failures happen after the hub got the request (response lost): tests idempotency
      if (!state.down && rnd() < 0.5) await inner(req);
      throw new Error("Network request failed");
    }
    return inner(req);
  };
  return { http, state };
}

/** Deterministic PRNG (mulberry32). */
export function prng(seed: number): () => number {
  let a = seed;
  return () => {
    a |= 0; a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function randomBytes(n: number, rnd: () => number): Uint8Array {
  const b = new Uint8Array(n);
  for (let i = 0; i < n; i++) b[i] = (rnd() * 256) | 0;
  return b;
}
