import unittest
from sciencepdf.pipeline.v4.evidence47 import gate, label_fit, bind_span

class EvidenceTests(unittest.TestCase):
    def test_wrong_display(self):
        self.assertEqual(label_fit([r'\sum a_n x^n \pm \sum b_n x^n = c_n'], 'anx bnx = cnx (cn = akbn−k).'), 'conflict')
    def test_model_disagreement_is_not_voting(self):
        self.assertEqual(gate('operator',None,['↔','↔'],'→')['status'],'open')
    def test_visual_cannot_contradict_source_fit_silently(self):
        self.assertEqual(gate('label','fits',[],'x',geometry='conflict')['status'],'blocked')
    def test_repeat_span(self):
        with self.assertRaises(ValueError):bind_span('xx','x')
        self.assertEqual(bind_span('xx','x',1),[1,2])
    def test_layout(self):
        self.assertEqual(gate('table','fits',[],'x',layout_crossed=True)['status'],'blocked')
    def test_transcription_not_normalization(self):
        self.assertEqual(gate('operator','fits',[],'x',normalizes=True)['status'],'blocked')
    def test_human_gate_is_not_approval(self):
        self.assertEqual(gate('operator','fits',[],'x')['status'],'review_candidate')
