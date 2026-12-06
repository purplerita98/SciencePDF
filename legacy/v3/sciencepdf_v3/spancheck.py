"""Source-bound span previews and read-only layout observations (v3.1)."""
import hashlib
import json
import os
import tempfile

from sciencepdf.extraction.core.store import digest, encode, key
from . import preflight

TEXT = {'spacing', 'glyph', 'math'}
LAYOUT = {'layout', 'chapter_number', 'page_number', 'artifact_outside_crop', 'reading_order'}
FIELDS = {'block_id', 'error_type', 'original_span', 'suggested_span', 'reason', 'uncertainty'}


def compact(text):
    return ''.join(c for c in text if not c.isspace())


def plan(text, old, new, kind):
    if kind not in TEXT or not old or not old.strip() or not new or not new.strip() or new == old:
        raise ValueError('no_local_change')
    if any(c in '\r\n' or ord(c)<32 or 0xD800<=ord(c)<=0xDFFF for c in old+new):
        raise ValueError('invalid_span_characters')
    start = text.find(old)
    if start < 0 or text.find(old, start+1) >= 0:
        raise ValueError('span_missing_or_ambiguous')
    end = start+len(old)
    if old == text:
        raise ValueError('whole_block_not_allowed')
    if (kind == 'spacing' and compact(old)!=compact(new)) or len(compact(new))<len(compact(old)):
        raise ValueError('potential_content_loss')
    preview = text[:start]+new+text[end:]
    if preview[:start] != text[:start] or preview[start+len(new):] != text[end:]:
        raise ValueError('context_changed')
    return dict(start=start,end=end,before=old,after=new,preview=preview,source_text_sha256=key(text),error_type=kind)


def replay(text, patch):
    if plan(text, patch['before'],patch['after'],patch['error_type']) != patch:
        raise ValueError('patch_no_longer_matches')
    return patch['preview']


def crop_relation(block, page):
    if block['coordinate_space'] in ('render_normalized','render_px'):
        return 'render_space'
    if block['coordinate_space']!='pdfplumber_pt' or page.get('rotation')!=0 or not page.get('cropbox'):
        return 'unknown'
    x,y,r,b=block['bbox']; a,t,z,w=page['cropbox']
    if r<=a or x>=z or b<=t or y>=w:
        return 'outside'
    return 'inside' if a<=x and y>=t and r<=z and b<=w else 'partial'


def evaluate(payload, binding, data):
    if (not isinstance(payload,dict) or set(payload)!={'binding','findings'} or
            key(payload['binding'])!=key(binding) or not isinstance(payload['findings'],list) or len(payload['findings'])>200):
        raise ValueError('Ungültige v3.1-Antwort oder Quellenbindung')
    blocks={b['id']:b for b in data['blocks']}
    findings=[]
    for row in payload['findings']:
        if (not isinstance(row,dict) or set(row)!=FIELDS or not isinstance(row['block_id'],str) or row['block_id'] not in blocks
                or not isinstance(row['error_type'],str) or row['error_type'] not in TEXT|LAYOUT
                or row['uncertainty'] not in ('low','medium','high') or not isinstance(row['reason'],str)
                or not row['reason'].strip() or len(row['reason'])>4000 or any(row[s] is not None and
                (not isinstance(row[s],str) or len(row[s])>1000) for s in ('original_span','suggested_span'))):
            raise ValueError('Ungültiges v3.1-Hinweisformat oder unbekannte Block-ID')
        b=blocks[row['block_id']]; text=b.get('text', b.get('latex','')); kind=row['error_type']
        visibility=crop_relation(b,data['page']); old=row['original_span']; new=row['suggested_span']
        item=dict(row,category=kind,explanation=row['reason'],replacement=None,patch=None,patch_status='diagnosis',
                  patch_error=None,manual_review=True,crop_relation=visibility,
                  region=dict(block_id=b['id'],block_sha256=key(b),bbox=b['bbox'],coordinate_space=b['coordinate_space']))
        if new is not None:
            try:
                if kind in LAYOUT or visibility not in ('inside','render_space') or b['kind'] not in ('text','formula'):
                    raise ValueError('layout_or_region_not_patchable')
                item['patch']=plan(text,old,new,kind)
                replay(text,item['patch'])
                item['patch_status']='preview'
            except ValueError as exc:
                item.update(patch=None,patch_status='rejected',patch_error=str(exc))
        if item not in findings:
            findings.append(item)
    conflicts=set()
    for i, f in enumerate(findings):
        a=f['patch']
        if a:
            for g in findings[:i]:
                b=g['patch']
                if (g['block_id']==f['block_id'] and b and a!=b and
                        max(a['start'],b['start'])<min(a['end'],b['end'])):
                    conflicts.add(f['block_id'])
    return dict(status='model_result',version='3.1',visual_verified=False,findings=findings,conflicting_block_ids=sorted(conflicts))


