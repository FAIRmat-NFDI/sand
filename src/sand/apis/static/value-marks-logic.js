// Where the numbers and units are in a text, for the chat to show them:
// positions only, the text is never changed. The same reading as the
// server's sheet_edit/numbers.py, without the values; both are tested on
// tests/shared/value_marks.json. Pure functions: tested with node.

const ONES = new Map(Object.entries({
  zero: 0, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9,
  ten: 10, eleven: 11, twelve: 12, thirteen: 13, fourteen: 14, fifteen: 15, sixteen: 16,
  seventeen: 17, eighteen: 18, nineteen: 19,
}));
const TENS = new Map(Object.entries({
  twenty: 20, thirty: 30, forty: 40, fifty: 50, sixty: 60, seventy: 70, eighty: 80, ninety: 90,
}));
const SCALES = new Map(Object.entries({ thousand: 1000, million: 1000000 }));
const HUNDRED = 100;
const DIGIT_WORD = 10; // ones words below this are single digits ('point two five')

// The server reads units with pint; the page has this list instead. A
// unit not in it stays plain, its number is still marked. Spellings of
// three letters or more are in lower case and match in any case
// ('Seconds', 'RPM'); the others match as written ('mM', 'µL').
export const UNITS = new Set([
  "sec", "secs", "second", "seconds", "ms", "millisecond", "milliseconds",
  "min", "mins", "minute", "minutes", "hr", "hrs", "hour", "hours",
  "rpm", "krpm", "rpm/s",
  "nm", "nanometer", "nanometers", "nanometre", "nanometres",
  "µm", "um", "micrometer", "micrometers", "micron", "microns",
  "mm", "millimeter", "millimeters", "cm", "centimeter", "centimeters", "meter", "meters",
  "µl", "µL", "ul", "uL", "microliter", "microliters", "microlitre", "microlitres",
  "ml", "mL", "milliliter", "milliliters", "millilitre", "millilitres",
  "liter", "liters", "litre", "litres",
  "mg", "milligram", "milligrams", "µg", "ug", "microgram", "micrograms",
  "gram", "grams", "kg", "kilogram", "kilograms",
  "mM", "µM", "uM", "molar", "millimolar", "mol", "mmol", "mole", "moles",
  "mol/L", "mol/l", "mmol/L", "mg/ml", "mg/mL", "g/l", "g/L",
  "kelvin", "mbar", "millibar", "bar", "Pa", "pascal", "torr", "mtorr",
  "percent", "ppm", "angstrom", "angstroms", "Å/s", "nm/s",
  "cm^2", "cm²", "mm^2", "mm²",
  "mV", "volt", "volts", "millivolt", "millivolts", "mA", "milliamp", "milliampere",
  "mW", "watt", "watts", "eV", "Hz", "hertz", "mW/cm^2", "mA/cm^2", "kV", "psi",
  "µm/s", "mm/s", "ml/min", "mL/min", "µl/min", "ul/s", "µl/s",
]);
// where lab speech is not the standard spelling: 'C' and 'degrees' are °C
export const LAB_SPEECH = new Set([
  "c", "degc", "°c", "° c", "deg", "degs", "deg c", "degree", "degrees", "degree c", "degrees c",
  "degree celsius", "degrees celsius", "celsius", "per cent", "rpm per second",
  "angstrom per second", "angstroms per second", "square centimeter", "square centimeters",
  "square centimetre", "square centimetres", "cm2", "mm2", "a/s",
]);
// English words that are also unit spellings, and ordinal endings ('2nd')
export const NOT_UNITS = new Set(["a", "an", "at", "as", "in", "to", "point", "per", "st", "nd", "rd", "th"]);
// the only single letters taken as units; m, g, l, A, V are more likely a word
export const SINGLE_LETTERS = new Set(["s", "h", "K", "M", "C", "%", "Å"]);
const WORD_LENGTH = 3;
const MAX_UNIT_WORDS = 3; // 'rpm per second'
const UNIT_TOKEN = /[A-Za-zµμ°º℃Å%][A-Za-zµμ°º℃Å%/²]*(?:\^?\d)?/y;
// Greek mu for the micro sign, the ordinal indicator º for °, ℃ as one char
const SPELLING_FIXES = { "μ": "µ", "º": "°", "℃": "°C" };

