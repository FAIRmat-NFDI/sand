// The assistant during a recording: a request after "hi sand" in the live
// transcript is parsed once, acted on, answered in the lab view's chat.
// The recording runs on. Nothing happens outside a recording. The
// deciding is decide-logic.js; this file does what it decides.

import { shownPages, showStep } from "../lab.js";
import { onLiveFinal } from "../live-transcript.js";
import { beep } from "../voice/feedback.js";
import { finished, heard, requested, startLog } from "./assistant-log.js";
import { OUT_OF_SCOPE, answer, feedbackLine } from "./assistant-logic.js";
import { HOLD_MS, decideHoldExpired, decidePiece, newState } from "./decide-logic.js";

const chatEl = document.getElementById("lab-chat");
const KEPT = 8; // turns shown; the older ones go

// the state of the conversation, in one recording: it never carries
// over to another
let state = newState();
let stateIn = null;
let holdTimer = null;
// the log of each running recording, by its live connection
const logs = new Map();

// record.js: a recording starts (its live connection, the step label)
export function startAssistantLog(recording, stepLabel) {
  if (recording) logs.set(recording, startLog(stepLabel, performance.now()));
}

// record.js: the recording is uploaded; what to send, or null
export function takeAssistantLog(recording) {
  ended(recording);
  const log = logs.get(recording);
  logs.delete(recording);
  return finished(log);
}

// record.js: the recording is discarded, its log with it
export function dropAssistantLog(recording) {
  ended(recording);
  logs.delete(recording);
}

// the recording is over: words still held are logged as such, not acted on
function ended(recording) {
  if (recording !== stateIn) return;
  const log = logs.get(recording);
  if (state.held && log) {
    const { words, sure } = state.held;
    requested(log, performance.now(), { words, sure, request: null, reply: null, taken: false, why: "held, the recording ended" });
  }
  reset();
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
    let position;
    if (request.action === "step") position = request.step;
    else if (request.action === "next" || request.action === "previous") {
      const page = pages[index + (request.action === "next" ? 1 : -1)];
      if (!page) return { reply: request.action === "next" ? "This is the last step." : "This is the first step.", ok: false };
      position = page.position;
    } else return { reply: OUT_OF_SCOPE, ok: false }; // notes are the recording's own commands
    if (!showStep(position)) return { reply: answer({ query: "step", step: position }, pages).text, ok: false };
    return { reply: feedbackLine({ ...request, step: position }), ok: true };
  }
  if (request.kind === "query") return { reply: answer(request, pages).text, ok: true };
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
  if (recording !== stateIn) reset();
  stateIn = recording;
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
    // the rest may still come; if not, the words are what they were
    holdTimer = setTimeout(() => {
      holdTimer = null;
      if (recording !== stateIn || !document.body.classList.contains("lab-mode")) return;
      decideHoldExpired(state, performance.now(), host(recording, performance.now()));
    }, HOLD_MS);
  }
}

export function initAssistant() {
  onLiveFinal(onPiece);
}
