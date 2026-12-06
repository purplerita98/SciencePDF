"""CLI for one or more physical pages; successful pages survive other failures."""
import argparse
import json
import sys
from pathlib import Path
from subprocess import TimeoutExpired

from .pipeline import process

ROOT = Path(__file__).resolve().parents[4]


def main():
    p = argparse.ArgumentParser(description='Quellengebundene wissenschaftliche PDF-Seiten extrahieren')
    p.add_argument('pdf', type=Path)
    p.add_argument('pages', type=int, nargs='+')
    p.add_argument('--out', type=Path, default=ROOT / 'artifacts')
    p.add_argument('--printed')
    p.add_argument('--dpi', type=int, default=180)
    p.add_argument('--mode', choices=['auto', 'native', 'ocr'], default='auto')
    p.add_argument('--lang', default='eng')
    p.add_argument('--poppler')
    p.add_argument('--tesseract')
    p.add_argument('--annotations', type=Path)
    args = p.parse_args()
    output = args.out.resolve()
    if not output.is_relative_to(ROOT) or output == ROOT:
        p.error('--out muss ein Unterordner dieses Projekts sein')
    if len(args.pages) != 1 and (args.printed is not None or args.annotations is not None):
        p.error('--printed und --annotations sind nur für eine Einzelseite zulässig')
    status = 0
    for page in dict.fromkeys(args.pages):
        try:
            path, data, cached = process(args.pdf, page, output, printed=args.printed, dpi=args.dpi,
                                         mode=args.mode, lang=args.lang, poppler=args.poppler,
                                         tesseract=args.tesseract, annotations=args.annotations)
        except (ValueError, RuntimeError, OSError, TimeoutExpired) as exc:
            print(json.dumps(dict(state='failed', physical=page, error=str(exc)), ensure_ascii=False), file=sys.stderr)
            status = 1
            continue
        print(json.dumps(dict(state='cached' if cached else 'committed', bundle=str(path), physical=page,
                              route=data['page']['route'], blocks=len(data['blocks']),
                              warnings=data['page']['warnings']), ensure_ascii=False))
    return status


if __name__ == '__main__':
    raise SystemExit(main())
