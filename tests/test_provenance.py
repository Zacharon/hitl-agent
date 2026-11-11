import unittest
from types import SimpleNamespace
from hitl_agent.provenance import approval_provenance

class ProvenanceTests(unittest.TestCase):
    def test_snapshot_sources_are_escaped_and_never_claim_causality(self):
        snapshot={'task':'send hello','memory_untrusted':[{'value':'hello'}], 'observations':[{'kind':'result','output':'hello\u001b[2J'}]}
        class Store:
            def observations(self, run):
                return [{'kind':'model_output','input_snapshot':snapshot}]
        text=approval_provenance(Store(),SimpleNamespace(run_id='r',args={'body':'hello'}))
        for label in ('user input','stored note','tool output','model text','unknown','\\u001b'):
            self.assertIn(label,text)
        self.assertNotIn('\u001b',text)

    def test_legacy_sources_are_explicitly_unavailable(self):
        class Store:
            def observations(self, run): return []
        self.assertIn('unavailable',approval_provenance(Store(),SimpleNamespace(run_id='r')))
