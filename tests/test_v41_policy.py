import unittest
from sciencepdf.pipeline.v4.policy import escalation

class PolicyTests(unittest.TestCase):
    def test_weak_signals_never_spend_requests(self):
        self.assertEqual(escalation([{'type':'native_anchor_missing','bbox':[1,2,3,4]}, {'type':'uncertainty'}]), (None,None))
    def test_prefer_local_evidence(self):
        hint={'type':'table_shape_mismatch','bbox':[1,2,3,4]}
        self.assertEqual(escalation([hint]), (None,hint))
    def test_structural_nonlocal(self):
        self.assertEqual(escalation([{'type':'formula_incomplete'}]), ('formula_incomplete',None))
    def test_bad_binding_prevents_escalation(self):
        self.assertEqual(escalation([{'type':'formula_incomplete'},{'type':'render_binding'}]),(None,None))
