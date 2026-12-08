"""Read-only, explicitly scoped scientific knowledge pilot; no LLM or review writes."""
import argparse
import hashlib
import json
import re
import sqlite3
from pathlib import Path

from sciencepdf.pipeline.v4 import knowledge_store as store
from . import formula as logic

ROOT = Path(__file__).resolve().parents[4]
DB = ROOT/'knowledge-work/verified-knowledge-manual-pilot-fixed.sqlite'
RUN = ROOT/'ui-work/manual-review-check'
PIN = 'e486decdeb5ef45124f1203187bdf41ca675ff547c47506401241ca8016de6b0'
VERSION = 'knowledge-pilot-1'
# Curated bindings to actual reviewed units, not historical page-only citations.
OBJECTS = {
    'negation': dict(title='Negation', units=['p000025/d0057','p000024/d0040'], formula='!p', explanation='Die Negation kehrt den klassischen Wahrheitswert um: 1 wird 0 und 0 wird 1.'),
    'konjunktion': dict(title='Konjunktion', units=['p000025/d0053'], formula='p & q', explanation='Eine Konjunktion ist genau dann wahr, wenn beide Teilformeln wahr sind.'),
    'disjunktion': dict(title='Disjunktion', units=['p000025/d0054','p000024/d0010'], formula='p | q', explanation='Die inklusive Disjunktion ist wahr, wenn mindestens eine Teilformel wahr ist; auch beide dürfen wahr sein.'),
    'implikation': dict(title='Materielle Implikation', units=['p000025/d0005','p000025/d0055','p000025/d0010'], formula='p -> q', explanation='Die materielle Implikation ist genau dann falsch, wenn die Voraussetzung wahr und die Folgerung falsch ist.'),
    'äquivalenz': dict(title='Äquivalenzoperator', units=['p000025/d0023','p000025/d0056','p000025/d0028'], formula='p <-> q', explanation='Die Äquivalenzformel ist genau dann wahr, wenn ihre beiden Teilformeln denselben Wahrheitswert haben. Der davon zu unterscheidende Vergleich zweier Formeln über alle Belegungen wird als separate mathematische Berechnung angeboten, nicht als zusätzliches Buchzitat.'),
    'bewertung': dict(title='Klassische Wahrheitsbewertung', units=['p000025/d0051','p000025/d0053','p000025/d0054','p000025/d0055','p000025/d0056','p000025/d0057','p000025/d0058'], formula='!(p & q) -> p', explanation='Für vollständig belegte Atome werden zusammengesetzte Formeln schrittweise nach den Operatorregeln ausgewertet. Unbekannte Eingaben sind fehlende Informationen, kein dritter klassischer Wahrheitswert.'),
}

class KnowledgeError(ValueError):
    pass


def calculate(formula, *, other=None, valuation=None):
    if type(formula) is not str or len(formula)>2048:
        raise ValueError('Formula must be a bounded string')
    f=logic.parse(formula)
    out=dict(kind='independent_calculation',source_claim=False,raw_input=formula,normal_form=logic.show(f),
             table=logic.truth_table([f]),classification=logic.classify(f),status='calculated')
    if other is not None:
        if type(other) is not str or len(other)>2048: raise ValueError('Invalid comparison formula')
        out['comparison']=logic.equivalent(f,logic.parse(other));out['raw_comparison']=other
    if valuation is not None:
        names=logic.variables(f)
        if type(valuation) is not dict or any(type(k) is not str or k not in names for k in valuation):
            raise ValueError('Invalid valuation keys')
        if any(type(x) is not int or x not in (0,1) for x in valuation.values()):
            raise ValueError('Only integer 0/1 truth values allowed; unknown is absence, not a value')
        missing=[k for k in names if k not in valuation]
        out.update(valuation=valuation,missing=missing)
        if missing:out.update(status='missing_information',value=None)
        else:out['value']=logic.evaluate(f,valuation)
    return out


