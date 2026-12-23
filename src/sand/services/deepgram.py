from urllib.parse import urlencode

DEEPGRAM_LIVE_URL = 'wss://api.deepgram.com/v1/listen'

# Voice mode's call: helps the stop command be heard in the transcript.
VOICE_KEYTERMS = ['hey sand']


def deepgram_url(model: str, keyterms: list[str]) -> str:
    params = [
        ('model', model),
        ('interim_results', 'true'),
        ('smart_format', 'true'),
        # UtteranceEnd after 1 s without words: the end of an utterance
        # when noise keeps speech_final from coming
        ('utterance_end_ms', '1000'),
    ]
    # keyterm prompting exists for Nova-3 only; older models reject it.
    # No keyterms configured: none at all, also not voice mode's.
    if keyterms and model.startswith('nova-3'):
        params += [('keyterm', term) for term in [*keyterms, *VOICE_KEYTERMS]]
    return f'{DEEPGRAM_LIVE_URL}?{urlencode(params)}'
