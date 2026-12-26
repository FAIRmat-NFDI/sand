// Whether a piece of the live transcript calls sand, and the words that
// follow the call. A piece is what was said between two pauses, as the
// transcriber writes it ("Hi, Sand. Go to step 5."); the wake word's
// misspellings are the stop command's (voice/commands.js). Pure: tested
// with node.

import { GAP, GREETINGS, NAMES, stopSaidIn } from "../voice/commands.js";

const WAKE = new RegExp(`(?<![a-z])(${GREETINGS})${GAP}(${NAMES})(?![a-z])[^a-z0-9]*`, "gi");
// heard as sand itself, not as a colleague's name ("Sam", "Sandra") or a
// word ("send")
const SURELY = /^(sand|sands|sandy|zand)$/i;
// A greeting that starts a sentence, or "high" before a word sand's name
// is heard as: "Hi, son.", "High sand," are sand's name misheard more
// often than talk. Whether it was for sand is the reader's to say.
const GREETED = new RegExp(`(?:^|[.?!,]\\s*)((?:${GREETINGS})${GAP}[a-z]|high${GAP}(?:${NAMES}|son|sun)(?![a-z]))`, "i");

const NOT_CALLED = { words: null, sure: false, named: false, pending: false };

// → {words, sure, named, pending}.
// words: what follows the first call, to the piece's end (a second call
//   in it included), with the call itself when it was not surely sand;
//   null when the piece calls nobody.
// sure: sand's own name was heard. named: a name sand's is taken for
//   was heard ("Sam"); false after a greeting alone ("Hi, son").
// pending ("sure" | "unsure" | false): the piece ended on the wake word,
//   the next piece is the request. Pass it back in with that piece.
// Today's stop command, split by a pause or not, is left to the code
// that stops the recording.
export function called(piece, pending = false) {
  if (stopSaidIn(piece) || (pending && stopSaidIn("hey sand " + piece))) return NOT_CALLED;
  const text = piece.trim();
  const wakes = [...text.matchAll(WAKE)];
  const last = wakes[wakes.length - 1];
  const endsOnWake = Boolean(last) && last.index + last[0].length >= text.length;
  const next = endsOnWake ? (SURELY.test(last[2]) ? "sure" : "unsure") : false;
  const sure = pending === "sure" || wakes.some((w) => SURELY.test(w[2]));
  if (pending) {
    // only the wake word again ("Hi, Sand." | "Hi, Sand."): still waiting
    const onlyWake = wakes.length === 1 && wakes[0].index === 0 && endsOnWake;
    if (!text || onlyWake) return { ...NOT_CALLED, pending: next || pending };
    return { words: text, sure, named: true, pending: false };
  }
  if (wakes.length) {
    const after = text.slice(wakes[0].index + wakes[0][0].length).trim();
    if (!after) return { ...NOT_CALLED, pending: next };
    // "Hi, Sam. Pass me the pipette": the reader needs the name to tell
    return { words: sure ? after : text.slice(wakes[0].index).trim(), sure, named: true, pending: false };
  }
  const greeted = GREETED.exec(text);
  if (greeted) return { words: text.slice(greeted.index + greeted[0].indexOf(greeted[1])).trim(), sure: false, named: false, pending: false };
  return NOT_CALLED;
}
