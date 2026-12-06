"""H3.2.2 Abnahmeblocker P1 (30.11.2026): Journalintegritaet, Zustandskette, Legacy-Replay.

Abnahmebefunde (`.hermes/plans/2026-11-30-h322-abnahme.md`, Zeilen zur P1-Matrix):
  A) Der Schreiber kennzeichnet `confirm`/`revoke` als menschlich; der Replay
     erwartet fuer strukturell geaenderte Gruppen das Gegenteil. Ein committetes
     Ereignis darf das Folgelesen nicht blockieren.
  B) Der Commit prueft nur den bisherigen Replaystand, nicht den ergaenzten.
  C) `_advance` uebernimmt bei Altgruppen den behaupteten Vorzustand.
  D) `legacy_state` schaut ueber das Praefix hinaus (`history[index+1:]`).
  E) Die aeussere Batch-Kette wird beim Replay nicht geprueft.

Alle Proben laufen auf Temp-Kopien importierter Arbeitskopien. Keine Live-Daten.
"""
import json
import unittest
from unittest import mock

try:
    from tests.test_h322_b_r2 import DALEN, P42
    from tests.test_h322_b_r4 import ACTOR, DRAWN, Probe
except ImportError:
    from test_h322_b_r2 import DALEN, P42
    from test_h322_b_r4 import ACTOR, DRAWN, Probe

from sciencepdf.pipeline.v4 import web
from sciencepdf.pipeline.v4.review_engine import ReviewEngine

DROP = ('schema', 'cause', 'transitions', 'previous_state', 'state_after',
        'transition', 'state_scope')


class BlockerProbe(Probe):
    def files(self):
        return sorted((self.runs[DALEN] / 'review' / P42).glob('*.json'))

    def read_view(self):
        """Frische Projektion (kein Cache): Replay ueber das ganze Journal."""
        return ReviewEngine(self.runs[DALEN]).view(P42)

    def rewrite_legacy(self, index):
        """Ereignis `index` zum Altformat machen und alle Bindungen neu rechnen."""
        files = self.files()
        events = [json.loads(p.read_text(encoding='utf8')) for p in files]
        for field in DROP:
            events[index].pop(field, None)
        self.rebind(files, events)

    def rewrite(self, index, **changes):
        """Ein Journalereignis direkt am Datenträger umschreiben (Manipulation)."""
        files = self.files()
        events = [json.loads(p.read_text(encoding='utf8')) for p in files]
        events[index].update(changes)
        self.rebind(files, events)

    @staticmethod
    def rebind(files, events):
        """Praefix-Bindungen neu rechnen - nur dort, wo das Feld schon existiert.

        Altereignisse ohne `review_sha256` bleiben unveraendert; sonst aenderte
        der Helfer den Praefix und brach die Bindung eines Batch-Items.
        """
        for position, event in enumerate(events):
            if 'review_sha256' in event:
                event['review_sha256'] = web._sha(web._json(events[:position]))
            files[position].write_bytes(web._json(event))


class CommittedEventsReplay(BlockerProbe):
    """Befund A/B: ein erfolgreich gemeldeter Commit muss replaybar sein."""

    def test_revoke_of_structurally_changed_group_replays_after_commit(self):
        self.add_page(DALEN, P42)
        engine = self.engine()
        text = next(n['text'] for n in engine.view(P42)['nodes'] if n['id'] == 'd0008')
        engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'classify_unit',
                                      role='remark', level=None, target='', text=text))
        engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'correct', text=text + ' [alt]'))
        engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'revoke', reason='Pruefung'))
        group = next(g for g in self.read_view()['groups'] if g['id'] == 'd0008')
        self.assertEqual(group['state'], 'revoked')

    def test_confirm_of_structurally_changed_group_replays_after_commit(self):
        self.add_page(DALEN, P42)
        engine = self.engine()
        text = next(n['text'] for n in engine.view(P42)['nodes'] if n['id'] == 'd0008')
        engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'classify_unit',
                                      role='remark', level=None, target='', text=text))
        engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'map', bbox=DRAWN,
                                      reason='Vorschlag'))
        engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'confirm'))
        group = next(g for g in self.read_view()['groups'] if g['id'] == 'd0008')
        self.assertEqual(group['state'], 'confirmed')

    def test_commit_is_refused_when_candidate_does_not_replay(self):
        """Der Commit replayt den ergaenzten Stand; scheitert er, wird nichts veroeffentlicht."""
        self.add_page(DALEN, P42)
        engine = self.engine()
        text = next(n['text'] for n in engine.view(P42)['nodes'] if n['id'] == 'd0008')
        engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'classify_unit',
                                      role='remark', level=None, target='', text=text))
        before = len(self.files())
        original = web._Projection._journal_state

        def refuse_candidate(projection, event, index):
            if index >= before:
                raise ValueError('erzwungener Kandidatenfehler')
            return original(projection, event, index)

        with mock.patch.object(web._Projection, '_journal_state', refuse_candidate):
            with self.assertRaises(web._Problem) as caught:
                engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'correct',
                                              text=text + ' [alt]'))
        self.assertEqual(caught.exception.status, 422)
        self.assertEqual(len(self.files()), before, 'kein Teil-Commit')


