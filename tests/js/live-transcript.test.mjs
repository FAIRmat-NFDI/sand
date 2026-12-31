// live-transcript.js driven with relay messages: what the user said is
// kept, saved and handed on; sand's own voice heard back is not.
import assert from "node:assert/strict";
import test from "node:test";

import { FakeWebSocket, installFakePage, piece } from "./fake-page.mjs";

const { elements } = installFakePage();
const live = await import("../../src/sand/apis/static/live-transcript.js");

const utterances = [];
live.onLiveFinal((said) => utterances.push(said));
const opens = [];
live.onLiveText((text, open) => opens.push(open));

function recording() {
  utterances.length = 0;
  opens.length = 0;
  const conn = live.startLiveTranscript();
  const ws = FakeWebSocket.last;
  ws.open();
  return { conn, ws };
}

// the recording stops and the relay closes: the saved transcript
async function saved(conn, ws) {
  const done = live.stopLiveTranscript(conn);
  assert.deepEqual(ws.sent, [JSON.stringify({ type: "relay-stop" })]);
  ws.close();
  return done;
}

test("what the user says is kept, shown, handed on at the pause and saved", async () => {
  live.setEchoFilter(() => false);
  const { conn, ws } = recording();
  ws.receive(piece("hi sand go to", { final: false }));
  ws.receive(piece("hi sand, go to step"));
  ws.receive(piece("five.", { speechFinal: true }));
  assert.deepEqual(utterances, ["hi sand, go to step five."]);
  assert.equal(elements.get("live-final").textContent, "hi sand, go to step five.");
  assert.equal(live.liveTextSoFar(conn), "hi sand, go to step five.");
  assert.equal(await saved(conn, ws), "hi sand, go to step five.");
});

test("sand's own voice is left out of the text, the shown and the saved; the words around it stay", async () => {
  live.setEchoFilter((heard) => heard.startsWith("Step 2"));
  const { conn, ws } = recording();
  ws.receive(piece("what's the speed?", { speechFinal: true }));
  ws.receive(piece("Step 2, spin coating", { final: false }));
  ws.receive(piece("Step 2, spin coating, rotation speed: 3,000 rpm.", { speechFinal: true }));
  ws.receive(piece("thanks.", { speechFinal: true }));
  assert.deepEqual(utterances, ["what's the speed?", "thanks."]);
  assert.ok(opens.every((open) => !open.includes("Step 2")), opens);
  assert.equal(elements.get("live-interim").textContent, "");
  assert.equal(elements.get("live-final").textContent, "what's the speed? thanks.");
  assert.equal(await saved(conn, ws), "what's the speed? thanks.");
});

test("a pause heard after sand's voice still ends the user's utterance", async () => {
  live.setEchoFilter((heard) => heard === "Nothing to repeat yet.");
  const { conn, ws } = recording();
  ws.receive(piece("hi sand, go to step"));
  ws.receive(piece("Nothing to repeat yet.", { speechFinal: true }));
  assert.deepEqual(utterances, ["hi sand, go to step"]);
  assert.equal(await saved(conn, ws), "hi sand, go to step");
});

test("the filter is asked about the user's words too and keeps them when it says no", async () => {
  const asked = [];
  live.setEchoFilter((heard) => {
    asked.push(heard);
    return false;
  });
  const { conn, ws } = recording();
  ws.receive(piece("three thousand rpm", { speechFinal: true }));
  assert.deepEqual(asked, ["three thousand rpm"]);
  assert.equal(await saved(conn, ws), "three thousand rpm");
  live.setEchoFilter(() => false);
});
