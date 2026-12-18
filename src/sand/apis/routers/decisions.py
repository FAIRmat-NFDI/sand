"""The decisions on the job's edits: a round, Confirm all, Reset all. The
rules are in `sand.rules.decisions`."""

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request

from sand import feedback
from sand.apis.deps import get_bearer_token
from sand.apis.shared.http import (
    http_error,
    inputs_service,
    user_name,
    voice_service,
    who_am_i,
)
from sand.apis.shared.job_guard import not_while_running, upload_lock
from sand.apis.shared.sheet_files import (
    LOCKED,
    stored_checkpoint,
    stored_confirmations,
    stored_rejections,
    stored_status,
    write_checked,
)
from sand.models.input_collections import (
    ConfirmEditsRequest,
    ConfirmEditsResponse,
    RoundRequest,
    RoundResponse,
)
from sand.rules.decisions import (
    not_settled,
    outdated_inputs,
    ready_keys,
    rejections_still_matching,
    report_by_key,
    still_matching,
    undecided_keys,
)
from sand.rules.job_status import ShownReport, Status, reports
from sand.services.inputs import InputsService
from sand.services.nomad_api import NomadAPIError
from sand.services.voice_eln import VoiceElnService
from sand.sheet_edit.session import (
    CHECKPOINT_FILE,
    CONFIRMATIONS_FILE,
    REJECTIONS_FILE,
    STATUS_FILE,
    Confirmation,
    confirmations_json,
)

router = APIRouter()


async def _decidable(  # noqa: PLR0913
    client,
    voice: VoiceElnService,
    input_service: InputsService,
    upload_id: str,
    collection_entry_id: str,
    *,
    keys: list[str],
    verb: str,
) -> tuple[Status, dict[str, ShownReport]]:
    """The last job's status and, by key, the report each key is a ready
    edit of: a key to confirm must be one, of an input whose words are
    the ones the report read, once every input is read."""
    status = await stored_status(client, voice, upload_id, collection_entry_id)
    not_while_running(status, f'{verb} when it has finished')
    if status.get('phase') != 'completed':
        # a failed job's or start's reports are shown, not decided on
        raise HTTPException(
            status_code=409,
            detail=f'the last reading of the updates failed; read them again, then {verb}',
        )
    by_key = report_by_key(status)
    unknown = sorted(set(keys) - set(by_key))
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f'not a ready edit of the last job: {", ".join(unknown)}',
        )
    # a decision is on the words the report read, and on the sheet the
    # inputs above leave: not on a report the next run reads anew
    inputs = await input_service.collect_inputs(
        client, upload_id, collection_entry_id=collection_entry_id
    )
    texts = {i.entry_id: i.text for i in inputs}
    if any(
        texts.get(by_key[key].get('entry_id')) != by_key[key].get('text')
        for key in keys
    ):
        raise HTTPException(
            status_code=409,
            detail='the words of an input changed since the last run; '
            f'apply the updates again, then {verb}',
        )
    outdated = outdated_inputs(status, texts)
    if any(by_key[key].get('entry_id') in outdated for key in keys):
        raise HTTPException(
            status_code=409,
            detail='an update above changed: this one is read again first; '
            f'{verb} it when it is ready',
        )
    why = not_settled(status, texts)
    if why:
        raise HTTPException(status_code=409, detail=why)
    return status, by_key