class LegacyChain(BlockerProbe):
    """Befund C/D: Altgruppen-Vorzustand aus dem Altbestand ableiten, nie behaupten."""

    def legacy_map_then(self, action, **extra):
        """Eigene Map-Aktion ins Altformat ziehen; liefert deren Journalindex.

        Das kopierte Fixture enthaelt bereits Altereignisse. Der Index wird daher
        nach `add_page` gemessen, nicht als feste 0.
        """
        self.add_page(DALEN, P42)
        engine = self.engine()
        start = len(self.files())
        engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'map', bbox=DRAWN,
                                      reason='Altjournal: Region'))
        engine.act(P42, self.act_args(engine.view(P42), 'd0008', action, **extra))
        self.rewrite_legacy(start)
        return start

    def test_honest_legacy_map_then_confirm_still_replays(self):
        """Gegenprobe: der Altzustand `proposed` ist aus dem Praefix abgeleitet."""
        self.legacy_map_then('confirm')
        group = next(g for g in self.read_view()['groups'] if g['id'] == 'd0008')
        self.assertEqual(group['state'], 'confirmed')

    def test_forged_legacy_predecessor_is_rejected(self):
        """Der Reader darf den behaupteten `previous_state` nicht gegen den Altzustand gelten lassen."""
        start = self.legacy_map_then('map', bbox=DRAWN, reason='Vorschlag erneut')
        self.rewrite(start + 1, previous_state='pending', transitions=['proposed'], state_after='proposed')
        with self.assertRaises(web._Integrity):
            self.read_view()

    def test_legacy_state_ignores_events_after_the_probed_position(self):
        """`legacy_state(group, before=i)` darf spaetere Ereignisse nicht sehen."""
        start = self.legacy_map_then('confirm')
        projection = ReviewEngine(self.runs[DALEN])._snapshot(P42)[2]
        self.assertEqual(projection.legacy_state('d0008', start + 1), 'proposed')


class BatchChain(BlockerProbe):
    """Befund E: der aeussere Batch-Zustand wird wie die Einzelschritte geprueft."""

    def batch_event(self):
        self.add_page(DALEN, P42)
        engine = self.engine(DALEN)
        unit = dict(self.unit(P42, 'd0008', DRAWN), claim=self.claim(P42, 'd0008', DRAWN))
        engine.batch(P42, ACTOR, True, [unit], region_offers=self.offers())
        events = [json.loads(p.read_text(encoding='utf8')) for p in self.files()]
        self.assertEqual(events[-1]['engine'], 'review-page-batch-1')
        self.assertEqual(events[-1]['state_after'], 'approved')
        return events[-1]

    def test_forged_batch_outer_state_is_rejected(self):
        self.batch_event()
        self.rewrite(len(self.files()) - 1, state_after='confirmed')
        with self.assertRaises(web._Integrity):
            self.read_view()

    def test_honest_batch_still_replays(self):
        self.batch_event()
        group = next(g for g in self.read_view()['groups'] if g['id'] == 'd0008')
        self.assertEqual(group['state'], 'approved')


if __name__ == '__main__':
    unittest.main()
