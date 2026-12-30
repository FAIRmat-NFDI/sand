// The browser's own storage (IndexedDB) for recordings, written while
// they run: the audio chunk by chunk, the live text and the assistant's
// log at every flush. A reload, a crash or an empty battery loses at
// most the seconds since the last write; the page offers what is left
// on the next load (record.js). Nothing leaves the device.
//
// Best effort: every function resolves, with null or nothing, when the
// storage is not there (a private window, a full disk); the recording
// goes on in memory as before.

const DB_NAME = "sand-recordings";
const RECORDINGS = "recordings";
const CHUNKS = "chunks";

let opening = null;

function open() {
  if (opening) return opening;
  opening = new Promise((resolve) => {
    let request;
    try {
      request = indexedDB.open(DB_NAME, 1);
    } catch {
      resolve(null);
      return;
    }
    request.onupgradeneeded = () => {
      const db = request.result;
      db.createObjectStore(RECORDINGS, { keyPath: "id" });
      db.createObjectStore(CHUNKS, { keyPath: ["id", "seq"] }).createIndex("id", "id");
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => resolve(null);
    request.onblocked = () => resolve(null);
  });
  return opening;
}

// runs `fn(stores)` in one transaction; resolves with `result()` once it
// committed, null when it failed
async function transact(names, mode, fn, result = () => undefined) {
  const db = await open();
  if (!db) return null;
  return new Promise((resolve) => {
    let tx;
    try {
      tx = db.transaction(names, mode);
    } catch {
      resolve(null);
      return;
    }
    const stores = Object.fromEntries(names.map((name) => [name, tx.objectStore(name)]));
    let out;
    try {
      out = fn(stores);
    } catch {
      resolve(null);
      return;
    }
    tx.oncomplete = () => resolve(result(out));
    tx.onerror = () => resolve(null);
    tx.onabort = () => resolve(null);
  });
}

// asks the browser not to evict the storage when space runs short
export function keepStorage() {
  try {
    navigator.storage?.persist?.();
  } catch {
    // not offered: the storage stays best effort
  }
}

export function putRecording(record) {
  return transact([RECORDINGS], "readwrite", (s) => s[RECORDINGS].put(record));
}

// the stored record with `patch` over it; nothing when it is not there
export function updateRecording(id, patch) {
  return transact([RECORDINGS], "readwrite", (s) => {
    const get = s[RECORDINGS].get(id);
    get.onsuccess = () => {
      if (get.result) s[RECORDINGS].put({ ...get.result, ...patch });
    };
  });
}

// `blobs` appended as the chunks from `seq` on
export function appendChunks(id, seq, blobs) {
  return transact([CHUNKS], "readwrite", (s) => {
    blobs.forEach((data, i) => s[CHUNKS].put({ id, seq: seq + i, data }));
  });
}

export function listRecordings() {
  return transact([RECORDINGS], "readonly", (s) => s[RECORDINGS].getAll(), (req) => req.result || []);
}

// the chunks of a recording, in order
export function chunksOf(id) {
  return transact(
    [CHUNKS], "readonly",
    (s) => s[CHUNKS].index("id").getAll(IDBKeyRange.only(id)),
    (req) => (req.result || []).sort((a, b) => a.seq - b.seq).map((c) => c.data),
  );
}

export function deleteRecording(id) {
  return transact([RECORDINGS, CHUNKS], "readwrite", (s) => {
    s[RECORDINGS].delete(id);
    s[CHUNKS].delete(IDBKeyRange.bound([id, 0], [id, Number.MAX_SAFE_INTEGER]));
  });
}
