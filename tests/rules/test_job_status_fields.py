"""A field read by a misspelled name gives its default without an error
(`report.get('hold', [])`), so the names are checked in the source."""

import ast
from pathlib import Path

import sand
from sand.rules.job_status import ShownReport, Status

# the variables that hold one, all over sand
SHAPES = {
    'report': ShownReport,
    'status': Status,
    'store_status': Status,
    'current': Status,
}


def keys_used(source: str):
    """(variable, key) of every `x['key']`, `x.get('key')`, `x.pop('key')`
    and `x.update(key=...)`, for `data.x` too; and of `x.get(field)` with
    `for field in ('a', 'b')` beside it."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.GeneratorExp, ast.ListComp, ast.SetComp)):
            for loop in node.generators:
                if isinstance(loop.iter, ast.Tuple) and isinstance(
                    call := node.elt, ast.Call
                ):
                    owner = getattr(call.func, 'value', None)
                    for item in loop.iter.elts:
                        yield name(owner), getattr(item, 'value', None)
        elif isinstance(node, ast.Subscript):
            yield name(node.value), getattr(node.slice, 'value', None)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in ('get', 'pop') and node.args:
                yield name(node.func.value), getattr(node.args[0], 'value', None)
            elif node.func.attr == 'update':
                for keyword in node.keywords:
                    yield name(node.func.value), keyword.arg


def name(node) -> str | None:
    return getattr(node, 'id', None) or getattr(node, 'attr', None)


def unknown_fields(source: str) -> set[tuple[str, str]]:
    return {
        (variable, key)
        for variable, key in keys_used(source)
        if variable in SHAPES
        and isinstance(key, str)
        and key not in SHAPES[variable].__annotations__
    }


def test_sand_reads_only_fields_the_status_has():
    root = Path(sand.__file__).parent
    wrong = {
        str(path.relative_to(root)): fields
        for path in root.rglob('*.py')
        if (fields := unknown_fields(path.read_text()))
    }
    assert wrong == {}


def test_the_check_sees_a_misspelled_field():
    assert unknown_fields("report.get('hold', [])") == {('report', 'hold')}
    assert unknown_fields("data.status['phse']") == {('status', 'phse')}
    assert unknown_fields("any(report.get(f) for f in ('held', 'hold'))") == {
        ('report', 'hold')
    }
    assert unknown_fields("report.get('held', [])") == set()
