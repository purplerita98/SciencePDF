"""Persistent, dependency-tracked shared notebook with deterministic evidence gates.

The notebook is one JSON file (atomic replace, no timestamps, sorted keys) so that
runs stay byte-reproducible. The knowledge index remains read-only: only
``db.get_source`` is consulted, never written.

A claim reaches a verified status only through a deterministic gate in this module;
model verdicts can veto (see ``verifier.py``) but never promote on their own.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import tempfile
from copy import deepcopy
from pathlib import Path

SCHEMA = 'sciencepdf-notebook-v1'
STATUSES = ('hypothesis', 'source_backed', 'test_checked', 'lean_verified', 'refuted', 'abstained')
PROMOTIONS = ('source_backed', 'test_checked', 'lean_verified')
KEY = ('document', 'version', 'page', 'node')
# Quellen unterhalb von T1 sind Entwuerfe bzw. ungepruefter Modelltext; sie duerfen
# keinen quellengebundenen Beleg tragen (T0 = vom Kontrolltext abweichend).
ALLOWED_SOURCE_TRUST = ('T1', 'T2', 'T3', 'verified_region', 'verified_no_region')
FORBIDDEN_LEAN = tuple(re.compile(pattern) for pattern in (
    r'\bsorry\b', r'\bsorryAx\b', r'\baxiom\b', r'\badmit\b', r'\bnative_decide\b'))


def _copy(value):
    return deepcopy(value)


def _canonical(value):
    """Canonical JSON that binds a validation token to exactly one gated result."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


