// Persistent queue and settings on the phone (expo-sqlite). The device token lives in expo-secure-store.
import * as SecureStore from "expo-secure-store";
import * as SQLite from "expo-sqlite";

import type { QueueStore, Recording } from "../core/types.ts";

let dbPromise: Promise<SQLite.SQLiteDatabase> | null = null;

function db(): Promise<SQLite.SQLiteDatabase> {
  if (!dbPromise) {
    dbPromise = (async () => {
      const d = await SQLite.openDatabaseAsync("pmi-recorder.db");
      await d.execAsync(`
        PRAGMA journal_mode = WAL;
        CREATE TABLE IF NOT EXISTS recordings (rid TEXT PRIMARY KEY NOT NULL, started_at TEXT NOT NULL, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL);
      `);
      return d;
    })();
  }
  return dbPromise;
}

export class SqliteStore implements QueueStore {
  async list(): Promise<Recording[]> {
    const rows = await (await db()).getAllAsync<{ data: string }>("SELECT data FROM recordings ORDER BY started_at");
    return rows.map((r) => JSON.parse(r.data) as Recording);
  }

  async get(rid: string): Promise<Recording | null> {
    const row = await (await db()).getFirstAsync<{ data: string }>("SELECT data FROM recordings WHERE rid = ?", rid);
    return row ? (JSON.parse(row.data) as Recording) : null;
  }

  async put(rec: Recording): Promise<void> {
    await (await db()).runAsync(
      "INSERT INTO recordings (rid, started_at, data) VALUES (?, ?, ?) ON CONFLICT(rid) DO UPDATE SET data = excluded.data",
      rec.rid, rec.startedAt, JSON.stringify(rec));
  }

  async remove(rid: string): Promise<void> {
    await (await db()).runAsync("DELETE FROM recordings WHERE rid = ?", rid);
  }
}

export async function getSetting(key: string): Promise<string | null> {
  const row = await (await db()).getFirstAsync<{ value: string }>("SELECT value FROM settings WHERE key = ?", key);
  return row?.value ?? null;
}

export async function setSetting(key: string, value: string | null): Promise<void> {
  const d = await db();
  if (value === null) await d.runAsync("DELETE FROM settings WHERE key = ?", key);
  else await d.runAsync("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", key, value);
}

const TOKEN_KEY = "pmi.deviceToken";
export const getToken = () => SecureStore.getItemAsync(TOKEN_KEY);
export const setToken = (t: string | null) => (t ? SecureStore.setItemAsync(TOKEN_KEY, t) : SecureStore.deleteItemAsync(TOKEN_KEY));
