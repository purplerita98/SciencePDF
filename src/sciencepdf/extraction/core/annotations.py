"""Import source-bound model drafts, not verification assertions."""
import json


def parse(raw, sha, physical, render_sha):
    if raw is None:
        return []
    obj = json.loads(raw)
    if (not isinstance(obj, dict) or set(obj) - {'document_sha256', 'physical', 'render_sha256', 'entries'}
            or obj.get('document_sha256') != sha or type(obj.get('physical')) is not int
            or obj['physical'] != physical or obj.get('render_sha256') != render_sha):
        raise ValueError('Annotation: Quelle oder Rendering stimmt nicht überein')
    if not isinstance(obj.get('entries'), list):
        raise ValueError('Annotation: entries muss eine Liste sein')
    blocks = []
    for row in obj['entries']:
        if not isinstance(row, dict) or row.get('kind') not in ('formula', 'figure'):
            raise ValueError('Annotation: unbekannter Typ')
        kind = row['kind']
        field = 'latex' if kind == 'formula' else 'text'
        if set(row) != {'kind', 'method', 'bbox', field} or any(not isinstance(row[k], str) or not row[k].strip() for k in ('method', field)):
            raise ValueError('Annotation: ungültige Felder; keine Verifikationsbehauptungen erlaubt')
        b = row['bbox']
        if (not isinstance(b, list) or len(b) != 4 or not all(type(v) in (float, int) and 0 <= v <= 1 for v in b)
                or not (b[0] < b[2] and b[1] < b[3])):
            raise ValueError('Annotation: ungültige normierte Bildregion')
        blocks.append(dict(row, coordinate_space='render_normalized', origin='model_interpretation',
                           warnings=['unverified_model_draft']))
    return blocks
