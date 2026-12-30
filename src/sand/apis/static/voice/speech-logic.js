// The rules of sand's spoken replies, pure: when a ready clip is played,
// what the microphone hears of sand's own voice, and how a chat line is
// worded for speech. Tested with node.

// sand speaks into silence: a clip ready while the user speaks waits for
// the end of their sentence, at most WAIT_MS, then only the chat has it
export const WAIT_MS = 1000;
// the user has stopped speaking when the live text has not grown for this long
export const QUIET_MS = 400;
// the microphone still hears sand's voice shortly after the clip ended
export const ECHO_MS = 500;
// the user's words during a clip that are not sand's own stop it
export const INTERRUPT_WORDS = 2;

// A clip ready at `readyAt`, the live text last grown at `heardAt`:
// "now" (quiet), "wait" (speaking, wait for the pause), "drop" (spoke on
// past WAIT_MS).
export function playDecision(readyAt, heardAt, now) {
  if (now - heardAt >= QUIET_MS) return "now";
  return now - readyAt >= WAIT_MS ? "drop" : "wait";
}

const WORD = /[\p{L}\p{N}]+/gu;
export const words = (text) => (text.toLowerCase().match(WORD) || []);

// Whether what the microphone heard is sand's own voice: every word of
// it is in the sentence sand speaks (short stretches), or nearly every
// one (a long stretch, with a word misheard).
export function isEcho(heard, spoken) {
  const said = words(heard);
  if (!said.length) return true;
  const own = new Set(words(spoken));
  const hits = said.filter((w) => own.has(w)).length;
  return said.length <= 3 ? hits === said.length : hits / said.length >= 0.8;
}

// Whether the user's words during a clip stop it: enough words that are
// not sand's own.
export function interrupts(heard, spoken) {
  const own = new Set(words(spoken));
  return words(heard).filter((w) => !own.has(w)).length >= INTERRUPT_WORDS;
}

// a chat line as the voice should read it: units and marks in words
const SPOKEN = [
  [/°\s?C\b/g, "degrees Celsius"],
  [/\b(uL|µL|μL)\b/g, "microliters"],
  [/\bmL\b/g, "milliliters"],
  [/\bnm\b/g, "nanometers"],
  [/\bmbar\b/g, "millibar"],
  [/\brpm\b/g, "r p m"],
  [/(\d)\s*–\s*(\d)/g, "$1 to $2"],
  [/\s\/\s/g, " or "],
];
export function spokenForm(text) {
  return SPOKEN.reduce((s, [from, to]) => s.replace(from, to), text);
}
