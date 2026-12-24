from urllib.parse import urlencode

DEEPGRAM_LIVE_URL = 'wss://api.deepgram.com/v1/listen'

# Always first: what is said to sand, in the forms the transcriber
# hears ("hi sand" came out as "high sand", "hi sun", "I stand"; "go to
# step" as "go to sleep").
WAKE_KEYTERMS = ['hey sand', 'hi sand', 'sand', 'step', 'go to step']
MAX_KEYTERMS = 100  # Deepgram's limit per request
MAX_TERM_LENGTH = 50


def keyterms_for(fixed: list[str], sheet_terms: list[str]) -> list[str]:
    """What the live transcript is biased towards, in order of worth: the
    wake words, the day's sheet's words (step types, columns, materials),
    then the fixed lab list, up to the limit. No repeats, case aside."""
    seen: set[str] = set()
    terms = []
    for raw in [*WAKE_KEYTERMS, *sheet_terms, *fixed]:
        term = ' '.join(str(raw).split())
        if not term or len(term) > MAX_TERM_LENGTH or term.lower() in seen:
            continue
        seen.add(term.lower())
        terms.append(term)
        if len(terms) == MAX_KEYTERMS:
            break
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
