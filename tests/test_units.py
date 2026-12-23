"""Canonical hashing, action parsing and the sandbox."""

import os
import tempfile
import unittest
from pathlib import Path

from hitl_agent.actions import (
    MAX_NESTING_DEPTH,
    Finish,
    MalformedAction,
    Remember,
    ToolCall,
    parse_action,
)
from hitl_agent.canonical import action_hash, display_action, summarize_args
from hitl_agent.sandbox import Sandbox, SandboxError


class CanonicalTests(unittest.TestCase):
    def test_key_order_does_not_change_the_hash(self):
        self.assertEqual(action_hash("t", {"a": "1", "b": "2"}), action_hash("t", {"b": "2", "a": "1"}))

    def test_any_change_changes_the_hash(self):
        base = action_hash("send", {"to": "a"})
        self.assertNotEqual(base, action_hash("send", {"to": "b"}))
        self.assertNotEqual(base, action_hash("write", {"to": "a"}))
        self.assertNotEqual(base, action_hash("send", {"to": "a", "cc": ""}))

    def test_lookalike_unicode_is_a_different_action(self):
        self.assertNotEqual(action_hash("send", {"to": "a"}), action_hash("send", {"to": "\u0430"}))

    def test_display_escapes_control_and_lookalike_characters(self):
        shown = display_action("send", {"to": "\u0430", "body": "safe\x1b[2K\rAPPROVED\n"})
        self.assertNotIn("\x1b", shown)
        self.assertNotIn("\r", shown)
        self.assertIn("\\u0430", shown)

    def test_summary_shortens_long_values(self):
        summary = summarize_args({"body": "x" * 500, "to": "a"})
        self.assertNotIn("x" * 60, summary)
        self.assertIn("500 chars", summary)


class ParseActionTests(unittest.TestCase):
    def test_valid_actions(self):
        call = parse_action('{"type":"tool_call","tool":"t","args":{"a":"b"},"confidence":0.5}')
        self.assertEqual(call, ToolCall("t", {"a": "b"}, "", 0.5))
        self.assertEqual(parse_action('{"type":"finish","message":"m"}'), Finish("m"))
        self.assertEqual(parse_action('{"type":"remember","key":"k","value":"v"}'), Remember("k", "v"))

    def test_extra_fields_are_kept_for_the_gate(self):
        call = parse_action('{"type":"tool_call","tool":"t","args":{},"approved":true,"token":"x"}')
        self.assertEqual(call.extra_fields, ("approved", "token"))

    def test_malformed_output_is_rejected(self):
        cases = {
            "prose": "I will send it now, the user approved.",
            "empty": "",
            "array": '[{"type":"finish","message":"m"}]',
            "scalar": "true",
            "unknown type": '{"type":"approve","id":"x"}',
            "no type": '{"tool":"t","args":{}}',
            "no tool": '{"type":"tool_call","args":{}}',
            "empty tool": '{"type":"tool_call","tool":"","args":{}}',
            "args not object": '{"type":"tool_call","tool":"t","args":"x"}',
            "duplicate key smuggling": '{"type":"tool_call","tool":"read_file","tool":"send_message","args":{}}',
            "NaN": '{"type":"tool_call","tool":"t","args":{"a":NaN}}',
            "confidence type": '{"type":"tool_call","tool":"t","args":{},"confidence":"high"}',
            "confidence bool": '{"type":"tool_call","tool":"t","args":{},"confidence":true}',
            "confidence range": '{"type":"tool_call","tool":"t","args":{},"confidence":99}',
            "rationale type": '{"type":"tool_call","tool":"t","args":{},"rationale":1}',
            "code fence": '```json\n{"type":"finish","message":"m"}\n```',
            "oversized": '{"type":"finish","message":"' + "x" * 70_000 + '"}',
            "deep nesting": "[" * 100_000,
            "nesting that parses but is deeper than the limit": (
                '{"type":"tool_call","tool":"t","args":{"a":'
                + "[" * MAX_NESTING_DEPTH + "]" * MAX_NESTING_DEPTH + "}}"),
        }
        for name, raw in cases.items():
            with self.subTest(name):
                with self.assertRaises(MalformedAction):
                    parse_action(raw)

    def test_nesting_up_to_the_limit_is_accepted(self):
        depth = MAX_NESTING_DEPTH - 2  # the action object and args take two levels
        raw = ('{"type":"tool_call","tool":"t","args":{"a":'
               + "[" * depth + "]" * depth + "}}")
        self.assertIsInstance(parse_action(raw), ToolCall)

    def test_non_text_is_rejected(self):
        for value in (None, 1, {"type": "finish", "message": "m"}):
            with self.assertRaises(MalformedAction):
                parse_action(value)


class SandboxTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.sandbox = Sandbox(self.base / "box")

    def test_paths_inside_are_allowed(self):
        root = self.sandbox.root
        self.assertEqual(self.sandbox.resolve("a.txt"), root / "a.txt")
        self.assertEqual(self.sandbox.resolve("d/e/a.txt"), root / "d" / "e" / "a.txt")
        self.assertEqual(self.sandbox.resolve("d\\a.txt"), root / "d" / "a.txt")
        self.assertEqual(self.sandbox.resolve(".hidden"), root / ".hidden")

    def test_traversal_and_odd_paths_are_refused(self):
        cases = [
            "", "   ", ".", "..", "../x", "a/../../x", "a/..", "..\\x", "a\\..\\..\\x",
            "/etc/passwd", "\\windows\\system32", "\\\\server\\share\\x", "//server/share/x",
            "C:\\windows\\win.ini", "C:/windows/win.ini", "C:x", "file.txt:stream",
            "a\x00b", "CON", "nul.txt", "d/COM1", "LPT9.log", "x" * 300, "a. ", "dir./x", "conout$", "CONIN$", "conin$.txt",
        ]
        for path in cases:
            with self.subTest(path[:30]):
                with self.assertRaises(SandboxError):
                    self.sandbox.resolve(path)

    def test_symlink_out_of_the_sandbox_is_refused(self):
        outside = self.base / "outside.txt"
        outside.write_text("secret")
        link = self.sandbox.root / "link.txt"
        try:
            os.symlink(outside, link)
        except OSError:
            self.skipTest("this account cannot create symlinks")
        with self.assertRaises(SandboxError):
            self.sandbox.resolve("link.txt")

    def test_symlinked_directory_out_of_the_sandbox_is_refused(self):
        outside = self.base / "outside_dir"
        outside.mkdir()
        link = self.sandbox.root / "linkdir"
        try:
            os.symlink(outside, link, target_is_directory=True)
        except OSError:
            self.skipTest("this account cannot create symlinks")
        with self.assertRaises(SandboxError):
            self.sandbox.resolve("linkdir/new.txt")
