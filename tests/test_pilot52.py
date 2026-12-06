import unittest
from sciencepdf.knowledge.core.pilot52 import Task, arithmetic


class TaskTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.task = Task('C', lambda *a, **k: self.events.append((a, k)), 60)
        self.addCleanup(lambda: self.task.db and self.task.db.close())

    def test_real_reader_with_shared_limits(self):
        invoke = self.task.invoke
        results = [invoke('science_knowledge', dict(action='search', query=q)) for q in ('Bell numbers', 'parity', 'convergence', 'Dirichlet')]
        self.assertGreater(len(results[0]['hits']), 0)
        self.assertEqual(invoke('science_knowledge', dict(action='search', query='another'))['status'], 'error')
        hit = results[0]['hits'][0]['hit']
        self.assertEqual(invoke('science_knowledge', dict(action='review', hit=hit))['status'], 'ok')
        self.assertEqual(invoke('science_knowledge', dict(action='source', hit=hit))['status'], 'ok')
        for i in range(4):
            r = invoke('science_knowledge', dict(action='context', hit=hit))
            self.assertLessEqual(r.get('characters', 0), 800)
        self.assertLessEqual(self.task.totals()['context_chars'], 2400)
        self.assertEqual(invoke('science_knowledge', dict(action='context', hit=hit))['status'], 'error')
        self.assertEqual(invoke('science_knowledge', dict(action='list'))['status'], 'error')
        self.assertEqual(self.task.calls, 12)

    def test_failed_repeat_and_visual_limit(self):
        interrupted = []
        self.task.interrupt = lambda: interrupted.append(True)
        for _ in range(2):
            self.task.invoke('science_calculate', {'op': 'divide', 'a': 0, 'b': 0})
        self.assertEqual(interrupted, [True])
        vis = Task('D', lambda *a, **k: None, 20, True)
        self.assertEqual([vis.reserve() for _ in range(4)], [True, True, True, False])
        self.assertEqual(Task('A', print, 20).specs(), {})
        self.assertEqual(arithmetic('divide', 2, 4), '1/2')


if __name__ == '__main__':
    unittest.main()
