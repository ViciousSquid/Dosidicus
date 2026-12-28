"""Every module must still import on Python 3.9.

linux_setup.sh accepts Python 3.9, and it is the `python3` that Apple's
Command Line Tools install, so `python3 -m venv venv` on a Mac ends up with
it. `str | None` needs 3.10 when Python evaluates it, and a signature is
evaluated as soon as its module is imported: the game stopped right after the
language splash. `from __future__ import annotations` leaves it unevaluated.

The check reads the source, so it also catches this on a newer Python.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FOLDERS = ("src", "plugins", "headless", "translations")


def _union_annotation_lines(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = node.args
            named = args.posonlyargs + args.args + args.kwonlyargs + [args.vararg, args.kwarg]
            annotations = [node.returns] + [arg.annotation for arg in named if arg]
        elif isinstance(node, ast.AnnAssign):
            annotations = [node.annotation]
        else:
            continue
        for annotation in filter(None, annotations):
            if any(isinstance(part, ast.BinOp) and isinstance(part.op, ast.BitOr) for part in ast.walk(annotation)):
                yield annotation.lineno


def _postpones_annotations(tree):
    return any(
        isinstance(node, ast.ImportFrom)
        and node.module == "__future__"
        and any(name.name == "annotations" for name in node.names)
        for node in tree.body
    )


def test_union_annotations_are_postponed():
    offenders = []
    for path in [ROOT / "main.py", *(p for folder in FOLDERS for p in sorted((ROOT / folder).rglob("*.py")))]:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        if not _postpones_annotations(tree):
            offenders += [f"{path.relative_to(ROOT)}:{line}" for line in _union_annotation_lines(tree)]
    assert not offenders, "add `from __future__ import annotations` to: " + ", ".join(offenders)
