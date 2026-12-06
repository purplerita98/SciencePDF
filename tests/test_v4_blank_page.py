"""Leere Renderings duerfen nicht per Vision-OCR zu Text werden - belegte Seiten nicht verloren.

Regression zum Q2F-Fall: PDF-Seite 2 (nur `\\f`, zwei image_region-Bloecke, 7.432-Byte-PNG)
bekam 332 plausibel klingende Tokens von PepperOCR-VL. Die Kontrolle las dasselbe leere Bild
und "bestaetigte" sie. Der Import uebernahm `review_required` samt Text.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from sciencepdf.pipeline.v4 import pipeline as pl

ROOT = Path(__file__).resolve().parents[1]
BLANK = ROOT / 'ui-work/quality-q2f/review-runs/6bd42156694d431c9f6f72567b5bac55/p000002/source'
TEXT = ROOT / 'ui-work/quality-q2f/review-runs/6bd42156694d431c9f6f72567b5bac55/p000026/source'
SCAN_1 = ROOT / ('v4-work/ce9f8dc8b59ca3b10879d40a3c101f549d6dd5951defe09dba17c3eef2b97320/'
                 'dd58f54bcc99ad6485bf149d0db719ca1363bd73e9defd8db0baf5538902ea5c/p000016/source')
SCAN_2 = ROOT / ('v4-work/b43f26356ebeb8cefeb5dfa8e1ef15cbe3799f1687ad5438d4cfd886229b91f5/'
                 'dd58f54bcc99ad6485bf149d0db719ca1363bd73e9defd8db0baf5538902ea5c/p000010/source')


def page_data(folder):
    return json.loads((folder / 'page.json').read_text(encoding='utf8'))


class BlankPageTests(unittest.TestCase):
    def test_empty_render_is_blank(self):
        blank, ink = pl.blank_render(BLANK / 'page.png', page_data(BLANK))
        self.assertTrue(blank)
        self.assertEqual(ink['dark_pixels'], 0)

    def test_text_pages_are_not_blank(self):
        for folder in (TEXT,):
            blank, ink = pl.blank_render(folder / 'page.png', page_data(folder))
            self.assertFalse(blank, folder)
            self.assertGreater(ink['ratio'], 0.005)

    def test_scanned_text_pages_are_not_blank(self):
        for folder in (SCAN_1, SCAN_2):
            blank, ink = pl.blank_render(folder / 'page.png', page_data(folder))
            self.assertFalse(blank, folder)
            self.assertGreater(ink['ratio'], 0.01)

    def test_native_text_keeps_page_even_if_render_is_white(self):
        data = {'blocks': [{'kind': 'text', 'text': 'a + b = b + a'}]}
        blank, _ = pl.blank_render(BLANK / 'page.png', data)
        self.assertFalse(blank)

    def test_scan_safety_margin(self):
        # Echte Seiten liegen weit ueber der Leerseite: kein Grenzfall in Sicht.
        _, ink = pl.blank_render(TEXT / 'page.png', page_data(TEXT))
        self.assertGreater(ink['content_pixels'], 1000)
        _, blank_ink = pl.blank_render(BLANK / 'page.png', page_data(BLANK))
        self.assertGreater(ink['content_pixels'], blank_ink['content_pixels'] + 1000)

    # --- Regression 2.4: sichtbare hellgraue und sehr kleine Inhalte -------------
    def _page(self, draw):
        from PIL import Image, ImageDraw
        image = Image.new('RGB', (600, 800), 'white')
        draw(ImageDraw.Draw(image))
        tmp = tempfile.NamedTemporaryFile(suffix='.png', delete=False)
        tmp.close()
        image.save(tmp.name)
        self.addCleanup(lambda: os.unlink(tmp.name))
        return Path(tmp.name)

    def test_light_gray_content_is_not_blank(self):
        def draw(d):
            for y in range(100, 700, 24):
                d.rectangle([60, y, 540, y + 8], fill=(214, 214, 214))
        path = self._page(draw)
        blank, ink = pl.blank_render(path, {'blocks': []})
        self.assertFalse(blank)
        self.assertGreater(ink['content_pixels'], 1000)

    def test_tiny_mark_is_not_blank(self):
        def draw(d):
            d.rectangle([300, 400, 301, 401], fill='black')  # 2x2 Pixel
        path = self._page(draw)
        blank, ink = pl.blank_render(path, {'blocks': []})
        self.assertFalse(blank)
        self.assertEqual(ink['content_pixels'], 4)

    def test_uniform_page_is_blank(self):
        path = self._page(lambda d: None)
        blank, ink = pl.blank_render(path, {'blocks': []})
        self.assertTrue(blank)
        self.assertEqual(ink['content_pixels'], 0)

    def test_single_speck_is_content(self):
        # Nur ein eindeutig einfarbiges Rendering gilt als leer - ein fremdes Pixel ist Inhalt.
        def draw(d):
            d.point((300, 400), fill='black')
        path = self._page(draw)
        blank, ink = pl.blank_render(path, {'blocks': []})
        self.assertFalse(blank)
        self.assertEqual(ink['content_pixels'], 1)
        self.assertEqual(ink['unique_colors'], 2)

    def test_inverted_page_is_not_blank(self):
        from PIL import Image, ImageDraw
        image = Image.new('RGB', (600, 800), (128, 128, 128))
        d = ImageDraw.Draw(image)
        for y in range(100, 700, 24):
            d.rectangle([60, y, 540, y + 8], fill='white')
        tmp = tempfile.NamedTemporaryFile(suffix='.png', delete=False)
        tmp.close()
        image.save(tmp.name)
        self.addCleanup(lambda: os.unlink(tmp.name))
        blank, ink = pl.blank_render(Path(tmp.name), {'blocks': []})
        self.assertFalse(blank)
        self.assertEqual(ink['background'], 128)

    def test_blank_record_has_no_text_and_no_model_reply(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'draft'
            out.mkdir()
            blank, ink = pl.blank_render(BLANK / 'page.png', page_data(BLANK))
            pl.blank_record(out, BLANK / 'page.png', {}, {'id': 'stub'}, {'physical': 2}, ink)
            record = json.loads((out / 'record.json').read_text(encoding='utf8'))
            self.assertEqual(record['text'], '')
            self.assertTrue(record['success'])
            self.assertIsNone(record['reply'])
            self.assertEqual(record['outcome'], 'blank_page')
            self.assertEqual(record['ocr_skipped'], 'blank_page')
            self.assertEqual((out / 'page.md').read_bytes(), b'')

    def test_blank_page_never_calls_the_model(self):
        original = pl.record

        def boom(*args, **kwargs):
            raise AssertionError('OCR darf auf einer leeren Seite nicht laufen')

        pl.record = boom
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / 'draft'
                out.mkdir()
                blank, ink = pl.blank_render(BLANK / 'page.png', page_data(BLANK))
                pl.draft_step(out, BLANK / 'page.png', {}, {'id': 'stub'}, 1, {'physical': 2}, blank, ink)
                record = json.loads((out / 'record.json').read_text(encoding='utf8'))
                self.assertEqual(record['outcome'], 'blank_page')
        finally:
            pl.record = original

    def test_text_page_still_goes_to_the_model(self):
        original = pl.record
        calls = []

        def fake(out, image, config, server, pid, source):
            calls.append(source)
            (out / 'record.json').write_text(json.dumps({'text': 'x'}), encoding='utf8')

        pl.record = fake
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / 'draft'
                out.mkdir()
                blank, ink = pl.blank_render(BLANK / 'page.png', {'blocks': [{'kind': 'text', 'text': 'x'}]})
                pl.draft_step(out, BLANK / 'page.png', {}, {'id': 'stub'}, 1, {'physical': 2}, blank, ink)
                self.assertEqual(len(calls), 1)
        finally:
            pl.record = original


class PageClassTests(unittest.TestCase):
    """Seitenklassen (H3.1.2): text / scan / abbildung / leer aus vorhandenen Signalen."""

    def test_blank_page_is_leer(self):
        data = page_data(BLANK)
        blank, _ = pl.blank_render(BLANK / 'page.png', data)
        self.assertEqual(pl.page_class(data, blank), 'leer')

    def test_native_text_is_text(self):
        data = page_data(TEXT)
        blank, _ = pl.blank_render(TEXT / 'page.png', data)
        self.assertEqual(pl.page_class(data, blank), 'text')

    def test_ocr_route_is_scan(self):
        data = page_data(SCAN_1)
        blank, _ = pl.blank_render(SCAN_1 / 'page.png', data)
        self.assertEqual(data['page']['route'], 'ocr')
        self.assertEqual(pl.page_class(data, blank), 'scan')

    def test_native_without_text_is_abbildung(self):
        data = {'page': {'route': 'native'}, 'blocks': [{'kind': 'image_region'}, {'kind': 'image_region'}]}
        self.assertEqual(pl.page_class(data, False), 'abbildung')

    def test_ocr_route_alone_does_not_prove_scan(self):
            data = {'page': {'route': 'ocr'}, 'blocks': [{'kind': 'image_region'}]}
            self.assertEqual(pl.page_class(data, False), 'abbildung')

    def test_profile_counts_blocks(self):
        profile = pl.page_profile(page_data(TEXT))
        self.assertEqual(profile['route'], 'native')
        self.assertGreater(profile['text_blocks'], 20)
        self.assertEqual(profile['image_regions'], 2)

    def test_missing_route_falls_back(self):
        data = {'blocks': [{'kind': 'text', 'text': 'x'}]}
        self.assertEqual(pl.page_class(data, False), 'text')
        self.assertEqual(pl.page_profile(data)['route'], None)


if __name__ == '__main__':
    unittest.main()
