// voice/speech.js with a fetch and a player the test settles: which clip
// plays when replies overlap, and what the caller learns of the outcome.
import assert from "node:assert/strict";
import test from "node:test";

import { FakeAudio, installFakePage, tick } from "./fake-page.mjs";

const { fetches, revoked } = installFakePage();
const speech = await import("../../src/sand/apis/static/voice/speech.js");
const player = FakeAudio.last;

const clip = { ok: true, blob: async () => new Blob(["mp3"]) };

// a reply asked for, its fetch still open
function ask(reply) {
  const said = speech.speakReply(reply);
  return { said, fetch: fetches.pop() };
}

// each test starts with nothing playing and no play to settle
test.beforeEach(() => {
  speech.stopSpeech();
  player.plays.length = 0;
});

test("a reply whose fetch finishes after a newer one's is not played over it", async () => {
  const older = ask("Step 1, Cleaning.");
  const newer = ask("Step 2, Spin Coating.");
  newer.fetch.resolve(clip);
  await tick();
  older.fetch.resolve(clip);
  await tick();
  assert.equal(player.plays.length, 1);
  const [play] = player.plays;
  assert.equal(play.src, player.src);
  play.resolve();
  assert.deepEqual(await Promise.all([older.said, newer.said]), [true, true]);
  player.listeners.ended.forEach((fn) => fn());
  assert.ok(revoked.includes(play.src));
});

test("a clip the browser will not play is a failure the caller hears of", async () => {
  const { said, fetch } = ask("Step 3.");
  fetch.resolve(clip);
  await tick();
  const play = player.plays.pop();
  play.reject(new Error("NotAllowedError"));
  assert.equal(await said, false);
  assert.ok(revoked.includes(play.src));
});

test("a clip cut by a newer one rejects late: dropped, not failed, and the newer one stays", async () => {
  const first = ask("Step 4.");
  first.fetch.resolve(clip);
  await tick();
  const second = ask("Step 5.");
  second.fetch.resolve(clip);
  await tick();
  const [cut, playing] = player.plays.splice(-2);
  assert.notEqual(cut.src, playing.src);
  cut.reject(new Error("AbortError"));
  assert.equal(await first.said, true);
  assert.equal(player.src, playing.src);
  playing.resolve();
  assert.equal(await second.said, true);
  assert.ok(revoked.includes(cut.src) && !revoked.includes(playing.src));
  player.listeners.ended.forEach((fn) => fn());
});

test("a stop while a reply is fetched means it is never spoken", async () => {
  const { said, fetch } = ask("Step 6.");
  speech.stopSpeech();
  fetch.resolve(clip);
  await tick();
  assert.equal(player.plays.length, 0);
  assert.equal(await said, true);
});

test("a stop while a clip plays cuts it", async () => {
  const { said, fetch } = ask("Step 7.");
  fetch.resolve(clip);
  await tick();
  const play = player.plays.pop();
  play.resolve();
  assert.equal(await said, true);
  const paused = player.paused;
  speech.stopSpeech();
  assert.equal(player.paused, paused + 1);
  assert.ok(revoked.includes(play.src));
});

test("no clip from the voice: false, so the caller sounds its tone", async () => {
  const down = ask("Step 8.");
  down.fetch.resolve({ ok: false });
  assert.equal(await down.said, false);
  const gone = ask("Step 9.");
  gone.fetch.reject(new Error("network"));
  assert.equal(await gone.said, false);
  assert.equal(player.plays.length, 0);
});
