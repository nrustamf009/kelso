// Chunk arithmetic over one append-only audio file.
//
// The phone records one continuous AAC-ADTS file (no stop/start between chunks, so no gaps). The uploader cuts it
// into fixed byte ranges; the hub joins them back byte-for-byte (kind "stream"). ADTS is a sequence of
// self-delimiting frames without a global header, so the joined file is identical to the phone's file.

/** ~60 s at 64 kbit/s. */
export const CHUNK_BYTES = 480_000;
/** Do not read the last bytes of a file that is still being written: the encoder may be mid-write. */
export const WRITE_MARGIN = 16_384;

export type ChunkRange = { seq: number; offset: number; length: number };

/** Number of chunks in a finished recording of `size` bytes. */
export function totalChunks(size: number, chunkBytes = CHUNK_BYTES): number {
  return Math.ceil(size / chunkBytes);
}

/**
 * The chunk with sequence number `seq` if it is ready to upload, else null.
 * While recording (`finalSize` null) only full chunks well behind the write position are ready.
 */
export function chunkAt(seq: number, currentSize: number, finalSize: number | null,
                        chunkBytes = CHUNK_BYTES): ChunkRange | null {
  const offset = seq * chunkBytes;
  if (finalSize === null) {
    if (currentSize < offset + chunkBytes + WRITE_MARGIN) return null;
    return { seq, offset, length: chunkBytes };
  }
  if (offset >= finalSize) return null;
  return { seq, offset, length: Math.min(chunkBytes, finalSize - offset) };
}

/** Chunks waiting for upload (for the UI and heartbeats). */
export function pendingChunks(uploaded: number, currentSize: number, finalSize: number | null,
                              chunkBytes = CHUNK_BYTES): number {
  const size = finalSize ?? currentSize;
  return Math.max(0, totalChunks(size, chunkBytes) - uploaded);
}
