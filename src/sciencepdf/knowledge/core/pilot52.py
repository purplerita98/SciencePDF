"""Task-scoped tools for the isolated SciencePDF Hermes pilot."""
import json
import operator
import os
import shutil
import subprocess
import sys
from pathlib import Path
from threading import RLock
from time import perf_counter

from . import hermes51
from .retrieval51 import KEY, Session, reader

HELPER_ENV = 'SCIENCEPDF_SYMPY_PYTHON'


def helper_python() -> list[str]:
    """Interpreter fuer den begrenzten SymPy-Helfer.

    Der Pilot laeuft im Hermes-Env, und dem fehlt `sympy`; mit `sys.executable` wuerde der
    Helfer deshalb zu `inconclusive` degradieren. Reihenfolge: explizit ueber
    `SCIENCEPDF_SYMPY_PYTHON`, unter Windows der `py`-Launcher mit der Vollsuite (`-3.13`,
    dort liegt SymPy), sonst der laufende Interpreter (Linux/CI).
    """
    explicit = os.environ.get(HELPER_ENV)
    if explicit:
        return [explicit]
    if os.name == 'nt' and shutil.which('py'):
        return ['py', '-3.13']
    return [sys.executable]


def polynomial(identity) -> dict:
    if not isinstance(identity, str) or not 1 <= len(identity) <= 140:
        raise ValueError('Expected a polynomial identity (up to 140 characters)')
    cmd = helper_python() + [
        '-B', '-c',
        'import json,sys; from sciencepdf.review.core.mathregions import symbolic; '
        'print(json.dumps(symbolic(sys.argv[1])))', identity]
    try:
        response = subprocess.run(cmd, cwd=Path(__file__).resolve().parents[4], capture_output=True,
                                  text=True, timeout=5, check=True)
        result = json.loads(response.stdout)
    except (subprocess.SubprocessError, OSError, ValueError):
        return {'status': 'error', 'message': 'Bounded polynomial checker unavailable'}
    return {'status': 'ok', 'check': result}


def arithmetic(op, a, b):
    functions = {'add': operator.add, 'subtract': operator.sub,
                 'multiply': operator.mul, 'divide': operator.truediv,
                 'power': operator.pow}
    if op not in functions or any(type(x) is not int or abs(x) > 10**9 for x in (a, b)):
        raise ValueError('Use supported operation and bounded integers')
    if op == 'power' and not 0 <= b <= 100:
        raise ValueError('Exponent must be 0..100')
    if op == 'divide':
        from fractions import Fraction
        return str(Fraction(a, b))
    return str(functions[op](a, b))


