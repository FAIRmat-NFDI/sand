// What a piece of the live transcript asks of the assistant, with what
// came before it: a wake word waiting for its request, a request waiting
// for the silence that ends it, the follow-up window after a reply.
// Pure: the host acts (assistant.js shows the step and replies; a replay
// can record instead). Tested with node.
//
// The transcriber cuts speech at every short pause, so a question often
// comes in pieces ("What" | "material name?" | "in step nine"). A
// question is therefore held and joined with the pieces that follow,
// until a silence ends it: SETTLE_MS after words that make a request,
// HOLD_MS after words that only start one. A command ("go to step 5",
// "next") is done at once.

import { stopSaidIn } from "../voice/commands.js";
import { carriesValue, looksUnfinished, parseRequest, valueFree } from "./assistant-logic.js";
import { requestsIn } from "./wake-logic.js";

// after a reply: the next piece may be a request without the wake word
export const FOLLOW_UP_MS = 15000;
// after words that only start a request: their rest may follow the pause
// ("I want to know" | "the material name in step 9")
export const HOLD_MS = 4000;
// after a question: it may go on ("what is the material name" | "in step 9")
export const SETTLE_MS = 2000;
// a question is answered with what there is after this, pieces or not
export const MAX_HOLD_MS = 10000;

export function newState() {
  return { pending: false, held: null, followUpUntil: 0 };
}

// The held words: {words, sure, request (parsed), at: the first piece's
// time, last: when words were last heard, unfinished, whole: the last
// words that made a whole request with their parse ("what is empty"
// before "what is empty in"), or null, window: said without a wake word
// in the follow-up window}. Acted on when nothing more comes, at holdDue.
export function holdDue(state) {
  const { at, last, unfinished } = state.held;
  return Math.min(at + MAX_HOLD_MS, last + (unfinished ? HOLD_MS : SETTLE_MS));
}

// The user is speaking (the host sees the open utterance grow): the
// silence has not begun. The longest wait still counts from the first
// piece.
export function decideSpeaking(state, now) {
  if (state.held) state.held.last = now;
}

// a command is done at once; so is an unsure wake word with no request
// (nothing to wait for: it is skipped); everything else waits for silence
function actsAtOnce(request, sure, unfinished) {
  if (unfinished) return false;
  if (request.kind === "action" || request.kind === "yes" || request.kind === "no") return true;
  return !sure && request.kind === "unknown";
}

function hold(state, words, sure, request, at, now, window) {
  const unfinished = looksUnfinished(words, request);
  const whole = !unfinished && request.kind !== "unknown" ? { words, request } : (state.held?.whole ?? null);
  state.held = { words, sure, request, at, last: now, unfinished, whole, window };
}

// a piece that goes on with the question ("in step 3"), not one of its own ("step 3", "next")
const JOINS_ON = /^(in|for|of|on|at|and|the|from)\b/;
const isCommand = (request) => request.kind === "action" || request.kind === "yes" || request.kind === "no";