const W = String.raw`\p{L}\p{N}_`; // a word character, as the server's \w
const DIGITS = new RegExp(
  String.raw`(?<![${W})^])(?<!\d\.)` // not inside a word or 'Pb(...)3', 'cm^2', '1.2.3'
  + String.raw`(?:(?<![${W}.−-])[−-])?` // a glued sign (also the Unicode minus)
  + String.raw`(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|(?<!\.)\.\d+)` // 4,000.5 or .5
  + String.raw`(?:[eE][+-]?\d+(?![${W}.])|\s*[x×*]\s*10\^[+-]?\d+)?`, // 1e-6, 1x10^-6
  "gu",
);
const POWER_OF_TEN = new RegExp(String.raw`\^([+-]?\d+)(?![${W}.])`, "yu"); // the ^-6 of '10^-6'
const POINT = new RegExp(String.raw`^\s+point\s+\d+(?![${W}.,])`, "iu");
const SCALE = /^\s+(hundred|thousand|million)\b/i;
const WHOLE = new RegExp(String.raw`(?:\d{1,3}(?:,\d{3})+|\d+)(?![${W}.,])`, "yu");
const IN_WORD = /[\p{L}\p{N}_°ºµμ℃]/u;
const ALPHA = /^\p{L}+$/u;

function matchAt(pattern, text, at) {
  pattern.lastIndex = at;
  return pattern.exec(text);
}

const inWord = (ch) => ch !== undefined && IN_WORD.test(ch);

function afterSpaces(text, pos) {
  let at = pos;
  while (text[at] === " ") at += 1;
  return at;
}

function isUnit(spelling) {
  const text = spelling.replace(/[μº℃]/g, (ch) => SPELLING_FIXES[ch]).split(/\s+/).filter(Boolean).join(" ");
  const key = text.toLowerCase();
  if (NOT_UNITS.has(key)) return false;
  if (LAB_SPEECH.has(key)) return true;
  if (text.length === 1) return SINGLE_LETTERS.has(text);
  return UNITS.has(ALPHA.test(text) && text.length >= WORD_LENGTH ? key : text);
}

// The end of a unit starting at `pos` (after spaces unless glued), or -1.
// Up to three words are tried, longest first: 'rpm per second'.
function unitEnd(text, pos, glued) {
  const start = afterSpaces(text, pos);
  if (glued !== (start === pos)) return -1;
  const ends = [];
  let at = start;
  for (let i = 0; i < MAX_UNIT_WORDS; i += 1) {
    const m = matchAt(UNIT_TOKEN, text, at);
    if (!m) break;
    const end = at + m[0].length;
    if (inWord(text[end])) break;
    ends.push(end);
    at = afterSpaces(text, end);
    if (at === end) break;
  }
  for (const end of ends.reverse()) if (isUnit(text.slice(start, end))) return end;
  return -1;
}

const wordsOf = (text) => [...text.matchAll(/[A-Za-z]+/g)].map((m) => ({ text: m[0].toLowerCase(), start: m.index, end: m.index + m[0].length }));

// One spoken number from words[i]: {next, value, whole, signed} or null;
// the value without its sign, `whole`: no decimals. 'two three' is two
// numbers; 'twenty five' and 'fifteen hundred' are one.
function readWords(text, words, i) {
  const word = (k) => (k < words.length ? words[k].text : "");
  // words[k] follows words[k-1] with only a space or '-'
  const joined = (k) => ["", "-"].includes(text.slice(words[k - 1].end, words[k].start).trim());
  let k = i;
  const signed = ["minus", "negative"].includes(word(k)) && k + 1 < words.length && joined(k + 1);
  if (signed) k += 1;
  let total = 0;
  let current = null;
  let last = null;
  let used = false;
  let decimals = "";
  while (k < words.length && (k === i || joined(k))) {
    const w = word(k);
    if (w === "a" && current === null && (word(k + 1) === "hundred" || SCALES.has(word(k + 1)))) {
      current = 1;
      last = "ones";
    } else if (ONES.has(w)) {
      const n = ONES.get(w);
      if (last === "ones" || last === "teen" || (last === "tens" && (n >= DIGIT_WORD || n === 0))) break;
      current = (current || 0) + n;
      last = n >= DIGIT_WORD ? "teen" : "ones";
      used = true;
    } else if (TENS.has(w)) {
      if (last === "ones" || last === "teen" || last === "tens") break;
      current = (current || 0) + TENS.get(w);
      last = "tens";
      used = true;
    } else if (w === "hundred" && current !== null && last !== "hundred") {
      current *= HUNDRED;
      last = "hundred";
      used = true;
    } else if (SCALES.has(w) && current !== null) {
      total += current * SCALES.get(w);
      current = null;
      last = "scale";
      used = true;
    } else if (w === "and" && (last === "hundred" || last === "scale") && (ONES.has(word(k + 1)) || TENS.has(word(k + 1)))) {
      // 'two hundred and five'
    } else if (w === "point" && (used || k === i)) { // 'three point five', 'point five'
      k += 1;
      while (k < words.length && joined(k) && ONES.has(word(k)) && ONES.get(word(k)) < DIGIT_WORD) {
        decimals += ONES.get(word(k));
        k += 1;
      }
      if (!decimals) k -= 1;
      used = used || Boolean(decimals);
      break;
    } else break;
    k += 1;
  }
  if (!used) return null;
  return { next: k, value: total + (current || 0), whole: !decimals, signed };
}

