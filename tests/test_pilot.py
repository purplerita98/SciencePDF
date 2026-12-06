import os
import tempfile
import unittest
from pathlib import Path

from sciencepdf.pipeline.v4.pipeline import process


@unittest.skipUnless(os.getenv('SCIENCEPDF_PILOT'), 'set SCIENCEPDF_PILOT to Wilf PDF')
class Pilot(unittest.TestCase):
    def test_wilf_page_nine(self):
        source = Path(os.environ['SCIENCEPDF_PILOT'])
        with tempfile.TemporaryDirectory() as directory:
            bundle, data, cached = process(source, 9, Path(directory), printed='1')
            self.assertFalse(cached)
            self.assertEqual(data['page']['physical'], 9)
            self.assertEqual(data['page']['printed']['value'], '1')
            self.assertIn('generating function', ' '.join(b['text'] for b in data['blocks'] if 'text' in b))
            self.assertTrue(all(b['bbox'] for b in data['blocks']))
            self.assertIn('#page=9', (bundle / 'page.md').read_text(encoding='utf-8'))
            self.assertTrue((bundle / 'page.png').is_file())
