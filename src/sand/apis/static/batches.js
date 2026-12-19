// "Your batches in NOMAD" on the start panel: the batch sheets the lab's
// parser read in uploads the user made, published ones too. Loaded each
// time the panel opens; each row then tells its batch apart by its Excel
// (project, layer stack, what varies), read once per page.

import { errorDetail } from "./api.js";
import { layerStack, varyingNames } from "./overview-logic.js";
import { batchAbout, batchText } from "./sheet-header-logic.js";

const statusEl = document.getElementById("nomad-batches-status");
const listEl = document.getElementById("batch-list");

const READING_AT_ONCE = 4; // Excel downloads in parallel
// "upload/entry" -> {about, varies}, null for an Excel sand can't read
const details = new Map();
let loads = 0; // the latest load wins

// `copy(batch, button)`: makes a new draft from the batch
export async function loadBatches(copy) {
  const load = ++loads;
  statusEl.textContent = "Looking for your batches...";
  statusEl.hidden = false;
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
  statusEl.textContent = text;
  statusEl.hidden = !text;
  const rows = batches.map((batch) => batchItem(batch, copy));
  listEl.replaceChildren(...rows.map((row) => row.li));
  await readDetails(rows.filter((row) => row.batch.state !== "failed"), load);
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
      if (!details.has(key(row.batch))) details.set(key(row.batch), await readDetail(row.batch));
      row.show(details.get(key(row.batch)));
    }
  };
  await Promise.all(Array.from({ length: READING_AT_ONCE }, worker));
}

// only a hint: a batch without it is still listed and copied
async function readDetail(batch) {
  try {
    const res = await fetch(`api/batches/${batch.upload_id}/${batch.entry_id}/view`);
    if (!res.ok) return null;
    const view = await res.json();
    return { about: batchAbout(view.info, layerStack(view)), varies: varyingNames(view) };
  } catch {
    return null;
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
  about.hidden = true;
  const meta = document.createElement("span");
  meta.className = "batch-meta";
  meta.textContent = batchText(batch);
  const button = document.createElement("button");
  button.type = "button";
  button.className = "btn btn-outlined btn-small batch-copy";
  button.textContent = "New draft from it";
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
  };
  return { li, batch, show };
}
