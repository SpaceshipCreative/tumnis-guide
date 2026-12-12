// IndexedDB for the offline queue (P0-25, FR-3.10), through `idb`
// (https://github.com/jakearchibald/idb). One database, `tumnis`, with the
// `offlineQueue` store keyed by idempotency key and read in capture order. Where
// IndexedDB is blocked (some private modes) the store runs in memory: capture still
// works online, and `persistent()` says offline capture is off.
import { type DBSchema, type IDBPDatabase, openDB } from "idb";

import type { QueueItem } from "../machines/offlineQueue";

export const IDB_NAME = "tumnis";
const STORE = "offlineQueue";

interface TumnisDB extends DBSchema {
  offlineQueue: {
    key: string;
    value: QueueItem;
    indexes: { createdAt: number };
  };
}

type Db = IDBPDatabase<TumnisDB>;

let opening: Promise<Db | null> | null = null;
let blocked = false;
const memory = new Map<string, QueueItem>();
const listeners = new Set<() => void>();

export function subscribeToStorage(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function notifyStorage(): void {
  for (const listener of listeners) listener();
}

export function hasMemoryCaptures(): boolean {
  return memory.size > 0;
}

function forgetMemory(key: string): void {
  if (memory.delete(key) && !hasMemoryCaptures()) notifyStorage();
}

function open(): Promise<Db | null> {
  opening ??= openDB<TumnisDB>(IDB_NAME, 1, {
    upgrade(db) {
      db.createObjectStore(STORE, { keyPath: "idempotencyKey" }).createIndex(
        "createdAt",
        "createdAt",
      );
    },
  }).catch(() => {
    blocked = true;
    notifyStorage();
    return null;
  });
  return opening;
}

// `memory` also holds any item whose IndexedDB write was refused (quota, a value that
// cannot be cloned): it stays queued for this page's life, and reads see it.
export const idbQueue = {
  all: async (): Promise<QueueItem[]> => {
    const db = await open();
    const items = new Map<string, QueueItem>();
    if (db) {
      for (const item of await db.getAllFromIndex(STORE, "createdAt")) {
        items.set(item.idempotencyKey, item);
      }
    }
    for (const [key, item] of memory) items.set(key, item);
    return [...items.values()].sort((a, b) => a.createdAt - b.createdAt);
  },
  put: async (item: QueueItem): Promise<void> => {
    const db = await open();
    if (db) {
      try {
        await db.put(STORE, item);
        forgetMemory(item.idempotencyKey);
        return;
      } catch {
        // Refused: keep it in memory below.
      }
    }
    memory.set(item.idempotencyKey, item);
    if (memory.size === 1) notifyStorage();
  },
  delete: async (key: string): Promise<void> => {
    forgetMemory(key);
    const db = await open();
    if (db) await db.delete(STORE, key);
  },
  has: async (key: string): Promise<boolean> => {
    if (memory.has(key)) return true;
    const db = await open();
    const stored = db !== null && (await db.count(STORE, key)) > 0;
    // The preceding write may have fallen back to memory while this read waited.
    return stored || memory.has(key);
  },
};

/** False when storage is unavailable or any capture lives only in this tab. */
export function persistent(): boolean {
  return !blocked && !hasMemoryCaptures();
}

/** Closes the open connection, so the database can be deleted (tests). */
export async function closeIdb(): Promise<void> {
  const db = await opening;
  db?.close();
  opening = null;
  blocked = false;
  memory.clear();
  notifyStorage();
}
