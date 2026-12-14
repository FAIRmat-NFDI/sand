// "Your batches in NOMAD" on the upload panel: the batch sheets the lab's
// parser read, published ones too. Loaded each time the panel opens.

import { errorDetail } from "./api.js";
import { batchText } from "./sheet-header-logic.js";

const statusEl = document.getElementById("nomad-batches-status");
const listEl = document.getElementById("batch-list");

let loads = 0; // the latest load wins

export async function loadBatches() {
  const load = ++loads;
  statusEl.textContent = "Looking for your batches...";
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
    text = batches.length ? "" : "None yet: a sheet you send to NOMAD shows up here.";
  }
  statusEl.textContent = text;
  statusEl.hidden = !text;
  listEl.replaceChildren(...batches.map(batchItem));
}

function batchItem(batch) {
  const li = document.createElement("li");
  li.className = "batch-item";
  const link = document.createElement("a");
  link.className = "batch-name";
  link.href = batch.upload_url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.title = "Open its upload in NOMAD";
  link.textContent = batch.name;
  const meta = document.createElement("span");
  meta.className = "batch-meta";
  meta.textContent = batchText(batch);
  li.append(link, meta);
  return li;
}
