"""The spoken stop command ("hey sand, stop recording") at the end of a
transcript: a command to sand, not a part of the note."""

import re

# As a transcription writes it: with capitals and punctuation, and "sand"
# often as a name or a word that sounds like it. Keep in sync with
# STOP_SAID in apis/static/voice/commands.js, which stops the recording
# on it (tests/shared/stop_command.json).
_GREETINGS = 'hey|hi|hay|hei|hello'
_NAMES = 'sand|sam|send|sent|san|stand|sandy|sands|sandra|zand'
_GAP = '[^a-z]+'
_STOP_SAID = re.compile(
    f'(?<![a-z])(please{_GAP})?({_GREETINGS}){_GAP}({_NAMES}){_GAP}'
    f'(please{_GAP})?stop{_GAP}(the{_GAP})?record(ing)?({_GAP}please)?[^a-z]*$',
    re.IGNORECASE | re.ASCII,
)
# a dash or the like that led to the command
_LEAD = re.compile(r'(^|\s+)[-–—.,:;…]+$')


def without_stop(transcript: str) -> str:
    said = _STOP_SAID.search(transcript)
    if said is None:
        return transcript
    return _LEAD.sub('', transcript[: said.start()].rstrip())
