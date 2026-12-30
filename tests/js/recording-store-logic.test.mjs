import assert from "node:assert/strict";
import test from "node:test";

import { copies, copyText, durationText, FLUSH_MS, KEPT_DAYS, recoveredProblem, stillToSend, toRecover } from "../../src/sand/apis/static/recording-store-logic.js";

const NOW = Date.parse("2026-12-30T14:40:00Z");
const record = (fields) => ({
  id: "r", owner: "u1", startedAt: "2026-12-30T14:20:00Z", lastWriteAt: "2026-12-30T14:32:40Z",
  experiment: { upload_id: "u", entry_id: "e", name: "Batch 7" }, label: "3: Spin Coating",
  mimeType: "audio/webm", state: "running", transcript: "", storeLive: true, assistant: null, ...fields,
});

test("a running recording whose writes stopped is cut short; a fresh one runs in another tab", () => {
  const dead = record({ id: "dead" });
  const alive = record({ id: "alive", lastWriteAt: new Date(NOW - 2 * FLUSH_MS).toISOString() });
  const { items, again } = toRecover([alive, dead], NOW, "u1");
  assert.deepEqual(items.map((i) => [i.record.id, i.cutShort]), [["dead", true]]);
  assert.equal(again, FLUSH_MS); // when the young one would count as dead
  // three flushes missed: dead, nothing to look at again
  const late = record({ id: "late", lastWriteAt: new Date(NOW - 3 * FLUSH_MS).toISOString() });
  assert.deepEqual(toRecover([late], NOW, "u1"), { items: [{ record: late, cutShort: true }], again: 0 });
});

test("stopped and unsent recordings are offered, oldest first; sent ones are copies and another user's stay, not offered", () => {
  const { items } = toRecover([
    record({ id: "b", state: "unsent", startedAt: "2026-12-30T14:30:00Z", problem: "The upload failed." }),
    record({ id: "c", state: "sent", sentAt: "2026-12-30T14:35:00Z" }),
    record({ id: "a", state: "stopped", startedAt: "2026-12-30T14:00:00Z" }),
    record({ id: "other", state: "stopped", owner: "u2" }),
  ], NOW, "u1");
  assert.deepEqual(items.map((i) => [i.record.id, i.cutShort]), [["a", false], ["b", false]]);
  assert.equal(recoveredProblem(items[0]), "The upload did not finish.");
  assert.equal(recoveredProblem(items[1]), "The upload failed.");
});

test("a cut-short recording says how long it got and that the rest is here", () => {
  const [item] = toRecover([record({})], NOW, "u1").items;
  assert.equal(recoveredProblem(item), "It was cut short after 12 min 40 s: the page ended while recording. The audio up to then is here and is transcribed anew once sent.");
  assert.equal(durationText("2026-12-30T14:20:00Z", "2026-12-30T14:20:40Z"), "40 s");
  assert.equal(durationText("2026-12-30T14:20:00Z", "2026-12-30T14:19:00Z"), "0 s");
});

test("sent copies are kept for KEPT_DAYS, newest first, the older ones expired", () => {
  const day = 24 * 3600 * 1000;
  const fresh = record({ id: "fresh", state: "sent", sentAt: new Date(NOW - (KEPT_DAYS - 1) * day).toISOString() });
  const newer = record({ id: "newer", state: "sent", sentAt: new Date(NOW - 3600 * 1000).toISOString() });
  const old = record({ id: "old", state: "sent", sentAt: new Date(NOW - (KEPT_DAYS + 1) * day).toISOString() });
  const running = record({ id: "running" });
  const { kept, expired } = copies([fresh, old, newer, running], NOW);
  assert.deepEqual(kept.map((r) => r.id), ["newer", "fresh"]);
  assert.deepEqual(expired.map((r) => r.id), ["old"]);
});

test("a copy is named by its day, time, label, draft, length and when it was sent", () => {
  const sent = record({ state: "sent", sentAt: "2026-12-30T14:41:00Z" });
  const text = copyText(sent, "en-GB");
  assert.match(text, /^Recording of 30 Dec, \d\d:\d\d \("3: Spin Coating"\) for Batch 7, 12 min 40 s, sent \d\d:\d\d\.$/);
  assert.doesNotMatch(copyText({ ...sent, label: "" }, "en-GB"), /\(/);
});

test("a recovered recording another tab sent meanwhile is not sent again: its record says sent, or is gone", () => {
  const unsentStill = record({ id: "r", state: "unsent" });
  assert.equal(stillToSend([unsentStill], "r"), true);
  // the first tab's Retry succeeded: the record is now a sent copy
  assert.equal(stillToSend([{ ...unsentStill, state: "sent", sentAt: "2026-12-30T14:41:00Z" }], "r"), false);
  // or was discarded there
  assert.equal(stillToSend([], "r"), false);
});
