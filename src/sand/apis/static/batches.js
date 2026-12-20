// "New draft from a batch" on the start panel: the batch sheets the lab's
// parser read in uploads the user made, published ones too. Loaded each
// time the panel opens; each row then tells its batch apart by its Excel
// (project, layer stack, what varies), read once per page. The search
// filters the rows by all their text, the Excel's too once read.

import { errorDetail } from "./api.js";
import { layerStack, varyingNames } from "./overview-logic.js";
import { batchAbout, batchMatches, batchText } from "./sheet-header-logic.js";

const statusEl = document.getElementById("nomad-batches-status");
const listEl = document.getElementById("batch-list");
const searchEl = document.getElementById("batch-search");

const READING_AT_ONCE = 4; // Excel downloads in parallel
// "upload/entry" -> the promise of {about, varies}, null for an Excel
// sand can't read; a failed read is not kept: the next load tries again
const details = new Map();
let loads = 0; // the latest load wins
let ids = 0; // for the rows' element ids
let shownRows = []; // the latest load's
let listedText = ""; // the load's own status: none found, or why not

// the panel closed: no more Excels read for it
export function stopBatches() {
  loads += 1;
}

// `copy(batch, button)`: makes a new draft from the batch
export async function loadBatches(copy) {
  const load = ++loads;
  listedText = "Looking for your batches...";
  statusEl.textContent = listedText;
  statusEl.hidden = false;
  // shown while loading: "New draft" puts the focus in it
  searchEl.value = "";
  searchEl.hidden = false;
  shownRows = [];
  listEl.replaceChildren();
  let text;
  let batches = [];
  try {
    const res = await fetch("api/batches");
    if (res.ok) batches = (await res.json()).batches;
    else text = "Could not list your batches: " + await errorDetail(res);
  } catch (err) {
    text = "Could not list your batches: " + err.message;
  }
  if (load !== loads) return;
  if (text === undefined) {
    text = batches.length ? "" : "None in uploads you made yet: a draft you send to NOMAD shows up here.";
  }
  listedText = text;
  const rows = batches.map((batch) => batchItem(batch, copy));
  shownRows = rows;
  listEl.replaceChildren(...rows.map((row) => row.li));
  if (!rows.length && document.activeElement === searchEl) {
    document.getElementById("close-start-btn").focus();
  }
  searchEl.hidden = rows.length === 0;
  // words typed while the list loaded
  filterRows();
  await readDetails(rows.filter((row) => row.batch.state !== "failed"), load);
}

// the rows with every word searched for; the others hidden
function filterRows() {
  const query = searchEl.value.trim();
  let shown = 0;
  for (const row of shownRows) {
    row.li.hidden = !batchMatches(row.text(), query);
    if (!row.li.hidden) shown += 1;
  }
  const text = shownRows.length && !shown ? "No batch matches \u201c" + query + "\u201d." : listedText;
  statusEl.textContent = text;
  statusEl.hidden = !text;
}

export function initBatches() {
  searchEl.addEventListener("input", filterRows);
}

function key(batch) {
  return batch.upload_id + "/" + batch.entry_id;
}

// the rows' Excels, a few at a time; a later load stops this one
async function readDetails(rows, load) {
  const queue = [...rows];
  const worker = async () => {
    while (queue.length && load === loads) {
      const row = queue.shift();
      const k = key(row.batch);
      if (!details.has(k)) details.set(k, readDetail(row.batch));
      const detail = await details.get(k);
      if (detail === undefined) details.delete(k);
      if (load === loads) row.show(detail);
    }
  };
  await Promise.all(Array.from({ length: READING_AT_ONCE }, worker));
}

// only a hint: a batch without it is still listed and copied. null: sand
// can't read the Excel; undefined: the read failed, it may work later
async function readDetail(batch) {
  try {
    const res = await fetch(`api/batches/${batch.upload_id}/${batch.entry_id}/view`);
    if (res.status === 422) return null;
    if (!res.ok) return undefined;
    const view = await res.json();
    return { about: batchAbout(view.info, layerStack(view)), varies: varyingNames(view) };
  } catch {
    return undefined;
  }
}

function batchItem(batch, copy) {
  const li = document.createElement("li");
  li.className = "batch-item";
  const link = document.createElement("a");
  link.className = "batch-name";
  link.href = batch.upload_url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.textContent = batch.name;
  const tab = document.createElement("span");
  tab.className = "visually-hidden";
  tab.textContent = " (opens its upload in NOMAD, in a new tab)";
  link.append(tab);
  const about = document.createElement("span");
  about.className = "batch-about";
  about.id = "batch-about-" + ++ids;
  about.hidden = true;
  const meta = document.createElement("span");
  meta.className = "batch-meta";
  meta.id = "batch-meta-" + ids;
  meta.textContent = batchText(batch);
  const button = document.createElement("button");
  button.type = "button";
  button.className = "btn btn-outlined btn-small batch-copy";
  button.textContent = "New draft from it";
  // read with what tells the batch apart, which comes after it
  button.setAttribute("aria-label", "New draft from " + batch.name);
  button.setAttribute("aria-describedby", about.id + " " + meta.id);
  button.title = "A draft with a copy of this batch's Excel; the batch in NOMAD stays as it is";
  // a sheet NOMAD could not read may not be a batch sheet at all
  button.disabled = batch.state === "failed";
  button.addEventListener("click", () => copy(batch, button));
  li.append(link, button, about, meta);
  const show = (detail) => {
    if (!detail) return;
    about.textContent = detail.about;
    about.hidden = !detail.about;
    meta.textContent = batchText(batch, detail.varies);
    // the Excel's words can be searched for now
    if (searchEl.value.trim()) filterRows();
  };
  // what is shown: not the screen reader's words nor the button's, which
  // every row has
  const text = () => [batch.name, about.textContent, meta.textContent].join(" ");
  return { li, batch, show, text };
}
