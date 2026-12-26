"""What was said to sand, marked in a transcript: «hey sand, stop
recording», «hi sand, go to step 5». Marked, not cut: nothing is lost,
the user sees what sand took as a request, and the interpreter is told
to skip it (sheet_edit/resolve.py). Guillemets: a transcriber never
writes them, and chemistry uses every bracket."""

import re
from dataclasses import dataclass

OPEN = '«'
CLOSE = '»'

# As a transcription writes it: with capitals and punctuation, and "sand"
# often as a name or a word that sounds like it. Keep in sync with
# STOP_SAID in apis/static/voice/commands.js, which stops the recording
# on it (tests/shared/marks.json).
_GREETINGS = 'hey|hi|hay|hei|hello'
_NAMES = 'sand|sam|send|sent|san|stand|sandy|sands|sandra|zand'
_GAP = '[^a-z]+'
_STOP_SAID = re.compile(
    f'(?<![a-z])(please{_GAP})?({_GREETINGS}){_GAP}({_NAMES}){_GAP}'
    f'(please{_GAP})?stop{_GAP}(the{_GAP})?record(ing)?({_GAP}please)?[^a-z]*$',
    re.IGNORECASE | re.ASCII,
)
_WAKE = re.compile(
    f'(?<![a-z])({_GREETINGS}){_GAP}({_NAMES})(?![a-z])', re.IGNORECASE | re.ASCII
)
# a wake word that ends a piece of text: "... Hi, Sand." before a pause
_WAKE_AT_END = re.compile(
    f'(?<![a-z])({_GREETINGS}){_GAP}({_NAMES})[^a-z]*$', re.IGNORECASE | re.ASCII
)


@dataclass(frozen=True)
class Utterance:
    """A piece of the live transcript the assistant took a request from.
    `pending`: its wake word was said in the piece before (a pause)."""

    text: str
    pending: bool = False
    # The request's words, when they start in this piece after a call
    # that is no wake word ("Hi, son. Go to step 5"): what is said
    # before them is the note's.
    words: str = ''


def _wrap(text: str, start: int, end: int) -> str:
    return f'{text[:start]}{OPEN}{text[start:end]}{CLOSE}{text[end:]}'


def _free(text: str, start: int, end: int) -> bool:
    """No mark in the span, and the span not inside one."""
    before = text[:start]
    inside = before.count(OPEN) > before.count(CLOSE)
    return not inside and OPEN not in text[start:end] and CLOSE not in text[start:end]


def mark_stop(transcript: str) -> str:
    """The stop command at the end, marked; the text as it is without one
    or when it is marked already."""
    said = _STOP_SAID.search(transcript)
    end = len(transcript.rstrip())
    if said is None or not _free(transcript, said.start(), end):
        return transcript
    return _wrap(transcript, said.start(), end)


def _words_start(said: str, utterance: Utterance) -> int:
    """Where the request's words begin in the piece: its end is their
    start. 0 (the whole piece) when they are not found."""
    words = utterance.words.strip()
    if not words:
        return 0
    for at in range(len(said)):
        if said[at - 1 : at].strip() == '' and words.startswith(said[at:]):
            return at
    return 0


def mark_requests(transcript: str, utterances: list[Utterance]) -> str:
    """Each utterance marked from its wake word to its end; a pending one
    whole, with the wake word that ends the text before it. Utterances
    are in the order said and found in that order, so a repeated piece
    marks the one meant. One not found is left as it is."""
    marked = transcript
    cursor = 0
    for utterance in utterances:
        said = utterance.text.strip()
        start = marked.find(said, cursor) if said else -1
        if start < 0:
            continue
        end = start + len(said)
        if utterance.pending:
            wake = _WAKE_AT_END.search(marked, 0, start)
            from_ = wake.start() if wake else start
        else:
            wake = _WAKE.search(said)
            from_ = start + (wake.start() if wake else _words_start(said, utterance))
        if not _free(marked, from_, end):
            cursor = end
            continue
        marked = _wrap(marked, from_, end)
        cursor = end + 2
    return marked


def mark(transcript: str, utterances: list[Utterance] = ()) -> str:
    """The requests, then the stop command."""
    return mark_stop(mark_requests(transcript, list(utterances)))


def unmarked(text: str) -> str:
    """The text without what was said to sand: for whoever needs the note
    alone."""
    return re.sub(f'\\s*{OPEN}[^{CLOSE}]*{CLOSE}', '', text).strip()
