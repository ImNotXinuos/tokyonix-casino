const DB_NAME = 'tokyonix-next-cache-v1';
const STORE_NAME = 'snapshots';

type CacheRecord<T> = { key: string; value: T; savedAt: number };
let databasePromise: Promise<IDBDatabase> | null = null;

export function readCacheSync<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem('tokyonix-cache:' + key);
    if (raw) return JSON.parse(raw) as T;
  } catch { /* storage can be unavailable in Telegram WebView */ }
  return fallback;
}

export async function readCache<T>(key: string, fallback: T): Promise<T> {
  const local = readCacheSync<T>(key, fallback);
  if (local !== fallback) return local;
  if (!('indexedDB' in window)) return fallback;
  try {
    const db = await openDatabase();
    return await new Promise<T>(resolve => {
      const request = db.transaction(STORE_NAME, 'readonly').objectStore(STORE_NAME).get(key);
      request.onsuccess = () => resolve((request.result as CacheRecord<T> | undefined)?.value ?? fallback);
      request.onerror = () => resolve(fallback);
    });
  } catch { return fallback; }
}

export function writeCache<T>(key: string, value: T): void {
  if (key !== 'transactions') {
    try { localStorage.setItem('tokyonix-cache:' + key, JSON.stringify(value)); } catch { /* quota or private mode */ }
  }
  if (!('indexedDB' in window)) return;
  void openDatabase().then(db => {
    const tx = db.transaction(STORE_NAME, 'readwrite');
    tx.objectStore(STORE_NAME).put({ key, value, savedAt: Date.now() } satisfies CacheRecord<T>);
  }).catch(() => undefined);
}

function openDatabase(): Promise<IDBDatabase> {
  if (databasePromise) return databasePromise;
  databasePromise = new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, 1);
    request.onupgradeneeded = () => {
      if (!request.result.objectStoreNames.contains(STORE_NAME)) request.result.createObjectStore(STORE_NAME, { keyPath: 'key' });
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  return databasePromise;
}