// A piece after held words is their rest when the words only started a
// request (anything may follow "I want to know"), or when sand did not
// understand the words yet ("what is the material" | "name" | "in step
// 3", the column on another step). After a whole question only when the
// joined words are the same question ("what is the material name" | "in
// step 9", misheard words between allowed): a command of its own is not
// its rest. Also not after the question got a dangling word ("what is
// empty" | "in"): the question it was still counts. A piece with a
// value in it is dictation, whatever was held.
function continues(held, joined, alone) {
  if (carriesValue(joined)) return false;
  const was = held.unfinished ? held.whole?.request : held.request;
  if (!was) return true;
  if (!held.unfinished) {
    if (isCommand(joined)) return false;
    if (isCommand(alone) && !JOINS_ON.test(alone.words)) return false;
  }
  if (was.kind === "unknown") return true;
  return joined.kind === "query" && joined.query === was.query && (joined.column ?? null) === (was.column ?? null);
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

// without the wake word: taken only when the grammar understands all of
// it and it carries no value
function decideFollowUp(state, words, request, now, host) {
  if (!valueFree(request, host.shown().pages)) {
    const why = request.kind === "unknown" ? "follow-up window: no request" : "follow-up window: not a plain request";
    host.skip(words, request, why, false);
    return;
  }
  host.take(words, request, "follow-up window", false);
  state.followUpUntil = now + FOLLOW_UP_MS;
}

// held words that are a request now: by the rule of how they were said
function decideSettled(state, held, words, request, why, now, host) {
  if (held.window) decideFollowUp(state, words, request, now, host);
  else decideRequest(state, words, request, held.sure, why, now, host);
}

// The held words, when their silence came or something else followed:
// a request is acted on; words that only start one are answered as the
// whole request they were before ("what is empty" | "in"), else get the
// "did not catch the rest" line (kind "unfinished"); quiet: not even
// that (the user started over with a new wake word).
function decideHeld(state, why, now, host, quiet = false) {
  const held = state.held;
  state.held = null;
  if (held.unfinished && held.whole) {
    decideSettled(state, held, held.whole.words, parse(held.whole.words, host), why, now, host);
    return;
  }
  const request = parse(held.words, host);
  if (held.unfinished) {
    if (!held.sure || quiet) {
      const silent = held.window ? "follow-up window: no request" : "unsure wake word, no request";
      host.skip(held.words, request, quiet ? "held, a new request followed" : silent, held.sure);
      return;
    }
    host.take(held.words, { kind: "unfinished", words: request.words }, why, held.sure);
    state.followUpUntil = now + FOLLOW_UP_MS;
    return;
  }
  decideSettled(state, held, held.words, request, why, now, host);
}

// the held words' time is up (the host's timer, at holdDue)
export function decideHoldExpired(state, now, host) {
  if (!state.held) return;
  decideHeld(state, "held, nothing followed", now, host);
}

export function decidePiece(state, piece, now, host) {
  const wasPending = state.pending;
  const found = requestsIn(piece, state.pending);
  state.pending = found.pending;
  // no wake word in it, none waiting, not the stop command
  const bare = !found.requests.length && !wasPending && !found.pending && !stopSaidIn(piece);
  if (state.held) {
    // the timer should have fired: a late piece is not the rest
    if (now > holdDue(state)) decideHeld(state, "held, nothing followed", holdDue(state), host);
  }
  if (state.held) {
    const held = state.held;
    const words = `${held.words} ${piece.trim()}`;
    const request = bare ? parse(words, host) : null;
    if (bare && continues(held, request, parse(piece, host))) {
      // "go to" | "step 5": a command, done; a question waits for its silence
      if (actsAtOnce(request, held.sure, looksUnfinished(words, request))) {
        state.held = null;
        decideSettled(state, held, words, request, "joined with the piece after the pause", now, host);
        return;
      }
      hold(state, words, held.sure, request, held.at, now, held.window);
      if (now >= held.at + MAX_HOLD_MS) decideHeld(state, "held, the longest wait", now, host);
      return;
    }
    // the piece is something else: the held words stand, the piece is read on its own
    decideHeld(state, "held, something else followed", now, host, Boolean(found.requests.length || found.pending));
  }
  if (bare && now < state.followUpUntil) {
    followUp(state, piece, now, host);
    return;
  }
  found.requests.forEach(({ words, sure }, i) => {
    const endsThePiece = i === found.requests.length - 1 && !found.pending;
    // parsed here, one by one: a taken step action moves the shown step
    const request = parse(words, host);
    if (endsThePiece && !actsAtOnce(request, sure, looksUnfinished(words, request))) {
      hold(state, words, sure, request, now, now, false);
      return;
    }
    decideRequest(state, words, request, sure, sure ? "wake word" : "unsure wake word", now, host);
  });
}

// A piece without the wake word, in the window after a reply. A command
// is done at once and dictation is left alone, as decideFollowUp says; a
// question, or words that may start one ("what"), wait for their silence
// as after a wake word.
function followUp(state, piece, now, host) {
  const request = parse(piece, host);
  const unfinished = looksUnfinished(piece, request);
  if (!unfinished && (isCommand(request) || !valueFree(request, host.shown().pages))) {
    decideFollowUp(state, piece, request, now, host);
    return;
  }
  hold(state, piece, false, request, now, now, true);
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
