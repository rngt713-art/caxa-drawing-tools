"""AST-based architecture boundary guard tests (F-05)."""

from __future__ import annotations

import ast
from pathlib import Path
import unittest


REPO_ROOT = Path(__file__).resolve().parent.parent
APP_ROOT = REPO_ROOT / "app"

CORE_MODULES = (
    "app/reference_state.py",
    "app/part_context.py",
    "app/design_tree.py",
    "app/design_tree_loader.py",
    "app/design_tree_locator.py",
    "app/query_errors.py",
    "app/query_service.py",
    "app/document_preview_service.py",
    "app/drawing_export_service.py",
    "app/query_logic.py",
)

FORBIDDEN_UI_ROOTS = frozenset(
    {
        "PySide6",
        "PyQt5",
        "PyQt6",
        "tkinter",
        "tk",
        "qt_ui",
        "ui",
        "upload_main",
        "upload_ui_logic",
        "query_view",
    }
)

NODE_ID_CONSTRUCTORS = frozenset(
    {
        "folder_node_id",
        "product_node_id",
        "product_root_node_id",
        "part_node_id",
        "part_edge_node_id",
    }
)

REFERENCE_GUARD_MODULES = (
    "app/reference_state.py",
    "app/part_context.py",
    "app/design_tree.py",
    "app/design_tree_loader.py",
    "app/design_tree_locator.py",
    "app/query_service.py",
    "app/query_logic.py",
    "app/caxa/uploader.py",
    "app/upload_core.py",
    "app/relations.py",
    "app/recovery_verifier.py",
)

EXEMPTIONS: dict[str, set[str]] = {}


def _find_forbidden_ui_imports(tree: ast.AST, rel_path: str) -> list[str]:
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root in FORBIDDEN_UI_ROOTS:
                    violations.append(
                        "%s:%d imports forbidden UI module %r"
                        % (rel_path, node.lineno, alias.name)
                    )
        elif isinstance(node, ast.ImportFrom):
            mod = str(node.module or "")
            root = mod.split(".", 1)[0]
            if root in FORBIDDEN_UI_ROOTS:
                violations.append(
                    "%s:%d imports from forbidden UI module %r"
                    % (rel_path, node.lineno, mod)
                )
            for alias in node.names:
                name_root = alias.name.split(".", 1)[0]
                if name_root in FORBIDDEN_UI_ROOTS and not mod:
                    violations.append(
                        "%s:%d imports forbidden UI symbol %r"
                        % (rel_path, node.lineno, alias.name)
                    )
    return violations


def _find_qt_boundary_violations(tree: ast.AST, rel_path: str) -> list[str]:
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "") == "design_tree":
            for alias in node.names:
                if alias.name.startswith("_"):
                    violations.append(
                        "%s:%d imports private design_tree.%s"
                        % (rel_path, node.lineno, alias.name)
                    )
                if alias.name in NODE_ID_CONSTRUCTORS:
                    violations.append(
                        "%s:%d imports node ID constructor %s"
                        % (rel_path, node.lineno, alias.name)
                    )
        elif isinstance(node, ast.Attribute):
            if (
                isinstance(node.value, ast.Name)
                and node.value.id == "design_tree"
                and node.attr.startswith("_")
            ):
                violations.append(
                    "%s:%d accesses private design_tree.%s"
                    % (rel_path, node.lineno, node.attr)
                )
            if node.attr in NODE_ID_CONSTRUCTORS:
                violations.append(
                    "%s:%d references node ID constructor %s"
                    % (rel_path, node.lineno, node.attr)
                )
        elif isinstance(node, ast.Name):
            if node.id in NODE_ID_CONSTRUCTORS:
                violations.append(
                    "%s:%d uses node ID constructor %s"
                    % (rel_path, node.lineno, node.id)
                )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr == "navigate":
                violations.append(
                    "%s:%d calls .navigate() directly"
                    % (rel_path, node.lineno)
                )
    return violations


