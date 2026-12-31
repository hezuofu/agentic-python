"""Static architecture constraints for the provider-neutral core."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import agentic

ROOT = Path(agentic.__file__).parent
PROTECTED_MODULES = {"agent", "model", "result", "runtime", "runner", "testing", "testing.doubles"}


def _module_name(path: Path) -> str:
    parts = path.relative_to(ROOT).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _modules() -> dict[str, tuple[Path, ast.Module]]:
    return {
        name: (path, ast.parse(path.read_text(encoding="utf-8-sig")))
        for path in ROOT.rglob("*.py")
        if (name := _module_name(path)) or path.name == "__init__.py"
    }


def _module_level_nodes(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    for node in body:
        if (
            isinstance(node, ast.If)
            and isinstance(node.test, ast.Name)
            and node.test.id == "TYPE_CHECKING"
        ):
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        yield node
        if isinstance(node, (ast.If, ast.Try, ast.With)):
            yield from _module_level_nodes(node.body)
            yield from _module_level_nodes(getattr(node, "orelse", []))
            yield from _module_level_nodes(getattr(node, "finalbody", []))
            for handler in getattr(node, "handlers", []):
                yield from _module_level_nodes(handler.body)


def _imports(
    module: str, path: Path, tree: ast.Module
) -> Iterator[tuple[str, ast.Import | ast.ImportFrom]]:
    package = module.split(".") if path.name == "__init__.py" else module.split(".")[:-1]
    package = [part for part in package if part]
    for node in _module_level_nodes(tree.body):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[: len(package) - (node.level - 1)] if node.level > 1 else package
                target = ".".join((*base, node.module or ""))
            else:
                target = node.module or ""
            if target.startswith("agentic."):
                target = target.removeprefix("agentic.")
            yield target, node
        elif isinstance(node, ast.Import):
            for alias in node.names:
                target = alias.name.removeprefix("agentic.")
                yield target, node


def _import_graph(modules: dict[str, tuple[Path, ast.Module]]) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {module: set() for module in modules if module}
    for module, (path, tree) in modules.items():
        if not module:
            continue
        for target, _ in _imports(module, path, tree):
            parts = target.split(".") if target else []
            for length in range(1, len(parts) + 1):
                parent = ".".join(parts[:length])
                if parent in modules and parent != module:
                    graph[module].add(parent)
    return graph


def _reachable(graph: dict[str, set[str]], start: str) -> set[str]:
    pending = list(graph.get(start, ()))
    seen: set[str] = set()
    while pending:
        module = pending.pop()
        if module in seen:
            continue
        seen.add(module)
        pending.extend(graph.get(module, ()))
    return seen


def test_core_uses_canonical_model_and_result_imports():
    violations = []
    for module, (path, tree) in _modules().items():
        for target, node in _imports(module, path, tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            imported = {alias.name for alias in node.names}
            if target == "agent" and module != "agent":
                legacy = imported & {"Model", "ModelRouter", "ScriptedModel"}
                if legacy:
                    violations.append(f"{path}:{node.lineno} imports {sorted(legacy)} from agent")
            if target in {"runner", "runtime"} and "RunResult" in imported:
                violations.append(f"{path}:{node.lineno} imports RunResult from {target}")
    assert not violations, "\n".join(violations)


def test_core_does_not_depend_on_api_or_eagerly_import_testing():
    violations = []
    for module, (path, tree) in _modules().items():
        for target, node in _imports(module, path, tree):
            if target == "api" or target.startswith("api."):
                violations.append(f"{path}:{node.lineno} imports the API layer")
            if (
                module
                and not module.startswith("testing")
                and (target == "testing" or target.startswith("testing."))
            ):
                violations.append(f"{path}:{node.lineno} eagerly imports testing")
    assert not violations, "\n".join(violations)


def test_protected_core_modules_do_not_participate_in_import_cycles():
    graph = _import_graph(_modules())
    cycles = {
        module: sorted(_reachable(graph, module))
        for module in PROTECTED_MODULES
        if module in _reachable(graph, module)
    }
    assert not cycles, f"protected core import cycles: {cycles}"
