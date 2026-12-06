"""Deterministic, conservative layout reconstruction of immutable page blocks."""
import re
from statistics import median

from sciencepdf.extraction.core.export import content
from sciencepdf.extraction.core.store import key
from sciencepdf.review.core.review import normalized_box

SCHEMA = 1
STRUCTURE = re.compile(r'^(definition|satz|theorem|lemma|korollar|corollary|beweis|proof|beispiel|example|proposition|remark|bemerkung)\b', re.I)
KINDS = {'satz':'theorem','lemma':'theorem','korollar':'theorem','corollary':'theorem',
         'proposition':'theorem','beweis':'proof','beispiel':'example','bemerkung':'remark'}
CAPTION = re.compile(r'^(fig(?:ure)?\.?|abb(?:ildung)?\.?|table|tabelle)\s+\d', re.I)
LIST = re.compile(r'^(?:[•▪–-]|\(?[a-z\d]{1,3}[.)])\s+', re.I)
MATH = re.compile(r'\\(?:sum|prod|frac|int|begin)\b|[∑∏∫√∀∃≤≥≠²³₀₁₂]|\w\s*[_^=]\s*\w')


def region(block):
    return dict(block_id=block['id'], block_sha256=key(block), bbox=list(block['bbox']),
                coordinate_space=block['coordinate_space'])


def ordered(blocks, boxes, warnings):
    if any(boxes[b['id']] is None for b in blocks):
        warnings.append('unmapped_regions_original_order')
        return [(b, 0) for b in blocks]
    box = lambda b: boxes[b['id']]
    left = [b for b in blocks if b['kind']=='text' and box(b)[2] <= .49]
    right = [b for b in blocks if b['kind']=='text' and box(b)[0] >= .51]
    sort = lambda b: (box(b)[1],box(b)[0])
    if (min(len(left),len(right)) < 2 or
            max(min(box(b)[1] for b in left),min(box(b)[1] for b in right)) >=
            min(max(box(b)[3] for b in left),max(box(b)[3] for b in right))):
        return [(b,0) for b in sorted(blocks,key=sort)]
    warnings.append('columns_inferred')
    result, section = [], []

    def flush():
        for col in (1,2):
            result.extend((b,col) for b in section if (1 if box(b)[0]<.5 else 2)==col)
        section.clear()

    for b in sorted(blocks,key=sort):
        if box(b)[0] < .51 and box(b)[2] > .49:
            flush()
            result.append((b,0))
        else:
            section.append(b)
    flush()
    return result


def classify(block, box, typical):
    if block['kind'] != 'text':
        return ({'image_region':'figure'}.get(block['kind'],block['kind']), ['source_block_kind'])
    text = content(block).strip()
    if CAPTION.match(text):
        return 'caption', ['caption_label_inferred']
    match = STRUCTURE.match(text)
    if match:
        label = match[1].lower()
        return KINDS.get(label,label), ['structural_label_inferred']
    if MATH.search(text):
        return 'formula_candidate', ['mathematical_notation_detected']
    if LIST.match(text):
        return 'list_item', ['list_marker_inferred']
    if box and typical and box[3]-box[1] >= 1.35*typical and len(text) <= 110 and not text.endswith(('.', ';')):
        return ('heading' if box[3]-box[1] >= 1.75*typical else 'subheading'), ['line_height_proxy']
    return 'paragraph', []


def reconstruct(data, binding):
    blocks = data['blocks']
    boxes = {b['id']:normalized_box(b,data['page']) for b in blocks}
    typical = median([boxes[b['id']][3]-boxes[b['id']][1] for b in blocks
                      if b['kind']=='text' and boxes[b['id']]] or [0])
    warnings = []
    order = ordered(blocks,boxes,warnings)
    units, last, last_col = [], None, None
    for b,col in order:
        box = boxes[b['id']]
        kind,hints = classify(b,box,typical)
        merge = (kind=='paragraph' and last is not None and box is not None and col==last_col
                 and units[-1]['kind'] in ('paragraph','definition','theorem','proof','example','remark','list_item')
                 and b['coordinate_space']==units[-1]['regions'][-1]['coordinate_space']
                 and 0 <= box[1]-last[3] <= .65*typical and abs(box[0]-last[0]) <= .03
                 and not units[-1]['text'].rstrip().endswith(('.', '!', '?', '□', '∎')))
        if not merge:
            units.append(dict(id=f'u{len(units)+1:04d}',kind=kind,text='',block_ids=[],regions=[],
                              warnings=hints.copy(),manual_review=False,related_unit_ids=[]))
        unit = units[-1]
        unit['text'] += ('\n' if merge else '') + content(b)
        unit['block_ids'].append(b['id'])
        unit['regions'].append(region(b))
        unit['warnings'].extend(b['warnings'])
        if merge and 'line_grouping_inferred' not in unit['warnings']:
            unit['warnings'].append('line_grouping_inferred')
        if not box:
            unit['warnings'].append('region_not_mapped')
        last,last_col = box,col
    for i,unit in enumerate(units):
        if unit['kind'] == 'caption':
            target = 'table' if re.match(r'tab',unit['text'],re.I) else 'figure'
            candidates = []
            caption_box = boxes[unit['block_ids'][0]]
            for other in units[max(0,i-2):i]+units[i+1:i+3]:
                ob = boxes[other['block_ids'][0]]
                if (other['kind']==target and ob and caption_box and
                        min(ob[2],caption_box[2]) > max(ob[0],caption_box[0]) and
                        max(ob[1]-caption_box[3],caption_box[1]-ob[3],0) <= .08):
                    candidates.append(other)
            if len(candidates)==1:
                other = candidates[0]
                unit['related_unit_ids'].append(other['id'])
                other['related_unit_ids'].append(unit['id'])
                unit['warnings'].append('caption_link_inferred')
            else:
                unit['warnings'].append('caption_target_unclear')
    for unit in units:
        unit['warnings'] = sorted(set(unit['warnings']))
        unit['manual_review'] = bool(unit['warnings'] or unit['kind']=='formula')
    return dict(schema=SCHEMA,binding=binding,source_uri=data['page']['uri'],warnings=warnings,
                reading_order=[b['id'] for b,_ in order],units=units)
