from nomad.config.models.plugins import DashboardEntryPoint


class SandDashboardEntryPoint(DashboardEntryPoint):
    nomad_base_url: str = 'https://nomad-lab.eu/prod/v1/api/v1'

    # The lab view's assistant: the model that reads what was said to it,
    # on any server with the OpenAI chat API (the base URL as an OpenAI
    # client takes it, e.g. https://.../v1). Empty URL or model = the
    # assistant is off. The key falls back to the SAND_ASSISTANT_LLM_KEY
    # environment variable. Asked from the web app, not the action worker.
    assistant_llm_url: str = ''
    assistant_llm_model: str = ''
    assistant_llm_api_key: str = ''

    # Sand's voice: the lab view speaks its answers, made by a speech
    # model on any server with the OpenAI speech API (the base URL as an
    # OpenAI client takes it, e.g. http://localhost:8880/v1 for
    # Kokoro-FastAPI). Empty URL = no spoken replies. The key falls back
    # to the SAND_VOICE_KEY environment variable; Kokoro needs none.
    voice_url: str = ''
    voice_model: str = 'kokoro'
    voice_name: str = 'af_heart'
    voice_api_key: str = ''

    # Live transcription while recording (empty key = feature off).
    # Falls back to the DEEPGRAM_API_KEY environment variable.
    deepgram_api_key: str = ''
    deepgram_model: str = 'nova-3'
    # Lab terms the live transcript is biased towards (Nova-3 only), after
    # the wake words and the open sheet's own words, which are always sent.
    # None = sand's own list (sand.keyterms); [] = none besides those.
    deepgram_keyterms: list[str] | None = None
    # Default state of the GUI's "save live transcript" toggle: on = the
    # live text is stored and whisper is skipped; off = the live text is
    # display-only and whisper (Groq) transcribes the uploaded audio -
    # streaming quality is below batch (issue #47). The user decides per
    # recording; this only sets the default.
    store_live_transcript: bool = False

    def load(self):
        from sand.apis.sand_api import app

        return app


# The object keeps its name so the entry point id stays 'sand.apis:sand_api'
# and existing nomad.yaml configs keep working.
sand_api = SandDashboardEntryPoint(
    id_url_safe='sand',
    name='SAND',
    description='Structured Audio NOMAD Data - voice/text AI assistant for editing lab sheets.',
    # Not 'embedded': the GUI's iframe blocks downloads (the sheet).
    launch_modes=['tab'],
)
