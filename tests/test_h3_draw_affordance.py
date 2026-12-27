"""Statische Belege für die Zeichen-Affordanz im Seitenreview.

Nutzerbefund: "selber regionen ziehen fehlt aber" - das Ziehen existiert, aber die Oberfläche
zeigte weder einen Einstieg noch den Speichern-Schritt (der Knopf war bis zum ersten Entwurf
versteckt). Diese Prüfungen halten den sichtbaren Weg fest.
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V4 = ROOT / 'src' / 'sciencepdf' / 'pipeline' / 'v4'


class DrawAffordance(unittest.TestCase):
    def setUp(self):
        self.html = (V4 / 'q2f.html').read_text(encoding='utf-8')
        self.js = (V4 / 'page-review.js').read_text(encoding='utf-8')

    def test_toolbar_offers_a_draw_button(self):
        self.assertIn('id="pr-draw"', self.html)
        self.assertIn('$(\'pr-draw\').onclick=', self.js)
        self.assertIn('function prArmDraw(', self.js)

    def test_draw_hint_exists_and_is_hidden_by_default(self):
        self.assertIn('id="pr-drawhint"', self.html)
        self.assertIn('id="pr-drawhint" hidden', self.html)

    def test_save_button_is_not_hidden_until_a_draft_exists(self):
        # Der Speichern-Knopf bleibt auf der aktiven Karte sichtbar (nur deaktiviert).
        self.assertNotIn("b.hidden=!prBoxes.has(unit.id)}", self.js)
        self.assertIn('b.hidden=!prBoxes.has(unit.id)&&unit.id!==prActive', self.js)

    def test_navigation_only_label_only_claims_multiple_parts_for_several_blocks(self):
        self.assertIn("c.ids.length>1?' · Hülle aus mehreren Teilen':' · abgeleitete Blockgeometrie ohne Textanker'", self.js)

    def test_freigeben_is_gated_until_region_is_confirmed(self):
        # Freigeben ist erst aktiv (und gruen), wenn eine Region existiert und der Knoten
        # bestaetigt (confirmed) ist. Der fruehere automatische Bestaetigen-Schritt beim
        # Freigeben ist entfernt; der Karten-Knopf bleibt bis dahin ausgegraut.
        self.assertNotIn("'Region bestätigt; Freigabe wird vorbereitet.'", self.js)
        self.assertIn("if(u.state!=='confirmed'||!prRegionOnly(u))return;", self.js)
        self.assertIn("prRegionOnly(unit)&&unit.state==='confirmed'", self.js)


if __name__ == '__main__':
    unittest.main()
