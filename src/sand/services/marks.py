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
    # The request's words (they may span several pieces): the piece is
    # marked where they are in it. '' = the whole piece.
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


def _boundary(text: str, at: int) -> bool:
    return at in (0, len(text)) or not (text[at - 1].isalnum() and text[at].isalnum())


def _span(said: str, words: str) -> tuple[int, int] | None:
    """Where the request's words are in the piece: all of them, their
    start (the piece ends in it), their end (the piece starts with it),
    the whole piece (it is in their middle, or no words are given).
    None: the piece has none of them (dictation heard while the request
    was read, which the reader left out of it)."""
    words = words.strip()
    if not words:
        return 0, len(said)
    at = said.find(words)
    if at >= 0:
        # with the sentence mark that ends them
        end = at + len(words)
        while end < len(said) and said[end] in '.,?!':
            end += 1
        return at, end
    for start in range(1, len(said)):
        if said[start].isspace() or not _boundary(said, start):
            continue
        if words.startswith(said[start:]):
            return start, len(said)
    for end in range(len(said) - 1, 0, -1):
        if said[end - 1].isspace() or not _boundary(said, end):
            continue
        if words.endswith(said[:end]):
            return 0, end
    return (0, len(said)) if said in words else None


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
        span = _span(said, utterance.words)
        if span is None:
            continue
        first, last = span
        end = start + last
        if utterance.pending and first == 0:
            wake = _WAKE_AT_END.search(marked, 0, start)
            from_ = wake.start() if wake else start
        else:
            # the wake word right before the words is marked with them
            wake = _WAKE_AT_END.search(said, 0, first) if first else _WAKE.search(said)
            from_ = start + (wake.start() if wake else first)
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
