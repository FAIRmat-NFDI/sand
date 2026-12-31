// Sand's spoken replies in the lab view: an answer to a question is
// fetched as a clip from the server's voice and played by the page, so
// the browser's echo cancellation takes it out of the microphone. Sand
// speaks into silence, stops when the user speaks, and what the
// microphone still hears of its own voice is kept out of the live text.
// The rules: speech-logic.js.

import { onLiveText, setEchoFilter } from "../live-transcript.js";
import { ECHO_MS, interrupts, isEcho, ownWords, playDecision, QUIET_MS, spokenForm } from "./speech-logic.js";

const label = document.getElementById("speak-label");
const toggle = document.getElementById("speak-toggle");
const SPEAK_KEY = "sand.speakReplies";

const player = new Audio();
let playing = null; // {own, url, openAt} while a clip plays
let lastOwn = new Set(); // the words of the clip last played
let quietUntil = 0; // the microphone may still hear the clip until then
let heardAt = -Infinity; // the live text last grew (the user speaks)
let open = ""; // the open utterance, as last seen
let pending = null; // {timer, url, settle} a clip waiting for the user's pause
let turn = 0; // the latest reply asked for; an older one still fetching is stale

export function speechChosen() {
  return !label.hidden && toggle.checked;
}

// the clip has ended, or is cut: the microphone hears it a moment longer
function clearPlaying() {
  if (!playing) return;
  player.pause();
  URL.revokeObjectURL(playing.url);
  playing = null;
  quietUntil = performance.now() + ECHO_MS;
}

// a clip not played is dropped, not failed: the newer reply speaks
function dropPending() {
  if (!pending) return;
  clearTimeout(pending.timer);
  URL.revokeObjectURL(pending.url);
  pending.settle(true);
  pending = null;
}

// the user spoke, or a newer reply: nothing more of this one is said
function stop() {
  clearPlaying();
  dropPending();
}

// assistant.js: the recording ended; the toggle went off. Nothing more
// is said, and a reply still being fetched is not spoken either.
export function stopSpeech() {
  turn += 1;
  stop();
}

// what the microphone hears while sand speaks, and shortly after
const echoNow = (heard) => (playing || performance.now() < quietUntil) && isEcho(heard, lastOwn);

// Resolves true once the clip plays, or was cut by a newer one before
// it began (that one speaks), false when the browser would not play it.
function play(url, own) {
  stop();
  const clip = { own, url, openAt: open };
  playing = clip;
  lastOwn = own;
  player.src = url;
  return player.play().then(
    () => true,
    () => {
      if (playing !== clip) return true;
      clearPlaying();
      return false;
    },
  );
}

player.addEventListener("ended", clearPlaying);
// a clip that fails once it plays is not retold: the chat has the answer
player.addEventListener("error", clearPlaying);

// The reply spoken, if the toggle is on: fetched, then played when the
// user is quiet (QUIET_MS without the live text growing), else after
// their sentence ends, at most WAIT_MS later; a reply after that is
// read in the chat only. A newer reply replaces one still fetching,
// waiting or playing. Resolves true when the clip was played, or was
// dropped for the user's speaking or a newer reply; false when the
// voice gave none or the browser would not play it, so the caller
// sounds its tone instead.
export async function speakReply(reply) {
  if (!speechChosen()) return false;
  turn += 1;
  const mine = turn;
  let clip;
  try {
    const res = await fetch("api/voice/speak", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: spokenForm(reply) }),
    });
    if (!res.ok) return false;
    clip = await res.blob();
  } catch {
    return false;
  }
  // stale: a newer reply or a stop came while fetching
  if (mine !== turn || !speechChosen()) return true;
  dropPending();
  const url = URL.createObjectURL(clip);
  const own = ownWords(reply);
  const readyAt = performance.now();
  return new Promise((settle) => {
    const check = () => {
      const decision = playDecision(readyAt, heardAt, performance.now());
      if (decision === "wait") {
        pending = { timer: setTimeout(check, QUIET_MS / 4), url, settle };
        return;
      }
      pending = null;
      if (decision === "now") {
        settle(play(url, own));
      } else {
        URL.revokeObjectURL(url);
        settle(true);
      }
    };
    check();
  });
}

// live-transcript.js: the open utterance as it grows. Echo is already
// taken out of it; what grew since the clip began is the user's.
function onText(text, openNow) {
  if (!openNow || openNow === open) return;
  open = openNow;
  heardAt = performance.now();
  if (!playing) return;
  const grown = openNow.startsWith(playing.openAt) ? openNow.slice(playing.openAt.length) : openNow;
  if (interrupts(grown, playing.own)) stop();
}

export async function initSpeech() {
  onLiveText(onText);
  setEchoFilter(echoNow);
  toggle.addEventListener("change", () => {
    if (!toggle.checked) stopSpeech();
    try { localStorage.setItem(SPEAK_KEY, String(toggle.checked)); } catch { /* ignore */ }
  });
  try {
    const cfg = await (await fetch("ui-config")).json();
    if (!cfg.voice_available) return; // no voice: the toggle stays hidden
    let remembered = null;
    try { remembered = localStorage.getItem(SPEAK_KEY); } catch { /* ignore */ }
    toggle.checked = remembered !== "false";
    label.hidden = false;
  } catch { /* the chat alone answers */ }
}
