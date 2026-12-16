"""The split between shared machinery and per-product code, enforced.

The rule this package is built on is that per-product knowledge is written out
while per-lifecycle machinery is written once. That only survives if something
other than a reviewer's memory checks it, so this parses the imports.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import zenrows_provider

PACKAGE = Path(zenrows_provider.__file__).parent
MODULES = sorted(p for p in PACKAGE.rglob("*.py"))


def imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
    # __future__ is a compiler directive, not a module anyone depends on.
    return found - {"__future__"}


def name(path: Path) -> str:
    return str(path.relative_to(PACKAGE))


def test_the_package_has_the_modules_this_suite_checks():
    assert {name(p) for p in MODULES} >= {
        "__init__.py",
        "exceptions.py",
        "get_provider_info.py",
        "jobs.py",
        "version_compat.py",
        "hooks/zenrows.py",
        "operators/batch.py",
        "operators/crawl.py",
        "operators/fetch.py",
        "operators/extract.py",
        "triggers/zenrows.py",
    }


@pytest.mark.parametrize("module", MODULES, ids=name)
def test_only_the_hook_speaks_http(module: Path):
    """One copy of key placement, the two hosts and the retry policy, or they drift."""
    if name(module) == "hooks/zenrows.py":
        return
    assert not {i for i in imports(module) if i.split(".")[0] == "httpx"}, (
        f"{name(module)} imports httpx; every request goes through the hook."
    )


@pytest.mark.parametrize(
    ("module", "forbidden"),
    [("operators/batch.py", "crawl"), ("operators/crawl.py", "batch")],
)
def test_one_products_operator_does_not_reach_into_the_other(module: str, forbidden: str):
    offenders = {i for i in imports(PACKAGE / module) if f".{forbidden}" in i}
    assert not offenders, f"{module} imports {offenders}; the two products share the hook, not each other."


@pytest.mark.parametrize("module", ["exceptions.py", "jobs.py"])
def test_the_pure_modules_import_nothing_that_does_io(module: str):
    """``jobs.py`` and ``exceptions.py`` are dicts in, dataclasses out. That is what
    lets one poll loop and one trigger serve both products."""
    offenders = {
        i
        for i in imports(PACKAGE / module)
        if i.startswith(("httpx", "zenrows_provider.hooks", "zenrows_provider.operators", "zenrows_provider.triggers"))
    }
    assert not offenders, f"{module} imports {offenders}."


def test_the_entry_point_module_imports_nothing():
    """Provider discovery calls it in every Airflow process, so whatever it imports
    is imported everywhere."""
    assert imports(PACKAGE / "get_provider_info.py") == {"typing"}


def test_the_package_root_does_not_import_airflow():
    assert not {i for i in imports(PACKAGE / "__init__.py") if i.split(".")[0] == "airflow"}


def test_version_compat_holds_exactly_two_shims():
    """A third shim means the declared floor moved and nobody said so."""
    tree = ast.parse((PACKAGE / "version_compat.py").read_text(encoding="utf-8"))
    tries = [node for node in tree.body if isinstance(node, ast.Try)]
    assert len(tries) == 2