@router.post(
    '/input-collections/{upload_id}/edits/confirm', response_model=ConfirmEditsResponse
)
async def confirm_edits(
    upload_id: str,
    body: ConfirmEditsRequest,
    request: Request,
    collection_entry_id: str,
) -> ConfirmEditsResponse:
    """Confirm all (#208): the keys are every undecided ready edit of the
    last run, as the page showed them. Only recorded here, with the
    checkpoint that locks the inputs; the next job run writes them into
    the sheet (its answers are cached, so the run costs no model calls).
    An already confirmed key keeps its first record."""
    voice = voice_service(request)
    input_service = inputs_service(request)
    token = get_bearer_token(request)

    if not body.keys:
        raise HTTPException(status_code=400, detail='no keys to confirm')
    try:
        async with upload_lock(upload_id), voice.build_client(token) as client:
            status, by_key = await _decidable(
                client,
                voice,
                input_service,
                upload_id,
                collection_entry_id,
                keys=body.keys,
                verb='confirm',
            )
            if set(body.keys) != {
                key for report in reports(status) for key in undecided_keys(report)
            }:
                # what is confirmed is what the page showed, all of it
                raise HTTPException(
                    status_code=409,
                    detail='the edits changed since they were shown; look at them again',
                )
            confirmed = await stored_confirmations(
                client, voice, upload_id, strict=True
            )
            # a damaged file stops it: what is rejected is not known
            rejected = await stored_rejections(client, voice, upload_id, strict=True)
            by = user_name(await who_am_i(client))
            now = datetime.now(timezone.utc)
            for key in body.keys:
                confirmed.setdefault(
                    key,
                    Confirmation(by=by, at=now, input=by_key[key].get('entry_id')),
                )
            # an input confirmed again: its confirmations that match none
            # of its edits (an earlier input changed) are done with
            ready = {
                by_key[key]['entry_id']: ready_keys(by_key[key]) for key in body.keys
            }
            confirmed = still_matching(confirmed, ready)
            await _write_with_checkpoint(
                client,
                voice,
                upload_id,
                status=status,
                confirmed=confirmed,
                by=by,
                now=now,
            )
            await _drop_lost_rejections(client, voice, upload_id, rejected, ready)
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return ConfirmEditsResponse(confirmed=sorted(confirmed))


async def _write_with_checkpoint(  # noqa: PLR0913
    client,
    voice: VoiceElnService,
    upload_id: str,
    *,
    status: Status,
    confirmed: dict[str, Confirmation],
    by: str,
    now: datetime,
) -> None:
    """Confirm all: the confirmations and the inputs it covered (every
    reported one, skipped ones too: #208), locked from now on; one
    request, so neither is stored without the other."""
    covered = await stored_checkpoint(client, voice, upload_id, strict=True)
    covered |= {
        report['entry_id'] for report in reports(status) if report.get('entry_id')
    }
    checkpoint = {'inputs': sorted(covered), 'by': by, 'at': now.isoformat()}
    await write_checked(
        client,
        voice,
        upload_id,
        [
            (CONFIRMATIONS_FILE, confirmations_json(confirmed)),
            (CHECKPOINT_FILE, checkpoint),
        ],
    )


async def _drop_lost_rejections(
    client, voice: VoiceElnService, upload_id: str, rejected: dict, ready: dict
) -> None:
    """After a confirm: the rejections of the inputs decided that match
    none of their edits, as the confirmations are."""
    kept = still_matching(rejected, ready)
    if len(kept) < len(rejected):
        await voice.writer.write_json(client, upload_id, REJECTIONS_FILE, kept)


async def _idle(client, voice: VoiceElnService, upload_id: str) -> None:
    """Decisions are taken back between runs: a running job reads them."""
    status = await voice.writer.read_json(client, upload_id, STATUS_FILE)
    not_while_running(status, 'wait for it')


