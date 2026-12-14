import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { chunkAt, pendingChunks, totalChunks, WRITE_MARGIN } from "../src/core/chunks.ts";
import { MemoryStore } from "../src/core/memoryStore.ts";
import { normalizeBaseUrl, parsePairingPayload } from "../src/core/pairing.ts";
import { pickTalk } from "../src/core/schedule.ts";
import type { ScheduleEntry } from "../src/core/types.ts";
import { backoffMs, newRecording, recoverAfterCrash, Uploader } from "../src/core/uploader.ts";
import { FakeHub, flaky, MemFiles, prng, randomBytes, sha256 } from "./helpers.ts";

describe("chunks", () => {
  it("only cuts full chunks well behind the write position while recording", () => {
    assert.equal(chunkAt(0, 999, null, 1000), null);
    assert.equal(chunkAt(0, 1000 + WRITE_MARGIN - 1, null, 1000), null);
    assert.deepEqual(chunkAt(0, 1000 + WRITE_MARGIN, null, 1000), { seq: 0, offset: 0, length: 1000 });
    assert.deepEqual(chunkAt(2, 2500, 2500, 1000), { seq: 2, offset: 2000, length: 500 });
    assert.equal(chunkAt(3, 2500, 2500, 1000), null);
    assert.equal(totalChunks(2500, 1000), 3);
    assert.equal(totalChunks(3000, 1000), 3);
    assert.equal(pendingChunks(1, 0, 2500, 1000), 2);
  });
});

describe("pairing", () => {
  it("parses the hub QR link", () => {
    assert.deepEqual(parsePairingPayload("https://hub.example.ts.net/recorder?pair=ab2c-d3ef"),
      { baseUrl: "https://hub.example.ts.net", code: "AB2C-D3EF" });
    assert.deepEqual(parsePairingPayload("http://192.168.1.20:8000/recorder?pair=ABCD2345"),
      { baseUrl: "http://192.168.1.20:8000", code: "ABCD2345" });
    assert.equal(parsePairingPayload("https://evil.example/other?pair=ABCD2345"), null);
    assert.equal(parsePairingPayload("hello"), null);
    assert.equal(parsePairingPayload("javascript:alert(1)//recorder?pair=ABCD2345"), null);
  });
  it("normalizes typed hub addresses", () => {
    assert.equal(normalizeBaseUrl("192.168.1.20:8000/"), "http://192.168.1.20:8000");
    assert.equal(normalizeBaseUrl("https://hub.x.ts.net/recorder"), "https://hub.x.ts.net");
  });
});

describe("schedule", () => {
  const e = (key: string, start: string, end: string): ScheduleEntry =>
    ({ key, title: key, speakers: [], start, end, recording_allowed: true, consent_recording: true });
  const sched = [e("a", "2027-03-12T09:00:00-08:00", "2027-03-12T09:45:00-08:00"),
                 e("b", "2027-03-12T10:00:00-08:00", "2027-03-12T10:45:00-08:00")];
  it("picks the running talk, with slack before the start", () => {
    assert.equal(pickTalk(sched, new Date("2027-03-12T09:20:00-08:00"))?.key, "a");
    assert.equal(pickTalk(sched, new Date("2027-03-12T09:52:00-08:00"))?.key, "b");
    assert.equal(pickTalk(sched, new Date("2027-03-12T08:00:00-08:00"))?.key, "a");
    assert.equal(pickTalk(sched, new Date("2027-03-13T08:00:00-08:00")), null);
  });
});

