"""Cache fuer /api/outline: outline.json gilt nur bei gleichem Fingerabdruck (Revision/Journal)."""
import unittest

from sciencepdf.pipeline.v4.document_outline import (outline_fingerprint, outline_is_fresh,
                                                      source_stats)

SCHEMA = 'q2f-outline-1'


def entry(name, mtime=1, size=10):
    return (name, mtime, size)


def fingerprint(mode='auto', revision=0, journal='j1', mtime=1, size=10):
    return outline_fingerprint(
        [{'page': 'p000051', 'revision': revision, 'journal': journal}],
        mode=mode, sources=source_stats([entry('document.json', mtime=mtime, size=size)]), schema=SCHEMA)


class OutlineCache(unittest.TestCase):
    def test_stats_are_sorted_and_stable(self):
        first = source_stats([entry('b'), entry('a')])
        second = source_stats([entry('a'), entry('b')])
        self.assertEqual(first, second)
        self.assertEqual([row[0] for row in first], ['a', 'b'])

    def test_stored_outline_is_fresh_while_fingerprint_is_unchanged(self):
        current = fingerprint()
        stored = {'schema': SCHEMA, 'mode': 'auto', 'fingerprint': current, 'nodes': []}
        self.assertTrue(outline_is_fresh(stored, current, SCHEMA))

    def test_changed_revision_journal_mode_or_source_invalidates_the_cache(self):
        current = fingerprint()
        stored = {'schema': SCHEMA, 'mode': 'auto', 'fingerprint': current, 'nodes': []}
        for changed in (fingerprint(revision=1), fingerprint(journal='j2'), fingerprint(mode='parity'),
                        fingerprint(mtime=2), fingerprint(size=11)):
            self.assertFalse(outline_is_fresh(stored, changed, SCHEMA))

    def test_missing_or_foreign_payload_is_not_fresh(self):
        current = fingerprint()
        self.assertFalse(outline_is_fresh(None, current, SCHEMA))
        self.assertFalse(outline_is_fresh({}, current, SCHEMA))
        stored = {'schema': 'q2f-outline-0', 'mode': 'auto', 'fingerprint': current}
        self.assertFalse(outline_is_fresh(stored, current, SCHEMA))
        legacy = {'schema': SCHEMA, 'source': {'stats': current['sources']}, 'nodes': []}
        self.assertFalse(outline_is_fresh(legacy, current, SCHEMA))
        wrong_mode = {'schema': SCHEMA, 'mode': 'parity', 'fingerprint': current}
        self.assertFalse(outline_is_fresh(wrong_mode, current, SCHEMA))


if __name__ == '__main__':
    unittest.main()
