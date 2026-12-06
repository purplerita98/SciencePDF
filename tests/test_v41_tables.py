import unittest
from sciencepdf.pipeline.v4.scancontrol import compare

class ScanControl(unittest.TestCase):
    def test_missing_even_without_grid(self):
        calls=[]
        compare([{'id':'r','bbox':[1,2,3,4],'dimensions':None}],[],lambda *a,**kw:calls.append(a))
        self.assertEqual(calls[0][0],'scan_table_missing')
    def test_ambiguous_assignment_not_invented(self):
        regions=[dict(id=str(i),bbox=[0,0,10,10],dimensions=[2,3]) for i in range(2)]
        nodes=[dict(id=str(i),shape={'row_widths':[4,4]},shape_comparable=True) for i in range(2)]
        results=compare(regions,nodes,lambda *a,**kw:None)
        self.assertEqual([r['status'] for r in results],['shape_conflict']*2)
        self.assertTrue(all('node_id' not in r for r in results))
