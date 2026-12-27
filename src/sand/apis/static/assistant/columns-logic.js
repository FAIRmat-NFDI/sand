// The names of a sheet's columns as they are said and matched: used by
// the check of a request (assistant-logic.js) and by the questions about
// samples (samples-logic.js). Pure.

// a column header as said: no unit, no punctuation
export function plain(header) {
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
// ("sub batch" for "Batch"): 0.8, so a close other header ("Subbatch",
// 0.89) wins. Else by edit distance. A header with another number
// ("Solvent 1 name" for "solvent 2 name") never matches.
function score(want, have) {
  if (have === want) return 3;
  if (digits(want) && digits(have) && digits(want) !== digits(have)) return 0;
  const w = want.split(" ");
  const h = have.split(" ");
  // no number said: "Material name" before "Material name 1"
  const numbered = !digits(want) && digits(have) ? 0.1 : 0;
  if (subset(w, h)) return 2 - numbered;
  if (subset(h, w)) return 0.8 - numbered;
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

export function headersOf(page) {
  return [...page.rows.map((r) => r.name), ...page.unfilled];
}

// "Solvent 2 volume [uL]": its number 2, its name without it
export const numberOf = (header) => plain(header).match(/\b\d+\b/)?.[0] ?? "";
export const unnumbered = (header) =>
  plain(header)
    .replace(/\b\d+\b/g, " ")
    .replace(/\s+/g, " ")
    .trim();
