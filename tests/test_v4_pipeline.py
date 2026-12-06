import tempfile
import unittest
from pathlib import Path
from sciencepdf.pipeline.v4.pipeline import selection, stage

class Workflow(unittest.TestCase):
    def test_selection_is_unique_checked_and_ordered(self):
        self.assertEqual(selection('3,1-3',4), [1,2,3])
        for bad in ('0','4-2','5','1,'):
            with self.assertRaises(ValueError): selection(bad,4)

    def test_success_is_cached_failure_is_retained_and_retryable(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/'step'
            def fail(p):
                (p/'evidence.txt').write_text('partial')
                raise ValueError('failure')
            with self.assertRaises(ValueError): stage(dest, fail)
            self.assertTrue(list(dest.parent.glob('step.failed-*')))
            def ok(p): (p/'done.txt').write_text('finished')
            self.assertFalse(stage(dest,ok))
            self.assertTrue(stage(dest,fail))
            self.assertEqual((dest/'done.txt').read_text(),'finished')
            (dest/'done.txt').write_text('damaged')
            with self.assertRaises(ValueError): stage(dest,ok)
