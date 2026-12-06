"""Loopback-only web UI for manually checking immutable PDF page bundles."""
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import review

MAX_REQUEST = 120_000


DEFAULT_ANALYSIS = Path(__file__).resolve().parents[4] / 'analysis'


def state_with_analysis(bundle, data, review_dir, analysis_dir=DEFAULT_ANALYSIS):
    from . import semantics, preflight, spancheck

    state = review.ui_state(bundle, data, review_dir)
    structure = semantics.reconstruct(data, review.binding(bundle, data))
    try:
        path = spancheck.path_for(analysis_dir,bundle,structure['binding'])
        ai = (spancheck.load(path,structure['binding'],data) if path.exists()
              else preflight.load(analysis_dir, bundle, structure))
    except (ValueError, RuntimeError, OSError, KeyError, TypeError):
        ai = dict(status='invalid_sidecar', findings=[], conflicting_block_ids=[], visual_verified=False)
    from . import mathregions
    state['math_regions'] = []
    state['math_error'] = None
    try:
        math_path = mathregions.path_for(analysis_dir,bundle,structure['binding'])
        if math_path.exists():
            state['math_regions'] = mathregions.load(math_path,bundle,data,structure['binding'])
    except (ValueError, RuntimeError, OSError, KeyError, TypeError):
        state['math_error'] = 'Formel-Sidecar ungültig oder nicht zur Quelle passend.'
    state.update(structure=structure, ai=ai, progress=dict(total=len(state['blocks']),
                 resolved=sum((b['decision'] or {}).get('status') in ('approved','corrected','rejected')
                              for b in state['blocks'])))
    return state


def make_handler(bundle, data, review_dir, token, analysis_dir=DEFAULT_ANALYSIS):
    lock = threading.Lock()
    html_file = Path(__file__).with_name('review_ui.html')

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            # No untrusted request payload in log.
            super().log_message(fmt, *args)

        def _reply(self, status, body, content_type):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy',
                             "default-src 'none'; img-src 'self' data:; script-src 'self' 'unsafe-inline'; "
                             "style-src 'self' 'unsafe-inline'; connect-src 'self'; "
                             "base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status, item):
            self._reply(status, json.dumps(item, ensure_ascii=False, allow_nan=False).encode('utf-8'),
                        'application/json; charset=utf-8')

        def _host_allowed(self):
            port = self.server.server_port
            return self.headers.get('Host') in (f'127.0.0.1:{port}', f'localhost:{port}')

        def do_GET(self):
            if not self._host_allowed():
                return self._json(403, {'error': 'Ungültiger Host'})
            name = urlsplit(self.path).path
            try:
                if name == '/':
                    html = html_file.read_text(encoding='utf-8').replace('__CSRF_TOKEN__', token)
                    return self._reply(200, html.encode('utf-8'), 'text/html; charset=utf-8')
                if name == '/page.png':
                    return self._reply(200, (bundle / 'page.png').read_bytes(), 'image/png')
                if name == '/api/state':
                    return self._json(200, state_with_analysis(bundle, data, review_dir, analysis_dir))
                if name == '/verified.jsonl':
                    payload = review.verified_jsonl(bundle, data, review_dir).encode('utf-8')
                    return self._reply(200, payload, 'application/x-ndjson; charset=utf-8')
                return self._json(404, {'error': 'Unbekannter Pfad'})
            except (ValueError, RuntimeError, OSError, KeyError) as exc:
                return self._json(500, {'error': str(exc)})

        def do_POST(self):
            if not self._host_allowed():
                return self._json(403, {'error': 'Ungültiger Host'})
            if urlsplit(self.path).path != '/api/decision':
                return self._json(404, {'error': 'Unbekannter Pfad'})
            if self.headers.get('X-CSRF-Token') != token:
                return self._json(403, {'error': 'Sitzungstoken fehlt'})
            origin = self.headers.get('Origin')
            if origin not in (None, f'http://127.0.0.1:{self.server.server_port}',
                             f'http://localhost:{self.server.server_port}'):
                return self._json(403, {'error': 'Fremde Herkunft'})
            if self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json':
                return self._json(415, {'error': 'JSON erforderlich'})
            try:
                length = int(self.headers.get('Content-Length', '-1'))
                if not 0 < length <= MAX_REQUEST:
                    raise ValueError('Ungültige Request-Größe')
                payload = json.loads(self.rfile.read(length))
                allowed = {'block_id', 'status', 'reviewer', 'visual_confirmed',
                           'note', 'corrected_content', 'expected_revision'}
                if not isinstance(payload, dict) or set(payload) != allowed:
                    raise ValueError('Ungültige Entscheidungsfelder')
                with lock:
                    saved = review.save_decision(bundle, data, review_dir, **payload)
                return self._json(200, {'ok': True, 'revision': saved['revision']})
            except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                return self._json(400, {'error': str(exc)})
            except RuntimeError as exc:
                return self._json(409, {'error': str(exc)})
            except OSError as exc:
                return self._json(500, {'error': str(exc)})

    return Handler


def serve(bundle, data, review_dir, port=8765, analysis_dir=DEFAULT_ANALYSIS):
    token = secrets.token_hex(32)
    server = ThreadingHTTPServer(('127.0.0.1', port), make_handler(bundle, data, review_dir, token, analysis_dir))
    print(f'Review-Oberfläche: http://127.0.0.1:{server.server_port}/', flush=True)
    print(f'Review-Daten: {Path(review_dir).resolve()}', flush=True)
    print('Stoppen mit Strg+C. Nur lokal erreichbar; Prüfername ist nicht authentifiziert.', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
