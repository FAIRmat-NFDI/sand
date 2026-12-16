// The rules the server has too, on the examples both are tested with
// (tests/shared/decision_rules.json, tests/rules/test_shared_rules.py).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  downloadBlock, outdatedEntries, pendingKeys, reportsByEntry, settledBlock,
} from "../../src/sand/apis/static/edit-logic.js";

const file = new URL("../shared/decision_rules.json", import.meta.url);
const { cases } = JSON.parse(readFileSync(file, "utf8"));

for (const { name, reports, notes, undecided, outdated, settled, download } of cases) {
  test("the page decides as the examples say: " + name, () => {
    const status = { phase: "completed", inputs: reports };
    assert.deepEqual(pendingKeys(reports), undecided);
    assert.deepEqual([...outdatedEntries(notes, reportsByEntry(status))].sort(), outdated);
    assert.equal(settledBlock(status, notes) === "", settled);
    assert.equal(downloadBlock(status, notes) === "", download);
  });
}
