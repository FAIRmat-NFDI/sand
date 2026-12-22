// The spoken commands of voice mode. No imports and no page: tested in
// node (tests/js).

// Every phrase starts with "hey sand" or "hi sand": that, and "[unk]",
// is all that keeps ordinary talk from being taken for a command.
const CALLS = ["hey sand", "hi sand"];
const SAID = {
  start: ["start record", "start recording", "record"],
  // "stop" alone is no command: "hey sam, stop" is said to people too
  stop: ["stop recording", "stop the recording", "stop record"],
  // the call alone: said once when voice mode turns on, to check
  // microphone and voice
  test: [""],
};

// A command may be said with "please" after the call or at its end
// ("hey sand please stop recording", "hey sand stop recording please").
// One before the call needs no phrase: what comes before a command is
// ignored anyway (commandIn).
function politely(ending) {
  return ending ? [ending, "please " + ending, ending + " please"] : [ending];
}

// Every call with every ending: the recognizer hears "hi" as easily as
// "hey", whatever was said.
export const COMMANDS = Object.fromEntries(Object.entries(SAID).map(([command, endings]) => [
  command,
  CALLS.flatMap((call) => endings.flatMap(politely).map((ending) => (call + " " + ending).trim())),
]));

// "[unk]" stands for any other word: without it the recognizer would
// force all talk onto the words of the phrases.
//
// Vosk takes from the phrases only their words: it also reports them in
// another order ("stop sand hey") or alone ("[unk] stop [unk]"). That the
// words form a command is checked here, in commandIn.
export const GRAMMAR = [...Object.values(COMMANDS).flat(), "[unk]"];

// The longest phrase first: "hey sand stop recording" also ends with
// "stop recording", and starts with "hey sand".
const PHRASES = Object.entries(COMMANDS)
  .flatMap(([command, phrases]) => phrases.map((phrase) => [phrase, command]))
  .sort((a, b) => b[0].length - a[0].length);

// The stop command at the end of a transcript (Deepgram's, not the
// recognizer's text), as a transcription writes it: with capitals and
// punctuation, and "sand" often as a name or a word that sounds like it.
// Keep in sync with services/stop_command.py, which cuts it from the note
// (tests/shared/stop_command.json).
export const GREETINGS = "hey|hi|hay|hei|hello";
export const NAMES = "sand|sam|send|sent|san|stand|sandy|sands|sandra|zand";
export const GAP = "[^a-z]+";
const STOP_SAID = new RegExp(
  `(^|[^a-z])(please${GAP})?(${GREETINGS})${GAP}(${NAMES})${GAP}`
  + `(please${GAP})?stop${GAP}(the${GAP})?record(ing)?(${GAP}please)?[^a-z]*$`, "i");

export function stopSaidIn(transcript) {
  return STOP_SAID.test(transcript);
}

// "start", "stop", "test" or null. text is what was said between two
// pauses, e.g. "[unk] [unk] hey sand stop": a command counts only at its
// end, so one in the middle of a sentence does nothing.
export function commandIn(text) {
  const said = " " + text.trim().replace(/\s+/g, " ");
  for (const [phrase, command] of PHRASES) {
    if (said.endsWith(" " + phrase)) return command;
  }
  return null;
}
