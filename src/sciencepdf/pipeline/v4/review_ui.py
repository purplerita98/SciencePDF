"""Starter fuer die Gruppen-Review-WebUI.

Aendert web.py / review_engine.py / web.html NICHT: nutzt web._server (ReviewEngine, CSRF, Origin-Pruefung)
und ersetzt nur HTML und CSP-Hashes durch review_ui.html. Nur Loopback.
Standardmaessig sind nur Run-Kopien unter ui-work/ zulaessig (kein Schreiben in produktive Review-Daten).
"""
import argparse, base64, hashlib, re
from pathlib import Path
from . import web

ROOT = Path(__file__).resolve().parents[4]
UI_HTML = Path(__file__).with_name('review_ui.html')
SAFE_ROOT = ROOT / 'ui-work'


def csp_for(html: bytes) -> str:
    def directive(tag):
        body, = re.findall(rb'<' + tag.encode() + rb'>(.*?)</' + tag.encode() + rb'>', html, re.DOTALL)
        return f"{tag}-src 'sha256-{base64.b64encode(hashlib.sha256(body).digest()).decode('ascii')}'"
    return '; '.join(("default-src 'none'", directive('script'), directive('style'), "img-src 'self'",
                      "connect-src 'self'", "base-uri 'none'", "form-action 'none'", "frame-ancestors 'none'", "object-src 'none'"))


def make_server(run, port):
    server = web._server(run, port)          # ReviewEngine + Token + Origin/Host-Pruefung wie im Kern
    html = UI_HTML.read_text(encoding='utf-8').encode('utf-8')
    server.html, server.csp = html, csp_for(html)
    return server


def serve(run, port):
    with make_server(run, port) as server:
        print(f'Open http://{server.host}/ to review this run copy.', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    ap = argparse.ArgumentParser(description='SciencePDF Gruppen-Review-WebUI (Loopback)')
    ap.add_argument('run', type=Path, help='Kopie eines Runs unter ui-work/')
    ap.add_argument('--port', type=int, default=18765)
    ap.add_argument('--allow-outside-ui-work', action='store_true', help='NUR bewusst: produktiven Run direkt bearbeiten')
    a = ap.parse_args()
    run = a.run.resolve()
    if not a.allow_outside_ui_work and not run.is_relative_to(SAFE_ROOT.resolve()):
        ap.error('Run muss unter ui-work/ liegen (Kopie verwenden) oder --allow-outside-ui-work setzen')
    serve(run, a.port)


if __name__ == '__main__':
    main()