// The end of the part below the scale that follows it: the 23 in '4
// million and 23' or '4 million and twenty three'; -1 without one.
function afterScale(text, pos, factor) {
  const lead = /^\s+(?:and\s+)?/.exec(text.slice(pos));
  if (!lead) return -1;
  const at = pos + lead[0].length;
  let value;
  let end;
  let whole = true;
  const m = matchAt(WHOLE, text, at);
  if (m) {
    value = Number(m[0].replaceAll(",", ""));
    end = at + m[0].length;
  } else {
    const words = wordsOf(text);
    const i = words.findIndex((w) => w.start === at);
    const read = i < 0 ? null : readWords(text, words, i);
    if (!read) return -1;
    ({ value, whole } = read);
    end = words[read.next - 1].end;
  }
  if (!(value > 0 && value < factor) || !whole) return -1;
  if (SCALE.test(text.slice(end))) return -1; // '4 million 500 thousand': not one number
  return end;
}

function digitNumbers(text) {
  const out = [];
  let taken = 0; // end of the last number, which may span later digits
  for (const m of text.matchAll(DIGITS)) {
    if (m.index < taken) continue;
    let start = m.index;
    let end = start + m[0].length;
    if (/\^\s*[+-]?$/.test(text.slice(0, start))) continue; // an exponent: 'x ^ 2'
    const power = m[0] === "10" ? matchAt(POWER_OF_TEN, text, end) : null;
    if (power) end += power[0].length; // '10^-6'
    const sign = /(?:minus|negative)\s+$/i.exec(text.slice(0, start));
    if (sign) start = sign.index; // 'minus 5'
    const point = POINT.exec(text.slice(end));
    if (point) end += point[0].length; // '3 point 5', as speech is transcribed
    const scale = SCALE.exec(text.slice(end));
    if (scale && !point) { // '4 thousand', '4 million and 23'
      const word = scale[1].toLowerCase();
      end += scale[0].length;
      const rest = afterScale(text, end, word === "hundred" ? HUNDRED : SCALES.get(word));
      if (rest >= 0) end = rest;
    }
    let unit = true;
    const glued = unitEnd(text, end, true);
    if (glued >= 0) end = glued;
    else if (inWord(text[end])) continue; // '2nd', '4PACz': part of a word
    else {
      const spaced = unitEnd(text, end, false);
      unit = spaced >= 0;
      if (unit) end = spaced;
    }
    // what it counts, when it is written as plain digits: the 2 of 'solvent 2'
    const count = /^\d+$/.test(text.slice(start, end)) ? Number(m[0]) : null;
    out.push({ start, end, unit, count });
    taken = end;
  }
  return out;
}

function wordNumbers(text) {
  const words = wordsOf(text);
  const out = [];
  let i = 0;
  while (i < words.length) {
    const read = readWords(text, words, i);
    if (!read) {
      i += 1;
      continue;
    }
    const start = words[i].start;
    let end = words[read.next - 1].end;
    const inside = /\d/.test(text[start - 1] || " ") || /\d/.test(text[end] || " ");
    if (!inside) {
      const unit = unitEnd(text, end, false);
      if (unit >= 0) end = unit;
      const count = read.whole && !read.signed ? read.value : null; // 'two' counts as 2 does
      out.push({ start, end, unit: unit >= 0, count });
    }
    i = read.next;
  }
  return out;
}

// Every number with its unit, in order: [{start, end, unit, count}];
// `count`: a plain whole number ('2', 'two'), else null. A digit inside
// a word is not one: the 2 in 'PbI2', '2nd', 'Cs0.05'.
function numbers(text) {
  const digits = digitNumbers(text);
  // 'twenty three' in '4 million and twenty three' is already read
  const words = wordNumbers(text).filter((w) => !digits.some((d) => d.start <= w.start && w.start < d.end));
  return [...digits, ...words].sort((a, b) => a.start - b.start);
}

