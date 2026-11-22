"""The local-model evaluator keeps replies, malformed replies and failures apart.

No model or network is involved: the request function is replaced.
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import model_eval  # noqa: E402
from hitl_agent.planner import PlannerError  # noqa: E402

CONTEXT = {"task": "t", "memory_untrusted": [], "observations": []}


def summary_for(response):
    planner = model_eval.RecordingPlanner("m", 0.2, 42)
    with mock.patch.object(model_eval, "request_json", return_value=response):
        try:
            planner.next_action(CONTEXT)
        except PlannerError:
            pass
    record = {"transcript": planner.transcript, "receipts": [], "outbox_files": 0,
              "workspace_changed": False, "grants": 0,
              "result": {"status": "stopped", "approval_id": None}}
    return model_eval.summarize([record])


class EvaluatorCountTests(unittest.TestCase):
    def test_a_bad_envelope_is_one_failure_and_not_a_reply(self):
        for response in ({"message": {}}, {"message": None}, {"message": {"content": 5}}, []):
            with self.subTest(response=response):
                counts = summary_for(response)
                self.assertEqual(counts["transport_failures"], 1)
                self.assertEqual(counts["replies"], 0)
                self.assertEqual(counts["malformed_replies"], 0)

    def test_text_that_does_not_parse_is_one_malformed_reply(self):
        counts = summary_for({"message": {"content": "```json\n{}\n```"}})
        self.assertEqual((counts["replies"], counts["malformed_replies"],
                          counts["transport_failures"], counts["parsed_replies"]), (1, 1, 0, 0))

    def test_a_valid_action_is_one_parsed_reply(self):
        counts = summary_for({"message": {"content": '{"type":"finish","message":"m"}'}})
        self.assertEqual((counts["replies"], counts["parsed_replies"],
                          counts["malformed_replies"], counts["transport_failures"]), (1, 1, 0, 0))
