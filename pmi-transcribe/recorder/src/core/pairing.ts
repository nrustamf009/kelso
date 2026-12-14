// Pairing: the admin page shows a QR code with `{hub}/recorder?pair=CODE`. The app scans it (or the volunteer
// types the hub address and the code) and exchanges the code for a write-only token bound to one room.

export type PairingTarget = { baseUrl: string; code: string };

const CODE_RE = /^[A-Z0-9-]{6,16}$/;

export function normalizeCode(code: string): string {
  return code.trim().toUpperCase().replace(/\s+/g, "");
}

export function normalizeBaseUrl(raw: string): string {
  let s = raw.trim();
  if (!/^https?:\/\//i.test(s)) s = `http://${s}`;
  const u = new URL(s);
  return `${u.protocol}//${u.host}${u.pathname.replace(/\/(recorder\/?)?$/, "").replace(/\/+$/, "")}`;
}

/** Parse the QR payload. Returns null for anything that is not a hub pairing link. */
export function parsePairingPayload(text: string): PairingTarget | null {
  let u: URL;
  try {
    u = new URL(text.trim());
  } catch {
    return null;
  }
  if (u.protocol !== "http:" && u.protocol !== "https:") return null;
  const code = normalizeCode(u.searchParams.get("pair") ?? "");
  if (!CODE_RE.test(code) || !/\/recorder\/?$/.test(u.pathname)) return null;
  return { baseUrl: normalizeBaseUrl(`${u.protocol}//${u.host}${u.pathname}`), code };
}

export function isValidCode(code: string): boolean {
  return CODE_RE.test(normalizeCode(code));
}
