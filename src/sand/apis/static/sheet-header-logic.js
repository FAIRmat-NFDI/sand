// The sheet header's texts, from the sheet view and the sheet list. Pure
// functions: tested with node.

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// "Source" -> "source", but "UV-Ozone", "PbI2" and "RH" as they are
export function lower(word) {
  return /^[A-Z][a-z]+$/.test(word) ? word.toLowerCase() : word;
}

// a header's words as a key: "Substrate conductive layer" -> "substrate_conductive_layer"
export function fieldKey(name) {
  return String(name || "").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
}

// "20260914" (the sheet's yyyymmdd) or an ISO date -> "14 Sep 2026";
// anything else as it is
export function formatDay(value) {
  const text = String(value ?? "").trim();
  let m = /^(\d{4})(\d{2})(\d{2})$/.exec(text) || /^(\d{4})-(\d{2})-(\d{2})/.exec(text);
  if (!m) return text;
  const month = MONTHS[Number(m[2]) - 1];
  const day = Number(m[3]);
  if (!month || day < 1 || day > 31) return text;
  return day + " " + month + " " + m[1];
}

function withUnit(field) {
  return field.unit ? field.value + " " + field.unit : field.value;
}

// The header's line: what tells a batch from the others, the project
// name, the day and how many samples. The substrate bookkeeping (glass,
// size, pixels, areas, junctions, batch) is the same for months, so it is
// a line of the overview, not of the header.
export function metaLines(info) {
  // a blank cell is no value; two columns with the same words both show
  const all = (info.fields || []).filter((f) => f.value !== "");
  const used = new Set();
  const take = (key) => {
    const f = all.find((g) => !used.has(g) && fieldKey(g.name || g.header) === key);
    if (f) used.add(f);
    return f;
  };
  const main = [];
  const project = take("project_name");
  if (project) main.push(project.value);
  const date = take("date");
  if (date) main.push(formatDay(date.value));
  if (info.samples != null) {
    let samples = info.samples + (info.samples === 1 ? " sample" : " samples");
    const subbatches = info.subbatches || [];
    if (subbatches.length > 1) samples += " in " + subbatches.length + " subbatches";
    main.push(samples);
  }
  const substrate = [];
  const material = take("substrate_material");
  const layer = take("substrate_conductive_layer");
  if (material || layer) substrate.push([material, layer].filter(Boolean).map(withUnit).join(" / "));
  const dimension = take("sample_dimension");
  if (dimension) substrate.push(withUnit(dimension));
  const pixels = take("number_of_pixels");
  if (pixels) substrate.push(pixels.value + (pixels.value === "1" ? " pixel" : " pixels"));
  // the other fields as "name value", mid-line: "batch 1 · sample area 6.25 cm^2"
  const named = (f) => String(f.name || f.header).replace(/^\S+/, lower) + " " + withUnit(f);
  substrate.push(...all.filter((f) => !used.has(f)).map(named));
  return { main, substrate };
}

// "2 Nov", with the year when it is not this one; "" without a time
export function dayText(created, now = new Date()) {
  if (!created) return "";
  const when = new Date(created);
  if (Number.isNaN(when.getTime())) return "";
  let text = when.getDate() + " " + MONTHS[when.getMonth()];
  if (when.getFullYear() !== now.getFullYear()) text += " " + when.getFullYear();
  return text;
}

// a draft, after its name: "made 2 Nov"
export function madeText(created, now = new Date()) {
  const day = dayText(created, now);
  return day ? "made " + day : "";
}

// What the rename field's text means against the sheet's current name:
// nothing to do, a blank to refuse, or the name to send (one line,
// single-spaced, as the server keeps it).
export function renameChoice(current, typed) {
  const name = String(typed ?? "").split(/\s+/).filter(Boolean).join(" ");
  if (!name) return { action: "refuse", name: "" };
  if (name === String(current ?? "")) return { action: "keep", name };
  return { action: "rename", name };
}

// the list with one sheet replaced by its renamed self, in place; a
// field the response leaves empty keeps the value the list had
export function withRenamed(list, renamed) {
  const given = Object.fromEntries(Object.entries(renamed).filter(([, v]) => v != null));
  return list.map((e) => (e.entry_id === renamed.entry_id ? { ...e, ...given } : e));
}

const SHOWN_VARIES = 3; // the rest are counted

// a batch in NOMAD, under its name: "42 samples · varies: substrate T,
// deposition time · published". `varies`: from its Excel, once read.
export function batchText(batch, varies = []) {
  const project = projectOf(batch);
  const parts = project ? ["NOMAD project: " + project] : [];
  if (batch.state === "failed") return [...parts, "NOMAD could not read this Excel"].join(" · ");
  if (batch.state === "reading") parts.push("being read by NOMAD");
  else if (batch.samples !== null) {
    parts.push(batch.samples === 1 ? "1 sample" : batch.samples + " samples");
  }
  if (varies.length) {
    const more = varies.length - SHOWN_VARIES;
    parts.push("varies: " + varies.slice(0, SHOWN_VARIES).join(", ") + (more > 0 ? ", +" + more + " more" : ""));
  }
  parts.push(batch.published ? "published" : "not published");
  return parts.join(" · ");
}

// Whether a batch row's text has every word searched for, in any order
// and case: "b2 pbi2" finds "KIT_S_…_B2_0 · … / PbI2 / …"
export function batchMatches(text, query) {
  const haystack = text.toLowerCase();
  return query.toLowerCase().split(/\s+/).filter(Boolean).every((word) => haystack.includes(word));
}

// The batch's upload name, the project in NOMAD's GUI; "" when it only
// repeats the batch's own name: NOMAD names an upload of one file after
// the file ("X.xlsx", "X.XLSX", "X.zip")
export function projectOf(batch) {
  const project = (batch.project || "").trim();
  const bare = project.replace(/\.[a-z0-9]+$/i, "").toLowerCase();
  return bare === String(batch.name ?? "").toLowerCase() ? "" : project;
}

export function originText(origin) {
  const project = projectOf(origin);
  return "Started from batch " + origin.name + (project ? " (NOMAD project " + project + ")" : "");
}

// What tells a batch from the others, from its Excel: "Stability series
// · 275nmPbI2 · ITO / MeO-2PACz / PbI2 / C60 / Ag" (the project, the
// sheet's batch column, the layer stack). `stack`: `layerStack`'s.
export function batchAbout(info, stack) {
  const fields = (info?.fields || []).filter((f) => f.value !== "");
  const value = (key) => fields.find((f) => fieldKey(f.name || f.header) === key)?.value;
  return [value("project_name"), value("batch"), stack].filter(Boolean).join(" · ");
}
