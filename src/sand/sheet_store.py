"""The files sand keeps for a sheet in its upload (`sheet_edit/`). One
method per file: its name and its format are known here, and what reads
or writes a file asks here."""

import json

from sand.services.nomad_api import XLSX_CONTENT_TYPE, RawFileWriter
from sand.sheet_edit.session import (
    CACHE_FILE,
    CHANGELOG_FILE,
    CHECKPOINT_FILE,
    CONFIRMATIONS_FILE,
    COPIED_FROM_FILE,
    FINAL_FILE,
    ORIGINAL_FILE,
    REJECTIONS_FILE,
    SENT_FILE,
    STATUS_FILE,
    is_job_cache_file,
    job_cache_file,
    read_checkpoint,
    read_confirmations,
    read_rejections,
)

JSON_TYPE = 'application/json'
_DIRECTORY = STATUS_FILE.rpartition('/')[0]


class NotStored(Exception):
    """NOMAD does not hold a file as it was written."""


def json_bytes(payload: dict) -> bytes:
    # as the writer's write_json writes it
    return json.dumps(payload, ensure_ascii=False).encode()


class SheetStore:
    def __init__(self, writer: RawFileWriter, client, upload_id: str) -> None:
        self._writer = writer
        self._client = client
        self._upload_id = upload_id

    # Reads wait until NOMAD has processed the upload; `wait=False` reads
    # at once, for what only shows (a running job's writes must not hold
    # the page up).

    async def original(self, *, wait: bool = True) -> bytes | None:
        """The sheet as it was uploaded."""
        return await self._raw(ORIGINAL_FILE, wait)

    async def copied_from(self, *, wait: bool = True) -> dict | None:
        """The batch sheet in NOMAD the original is a copy of: upload,
        entry, name."""
        return await self._json(COPIED_FROM_FILE, wait)

    async def final(self, *, wait: bool = True) -> bytes | None:
        """The sheet the last completed job left."""
        return await self._raw(FINAL_FILE, wait)

    async def changelog(self, *, wait: bool = True) -> bytes | None:
        """What explains the final sheet (`sheet_edit.changelog`)."""
        return await self._raw(CHANGELOG_FILE, wait)

    async def status(self, *, wait: bool = True) -> dict | None:
        """The last job's status (`rules.job_status`)."""
        return await self._json(STATUS_FILE, wait)

    async def write_status(self, status: dict) -> None:
        await self._write_json(STATUS_FILE, status)

    # The decision files: a damaged one raises ValueError. The caller says
    # what that means; it is never read as "none" by itself.

    async def confirmations(self, *, wait: bool = True) -> dict:
        """By edit key."""
        return read_confirmations(await self._raw(CONFIRMATIONS_FILE, wait))

    async def write_confirmations(self, confirmations: dict) -> None:
        await self._write_json(CONFIRMATIONS_FILE, confirmations)

    async def rejections(self) -> dict:
        """By edit key."""
        return read_rejections(await self._raw(REJECTIONS_FILE))

    async def write_rejections(self, rejections: dict) -> None:
        await self._write_json(REJECTIONS_FILE, rejections)

    async def checkpoint(self) -> set[str]:
        """The inputs (entry ids) behind the last Confirm all."""
        return read_checkpoint(await self._raw(CHECKPOINT_FILE))

    async def delete_confirmations_and_checkpoint(self) -> None:
        """Each only when it is there (an empty one too): a request is a
        NOMAD run. The checkpoint last: failing on the way leaves the
        inputs locked."""
        for path in (CONFIRMATIONS_FILE, CHECKPOINT_FILE):
            if await self._raw(path) is not None:
                await self._writer.delete_raw_file(self._client, self._upload_id, path)

    async def sent(self) -> dict | None:
        """Per collection entry id: the sent sheet's file name and hashes
        (`SENT_FILE`)."""
        return await self._json(SENT_FILE)

    async def write_feedback(self, path: str, report: dict) -> None:
        """A "Something's wrong" report, at the path `sand.feedback` names."""
        await self._write_json(path, report)

    async def shared_cache(self) -> dict | None:
        """The model's answers the finished jobs published."""
        return await self._json(CACHE_FILE)

    async def job_cache(self, job_id: str) -> dict | None:
        """A running job's own answers."""
        return await self._json(job_cache_file(job_id))

    async def delete_job_cache(self, job_id: str) -> None:
        await self.delete_cache(job_cache_file(job_id))

    async def other_job_caches(self, job_id: str) -> list[str]:
        """The cache files of other jobs than `job_id`, for `cache_at` and
        `delete_cache`."""
        own = job_cache_file(job_id).rpartition('/')[2]
        names = await self._writer.list_raw_dir(
            self._client, self._upload_id, _DIRECTORY
        )
        return [
            f'{_DIRECTORY}/{name}'
            for name in names
            if is_job_cache_file(name) and name != own
        ]

    async def cache_at(self, path: str) -> dict | None:
        return await self._json(path)

    async def delete_cache(self, path: str) -> None:
        await self._writer.delete_raw_file(self._client, self._upload_id, path)

    async def write(  # noqa: PLR0913
        self,
        *,
        original: bytes | None = None,
        copied_from: dict | None = None,
        final: bytes | None = None,
        changelog: str | None = None,
        status: dict | None = None,
        shared_cache: dict | None = None,
        job_cache: tuple[str, dict] | None = None,
        confirmations: dict | None = None,
        checkpoint: dict | None = None,
        sent: dict | None = None,
        check: bool = False,
    ) -> None:
        """The files given, in one request: one NOMAD run, and none stored
        without the others. `job_cache`: the job's id and its answers.
        `check`: read the JSON files back, NotStored if one differs:
        NOMAD's PUT only queues the update (the reads wait until it is
        done)."""
        files: list[tuple[str, bytes, str]] = []
        if job_cache is not None:
            job_id, answers = job_cache
            files.append((job_cache_file(job_id), json_bytes(answers), JSON_TYPE))
        if original is not None:
            files.append((ORIGINAL_FILE, original, XLSX_CONTENT_TYPE))
        if final is not None:
            files.append((FINAL_FILE, final, XLSX_CONTENT_TYPE))
        if changelog is not None:
            files.append((CHANGELOG_FILE, changelog.encode(), JSON_TYPE))
        if status is not None:
            files.append((STATUS_FILE, json_bytes(status), JSON_TYPE))
        for path, payload in (
            (CACHE_FILE, shared_cache),
            (COPIED_FROM_FILE, copied_from),
            (CONFIRMATIONS_FILE, confirmations),
            (CHECKPOINT_FILE, checkpoint),
            (SENT_FILE, sent),
        ):
            if payload is not None:
                files.append((path, json_bytes(payload), JSON_TYPE))
        await self._writer.upload_raw_files(
            self._client,
            self._upload_id,
            [(path.rpartition('/')[2], content, kind) for path, content, kind in files],
            directory=_DIRECTORY,
        )
        if not check:
            return
        for path, content, kind in files:
            if kind == JSON_TYPE and await self._json(path) != json.loads(content):
                raise NotStored(f'NOMAD did not store {path}')

    async def _raw(self, path: str, wait: bool = True) -> bytes | None:
        return await self._writer.read_raw_file(
            self._client, self._upload_id, path, wait=wait
        )

    async def _json(self, path: str, wait: bool = True) -> dict | None:
        return await self._writer.read_json(
            self._client, self._upload_id, path, wait=wait
        )

    async def _write_json(self, path: str, payload: dict) -> None:
        await self._writer.write_json(self._client, self._upload_id, path, payload)
