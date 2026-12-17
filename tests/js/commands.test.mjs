import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { COMMANDS, GRAMMAR, commandIn, stopSaidIn } from "../../src/sand/apis/static/voice/commands.js";

test("every phrase gives its command", () => {
  for (const [command, phrases] of Object.entries(COMMANDS)) {
    for (const phrase of phrases) assert.equal(commandIn(phrase), command, phrase);
  }
});

test("a command counts at the end of what was said", () => {
  assert.equal(commandIn("[unk] [unk] [unk] hey sand stop recording"), "stop");
  assert.equal(commandIn("[unk] hey sand start record"), "start");
  assert.equal(commandIn("  hey sand   stop   recording "), "stop");
});

test("hey and hi, with every ending", () => {
  for (const call of ["hey sand", "hi sand"]) {
    for (const ending of ["start record", "start recording", "record"]) {
      assert.equal(commandIn(call + " " + ending), "start", call + " " + ending);
    }
    for (const ending of ["stop recording", "stop the recording", "stop record"]) {
      assert.equal(commandIn(call + " " + ending), "stop", call + " " + ending);
    }
    assert.equal(commandIn(call), "test", call);
  }
});

test("a command in the middle does nothing", () => {
  assert.equal(commandIn("hey sand stop recording [unk] [unk]"), null);
  assert.equal(commandIn("hey sand start record [unk]"), null);
});

test("the longest phrase wins", () => {
  assert.equal(commandIn("hey sand stop the recording"), "stop");
  assert.equal(commandIn("hey sand start recording"), "start");
  assert.equal(commandIn("hey sand"), "test");
});

test("other talk is no command", () => {
  for (const text of ["", "[unk]", "[unk] [unk]", "stop", "sand stop", "start record",
    "hey sam stop recording", "they sand stop recording", "hey sandstop recording",
    // "stop" alone is no command, whatever comes before
    "hey sand stop", "hi sand stop", "[unk] hey sand stop"]) {
    assert.equal(commandIn(text), null, text);
  }
});

test("the words of a command in another order, or alone, are no command", () => {
  // as the recognizer reported them for ordinary talk
  for (const text of ["stop sand hey", "[unk] stop [unk]", "start [unk] record",
    "sand sand record", "hey [unk] sand stop recording", "hey sand [unk] stop recording",
    "hey sand stop [unk]"]) {
    assert.equal(commandIn(text), null, text);
  }
});

test("the grammar holds every phrase and the unknown word", () => {
  assert.ok(GRAMMAR.includes("[unk]"));
  for (const phrase of Object.values(COMMANDS).flat()) assert.ok(GRAMMAR.includes(phrase));
});

// the server cuts the same words from the note, on the same examples
// (tests/services/test_stop_command.py)
test("the stop command at the end of a transcript", () => {
  const file = new URL("../shared/stop_command.json", import.meta.url);
  for (const [text, rest] of JSON.parse(readFileSync(file, "utf8")).cases) {
    assert.equal(stopSaidIn(text), rest !== text, text);
  }
});
