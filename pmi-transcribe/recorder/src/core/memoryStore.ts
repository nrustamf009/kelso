import type { QueueStore, Recording } from "./types.ts";

/** In-memory QueueStore (tests; also documents the contract the SQLite store implements). */
export class MemoryStore implements QueueStore {
  readonly rows = new Map<string, Recording>();

  async list(): Promise<Recording[]> {
    return [...this.rows.values()].map((r) => ({ ...r })).sort((a, b) => a.startedAt.localeCompare(b.startedAt));
  }

  async get(rid: string): Promise<Recording | null> {
    const r = this.rows.get(rid);
    return r ? { ...r } : null;
  }

  async put(rec: Recording): Promise<void> {
    this.rows.set(rec.rid, { ...rec });
  }

  async remove(rid: string): Promise<void> {
    this.rows.delete(rid);
  }
}
