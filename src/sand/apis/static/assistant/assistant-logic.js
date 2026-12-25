// What the assistant does with a sentence: a page action (next, previous,
// step N, notes), a query about the shown draft, or nothing it knows.
// Grammar only, no model. Answers come from the lab view's pages
// (lab-logic.js labPages) and name the facts they used, so a caller can
// check every value against the sheet. Pure functions: tested with node.

const SOME_EMPTY = " · some empty"; // as lab-logic.js ends a partly filled value

export const OUT_OF_SCOPE = "Sorry, that is not something I can answer. I only know this draft.";

const NUMBERS = {
  zero: 0, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10,
  eleven: 11, twelve: 12, thirteen: 13, fourteen: 14, fifteen: 15, sixteen: 16, seventeen: 17,
  eighteen: 18, nineteen: 19, twenty: 20,
  first: 1, second: 2, third: 3, fourth: 4, fifth: 5, sixth: 6, seventh: 7, eighth: 8, ninth: 9, tenth: 10,
};
// what speech-to-text makes of a number after "step"
const HEARD_NUMBERS = { to: 2, too: 2, for: 4, free: 3, tree: 3, won: 1 };

const WAKE = /^(hey|hi|hello|ok|okay)?\s*sand[,.]?\s*/;
// the longer phrases first: "can you tell me" before "can you"
const FILLER = /\b(please|pls|i want to know|i would like to know|id like to know|i need to know|can you tell me|could you tell me|do you know|can you|could you|tell me|show me|give me|let me know)\b/g;

