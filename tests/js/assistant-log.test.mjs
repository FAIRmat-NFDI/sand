import assert from "node:assert/strict";
import { test } from "node:test";

import { finished, heard, requested, startLog } from "../../src/sand/apis/static/assistant/assistant-log.js";

test("the log of a recording: utterances and requests, timed from its start", () => {
  const log = startLog("7: Spin Coating", 1000);
  heard(log, "spin coating at 3000 rpm", 6100, false);
  heard(log, "hi sand what is empty in step 4", 13420, false);
  requested(log, 13420, {
    words: "what is empty in step 4",
    sure: true,
    request: { kind: "query", query: "empty", step: 4 },
    reply: "Step 4, Seq-Evaporation: 2 not filled: thickness, notes.",
    taken: true,
    why: "",
  });
  requested(log, 20000, { words: "pass me the pipette", sure: false, request: { kind: "unknown" }, reply: null, taken: false, why: "unsure wake word, no request" });
  assert.deepEqual(finished(log), {
    step_label: "7: Spin Coating",
    heard: [
      { at: 5.1, text: "spin coating at 3000 rpm", pending: false },
      { at: 12.42, text: "hi sand what is empty in step 4", pending: false },
    ],
    requests: [
      {
        at: 12.42,
        words: "what is empty in step 4",
        sure: true,
        parsed: { kind: "query", query: "empty", step: 4 },
        reply: "Step 4, Seq-Evaporation: 2 not filled: thickness, notes.",
        taken: true,
      },
      { at: 19, words: "pass me the pipette", sure: false, parsed: { kind: "unknown" }, reply: null, taken: false, why: "unsure wake word, no request" },
    ],
  });
});

test("a recording the assistant heard nothing in sends no log", () => {
  assert.equal(finished(startLog("", 0)), null);
  assert.equal(finished(undefined), null);
});

test("a request names the utterances its words came from", () => {
  const log = startLog("", 1000);
  requested(log, 5200, { words: "what is empty in step 4", sure: true, request: { kind: "query", query: "empty", step: 4 }, reply: "x", taken: true, why: "joined over a pause", pieces: [{ at: 3000, text: "what is empty" }, { at: 4100, text: "in step 4" }] });
  assert.deepEqual(log.requests[0].pieces, [{ at: 2, text: "what is empty" }, { at: 3.1, text: "in step 4" }]);
  assert.equal(log.requests[0].at, 4.2);
});
