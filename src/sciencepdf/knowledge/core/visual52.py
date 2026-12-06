"""Bind benchmark-approved page crops to the general Pepper tool."""
from sciencepdf.extraction.core.extract import LOCAL_POPPLER
import os, shutil
from pathlib import Path
import hashlib
from sciencepdf.extraction.core.pepper import Pepper


def factory_for(req, *, cache_dir=None):
    work = Path(__file__).resolve().parents[4] / 'knowledge-work/v52'
    sources = req['sources']
    def make(reserve):
        cache = cache_dir or work / ('pepper-cache-socratic' if req.get('port') == 8086 else 'pepper-cache')
        ocr = Pepper({k: v['path'] for k, v in sources.items()}, cache,
                     reserve_inference=reserve, poppler=Path(os.environ.get('SCIENCEPDF_PDFTOPPM') or shutil.which('pdftoppm') or LOCAL_POPPLER))
        def call(source=None, page=None, region=None, mode='read', span=None):
            if mode == 'status':
                status = ocr.status()
                return status | {'status': 'ok' if status['available'] else 'pepper_unavailable'}
            if source not in sources:
                raise ValueError('Use an approved source alias')
            approved = sources[source]
            if type(page) is not int or str(page) not in approved['pages']:
                raise ValueError('Use an approved physical page')
            if region is not None and region != approved['pages'][str(page)]['region']:
                raise ValueError('Use the exact supplied crop or omit region to read the whole page')
            with Path(approved['path']).open('rb') as f:
                if hashlib.file_digest(f, 'sha256').hexdigest() != approved['sha256']:
                    raise ValueError('Approved source hash changed')
            result = ocr.read(source, page, region, mode, reference=span)
            return result | {'status': ('cache_hit' if result.get('cache_hit') else 'inferred') if result['success'] else (result.get('error') or 'error')}
        return call
    return make
