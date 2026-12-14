// File access and HTTP for the uploader on the phone.
import { digest, CryptoDigestAlgorithm } from "expo-crypto";
import { File, FileMode } from "expo-file-system";
import { fetch } from "expo/fetch";

import type { AudioFiles, Http } from "../core/types.ts";

export const audioFiles: AudioFiles = {
  async size(uri) {
    const f = new File(uri);
    return f.exists ? f.size : 0;
  },
  async read(uri, offset, length) {
    const h = new File(uri).open(FileMode.ReadOnly);
    try {
      h.offset = offset;
      return await h.readBytes(length);
    } finally {
      h.close();
    }
  },
  async remove(uri) {
    const f = new File(uri);
    if (f.exists) f.delete();
  },
};

export async function sha256Hex(bytes: Uint8Array): Promise<string> {
  const d = new Uint8Array(await digest(CryptoDigestAlgorithm.SHA256, bytes as Uint8Array<ArrayBuffer>));
  return Array.from(d, (b) => b.toString(16).padStart(2, "0")).join("");
}

/** HTTP client bound to the hub address and the device token. Network errors throw; timeouts after 30 s. */
export function makeHttp(baseUrl: string, token: () => string | null): Http {
  return async (req) => {
    const headers: Record<string, string> = { ...(req.headers ?? {}) };
    const t = token();
    if (t) headers.Authorization = `Bearer ${t}`;
    let body: BodyInit | undefined;
    if (req.json !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(req.json);
    } else if (req.body) {
      body = req.body as unknown as BodyInit;
    }
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 30_000);
    try {
      const r = await fetch(`${baseUrl}${req.path}`, { method: req.method, headers, body, signal: ctrl.signal });
      const text = await r.text();
      let json: unknown = null;
      try { json = text ? JSON.parse(text) : null; } catch { json = { detail: text.slice(0, 200) }; }
      return { status: r.status, json };
    } finally {
      clearTimeout(timer);
    }
  };
}
