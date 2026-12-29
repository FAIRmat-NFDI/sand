"""The edits the reader's proposals become (propose.py), and what is
left unresolved. Values stay text, as the sheet shows them; the checks
convert them."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)


class Samples(_Model):
    """{"samples": ["1", "2", "3"], "subbatch": null}"""

    samples: list[str] = Field(min_length=1)
    # Null stays allowed even when subbatches restart at 1: forcing a value
    # would make the LLM guess one when the user named none. The rows check
    # refuses a label that is then found in more than one subbatch.
    subbatch: str | None


class Range(_Model):
    """{"first": "1", "last": "25", "subbatch": null} for "samples 1 to 25".

    The LLM only copies the two words it heard; code expands the range from
    the real samples. Listing 1..25 itself, the LLM could drop or add one,
    could not know sample 22 is missing, and check S could not match the
    list against the words said.
    """

    first: str
    last: str
    subbatch: str | None


class Where(_Model):
    """{"where": "C007", "equals": "15min"}: rows whose Variation is 15min."""

    where: str
    equals: str | None  # None: the rows where that column is empty


RowSpec = Literal['all'] | Samples | Range | Where


class Anchor(_Model):
    """The cell the user pointed through: "the volume of the DMSO" is
    {"column": <Solvent 2 name>, "equals": "DMSO"}."""

    column: str
    equals: str


class Edit(_Model):
    target: str  # column id
    rows: RowSpec  # 'all' | {samples} | {first, last} | {where, equals}
    anchor: Anchor | None
    old: str | None  # what the LLM believes is in the cell; None: empty
    new: str  # the number or text as the user said it, without its unit
    # the unit said with the number ("2 min": "min"); None: none said. Code
    # converts it to the column's
    unit: str | None = None
    # the current value as the user said it ("from 2000 to 4000"); None:
    # not said. Ground compares it with the sheet: `old` is the table's
    said_old: str | None = None
    said: str  # the user's words this edit came from


class Ambiguous(_Model):
    """The words fit more than one cell or row group."""

    reason: Literal['ambiguous']
    candidates: list[str] = Field(min_length=1)  # column ids the words could mean
    said: str


class NotFound(_Model):
    """What the user pointed at is not in the sheet."""

    reason: Literal['not_found']
    said: str


class Unsure(_Model):
    """The reader could not place a value (propose.py): the column is in
    several steps and none was named, or no cell takes it. `why` is
    the reader's words, shown to the user."""

    reason: Literal['unsure']
    said: str
    why: str = ''


Unresolved = Annotated[
    Ambiguous | NotFound | Unsure,
    Field(discriminator='reason'),
]


class ProposedEdits(_Model):
    edits: list[Edit]
    unresolved: list[Unresolved]