def _expr_accesses_reference(expr: ast.AST) -> bool:
    for node in ast.walk(expr):
        if isinstance(node, ast.Subscript):
            slc = node.slice
            if isinstance(slc, ast.Constant) and slc.value in (
                "reference",
                "reference_state",
            ):
                return True
        elif isinstance(node, ast.Call):
            if (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value in ("reference", "reference_state")
            ):
                return True
        elif isinstance(node, ast.Attribute):
            if node.attr in ("reference", "ref_state", "reference_state"):
                return True
        elif isinstance(node, ast.Name):
            if node.id in ("reference", "ref_state", "reference_state"):
                return True
    return False


def _find_bool_reference_folding(
    tree: ast.AST,
    rel_path: str,
    exempt_funcs: set[str] = frozenset(),
) -> list[str]:
    violations: list[str] = []

    class _Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.func_stack: list[str] = []

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self.func_stack.append(node.name)
            self.generic_visit(node)
            self.func_stack.pop()

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            self.func_stack.append(node.name)
            self.generic_visit(node)
            self.func_stack.pop()

        def visit_Call(self, node: ast.Call) -> None:
            current_fn = self.func_stack[-1] if self.func_stack else ""
            if (
                isinstance(node.func, ast.Name)
                and node.func.id == "bool"
                and node.args
                and current_fn not in exempt_funcs
                and _expr_accesses_reference(node.args[0])
            ):
                violations.append(
                    "%s:%d passes reference expression to bool() in %s"
                    % (rel_path, node.lineno, current_fn or "<module>")
                )
            self.generic_visit(node)

    _Visitor().visit(tree)
    return violations


class ArchitectureGuardTests(unittest.TestCase):
    def test_core_modules_do_not_import_ui(self):
        violations: list[str] = []
        for rel_path in CORE_MODULES:
            path = REPO_ROOT / rel_path
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel_path)
            violations.extend(_find_forbidden_ui_imports(tree, rel_path))
        self.assertEqual(violations, [])

    def test_qt_ui_does_not_bypass_public_boundaries(self):
        violations: list[str] = []
        for path in sorted((APP_ROOT / "qt_ui").glob("*.py")):
            rel_path = path.relative_to(REPO_ROOT).as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel_path)
            violations.extend(_find_qt_boundary_violations(tree, rel_path))
        self.assertEqual(violations, [])

    def test_write_and_state_modules_do_not_fold_reference_with_bool(self):
        violations: list[str] = []
        for rel_path in REFERENCE_GUARD_MODULES:
            path = REPO_ROOT / rel_path
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel_path)
            violations.extend(
                _find_bool_reference_folding(
                    tree,
                    rel_path,
                    EXEMPTIONS.get(rel_path, set()),
                )
            )
        self.assertEqual(violations, [])

    def test_ast_guards_catch_synthetic_violations_and_ignore_comments(self):
        bad_core = ast.parse(
            "# import PySide6\n'from tkinter import Tk'\nfrom qt_ui import theme\n"
        )
        self.assertEqual(
            len(_find_forbidden_ui_imports(bad_core, "synthetic_core.py")), 1
        )

        bad_qt = ast.parse(
            "# design_tree._secret()\n"
            "x = design_tree._normalize_folder_path('a')\n"
            "y = product_node_id(1, 'a')\n"
            "z = service.navigate('01.01')\n"
        )
        self.assertEqual(
            len(_find_qt_boundary_violations(bad_qt, "synthetic_qt.py")), 3
        )

        bad_ref = ast.parse(
            "def fn(row, link):\n"
            "    # bool(row.get('reference'))\n"
            "    a = bool(row.get('reference'))\n"
            "    b = bool(link['reference'])\n"
            "    c = bool(obj.reference)\n"
            "    return a or b or c\n"
        )
        self.assertEqual(
            len(_find_bool_reference_folding(bad_ref, "synthetic_ref.py")), 3
        )


if __name__ == "__main__":
    unittest.main()
