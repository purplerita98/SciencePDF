"""Regression: eine gezeichnete Region darf die angebotene Hülle umschließen.

Nutzerfall Seite 60: der Nutzer zieht die Region um den ganzen Absatz (4 Gruppenmitglieder);
die Box umschließt die mehrteilige Hülle. Umschließen ist die menschliche Region um die
Blockgeometrie und damit belegbar. Gesperrt bleiben: identisch mit Hülle/Teilbox, "wenige
Pixel" daneben und eine Box, die ganz IN der Hülle liegt (Teil des Absatzes statt Absatz).
"""
import unittest

from sciencepdf.pipeline.v4.review_gate import independent_box

HULL = [114, 174, 1003, 235]          # mehrteilige Hülle (Absatz aus 4 Blöcken)
PART = [114, 174, 1003, 200]
PARAGRAPH = [108, 168, 1010, 241]     # Handzeichnung um den Absatz


class DrawnRegionAroundOfferedHull(unittest.TestCase):
    def test_paragraph_rectangle_around_a_multi_part_hull_is_valid(self):
        ok, reason = independent_box(PARAGRAPH, [HULL, PART])
        self.assertTrue(ok, reason)

    def test_rectangle_around_a_single_part_hull_is_valid(self):
        ok, reason = independent_box(PARAGRAPH, [HULL])
        self.assertTrue(ok, reason)

    def test_identical_to_hull_or_part_stays_refused(self):
        for box in (list(HULL), list(PART)):
            with self.subTest(box=box):
                self.assertFalse(independent_box(box, [HULL, PART])[0])

    def test_inside_the_hull_stays_refused(self):
        # Nur eine Zeile des Absatzes: liegt ganz in der Hülle.
        self.assertFalse(independent_box([120, 176, 400, 198], [HULL, PART])[0])

    def test_near_the_hull_stays_refused(self):
        self.assertFalse(independent_box([115, 174, 1004, 236], [HULL, PART])[0])