class Task:
    def __init__(self, arm, log, seconds, visual=False, pepper_factory=None, notebook=None):
        if arm not in 'ABCD' or len(arm) != 1:
            raise ValueError('Invalid arm')
        self.arm = arm
        self.log = log
        self.seconds = seconds
        self.deadline = perf_counter() + seconds
        self.lock = RLock()
        self.calls = self.inferences = 0
        self.inference_limit = 3 if visual else 2
        self.failures = {}
        self.stopped = None
        self.interrupt = lambda: None
        self.db = self.session = None
        self.pepper = pepper_factory(self.reserve) if arm == 'D' and pepper_factory else None
        self.notebook = notebook

    def reserve(self):
        with self.lock:
            if self.stopped or self.inferences >= self.inference_limit or perf_counter() >= self.deadline:
                return False
            self.inferences += 1
            return True

    def _knowledge(self, action, query=None, hit=None):
        if self.session is None:
            self.db = reader()
            self.session = Session(self.db)
        s = self.session
        if action == 'list':
            docs = self.db.list_documents()
            for doc in docs:
                self.db._check(doc['document'], doc['version'])
            return {'status': 'ok', 'documents': [{k: d[k] for k in ('document', 'version', 'pages')} for d in docs]}
        if action == 'search':
            r = hermes51.dispatch(s, {'action': 'search', 'query': query})
            return r | {'hits': [x | {'hit': self._hits.index(tuple(x[k] for k in KEY)) + 1} for x in r['hits']]}
        if type(hit) is not int or not 1 <= hit <= len(self._hits):
            raise ValueError('Use the numeric hit from search')
        key = self._hits[hit - 1]
        if action == 'context':
            return hermes51.dispatch(s, {'action': 'context', 'hit': dict(zip(KEY, key))})
        if action == 'review':
            return {'status': 'ok', 'review': self.db.get_review_status(key)}
        if action == 'source':
            r = self.db.get_source(key)
            return {'status': 'ok', 'citation': {k: r[k] for k in (*KEY, 'content_sha256', 'trust', 'source', 'source_geometry')}}
        raise ValueError('Unknown knowledge action')

    @property
    def _hits(self):
        return list(self.session.seen)

    def _notebook(self, action, claim=None, depends_on=None, entry_id=None):
        """Hypotheses only: adding and reading claims, never setting a verified status."""
        if self.notebook is None:
            raise ValueError('No shared notebook configured')
        if action == 'add':
            return {'status': 'ok', 'entry': self.notebook.add_claim(claim, depends_on)}
        if action == 'get':
            if not isinstance(entry_id, str) or not entry_id:
                raise ValueError('Use an entry_id from add or list')
            return {'status': 'ok', 'entry': self.notebook.get(entry_id)}
        if action == 'list':
            return {'status': 'ok', 'entries': self.notebook.list_entries()}
        raise ValueError('Unknown notebook action')

    def specs(self):
        if self.arm in 'AB':
            return {}
        str_ = {'type': 'string'}
        int_ = {'type': 'integer'}
        return {
            'science_knowledge': ('Search Wilf (English terms), list documents, or inspect a returned hit.',
              {'action': {'enum': ['search', 'context', 'source', 'review', 'list'], **str_}, 'query': str_, 'hit': int_}, ['action'], self._knowledge),
            'science_calculate': ('Exact integer arithmetic or fraction division.',
              {'op': {'enum': ['add', 'subtract', 'multiply', 'divide', 'power'], **str_}, 'a': int_, 'b': int_}, ['op', 'a', 'b'], arithmetic),
            'science_polynomial': ('Check a small polynomial identity over Q in x,y,z; use ^ for powers.',
              {'identity': str_}, ['identity'], polynomial),
            **({'science_notebook': ('Record a hypothesis, or read recorded notebook entries and their statuses.',
              {'action': {'enum': ['add', 'get', 'list'], **str_}, 'claim': str_, 'entry_id': str_,
               'depends_on': {'type': 'array', 'items': str_}}, ['action'], self._notebook)} if self.notebook is not None and self.arm in 'CD' else {}),
            **({'science_pepper': ('Read an allowed original source by alias, physical page and optional supplied region. Output is OCR, not verified truth.',
              {'source': str_, 'page': int_, 'region': {'type': 'array', 'items': int_, 'minItems': 4, 'maxItems': 4},
               'mode': {'enum': ['read', 'table', 'verify', 'status'], **str_}, 'span': str_}, [], self.pepper)} if self.pepper else {})}

    def invoke(self, name, args):
        started = perf_counter()
        with self.lock:
            if self.stopped or self.calls >= 12 or started >= self.deadline:
                self.stopped = self.stopped or 'task budget exhausted'
                self.interrupt()
                return {'status': 'error', 'message': self.stopped}
            self.calls += 1
            key = json.dumps([name, args], sort_keys=True)
            try:
                _, props, required, fn = self.specs()[name]
                if not required or all(k in args for k in required):
                    if not args.keys() <= props.keys():
                        raise ValueError('Unknown arguments')
                    result = fn(**args)
                else:
                    raise ValueError('Missing required arguments')
                if not isinstance(result, dict):
                    result = {'status': 'ok', 'value': result}
            except (TypeError, KeyError, ValueError, RuntimeError, ArithmeticError, OSError) as e:
                result = {'status': 'error', 'message': str(e)}
            self.log('tool', name=name, args=args, result=result, seconds=perf_counter()-started)
            if result.get('status') not in ('ok', 'cache_hit', 'inferred', 'success'):
                self.failures[key] = self.failures.get(key, 0) + 1
                if self.failures[key] >= 2:
                    self.stopped = 'repeated identical unsuccessful tool call'
                    self.interrupt()
            return result

    def totals(self):
        return {'tool_calls': self.calls, 'pepper_attempts': self.inferences,
                'searches': self.session.searches if self.session else 0,
                'contexts': self.session.contexts if self.session else 0,
                'context_chars': self.session.characters if self.session else 0,
                'stop': self.stopped}
