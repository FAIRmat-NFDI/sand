"""The rules of confirming and rejecting edits: what is decided, what the
last run did not know, what must be read again. Plain functions on the
job's status and the stored decisions; no HTTP and no NOMAD here."""

from sand.sheet_edit.session import Confirmation


def ready_keys(report: dict) -> set[str]:
    return {edit['key'] for edit in report.get('ready', [])}


def report_by_key(status: dict) -> dict[str, dict]:
    """By key, the report each ready edit is of. A key two inputs share is
    the first one's: the job writes it there, and the later input's key
    changes with the sheet."""
    reports: dict[str, dict] = {}
    for report in status.get('inputs', []):
        if isinstance(report, dict):
            for key in (edit['key'] for edit in report.get('ready', [])):
                reports.setdefault(key, report)
    return reports


def still_matching(decisions: dict, ready: dict[str, set[str]]) -> dict:
    """The decisions that are still one of their input's edits (`ready`:
    the keys by input); an earlier input revised or deleted leaves one
    matching nothing once read again. An input `ready` has not keeps its
    own."""

    def owner(decision) -> str | None:
        if isinstance(decision, Confirmation):
            return decision.input
        return decision.get('input')

    return {
        key: d
        for key, d in decisions.items()
        if owner(d) not in ready or key in ready[owner(d)]
    }


def rejections_still_matching(rejected: dict, status: dict) -> dict:
    """The rejections still of an edit of their input in the last run; an
    input the run did not report keeps its own."""
    ready = {r['entry_id']: ready_keys(r) for r in status.get('inputs', [])}
    return still_matching(rejected, ready)


def with_confirmations(
    status: dict, confirmed: dict | None, rejected: dict | None = None
) -> dict:
    """The reports say what the job knew when it ran; a confirmation made
    since shows at once, as `confirmed_since`, one removed since (its
    input revised or deleted) as `unconfirmed_since`: both wait for the
    next run. `held`: confirmed, not written until the inputs above are
    decided (apply.py). `rejected`: the ready edits rejected, never
    written; `rejected_since`, `unrejected_since` as for confirmations.
    `decide_again`: how many decisions of the input match none of its
    edits, because an update above changed what it shows. A damaged
    confirmations file (None) changes nothing the job reported."""
    for report in status.get('inputs', []):
        if not isinstance(report, dict):
            continue
        written = report.get('confirmed', [])
        keys = [edit['key'] for edit in report.get('ready', [])]
        entry_id = report['entry_id']
        if confirmed is None:
            report.update(
                confirmed_since=[],
                unconfirmed_since=[],
                held=[],
                rejected_since=[],
                unrejected_since=[],
                decide_again=0,
                rejected=_rejected(report, keys, rejected),
            )
            continue
        # two inputs of the same words on the same sheet share a key: a
        # confirmation is its own input's
        mine = {key for key, c in confirmed.items() if c.input == entry_id}
        # held: confirmed, waiting for the inputs above; no job writes it
        # before they are decided, so it is not "since"
        held = [key for key in report.get('held', []) if key in mine]
        since = [key for key in keys if key in mine and key not in written + held]
        report['unconfirmed_since'] = [key for key in written if key not in mine]
        report['confirmed'] = [*(k for k in written if k in mine), *held, *since]
        report['held'] = held
        report['confirmed_since'] = since
        # unlike a confirmation, a rejection holds for every input with
        # its key: nothing is written, so two inputs of the same words
        # keep sharing it, and the second would wait for a decision
        # the server refuses
        # a rejection made or taken back since the run changes the preview
        # the inputs after it were read on: they wait for the next run
        known = report.get('rejected', [])
        # a key the run knew as rejected and confirmed since: the inputs
        # after it were read without the edit
        flipped = [key for key in known if key in since]
        # a key this input confirmed is not its rejection, whoever holds one
        known = [key for key in known if key not in mine]
        now = (
            # a damaged rejections file is unknown, not undone: what the
            # run knew stands
            known
            if rejected is None
            else [key for key in keys if key not in mine and key in rejected]
        )
        report['rejected_since'] = [key for key in now if key not in known]
        report['unrejected_since'] = [
            *(key for key in known if key not in now),
            *flipped,
        ]
        report['rejected'] = now
        # only with something to do: edits to decide, or a part to
        # rephrase; an edit the sheet already holds needs nothing
        decided = mine | set(report['rejected'])
        todo = any(key not in decided for key in keys) or any(
            report.get(field) for field in ('unresolved', 'not_applied', 'refused')
        )
        lost = mine - set(keys)
        if rejected is not None:
            lost |= {
                key
                for key, r in rejected.items()
                if isinstance(r, dict) and r.get('input') == entry_id
            } - set(keys)
        report['decide_again'] = todo * len(lost)
    return status


def _rejected(report: dict, keys: list[str], rejected: dict | None) -> list[str]:
    """The report's rejected keys; the run's own list while the file is
    damaged."""
    if rejected is None:
        return [k for k in report.get('rejected', []) if k in keys]
    return [k for k in keys if k in rejected]


def undecided_keys(report: dict) -> list[str]:
    decided = {*report.get('confirmed', []), *report.get('rejected', [])}
    return [e['key'] for e in report.get('ready', []) if e['key'] not in decided]


def outdated_inputs(status: dict, texts: dict[str, str]) -> set[str]:
    """The inputs (entry ids) whose report is not what the next run will
    read: one whose words changed or that is gone, and every one after it
    or after a decision above the last run did not know that changes the
    sheet they are read on (`_since_last_run`). Of a status with the
    overlay; `texts`: the inputs' words now, by entry id."""
    outdated: set[str] = set()
    stale = False
    for report in status.get('inputs', []):
        if not isinstance(report, dict):
            continue
        entry_id = report.get('entry_id')
        if texts.get(entry_id) != report.get('text'):
            stale = True
        if stale:
            outdated.add(entry_id)
        if _since_last_run(report):
            stale = True
    return outdated


def _since_last_run(report: dict) -> bool:
    """A decision the last run did not know that changes the preview the
    inputs after this one were read on. Not a confirmation: the preview
    already counted the edit."""
    return any(
        report.get(field)
        for field in ('unconfirmed_since', 'rejected_since', 'unrejected_since')
    )


def not_settled(status: dict, texts: dict[str, str]) -> str | None:
    """Why the reports are not what the next run reads, or None: every
    input read in its words, nothing decided or changed since the last
    run. Of a status with the overlay."""
    reports = [r for r in status.get('inputs', []) if isinstance(r, dict)]
    if any(_since_last_run(r) or r.get('confirmed_since') for r in reports):
        return (
            'decisions were made since the last run; the sheet is being written again'
        )
    read = {r.get('entry_id'): r.get('text') for r in reports}
    if read.keys() - texts.keys():
        return (
            'an update was deleted since the last run; the sheet is being written again'
        )
    # a recording being transcribed has no words yet, and no report
    if any(
        text is None or entry_id not in read or read[entry_id] != text
        for entry_id, text in texts.items()
    ):
        return 'an update is not read yet; wait for it'
    return None


def not_final(status: dict, texts: dict[str, str]) -> str | None:
    """Why the stored sheet is not the one to download, or None: settled,
    and every edit decided."""
    why = not_settled(status, texts)
    if why:
        return why
    reports = [r for r in status.get('inputs', []) if isinstance(r, dict)]
    undecided = sum(len(undecided_keys(r)) for r in reports)
    if undecided:
        return f'decide every edit first: {undecided} waiting for a decision'
    return None
