from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, model_validator


class InputCollectionResponse(BaseModel):
    upload_id: str
    entry_id: str
    entry_url: str


class SentSheetModel(BaseModel):
    """Where the sheet was sent: the new upload and the sheet's entry in it."""

    upload_id: str
    entry_id: str
    upload_url: str  # NOMAD's page of the upload; its entries appear as it is parsed
    name: str = ''  # the batch's (its upload's name)


class InputCollectionSummaryModel(InputCollectionResponse):
    name: str
    created: str | None = None  # when the experiment was made, ISO 8601
    sent: SentSheetModel | None = None  # in the list: sent, it is done


class InputCollectionListResponse(BaseModel):
    input_collections: list[InputCollectionSummaryModel]


class RenameRequest(BaseModel):
    name: str  # the sheet's name on the page and in NOMAD


class CreateNoteRequest(BaseModel):
    text: str
    label: str = ''  # optional free text for the user


WrongReason = Literal['column', 'samples', 'value', 'other']


class WrongEdit(BaseModel):
    """A proposed edit the user says is wrong, by its confirmation key."""

    key: str = Field(min_length=1, max_length=200)
    reason: WrongReason


class FeedbackRequest(BaseModel):
    what_wrong: str = Field('', max_length=5000)
    expected: str = Field('', max_length=5000)
    page: str = Field('', max_length=200)
    user_agent: str = Field('', max_length=500)
    # what the page showed or failed at lately, newest last
    recent_errors: list[Annotated[str, Field(max_length=1000)]] = Field(
        default_factory=list, max_length=20
    )
    edit: WrongEdit | None = None

    @model_validator(mode='after')
    def _says_something(self):
        # an edit report's reason is enough; a page report needs words
        if self.edit is None and not self.what_wrong.strip():
            raise ValueError("say what's not working")
        return self


class FeedbackResponse(BaseModel):
    file: str


class InputItemModel(BaseModel):
    entry_id: str
    entry_url: str
    kind: str  # 'audio' | 'note'
    label: str
    datetime: str | None
    text: str | None  # the current text
    corrected: bool  # a recording whose text a person wrote
    status: str | None  # audio transcription status; None for notes
    transcribing: bool  # the machine's text is to come: no revising until then
    applied: bool = False  # an edit of it was confirmed
    locked: bool = False  # behind the last Confirm all: Reset all to change it


class InputListResponse(BaseModel):
    inputs: list[InputItemModel]
    # why the final sheet cannot be downloaded or sent yet; None: it can
    sheet_block: str | None
    # the `updated_at` of the status that was decided with, None without
    # one: the page asks again when it shows a later status
    status_at: str | None


class ReviseInputRequest(BaseModel):
    text: str


class ReviseInputResponse(BaseModel):
    kind: str  # 'audio' | 'note'


class ReviseLabelRequest(BaseModel):
    label: str  # empty clears the label


class JobResponse(BaseModel):
    job_id: str  # the action workflow id; poll the job's status endpoint


class ConfirmEditsRequest(BaseModel):
    keys: list[str]  # from the reports' ready edits (GET .../edits)


class ConfirmEditsResponse(BaseModel):
    confirmed: list[str]  # every confirmed key, the new ones included


class Untick(BaseModel):
    key: str  # a ready edit of the last job, not confirmed
    reason: WrongReason | None = None
    meant: str = Field('', max_length=5000)


class RoundRequest(BaseModel):
    """One round's decisions, applied at once before the updates are read
    again: the edits unticked, and the rejected ones ticked again."""

    reject: list[Untick] = []
    restore: list[str] = []  # rejected keys, matching an edit or not


class RoundResponse(BaseModel):
    rejected: list[str]  # every rejected key after the round


class BatchModel(BaseModel):
    """A batch sheet in NOMAD: an Excel file the lab's parser read."""

    upload_id: str
    entry_id: str
    name: str
    created: str | None = None
    published: bool  # then it cannot change
    samples: int | None  # None: more than one sheet in its upload
    state: str  # 'read', 'reading', or 'failed'
    upload_url: str
    project: str = ''  # its upload's name, the project in NOMAD's GUI


class BatchListResponse(BaseModel):
    batches: list[BatchModel]


class DifferenceModel(BaseModel):
    """Where NOMAD differs from a batch sheet (`batch_check.Difference`)."""

    kind: str
    file: str
    path: str
    entry: str
    field: str
    excel: Any = None
    nomad: Any = None


class BatchCheckModel(BaseModel):
    """Does NOMAD still hold what its parser makes of a batch sheet?"""

    checked: bool  # False: could not be checked, `reason` says why
    reason: str | None = None
    differences: list[DifferenceModel] = []


class FromBatchRequest(BaseModel):
    """A batch sheet in NOMAD (`BatchModel`) to start a new sheet from."""

    upload_id: str
    entry_id: str
    name: str = ''  # defaults to the batch's, marked as a copy
    # what the user was shown before copying, kept with the copy
    check: BatchCheckModel | None = None
    # Experiment Info values the draft starts with (`sheet_edit.start`):
    # {"Date": "20261221"}; the others stay as in the batch
    fields: dict[str, str] = {}


class StartFieldModel(BaseModel):
    """An Experiment Info field a draft can start with another value."""

    header: str
    values: list[str]  # the samples' values, each once
    editable: bool  # one value on every sample, and the Nomad IDs recomputable
    why_kept: str = ''  # why it can't be changed


class StartFieldsModel(BaseModel):
    fields: list[StartFieldModel]


class OriginModel(BaseModel):
    """The batch sheet in NOMAD a sheet was copied from."""

    upload_id: str
    entry_id: str
    name: str
    upload_url: str
    project: str = ''  # its upload's name, the project in NOMAD's GUI
    check: BatchCheckModel | None = None
