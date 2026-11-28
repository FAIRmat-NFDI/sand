# kit-sand

Keep a perovskite solar cell batch sheet (Excel) up to date by voice or
text. Say or type what changed, e.g. "spin coating speed is now 4000 for
samples 1 to 3".
kit-sand proposes the cell edits and writes them once you confirm.

- **Upload** the batch sheet. The original file is never changed.
- **Record** or **write** updates.
- **Check** each proposed edit, then confirm or reject it. What kit-sand
  cannot place is shown with the reason; it never guesses.
- **Download** the edited sheet, or the original.
- **Voice mode**: start and stop recordings by voice, for hands-free
  work at the glove box.

## How it works

```mermaid
flowchart LR
    you([You]) -- "say or type an update" --> sand[kit-sand<br/>in NOMAD]
    sand -- "what does it change?" --> llm[LLM]
    llm -- proposed edits --> sand
    sand -- "checked edits" --> you
    you -- confirm --> sheet[(edited sheet<br/>+ changelog)]
```

- **Everything is stored in NOMAD.** One sheet is one NOMAD upload: the
  Excel file, your recordings and notes, the edited sheet, and a
  changelog (which cell changed, from which update, who confirmed it).
- **The LLM only proposes.** Code checks every proposed edit against the
  sheet: does the sample exist, the column, is the value the right kind
  (a number where a number belongs). Nothing is written until you
  confirm.
- **Updates count in the order you made them.** With the speed at 3000,
  "speed 4000" then "speed 4500" shows 3000 → 4000, then 4000 → 4500.
- **An update is read once.** It goes to the LLM again only when you
  change its words, or when an earlier edit changed what it points at.

### The sheet

Not any Excel file: the lab's perovskite solar cell batch sheet, in its
fixed layout. Experiment Info first, then the process steps in order
(cleaning, spin coating, evaporation, ...), one sample per row:

| Row | Holds |
|---|---|
| 1 | `Experiment Info` in A1, then each step with its number: `1: Spin Coating` |
| 2 | the column headers; Experiment Info needs `Nomad ID` and `Sample` |
| 3 and on | one sample per row |

A sheet that does not fit (e.g. merged cells below row 1, a column with
values but no header) is refused, with each problem listed.

## Setup

sand is a **NOMAD plugin**, not a standalone app: it runs inside a NOMAD
installation and is opened from NOMAD's *Dashboards*. Below: a local
NOMAD for trying it or developing, then what changes for an Oasis.

### What you need