@router.post('/input-collections/{upload_id}/edits/round', response_model=RoundResponse)
async def decide_round(
    upload_id: str,
    body: RoundRequest,
    request: Request,
    collection_entry_id: str,
) -> RoundResponse:
    """One round (#208): unticked edits rejected, rejected ones ticked
    again, in one write; the page then reads the updates again. Edits of
    the last run, of any input, in any order, also with notes changed in
    the same round: an untick whose edit changes when read again no
    longer applies, and the next round drops it (as every rejection that
    matches no edit of the last run). None behind the last Confirm all."""
    voice = voice_service(request)
    token = get_bearer_token(request)

    keys = [u.key for u in body.reject]
    if not keys and not body.restore:
        raise HTTPException(status_code=400, detail='nothing to decide')
    both = sorted(set(keys) & set(body.restore))
    if both:
        raise HTTPException(
            status_code=400, detail=f'unticked and ticked again: {", ".join(both)}'
        )
    try:
        async with upload_lock(upload_id), voice.build_client(token) as client:
            await _idle(client, voice, upload_id)
            locked = await stored_checkpoint(client, voice, upload_id, strict=True)
            rejected = await stored_rejections(client, voice, upload_id, strict=True)
            status = await stored_status(client, voice, upload_id, collection_entry_id)
            by_key = report_by_key(status)
            not_ready = sorted(set(keys) - set(by_key))
            if not_ready:
                raise HTTPException(
                    status_code=422,
                    detail=f'not a ready edit of the last run: {", ".join(not_ready)}',
                )
            confirmed = await stored_confirmations(
                client, voice, upload_id, strict=True
            )
            written = sorted(set(keys) & set(confirmed))
            if written:
                raise HTTPException(
                    status_code=409, detail=f'already confirmed: {", ".join(written)}'
                )
            unknown = sorted(set(body.restore) - set(rejected))
            if unknown:
                raise HTTPException(
                    status_code=422, detail=f'not rejected: {", ".join(unknown)}'
                )
            inputs = [by_key[k].get('entry_id') for k in keys] + [
                rejected[k].get('input') for k in body.restore
            ]
            if any(i in locked for i in inputs):
                raise HTTPException(status_code=409, detail=LOCKED)
            by = user_name(await who_am_i(client))
            at = datetime.now(timezone.utc).isoformat()
            for key in dict.fromkeys(body.restore):
                del rejected[key]
            for untick in body.reject:
                rejected.setdefault(
                    untick.key,
                    {
                        'by': by,
                        'at': at,
                        'input': by_key[untick.key].get('entry_id'),
                        'reason': untick.reason,
                        'meant': untick.meant.strip(),
                        'proposed': feedback.proposed_edit(status, untick.key),
                    },
                )
            rejected = rejections_still_matching(rejected, status)
            await voice.writer.write_json(client, upload_id, REJECTIONS_FILE, rejected)
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return RoundResponse(rejected=sorted(rejected))


@router.post('/input-collections/{upload_id}/edits/reset', status_code=204)
async def reset_decisions(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> None:
    """Take back every confirmation and rejection, as if none was made,
    and unlock the inputs behind Confirm all (#203): the confirmations
    and the checkpoint are deleted (absent is none); the rejections are
    emptied, not deleted, until a log keeps them (#201). The original,
    the cache, the status, the final sheet and its changelog stay: the
    job after the reset rewrites the last three."""
    voice = voice_service(request)
    token = get_bearer_token(request)

    try:
        async with upload_lock(upload_id), voice.build_client(token) as client:
            await _idle(client, voice, upload_id)
            # damaged files are refused, not wiped: they need a look. All
            # are read before any is changed: one damaged changes nothing
            await stored_confirmations(client, voice, upload_id, strict=True)
            rejected = await stored_rejections(client, voice, upload_id, strict=True)
            await stored_checkpoint(client, voice, upload_id, strict=True)
            # a file only when it is there (an empty one too): each
            # request is a NOMAD run. The checkpoint goes last: a reset
            # that fails on the way leaves the inputs locked
            if rejected:
                await voice.writer.write_json(client, upload_id, REJECTIONS_FILE, {})
            for file in (CONFIRMATIONS_FILE, CHECKPOINT_FILE):
                if (
                    await voice.writer.read_raw_file(client, upload_id, file)
                    is not None
                ):
                    await voice.writer.delete_raw_file(client, upload_id, file)
    except NomadAPIError as exc:
        raise http_error(exc) from exc
