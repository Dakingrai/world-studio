"""Architectural boundary tests enforcing the Single Transactional Command Layer."""

from __future__ import annotations

import ast
import re
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "world_studio"

SQLITE_ALLOWED_MODULES = {
    "world_studio.persistence.db",
    "world_studio.persistence.schema",
    "world_studio.persistence.queries",
    "world_studio.persistence._writers",
}

SQL_WRITE_ALLOWED_MODULES = {
    "world_studio.persistence.schema",
    "world_studio.persistence._writers",
}

SQL_WRITE_PATTERN = re.compile(
    r"\b(INSERT\s+INTO|INSERT\s+OR\s+\w+\s+INTO|UPDATE\s+[a-z_]+\s+SET|DELETE\s+FROM|REPLACE\s+INTO)\b",
    re.IGNORECASE,
)


def _module_name(py_file: Path) -> str:
    rel = py_file.relative_to(SRC_ROOT.parent).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _resolve_import(current_module: str, is_package_init: bool, node: ast.AST) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        if node.level == 0:
            base = node.module or ""
        else:
            pkg_parts = current_module.split(".")
            if not is_package_init:
                pkg_parts = pkg_parts[:-1]
            up = node.level - 1
            if up > 0:
                pkg_parts = pkg_parts[:-up]
            base = ".".join(pkg_parts + ([node.module] if node.module else []))
        resolved: list[str] = []
        if base:
            resolved.append(base)
        for alias in node.names:
            if alias.name != "*":
                resolved.append(f"{base}.{alias.name}" if base else alias.name)
        return resolved
    return []


def _iter_source_files() -> list[Path]:
    return sorted(SRC_ROOT.rglob("*.py"))


def _matches_prefix(mod: str, prefixes: tuple[str, ...]) -> bool:
    return any(mod == p or mod.startswith(p + ".") for p in prefixes)


ALLOWED_INTERNAL_PREFIXES: dict[str, tuple[str, ...]] = {
    "world_studio.core.types": (),
    "world_studio.core.errors": (),
    "world_studio.core.clock": ("world_studio.core.types", "world_studio.core.errors"),
    "world_studio.schemas_entities": (
        "world_studio.core.types",
        "world_studio.core.errors",
        "world_studio.core.clock",
        "world_studio.schemas_entities",
    ),
    "world_studio.spatial": (
        "world_studio.core.types",
        "world_studio.core.errors",
        "world_studio.spatial",
    ),
    "world_studio.persistence.db": ("world_studio.core.errors",),
    "world_studio.persistence.schema": ("world_studio.core.errors", "world_studio.persistence.db"),
    "world_studio.persistence.queries": (
        "world_studio.core.types",
        "world_studio.core.errors",
        "world_studio.core.clock",
        "world_studio.schemas_entities",
        "world_studio.spatial",
        "world_studio.persistence.db",
        "world_studio.persistence.queries",
    ),
    "world_studio.persistence._writers": (
        "world_studio.core.types",
        "world_studio.core.errors",
        "world_studio.schemas_entities",
        "world_studio.spatial",
        "world_studio.persistence.db",
        "world_studio.persistence._writers",
    ),
    "world_studio.persistence.canonical_hash": (
        "world_studio.core.types",
        "world_studio.core.errors",
        "world_studio.schemas_entities",
        "world_studio.spatial",
        "world_studio.persistence.db",
        "world_studio.persistence.queries",
        "world_studio.persistence.canonical_hash",
    ),
    "world_studio.persistence.export_import": (
        "world_studio.core.types",
        "world_studio.core.errors",
        "world_studio.core.clock",
        "world_studio.core.commands",
        "world_studio.schemas_entities",
        "world_studio.spatial",
        "world_studio.persistence.db",
        "world_studio.persistence.schema",
        "world_studio.persistence.queries",
        "world_studio.persistence.canonical_hash",
        "world_studio.persistence.export_import",
    ),
    "world_studio.core.commands": (
        "world_studio.core",
        "world_studio.schemas_entities",
        "world_studio.spatial",
        "world_studio.persistence.db",
        "world_studio.persistence.queries",
        "world_studio.persistence._writers",
        "world_studio.persistence.canonical_hash",
    ),
    "world_studio.simulation": (
        "world_studio.core.types",
        "world_studio.core.errors",
        "world_studio.core.clock",
        "world_studio.core.commands.models",
        "world_studio.core.commands.bus",
        "world_studio.schemas_entities",
        "world_studio.spatial",
        "world_studio.persistence.queries",
        "world_studio.simulation",
    ),
    "world_studio.api": (
        "world_studio.core.types",
        "world_studio.core.errors",
        "world_studio.core.clock",
        "world_studio.core.commands",
        "world_studio.schemas_entities",
        "world_studio.spatial",
        "world_studio.persistence.db",
        "world_studio.persistence.schema",
        "world_studio.persistence.queries",
        "world_studio.persistence.canonical_hash",
        "world_studio.persistence.export_import",
        "world_studio.simulation",
        "world_studio.api",
    ),
}


