# kit-sand

Keep a perovskite solar cell batch sheet (Excel) up to date by voice or
text. Say or type what changed, e.g. "spin coating speed is now 4000 for
samples 1 to 3".
kit-sand proposes the cell edits and writes them once you confirm.

- **Record** or **write** updates.
- **Check** each proposed edit, then confirm or reject it.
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

### Drafts and batches

A **batch** is a batch Excel in NOMAD, with the entries NOMAD read from
it. A **draft** is kit-sand's working copy: "New draft from a batch"
copies a batch's Excel, you edit the draft, and send it to NOMAD once,
as a new batch. After that the draft is final; to change the batch
again, start a new draft from it. The batch a draft started from stays
as it is, and one batch can start any number of drafts.

When a draft is made, kit-sand checks whether NOMAD still matches the
batch's Excel (a field edited in NOMAD's form, say). The draft shows the
result under "Started from a batch", e.g. "1 discrepancy between the
Excel and the NOMAD entries (when copied)"; "Show" lists where. If the
check could not run, it says "not checked" and why. **This check is a
snapshot taken when the draft was made**: it is not run again, so edits
made in NOMAD afterwards don't change it. The draft is a copy of the
Excel, not of NOMAD's entries, so those later edits are not in the draft
either.

### Nomad IDs

Each sample's Nomad ID is made from the Excel's Date, Project_Name,
Batch, Subbatch and Sample, e.g. `KIT_Stability_20261221_B1_0_1`.
NOMAD's measurement parsers find a sample by it, so **two samples must
never share a Nomad ID**.

- **"New draft from it" offers today's date**, and you can change the
  Date, Project_Name, Batch and Subbatch before the draft is made. The
  samples get new Nomad IDs that way. A field kit-sand can't change
  safely (for example its samples differ, or the Nomad IDs are typed in)
  keeps the batch's value: it is greyed out, and hovering it says why.
- **Sending checks every Nomad ID first.** If one is in NOMAD already,
  e.g. a draft that kept the batch's own date, or two drafts made from
  the same batch on the same day, nothing is sent: start a new draft
  with another Date, Project_Name, Batch or Subbatch.
- **The check sees what your NOMAD login sees**: published uploads, your
  own, and those shared with you. Another person's unpublished upload is
  not seen, so a clash with it can't be caught.

### The sheet

The sheet is the lab's perovskite solar cell batch sheet, in this
format: [example sheet](examples/example_batch_sheet.xlsx).

## Setup

sand is a **NOMAD plugin**, not a standalone app: it runs inside a NOMAD
installation and is opened from NOMAD's *Dashboards*. Below: a local
NOMAD with sand.

### What you need

