import unittest
from sciencepdf.pipeline.v4.pipeline import page_class


class H3PageClass(unittest.TestCase):
    def test_distinguishes_scan_figure_and_text_independently_of_ocr_route(self):
        page = {'page': {'route': 'ocr', 'bbox': [0, 0, 100, 100]}, 'blocks': []}
        ocr = {'kind': 'text', 'text': 'Caption', 'method': 'tesseract:tsv-line'}
        raster = {'kind': 'image_region', 'bbox': [10, 10, 90, 90]}
        for blocks, expected in [([ocr], 'abbildung'), ([ocr, raster], 'scan'),
                                 ([ocr, {**raster, 'bbox': [0, 0, 45, 45]}], 'abbildung'),
                                 ([ocr, {**ocr, 'method': 'pdfplumber:text-line'}], 'text')]:
            with self.subTest(expected=expected):
                self.assertEqual(page_class(dict(page, blocks=blocks), False), expected)
        self.assertEqual(page_class(page, True), 'leer')