def make_prompt(data, structure):
    blocks=[dict(block_id=b['id'], text=b.get('text',b.get('latex','')), kind=b['kind'],
                 bbox=b['bbox'],space=b['coordinate_space'],visibility=crop_relation(b,data['page'])) for b in data['blocks']]
    return ('Compare the rendered page with extracted blocks. Return a JSON object with only key "findings" (array, at most 12 entries). '
            'Each entry must have exactly: block_id, error_type, original_span, suggested_span, reason, uncertainty. '
            'Use actual block IDs; uncertainty is low, medium or high. Types: '+', '.join(sorted(TEXT|LAYOUT))+'. '
            'For text fixes, copy a unique exact substring from the supplied block into original_span. Correct ONLY this substring. '
            'Never target an entire block, never remove surrounding words or punctuation, never use ellipses as placeholders. '
            'For spacing, change only whitespace. For math, pay attention to subscripts, exponents, summation signs and their limits; '
            'do not invent missing content. If exact targeting is unclear, set suggested_span to null (diagnosis only). '
            'Layout diagnoses (chapter number vs page number, reading order, outside crop artifacts) must have original_span and suggested_span null. '
            'Outside-crop regions are NOT visible in the PNG; do not assert which glyphs are there. '
            'Check visible reading order against the supplied order; if wrong, name the adjacent blocks in reason. '
            'Use only valid JSON; no markdown. Example shape: {"findings":[]}.\n'
            +json.dumps(dict(blocks=blocks, reading_order=structure['reading_order'],cropbox=data['page'].get('cropbox')),ensure_ascii=False))


def path_for(root,bundle,binding):
    return preflight.analysis_path(root,bundle,binding).with_suffix('').with_suffix('.v31.json')


def request(adapter,bundle,data,structure):
    binding=structure['binding']
    png=(bundle/'page.png').read_bytes()
    if hashlib.sha256(png).hexdigest()!=binding['render_sha256'] or digest(bundle/'page.json')!=binding['page_json_sha256']:
        raise ValueError('Quelle hat sich vor dem Modellaufruf verändert')
    raw=adapter.complete(make_prompt(data,structure),png)
    obj=preflight.parse_json(raw)
    if not isinstance(obj,dict) or set(obj)!={'findings'}:
        raise ValueError('Ungültiges v3.1-Antwortformat')
    return dict(obj,binding=binding)


def publish(path,payload,binding,data,model):
    result=evaluate(payload,binding,data)
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        from pathlib import Path
        staged=Path(tmp)/'result.json'
        staged.write_text(encode(dict(schema='3.1',model=model,payload=payload)),encoding='utf-8',newline='\n')
        os.link(staged,path)  # Atomic, fails rather than overwriting any existing sidecar.
    return result


def load(path,binding,data):
    with path.open('rb') as stream:
        obj=preflight.parse_json(stream.read(preflight.LIMIT+1))
    if not isinstance(obj,dict) or set(obj)!={'schema','model','payload'} or obj['schema']!='3.1':
        raise ValueError('Ungültiges v3.1-Sidecar')
    return dict(evaluate(obj['payload'],binding,data),model=obj['model'],transport='api')
