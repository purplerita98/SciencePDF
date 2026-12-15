"""P1c: a regional approval needs an attested origin; legacy journals stay readable.

Der Zweischritt ``map`` (unbelegt, ``drawn``) -> ``confirm`` -> ``map_approve`` (bzw.
``/api/page-batch`` mit ``stored_region``) bucht keine Freigabe mehr. Geprueft wird die
Schreibentscheidung selbst: ``check_confirmation`` ist die eine Stelle, die jeder
Schreibpfad aufruft (``review_gate.py``, aufgerufen aus ``review_engine._prepare`` fuer
``map``/``map_approve``). Wirft sie, erreicht der Aufrufer ``_publish`` nicht - es
entsteht kein ``approved``-Ereignis.

Die Datei ist absichtlich fixturefrei - sie liest keine nicht versionierten
Arbeitsverzeichnisse - und laeuft damit auch auf einem frischen Checkout und in der
Ubuntu-CI.
"""
import unittest

from sciencepdf.pipeline.v4 import web
from sciencepdf.pipeline.v4.knowledge_store import classify
from sciencepdf.pipeline.v4.review_gate import (ATTESTED_ORIGINS, check_confirmation,
                                                check_origin)

BOX = [10, 10, 50, 50]
# Genau der Zustand, den der Zweischritt hinterlaesst: `confirmed` mit gebuchter Box,
# Herkunft aus der gespeicherten Quelle (`drawn`, also unbelegt).
STORED_GROUP = {'id': 'd1', 'state': 'confirmed',
                'source': {'bbox': BOX, 'region_origin': 'drawn'}}


class RegionApprovalNeedsAttestation(unittest.TestCase):
    def test_only_attested_origins_may_approve(self):
        self.assertEqual(ATTESTED_ORIGINS, ('drawn_attested', 'candidate'))
        for origin in ATTESTED_ORIGINS:
            self.assertTrue(check_origin(origin, 'map_approve'), origin)
        for origin in ('drawn', 'offered'):
            with self.assertRaises(web._Problem) as caught:
                check_origin(origin, 'map_approve')
            self.assertEqual(caught.exception.status, 422, origin)

    def test_drawn_stays_a_proposal(self):
        self.assertTrue(check_origin('drawn', 'map'))
        with self.assertRaises(web._Problem) as caught:
            check_origin('drawn', 'map_approve')
        self.assertEqual(caught.exception.status, 422)
        self.assertIn('Vorschau-Beleg', str(caught.exception))

    def test_two_step_bypass_is_rejected(self):
        # confirmed + exakt die gebuchte Box war die Vorbedingung des alten Bypasses.
        with self.assertRaises(web._Problem) as caught:
            check_confirmation(STORED_GROUP, 'map_approve', bbox=BOX, origin='drawn',
                               region=True)
        self.assertEqual(caught.exception.status, 422)
        # Dieselbe Freigabe mit attestierter Herkunft bleibt erlaubt.
        self.assertEqual(check_confirmation(STORED_GROUP, 'map_approve', bbox=BOX,
                                            origin='drawn_attested', region=True)[-1], 'approved')
        self.assertEqual(check_confirmation({'id': 'd2', 'state': 'confirmed'},
                                            'map_approve', bbox=BOX, origin='candidate',
                                            region=True)[-1], 'approved')

    def test_rejection_leaves_the_state_untouched(self):
        # Die Entscheidung wirft, bevor irgendetwas journalisiert wird; der Zustand
        # der Gruppe bleibt `confirmed`, es gibt kein `approved`.
        group = {'id': 'd1', 'state': 'confirmed',
                 'source': {'bbox': BOX, 'region_origin': 'drawn'}}
        with self.assertRaises(web._Problem):
            check_confirmation(group, 'map_approve', bbox=BOX, origin='drawn', region=True)
        self.assertEqual(group['state'], 'confirmed')


class ProposalBooksAnIndependentDrawing(unittest.TestCase):
    """`map` bucht einen Vorschlag - und der belegt nichts.

    Grenze: die Huelle/Teilbox ist kein Freigabebeleg, deshalb bleibt
    `map_approve` fuer eine gezeichnete Naehe gesperrt. Ein *Vorschlag* dagegen
    entsteht aus einer eigenen Zeichnung am Original und muss auch dann buchbar
    sein, wenn die Hand wenige Pixel neben der angebotenen Geometrie landet -
    sonst ist eine einzeilige Einheit ohne unabhaengige Zeichnung nie speicherbar.
    """

    HULL = [100, 100, 400, 140]
    NEAR = [101, 100, 401, 140]

    def test_map_books_a_drawn_box_near_the_offer(self):
        chain = check_confirmation({'id': 'd1', 'state': 'pending'}, 'map', bbox=self.NEAR,
                                   origin='drawn', offered=[self.HULL], region=True)
        self.assertEqual(chain[-1], 'proposed')

    def test_map_books_a_drawn_box_identical_to_the_offer(self):
        chain = check_confirmation({'id': 'd1', 'state': 'pending'}, 'map', bbox=self.HULL,
                                   origin='drawn', offered=[self.HULL], region=True)
        self.assertEqual(chain[-1], 'proposed')

    def test_map_approve_still_refuses_the_same_boxes(self):
        # Eine Freigabe bleibt gesperrt - unabhaengig davon, wie nah die Box am Angebot liegt.
        for box in (self.NEAR, self.HULL):
            with self.assertRaises(web._Problem) as caught:
                check_confirmation({'id': 'd1', 'state': 'pending'}, 'map_approve', bbox=box,
                                   origin='drawn', offered=[self.HULL], region=True)
            self.assertIn(caught.exception.status, (409, 422), box)

    def test_map_without_offers_still_counts_as_proposal(self):
        chain = check_confirmation({'id': 'd1', 'state': 'pending'}, 'map', bbox=self.NEAR,
                                   origin='drawn', offered=None, region=True)
        self.assertEqual(chain[-1], 'proposed')


class LegacyJournalStaysReadable(unittest.TestCase):
    def test_unattested_region_never_exports_as_verified_region(self):
        legacy = {'id': 'd1', 'state': 'approved',
                  'source': {'status': 'manual_region', 'bbox': BOX,
                             'attestation': 'unattested_region',
                             'region_origin': 'drawn', 'region_attested': False}}
        self.assertEqual(classify(legacy, set()), 'verified_no_region')

    def test_attested_history_keeps_verified_region(self):
        attested = {'id': 'd1', 'state': 'approved',
                    'source': {'status': 'manual_region', 'bbox': BOX,
                               'attestation': 'preview_claim',
                               'region_origin': 'drawn_attested', 'region_attested': True}}
        self.assertEqual(classify(attested, set()), 'verified_region')