| | What | Why |
|---|---|---|
| **Tools** | [git](https://git-scm.com), [uv](https://docs.astral.sh/uv/), [Docker](https://docs.docker.com/get-docker/) | NOMAD's development distribution uses them |
| **Plugins** | [`nomad-voice-eln`](https://github.com/FAIRmat-NFDI/nomad-voice-eln) | the entry types for sheets, recordings and notes; transcription. **Private repository**: ask for access |
| | [`nomad-gui`](https://pypi.org/project/nomad-gui/) (PyPI) | NOMAD's new GUI. sand has no login of its own: you log in there |
| **Keys** | `SAND_ASSISTANT_LLM_KEY` | the model that reads your notes and what you say to sand (any server with the OpenAI chat API; Gemini's works): the edit job and the lab view's assistant |
| | `GROQ_API_KEY` ([Groq](https://groq.com)) | transcribing recordings (Whisper) |
| | optional: `DEEPGRAM_API_KEY` ([Deepgram](https://deepgram.com)) | the live transcript while recording. Without it there is none, but recordings are still transcribed (Groq) after they stop |
| **Voice** | optional: [Kokoro-FastAPI](https://github.com/remsky/Kokoro-FastAPI), a container on the same machine | sand's spoken replies in the lab view. An open model (Kokoro-82M, Apache 2.0) on the CPU, no key. Without it sand answers in the chat only |
| **sand** | branch `kit_lab` | the sheet editor described here |

### 1. A local NOMAD with the plugins

```sh
git clone https://github.com/FAIRmat-NFDI/nomad-distro-dev.git
cd nomad-distro-dev

git submodule add -b kit_lab https://github.com/FAIRmat-NFDI/sand.git packages/sand
git submodule add https://github.com/FAIRmat-NFDI/nomad-voice-eln.git packages/nomad-voice-eln

uv add packages/sand packages/nomad-voice-eln nomad-gui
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
    options:
      sand.apis:sand_api:
        # this NOMAD's API, as the server reaches it
        nomad_base_url: 'http://localhost:8000/nomad-oasis/api/v1'
        # optional, the live transcript while recording (Deepgram).
        # The key: DEEPGRAM_API_KEY where `poe start` runs (step 3), or
        # here as deepgram_api_key: '...' (then keep this file out of git).
        # No key = no live transcript; recordings are still transcribed.
        deepgram_model: 'nova-3'
        # default of the page's "save live transcript" toggle
        store_live_transcript: false
        # sand's model: it reads the notes (the edit job) and what is
        # said to sand in the lab view ("hi sand, go to step 5"), on any
        # server with the OpenAI chat API. The key: SAND_ASSISTANT_LLM_KEY
        # where `poe start` and `poe cpuworker` run, or here as
        # assistant_llm_api_key: '...'. No URL or model = no edit job and
        # sand does not answer.
        assistant_llm_url: 'https://generativelanguage.googleapis.com/v1beta/openai'
        assistant_llm_model: 'gemini-2.5-flash'
        # optional, sand's voice: a server with the OpenAI speech API.
        # No URL = sand answers in the chat only. Kokoro needs no key;
        # another server's goes in SAND_VOICE_KEY or voice_api_key.
        voice_url: 'http://localhost:8880/v1'
        voice_model: 'kokoro'
        voice_name: 'af_heart'
```

**The voice** is a container next to NOMAD, started once:

```sh
docker run -d --name sand-voice -p 127.0.0.1:8880:8880 ghcr.io/remsky/kokoro-fastapi-cpu:v0.11.1
```

The model is inside the image, nothing else to download. A reply of one
line is spoken in about a second on a laptop's CPU. The voice has no
login of its own, so `127.0.0.1:` keeps its port to this machine: only
sand, which asks it for the logged-in user, can reach it.

**The voice on another machine.** Point `voice_url` at it, e.g.
`https://voice.example.org/v1`; sand needs nothing else. Since the
voice has no login, let only the NOMAD server reach its port (a
firewall rule or a VPN), or put a proxy in front of it that asks for a
token and set that token as `voice_api_key` or `SAND_VOICE_KEY`: sand
sends it as `Authorization: Bearer ...`. Any other speech server with
the OpenAI speech API works the same way, with its own key. Other speakers:
`af_bella`, `af_sky`, `am_michael`, `bf_emma`; the voice's own page
lists them all.

**Where each key goes.** The Deepgram key, the model's and the voice's
can be in `nomad.yaml`; the Groq key is read from the environment only.

| Key | Read by | Where |
|---|---|---|
| the model's | the app and the CPU worker (sand) | `assistant_llm_api_key` in `nomad.yaml`, else `SAND_ASSISTANT_LLM_KEY` in the environment of `poe start` and of `poe cpuworker` |
| `GROQ_API_KEY` | the CPU worker (nomad-voice-eln) | environment of `poe cpuworker` only |
| Deepgram | the app (sand) | `deepgram_api_key` in `nomad.yaml`, else `DEEPGRAM_API_KEY` in the environment of `poe start` |
| the voice's (only a server that wants one; Kokoro does not) | the app (sand) | `voice_api_key` in `nomad.yaml`, else `SAND_VOICE_KEY` in the environment of `poe start` |

> [!WARNING]
> Do not commit real keys. A `nomad.yaml` holding the Deepgram key stays
> out of git.

### 3. Start it

Each in its own terminal, from the root of `nomad-distro-dev`:

```sh
# 1. the databases (Elasticsearch, MongoDB, Temporal)
docker compose up -d

# 2. NOMAD itself: the API, the GUI and sand's page
export SAND_ASSISTANT_LLM_KEY=...  # the model: the lab view's assistant asks it from here
export DEEPGRAM_API_KEY=...     # optional: the live transcript runs here
uv run poe start

# 3. the action worker: transcription and the edit job
export SAND_ASSISTANT_LLM_KEY=...  # the model: the edit job asks it from here
export GROQ_API_KEY=...         # transcription
uv run poe cpuworker
```

All of sand's work runs as NOMAD actions on the CPU task queue, so this
one worker does it all; without it, nothing is read or transcribed.
Plugins load at start: after a change to `nomad.yaml` or to a plugin's
code, restart `poe start` and `poe cpuworker`.

### 4. Open sand

1. Log in at `http://localhost:8000/nomad-oasis/gui/v2/` and keep the tab open.
2. Open `http://localhost:8000/nomad-oasis/dashboards/sand/`.

> [!NOTE]
> Does the sand page often ask you to log in to NOMAD? Close every tab
> of the classic NOMAD GUI (v1, e.g. port 3000) and use only the new one
> (`/gui/v2/`). The classic GUI removes the new GUI's login. This may be
> a bug.

## Lab view

**Lab view** (under "Edit") shows one step of the draft, big, beside the
recording: for work at the glove box. Pick the step with Prev and Next
before your hands go in.

**The right side is a chat.** Your words are on the right: the step's
earlier notes with their time, then, while you record, each stretch of
speech as its own bubble as the transcriber closes it, and the words
being spoken in a dashed bubble that turns solid. What you said to sand
is shown in blue between «…», and sand's reply follows on the left. A
recording keeps its bubbles piece by piece; the full view shows its one
text. Going to another step while recording keeps your running words in
view; the earlier notes shown are the step's. Scroll up to read; the
chat follows the newest words again once you are back at the bottom.

**A recording is labelled with the step on the screen when you start
it**, e.g. "2: Spin Coating". While it records, the line under the timer
shows the label.

- **The label is only a reference.** What you say is what counts: "step
  3, rotation speed 4000" changes step 3, even if the label says step 2.
  Without a step in your words ("rotation speed 4000"), the labelled
  step is used.
- **Moving around while recording is fine.** You can go to other steps
  to look something up, or back to the full view: the label stays the
  step you started on. So start on the step you will talk about, or say
  the step you mean.
- **A recording started in the full view has no step label**, unless you
  type the step's name (e.g. "2: Spin Coating") in its Label field. Say
  the step in your words.
- Every proposed change shows its step before you confirm it.

### Asking sand while you record

In the lab view, while a recording runs, you can ask sand to change the
step on the screen or to read something from the draft, without touching
anything. Say **"hi sand"** or **"hey sand"**, then the request in your
own words, then pause. The recording runs on; the request is answered in
the chat on the right, and a beep says it was understood (voice mode on)
or not.

What you say is read by a language model, which only names the request:
which step to show, which column to read. Sand then checks the request
against the sheet and answers from the sheet itself, so a value sand
says is always one the sheet holds. The model sees your words and the
sheet's step and column names, not its values. This needs the
assistant's model set up (`assistant_llm_url`, see the setup below);
without it sand does not answer.

| Say, for example | What happens |
|---|---|
| "hi sand, go to step 5" / "please go back to step three" / "go to the evaporation" | that step is shown |
| "hi sand, next step" / "previous step" / "go back" | the next or previous step is shown; at the last step, "next" answers "This is the last step." and nothing moves, as "previous" does at step 1 ("This is the first step.") |
| "hi sand, go to experiment info" | the Experiment Info page is shown. It is the sheet's header, not a step: "previous" at step 1 does not lead there; its name and the strip do. "step 0" gets "No step 0." |
| "hi sand, what is the rotation speed in step 2" | "Step 2, Spin Coating, rotation speed: 3000 rpm." |
| "hi sand, rotation speed" (no step named) | the same, for the step on the screen |
| "hi sand, which fields are empty in step 4" | the columns not filled yet, and those filled for some samples only |
| "hi sand, what is in step 6" | the step's filled values, and how many are not filled |
| "hi sand, what is sample 4 and sample 5's temperature in step 4" | "sample 4: 100 °C; sample 5: 120 °C" |
| "... of samples 4 to 8", "the first three", "the last two", "the 20 minute ones" | the same, for a range, an end or a group |
| "hi sand, what is the volume of the acetone", "the thickness of the C60" | the column next to the one that holds that value: "solvent 1 volume: 200 uL" |
| "hi sand, which sample has which rotation speed" | the samples by their value: "samples 1–3: 3000 rpm; samples 4–6: 4000 rpm" |
| "hi sand, which samples were annealed at 120", "which have no thickness yet" | "samples 4 and 5 (2)" |
| "hi sand, what is empty for sample 7 in step 2" | the columns that sample has empty |
| "hi sand, how many samples" | "42 samples." |
| "hi sand, which step is this" | the step on the screen |
| "hi sand, go to step 5 and tell me what is empty" | both, in that order |
| "hi sand, repeat" / "say that again" / "what did you say" | the last answer is shown again, and spoken when spoken replies are on; "Nothing to repeat yet." before any |
| "hey sand, stop recording" | stops, with voice mode on (the section below); with it off nobody listens for the command |

- **Sand knows only this draft, and says in a short line why it does
  nothing:** "Sorry, I cannot do that." (something else), "Step 5, Close
  Space Sublimation has no rotation speed." (a column the step does not
  have), "Sorry, I did not understand."
- **Sand does not change the sheet, and does not answer when told to**
  ("hi sand, set the rotation speed to 4000"): the words stay in your
  note like anything else you dictate.
- **Going to another step to look does not change your note.** Its label
  stays the step you started on; what you say decides what is updated.
- **A pause right after "hi sand" is fine:** the next thing you say is
  the request, for 15 seconds; after that, say "hi sand" again. **A pause in the middle is fine too:** sand waits a few
  seconds for the rest of a sentence, and a moment after a question in
  case it goes on ("what is the material name" … "in step 9"). A command
  is done as soon as it is understood.
- **A misheard word is often still understood:** "step six of meeting"
  on a sheet whose step 6 is Annealing, "spin coding", "solvent wine".
- "Hi sand" is often transcribed as "hi Sam", "hi son" or the like.
  Sand still acts when what follows is a request to it; if it is not
  ("hey Sam, pass me the pipette"), sand stays quiet. When the call is
  lost altogether, say it again. To be heard better, sand tells the live
  transcriber to listen for "hi sand", "hey sand", "step", and the open
  sheet's own words: its step types, column names and materials.
- **Sand can read its answers aloud** when the lab has set up its voice
  (the setup below) and "Spoken replies" is on in the Record card's
  footer. Only answers to questions are spoken; a step change beeps
  and the proposals stay in the chat. Sand speaks when you are quiet:
  if you are still talking when the answer is ready, it waits for the
  end of your sentence, at most a second, then leaves the answer to
  the chat. Speaking while sand speaks stops it; the chat has the rest.
  Sand's own voice is kept out of your note's live text, and the
  browser's echo cancellation keeps most of it out of the recording;
  a headset keeps all of it out.
- **Said again without "hi sand":** for 15 seconds after sand replied,
  a request can be repeated or followed up without the wake word. What
  you dictate in that time is read by the model too, and left alone.
- **What you said to sand is marked in the note,** not removed:
  `«Hi Sand, go to step 5.»`, `«Hey Sand, stop recording.»`. You see in
  the note what sand took as a request, and the model is told to skip
  it when it proposes updates. The words as heard stay as the version
  below. This needs the live transcript saved (the toggle in the
  footer); in the transcript NOMAD makes afterwards only the stop
  command is marked.
- English only; a headset helps, as for voice mode.

## If something goes wrong while you record

A recording is safe on your device from the moment you start it. If
the page is closed or reloaded by mistake, the browser crashes, or the
battery runs out while you record, nothing is lost but the last few
seconds (five at most). Open sand again and log in: the recording is
waiting in the Record card, with the time it was made, its draft and
step, and how far it got:

> Not uploaded: recording of 14:20 ("3: Spin Coating") for Batch 7. It
> was cut short after 12 min 40 s: the page ended while recording. …
> Retry · Save as file · Discard

**Retry** sends it to NOMAD into the draft it was made for, even if
another draft is selected now; it is transcribed as any recording.
**Save as file** downloads the audio. **Discard** removes it. A
recording whose upload failed (the network, a login that ended) waits
there the same way. Nothing is removed by itself: a recording stays
until you send or discard it.

What you need: the same browser on the same device, and your own
NOMAD login. The waiting recordings are yours; another user who logs in
on that device does not see them.

**Local copies.** Every recording also stays on your device after it
was sent, for 3 days, under "Local copies" in the Record card: if
NOMAD is down or a note did not arrive, Save as file gets you the
audio. After 3 days the copy is removed by itself; Delete removes it
sooner. The recording in NOMAD is not touched by either.

## What kit-sand records

To find out how well kit-sand works in the lab, every draft keeps a log
in its NOMAD upload (`sheet_edit/event-*.json`): each time the model
read an update, each finished run (the changes it proposed, with their
warnings), and each decision (reject with its reason, tick again,
Confirm all, Reset all), with your NOMAD user name or id and the time.
A recording made in the lab view also brings what the assistant heard
in it (each utterance of the live transcript) and what it did with each
request (the words, how it understood them, its reply), so a request
that went wrong can be traced. Entries are only added, never changed. They hold your words, so they
stay in the draft's upload: sending a batch to NOMAD sends the Excel
only.

**Measuring the assistant.** `evals/assistant/read_cases.py` asks a real
model to read every case of `evals/assistant/cases.json` (words as a
transcriber writes them, with what sand must make of each: a request,
two, or none for dictation and talk to a colleague), through the same
function and prompt the lab view uses, and prints how many it got right,
the time per call and every miss. Run it for a new model before the lab
uses it:

```sh
SAND_ASSISTANT_LLM_KEY=... PYTHONPATH=src python evals/assistant/read_cases.py \
    --url https://generativelanguage.googleapis.com/v1beta/openai --model gemini-2.5-flash
```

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
