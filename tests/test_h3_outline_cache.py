"""Cache fuer /api/outline: outline.json gilt, solange die Quelldateien unveraendert sind."""
import unittest

from sciencepdf.pipeline.v4.document_outline import outline_is_fresh, source_stats

SCHEMA = 'q2f-outline-1'


def entry(name, mtime=1, size=10):
    return (name, mtime, size)


class OutlineCache(unittest.TestCase):
    def test_stats_are_sorted_and_stable(self):
        first = source_stats([entry('b'), entry('a')])
        second = source_stats([entry('a'), entry('b')])
        self.assertEqual(first, second)
        self.assertEqual([row[0] for row in first], ['a', 'b'])

    def test_stored_outline_is_fresh_while_sources_are_unchanged(self):
        stats = source_stats([entry('document.json'), entry('p000051/status.json')])
        stored = {'schema': SCHEMA, 'source': {'stats': stats}, 'nodes': []}
        self.assertTrue(outline_is_fresh(stored, stats, SCHEMA))

    def test_changed_mtime_or_size_invalidates_the_cache(self):
        stats = source_stats([entry('document.json')])
        stored = {'schema': SCHEMA, 'source': {'stats': stats}, 'nodes': []}
        self.assertFalse(outline_is_fresh(stored, source_stats([entry('document.json', mtime=2)]), SCHEMA))
        self.assertFalse(outline_is_fresh(stored, source_stats([entry('document.json', size=11)]), SCHEMA))

    def test_missing_or_foreign_payload_is_not_fresh(self):
        stats = source_stats([entry('document.json')])
        self.assertFalse(outline_is_fresh(None, stats, SCHEMA))
        self.assertFalse(outline_is_fresh({}, stats, SCHEMA))
        stored = {'schema': 'q2f-outline-0', 'source': {'stats': stats}}
        self.assertFalse(outline_is_fresh(stored, stats, SCHEMA))


if __name__ == '__main__':
    unittest.main()
