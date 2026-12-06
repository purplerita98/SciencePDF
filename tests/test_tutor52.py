import unittest
from sciencepdf.knowledge.core.tutor52 import Socratic, Lesson

class TutorTests(unittest.TestCase):
    def test_context_rejects_without_generating_or_mutating(self):
        def api(path, body=None):
            if path=='slots': return [dict(n_ctx=8192,is_processing=False)]
            if path=='apply-template': return {'prompt':'rendered'}
            if path=='tokenize': return {'tokens':[1]*7300}
            self.fail(path)
        s=Lesson(); client=Socratic(api)
        with self.assertRaises(ValueError): client.turn(s,'Frage')
        self.assertEqual(s.history,[])

    def test_source_and_history_are_reused(self):
        bodies=[]
        def api(path,body=None):
            if path=='slots': return [dict(n_ctx=8192,is_processing=False)]
            if path=='apply-template': return {'prompt':'rendered'}
            if path=='tokenize': return {'tokens':[1]}
            bodies.append(body)
            return {'choices':[{'finish_reason':'stop','message':{'role':'assistant','content':'Hinweis'}}]}
        s=Lesson(sources=[{'id':'x','text':'Quelle'}]); client=Socratic(api)
        client.turn(s,'Frage',mode='hint'); client.turn(s,'Antwort',mode='check',thinking=True)
        self.assertEqual(len(s.history),4)
        self.assertEqual(bodies[1]['messages'][-2]['content'],'Hinweis')
        self.assertIn('Quelle',bodies[1]['messages'][1]['content'])
        self.assertEqual(bodies[1]['reasoning_budget_tokens'],256)