def _compare(conn, table, key, expected):
    rows={r[key]:dict(r) for r in conn.execute('SELECT * FROM '+table)}
    if len(rows)!=len(expected) or set(rows)!={r[key] for r in expected}:
        raise KnowledgeError('Inventory mismatch: '+table)
    columns={r['name'] for r in conn.execute('PRAGMA table_info('+table+')')}
    for item in expected:
        actual=rows[item[key]]
        if set(item) - columns:
            raise KnowledgeError('Missing columns: '+table)
        for field in item:
            # UI delivery receipts carry a per-server secret/time, not content identity.
            # Approval evidence is checked separately against immutable review events.
            if field=='receipt_json':continue
            if actual[field]!=item[field]:
                raise KnowledgeError('Stored value conflicts with reviewed run: '+table+'/'+str(item[key])+'/'+field)


class Pilot:
    def __init__(self, db=DB, run=RUN, expected_pin=PIN):
        self.conn=None
        try:
            p=Path(db).resolve()
            self.conn=sqlite3.connect(p.as_uri()+'?mode=ro',uri=True)
            self.conn.row_factory=sqlite3.Row
            self.conn.execute('PRAGMA query_only=ON');self.conn.execute('BEGIN')
            if self.conn.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or self.conn.execute('PRAGMA foreign_key_check').fetchall():
                raise KnowledgeError('SQLite integrity/foreign key failure')
            meta=dict(self.conn.execute('SELECT key,value FROM meta'))
            if meta.get('content_sha256')!=expected_pin:raise KnowledgeError('Unexpected content version')
            pack=store.collect(Path(run).resolve())  # existing read-only review/source checker, no import
            doc=json.loads((Path(run)/'document.json').read_text(encoding='utf-8'))
            pdf_path=Path(doc['pdf'])
            if store.sha_file(pdf_path)!=pack['document']['document_id']:
                raise KnowledgeError('Actual PDF hash mismatch')
            schema = meta.get('schema')
            if schema == store.SCHEMA_VERSION:
                live_pin = pack['content_sha256']
            elif schema == store.LEGACY_SCHEMA:
                live_pin = pack.get('legacy_content_sha256')
            else:
                raise KnowledgeError('Unsupported Knowledge schema')
            if pack['errors'] or live_pin != expected_pin:
                raise KnowledgeError('Reviewed run integrity/version conflict')
            if schema == store.SCHEMA_VERSION:
                _compare(self.conn, 'page_structures', 'page_id', store.structure_rows(pack))
            self.pack, self.schema = pack, schema
            pages = pack['pages']
            if schema == store.LEGACY_SCHEMA:
                pages = [dict(p, draft_sha256=None, snapshot_sha256=pack['legacy_page_hashes'][p['page_id']])
                         for p in pages]
            _compare(self.conn, 'pages', 'page_id', pages)
            for table,key in [('units','unit_id'),('nodes','node_key'),('hints','hint_key')]:
                _compare(self.conn,table,key,pack[table])
            formulas={f['node_key']+'/'+f['expr_sha256'][:16]:dict(f,formula_id=f['node_key']+'/'+f['expr_sha256'][:16]) for f in pack['formulas']}
            _compare(self.conn,'formulas','formula_id',list(formulas.values()))
            self.document=dict(self.conn.execute('SELECT * FROM documents').fetchone())
            for key,val in pack['document'].items():
                if key in self.document and key!='run_dir' and self.document[key]!=val:raise KnowledgeError('Document identity conflict')
            expected={u['unit_id']:u for u in pack['units']}
            evidence=list(self.conn.execute('SELECT * FROM source_evidence'))
            if len(evidence)!=len(expected):raise KnowledgeError('Source evidence inventory conflict')
            for row in evidence:
                src=expected[row['unit_id']]
                if not src:raise KnowledgeError('Missing source record')
                for key in ('status','actor','reason','at','image_sha256','scope'):
                    val=src.get('source_'+key) or ('missing' if key=='status' else None)
                    if row[key]!=val:raise KnowledgeError('Source evidence conflict: '+key)
                page=next(p for p in pack['pages'] if p['page_id']==src['page_id'])
                verified=src['verification_class']=='verified_region'
                if bool(row['verified'])!=verified or row['bbox_json']!=src['bbox_json'] or row['page_w']!=page['size_w'] or row['page_h']!=page['size_h']:
                    raise KnowledgeError('Source coordinates conflict')
            self.inventory=store.summary(self.conn)
            self.checked_integrity=dict(passed=sum(bool(c['ok']) for c in pack['integrity']),failed=sum(not c['ok'] for c in pack['integrity']))
        except Exception as exc:
            self.close()
            if isinstance(exc,KnowledgeError):raise
            raise KnowledgeError(str(exc)) from exc

    def close(self):
        if self.conn is not None:self.conn.close();self.conn=None

    def source(self, unit_id):
        if type(unit_id) is not str or not re.fullmatch(r'p\d{6,12}/d\d+',unit_id):raise KnowledgeError('Invalid unit reference')
        u=self.conn.execute('SELECT * FROM units WHERE unit_id=?',(unit_id,)).fetchone()
        if not u or u['verification_class']!='verified_region':raise KnowledgeError('Source unavailable, blocked or unverified')
        page=self.conn.execute('SELECT * FROM pages WHERE page_id=?',(u['page_id'],)).fetchone()
        src=self.conn.execute('SELECT * FROM source_evidence WHERE unit_id=?',(unit_id,)).fetchone()
        if not page or not src or not src['verified'] or src['status']!='manual_region' or src['image_sha256']!=page['image_sha256']:
            raise KnowledgeError('Source binding mismatch')
        nodes=[dict(r) for r in self.conn.execute('SELECT * FROM nodes WHERE unit_id=? ORDER BY seq,node_key',(unit_id,))]
        parent=next((n for n in nodes if n['is_parent']),None)
        if not parent or not all(n['approved'] for n in nodes):raise KnowledgeError('Incomplete approval')
        for n in nodes:
            if hashlib.sha256(n['text'].encode()).hexdigest()!=n['text_sha256']:raise KnowledgeError('Text hash conflict')
        hints=[dict(r) for r in self.conn.execute('SELECT * FROM hints WHERE page_id=? AND state=?',(page['page_id'],'open'))]
        return dict(unit_id=unit_id,physical=page['physical'],printed=None,verification_class=u['verification_class'],
                    document_id=self.document['document_id'],pdf_sha256=self.document['document_id'],document_metadata_sha256=self.document['document_sha256'],
                    image_sha256=page['image_sha256'],region=json.loads(src['bbox_json']),region_scope=src['scope'],
                    region_derivation=u['source_evidence'],
                    reviewer=src['actor'],reviewed_at=src['at'],quote=parent['text'],text_sha256=parent['text_sha256'],
                    raw_formula_spans=[dict(node_key=n['node_key'],raw=m.group(),expression=m.group(1),span=list(m.span()))
                       for n in nodes for m in re.finditer(r'\${1,2}(.*?)\${1,2}',n['text'],re.S)],
                    page_hints=[h for h in hints if h['scope']=='page'],group_hints=[h for h in hints if h['scope']=='group' and h['unit_id']==unit_id],
                    notice='Human reviewed source/region, not a mathematical truth guarantee. Page hints are not proven errors of this unit.')

    def explain(self,topic):
        name=topic.casefold().strip()
        if name not in OBJECTS:return dict(status='missing_coverage',topic=topic,reason='No curated, verified source binding for this topic')
        obj=OBJECTS[name]
        try:sources=[self.source(k) for k in obj['units']]
        except KnowledgeError as exc:return dict(status='missing_coverage',topic=name,reason=str(exc))
        legacy_id={'negation':'vd.tt.not','konjunktion':'vd.tt.and','disjunktion':'vd.tt.or','implikation':'vd.tt.imp','äquivalenz':'vd.tt.iff','bewertung':'vd.def.2.2.1'}[name]
        from .pilot_data import OBJECTS as historical
        old=next((x for x in historical if x['id']==legacy_id),None)
        if old is None:raise KnowledgeError('Pilotdaten fehlen oder Objekt unbekannt: %s'%legacy_id)
        if old['formal']:
            old_table=old['formal']['printed_rows']
            expected=[v for row in old_table for v in row] if isinstance(old_table[0],list) else old_table
            actual=[row['values'][0] for row in calculate(obj['formula'])['table']['rows']]
            if actual!=expected:raise KnowledgeError('Historical formalization conflicts with computed table')
        return dict(status='covered',object_id=name,title=obj['title'],source_trust='verified_region',sources=sources,
                    semantic_integration=dict(legacy_id=legacy_id,mode='formalization_reused_new_unit_binding' if old['formal'] else 'definition_rebound_to_reviewed_units',
                                              original_formalization=old['formal'],historical_statement_not_used_as_quote=True),
                    explanation=dict(kind='additional_didactic_paraphrase',text=obj['explanation'],not_verbatim=True),
                    derived=calculate(obj['formula']),limits='Classical Boolean propositional logic only. No review upgrade; no historical object imported solely by page citation.')

    def ask(self,question):
        q=question.casefold().strip()
        aliases={'negation':['negation','negieren'],'konjunktion':['konjunktion'],'disjunktion':['disjunktion'],'implikation':['implikation'],'äquivalenz':['äquivalenz','aequivalenz'],'bewertung':['wahrheitswert','zusammengesetzt','bewertung']}
        matches=[k for k,v in aliases.items() if any(a in q for a in v)]
        if len(matches)!=1:return dict(status='missing_coverage',question=question,reason='Unknown or ambiguous topic; use explain with a listed object ID')
        return self.explain(matches[0])

    def exercise(self,topic):
        info=self.explain(topic)
        if info['status']!='covered':return info
        table=info['derived']['table']
        return dict(kind='generated_exercise',not_book_exercise=True,object_id=info['object_id'],formula=OBJECTS[info['object_id']]['formula'],
                    prompt='Fill the result column with integer 0/1 in exactly the listed assignment order.',
                    assignments=[r['v'] for r in table['rows']],source_units=[s['unit_id'] for s in info['sources']],
                    sources=info['sources'],warning='Source-page hints remain open; inspect explain/source for detail.')

    def check(self,topic,answers):
        info=self.explain(topic)
        if info['status']!='covered':return info
        rows=info['derived']['table']['rows']
        if type(answers) is not list or len(answers)!=len(rows) or any(type(v) is not int or v not in (0,1) for v in answers):raise ValueError('Expected exactly one integer 0/1 per assignment')
        expected=[r['values'][0] for r in rows]
        return dict(kind='independent_calculation',correct=answers==expected,answers=answers,expected=expected,
                    source_units=OBJECTS[info['object_id']]['units'],sources=info['sources'],not_human_review=True)


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--db',default=str(DB));ap.add_argument('--run',default=str(RUN));ap.add_argument('--json',action='store_true')
    sub=ap.add_subparsers(dest='command',required=True)
    for cmd in ('ask','explain','source','exercise'):
        sub.add_parser(cmd).add_argument('query')
    t=sub.add_parser('truth-table');t.add_argument('formula');t.add_argument('--other');t.add_argument('--valuation',help='JSON object of integer 0/1 values')
    c=sub.add_parser('check');c.add_argument('query');c.add_argument('answers',help='JSON array of 0/1')
    args=ap.parse_args(argv);pilot=None
    try:
        pilot=Pilot(args.db,args.run)
        if args.command=='truth-table':out=calculate(args.formula,other=args.other,valuation=None if args.valuation is None else json.loads(args.valuation))
        elif args.command=='check':out=pilot.check(args.query,json.loads(args.answers))
        else:out=getattr(pilot,args.command)(args.query)
        print(json.dumps(out,ensure_ascii=False,indent=2) if args.json else render(out))
        return 2 if out.get('status')=='missing_coverage' else 0
    except (ValueError,sqlite3.Error) as exc:
        print(json.dumps(dict(status='error',error=str(exc)),ensure_ascii=False));return 2
    finally:
        if pilot:pilot.close()


def render(result):
    if result.get('status')=='covered':
        lines=['# '+result['title'],'','## Didaktische Paraphrase (kein Buchzitat)',result['explanation']['text'],'','## Freigegebene Quellausschnitte']
        for s in result['sources']:
            lines+=['',f"### {s['unit_id']} · physische PDF-Seite {s['physical']} · {s['verification_class']}",s['quote'],
                    f"Region: {s['region']} · Bildhash: {s['image_sha256']}",
                    f"Offene Seitenhinweise: {len(s['page_hints'])}; offene Gruppenhinweise: {len(s['group_hints'])}.",
                    json.dumps(dict(page_hints=s['page_hints'],group_hints=s['group_hints']),ensure_ascii=False)]
        lines+=['','## Unabhängige Berechnung (kein Buchzitat)',json.dumps(result['derived'],ensure_ascii=False,indent=2),'',result['limits']]
        return '\n'.join(lines)
    return json.dumps(result,ensure_ascii=False,indent=2)

if __name__=='__main__':raise SystemExit(main())
