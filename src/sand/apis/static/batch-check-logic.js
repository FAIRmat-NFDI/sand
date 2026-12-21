// What the check of NOMAD against a batch's Excel found, as text: shown
// before a copy, and with the copy's "Copied from" line.

const SHOWN = 60; // characters of a value; a whole section is long

export function valueText(value) {
  if (value === null || value === undefined) return "not set";
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  const text = JSON.stringify(value);
  return text.length > SHOWN ? text.slice(0, SHOWN - 1) + "…" : text;
}

// "Step 1 cleaning", "cleaning 1 · time [minute]": the field is a path.
// A check kept with an older draft has "Step 1, cleaning" and "cleaning 1,
// time [minute]"; the path it also kept gives the field anew.
function entryLabel(d) {
  return d.entry.replace(/^Step (\d+), /, "Step $1 ");
}

function fieldLabel(d) {
  if (!d.path) return d.field || "";
  const unit = / \[[^\]]*\]$/.exec(d.field || "")?.[0] || "";
  const parts = d.path.split(".").map((part) => {
    const item = /^(.*)\[(\d+)\]$/.exec(part);
    return item ? item[1].replaceAll("_", " ") + " " + (Number(item[2]) + 1) : part.replaceAll("_", " ");
  });
  return parts.join(" · ") + unit;
}

export function differenceLine(d) {
  const field = fieldLabel(d);
  const where = field ? entryLabel(d) + ": " + field : entryLabel(d);
  switch (d.kind) {
    case "differs":
      return where + " — Excel " + valueText(d.excel) + ", NOMAD " + valueText(d.nomad);
    case "only_in_nomad":
      return where + " — only in NOMAD, " + valueText(d.nomad);
    case "entry_only_in_nomad":
      return where + " — in NOMAD, not made from this Excel";
    case "entry_missing":
      return where + " — made from this Excel, not in NOMAD";
    case "entry_unreadable":
      return where + " — its file in NOMAD can't be read";
    default:
      return where + " — differs";
  }
}

// A difference as a table row: where (the entry, then the field), and
// what the Excel and NOMAD hold. `full`: the values uncut, for a tooltip.
export function differenceRow(d) {
  const row = { entry: entryLabel(d), field: fieldLabel(d), excel: "", nomad: "", full: "" };
  switch (d.kind) {
    case "differs":
      row.excel = valueText(d.excel);
      row.nomad = valueText(d.nomad);
      row.full = "Excel: " + fullText(d.excel) + "\nNOMAD: " + fullText(d.nomad);
      break;
    case "only_in_nomad":
      row.excel = "not set";
      row.nomad = valueText(d.nomad);
      row.full = "NOMAD: " + fullText(d.nomad);
      break;
    case "entry_only_in_nomad":
      row.excel = "no such entry";
      row.nomad = "has the entry";
      break;
    case "entry_missing":
      row.excel = "makes the entry";
      row.nomad = "no such entry";
      break;
    case "entry_unreadable":
      row.nomad = "its file can't be read";
      break;
    default:
      row.nomad = "differs";
  }
  return row;
}

function fullText(value) {
  if (value === null || value === undefined) return "not set";
  return typeof value === "string" ? value : JSON.stringify(value);
}

function places(n) {
  return n === 1 ? "1 place" : n + " places";
}

// `check` null: still checking
export function checkHeading(check) {
  if (!check) return "Checking NOMAD against this Excel...";
  if (!check.checked) return "Not checked: " + check.reason + ". The draft uses the Excel's values.";
  const n = check.differences.length;
  if (!n) return "NOMAD matches this Excel.";
  return "NOMAD differs from this Excel in " + places(n) + ". The draft uses the Excel's values.";
}

// What is kept with the copy: the check on screen, or that there was none
// yet. `failed`: the check could not be asked, and why.
export function checkToKeep(shown) {
  return shown || { checked: false, reason: "copied before the check finished", differences: [] };
}

export function failedCheck(reason, status) {
  return { checked: false, reason: reason || "NOMAD answered " + status, differences: [] };
}

export function originCheckText(check) {
  if (!check) return "";
  if (!check.checked) return "Not checked against NOMAD: " + check.reason;
  // a snapshot: the check is not run again
  const n = check.differences.length;
  if (!n) return "The Excel and the NOMAD entries matched (when copied)";
  return (n === 1 ? "1 discrepancy" : n + " discrepancies") + " between the Excel and the NOMAD entries (when copied)";
}
