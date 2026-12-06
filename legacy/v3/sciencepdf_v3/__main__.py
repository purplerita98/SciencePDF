"""Analyze existing page bundles, offline unless explicitly asked to call a model."""
import argparse
import json
from pathlib import Path

from sciencepdf_review import review
from . import preflight, semantics

DEFAULT_ROOT = Path(__file__).resolve().parents[1] / 'analysis'


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('bundle', type=Path)
    p.add_argument('--analysis', type=Path, default=DEFAULT_ROOT)
    modes = p.add_mutually_exclusive_group()
    modes.add_argument('--span-model', action='store_true', help='v3.1 Span-Vorprüfung über die konfigurierte API')
    modes.add_argument('--model', action='store_true', help='Bild und Daten ausdrücklich an konfigurierte API senden')
    modes.add_argument('--import-response', type=Path, help='Extern erzeugtes Antwort-JSON lokal validieren')
    modes.add_argument('--prompt', action='store_true', help='Offline-Prompt auf stdout für eine manuelle Modellprüfung')
    args = p.parse_args(argv)
    try:
        bundle,data = review.open_bundle(args.bundle)
        structure = semantics.reconstruct(data,review.binding(bundle,data))
        if args.span_model:
            from . import spancheck
            adapter = preflight.Adapter.from_env()
            if adapter is None:
                raise ValueError('Keine Modell-API konfiguriert')
            path = spancheck.path_for(args.analysis,bundle,structure['binding'])
            if path.exists():
                raise FileExistsError(f'Vorhandenes Sidecar bleibt unverändert: {path}')
            payload = spancheck.request(adapter,bundle,data,structure)
            result = spancheck.publish(path,payload,structure['binding'],data,adapter.model)
            print(json.dumps(dict(path=str(path), findings=len(result['findings']),
                                  preview=sum(f['patch_status']=='preview' for f in result['findings']),
                                  rejected=sum(f['patch_status']=='rejected' for f in result['findings'])),ensure_ascii=False))
            return 0
        if args.prompt:
            print(preflight.make_prompt(structure,data))
            return 0
        preflight.analysis_path(args.analysis,bundle,structure['binding'])
        raw, model, transport = None, None, 'offline'
        if args.model:
            adapter = preflight.Adapter.from_env()
            if adapter is not None:
                raw, model, transport = preflight.request(adapter,bundle,data,structure), adapter.model, 'api'
        if args.import_response:
            with args.import_response.open('rb') as f:
                raw = f.read(preflight.LIMIT+1).decode('utf-8-sig')
            transport = 'imported'
        path = preflight.publish(args.analysis,bundle,structure,raw=raw,model=model,transport=transport)
        result = preflight.load(args.analysis,bundle,structure)
        print(json.dumps(dict(path=str(path),units=len(structure['units']),status=result['status'],
                              findings=len(result['findings']),visual_verified=False),ensure_ascii=False))
        return 0
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        p.exit(1,f'Analyse fehlgeschlagen: {exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
