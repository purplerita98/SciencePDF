import shutil,tempfile,unittest
from sciencepdf.knowledge.core import Knowledge
from sciencepdf.knowledge.core.retrieval51 import Session, ranked, literal
try:from tests import support_knowledge_db as support
except ImportError:import support_knowledge_db as support
class Pilot(unittest.TestCase):
 def setUp(self):
    # Nur eine temporaere Kopie oeffnen: Knowledge ohne Pfad wuerde die Produktionsdatenbank
    # per executescript(SCHEMA) schreiben.
    self.tmp=tempfile.mkdtemp(prefix='retrieval51-');self.addCleanup(shutil.rmtree,self.tmp,True)
    self.k=Knowledge(support.copy_to_temp(self.tmp));self.addCleanup(self.k.close)
 def test_diversity(self):
    hits=ranked(self.k,'radius of convergence')['hits']; self.assertGreater(len({h['page'] for h in hits}),1)
 def test_budget(self):
    s=Session(self.k);x=s.search('reciprocal');s.search('reciprocal');self.assertEqual(s.searches,1);a=s.context(x['hits'][0]);self.assertLessEqual(s.characters,2400);self.assertTrue(a['items'][0]['citation']['render_file'])
 def test_distinct_operators(self):
    self.assertEqual(literal(r"n \geq 0"),literal("n >= 0"));self.assertNotEqual(literal("x>0"),literal("x>=0"));self.assertNotEqual(literal("x=y"),literal("x!=y"))
 def test_empty(self):
    self.assertFalse(Session(self.k).search('Lebesgue measure')['hits'])
