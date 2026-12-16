// The rules the server has too, on the examples both are tested with
// (tests/shared/decision_rules.json, tests/rules/test_shared_rules.py).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { outdatedEntries, pendingKeys, reportsByEntry, settled } from "../../src/sand/apis/static/edit-logic.js";

const file = new URL("../shared/decision_rules.json", import.meta.url);
const { cases } = JSON.parse(readFileSync(file, "utf8"));

for (const { name, reports, notes, ...expected } of cases) {
  test("the page decides as the examples say: " + name, () => {
    const status = { phase: "completed", inputs: reports };
    assert.deepEqual(pendingKeys(reports), expected.undecided);
    assert.deepEqual([...outdatedEntries(notes, reportsByEntry(status))].sort(), expected.outdated);
    assert.equal(settled(status, notes), expected.settled);
  });
}
