"""What sand's actions share: the services, the model, how errors are read."""


def error_message(exc: BaseException) -> str:
    """The innermost cause's message (Temporal wraps errors per layer)."""
    cause: BaseException = exc
    while getattr(cause, 'cause', None) is not None:
        cause = cause.cause
    return getattr(cause, 'message', None) or str(cause)


TOKEN_EXPIRES_S = 15 * 60


def collections_service():
    from nomad.config import config

    from sand.services.input_collections import InputCollectionsService

    entry_point = config.get_plugin_entry_point('sand.apis:sand_api')
    return InputCollectionsService(base_url=entry_point.nomad_base_url)


def inputs_service():
    from sand.services.inputs import InputsService

    return InputsService(collections_service())


def user_token(user_id: str) -> str:
    from nomad.auth.tokens import generate_simple_token

    return generate_simple_token(user_id, TOKEN_EXPIRES_S)


def assistant_reader():
    """The model that reads notes and requests (services.assistant_reader),
    from sand's settings: the one model setting of sand."""
    from nomad.config import config

    from sand.services.assistant_reader import configured

    return configured(config.get_plugin_entry_point('sand.apis:sand_api'))
