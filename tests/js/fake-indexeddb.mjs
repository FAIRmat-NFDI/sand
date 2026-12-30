// A small IndexedDB for node: what recording-store.js uses, and no
// more. Object stores with a key path (a field or a list of fields),
// one index, put/get/getAll/delete, key ranges, transactions that
// commit as a whole or not at all, and a switch to make the next write
// fail. The data lives in `backing` across open() calls, as a
// browser's does across reloads.

const compare = (a, b) => {
  if (Array.isArray(a)) {
    for (let i = 0; i < a.length; i += 1) {
      const c = compare(a[i], b[i]);
      if (c) return c;
    }
    return 0;
  }
  return a < b ? -1 : a > b ? 1 : 0;
};
const keyOf = (keyPath, value) => (Array.isArray(keyPath) ? keyPath.map((k) => value[k]) : value[keyPath]);
const sameKey = (a, b) => compare(a, b) === 0;

class KeyRange {
  constructor(lower, upper) {
    this.lower = lower;
    this.upper = upper;
  }
  static only(key) {
    return new KeyRange(key, key);
  }
  static bound(lower, upper) {
    return new KeyRange(lower, upper);
  }
  has(key) {
    return compare(key, this.lower) >= 0 && compare(key, this.upper) <= 0;
  }
}

const later = (fn) => queueMicrotask(fn);

function request(tx, work) {
  const req = { result: undefined, onsuccess: null, onerror: null };
  tx.pending.push(() => {
    req.result = work();
    req.onsuccess?.();
  });
  return req;
}

class Store {
  constructor(tx, table, keyPath, indexes) {
    this.tx = tx;
    this.table = table; // {rows: [], keyPath}
    this.keyPath = keyPath;
    this.indexes = indexes;
  }
  put(value) {
    return request(this.tx, () => {
      if (this.tx.db.failNextWrite) {
        this.tx.db.failNextWrite = false;
        throw new Error("write failed");
      }
      const key = keyOf(this.keyPath, value);
      this.tx.writes.push({ table: this.table, key, value: structuredClone(value) });
      return key;
    });
  }
  get(key) {
    return request(this.tx, () => this.tx.read(this.table).find((row) => sameKey(keyOf(this.keyPath, row), key)));
  }
  getAll(range) {
    return request(this.tx, () => this.tx.read(this.table).filter((row) => !range || range.has(keyOf(this.keyPath, row))));
  }
  delete(keyOrRange) {
    return request(this.tx, () => {
      const range = keyOrRange instanceof KeyRange ? keyOrRange : KeyRange.only(keyOrRange);
      this.tx.writes.push({ table: this.table, range });
    });
  }
  index(name) {
    const path = this.indexes[name];
    return { getAll: (range) => request(this.tx, () => this.tx.read(this.table).filter((row) => !range || range.has(keyOf(path, row)))) };
  }
}

class Transaction {
  constructor(db, names) {
    this.db = db;
    this.names = names;
    this.pending = [];
    this.writes = [];
    this.oncomplete = null;
    this.onerror = null;
    this.onabort = null;
    later(() => this.run());
  }
  objectStore(name) {
    if (!this.names.includes(name)) throw new Error("store not in this transaction: " + name);
    const table = this.db.tables[name];
    return new Store(this, table, table.keyPath, table.indexes);
  }
  // what the store holds with this transaction's writes applied
  read(table) {
    let rows = table.rows.map((r) => structuredClone(r));
    for (const write of this.writes) {
      if (write.table !== table) continue;
      if (write.range) rows = rows.filter((r) => !write.range.has(keyOf(table.keyPath, r)));
      else rows = [...rows.filter((r) => !sameKey(keyOf(table.keyPath, r), write.key)), write.value];
    }
    return rows;
  }
  run() {
    try {
      // requests made by a success handler run in the same transaction
      while (this.pending.length) this.pending.shift()();
    } catch {
      this.writes = [];
      later(() => this.onabort?.());
      return;
    }
    for (const table of new Set(this.writes.map((w) => w.table))) table.rows = this.read(table);
    later(() => this.oncomplete?.());
  }
}

class Database {
  constructor(backing) {
    this.tables = backing;
    this.failNextWrite = false;
    this.objectStoreNames = { contains: (name) => name in backing };
  }
  createObjectStore(name, { keyPath }) {
    this.tables[name] = { rows: [], keyPath, indexes: {} };
    const table = this.tables[name];
    return { createIndex: (indexName, path) => { table.indexes[indexName] = path; } };
  }
  transaction(names, mode) {
    return new Transaction(this, Array.isArray(names) ? names : [names], mode);
  }
}

// installs `indexedDB` and `IDBKeyRange` on globalThis; → the backing
// store, to look at, and the database for `failNextWrite`
export function installFakeIndexedDB() {
  const backing = {};
  const db = new Database(backing);
  let created = false;
  globalThis.IDBKeyRange = KeyRange;
  globalThis.indexedDB = {
    open() {
      const req = { result: db, onupgradeneeded: null, onsuccess: null, onerror: null, onblocked: null };
      later(() => {
        if (!created) {
          created = true;
          req.onupgradeneeded?.();
        }
        req.onsuccess?.();
      });
      return req;
    },
  };
  return { backing, db };
}
