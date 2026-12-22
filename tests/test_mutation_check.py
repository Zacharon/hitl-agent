"""The mutation check can only run if each mutant still matches the code it changes.

Kept out of BEHAVIOUR_TESTS: it would fail on every mutant and count as a false kill.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import mutation_check  # noqa: E402


class MutationCheckTests(unittest.TestCase):
    def test_every_mutant_matches_exactly_one_place(self):
        self.assertEqual(mutation_check.stale_patterns(), [])

    def test_this_file_cannot_count_as_a_kill(self):
        self.assertNotIn("tests.test_mutation_check", mutation_check.BEHAVIOUR_TESTS)