// Deepgram writes "Next step." and "What's empty?": the sentence dot
// goes (a decimal's stays), the apostrophe goes ("whats")
export function normalise(text) {
  return text
    .toLowerCase()
    .replace(/['’]/g, "")
    .replace(/\.(?!\d)/g, " ")
    .replace(/[^\p{L}\p{N}\s/.-]/gu, " ")
    .replace(/\s+/g, " ")
    .trim()
    .replace(WAKE, "")
    .replace(FILLER, " ")
    .replace(/\s+/g, " ")
    .trim();
}

const STEP_N = /\b(?:the\s+)?step\s+(?:number\s+)?(\S+)/; // "step 3"
const N_STEP = /\b(?:the\s+)?(\S+)\s+step\b/; // "the third step"
const INFO = /\b(?:the\s+)?(?:experiment|experimental|exp)\s+info(?:rmation)?\b/; // step 0

function numberOf(word) {
  const named = NUMBERS[word] ?? HEARD_NUMBERS[word];
  if (named !== undefined) return named;
  const bare = word.replace(/(st|nd|rd|th)$/, "");
  return /^\d+$/.test(bare) ? Number(bare) : null;
}

// "step three", "step 3rd", "step to", "the third step" → the number;
// null when no step is numbered ("which step is this" names none)
// the first "step" with a number after (or before) it: "in step, noise,
// in step nine" names step 9
function stepMatch(words) {
  for (const re of [STEP_N, N_STEP]) {
    for (const m of words.matchAll(new RegExp(re.source, "g"))) {
      const step = numberOf(m[1]);
      if (step !== null && step !== undefined) return { step, text: m[0] };
    }
  }
  const info = words.match(INFO);
  if (info) return { step: 0, text: info[0] };
  return null;
}

function stepNumber(words) {
  return stepMatch(words)?.step ?? null;
}

function withoutStep(words) {
  const m = stepMatch(words);
  if (!m) return words;
  return words.replace(m.text, " ").replace(/\s+/g, " ").trim();
}

// "step 3 spin coating", "step 9, evaporation", "the spin coating step
// 2": the step's own type right next to its number says nothing more.
// Said in one word ("spincoating") or with a hyphen ("UV-Ozone") too.
function withoutStepType(words, pages, step) {
  const page = step === null ? null : pages.find((p) => p.position === step);
  const type = page && page.position ? plain(page.title.replace(/^\d+[.:]\s*/, "")) : "";
  if (!type) return words;
  const said = type.split(" ").join("[\\s-]?");
  return words
    .replace(new RegExp(`(\\bstep\\s+(?:number\\s+)?\\S+)[\\s,]+${said}\\b`), "$1")
    .replace(new RegExp(`\\b${said}[\\s,]+(?=(?:the\\s+)?step\\b)`), "")
    .replace(/\s+/g, " ")
    .trim();
}

// a column header as said: no unit, no punctuation
function plain(header) {
  return header
    .toLowerCase()
    .replace(/\[.*?\]/g, " ")
    .replace(/[^\p{L}\p{N}\s]/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function editDistance(a, b) {
  const d = Array.from({ length: a.length + 1 }, (_, i) => [i]);
  for (let j = 1; j <= b.length; j++) d[0][j] = j;
  for (let i = 1; i <= a.length; i++) {
    for (let j = 1; j <= b.length; j++) {
      d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
    }
  }
  return d[a.length][b.length];
}

const MATCH = 0.75; // of the longer string's characters agree

const digits = (text) => (text.match(/\d+/g) || []).join(" ");
const subset = (a, b) => a.every((w) => b.includes(w));

// Exact name: 3. The user said some of the header's words ("material"
// for "Material name"): 2. The user said more words than the header
// ("sub batch" for "Batch", or misheard words around it): 0.8, so a
// close other header ("Subbatch", 0.89) wins. Else by edit distance. A
// header with another number ("Solvent 1 name" for "solvent 2 name")
// never matches; with no number said, the header's number is not
// missed, but the unnumbered header comes first ("Material name"
// before "Material name 1").
function score(want, have) {
  if (have === want) return 3;
  if (digits(want) && digits(have) && digits(want) !== digits(have)) return 0;
  const w = want.split(" ");
  const numbered = !digits(want) && digits(have);
  const h = have.split(" ").filter((x) => !(numbered && /^\d+$/.test(x)));
  const later = numbered ? 0.01 : 0;
  if (h.length && subset(w, h)) return 2 - later;
  if (h.length && subset(h, w)) return 0.8 - later;
  return 1 - editDistance(have, want) / Math.max(have.length, want.length);
}

// The sheet's header the user meant, or null: the best score, if good
// enough and not shared with another header.
export function matchColumn(said, headers) {
  const want = plain(said);
  if (!want) return null;
  const scored = headers.map((header) => ({ header, score: score(want, plain(header)) }));
  scored.sort((a, b) => b.score - a.score);
  const [best, next] = scored;
  if (!best || best.score < MATCH) return null;
  if (next && next.score === best.score && plain(next.header) !== plain(best.header)) return null;
  return best.header;
}

function headersOf(page) {
  return [...page.rows.map((r) => r.name), ...page.unfilled];
}

// checked before a step number is looked for: "one step back" names no step
const ACTIONS = [
  [/^(go\s+)?(to\s+)?(the\s+)?next(\s+step|\s+page)?$/, "next"],
  [/^(go\s+)?(to\s+)?(the\s+)?(previous|prev)(\s+step|\s+page)?$/, "previous"],
  [/^(go\s+)?(one\s+)?(step\s+)?back(\s+one)?(\s+step|\s+page)?$/, "previous"],
  [/^(start|begin|new|record|open)(\s+a)?(\s+new)?\s+(notes?|recording)$/, "start_note"],
  [/^(start|begin)\s+recording$/, "start_note"],
  [/^(stop|end|finish|close|save)(\s+the)?(\s+notes?|\s+recording)?$/, "stop_note"],
  [/^(discard|drop|delete|throw away|forget|cancel)(\s+the|\s+this)?(\s+notes?|\s+recording)$/, "discard_note"],
  [/^(discard|drop|delete|throw away|forget)$/, "discard_note"],
];
const LAST_STEP = /^(go\s+to\s+)?(the\s+)?(last|final)\s+step$/;

// what may stand around "step 3" in a plain step command
const LEAD = new Set(["go", "goto", "to", "the", "open", "show", "switch", "jump", "take", "me", "move", "lets", "back", "now", "on"]);

// Words that start a request and say nothing yet: "what is the", "go
// to", "step". The lead phrases ("I want to know") normalise to
// nothing, which counts too.
const OPENING = new Set([...LEAD, "what", "whats", "which", "how", "many", "much", "is", "are", "of", "in", "for", "and", "a", "an", "step", "steps", "i", "read", "about", "this", "that", "current", "empty", "missing"]);
// no request ends on these: "what is", "what is empty in"
const DANGLING = new Set(["is", "are", "the", "a", "an", "and", "of", "in", "for", "on", "at", "to"]);

// Cut by a pause, the rest still to come? `request` is what the grammar
// makes of the words. Understood words are a whole request ("what is
// empty", "back") unless they end on a word no request ends on; words
// not understood are unfinished when they only start a request.
export function looksUnfinished(text, request) {
  const words = normalise(text).split(" ").filter(Boolean);
  if (!words.length) return true;
  const last = words[words.length - 1];
  // "in step" | "for step": the number is still to come
  if (words.length >= 2 && last === "step" && DANGLING.has(words[words.length - 2])) return true;
  if (request.kind !== "unknown") {
    // "go to step to": the last word is the step's number, heard as "to"
    const step = stepMatch(words.join(" "));
    if (step && words.join(" ").endsWith(step.text)) return false;
    // "what" alone is understood as "what is here?", but it is a start
    if (words.length === 1 && request.kind !== "action" && OPENING.has(last)) return true;
    return DANGLING.has(last);
  }
  return words.every((w) => OPENING.has(w));
}

const QUERIES = [
  [/^(what|which)(s| is)?\s+(the\s+)?(current\s+|this\s+)?step(\s+is\s+this|\s+am\s+i\s+on)?$/, "where"],
  [/^where\s+am\s+i$/, "where"],
  [/^how\s+many\s+samples(\s+are\s+there|\s+do\s+we\s+have)?$/, "samples"],
  [/^((what(s| is)?|which)\s+)?(is\s+)?(still\s+)?(empty|missing|open|unfilled|not\s+filled)(\s+in|\s+for|\s+on)?$/, "empty"],
  [/^(what(s| is)?|which)\s+(columns?|fields?|values?)\s+(are|is)\s+(still\s+)?(empty|missing|open|unfilled|not\s+filled)(\s+in|\s+for|\s+on)?$/, "empty"],
  [/^(what(s| is)?|describe|explain|about|read)(\s+about|\s+in|\s+is)?$/, "step"],
];

// text → a request. `pages` are the lab view's pages; `index` the shown
// one, used when a query names no step.
export function parseRequest(text, pages, index) {
  const words = normalise(text);
  if (!words) return { kind: "unknown", words };
  if (/^(yes|yeah|yep|sure|ok|okay|confirm)$/.test(words)) return { kind: "yes", words };
  if (/^(no|nope|cancel|keep it)$/.test(words)) return { kind: "no", words };

  for (const [re, action] of ACTIONS) {
    if (re.test(words)) return { kind: "action", action, words };
  }
  if (LAST_STEP.test(words)) {
    return { kind: "action", action: "step", step: pages[pages.length - 1]?.position ?? 0, words };
  }

  const step = stepNumber(words);
  const rest = withoutStep(withoutStepType(words, pages, step));
  // "step 3", "go to step 3", "take me to the third step"
  if (step !== null && (rest === "" || rest.split(" ").every((w) => LEAD.has(w)))) {
    return { kind: "action", action: "step", step, words };
  }

  const current = pages[index]?.position ?? 0;
  const at = step === null ? current : step;
  for (const [re, query] of QUERIES) {
    if (re.test(rest) || (step !== null && re.test(rest.replace(/\s+(in|for|on|of|about)$/, "")))) {
      return { kind: "query", query, step: query === "samples" ? 0 : at, words };
    }
  }
  const page = pages.find((p) => p.position === at);
  // a named step the sheet does not have: the answer says so
  if (!page && step !== null) return { kind: "query", query: "step", step, words };
  if (page) {
    const said = rest
      .replace(/^(what(s| is)?|which|how\s+much|how\s+many|read)\s+/, "")
      .replace(/^(is\s+)?(the\s+)?/, "")
      .replace(/\s+(of|in|for|on|at)$/, "")
      .replace(/^(of|in|for|on|at)\s+/, "")
      .trim();
    const column = matchColumn(said, headersOf(page));
    if (column) return { kind: "query", query: "column", step: at, column, words };
  }
  return { kind: "unknown", words };
}

function stepName(page) {
  return page.position === 0 ? page.title : "Step " + page.position + ", " + page.title.replace(/^\d+[.:]\s*/, "");
}

function noSuchStep(step, pages) {
  const last = pages[pages.length - 1]?.position ?? 0;
  return { text: "There is no step " + step + ". The last step is " + last + ".", facts: [] };
}

// The answer to a query, from the pages, with the facts it states:
// {step, name, value} for each value, so a caller can check them.
export function answer(request, pages) {
  const page = pages.find((p) => p.position === request.step);
  if (!page) return noSuchStep(request.step, pages);
  const name = stepName(page);
  switch (request.query) {
    case "where":
      return { text: name + ".", facts: [{ step: page.position, name: "title", value: page.title }] };
    case "samples": {
      const text = page.sub[0] || "No sample count in the sheet.";
      return { text: text + ".", facts: [{ step: 0, name: "samples", value: page.sub[0] ?? null }] };
    }
    case "step": {
      const partly = page.rows.filter((r) => r.partly).length;
      const filled = page.rows.length + " values filled" + (partly ? " (" + partly + " for some samples only)" : "");
      const text = [name, ...page.sub].join(", ") + ". " + filled + ", " + page.unfilled.length + " not filled.";
      return { text, facts: [{ step: page.position, name: "title", value: page.title }] };
    }
    case "empty": {
      const partly = page.rows.filter((r) => r.partly);
      if (!page.unfilled.length && !partly.length) return { text: name + ": everything is filled.", facts: [] };
      const parts = [];
      if (page.unfilled.length) parts.push(page.unfilled.length + " not filled: " + page.unfilled.map(plain).join(", "));
      if (partly.length) parts.push(partly.length + " for some samples only: " + partly.map((r) => plain(r.name)).join(", "));
      return {
        text: name + ": " + parts.join("; ") + ".",
        facts: [
          ...page.unfilled.map((h) => ({ step: page.position, name: h, value: null })),
          ...partly.map((r) => ({ step: page.position, name: r.name, value: r.value })),
        ],
      };
    }
    case "column": {
      const row = page.rows.find((r) => r.name === request.column);
      if (!row) {
        return { text: name + ", " + plain(request.column) + ": not filled yet.", facts: [{ step: page.position, name: request.column, value: null }] };
      }
      const value = row.partly ? row.value.replace(SOME_EMPTY, ", empty for some samples") : row.value;
      return { text: name + ", " + plain(row.name) + ": " + value + ".", facts: [{ step: page.position, name: row.name, value: row.value }] };
    }
    default:
      return { text: OUT_OF_SCOPE, facts: [] };
  }
}

// Every stated value is in the sheet. Trivial for answers this module
// writes; the check a model's answer has to pass later.
export function grounded(facts, pages) {
  return facts.every((f) => {
    const page = pages.find((p) => p.position === f.step);
    if (!page) return false;
    if (f.name === "title") return page.title === f.value;
    if (f.name === "samples") return f.step === 0 && page.sub[0] === f.value;
    if (f.value === null) return page.unfilled.includes(f.name);
    return page.rows.some((r) => r.name === f.name && r.value === f.value);
  });
}

// one-letter units left out: "a" is also the article, and a digit before
// them already decides
const UNIT = /\b(rpm|rpms|nm|nanometers?|nanometres?|um|µm|microns?|mm|cm|ml|µl|ul|microlit(?:er|re)s?|millilit(?:er|re)s?|lit(?:er|re)s?|mg|kg|grams?|degrees?|celsius|kelvin|percent|%|sec|secs|seconds?|min|mins|minutes?|hrs?|hours?|bar|mbar|pa|torr|volts?|watts?)\b/;
const QUESTION = /^\s*(what|which|how|read|is|tell)\b|\?\s*$/i;
// words a column question may hold besides the column's name
const ASKING = new Set(["what", "whats", "which", "how", "much", "many", "read", "is", "the", "a", "an", "of", "in", "for", "on", "at", "about", "tell", "me", "it", "its", "this", "that", "current", "step", "value"]);

// every word said is the column's own (or a start of one, "temp" for
// "temperature"): "solvent 1 name is ethanol" carries a value
function onlyTheColumn(words, column) {
  const own = plain(column).split(" ");
  const near = (w) => own.some((o) => o.startsWith(w) || 1 - editDistance(o, w) / Math.max(o.length, w.length) >= MATCH);
  return words.split(" ").every((w) => !w || ASKING.has(w) || near(w));
}

// Said without a wake word, right after a request: a request only if it
// carries no value. A number is allowed when it is the step's or in the
// matched column's own name ("solvent 2 volume"); a unit never is.
// "annealing temperature 130 for all samples" is dictation. So is a
// column name alone ("annealing temperature" | pause | "130 for all
// samples"): a column question needs a step named or a question form.
// The recording's own commands are voice mode's, not a follow-up.
export function valueFree(request, pages) {
  if (request.kind !== "action" && request.kind !== "query") return false;
  if (request.kind === "action" && /_note$/.test(request.action)) return false;
  if (request.query === "column" && stepNumber(normalise(request.words)) === null && !QUESTION.test(request.words)) return false;
  if (request.column && !onlyTheColumn(withoutStep(normalise(request.words)), request.column)) return false;
  return !carriesValue(request);
}

// a number (not the step's, not the column's own), a number word or a
// unit in the words: "rotation speed 4000", "130 degrees"
export function carriesValue(request) {
  let words = withoutStep(normalise(request.words));
  if (request.column) for (const n of plain(request.column).match(/\d+/g) || []) words = words.replace(n, " ");
  if (/\d/.test(words)) return true;
  if (words.split(" ").some((w) => NUMBERS[w] !== undefined && !/^(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)$/.test(w))) return true;
  return UNIT.test(words);
}

// the chat panel's line for a page action
export function feedbackLine(request) {
  switch (request.action) {
    case "next":
      return "→ next step";
    case "previous":
      return "→ previous step";
    case "step":
      return "→ step " + request.step;
    case "start_note":
      return "● note started";
    case "stop_note":
      return "■ note saved";
    case "discard_note":
      return "✕ note discarded";
    default:
      return "";
  }
}
