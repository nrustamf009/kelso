// Shared types of the recorder core. The core has no React Native imports, so it runs (and is tested) in Node.

export type Recording = {
  /** Client-generated UUID; also the hub's recording id (idempotent create). */
  rid: string;
  /** file:// URI of the growing AAC (ADTS) file. */
  uri: string;
  scheduleKey: string | null;
  mime: string;
  startedAt: string;
  /** The hub knows this recording (PUT /api/recordings/{rid} succeeded). */
  created: boolean;
  /** Chunks 0..uploaded-1 are confirmed by the hub. Chunk i covers bytes [i*chunkBytes, (i+1)*chunkBytes). */
  uploaded: number;
  /** Size of the file once recording stopped; null while still recording. */
  finalSize: number | null;
  finalized: boolean;
  /** Hard error that needs a human (blocked by consent, conflict, revoked). Uploading stops until cleared. */
  blocked: string | null;
  /** Retry bookkeeping for network / server errors. */
  attempts: number;
  nextAttemptAt: number;
  lastError: string | null;
};

export interface QueueStore {
  list(): Promise<Recording[]>;
  get(rid: string): Promise<Recording | null>;
  put(rec: Recording): Promise<void>;
  remove(rid: string): Promise<void>;
}

export type HttpResponse = { status: number; json: unknown };
export type HttpRequest = {
  method: "GET" | "PUT" | "POST";
  path: string;
  headers?: Record<string, string>;
  json?: unknown;
  body?: Uint8Array;
};
/** Throws on network errors (offline, DNS, timeout); returns any HTTP status. */
export type Http = (req: HttpRequest) => Promise<HttpResponse>;

export interface AudioFiles {
  size(uri: string): Promise<number>;
  read(uri: string, offset: number, length: number): Promise<Uint8Array>;
  remove(uri: string): Promise<void>;
}

export type ScheduleEntry = {
  key: string;
  title: string;
  speakers: string[];
  start: string;
  end: string;
  recording_allowed: boolean;
  consent_recording: boolean;
};

export type DeviceMe = {
  device_id: number;
  room_id: string;
  room_name: string;
  event: string;
  timezone: string;
  no_recording_consent: string;
  current_key: string | null;
  schedule: ScheduleEntry[];
};
