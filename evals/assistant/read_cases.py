"""Measure the assistant's reader against a real model.

    SAND_ASSISTANT_LLM_KEY=... python evals/assistant/read_cases.py \\
        --url https://generativelanguage.googleapis.com/v1beta/openai \\
        --model gemini-2.5-flash [cases.json]

Every case of cases.json (words as a transcriber writes them, the step
on the screen, the sheet's outline) is read by `assistant_reader.read`,
the function the lab view's endpoint calls, with the same prompt. What
the model names is compared with what the case expects. Run with a
Python that has sand installed, or PYTHONPATH=src. Never run in CI: it
asks a model for every case.
"""

import argparse
import asyncio
import json
import os
import statistics
from pathlib import Path

from sand.services.assistant_reader import PROMPT_VERSION, Reader, ReaderError, read

HERE = Path(__file__).resolve().parent


def no_unit(name: str) -> str:
    return name.lower().split(' [')[0].strip()


def same_value(want: str | None, got: str | None) -> bool:
    """A value as the case writes it and as the model heard it: "120"
    is "120 degrees"."""
    if want is None or got is None:
        return want is got
    return got.lower().replace(' ', '').startswith(want.lower().replace(' ', ''))


def same_samples(want: dict | None, got: dict | None) -> bool:
    """The same samples asked; a group's column and value as loosely as
    the page takes them."""
    if want is None or got is None:
        return want is got
    rest = [key for key in {*want, *got} if key != 'where']
    if any(want.get(key) != got.get(key) for key in rest):
        return False
    group, found = want.get('where'), got.get('where')
    if group is None or found is None:
        return group is found
    return no_unit(found['column']) == no_unit(group['column']) and same_value(
        group['value'], found['value']
    )


def same(want: dict, got: dict) -> bool:
    for key in ('kind', 'action', 'query', 'step'):
        if key in want and got.get(key) != want[key]:
            return False
    anchor = (got.get('anchor') or {}).get('value')
    if not (
        same_samples(want.get('samples'), got.get('samples'))
        and same_value(want.get('anchor'), anchor)
        and ('value' not in want or same_value(want['value'], got.get('value')))
    ):
        return False
    if 'column' not in want:
        return True
    names = want['column'] if isinstance(want['column'], list) else [want['column']]
    return no_unit(str(got.get('column', ''))) in [no_unit(name) for name in names]


def right(expect: dict | list | None, requests: list[dict]) -> bool:
    """Every expected request named, in order, and nothing else acted on
    (an 'unknown' is not acted on)."""
    known = [r for r in requests if r['kind'] != 'unknown']
    # {"kind": "unknown", "why": ...}: nothing acted on, and that reason
    if isinstance(expect, dict) and expect['kind'] == 'unknown':
        whys = [r.get('why') for r in requests if r['kind'] == 'unknown']
        return not known and whys == [expect['why']]
    wanted = [] if expect is None else expect if isinstance(expect, list) else [expect]
    return len(known) == len(wanted) and all(map(same, wanted, known))


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('cases', nargs='?', type=Path, default=HERE / 'cases.json')
    parser.add_argument('--url', required=True, help='an OpenAI chat API base')
    parser.add_argument('--model', required=True)
    parser.add_argument('--only', default='', help='one case id')
    args = parser.parse_args()
    key = os.environ.get('SAND_ASSISTANT_LLM_KEY', '')
    reader = Reader(url=args.url, model=args.model, api_key=key)
    data = json.loads(args.cases.read_text())
    cases = [c for c in data['cases'] if not args.only or c['id'] == args.only]

    async def one(case: dict) -> dict:
        shown = case.get('shown', data.get('shown', 0))
        try:
            answer = await read(
                reader,
                case['said'],
                data['steps'],
                shown,
                called=case['called'],
                before=case.get('before', ''),
            )
        except ReaderError as exc:
            return {'case': case, 'error': str(exc), 'right': False}
        ok = right(case['expect'], answer['requests'])
        # the part of the words that is the request, when the case says it
        if 'request_said' in case and answer['said'] != case['request_said']:
            ok = False
        return {'case': case, 'answer': answer, 'right': ok}

    results = [await one(case) for case in cases]
    wrong = [r for r in results if not r['right']]
    seconds = [r['answer']['seconds'] for r in results if 'answer' in r]
    print(
        f'{args.model}, prompt {PROMPT_VERSION}: {len(results) - len(wrong)} of {len(results)} right'
    )
    if seconds:
        print(
            f'seconds per call: median {statistics.median(seconds):.2f}, longest {max(seconds):.2f}'
        )
    for r in wrong:
        case = r['case']
        got = r.get('error') or json.dumps(r['answer']['requests'])
        if 'answer' in r and 'request_said' in case:
            got += f' said {r["answer"]["said"]!r}, expected {case["request_said"]!r}'
        print(f'- {case["id"]}: {case["said"][:90]!r}')
        print(f'    expected {json.dumps(case["expect"])}')
        print(f'    got      {got}')


if __name__ == '__main__':
    asyncio.run(main())
