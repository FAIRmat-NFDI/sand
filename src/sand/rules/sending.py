"""What a sheet must be before it goes to NOMAD. No HTTP and no NOMAD
here: each rule returns why not, or None."""

from sand.sheet_edit import catalog


def not_sendable(built: catalog.Catalog) -> str | None:
    """Why a sheet cannot go to NOMAD whatever is there already, or None."""
    batch = catalog.batch_id(built)
    if not batch or '/' in batch:
        return (
            "the sheet's first Nomad ID names no batch "
            f'({batch!r}); NOMAD names the batch after it'
        )
    lab_ids = nomad_ids(built)
    twice = sorted({i for i in lab_ids if lab_ids.count(i) > 1})
    if twice:
        return (
            f'{some_of(twice)} {is_are(twice)} the Nomad ID of more '
            'than one sample: each sample needs its own'
        )
    return None


def nomad_ids(built: catalog.Catalog) -> list[str]:
    return [s.nomad_id for s in built.samples if s.nomad_id]


def is_are(ids: list[str]) -> str:
    return 'is' if len(ids) == 1 else 'are'


SHOWN_IDS = 3  # Nomad IDs a refusal names; the rest are counted


def some_of(ids: list[str]) -> str:
    """'a, b, c and 40 more'"""
    shown = ', '.join(ids[:SHOWN_IDS])
    if len(ids) <= SHOWN_IDS:
        return shown
    return f'{shown} and {len(ids) - SHOWN_IDS} more'
