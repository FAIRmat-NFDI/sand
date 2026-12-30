// recording-store.js against a small IndexedDB (fake-indexeddb.mjs):
// what is written is read back, across the whole data, and a failed
// write leaves nothing half done.
import assert from "node:assert/strict";
import test from "node:test";

import { installFakeIndexedDB } from "./fake-indexeddb.mjs";

const { backing, db } = installFakeIndexedDB();
const store = await import("../../src/sand/apis/static/recording-store.js");

const record = (fields) => ({ id: "r1", owner: "u1", state: "running", transcript: "", ...fields });
const text = async (parts) => new Blob(parts).text();

test("a record and its chunks are written and read back in order, the chunks appended flush by flush", async () => {
  await store.putRecording(record({}));
  await store.appendChunks("r1", 0, [new Blob(["abc"]), new Blob(["def"])]);
  await store.appendChunks("r1", 2, [new Blob(["ghi"])]);
  await store.putRecording(record({ transcript: "speed 3000", lastWriteAt: "t5" }));
  assert.deepEqual((await store.listRecordings()).map((r) => [r.id, r.transcript]), [["r1", "speed 3000"]]);
  assert.equal(await text(await store.chunksOf("r1")), "abcdefghi");
  // another recording's chunks are its own
  await store.putRecording(record({ id: "r2" }));
  await store.appendChunks("r2", 0, [new Blob(["xyz"])]);
  assert.equal(await text(await store.chunksOf("r1")), "abcdefghi");
  assert.equal(await text(await store.chunksOf("r2")), "xyz");
});

test("updateRecording lays the patch over the stored record; nothing for a record that is not there", async () => {
  await store.updateRecording("r1", { state: "unsent", problem: "The upload failed." });
  const r1 = (await store.listRecordings()).find((r) => r.id === "r1");
  assert.equal(r1.state, "unsent");
  assert.equal(r1.transcript, "speed 3000");
  await store.updateRecording("nobody", { state: "sent" });
  assert.equal((await store.listRecordings()).some((r) => r.id === "nobody"), false);
});

test("a failed write resolves null and leaves the data as it was", async () => {
  db.failNextWrite = true;
  assert.equal(await store.appendChunks("r1", 3, [new Blob(["jkl"]), new Blob(["mno"])]), null);
  assert.equal(await text(await store.chunksOf("r1")), "abcdefghi");
  db.failNextWrite = true;
  assert.equal(await store.putRecording(record({ transcript: "lost" })), null);
  assert.equal((await store.listRecordings()).find((r) => r.id === "r1").transcript, "speed 3000");
  // the next write goes through again
  assert.notEqual(await store.appendChunks("r1", 3, [new Blob(["jkl"])]), null);
  assert.equal(await text(await store.chunksOf("r1")), "abcdefghijkl");
});

test("deleteRecording removes the record and every chunk of it, and nothing of another", async () => {
  await store.deleteRecording("r1");
  assert.deepEqual((await store.listRecordings()).map((r) => r.id), ["r2"]);
  assert.deepEqual(await store.chunksOf("r1"), []);
  assert.equal(await text(await store.chunksOf("r2")), "xyz");
  assert.equal(backing.chunks.rows.length, 1);
});
