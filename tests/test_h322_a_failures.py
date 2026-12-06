"""Runde 4, Befund 3/5/9: stille Fehler, Render-Cache ohne Dokumentbindung, Testverlust.

Ein zweiter Leser, der nichts liefert, nennt den Grund. Ein PNG eines fremden Dokuments
wird nie als Beleg ausgeliefert. Und die in Runde 3 gelöschten test_h321-Fälle betrafen
nur eine tote Funktion — belegt, nicht behauptet.
"""
import copy
from contextlib import contextmanager
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from sciencepdf.pipeline.v4 import derivation, q2f, scan_geometry, source_candidates
from sciencepdf.pipeline.v4.review_engine import ReviewEngine
from sciencepdf.pipeline.v4.source_candidates import CandidatePage

RUNS = Path(__file__).resolve().parents[1] / 'ui-work/quality-q2f/review-runs'
DALEN = '43da163a76cf4ac19ec8cb724a701415'
FLETCHER = 'c39a787457fa4115b7793caff40b7048'
TABLES = '27562669f26145039c3c4b00a040576a'


def corpus_problem(run_id, page):
    path = RUNS / run_id / page / 'source/page.json'
    if not path.is_file():
        return f'Arbeitskopie fehlt: {path}'
    source = json.loads(path.read_bytes())
    original = Path(source['document']['path'])
    if not original.is_file():
        return f'Lokales Original fehlt: {original}'
    return None


def need_corpus(run_id, page):
    problem = corpus_problem(run_id, page)
    if problem is None:
        return
    print(f'\nH322a-SKIP-GRUND: {problem}')
    if os.environ.get('H322_REQUIRE_CORPUS') == '1':
        raise AssertionError(problem)
    raise unittest.SkipTest(problem)


def sample(run_id, page):
    need_corpus(run_id, page)
    run = RUNS / run_id
    return run, json.loads((run / page / 'source/page.json').read_bytes())


class NativeUnreadable(unittest.TestCase):
    """Befund 3: eine OSError wird als Typ geloggt, nicht mit dem absoluten PDF-Pfad."""

    def setUp(self):
        source_candidates.clear_caches()
        derivation.clear_native_cache()
        self.run_dir, self.source = sample(DALEN, 'p000041')
        self.view, _, self.control = ReviewEngine(self.run_dir).knowledge_snapshot('p000041')

    def test_unreadable_native_page_names_its_reason_not_the_path(self):
        page = CandidatePage(self.view, self.control, self.source)
        path = self.source['document']['path']
        with patch.object(CandidatePage, 'native', side_effect=OSError(f'{path}: Zugriff verweigert')):
            with self.assertLogs('sciencepdf.pipeline.v4.source_candidates', level='WARNING') as logs:
                self.assertEqual(page.math_layouts, {})
        text = '\n'.join(record.getMessage() for record in logs.records)
        self.assertIn('native_unreadable', text)
        self.assertIn('OSError', text)
        self.assertNotIn(path, text)
        self.assertNotIn('.pdf', text)
        self.assertEqual(page.evidence_reason, 'native_unreadable')
        self.assertEqual(page.open_reason('d0069'), 'native_unreadable')


class RenderUnavailable(unittest.TestCase):
    """Befund 3: ein unlesbares Graustufenbild ist ein gemeldeter Grund, kein None."""

    def setUp(self):
        scan_geometry.clear_caches()
        source_candidates.clear_caches()
        self.run_dir, self.source = sample(FLETCHER, 'p000042')
        self.view, _, self.control = ReviewEngine(self.run_dir).knowledge_snapshot('p000042')

    def test_gray_image_reports_its_reason(self):
        self.assertEqual(scan_geometry.gray_image(None, [10, 10]), (None, 'render_unavailable'))
        self.assertEqual(scan_geometry.gray_image(b'kein PNG', [10, 10]), (None, 'render_unavailable'))
        image, reason = scan_geometry.gray_image(CandidatePage(self.view, self.control,
                                                               self.source).rendered,
                                                 self.source['page']['render']['size_px'])
        self.assertIsNone(reason)
        self.assertEqual(image.size, tuple(self.source['page']['render']['size_px']))

    def test_unreadable_render_is_open_on_the_page(self):
        page = CandidatePage(self.view, self.control, self.source)
        with patch.object(scan_geometry.Image, 'open', side_effect=OSError('kein Bild')):
            with self.assertLogs('sciencepdf.pipeline.v4.source_candidates', level='WARNING') as logs:
                self.assertIsNone(page.scan_image)
        self.assertEqual(page.evidence_reason, 'render_unavailable')
        self.assertEqual(page.open_reason('d0038'), 'render_unavailable')
        self.assertIn('render_unavailable', '\n'.join(r.getMessage() for r in logs.records))


