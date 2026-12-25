// The assistant during a recording: a request after "hi sand" in the live
// transcript is parsed once, acted on, answered in the lab view's chat.
// The recording runs on. Nothing happens outside a recording. The
// deciding is decide-logic.js; this file does what it decides.

import { shownPages, showStep } from "../lab.js";
import { onLiveFinal } from "../live-transcript.js";
import { beep } from "../voice/feedback.js";
import { finished, heard, requested, startLog } from "./assistant-log.js";
import { OUT_OF_SCOPE, answer, feedbackLine } from "./assistant-logic.js";
import { decideHoldExpired, decidePiece, holdDue, newState, pageAsked } from "./decide-logic.js";

const chatEl = document.getElementById("lab-chat");
const UNFINISHED = "Sorry, I did not catch the rest.";
const KEPT = 8; // turns shown; the older ones go

// the state of the conversation, in one recording: it never carries
// over to another
let state = newState();
let stateIn = null;
let holdTimer = null;
// the log of each running recording, by its live connection
const logs = new Map();

// record.js: a recording starts (its live connection, the step label).
// The conversation starts new with it.
export function startAssistantLog(recording, stepLabel) {
  reset();
  stateIn = recording;
  if (recording) logs.set(recording, startLog(stepLabel, performance.now()));
}

// record.js: the recording stops, before its last text is waited for.
// Words still held are logged as such, not acted on; no reply after this.
export function endAssistant(recording) {
  if (recording !== stateIn) return;
  const log = logs.get(recording);
  if (state.held && log) {
    const { words, sure } = state.held;
    requested(log, performance.now(), { words, sure, request: null, reply: null, taken: false, why: "held, the recording ended" });
  }
  reset();
  stateIn = null;
}

// record.js: the recording is uploaded; what to send, or null
export function takeAssistantLog(recording) {
  const log = logs.get(recording);
  logs.delete(recording);
  return finished(log);
}

// record.js: the recording is discarded, its log with it
export function dropAssistantLog(recording) {
  logs.delete(recording);
}

function say(words, reply) {
  const turn = document.createElement("li");
  turn.className = "lab-chat-turn";
  const you = document.createElement("span");
  you.className = "lab-chat-you";
  you.textContent = words;
  const sand = document.createElement("span");
  sand.className = "lab-chat-sand";
  sand.textContent = reply;
  turn.append(you, sand);
  chatEl.append(turn);
  while (chatEl.children.length > KEPT) chatEl.firstChild.remove();
  chatEl.scrollTop = chatEl.scrollHeight;
}

// the reply to one request, after doing what it asks
function act(request) {
  const { pages, index } = shownPages();
  if (request.kind === "action") {
    const asked = pageAsked(request, pages, index);
    if (asked < 0) {
      if (request.action === "next") return { reply: "This is the last step.", ok: false };
      if (request.action === "previous") return { reply: "This is the first step.", ok: false };
      if (request.action === "step") return { reply: answer({ query: "step", step: request.step }, pages).text, ok: false };
      return { reply: OUT_OF_SCOPE, ok: false }; // notes are the recording's own commands
    }
    const position = pages[asked].position;
    showStep(position);
    return { reply: feedbackLine({ ...request, step: position }), ok: true };
  }
  if (request.kind === "query") return { reply: answer(request, pages).text, ok: true };
  if (request.kind === "unfinished") return { reply: UNFINISHED, ok: false };
  return { reply: OUT_OF_SCOPE, ok: false };
}

function host(recording, now) {
  const log = logs.get(recording);
  return {
    shown: shownPages,
    take(words, request, why, sure) {
      const { reply, ok } = act(request);
      if (log) requested(log, now, { words, sure, request, reply, taken: true, why });
      say(words, reply);
      beep(ok ? "ok" : "error");
    },
    skip(words, request, why, sure) {
      if (log) requested(log, now, { words, sure, request, reply: null, taken: false, why });
    },
  };
}

function reset() {
  state = newState();
  clearTimeout(holdTimer);
  holdTimer = null;
}

function onPiece(piece, recording) {
  // a recording that has stopped, or an older one
  if (recording !== stateIn) return;
  // the lab view's assistant: in the full view the user clicks
  if (!document.body.classList.contains("lab-mode")) {
    reset();
    return;
  }
  const log = logs.get(recording);
  const now = performance.now();
  if (log) heard(log, piece, now, state.pending);
  clearTimeout(holdTimer);
  holdTimer = null;
  decidePiece(state, piece, now, host(recording, now));
  if (state.held) {
    // more may still come; if not, the words are what they were
    holdTimer = setTimeout(() => {
      holdTimer = null;
      if (recording !== stateIn || !document.body.classList.contains("lab-mode")) return;
      decideHoldExpired(state, performance.now(), host(recording, performance.now()));
    }, Math.max(0, holdDue(state) - now));
  }
}

export function initAssistant() {
  onLiveFinal(onPiece);
}
