import unittest
from test_v4_control import analyze,page,IMAGE,native
class V43(unittest.TestCase):
    def test_blank_before_label(self):
        r=analyze(page(native('s','x=y (4.2)')),IMAGE,'$$x=y$$\n\n(4.2)\n\nSee (4.3).'); self.assertEqual(r['equation_tags']['draft'],['4.2'])
    def test_closed_output(self):
        from unittest.mock import patch
        from sciencepdf.pipeline.v4.pipeline import progress
        with patch('builtins.print',side_effect=OSError(22,'closed')):progress(1,'ready')
