"""Eine einzige Gliederungsbearbeitung - in der Karte, Struktur statt Inhalt.

Nutzerbefund: Gliederung liess sich auf zwei Wegen bearbeiten (Kartenfeld und Dialog im
Drei-Punkte-Menue), und im Dialog war der Einheitstext editierbar. Diese Pruefungen halten
den einen Weg fest: Formular in der Karte, ein Schreibvorgang pro Speichern, kein Inhaltsfeld.
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V4 = ROOT / 'src' / 'sciencepdf' / 'pipeline' / 'v4'


class SingleOutlinePath(unittest.TestCase):
    def setUp(self):
        self.js = (V4 / 'page-review.js').read_text(encoding='utf-8')
        start = self.js.index('function prClassifyForm(')
        end = self.js.index('function prCandidatePanel(', start)
        self.panel = self.js[start:end]

    def test_menu_has_no_second_outline_editor(self):
        self.assertNotIn("button('Gliederung',()=>editorPanel(card,u,'classify_unit'))", self.js)
        self.assertEqual(self.js.count("editorPanel(card,u,'classify_unit')"), 0)

    def test_card_editor_saves_explicitly_and_can_reset(self):
        self.assertIn("'Gliederung speichern'", self.panel)
        self.assertIn("'Zurücksetzen'", self.panel)
        # Auswahl/Elternwechsel schreiben erst beim Speichern.
        self.assertIn("save.onclick=()=>{", self.panel)
        self.assertIn("return changeUnit(u,'classify_unit',spec(),pane);", self.panel)

    def test_card_editor_cannot_edit_the_unit_content(self):
        self.assertNotIn('textarea', self.panel.lower())
        self.assertNotIn('contenteditable', self.panel.lower())
        self.assertNotIn('draft.text', self.panel)
        self.assertNotIn('draft.target', self.panel)

    def test_card_editor_writes_once_per_save(self):
        self.assertEqual(self.panel.count("'classify_unit'"), 1)


if __name__ == '__main__':
    unittest.main()
