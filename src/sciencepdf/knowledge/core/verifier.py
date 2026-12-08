"""Decoupled verifier session: fresh context, no prover history.

The packet is assembled only from notebook state and a fresh read of the knowledge
index. Chat transcripts, model reasoning and prior verdicts are deliberately absent,
so a verifier cannot inherit the prover's argument.

Promotion stays a deterministic decision (``notebook.validate`` + ``commit``);
``judge_fn`` can only veto, never promote on its own.
"""
from .notebook import KEY, SharedNotebook


def build_verifier_packet(notebook: SharedNotebook, entry_id: str, db=None, *,
                          candidate_evidence: dict | None = None) -> dict:
    """Isolated evidence packet for one claim: no history, no prover reasoning.

    ``candidate_evidence`` is the evidence about to be submitted; it is merged into a
    copy for this packet only, so the judge sees the claim under review while the
    notebook itself stays untouched until ``commit``.
    """
    entry = notebook.get(entry_id)
    evidence = dict(entry['evidence'])
    if candidate_evidence is not None:
        evidence.update(candidate_evidence)
    dependencies = []
    for dependency in entry['depends_on']:
        record = notebook.get(dependency)
        dependencies.append({'id': record['id'], 'claim': record['claim'], 'status': record['status']})
    fresh_sources = []
    if db is not None:
        for source in evidence.get('sources') or []:
            # Defekte Alt-Eintraege werden uebersprungen: ein unvollstaendiges Packet
            # ist ein Datenproblem und darf keinen KeyError ausloesen.
            if not isinstance(source, dict) or any(k not in source for k in KEY):
                continue
            payload = db.get_source([source[k] for k in KEY])
            fresh_sources.append({'document': source['document'], 'version': source['version'],
                                  'page': source['page'], 'node': source['node'],
                                  'text': payload.get('text'),
                                  'content_sha256': payload.get('content_sha256'),
                                  'trust': payload.get('trust'),
                                  'review_approved': payload.get('review_approved')})
    return {'entry': {'id': entry['id'], 'claim': entry['claim'], 'status': entry['status'],
                      'depends_on': list(entry['depends_on']),
                      'verifier_failures': entry['verifier_failures'],
                      'evidence': evidence},
            'dependencies': dependencies,
            'fresh_sources': fresh_sources}


def verify_entry(notebook: SharedNotebook, entry_id: str, *, target_status: str,
                 evidence: dict, db=None, judge_fn=None) -> dict:
    """Deterministic gate first, optional isolated judge second, then promotion."""
    try:
        normalized, token = notebook.validate_with_token(entry_id, target_status, evidence, db)
    except ValueError as exc:
        entry = notebook.record_verifier_failure(entry_id, str(exc))
        return {'accepted': False, 'stage': 'deterministic_gate', 'status': entry['status'],
                'reason': str(exc), 'entry': entry}

    if judge_fn is None:
        entry = notebook.commit(entry_id, target_status, normalized, validation_token=token)
        return {'accepted': True, 'stage': 'deterministic_gate', 'status': entry['status'],
                'reason': 'deterministic gate passed', 'entry': entry}

    try:
        packet = build_verifier_packet(notebook, entry_id, db, candidate_evidence=normalized)
        verdict = judge_fn(packet)
    except Exception as exc:  # a broken judge is a failed verification, never an acceptance
        verdict, failure = None, f'verifier error: {exc}'
    else:
        failure = ''

    kind = verdict.get('verdict') if isinstance(verdict, dict) else None
    reason = str(verdict.get('reason', '')) if isinstance(verdict, dict) else ''

    if kind == 'accept':
        entry = notebook.commit(entry_id, target_status, normalized, validation_token=token)
        return {'accepted': True, 'stage': 'verifier', 'status': entry['status'],
                'reason': reason or 'verifier accepted', 'entry': entry}
    # Veto, Abstention oder kaputter Judge: das ungenutzte Token wird verworfen.
    notebook.discard_token(token)
    if kind == 'refute':
        entry = notebook.mark_refuted(entry_id, reason or 'verifier refuted the claim')
    elif kind == 'abstain':
        entry = notebook.mark_abstained(entry_id, reason or 'verifier abstained')
    else:
        entry = notebook.record_verifier_failure(entry_id, failure or reason or f'invalid verdict: {kind!r}')
    return {'accepted': False, 'stage': 'verifier', 'status': entry['status'],
            'reason': reason or failure or f'invalid verdict: {kind!r}', 'entry': entry}