| | What | Why |
|---|---|---|
| **Tools** | [git](https://git-scm.com), [uv](https://docs.astral.sh/uv/), [Docker](https://docs.docker.com/get-docker/) | NOMAD's development distribution uses them |
| **Plugins** | [`nomad-voice-eln`](https://github.com/FAIRmat-NFDI/nomad-voice-eln) | the entry types for sheets, recordings and notes; transcription. **Private repository**: ask for access |
| | [`nomad-llm-extraction`](https://github.com/FAIRmat-NFDI/nomad-llm-extraction), branch `enforceable-schema` | asks the LLM. Use the branch until [PR #13](https://github.com/FAIRmat-NFDI/nomad-llm-extraction/pull/13) is merged: it sends the provider a schema it can enforce |
| | [`nomad-gui`](https://pypi.org/project/nomad-gui/) (PyPI) | NOMAD's new GUI. sand has no login of its own: you log in there |
| **Keys** | the LLM provider's key, e.g. `GEMINI_API_KEY` | reading the updates (the edit job) |
| | `GROQ_API_KEY` ([Groq](https://groq.com)) | transcribing recordings (Whisper) |
| | optional: `DEEPGRAM_API_KEY` ([Deepgram](https://deepgram.com)) | the live transcript while recording. Without it there is none, but recordings are still transcribed (Groq) after they stop |
| **sand** | branch `kit_lab` | the sheet editor described here |

### 1. A local NOMAD with the plugins

```sh
git clone https://github.com/FAIRmat-NFDI/nomad-distro-dev.git
cd nomad-distro-dev

git submodule add -b kit_lab https://github.com/FAIRmat-NFDI/sand.git packages/sand
git submodule add https://github.com/FAIRmat-NFDI/nomad-voice-eln.git packages/nomad-voice-eln
git submodule add -b enforceable-schema https://github.com/FAIRmat-NFDI/nomad-llm-extraction.git packages/nomad-llm-extraction

uv add packages/sand packages/nomad-voice-eln packages/nomad-llm-extraction nomad-gui
```

`uv add` installs them editable: a code change needs a restart, not a
reinstall. The distribution's own README has the rest of its setup
(e.g. `uv run poe setup`, which writes a first `nomad.yaml`).

### 2. `nomad.yaml`

In the root of `nomad-distro-dev`. `include` is a whitelist: an entry
point that is not listed does not load, silently. Add every other plugin
you use as well.

```yaml
plugins:
  entry_points:
    include:
      # sand: the page and API, and the edit job
      - sand.apis:sand_api
      - sand.actions.edit:edit_action_entry_point
      # the new GUI, where you log in
      - nomad_gui.apis:gui_api
      # sheets, recordings, notes; transcription
      - nomad_voice_eln.schema_packages:schema_package_entry_point
      - nomad_voice_eln.parsers:parser_entry_point
      - nomad_voice_eln.actions.transcribe:transcribe_action_entry_point
      - nomad_voice_eln.actions.record_note:record_note_action_entry_point
      # the LLM call the edit job makes
      - nomad_llm_extraction.actions:llm_extractor_action_entry_point
    options:
      sand.apis:sand_api:
        # LiteLLM's name of the model; its provider's key goes to the worker
        llm_model_name: 'gemini/gemini-2.5-flash'
        # this NOMAD's API, as the server reaches it
        nomad_base_url: 'http://localhost:8000/nomad-oasis/api/v1'
        # optional, the live transcript while recording (Deepgram).
        # The key: DEEPGRAM_API_KEY where `poe start` runs (step 3), or
        # here as deepgram_api_key: '...' (then keep this file out of git).
        # No key = no live transcript; recordings are still transcribed.
        deepgram_model: 'nova-3'
        # default of the page's "save live transcript" toggle
        store_live_transcript: false
```

**Where each key goes.** Only the Deepgram key can be in `nomad.yaml`;
the others are read from the environment only, so a key for them in
`nomad.yaml` is ignored.

| Key | Read by | Where |
|---|---|---|
| the LLM's, e.g. `GEMINI_API_KEY` | the CPU worker (LiteLLM) | environment of `poe cpuworker` only |
| `GROQ_API_KEY` | the CPU worker (nomad-voice-eln) | environment of `poe cpuworker` only |
| Deepgram | the app (sand) | `deepgram_api_key` in `nomad.yaml`, else `DEEPGRAM_API_KEY` in the environment of `poe start` |

> [!WARNING]
> Do not commit real keys. A `nomad.yaml` holding the Deepgram key stays
> out of git.

### 3. Start it

Each in its own terminal, from the root of `nomad-distro-dev`:

```sh
# 1. the databases (Elasticsearch, MongoDB, Temporal)
docker compose up -d

# 2. NOMAD itself: the API, the GUI and sand's page
export DEEPGRAM_API_KEY=...     # optional: the live transcript runs here
uv run poe start

# 3. the action worker: transcription, the edit job and its LLM calls
export GEMINI_API_KEY=...       # the key of llm_model_name's provider
export GROQ_API_KEY=...         # transcription
uv run poe cpuworker
```

All of sand's work runs as NOMAD actions on the CPU task queue, so this
one worker does it all; without it, nothing is read or transcribed.
Plugins load at start: after a change to `nomad.yaml` or to a plugin's
code, restart `poe start` and `poe cpuworker`.

### 4. Open sand

1. Log in to the new GUI: `http://localhost:8000/nomad-oasis/gui/v2/`.
   This sets the login cookie sand uses. Keep that tab open: it renews
   the login. (The classic GUI on port 3000 removes that cookie.)
2. Open sand: in the GUI, *Dashboards* → **SAND**, or directly
   `http://localhost:8000/nomad-oasis/dashboards/sand/` (with the
   trailing slash). It opens in its own tab.
3. Upload a sheet (see [Using it](#using-it)).

### In a NOMAD Oasis

The same, in your Oasis distribution (e.g. one made from
[`nomad-distro-template`](https://github.com/FAIRmat-NFDI/nomad-distro-template)):

- add sand, `nomad-voice-eln`, `nomad-llm-extraction` (with the branch
  above) and `nomad-gui` to the distribution's plugins, as git
  dependencies;
- the same `include` and `options` in its `nomad.yaml`, with
  `nomad_base_url` set to the Oasis' API, e.g.
  `https://your-oasis.example/nomad-oasis/api/v1`;
- the keys in the environment of the **CPU action worker** (LLM, Groq)
  and of the **app** (Deepgram), e.g. in `docker-compose.yaml`; make sure
  the CPU action worker runs.

### When something does not work

| You see | Check |
|---|---|
| no SAND under *Dashboards*, or 404 at `/dashboards/sand/` | `sand.apis:sand_api` in `include`; NOMAD restarted; the trailing slash |
| sand asks you to log in although you are | log in at `/gui/v2/` in the same browser, not the classic GUI |
| an update stays "Reading..." or "Waiting to be read" | the CPU worker runs (`poe cpuworker`), and has the LLM key; the Temporal UI at `http://localhost:8080` shows a failed job and why |
| a recording is never transcribed | `GROQ_API_KEY` on the worker; `nomad_voice_eln...transcribe_action_entry_point` in `include` |
| no live transcript while recording | `DEEPGRAM_API_KEY` where `poe start` runs; it is optional |
| "the sheet ..." when uploading | the sheet's form, see [The sheet](#the-sheet) |

## Using it

1. **Upload the sheet**: drop the `.xlsx` on the header (or **Choose a
   file**), give it a name, upload. A refused sheet lists its problems;
   fix the file and upload again. **Other sheets** opens one uploaded
   earlier; the pencil next to the name renames it.
2. **Record** or **write** updates: one change at a time, with the step,
   the value and the samples ("step 2 spin coating, rotation speed 4000
   for samples 1 to 3"). They appear on the right in the order they were
   made. A transcript can be corrected there.
3. Each update is **read** as soon as it is saved, against the sheet the
   updates above it leave. Under it: the edits it proposes (old → new,
   the samples), and in red what it could not place ("ambiguous",
   "disputed", "not found", "not applied", each with why). Nothing
   unclear is ever written. **Edits only** hides everything else.
4. **Decide**: every proposed edit is ticked. **Untick** a wrong one and
   say why; then **Recompute** reads the updates below it again without
   it. **Confirm all** writes the ticked edits into a copy of the sheet;
   those updates are then locked. **Reset all** takes every decision
   back and the sheet back to the original; the updates' words stay.
   **Read again** appears when a reading failed (e.g. the LLM could not
   be reached).
5. **Download** the edited sheet, or the original. The overview shows
   the sheet's steps, what varies between samples, and the cells the
   edits changed; the changelog in the upload lists every cell written,
   the update it came from and who confirmed it.

**Lab view** shows one step at a time with the recorder, for work at the
glove box.

## Voice mode

Optional. Click **Turn voice mode on** and, when asked, say **"hey
sand"**. **Listening** shows it is on. It stays on until you turn it off
or reload the page.

| Say | Beep |
|---|---|
| **"hey sand, start recording"** | rising: recording |
| **"hey sand, stop recording"** | falling: stopped, then one high tone when saved |

Two low tones: it failed, the screen says why. No beep: say it again.

- Pause briefly before and after a command.
- A headset works much better than a laptop microphone.
- English only.

**Privacy:** while voice mode is on, only your browser listens, to spot
the commands. That sound is not saved or sent anywhere. Only a recording
goes to NOMAD, as with the Record button.

## Development

```sh
uv sync --all-extras
uv run pytest
node --test tests/js/*.test.mjs   # the page's logic
ruff check .
```

The tests use canned LLM answers. Two scripts measure the real model,
after every change to the prompts or the model; they run with the
distribution's Python and read the key from `GEMINI_API_KEY`:

```sh
~/fairmat/nomad-distro-dev/.venv/bin/python evals/sheet_edit/run_testcases.py
~/fairmat/nomad-distro-dev/.venv/bin/python evals/sheet_edit/run_chains.py
```

- `run_testcases.py`: about forty notes (`testcases.json`), each with the
  edits it must give. It prints what went wrong and the scores.
- `run_chains.py`: short stories of notes and clicks (`chains.json`). It
  checks that a reused answer gives the same edits as a fresh one.

`--only ID` runs one case, `--model NAME` another model. Answers are
cached under `evals/sheet_edit/cache/`; delete it for fresh ones.
