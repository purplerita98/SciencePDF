"""Q2E versioned source access. Local sidecar only; never writes a review event."""
import argparse,hashlib,json,os,re,sys,uuid
from pathlib import Path
from . import knowledge_store as ks
from sciencepdf.logic.core.knowledge_pilot import Pilot,KnowledgeError

class Q2EError(ValueError):pass

def digest_file(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def collect_checked(run):
 run=Path(run).resolve(strict=True); pack=ks.collect(run)
 if pack['errors']:raise Q2EError('Run binding failure: '+str(pack['errors']))
 doc=json.loads((run/'document.json').read_text(encoding='utf8')); pdf=Path(doc['pdf'])
 if digest_file(pdf)!=pack['document']['document_id']:raise Q2EError('PDF hash mismatch')
 return pack

def open_version(run, root, pin, unit, *, include_unverified=False):
 """Open current pinned evidence, or explicitly inspect a non-citable projection."""
 if type(pin) is not str or not re.fullmatch('[0-9a-f]{64}', pin):
  raise Q2EError('Invalid snapshot hash')
 if type(unit) is not str or not re.fullmatch(r'p[0-9]{6,12}/(?:d[0-9]+|s[0-9a-f]{32})', unit):
  raise Q2EError('Invalid unit reference')
 run = Path(run).resolve(strict=True)
 root = Path(root).resolve(strict=True)
 db = root / 'snapshots' / f'{pin}.sqlite'
 if not db.is_file():
  raise Q2EError('Snapshot missing')
 pilot = Pilot(db, run, expected_pin=pin)
 try:
  reviewed = next((u for u in pilot.pack['units'] if u['unit_id'] == unit), None)
  if not reviewed or reviewed['verification_class'] == 'blocked':
   raise KnowledgeError('Source unavailable or blocked')
  klass = reviewed['verification_class']
  if klass == 'verified_region':
   src = pilot.source(unit)
  elif include_unverified is True and klass == 'unverified':
   src = None
  else:
   raise KnowledgeError('Source unavailable, blocked or unverified')
  structure = pilot.pack['structures'][reviewed['page_id']]
  graph = {n['id']: n for n in structure['nodes']}
  node = graph[reviewed['group_id']]
  members = [dict(graph[n['node_id']], text=n['text']) for n in pilot.pack['nodes'] if n['unit_id'] == unit]
  hierarchy = dict(parent=node['parent_id'], children=node['children'], members=members,
                   approval_scope='review unit only; no inherited approval or individual cell source')
  final = collect_checked(run)
  final_pin = final.get('legacy_content_sha256') if pilot.schema == ks.LEGACY_SCHEMA else final['content_sha256']
  if final_pin != pin or final['content_sha256'] != pilot.pack['content_sha256']:
   raise Q2EError('Review changed during query')
  return dict(status='ok' if src else 'unverified', snapshot_sha256=pin,
              verification_class=klass, source=src, hierarchy=hierarchy,
              structure_sha256=structure['structure_sha256'], structure_schema=structure['schema'],
              control_sha256=structure['control_sha256'], review_sha256=structure['review_sha256'],
              draft_sha256=structure['draft_sha256'], image_sha256=structure['image_sha256'],
              revision=structure['revision'])
 finally:
  pilot.close()

def sync(run,root):
 run=Path(run).resolve(strict=True);root=Path(root).resolve()
 if root==run or root.is_relative_to(run) or run.is_relative_to(root):raise Q2EError('Store must be separate from the reviewed run')
 if root.exists() and not (root/'.q2e-store').is_file() and any(root.iterdir()):raise Q2EError('Refuse nonempty directory that is not a Q2E store')
 root.mkdir(parents=True,exist_ok=True)
 marker=root/'.q2e-store'
 if marker.exists() and marker.read_text(encoding='utf8')!='Q2E-STORE-1\n':raise Q2EError('Invalid Q2E store marker')
 if not marker.exists():marker.write_text('Q2E-STORE-1\n',encoding='utf8')
 (root/'snapshots').mkdir(exist_ok=True)
 lock=root/'.sync.lock'
 try:fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
 except FileExistsError:raise Q2EError('Another sync is running or lock needs operator inspection')
 os.close(fd);tmp=None
 try:
  pack=collect_checked(run); pin=pack['content_sha256']; final=root/'snapshots'/f'{pin}.sqlite'
  created=False
  if not final.exists():
   tmp=root/'snapshots'/f'.{uuid.uuid4().hex}.sqlite'
   ks.import_pack(pack,tmp)
   # Validate complete database against fresh read of review *before* publishing.
   client=Pilot(tmp,run,expected_pin=pin);client.close()
   os.replace(tmp,final);tmp=None;created=True
  else:
   client=Pilot(final,run,expected_pin=pin);client.close()
  head={'schema':'q2e-head-1','snapshot_sha256':pin,'database_sha256':digest_file(final),'run':str(run)}
  temphead=root/f'.head-{uuid.uuid4().hex}.json';temphead.write_text(json.dumps(head,ensure_ascii=False,indent=2),encoding='utf8');os.replace(temphead,root/'head.json')
  return {'status':'created' if created else 'unchanged',**head}
 finally:
  if tmp:
   for p in [tmp,Path(str(tmp)+'-wal'),Path(str(tmp)+'-shm')]:
    if p.exists():p.unlink()
  lock.unlink(missing_ok=True)

def main():
 ap=argparse.ArgumentParser(description=__doc__);sub=ap.add_subparsers(dest='action',required=True)
 for command in ['sync','source']:
  p=sub.add_parser(command);p.add_argument('--run',required=True);p.add_argument('--store',required=True)
  if command=='source':
   p.add_argument('--unit',required=True)
   p.add_argument('--include-unverified',action='store_true',help='Inspect structure without a verified citation')
 args=ap.parse_args()
 try:
  state=sync(args.run,args.store)
  result=state if args.action=='sync' else open_version(args.run,args.store,state['snapshot_sha256'],args.unit,include_unverified=args.include_unverified)
  print(json.dumps(result,ensure_ascii=False,indent=2));return 0
 except (Q2EError,KnowledgeError,ks.IntegrityError,OSError,KeyError,ValueError) as e:
  print(json.dumps({'status':'error','error':str(e)},ensure_ascii=False));return 2
if __name__=='__main__':sys.exit(main())
