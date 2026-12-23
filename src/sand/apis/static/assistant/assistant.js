// The assistant during a recording: a request after "hi sand" in the live
// transcript is parsed once, acted on, answered in the lab view's chat.
// The recording runs on. Nothing happens outside a recording.

import { shownPages, showStep } from "../lab.js";
import { onLiveFinal } from "../live-transcript.js";
import { beep } from "../voice/feedback.js";
import { OUT_OF_SCOPE, answer, feedbackLine, parseRequest } from "./assistant-logic.js";
import { requestsIn } from "./wake-logic.js";

const chatEl = document.getElementById("lab-chat");
const KEPT = 8; // turns shown; the older ones go

// a wake word waiting for its request, and the recording it was said in:
// it never carries over to another recording
let pending = false;
let pendingIn = null;
// every request of the session: {at, piece, words, request, reply}
const history = [];

export function requestHistory() {
  return history;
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
function act(words) {
  const { pages, index } = shownPages();
  const request = parseRequest(words, pages, index);
  if (request.kind === "action") {
    let position;
    if (request.action === "step") position = request.step;
    else if (request.action === "next" || request.action === "previous") {
      const page = pages[index + (request.action === "next" ? 1 : -1)];
      if (!page) return { request, reply: request.action === "next" ? "This is the last step." : "This is the first step.", ok: false };
      position = page.position;
    } else return { request, reply: OUT_OF_SCOPE, ok: false }; // notes are the recording's own commands
    if (!showStep(position)) return { request, reply: answer({ query: "step", step: position }, pages).text, ok: false };
    return { request, reply: feedbackLine({ ...request, step: position }), ok: true };
  }
  if (request.kind === "query") return { request, reply: answer(request, pages).text, ok: true };
  return { request, reply: OUT_OF_SCOPE, ok: false };
}

function onPiece(piece, recording) {
  if (recording !== pendingIn) pending = false;
  pendingIn = recording;
  // the lab view's assistant: in the full view the user clicks
  if (!document.body.classList.contains("lab-mode")) {
    pending = false;
    return;
  }
  const found = requestsIn(piece, pending);
  pending = found.pending;
  for (const { words, sure } of found.requests) {
    const { request, reply, ok } = act(words);
    history.push({ at: new Date().toISOString(), piece, words, sure, request, reply });
    // "hey Sam, pass me the pipette": a colleague's name and no request
    // in the words is talk to people, not to sand
    if (!sure && request.kind === "unknown") continue;
    say(words, reply);
    beep(ok ? "ok" : "error");
  }
}

export function initAssistant() {
  onLiveFinal(onPiece);
}