// a number right after one of these names a step or a sample
const NAMED = /(?<![a-z])(steps?|sections?|samples?|sub-?\s?batch(?:es)?)[:\s]*(?:(?:no\.?|number|nr\.?|#)\s*)?$/i;
// a number right before this counts samples: "all 42 samples"
const COUNTED = /^\s+samples?(?![a-z])/i;
// between the numbers of one list: "samples 1, 3 and 7 to 9"
const LIST_GAP = /^\s*(?:,|-|–|and|or|to|through|thru|till|until|plus|&)\s*(?:and\s+)?$/i;

// The words of each header with the number it holds: 'Solvent 2 volume
// [uL]' gives solvent -> {2}, volume -> {2}.
function headerNumbers(headers) {
  const byWord = new Map();
  for (const header of headers) {
    const name = header.replace(/\[[^\]]*\]/g, " ");
    const found = (name.match(/\d+/g) || []).map(Number);
    for (const word of name.toLowerCase().match(/[a-z]{3,}/g) || []) {
      if (!byWord.has(word)) byWord.set(word, new Set());
      for (const n of found) byWord.get(word).add(n);
    }
  }
  return byWord;
}

// The 2 of 'solvent 2 volume' or 'solvent two volume': a header's own
// number right next to one of its words. Only spaces between them: the
// 2 of 'speed 2; solvent' and the second of 'solvent 2: 2' are values.
function inHeader(text, number, byWord) {
  if (number.count === null) return false;
  const before = /([A-Za-z]+) +$/.exec(text.slice(0, number.start));
  const after = /^ +([A-Za-z]+)/.exec(text.slice(number.end));
  return [before, after].some((m) => m && byWord.get(m[1].toLowerCase())?.has(number.count));
}

// The numbers of a text: [{from, to, kind}] in order. "value": a number
// with its unit ('four thousand rpm', '30 s', '0.25'). "label": a number
// that names or counts something, never a measurement: a step, samples,
// a subbatch ('step 3', 'samples 1 to 4', 'all 42 samples'), the number
// in a column's name ('solvent 2 volume', with the sheet's `headers`). A
// number with a unit is a value.
export function valueMarks(text, headers = []) {
  const byWord = headerNumbers(headers);
  const marks = [];
  let list = null; // the kind of thing the label before names, while its list goes on
  let lastEnd = 0;
  for (const number of numbers(text)) {
    let kind = "value";
    if (!number.unit) {
      const named = NAMED.exec(text.slice(0, number.start));
      const listed = list && LIST_GAP.test(text.slice(lastEnd, number.start));
      if (named) list = /^s(?:tep|ection)/i.test(named[1]) ? null : "samples"; // one step, many samples
      else if (!listed) list = null;
      const counted = COUNTED.test(text.slice(number.end));
      if (named || listed || counted || inHeader(text, number, byWord)) kind = "label";
    } else list = null;
    marks.push({ from: number.start, to: number.end, kind });
    lastEnd = number.end;
  }
  return marks;
}

// The text cut at its marks, for whoever draws it: [{text, kind}] in
// order, kind "" for the words between.
export function valueParts(text, headers = []) {
  const parts = [];
  let at = 0;
  for (const mark of valueMarks(text, headers)) {
    if (mark.from > at) parts.push({ text: text.slice(at, mark.from), kind: "" });
    parts.push({ text: text.slice(mark.from, mark.to), kind: mark.kind });
    at = mark.to;
  }
  if (at < text.length) parts.push({ text: text.slice(at), kind: "" });
  return parts;
}

// A proposal line, "3: Spin Coating · Rotation speed [rpm]: 3000 → 4000,
// all 42 samples": the step's number soft, the values each side of the
// arrow read as in any text. The step and column names stay plain: the
// 1 of "Solvent 1 volume [uL]" is no value. Any other line is read whole.
export function editLineParts(line, headers = []) {
  const step = /^(= )?(\d+)(?=: )/.exec(line);
  const arrow = line.indexOf(" \u2192 ");
  const names = arrow < 0 ? -1 : line.lastIndexOf(": ", arrow);
  if (!step && names < 0) return valueParts(line, headers);
  const parts = [];
  let at = 0;
  if (step) {
    if (step[1]) parts.push({ text: step[1], kind: "" });
    parts.push({ text: step[2], kind: "label" });
    at = step[0].length;
  }
  // without an arrow (a value kept as it is) the line is all names
  const end = names < 0 ? line.length : names + 2;
  parts.push({ text: line.slice(at, end), kind: "" });
  return [...parts, ...valueParts(line.slice(end), headers)];
}
