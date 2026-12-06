"""Bounded local OCR calls with wire evidence and explicit failure classification."""
import http.client
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request

from sciencepdf.extraction.core import pepper_client as pepper
from sciencepdf.review.core.review import atomic_json

MAX_BODY = 8_000_000


def slot_state():
    try:
        slots = pepper.api('/slots', timeout=3)
        if isinstance(slots, list) and slots and all(type(s.get('is_processing')) is bool for s in slots):
            return 'busy' if any(s['is_processing'] for s in slots) else 'idle'
    except (ValueError, OSError, AttributeError):
        pass
    return 'unknown'


def call(out, body, timeout=150):
    """Keep actual response bytes (also HTTP errors and partial bodies on disconnect)."""
    raw = bytearray()
    reply = error = kind = status = None
    before = slot_state()
    started = time.perf_counter()
    try:
        if before == 'busy':
            kind, error = 'server_busy', 'PepperOCR verarbeitet bereits eine Anfrage'
        else:
            req = Request(pepper.BASE + '/v1/chat/completions', json.dumps(body).encode(),
                          {'Content-Type': 'application/json'})
            try:
                stream = pepper.OPENER.open(req, timeout=timeout)
            except HTTPError as exc:
                stream = exc
            with stream:
                status = stream.code
                while len(raw) <= MAX_BODY:
                    chunk = stream.read1(min(65536, MAX_BODY + 1 - len(raw)))
                    if not chunk:
                        break
                    raw.extend(chunk)
            if len(raw) > MAX_BODY:
                kind, error = 'response_too_large', 'OCR-Antwort überschreitet das Rohdatenlimit'
            elif not 200 <= status < 300:
                kind = 'server_busy' if status in (429, 503) else 'http_error'
                error = f'PepperOCR HTTP {status}'
            else:
                reply = json.loads(raw)
                if not isinstance(reply, dict):
                    raise ValueError('Ungültiger OCR-Antworttyp')
    except (TimeoutError, URLError, OSError, http.client.HTTPException, ValueError) as exc:
        reason = getattr(exc, 'reason', exc)
        kind = 'timeout' if isinstance(reason, TimeoutError) else 'invalid_response' if isinstance(exc, ValueError) else 'transport_error'
        error = str(exc) or type(exc).__name__
    seconds = time.perf_counter() - started
    after = slot_state() if kind in ('timeout', 'transport_error') else None
    if kind == 'timeout':
        kind = {'busy': 'timeout_generation_active', 'idle': 'timeout_cause_unknown',
                'unknown': 'timeout_server_unreachable'}[after]
    (out / 'response.raw').write_bytes(raw)
    metrics = dict(error=error, failure_kind=kind, http_status=status, slot_before=before,
                   slot_after=after, seconds=seconds, timeout_seconds=timeout,
                   response_bytes=len(raw), response_sha256=pepper.sha(raw))
    atomic_json(out / 'transport.json', metrics)
    return reply, metrics


def repetitive_leader(text):
    """Diagnostic only. Never strip or reject content based on this signal."""
    return bool(re.search(r'(?:[.·…][ \t]*){128,}', text))
