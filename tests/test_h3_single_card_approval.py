"""Einzel-Freigabe in der eigenen Karte: keine Mehrfach-Auswahl/Sammelprüfung mehr.

Die alte Gruppenreview ist entfernt; der Sammel-Dialog (bis 12 Einheiten über
Auswahl-Checkboxen) ist damit überflüssig. Jede Einheit wird über ihren
Karten-Knopf „Freigeben“ vorbereitet und im Dialog für genau diese Einheit
bestätigt; die Server-Route `/api/page-batch` bleibt unverändert.
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V4 = ROOT / 'src' / 'sciencepdf' / 'pipeline' / 'v4'


class SingleCardApproval(unittest.TestCase):
    def setUp(self):
        self.js = (V4 / 'page-review.js').read_text(encoding='utf-8')
        self.html = (V4 / 'q2f.html').read_text(encoding='utf-8')
        self.css = (V4 / 'page-review.css').read_text(encoding='utf-8')

    def test_no_collective_selection_surface(self):
        for token in ('prSelected', 'pr-checked', 'pr-batch', 'Für Freigabe auswählen',
                      'Auswahl persönlich freigeben', 'Höchstens zwölf'):
            self.assertNotIn(token, self.js, token)
            self.assertNotIn(token, self.css, token)
        self.assertNotIn('Auswahl persönlich freigeben', self.html)
        self.assertNotIn('.pr-select', self.css)

    def test_each_card_opens_its_own_confirmation(self):
        self.assertIn('function prOpenConfirm(', self.js)
        self.assertIn('prOpenConfirm(u)', self.js)
        self.assertIn('prConfirmUnit', self.js)
        self.assertNotIn("$('pr-batch')", self.js)

    def test_confirmation_dialog_is_singular(self):
        self.assertIn('Ich habe die Einheit und ihre markierte Originalregion persönlich geprüft.',
                      self.js)
        self.assertNotIn('jede aufgeführte Einheit', self.js + self.html)
        self.assertIn("'Freigeben','pr-freeze'", self.js)
        self.assertIn('id="pr-add"', self.html)

    def test_confirmation_lives_inside_the_card(self):
        # Vorlage open-webui/ideas/ui_card_zu_best_tigungsdialog.html: die Karte selbst
        # wechselt in die Bestaetigung (und in den Erfolgszustand) - kein separates Dialog-Element.
        self.assertNotIn('id="pr-dialog"', self.html)
        self.assertNotIn('pr-dialog-slot', self.html)
        self.assertNotIn('prDialog', self.js)
        for token in ('pr-card-main', 'pr-confirm-view', 'pr-success-view',
                      'panel-exit-up', 'panel-enter-down'):
            self.assertIn(token, self.js, token)
        self.assertIn('prCards.get(u.id)', self.js)
        self.assertIn('prShowConfirmSuccess(card)', self.js)
        for token in ('.pr-confirm-view', '.pr-success-view', '.panel-exit-up',
                      '.panel-enter-down', '@keyframes pr-draw-stroke'):
            self.assertIn(token, self.css, token)

    def test_freeze_button_is_grey_until_region_and_confirmed(self):
        # Freigeben ist erst aktiv (und gruen), wenn eine Region gespeichert/gezeichnet
        # UND der Knoten bestaetigt (confirmed) ist; vorher deaktiviert und ausgegraut.
        self.assertIn("prRegionOnly(unit)&&unit.state==='confirmed'", self.js)
        self.assertIn('b.disabled=!ready', self.js)
        self.assertIn("b.dataset.ready=ready?'true':'false'", self.js)
        self.assertIn('#pr-units .pr-freeze[data-ready="true"]{background:var(--sp-ok)', self.css)
        self.assertIn('#pr-units .pr-freeze[data-ready="false"]', self.css)
        self.assertNotIn('.pr-freeze[data-proof', self.css)


if __name__ == '__main__':
    unittest.main()
