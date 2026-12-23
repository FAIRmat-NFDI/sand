"""What was said to sand, marked in a transcript: «hey sand, stop
recording», «hi sand, go to step 5». Marked, not cut: nothing is lost,
the user sees what sand took as a request, and the interpreter is told
to skip it (sheet_edit/resolve.py). Guillemets: a transcriber never
writes them, and chemistry uses every bracket."""

import re

OPEN = '«'  # «
CLOSE = '»'  # »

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


def _wrap(text: str, start: int, end: int) -> str:
    return f'{text[:start]}{OPEN}{text[start:end]}{CLOSE}{text[end:]}'


def _marked(text: str, start: int, end: int) -> bool:
    around = text[max(start - 1, 0) : end + 1]
    return OPEN in around or CLOSE in around


def mark_stop(transcript: str) -> str:
    """The stop command at the end, marked; the text as it is without one
    or when it is marked already."""
    said = _STOP_SAID.search(transcript)
    end = len(transcript.rstrip())
    if said is None or _marked(transcript, said.start(), end):
        return transcript
    return _wrap(transcript, said.start(), end)


def mark_requests(transcript: str, utterances: list[str]) -> str:
    """Each utterance the assistant took a request from, marked from its
    wake word to its end (the whole utterance when it has none: a
    follow-up). The utterances are substrings of the live transcript;
    one not found is left as it is."""
    marked = transcript
    for utterance in utterances:
        said = utterance.strip()
        start = marked.find(said) if said else -1
        if start < 0 or _marked(marked, start, start + len(said)):
            continue
        wake = _WAKE.search(said)
        from_ = start + (wake.start() if wake else 0)
        marked = _wrap(marked, from_, start + len(said))
    return marked


def mark(transcript: str, utterances: list[str] = ()) -> str:
    """The requests, then the stop command."""
    return mark_stop(mark_requests(transcript, list(utterances)))


def unmarked(text: str) -> str:
    """The text without what was said to sand: for whoever needs the note
    alone."""
    return re.sub(f'\\s*{OPEN}[^{CLOSE}]*{CLOSE}', '', text).strip()
