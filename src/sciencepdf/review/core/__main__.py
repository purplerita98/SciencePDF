"""Manual review web application and separately approved JSONL export."""
import argparse
from pathlib import Path

from . import review
from .server import DEFAULT_ANALYSIS, serve


def main(argv=None):
    parser = argparse.ArgumentParser(description='Visuelle Prüfung der SciencePDF-Bundles')
    sub = parser.add_subparsers(dest='action', required=True)
    for name in ('serve', 'export'):
        command = sub.add_parser(name)
        command.add_argument('bundle', type=Path, help='Ordner mit page.json, page.png und manifest.json')
        command.add_argument('--reviews', type=Path, default=Path(__file__).resolve().parents[4] / 'reviews')
        if name == 'serve':
            command.add_argument('--port', type=int, default=8765)
            command.add_argument('--analysis', type=Path, default=DEFAULT_ANALYSIS)
        else:
            command.add_argument('--out', required=True, type=Path)
    args = parser.parse_args(argv)
    bundle, data = review.open_bundle(args.bundle)
    review.ensure_review_root_outside_bundle(bundle, args.reviews)
    if args.action == 'serve':
        if not 1 <= args.port <= 65535:
            parser.error('--port muss zwischen 1 und 65535 liegen')
        serve(bundle, data, args.reviews, port=args.port, analysis_dir=args.analysis)
    else:
        path = review.export_file(bundle, data, args.reviews, args.out)
        print(f'Geprüfte JSONL exportiert: {path}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