def _lookup_rule_key(module_name: str) -> str | None:
    # Match longest prefix in ALLOWED_INTERNAL_PREFIXES
    candidates = [
        k for k in ALLOWED_INTERNAL_PREFIXES if module_name == k or module_name.startswith(k + ".")
    ]
    if not candidates:
        return None
    return max(candidates, key=len)


def test_no_raw_sqlite_outside_persistence() -> None:
    violations: list[str] = []
    for py_file in _iter_source_files():
        mod = _module_name(py_file)
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        is_init = py_file.name == "__init__.py"
        for node in ast.walk(tree):
            for target in _resolve_import(mod, is_init, node):
                if (
                    target == "sqlite3" or target.startswith("sqlite3.")
                ) and mod not in SQLITE_ALLOWED_MODULES:
                    violations.append(f"{mod} imports sqlite3 ({target})")
    assert not violations, "Forbidden sqlite3 imports:\n" + "\n".join(violations)


def test_writers_only_imported_by_commands() -> None:
    violations: list[str] = []
    for py_file in _iter_source_files():
        mod = _module_name(py_file)
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        is_init = py_file.name == "__init__.py"
        for node in ast.walk(tree):
            for target in _resolve_import(mod, is_init, node):
                if "persistence._writers" in target or target.endswith("._writers"):
                    allowed = mod == "world_studio.persistence._writers" or mod.startswith(
                        "world_studio.core.commands"
                    )
                    if not allowed:
                        violations.append(f"{mod} imports restricted _writers ({target})")
    assert not violations, "Single Command Layer violation:\n" + "\n".join(violations)


def test_package_import_matrix() -> None:
    violations: list[str] = []
    for py_file in _iter_source_files():
        mod = _module_name(py_file)
        if mod in ("world_studio", "world_studio.core", "world_studio.persistence"):
            continue
        rule_key = _lookup_rule_key(mod)
        assert rule_key is not None, f"Unclassified module in src/world_studio: {mod}"
        allowed_prefixes = ALLOWED_INTERNAL_PREFIXES[rule_key]
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        is_init = py_file.name == "__init__.py"
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                # Check top-level module target (not individual symbol names on ImportFrom)
                if isinstance(node, ast.Import):
                    targets = [a.name for a in node.names]
                else:
                    # Resolve only the module part for ImportFrom, unless importing a submodule from package
                    targets = _resolve_import(mod, is_init, node)
                    if node.module is not None:
                        # First item is the base module; only enforce on base module unless alias is _writers
                        targets = [targets[0]] + [t for t in targets[1:] if "_writers" in t]
                for target in targets:
                    if target.startswith("world_studio.") and not _matches_prefix(
                        target, allowed_prefixes
                    ):
                        violations.append(f"{mod} -> {target} (not allowed for {rule_key})")
    assert not violations, "Package import matrix violations:\n" + "\n".join(violations)


def test_no_sql_mutations_outside_writers_and_schema() -> None:
    violations: list[str] = []
    for py_file in _iter_source_files():
        mod = _module_name(py_file)
        if mod in SQL_WRITE_ALLOWED_MODULES:
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                match = SQL_WRITE_PATTERN.search(node.value)
                if match:
                    violations.append(
                        f"{mod}:{node.lineno} contains SQL mutation '{match.group(0)}'"
                    )
    assert not violations, "Out-of-band SQL mutations found:\n" + "\n".join(violations)


def test_runtime_has_no_test_fixture_imports() -> None:
    violations: list[str] = []
    for py_file in _iter_source_files():
        mod = _module_name(py_file)
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        is_init = py_file.name == "__init__.py"
        for node in ast.walk(tree):
            for target in _resolve_import(mod, is_init, node):
                if target == "tests" or target.startswith("tests."):
                    violations.append(f"{mod} imports test module {target}")
    assert not violations, "Runtime imports test fixtures:\n" + "\n".join(violations)