describe("uploader", () => {
  const CH = 1000;
  function setup(seed = 1, failRate = 0) {
    const store = new MemoryStore();
    const files = new MemFiles();
    const hub = new FakeHub();
    const net = flaky(hub.http, { failRate, rnd: prng(seed) });
    let clock = 0;
    const make = () => new Uploader({ store, http: net.http, files, sha256, chunkBytes: CH, now: () => clock });
    return { store, files, hub, net, make, advance: (ms: number) => { clock += ms; } };
  }

  it("uploads a finished recording byte-exact and deletes the local file", async () => {
    const t = setup();
    const rnd = prng(7);
    const audio = randomBytes(5300, rnd);
    t.files.append("f1", audio);
    const rec = newRecording("r1", "f1", "A|x", new Date(0));
    rec.finalSize = audio.length;
    await t.store.put(rec);
    await t.make().tick();
    assert.deepEqual(t.hub.joined("r1"), audio);
    assert.equal(t.hub.recs.get("r1")!.finalized, true);
    assert.equal(t.files.data.has("f1"), false);
    assert.equal((await t.store.list()).length, 0);
  });

  it("keeps everything on the phone while offline and catches up afterwards", async () => {
    const t = setup();
    const up = t.make();
    await t.store.put(newRecording("r1", "f1", null, new Date(0)));
    const rnd = prng(3);
    const all: Uint8Array[] = [];
    for (let i = 0; i < 30; i++) { // 30 "seconds" of 2000 bytes
      const b = randomBytes(2000, rnd);
      all.push(b);
      t.files.append("f1", b);
      if (i === 8) t.net.state.down = true;
      if (i === 22) t.net.state.down = false;
      t.advance(1000);
      await up.tick();
    }
    assert.ok(t.net.state.dropped > 0);
    const rec = (await t.store.get("r1"))!;
    rec.finalSize = await t.files.size("f1");
    await t.store.put(rec);
    for (let i = 0; i < 10 && t.store.rows.size; i++) { t.advance(70_000); await up.tick(); }
    const expected = new Uint8Array(Buffer.concat(all));
    assert.deepEqual(t.hub.joined("r1"), expected);
    assert.equal(t.store.rows.size, 0);
  });

  it("simulates a 6-hour day: random drops, lost responses, an app crash — no chunk lost or duplicated", async () => {
    const t = setup(42, 0.15);
    let up = t.make();
    const rnd = prng(9);
    const talks = 6;
    const expected = new Map<string, Uint8Array>();
    for (let k = 0; k < talks; k++) { // six 60-minute talks, one "second" = 133 bytes, chunks of 1000 bytes
      const rid = `talk-${k}`;
      await t.store.put(newRecording(rid, `file-${k}`, `A|${k}`, new Date(k * 3600_000)));
      const parts: Uint8Array[] = [];
      for (let s = 0; s < 3600; s += 10) {
        const b = randomBytes(1330, rnd);
        parts.push(b);
        t.files.append(`file-${k}`, b);
        t.advance(10_000);
        if (s % 30 === 0) await up.tick();
        if (k === 3 && s === 1800) { // the app is killed mid-talk and restarted; recording stopped at that point
          up = t.make();
          assert.equal(await recoverAfterCrash(t.store, t.files, null), 1);
          break;
        }
      }
      expected.set(rid, new Uint8Array(Buffer.concat(parts)));
      const rec = (await t.store.get(rid))!;
      if (rec.finalSize === null) { rec.finalSize = await t.files.size(`file-${k}`); await t.store.put(rec); }
    }
    for (let i = 0; i < 200 && t.store.rows.size; i++) { t.advance(61_000); await up.tick(); }
    assert.equal(t.store.rows.size, 0, "queue drained");
    for (const [rid, bytes] of expected) {
      assert.equal(t.hub.recs.get(rid)!.finalized, true);
      assert.deepEqual(t.hub.joined(rid), bytes, `${rid} byte-exact`);
    }
    assert.ok(t.net.state.dropped > 50, `exercised failures (${t.net.state.dropped})`);
  });

  it("re-sends chunks the hub reports missing at finalize", async () => {
    const t = setup();
    const audio = randomBytes(3500, prng(5));
    t.files.append("f1", audio);
    const rec = newRecording("r1", "f1", null, new Date(0));
    rec.finalSize = audio.length;
    rec.created = true;
    rec.uploaded = 4; // phone believes all were sent, the hub has none (restored from backup)
    t.hub.recs.set("r1", { chunks: new Map(), finalized: false, scheduleKey: null });
    await t.store.put(rec);
    const up = t.make();
    await up.tick();
    await up.tick();
    assert.deepEqual(t.hub.joined("r1"), audio);
    assert.equal(t.hub.recs.get("r1")!.finalized, true);
  });

  it("stops on a consent block and keeps the audio", async () => {
    const t = setup();
    t.hub.blockKeys.add("C|10");
    t.files.append("f1", randomBytes(2000, prng(1)));
    const rec = newRecording("r1", "f1", "C|10", new Date(0));
    rec.finalSize = 2000;
    await t.store.put(rec);
    await t.make().tick();
    const after = (await t.store.get("r1"))!;
    assert.match(after.blocked ?? "", /no consent/);
    assert.equal(t.files.data.has("f1"), true);
  });

  it("reports a revoked device", async () => {
    const t = setup();
    t.hub.revoked = true;
    t.files.append("f1", randomBytes(2000, prng(1)));
    const rec = newRecording("r1", "f1", null, new Date(0));
    rec.finalSize = 2000;
    await t.store.put(rec);
    const up = t.make();
    await up.tick();
    assert.equal(up.status.revoked, true);
    assert.equal(t.files.data.has("f1"), true);
  });

  it("backs off 2 s → 60 s", () => {
    assert.deepEqual([1, 2, 3, 6, 10].map(backoffMs), [2000, 4000, 8000, 60000, 60000]);
  });
});
