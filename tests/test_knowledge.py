import json,os,shutil,tempfile,unittest
from pathlib import Path
from sciencepdf.knowledge.core import Knowledge, InvalidSource, StaleIndex, pilot
from sciencepdf.pipeline.v4.review_engine import ReviewEngine

class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=Path(os.environ.get('TMPDIR', '.')))
        self.addCleanup(self.tmp.cleanup)
        self.home=Path(self.tmp.name); self.run=self.home/'source'
        self.run.mkdir();original=pilot();shutil.copy2(original/'document.json',self.run)
        shutil.copytree(original/'p000040',self.run/'p000040')
        shutil.copytree(original/'review/p000040',self.run/'review/p000040')
        self.k=Knowledge(self.home/'test.sqlite');self.addCleanup(self.k.close)
        self.k.index(self.run)
        obj=json.loads((self.run/'document.json').read_bytes());self.key=[obj['document_id'],obj['version'],40,'d0004']

    def test_idempotent(self):
        self.assertFalse(self.k.index(self.run)['changed'])
        self.assertEqual(len(self.k.list_documents()),1)
        self.assertTrue(self.k.search_knowledge('reciprocal')['hits'])

    def test_update_and_revoke(self):
        def apply(action,text=None):
            eng=ReviewEngine(self.run);v=eng.view('p000040')
            g=next(x for x in v['groups'] if 'd0004' in x['members'] or x['id']=='d0004')
            data=dict(action=action,group_id=g['id'],revision=v['revision'],snapshot=g['snapshot'],receipt=g['receipt'],displayed=g['members'],actor='test_knowledge',human_confirmed=True)
            if action=='correct':data['text']=text
            if action=='approve':data['ack_missing_source']=True
            if action=='revoke':data['reason']='test revoke'
            eng.act('p000040',data)
        apply('correct','Isolated knowledge replacement for $x$ and $x = 0$.');self.assertRaises(StaleIndex,self.k.get_source,self.key)
        self.k.index(self.run);self.assertEqual(self.k.get_source(self.key)['text'],'Isolated knowledge replacement for $x$ and $x = 0$.');self.assertNotEqual(self.k.get_review_status(self.key)['trust'],'T3')
        apply('approve');self.k.index(self.run);self.assertEqual(self.k.get_review_status(self.key)['trust'],'T3')
        apply('revoke');self.assertRaises(StaleIndex,self.k.get_review_status,self.key)
        self.k.index(self.run);self.assertNotEqual(self.k.get_review_status(self.key)['trust'],'T3')

    def test_force_rebuild_keeps_content_and_review(self):
        before=self.k.get_review_status(self.key)
        self.assertTrue(self.k.index(self.run,force=True)['changed'])
        self.assertEqual(self.k.get_review_status(self.key),before)

    def test_corruption(self):
        f=self.run/'p000040/source/page.png';f.write_bytes(b'corrupt')
        self.assertRaises(StaleIndex,self.k.get_source,self.key)
        self.assertRaises(InvalidSource,self.k.index,self.run)

    def test_budget_and_empty(self):
        self.assertEqual(self.k.search_knowledge('Lagrangian gravitation')['status'],'insufficient_sources')
        r=self.k.get_context(self.key,budget=190);self.assertLessEqual(sum(len(x['text']) for x in r['items']),190)

    def test_new_version_explicit(self):
        other=self.home/'other';shutil.copytree(self.run,other);f=other/'document.json';a=json.loads(f.read_bytes());a['version']='f'*64;f.write_text(json.dumps(a))
        from sciencepdf.pipeline.v4.pipeline import checks
        stage=other/'p000040/draft';rec=stage/'record.json';v=json.loads(rec.read_bytes());v['source']['version']=a['version'];rec.write_text(json.dumps(v));(stage/'_manifest.json').write_text(json.dumps(checks(stage)))
        self.k.index(other);self.assertEqual(len(self.k.list_documents()),2)
        self.assertEqual(self.k.get_review_status([self.key[0],a['version'],40,'d0004'])['trust'],'T1')
        self.assertEqual(self.k.search_knowledge('reciprocal')['status'],'version_required')