class SharedNotebook:
    def __init__(self, path, *, max_failures: int = 2):
        self.path = Path(path)
        self.max_failures = int(max_failures)
        if self.max_failures < 1:
            raise ValueError('max_failures must be at least 1')
        self._state = self._load()
        # Einmal-Tokens aus validate_with_token(); nur im Speicher, nie persistiert.
        self._pending_tokens: dict[str, tuple[str, str, str]] = {}
        # HMAC-Secret fuer Ausfuehrungsbelege; pro Instanz zufaellig, nie in der Datei.
        self._exec_secret: bytes = secrets.token_bytes(32)

    # --- persistence -------------------------------------------------------

    def _load(self):
        if not self.path.exists():
            return {'schema': SCHEMA, 'next_id': 1, 'entries': {}}
        data = json.loads(self.path.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or data.get('schema') != SCHEMA:
            raise ValueError('Unsupported notebook schema')
        entries = data.get('entries')
        if not isinstance(entries, dict):
            raise ValueError('Notebook entries must be an object')
        data.setdefault('next_id', 1)
        for entry in entries.values():
            entry.setdefault('claim', '')
            entry.setdefault('status', 'hypothesis')
            entry.setdefault('depends_on', [])
            entry.setdefault('verifier_failures', 0)
            entry.setdefault('evidence', {})
            entry.setdefault('log', [])
            if entry['status'] not in STATUSES:
                raise ValueError(f"Unknown notebook status: {entry['status']!r}")
        return data

    def _save(self):
        payload = json.dumps(self._state, ensure_ascii=False, indent=2, sort_keys=True) + '\n'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=str(self.path.parent), prefix='.notebook-', suffix='.tmp')
        try:
            with os.fdopen(handle, 'w', encoding='utf-8', newline='\n') as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

    # --- reading -----------------------------------------------------------

    def __len__(self):
        return len(self._state['entries'])

    def _entry(self, entry_id):
        if not isinstance(entry_id, str) or entry_id not in self._state['entries']:
            raise KeyError(f'Unknown notebook entry: {entry_id!r}')
        return self._state['entries'][entry_id]

    def get(self, entry_id: str) -> dict:
        return _copy(self._entry(entry_id))

    def list_entries(self) -> list[dict]:
        return _copy([self._state['entries'][key] for key in sorted(self._state['entries'])])

    # --- graph -------------------------------------------------------------

    def _dependencies(self, entry_id):
        return self._state['entries'][entry_id]['depends_on']

    def has_cycle(self, entry_id: str, new_deps: list) -> bool:
        """True if linking ``entry_id`` to ``new_deps`` closes a dependency cycle."""
        if not isinstance(new_deps, (list, tuple)):
            raise ValueError('depends_on must be a list of entry ids')
        entries = self._state['entries']
        pending = [dep for dep in new_deps if isinstance(dep, str)]
        seen = set()
        while pending:
            current = pending.pop(0)
            if current == entry_id:
                return True
            if current in seen:
                continue
            seen.add(current)
            if current in entries:
                pending.extend(dep for dep in entries[current]['depends_on'] if dep not in seen)
        return False

    def _check_dependencies(self, entry):
        for dependency in entry['depends_on']:
            if dependency not in self._state['entries']:
                raise ValueError(f'Unknown dependency: {dependency}')
        blocked = [dep for dep in entry['depends_on']
                   if self._state['entries'][dep]['status'] in ('refuted', 'abstained')]
        if blocked:
            detail = ', '.join(
                f"{dep} ({self._state['entries'][dep]['status']})" for dep in sorted(blocked))
            raise ValueError('Depends on refuted or abstained entry: ' + detail)

    # --- writing claims ----------------------------------------------------

    def add_claim(self, claim: str, depends_on: list | None = None) -> dict:
        if not isinstance(claim, str) or not claim.strip():
            raise ValueError('Claim must be a non-empty string')
        dependencies = []
        if depends_on is not None:
            if not isinstance(depends_on, (list, tuple)):
                raise ValueError('depends_on must be a list of entry ids')
            for dependency in depends_on:
                if not isinstance(dependency, str) or dependency not in self._state['entries']:
                    raise ValueError(f'Unknown dependency: {dependency!r}')
                if dependency not in dependencies:
                    dependencies.append(dependency)
        entry_id = f'N{int(self._state["next_id"]):03d}'
        entry = {'id': entry_id, 'claim': claim.strip(), 'status': 'hypothesis', 'depends_on': dependencies,
                 'verifier_failures': 0, 'evidence': {}, 'log': []}
        self._state['entries'][entry_id] = entry
        self._state['next_id'] = int(self._state['next_id']) + 1
        self._save()
        return _copy(entry)

    # --- deterministic gates ----------------------------------------------

    def validate(self, entry_id: str, target_status: str, evidence: dict, db=None) -> dict:
        """Check one gate without mutating state; return normalized evidence."""
        entry = self._entry(entry_id)
        if target_status not in PROMOTIONS:
            raise ValueError(f'Unknown promotion target: {target_status!r}')
        if entry['status'] in ('refuted', 'abstained'):
            raise ValueError(f"Cannot promote terminal status: {entry['status']}")
        self._check_dependencies(entry)
        evidence = evidence if isinstance(evidence, dict) else {}
        if target_status == 'source_backed':
            return {'sources': self._verified_sources(evidence, db)}
        if target_status == 'test_checked':
            return {'test': self._verified_test(evidence)}
        return {'lean': self._verified_lean(evidence)}

    def _verified_sources(self, evidence, db):
        sources = evidence.get('sources')
        if not isinstance(sources, (list, tuple)) or not sources:
            raise ValueError('At least one source is required')
        if db is None:
            raise ValueError('A knowledge reader is required to verify sources')
        verified = []
        for source in sources:
            if not isinstance(source, dict) or any(not isinstance(source.get(k), (str, int)) for k in KEY):
                raise ValueError('Source must name document, version, page and node')
            claimed = source.get('content_sha256')
            if not isinstance(claimed, str) or not claimed:
                raise ValueError('Source must carry content_sha256')
            key = [source[k] for k in KEY]
            try:
                payload = db.get_source(key)
            except (KeyError, LookupError, OSError, ValueError) as exc:
                raise ValueError(f'Source not readable: {key}') from exc
            if not isinstance(payload, dict) or payload.get('content_sha256') != claimed:
                raise ValueError(f'Source hash does not match the index: {key}')
            trust = payload.get('trust')
            if trust not in ALLOWED_SOURCE_TRUST:
                raise ValueError(f'Insufficient source trust: {trust!r}')
            verified.append({'document': source['document'], 'version': source['version'],
                             'page': source['page'], 'node': source['node'],
                             'content_sha256': claimed, 'trust': trust,
                             'source': _copy(payload.get('source'))})
        return verified

    # --- signed execution receipts ----------------------------------------

    def _sign_receipt(self, payload: dict) -> str:
        """HMAC over the canonical receipt; the secret never leaves this instance."""
        return hmac.new(self._exec_secret, _canonical(payload).encode('utf-8'),
                        hashlib.sha256).hexdigest()

    def run_check(self, check_name: str, runner, *, input_spec: dict | None = None) -> dict:
        """Execute ``runner()`` once and return a signed, tamper-evident receipt.

        Das Secret lebt nur in dieser Instanz: ein Beleg aus einer anderen
        SharedNotebook-Instanz oder ein nachtraeglich geaenderter check_result
        scheitert am Gate. Die Signatur selbst wird nie persistiert.
        """
        if not isinstance(check_name, str) or not check_name.strip():
            raise ValueError('check_name must be a non-empty string')
        if not callable(runner):
            raise ValueError('runner must be callable')
        try:
            result = runner()
        except Exception as exc:  # a crashing check is a failed check, never a pass
            result = {'status': 'error', 'message': str(exc)}
        if not isinstance(result, dict):
            result = {'status': 'error', 'message': 'Check runner must return a dict'}
        try:
            output_sha256 = hashlib.sha256(_canonical(result).encode('utf-8')).hexdigest()
        except (TypeError, ValueError):
            result = {'status': 'error', 'message': 'Check result is not canonical JSON'}
            output_sha256 = hashlib.sha256(_canonical(result).encode('utf-8')).hexdigest()
        body = {'check_name': check_name.strip(), 'check_result': _copy(result),
                'input_spec': _copy(input_spec or {}), 'output_sha256': output_sha256}
        return dict(body, receipt_sig=self._sign_receipt(body))

    def run_subprocess_check(self, check_name: str, cmd, *, timeout: float = 5.0, cwd=None) -> dict:
        """Bounded subprocess check: no shell, hard timeout, signed receipt."""
        if not isinstance(cmd, (list, tuple)) or not cmd:
            raise ValueError('cmd must be a non-empty list')

        def runner():
            proc = subprocess.run(list(cmd), capture_output=True, text=True,
                                  timeout=timeout, cwd=cwd)
            return {'status': 'ok' if proc.returncode == 0 else 'error',
                    'exit_code': proc.returncode, 'stdout': proc.stdout, 'stderr': proc.stderr}

        spec = {'cmd': [str(part) for part in cmd], 'timeout': timeout,
                'cwd': str(cwd) if cwd is not None else None}
        return self.run_check(check_name, runner, input_spec=spec)

    def _verified_test(self, evidence):
        name = evidence.get('check_name')
        result = evidence.get('check_result')
        if not isinstance(name, str) or not name.strip():
            raise ValueError('check_name must be a non-empty string')
        if not isinstance(result, dict) or result.get('status') != 'ok':
            raise ValueError('check_result status must be ok')
        output_sha256 = evidence.get('output_sha256')
        signature = evidence.get('receipt_sig')
        failure = 'test_checked requires a valid signed execution receipt from run_check()'
        if not isinstance(output_sha256, str) or not isinstance(signature, str):
            raise ValueError(failure)
        body = {'check_name': name.strip(), 'check_result': _copy(result),
                'input_spec': _copy(evidence.get('input_spec') or {}),
                'output_sha256': output_sha256}
        try:
            expected = hashlib.sha256(_canonical(result).encode('utf-8')).hexdigest()
        except (TypeError, ValueError):
            raise ValueError(failure) from None
        if output_sha256 != expected:
            raise ValueError(failure)
        if not hmac.compare_digest(signature, self._sign_receipt(body)):
            raise ValueError(failure)
        # receipt_sig verfaellt hier bewusst: persistiert wird nur Deterministik.
        return body

    @staticmethod
    def _verified_lean(evidence):
        exit_code = evidence.get('exit_code')
        code = evidence.get('code')
        stdout = evidence.get('stdout', '')
        if exit_code != 0 or isinstance(exit_code, bool):
            raise ValueError('Lean check requires exit_code 0')
        if not isinstance(code, str) or not code.strip():
            raise ValueError('Lean check requires non-empty code')
        for pattern in FORBIDDEN_LEAN:
            if pattern.search(code):
                raise ValueError(f'Lean code contains forbidden token: {pattern.pattern}')
        return {'code_sha256': hashlib.sha256(code.encode('utf-8')).hexdigest(),
                'exit_code': 0, 'stdout': stdout if isinstance(stdout, str) else str(stdout)}

    def validate_with_token(self, entry_id: str, target_status: str, evidence: dict,
                            db=None) -> tuple[dict, str]:
        """validate() plus a one-time token that binds exactly this result to commit()."""
        normalized = self.validate(entry_id, target_status, evidence, db)
        token = secrets.token_urlsafe(24)
        self._pending_tokens[token] = (entry_id, target_status, _canonical(normalized))
        return normalized, token

    def discard_token(self, token: str) -> None:
        """Drop a binding that will not be used (veto, abstention or a broken judge)."""
        self._pending_tokens.pop(token, None)

    def commit(self, entry_id: str, target_status: str, evidence: dict, *,
               validation_token: str | None = None) -> dict:
        """Apply evidence that validate_with_token() bound to exactly this result.

        Ohne passendes Token schreibt niemand einen Status: die Bindung umfasst
        Eintrag, Zielstatus und das kanonische JSON der normalisierten Evidenz, und
        ein Token ist nach dem ersten commit() verbraucht.
        """
        if not isinstance(validation_token, str):
            raise ValueError('Invalid or missing validation token')
        bound = self._pending_tokens.get(validation_token)
        if bound is None or bound != (entry_id, target_status, _canonical(evidence)):
            raise ValueError('Invalid or missing validation token')
        self._pending_tokens.pop(validation_token)
        entry = self._entry(entry_id)
        if target_status not in PROMOTIONS:
            raise ValueError(f'Unknown promotion target: {target_status!r}')
        entry['status'] = target_status
        entry['evidence'] = _copy(evidence)
        entry['log'].append({'event': 'promoted', 'status': target_status})
        self._save()
        return _copy(entry)

    def promote_source_backed(self, entry_id: str, sources: list, db) -> dict:
        evidence, token = self.validate_with_token(entry_id, 'source_backed', {'sources': sources}, db)
        return self.commit(entry_id, 'source_backed', evidence, validation_token=token)

    def promote_test_checked(self, entry_id: str, check_name: str, check_result: dict,
                             *, receipt: dict | None = None) -> dict:
        """Promote only with the signed receipt that run_check() produced."""
        failure = 'test_checked requires a valid signed execution receipt from run_check()'
        if not isinstance(receipt, dict):
            raise ValueError(failure)
        expected_name = check_name.strip() if isinstance(check_name, str) else check_name
        if receipt.get('check_name') != expected_name:
            raise ValueError('Receipt check_name does not match the submitted check')
        if receipt.get('check_result') != check_result:
            raise ValueError('Receipt check_result does not match the submitted result')
        evidence, token = self.validate_with_token(entry_id, 'test_checked', dict(receipt))
        return self.commit(entry_id, 'test_checked', evidence, validation_token=token)

    def run_and_promote_test_checked(self, entry_id: str, check_name: str, runner, *,
                                     input_spec: dict | None = None) -> dict:
        """Run the check once, then promote with its own signed receipt."""
        receipt = self.run_check(check_name, runner, input_spec=input_spec)
        return self.promote_test_checked(entry_id, check_name, receipt['check_result'],
                                         receipt=receipt)

    def promote_lean_verified(self, entry_id: str, *, exit_code: int, code: str, stdout: str = '') -> dict:
        evidence, token = self.validate_with_token(
            entry_id, 'lean_verified', {'exit_code': exit_code, 'code': code, 'stdout': stdout})
        return self.commit(entry_id, 'lean_verified', evidence, validation_token=token)

    # --- negative outcomes -------------------------------------------------

    def record_verifier_failure(self, entry_id: str, reason: str) -> dict:
        entry = self._entry(entry_id)
        entry['verifier_failures'] = int(entry['verifier_failures']) + 1
        entry['log'].append({'event': 'verifier_failure', 'reason': str(reason),
                             'failures': entry['verifier_failures']})
        if entry['verifier_failures'] >= self.max_failures:
            entry['status'] = 'abstained'
            entry['log'].append({'event': 'abstained', 'reason': 'verifier failure limit reached'})
        self._save()
        return _copy(entry)

    def mark_refuted(self, entry_id: str, reason: str) -> dict:
        return self._negative(entry_id, 'refuted', reason)

    def mark_abstained(self, entry_id: str, reason: str) -> dict:
        return self._negative(entry_id, 'abstained', reason)

    def _negative(self, entry_id, status, reason):
        entry = self._entry(entry_id)
        entry['status'] = status
        entry['log'].append({'event': status, 'reason': str(reason)})
        self._save()
        return _copy(entry)
