// The request in a piece of the live transcript: the words after "hey
// sand" / "hi sand". A piece is what was said between two pauses, as the
// transcriber writes it ("Hi, Sand. Go to step 5."); the wake word's
// misspellings are the stop command's (voice/commands.js). Pure: tested
// with node.

import { GAP, GREETINGS, NAMES, stopSaidIn } from "../voice/commands.js";

// lookbehind, not a consumed separator: "hey sand hey sand" is two
const WAKE = new RegExp(`(?<![a-z])(${GREETINGS})${GAP}(${NAMES})(?![a-z])[^a-z0-9]*`, "gi");
// heard as sand itself, not as a colleague's name ("Sam", "Sandra") or a
// word ("send"): a request after these is acted on even when unknown
const SURELY = /^(sand|sands|sandy|zand)$/i;

// → {requests: [{words, sure}, ...], pending}. `pending`: the piece ended
// on the wake word, so the next piece is the request. A piece that is
// today's stop command, split by a pause or not, is left to the code
// that stops the recording.
export function requestsIn(piece, pending = false) {
  if (stopSaidIn(piece) || (pending && stopSaidIn("hey sand " + piece))) return { requests: [], pending: false };
  const text = piece.trim();
  const starts = [...text.matchAll(WAKE)];
  const requests = [];
  if (pending) {
    // the request the last piece's wake word was waiting for
    const before = (starts.length ? text.slice(0, starts[0].index) : text).trim();
    if (before) requests.push({ words: before, sure: pending === "sure" || pending === true });
  }
  for (let i = 0; i < starts.length; i++) {
    const from = starts[i].index + starts[i][0].length;
    const to = i + 1 < starts.length ? starts[i + 1].index : text.length;
    const words = text.slice(from, to).trim();
    if (words) requests.push({ words, sure: SURELY.test(starts[i][2]) });
  }
  const last = starts[starts.length - 1];
  const endsOnWake = Boolean(last) && last.index + last[0].length >= text.length;
  return { requests, pending: endsOnWake ? (SURELY.test(last[2]) ? "sure" : "unsure") : false };
}
