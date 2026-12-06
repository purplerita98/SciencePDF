"""UTF-8 exports; raw PDF/OCR text is never interpreted as Markdown."""
import re


def literal(text):
    fence = '`' * max(3, 1 + max((len(x) for x in re.findall(r'`+', text)), default=0))
    return f'{fence}text\n{text}\n{fence}'


def markdown(data):
    page = data['page']
    printed = page['printed']
    lines = [f"# PDF-Seite {page['physical']}", '', f"[Original-PDF](<{page['uri']}>)", '',
             f"Gedruckte Seite ({printed['origin']}):", literal(printed['value'] or 'unbekannt'),
             '', '![Seitenrendering](page.png)', '', 'Keine Inhalte sind als visuell verifiziert freigegeben.', '']
    lines += [f"Route: `{page['route']}`. Hinweise: {', '.join(page['warnings']) or 'keine zusätzlichen Hinweise'}.", '']
    for b in data['blocks']:
        lines += [f"### {b['id']} · {b['kind']}",
                  f"Region: `{b['bbox']}` (`{b['coordinate_space']}`) · {b['origin']}",
                  f"Hinweise: {', '.join(b['warnings']) or 'keine zusätzlichen Hinweise'}.",
                  literal(content(b)), '']
    return '\n'.join(lines)


def content(block):
    if block['kind'] == 'table':
        return '\n'.join(' | '.join((cell or '').replace('\n', ' ') for cell in row) for row in block['rows'])
    return block.get('text', block.get('latex', 'Bildregion; siehe Seitenrendering.'))


def chunks(data):
    import json

    page = data['page']
    for b in data['blocks']:
        if b['kind'] == 'image_region':
            continue
        source = dict(document_sha256=data['document']['sha256'], physical=page['physical'], printed=page['printed'],
                      uri=page['uri'], bbox=b['bbox'], coordinate_space=b['coordinate_space'],
                      render_sha256=page['render']['sha256'])
        row = dict(id=f"{data['bundle_id']}:{b['id']}", text=content(b), source=source,
                   kind=b['kind'], method=b['method'], origin=b['origin'],
                   warnings=b['warnings'], verification=b['verification'])
        import json
        yield json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n'


def latex(data):
    lines = ['% Ungeprüfte LaTeX-Fragmente; nicht automatisch kompilieren.',
             f"% PDF SHA-256 {data['document']['sha256']} / physische Seite {data['page']['physical']}"]
    for b in data['blocks']:
        if b['kind'] == 'formula':
            lines += [f"% {b['id']} · {b['coordinate_space']} {b['bbox']}", b['latex'], '']
    return '\n'.join(lines) + '\n'
