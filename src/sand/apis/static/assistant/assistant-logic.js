// What the assistant does with a sentence: a page action (next, previous,
// step N, notes), a query about the shown draft, or nothing it knows.
// Grammar only, no model. Answers come from the lab view's pages
// (lab-logic.js labPages) and name the facts they used, so a caller can
// check every value against the sheet. Pure functions: tested with node.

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
const FILLER = /\b(please|pls|can you|could you|tell me|show me|give me|let me know)\b/g;

export function normalise(text) {
  return text
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s/.-]/gu, " ")
    .replace(/\s+/g, " ")
    .trim()
    .replace(WAKE, "")
    .replace(FILLER, " ")
    .replace(/\s+/g, " ")
    .trim();
}

const STEP_N = /\b(?:the\s+)?step\s+(?:number\s+)?(\S+)/;

function numberOf(word) {
  const bare = word.replace(/(st|nd|rd|th)$/, "");
  if (/^\d+$/.test(bare)) return Number(bare);
  return NUMBERS[bare] ?? HEARD_NUMBERS[bare] ?? null;
}

// "step three" → 3, "step 3rd" → 3, "step to" → 2; null when no step is
// numbered ("which step is this" names none)
function stepNumber(words) {
  const m = words.match(STEP_N);
  return m ? numberOf(m[1]) : null;
}

function withoutStep(words) {
  if (stepNumber(words) === null) return words;
  return words.replace(STEP_N, " ").replace(/\s+/g, " ").trim();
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

// The sheet's header the user meant, or null. An exact or contained
// name wins; else the closest by edit distance, if close enough and
// clearly closer than the next.
export function matchColumn(said, headers) {
  const want = plain(said);
  if (!want) return null;
  const scored = headers.map((header) => {
    const have = plain(header);
    if (have === want || have.includes(want) || want.includes(have)) return { header, score: 1 };
    const longest = Math.max(have.length, want.length);
    return { header, score: 1 - editDistance(have, want) / longest };
  });
  scored.sort((a, b) => b.score - a.score);
  const [best, next] = scored;
  if (!best || best.score < MATCH) return null;
  if (next && next.score === best.score && plain(next.header) !== plain(best.header)) return null;
  return best.header;
}

function headersOf(page) {
  return [...page.rows.map((r) => r.name), ...page.unfilled];
}

const ACTIONS = [
  [/^(go\s+)?(to\s+)?(the\s+)?next(\s+step|\s+page)?$/, "next"],
  [/^(go\s+)?(to\s+)?(the\s+)?(previous|prev|last)(\s+step|\s+page)?$/, "previous"],
  [/^(go\s+)?back(\s+one)?(\s+step|\s+page)?$/, "previous"],
  [/^(start|begin|new|record|open)(\s+a)?(\s+new)?\s+(note|recording)$/, "start_note"],
  [/^(start|begin)\s+recording$/, "start_note"],
  [/^(stop|end|finish|close|save)(\s+the)?(\s+note|\s+recording)?$/, "stop_note"],
  [/^(discard|drop|delete|throw away|forget|cancel)(\s+the|\s+this)?(\s+note|\s+recording)?$/, "discard_note"],
];

const QUERIES = [
  [/^(what|which)('s| is)?\s+(the\s+)?(current\s+|this\s+)?step(\s+is\s+this|\s+am\s+i\s+on)?$/, "where"],
  [/^where\s+am\s+i$/, "where"],
  [/^how\s+many\s+samples(\s+are\s+there|\s+do\s+we\s+have)?$/, "samples"],
  [/^(what('s| is)?|which)\s+(is\s+)?(still\s+)?(empty|missing|open|unfilled|not\s+filled)(\s+in|\s+for|\s+on)?$/, "empty"],
  [/^(what('s| is)?|which)\s+(columns?|fields?|values?)\s+(are|is)\s+(still\s+)?(empty|missing|open|unfilled|not\s+filled)(\s+in|\s+for|\s+on)?$/, "empty"],
  [/^(what('s| is)?|describe|explain|about|read)(\s+about|\s+in|\s+is)?$/, "step"],
];

// text → a request. `pages` are the lab view's pages; `index` the shown
// one, used when a query names no step.
export function parseRequest(text, pages, index) {
  const words = normalise(text);
  if (!words) return { kind: "unknown", words };
  if (/^(yes|yeah|yep|sure|ok|okay|confirm)$/.test(words)) return { kind: "yes", words };
  if (/^(no|nope|cancel|keep it)$/.test(words)) return { kind: "no", words };

  const step = stepNumber(words);
  const rest = withoutStep(words);

  for (const [re, action] of ACTIONS) {
    if (step === null && re.test(words)) return { kind: "action", action, words };
  }
  // "step 3", "go to step 3", "open step three"
  if (step !== null && /^(go\s+to|goto|open|show|switch\s+to|jump\s+to)?$/.test(rest)) {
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
  if (page) {
    const said = rest
      .replace(/^(what('s| is)?|which|how\s+much|how\s+many|read)\s+/, "")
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
      const parts = [name, ...page.sub];
      const text =
        parts.join(", ") + ". " + page.rows.length + " values filled, " + page.unfilled.length + " not filled.";
      return { text, facts: [{ step: page.position, name: "title", value: page.title }] };
    }
    case "empty": {
      if (!page.unfilled.length) return { text: name + ": everything is filled.", facts: [] };
      const list = page.unfilled.map((h) => plain(h)).join(", ");
      const text = name + ": " + page.unfilled.length + " not filled: " + list + ".";
      return { text, facts: page.unfilled.map((h) => ({ step: page.position, name: h, value: null })) };
    }
    case "column": {
      const row = page.rows.find((r) => r.name === request.column);
      if (!row) {
        return { text: name + ", " + plain(request.column) + ": not filled yet.", facts: [{ step: page.position, name: request.column, value: null }] };
      }
      return { text: name + ", " + plain(row.name) + ": " + row.value + ".", facts: [{ step: page.position, name: row.name, value: row.value }] };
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
    if (f.name === "samples") return page.sub[0] === f.value;
    if (f.value === null) return page.unfilled.includes(f.name);
    return page.rows.some((r) => r.name === f.name && r.value === f.value);
  });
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
