import io
import json
from pathlib import Path
import unittest

from PIL import Image, ImageDraw

from legacy.v33.sciencepdf_v33.scan import detect_scan


def _png(image):
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def _page():
    image = Image.new("L", (640, 840), 248)
    draw = ImageDraw.Draw(image)
    for y in (*range(70, 210, 26), *range(550, 730, 26)):
        for x in range(64, 570, 24):
            draw.rectangle((x, y, x + 12, y + 11), fill=70)
    return image, draw


def _truth_table(draw, x, y):
    draw.line((x, y + 25, x + 108, y + 25), fill=65, width=2)
    draw.line((x + 60, y, x + 60, y + 100), fill=65, width=2)
    for dy in (5, 36, 57, 78):
        for dx in (12, 42, 81):
            draw.text((x + dx, y + dy), "T", fill=0)


class ScanTests(unittest.TestCase):
    def test_open_tables_side_by_side_have_no_inferred_cells(self):
        image, draw = _page()
        _truth_table(draw, 176, 280)
        _truth_table(draw, 353, 280)
        payload = _png(image)
        regions = detect_scan(payload)
        self.assertEqual(regions, detect_scan(payload))
        self.assertEqual([r["kind"] for r in regions], ["table", "table"])
        for region, x in zip(regions, (176, 353)):
            self.assertEqual(set(region), {"kind", "bbox", "warnings"})
            self.assertIsInstance(region["warnings"], list)
            x0, y0, x1, y1 = region["bbox"]
            self.assertTrue(all(type(v) is int for v in region["bbox"]))
            self.assertTrue(x - 8 <= x0 <= x < x + 108 < x1 <= x + 117)
            self.assertTrue(270 <= y0 <= 280 < 380 < y1 <= 391)

    def test_closed_grid_and_blank_page(self):
        image, draw = _page()
        self.assertEqual(detect_scan(_png(Image.new("L", image.size, 250))), [])
        for x in (196, 260, 324, 388):
            draw.line((x, 282, x, 402), fill=60, width=2)
        for y in (282, 312, 342, 372, 402):
            draw.line((196, y, 388, y), fill=60, width=2)
        for y in (290, 320, 350, 380):
            draw.text((220, y), "1", fill=0)
            draw.text((350, y), "2", fill=0)
        regions = detect_scan(_png(image))
        self.assertEqual([r["kind"] for r in regions], ["table"])
        x0, y0, x1, y1 = regions[0]["bbox"]
        self.assertTrue(189 <= x0 <= 196 and 275 <= y0 <= 282)
        self.assertTrue(388 < x1 <= 396 and 402 < y1 <= 410)

    def test_display_with_fraction_separate_from_table_and_prose(self):
        image, draw = _page()
        _truth_table(draw, 260, 275)
        draw.text((316, 436), "2", fill=0)
        draw.line((308, 451, 331, 451), fill=20, width=2)
        draw.text((315, 456), "3", fill=0)
        regions = detect_scan(_png(image))
        self.assertEqual([r["kind"] for r in regions], ["table", "display"])
        x0, y0, x1, y1 = regions[-1]["bbox"]
        self.assertTrue(295 <= x0 <= 308 < 331 < x1 <= 345)
        self.assertTrue(425 <= y0 <= 440 and 463 <= y1 <= 475)

    def test_dark_shaded_band_does_not_create_table_from_background_streaks(self):
        image, draw = _page()
        draw.rectangle((150, 265, 490, 402), fill=213)
        draw.line((224, 315, 380, 315), fill=198, width=2)
        draw.line((300, 275, 300, 385), fill=195, width=2)
        for y in range(275, 385, 7):
            for x in range(225, 380, 7):
                if not 297 <= x <= 303 and not 308 <= y <= 322:
                    draw.rectangle((x, y, x + 4, y + 4), fill=196)
        for y in (287, 330, 359):
            for x in (247, 326):
                draw.text((x, y), "P", fill=0)
        self.assertEqual(detect_scan(_png(image)), [])

    def test_centered_single_line_equation_not_indented_word_list(self):
        image, draw = _page()
        draw.text((289, 332), "x", fill=0)
        draw.text((333, 332), "2", fill=0)
        for y in (336, 340):
            draw.line((308, y, 320, y), fill=30, width=1)
        for x in (243, 263, 283, 303, 323, 343, 363):
            draw.text((x, 452), "A", fill=0)
        regions = detect_scan(_png(image))
        self.assertEqual([r["kind"] for r in regions], ["display"])
        self.assertTrue(324 < regions[0]["bbox"][1] < 343)

    def test_section_rule_unruled_columns_and_frame_are_not_tables(self):
        image, draw = _page()
        draw.line((64, 290, 572, 290), fill=20, width=2)
        draw.rectangle((64, 290, 572, 328), outline=30, width=2)
        draw.line((4, 0, 4, 839), fill=50, width=3)
        for y in (355, 380, 405):
            for x in (94, 132, 370, 410):
                draw.text((x, y), "ABC", fill=0)
        self.assertEqual(detect_scan(_png(image)), [])


class FletcherScanTests(unittest.TestCase):
    def test_frozen_fletcher_regions(self):
        root = Path(__file__).resolve().parents[1]
        run = root / "benchmark_v32" / "run1"
        if not run.is_dir():
            self.skipTest("frozen benchmark not present")
        # Approximate visual reference from the original PNGs; captions excluded.
        references = {
            16: [(445, 1494, 671, 1665), (742, 1495, 968, 1666), (1039, 1496, 1158, 1602)],
            17: [],
            18: [(446, 1357, 673, 1529), (744, 1358, 971, 1530)],
            19: [],
            20: [(453, 729, 793, 901)],
            21: [],
        }
        for page, expected in references.items():
            with self.subTest(page=page):
                meta = json.loads((run / f"F{page}" / "page.json").read_text(encoding="utf-8"))
                bundle = root.joinpath(*meta["bundle"].replace("\\", "/").split("/"))
                regions = detect_scan((bundle / "page.png").read_bytes())
                self.assertEqual([r["kind"] for r in regions], ["table"] * len(expected))
                actual = sorted((r["bbox"] for r in regions), key=lambda b: b[0])
                for (x, y, r, b), (a, c, d, e) in zip(actual, expected):
                    overlap = max(0, min(r, d) - max(x, a)) * max(0, min(b, e) - max(y, c))
                    union = (r - x) * (b - y) + (d - a) * (e - c) - overlap
                    self.assertGreater(overlap / union, .85)


if __name__ == "__main__":
    unittest.main()