class OcrConfigMismatch(unittest.TestCase):
    """Befund 3: ein anderer Render-DPI als im Import ist ein offener OCR-Fehler."""

    def setUp(self):
        scan_geometry.clear_caches()
        source_candidates.clear_caches()
        self.run_dir, self.source = sample(FLETCHER, 'p000042')
        self.view, _, self.control = ReviewEngine(self.run_dir).knowledge_snapshot('p000042')

    def test_dpi_mismatch_is_not_silent(self):
        source = copy.deepcopy(self.source)
        source['config']['dpi'] = 300
        page = CandidatePage(self.view, self.control, source)
        with self.assertLogs('sciencepdf.pipeline.v4.source_candidates', level='WARNING') as logs:
            rows = page.candidates('d0038')
        self.assertNotIn('tesseract:tsv-word', [s['method'] for c in rows for s in c['segments']])
        self.assertEqual(page.evidence_reason, 'ocr_failed')
        self.assertEqual(page.open_reason('d0038'), 'ocr_failed')
        self.assertIn('ocr_failed', '\n'.join(r.getMessage() for r in logs.records))


class RenderBinding(unittest.TestCase):
    """Befund 5: der Render-Cache kennt die Dokumentidentität, nicht nur den PNG-Hash."""

    def setUp(self):
        scan_geometry.clear_caches()

    def test_fremdes_page_json_bekommt_kein_fremdes_png(self):
        run, fletcher = sample(FLETCHER, 'p000042')
        view, _, control = ReviewEngine(run).knowledge_snapshot('p000042')
        own, reason = CandidatePage(view, control, fletcher).render_evidence
        self.assertTrue(own)
        self.assertIsNone(reason)
        _, dalen = sample(DALEN, 'p000041')
        dalen_pdf = Path(dalen['document']['path'])

        @contextmanager
        def foreign():
            with dalen_pdf.open('rb') as stream:
                yield stream

        render = fletcher['page']['render']
        data, reason = scan_geometry.bound_render(
            foreign, fletcher['page']['physical'],
            render['size_px'], dalen['document']['sha256'], render['sha256'], render,
            fletcher['config']['poppler_sha256'])
        self.assertIsNone(data, 'das PNG des Fletcher-Dokuments darf nicht als Dalen-Beleg gelten')
        self.assertEqual(reason, 'render_unavailable')


class TableOrder(unittest.TestCase):
    """Befund 9: die Tabellen-Sortierung aus q2f.compare bleibt festgehalten (ohne q2f-Änderung)."""

    def test_table_candidates_are_ordered_by_rank_then_score(self):
        need_corpus(TABLES, 'p000024')
        rows = q2f.compare(str(RUNS / TABLES), 'p000024', 'd0010')['candidates']
        self.assertGreater(len(rows), 3)
        self.assertLessEqual(len(rows), 7)
        self.assertTrue(all(c['basis'] == 'table_cells' and c['rank'] == 1 for c in rows))
        scores = [c['score'] for c in rows]
        self.assertEqual(scores, sorted(scores, reverse=True))
        # Equal scores fall back to the documented deterministic tie-break.
        ties = [(s, c['ids']) for c, s in zip(rows, scores)]
        for left, right in zip(ties, ties[1:]):
            if left[0] == right[0]:
                self.assertLess(left[1], right[1])


class RemovedH321Cases(unittest.TestCase):
    """Befund 9: die gelöschten test_h321-Fälle betrafen nur eine tote Funktion."""

    def test_deleted_cases_only_covered_the_dead_helper(self):
        origin = Path(__file__).resolve().parents[1] / 'v4-work/a3-probe/test_h321.orig.py'
        need = Path(__file__).resolve().parents[1] / 'v4-work/a3-probe/q2f.orig.py'
        if not origin.is_file() or not need.is_file():
            print(f'\nH322a-SKIP-GRUND: Vergleichsstand fehlt: {origin}')
            raise unittest.SkipTest('Vergleichsstand fehlt')

        def cases(source):
            found = {}
            for chunk in source.split('def test')[1:]:
                found[chunk.split('(', 1)[0].strip()] = 'def test' + chunk
            return found

        # Verglichen werden die Fallnamen, nicht der Wortlaut: ein nachgezogener
        # Fall (gleicher Name, geaenderte Erwartung) ist keine Loeschung. Was
        # fehlt, muss den toten Helfer geprueft haben - sonst faellt die Probe.
        old, new = cases(origin.read_text(encoding='utf8')), cases(
            (Path(__file__).resolve().parent / 'test_h321.py').read_text(encoding='utf8'))
        removed = set(old) - set(new)
        self.assertTrue(removed)
        for name in removed:
            self.assertIn('_plausible_text_box', old[name])
        # The helper was dead in the same revision: one definition, no caller anywhere.
        source = need.read_text(encoding='utf8')
        self.assertEqual(source.count('_plausible_text_box'), 1)  # the def, no call
        self.assertFalse(hasattr(q2f, '_plausible_text_box'))


if __name__ == '__main__':
    unittest.main()
