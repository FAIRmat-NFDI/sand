"""Imports go one way, so a module can be read, tested and replaced without
the ones above it:

    apis.routers -> apis.shared -> rules -> sheet_edit

and nowhere in sand do modules import each other in a circle."""

import ast
import re
from graphlib import TopologicalSorter
from pathlib import Path

import pytest

import sand

ROOT = Path(sand.__file__).parent
FILES = {
    '.'.join(('sand', *path.relative_to(ROOT).with_suffix('').parts)).removesuffix(
        '.__init__'
    ): path
    for path in ROOT.rglob('*.py')
}


def imported(module: str) -> set[str]:
    """Every module it imports, inside functions too."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(FILES[module].read_text())):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert not node.level, f'{module}: a relative import is not checked here'
            # `from sand.apis import routers` names a module or its content
            names |= {
                full if (full := f'{node.module}.{a.name}') in FILES else node.module
                for a in node.names
            }
    return names


def inside(name: str, *packages: str) -> bool:
    return any(name == p or name.startswith(f'{p}.') for p in packages)


# package: what its modules must not import
FORBIDDEN = {
    'sand.sheet_edit': ('sand.rules', 'sand.apis', 'sand.actions', 'sand.services'),
    'sand.rules': (
        *('sand.apis', 'sand.actions', 'sand.services'),
        *('fastapi', 'httpx', 'nomad', 'temporalio'),
    ),
    'sand.services': ('sand.apis', 'sand.actions', 'sand.rules', 'sand.sheet_edit'),
    'sand.sheet_store': ('sand.apis', 'sand.actions', 'sand.rules'),
    'sand.actions': ('sand.apis',),
    'sand.apis.shared': ('sand.apis.routers', 'sand.actions'),
}


@pytest.mark.parametrize('package', FORBIDDEN)
def test_a_package_imports_nothing_above_it(package):
    modules = [m for m in FILES if inside(m, package)]
    assert modules
    wrong = {
        (m, name)
        for m in modules
        for name in imported(m)
        if inside(name, *FORBIDDEN[package])
    }
    assert wrong == set()


def test_the_services_of_an_experiment_know_only_what_they_build_on():
    """Inputs and sending build on the experiments service; neither it
    nor the two know of the others."""
    experiments, inputs, sending = (
        f'sand.services.{name}' for name in ('input_collections', 'inputs', 'sending')
    )
    assert not imported(experiments) & {inputs, sending}
    assert sending not in imported(inputs)
    assert inputs not in imported(sending)


def test_a_check_knows_the_sheet_and_other_checks_only():
    """Not `ground`, which runs the checks, nor what uses their result
    (preview, apply, ...)."""
    below = tuple(
        f'sand.sheet_edit.{name}'
        for name in ('catalog', 'checks', 'edits', 'numbers', 'render')
    )
    checks = [m for m in FILES if inside(m, 'sand.sheet_edit.checks')]
    assert len(checks) > 1
    wrong = {
        (m, name)
        for m in checks
        for name in imported(m)
        if inside(name, 'sand') and not inside(name, *below)
    }
    assert wrong == set()


def test_only_the_keeper_names_the_files_of_a_sheet():
    """Everything else asks `sheet_store`; `sheet_edit.session` says where
    they are and what they hold."""
    session = FILES['sand.sheet_edit.session'].read_text(encoding='utf-8')
    names = re.findall(r'^([A-Z_]+_FILE) = ', session, re.MULTILINE)
    assert 'STATUS_FILE' in names
    named = re.compile(rf'\b({"|".join(names)})\b')
    allowed = ('sand.sheet_store', 'sand.sheet_edit.session')
    wrong = {
        module
        for module, path in FILES.items()
        if module not in allowed and named.search(path.read_text(encoding='utf-8'))
    }
    assert wrong == set()


def test_the_endpoint_topics_do_not_import_each_other():
    together = 'sand.apis.routers.input_collections'
    topics = [m for m in FILES if inside(m, 'sand.apis.routers') and m != together]
    wrong = {
        (m, name)
        for m in topics
        for name in imported(m)
        if inside(name, 'sand.apis.routers')
    }
    assert wrong == set()


def test_no_circular_imports():
    # raises CycleError, which names the circle
    TopologicalSorter({m: imported(m) & FILES.keys() for m in FILES}).prepare()
