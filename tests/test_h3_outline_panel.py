"""Panel 'Gliederung (Dokument)' - statische Belege fuer Knopf, Abruf und Sprung."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V4 = ROOT / 'src' / 'sciencepdf' / 'pipeline' / 'v4'


class OutlinePanel(unittest.TestCase):
    def setUp(self):
        self.html = (V4 / 'q2f.html').read_text(encoding='utf-8')
        self.js = (V4 / 'page-review.js').read_text(encoding='utf-8')

    def test_toolbar_has_button_and_mount_point(self):
        self.assertIn('id="pr-outline-open"', self.html)
        self.assertIn('id="pr-outline-panel"', self.html)

    def test_panel_fetches_the_outline_and_renders_rows(self):
        self.assertIn("'/api/outline?'", self.js)
        self.assertIn('function prOutlineRender(', self.js)
        self.assertIn("'pr-outline-row", self.js)

    def test_a_row_jumps_to_its_page(self):
        self.assertIn('function prOutlineJump(', self.js)
        self.assertIn('prOutlineJump(', self.js.split('function prOutlineJump(')[0])

    def test_report_is_shown_next_to_the_tree(self):
        self.assertIn('pages_without_header', self.js)
        self.assertIn('report.duplicates', self.js)


if __name__ == '__main__':
    unittest.main()
