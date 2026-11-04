"""Structural checks on the source: one route to a tool, one route to a grant."""

import ast
import unittest
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "hitl_agent"


def modules():
    return {path.name: ast.parse(path.read_text("utf-8")) for path in sorted(PACKAGE.glob("*.py"))}


def imported_names(tree):
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[-1] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                names.add(node.module.split(".")[-1])
            names.update(alias.name for alias in node.names)
    return names


def files_with_attribute(attribute):
    return {
        name
        for name, tree in modules().items()
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr == attribute
    }


class ArchitectureTests(unittest.TestCase):
    def test_only_the_gate_calls_tool_handlers(self):
        self.assertEqual(files_with_attribute("handler"), {"gate.py"})

    def test_only_the_human_module_can_grant(self):
        self.assertEqual(files_with_attribute("human_grant"), {"human.py"})

    def test_model_facing_modules_cannot_import_the_human_channel(self):
        trees = modules()
        for name in ("gate.py", "orchestrator.py", "planner.py", "llm.py", "tools.py",
                     "actions.py", "scenarios.py", "store.py", "sandbox.py"):
            with self.subTest(name):
                imports = imported_names(trees[name])
                self.assertFalse({"human", "core", "cli", "approve_interactive"} & imports, imports)

    def test_handlers_are_not_called_by_name_outside_tools(self):
        trees = modules()
        for name, tree in trees.items():
            if name == "tools.py":
                continue
            imports = imported_names(tree)
            for handler in ("_send_message", "_write_file", "_read_file"):
                self.assertNotIn(handler, imports, name)

    def test_sql_that_sets_approved_exists_only_in_human_grant(self):
        source = (PACKAGE / "store.py").read_text("utf-8")
        self.assertEqual(source.count("status = 'approved'"), 1)
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "human_grant":
                self.assertIn("status = 'approved'", ast.get_source_segment(source, node))
                return
        self.fail("human_grant not found")

    def test_package_has_no_network_import_except_the_llm_slot(self):
        for name, tree in modules().items():
            imports = imported_names(tree)
            if name != "llm.py":
                self.assertFalse({"urllib", "http", "socket", "requests"} & imports, name)
