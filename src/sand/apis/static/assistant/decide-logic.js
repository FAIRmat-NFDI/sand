// What a piece of the live transcript asks of the assistant, with what
// came before it: a wake word waiting for its request, a request cut by a
// pause and waiting for its rest, the follow-up window after a reply.
// Pure: the host acts (assistant.js shows the step and replies; a replay
// can record instead). Tested with node.

import { stopSaidIn } from "../voice/commands.js";
import { looksUnfinished, parseRequest, valueFree } from "./assistant-logic.js";
import { requestsIn } from "./wake-logic.js";

// after a reply: the next piece may be a request without the wake word
export const FOLLOW_UP_MS = 15000;
// after words that only start a request: their rest may follow the pause
// ("I want to know" | "the material name in step 9")
export const HOLD_MS = 4000;

export function newState() {
  return { pending: false, held: null, followUpUntil: 0 };
}

// host.shown() → {pages, index}; host.take(words, request, why, sure)
// acts and replies; host.skip(words, request, why, sure) only logs.
function parse(words, host) {
  const { pages, index } = host.shown();
  return parseRequest(words, pages, index);
}

function decideRequest(state, words, request, sure, why, now, host) {
  // "hey Sam, pass me the pipette": a colleague's name and no request in
  // the words is talk to people, not to sand
  if (!sure && request.kind === "unknown") {
    host.skip(words, request, "unsure wake word, no request", sure);
    return;
  }
  host.take(words, request, why, sure);
  state.followUpUntil = now + FOLLOW_UP_MS;
}

// the held request's time is up: it is what it was
export function decideHoldExpired(state, now, host) {
  const held = state.held;
  if (!held) return;
  state.held = null;
  decideRequest(state, held.words, parse(held.words, host), held.sure, "held, nothing followed", now, host);
}

export function decidePiece(state, piece, now, host) {
  const wasPending = state.pending;
  const found = requestsIn(piece, state.pending);
  state.pending = found.pending;
  // no wake word in it, none waiting, not the stop command
  const bare = !found.requests.length && !wasPending && !found.pending && !stopSaidIn(piece);
  if (state.held) {
    const held = state.held;
    state.held = null;
    if (bare && now - held.at <= HOLD_MS) {
      const words = `${held.words} ${piece.trim()}`;
      // "I want to know" | "the" | "rotation speed": still waiting
      const request = parse(words, host);
      if (looksUnfinished(words, request)) state.held = { words, sure: held.sure, at: held.at };
      else decideRequest(state, words, request, held.sure, "joined with the piece after the pause", now, host);
      return;
    }
    decideRequest(state, held.words, parse(held.words, host), held.sure, "held, something else followed", now, host);
  }
  if (bare && now < state.followUpUntil) {
    followUp(state, piece, now, host);
    return;
  }
  found.requests.forEach(({ words, sure }, i) => {
    const endsThePiece = i === found.requests.length - 1 && !found.pending;
    // parsed here, one by one: a taken step action moves the shown step
    const request = parse(words, host);
    if (endsThePiece && looksUnfinished(words, request)) {
      state.held = { words, sure, at: now };
      return;
    }
    decideRequest(state, words, request, sure, sure ? "wake word" : "unsure wake word", now, host);
  });
}

// taken only when the grammar understands all of it and it carries no value
function followUp(state, piece, now, host) {
  const { pages, index } = host.shown();
  const request = parseRequest(piece, pages, index);
  if (!valueFree(request, pages)) {
    const why = request.kind === "unknown" ? "follow-up window: no request" : "follow-up window: not a plain request";
    host.skip(piece, request, why, false);
    return;
  }
  host.take(piece, request, "follow-up window", false);
  state.followUpUntil = now + FOLLOW_UP_MS;
}

// The page a step action asks for: its index, or -1 when the sheet has
// none (a step that is not there, next at the last, an action that is
// not about steps).
export function pageAsked(request, pages, index) {
  if (request.action === "step") return pages.findIndex((p) => p.position === request.step);
  if (request.action === "next") return index + 1 < pages.length ? index + 1 : -1;
  if (request.action === "previous") return index > 0 ? index - 1 : -1;
  return -1;
}
