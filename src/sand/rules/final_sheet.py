"""Why the final sheet cannot be downloaded or sent yet. The endpoints
refuse with these reasons and the notes list carries them to the page,
so a button is closed for the reason the server would give. No HTTP and
no NOMAD here."""

from sand.rules.decisions import not_final
from sand.rules.job_status import Status, is_of, job_running


def busy(status: Status | None, collection_entry_id: str) -> str | None:
    """Why the upload's sheet is not to be looked at now, or None."""
    if status is not None and not is_of(status, collection_entry_id):
        # the upload's sheet files are another collection's now
        return "another sheet's job wrote this upload's sheet; run the job again"
    if job_running(status):
        return 'the updates are being read; wait for it'
    return None


def not_ready(
    status: Status | None, texts: dict[str, str | None], *, final_stored: bool
) -> str | None:
    """Why there is no final sheet to give, or None: the last completed
    job's, once every edit is decided, or the uploaded one while there is
    nothing to read into it. Of a status that is not `busy`, a completed
    one with the overlay (`with_confirmations`); `texts`: the notes' words
    now, by entry id."""
    if status is not None and status.get('phase') == 'completed':
        return not_final(status, texts)
    if final_stored:
        # a failed job after one that wrote: the stored sheet is the
        # earlier job's, and this status cannot vouch for it
        return 'the last edit job did not complete; run it again'
    # no job yet, or a failed or stale first one
    if texts:
        return 'the updates are not read yet'
    return None
