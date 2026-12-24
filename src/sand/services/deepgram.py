import logging
from urllib.parse import urlencode

logger = logging.getLogger(__name__)

DEEPGRAM_LIVE_URL = 'wss://api.deepgram.com/v1/listen'

# Always first: what is said to sand, in the forms the transcriber
# hears ("hi sand" came out as "high sand", "hi sun", "I stand"; "go to
# step" as "go to sleep").
WAKE_KEYTERMS = ['hey sand', 'hi sand', 'sand', 'step', 'go to step']
# Deepgram takes at most 500 tokens over all key terms and refuses the
# connection above that; it advises 20 to 50 terms. A chemical name is
# several tokens, so the budget is in words, well under the limit.
MAX_KEYTERM_WORDS = 150
MAX_SHEET_TERMS = 40  # leaves room for the fixed lab list
MAX_TERM_LENGTH = 50


def keyterms_for(fixed: list[str], sheet_terms: list[str]) -> list[str]:
    """What the live transcript is biased towards, in order of worth: the
    wake words, the day's sheet's words (step types, columns, materials),
    then the fixed lab list, within the word budget. No repeats, case
    aside."""
    seen: set[str] = set()
    terms: list[str] = []
    words = 0
    for raw in [*WAKE_KEYTERMS, *sheet_terms[:MAX_SHEET_TERMS], *fixed]:
        term = ' '.join(str(raw).split())
        if not term or len(term) > MAX_TERM_LENGTH or term.lower() in seen:
            continue
        count = len(term.split())
        if words + count > MAX_KEYTERM_WORDS:
            break
        seen.add(term.lower())
        terms.append(term)
        words += count
    return terms


def deepgram_url(model: str, keyterms: list[str], sheet_terms: list[str] = ()) -> str:
    params = [
        ('model', model),
        ('interim_results', 'true'),
        ('smart_format', 'true'),
        # UtteranceEnd after 1 s without words: the end of an utterance
        # when noise keeps speech_final from coming
        ('utterance_end_ms', '1000'),
    ]
    # keyterm prompting exists for Nova-3 only; older models reject it
    if model.startswith('nova-3'):
        params += [('keyterm', t) for t in keyterms_for(keyterms, list(sheet_terms))]
    return f'{DEEPGRAM_LIVE_URL}?{urlencode(params)}'
