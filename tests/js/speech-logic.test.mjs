import assert from "node:assert/strict";
import test from "node:test";

import { ECHO_MS, interrupts, isEcho, ownWords, playDecision, QUIET_MS, spokenForm, WAIT_MS } from "../../src/sand/apis/static/voice/speech-logic.js";

test("a clip plays into silence, waits while the user speaks, and is dropped past WAIT_MS", () => {
  assert.equal(playDecision(1000, 0, 1000), "now");
  assert.equal(playDecision(1000, 900, 1000), "wait");
  assert.equal(playDecision(1000, 900, 900 + QUIET_MS), "now");
  assert.equal(playDecision(1000, 1900, 1000 + WAIT_MS), "drop");
  assert.equal(playDecision(1000, 1900, 1000 + WAIT_MS - 1), "wait");
  assert.ok(ECHO_MS > 0);
});

const REPLY = "Step 2, Spin Coating, rotation speed: 3000 rpm.";

test("what the microphone hears of sand's own sentence is echo, as the transcriber writes it", () => {
  const own = ownWords(REPLY);
  // smart formatting: "3,000 RPM" for sand's "3000 r p m"
  assert.equal(isEcho("Step 2, Spin Coating, rotation speed 3,000 RPM.", own), true);
  assert.equal(isEcho("3,000 RPM", own), true);
  assert.equal(isEcho("rotation speed 3000 r p m", own), true);
  assert.equal(isEcho("step 2 spin coating rotation speed 3000 our p m", own), true); // one misheard of nine
  assert.equal(isEcho("step two spin", own), false); // "two" is not sand's "2"
  assert.equal(isEcho("wait sample 2", own), false);
  assert.equal(isEcho("what is the rotation speed", own), false); // the user's question with two of sand's words
  assert.equal(isEcho("", own), true);
  const units = ownWords("Step 4, Annealing, annealing temperature: 100 °C; solvent 1 volume: 80 uL.");
  assert.equal(isEcho("Step 4, Annealing, annealing temperature 100°C, solvent 1 volume 80 µL.", units), true);
  assert.equal(isEcho("100 degrees Celsius", units), true);
});

test("the user's words stop the clip once two of them are not sand's", () => {
  const own = ownWords("This is the last step.");
  assert.equal(interrupts("this is", own), false);
  assert.equal(interrupts("wait", own), false);
  assert.equal(interrupts("wait stop", own), true);
  assert.equal(interrupts("the last sample", own), false);
  assert.equal(interrupts("3,000 RPM", ownWords(REPLY)), false); // sand's own echo never stops it
});

test("units and marks are read in words", () => {
  assert.equal(
    spokenForm("Step 4, Annealing: annealing temperature 100 / 120 °C; solvent 1 volume 80 uL; rotation speed 3000 rpm; samples 1–3: 3000 rpm."),
    "Step 4, Annealing: annealing temperature 100 or 120 degrees Celsius; solvent 1 volume 80 microliters; rotation speed 3000 r p m; samples 1 to 3: 3000 r p m.",
  );
  assert.equal(spokenForm("thickness 300 nm; pressure 1 mbar; 2 mL"), "thickness 300 nanometers; pressure 1 millibar; 2 milliliters");
  assert.equal(spokenForm("This is the last step."), "This is the last step.");
});
