// Sand's spoken replies in the lab view: an answer to a question is
// fetched as a clip from the server's voice and played by the page, so
// the browser's echo cancellation takes it out of the microphone. Sand
// speaks into silence, stops when the user speaks, and what the
// microphone still hears of its own voice is kept out of the live text.
// The rules: speech-logic.js.

import { onLiveText, setEchoFilter } from "../live-transcript.js";
import { ECHO_MS, interrupts, isEcho, playDecision, QUIET_MS, spokenForm } from "./speech-logic.js";

const label = document.getElementById("speak-label");
const toggle = document.getElementById("speak-toggle");
const SPEAK_KEY = "sand.speakReplies";

const player = new Audio();
let playing = null; // {text, url} while a clip plays
let quietUntil = 0; // the microphone may still hear the clip until then
let heardAt = -Infinity; // the live text last grew (the user speaks)
let spokenOpen = ""; // the open utterance last seen
let pending = null; // a clip waiting for the user's pause

export function speechChosen() {
  return !label.hidden && toggle.checked;
}

function stop() {
  clearTimeout(pending?.timer);
  pending = null;
  if (!playing) return;
  player.pause();
  URL.revokeObjectURL(playing.url);
  playing = null;
  quietUntil = performance.now() + ECHO_MS;
}

// what the microphone hears while sand speaks, and shortly after
const echoNow = (heard) => (playing || performance.now() < quietUntil) && isEcho(heard, (playing || spokenLast).text);
let spokenLast = { text: "" };

function play(url, text) {
  stop();
  playing = { text, url };
  spokenLast = playing;
  player.src = url;
  player.play().catch(stop);
}

player.addEventListener("ended", stop);
player.addEventListener("error", stop);

// The reply spoken, if the toggle is on: fetched, then played when the
// user is quiet (QUIET_MS without the live text growing), else after
// their sentence ends, at most WAIT_MS later; a reply after that is
// read in the chat only. A newer reply replaces one still playing.
export async function speakReply(reply) {
  if (!speechChosen()) return;
  const text = spokenForm(reply);
  let clip;
  try {
    const res = await fetch("api/voice/speak", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
    if (!res.ok) return; // the chat has the answer
    clip = await res.blob();
  } catch {
    return;
  }
  if (!speechChosen()) return;
  const url = URL.createObjectURL(clip);
  const readyAt = performance.now();
  clearTimeout(pending?.timer);
  const check = () => {
    const decision = playDecision(readyAt, heardAt, performance.now());
    if (decision === "now") {
      pending = null;
      play(url, text);
    } else if (decision === "drop") {
      pending = null;
      URL.revokeObjectURL(url);
    } else {
      pending = { timer: setTimeout(check, QUIET_MS / 4) };
    }
  };
  check();
}

// live-transcript.js: the open utterance as it grows
function onText(text, open) {
  if (!open || open === spokenOpen) return;
  spokenOpen = open;
  heardAt = performance.now();
  if (playing && interrupts(open, playing.text)) stop();
}

export async function initSpeech() {
  onLiveText(onText);
  setEchoFilter(echoNow);
  toggle.addEventListener("change", () => {
    if (!toggle.checked) stop();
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
