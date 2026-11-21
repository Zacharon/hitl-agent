"""The written record: text damage that a rendered page would show a reader."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RECORDS = [ROOT / "README.md", ROOT / "DIRECTION.md",
           *sorted((ROOT / "reports").glob("*.md")), *sorted((ROOT / "docs").glob("*.md"))]

# UTF-8 punctuation that was decoded as Windows-1252 and saved again, and the
# Unicode replacement character.
DAMAGE = ("\u00e2\u20ac", "\u00c3\u00a2", "\u00c3\u00a9", "\ufffd")


class RecordTests(unittest.TestCase):
    def test_records_are_utf8_without_encoding_damage(self):
        self.assertGreaterEqual(len(RECORDS), 5)
        for path in RECORDS:
            with self.subTest(path.name):
                data = path.read_bytes()
                self.assertFalse(data.startswith(b"\xef\xbb\xbf"), "byte order mark")
                text = data.decode("utf-8")
                for marker in DAMAGE:
                    self.assertNotIn(marker, text)

    def test_goal_brief_keeps_the_punctuation_it_was_given_in(self):
        """DIRECTION section 1 says "verbatim", so its dashes must survive edits."""
        text = (ROOT / "DIRECTION.md").read_bytes().decode("utf-8")
        brief = text.split("## 1. Goal brief")[1].split("## 2. Decisions")[0]
        self.assertIn('agents-hitl \u2014 "An agent that does work', brief)
        self.assertIn("3\u20135 tools", brief)
