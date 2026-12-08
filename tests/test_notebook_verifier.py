"""Offline tests for the shared notebook, its deterministic gates and the verifier session."""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

from sciencepdf.knowledge.core.notebook import SCHEMA, STATUSES, SharedNotebook
from sciencepdf.knowledge.core.pilot52 import Task, polynomial
from sciencepdf.knowledge.core.verifier import build_verifier_packet, verify_entry

KEY = ('document', 'version', 'page', 'node')


class FakeDB:
    """Read-only stub standing in for sciencepdf.knowledge.core.Knowledge."""

    def __init__(self, nodes=None):
        self.nodes = dict(nodes or {})
        self.calls = []

    def add(self, document, version, page, node, content_sha256, *, trust='verified_region', text='t'):
        record = {'document': document, 'version': version, 'page': page, 'node': node,
                  'content_sha256': content_sha256, 'trust': trust, 'text': text,
                  'review_approved': True, 'source': {'bundle_id': 'b' + content_sha256[:8],
                                                      'document_sha256': 'd' * 64,
                                                      'render_sha256': 'r' * 64, 'physical': page}}
        self.nodes[tuple([document, version, page, node])] = record
        return record

    def get_source(self, key):
        key = tuple(key)
        self.calls.append(key)
        if key not in self.nodes:
            raise KeyError('Unknown node')
        record = self.nodes[key]
        return json.loads(json.dumps(record))


def source_of(record):
    return {k: record[k] for k in (*KEY, 'content_sha256')}


class NotebookTestBase(unittest.TestCase):
    def setUp(self):
        self.directory = Path(tempfile.mkdtemp(prefix='notebook-test-'))
        self.path = self.directory / 'notebook.json'
        self.notebook = SharedNotebook(self.path)
        self.db = FakeDB()
        self.node = self.db.add('wilf', 'v1', 40, 'n1',
                                hashlib.sha256(b'original text of node 1').hexdigest(), text='original text of node 1')

    def receipt(self, name='c', result=None, **kwargs):
        """Signed execution receipt from this very notebook instance (P1b)."""
        payload = {'status': 'ok'} if result is None else result
        return self.notebook.run_check(name, lambda: json.loads(json.dumps(payload)), **kwargs)


class PersistenceTests(NotebookTestBase):
    def test_ids_are_monotonic_and_survive_reload(self):
        first = self.notebook.add_claim('Bell numbers satisfy a recurrence')
        second = self.notebook.add_claim('Parity of B_n is periodic', depends_on=[first['id']])
        self.assertEqual((first['id'], second['id']), ('N001', 'N002'))
        self.assertEqual(first['status'], 'hypothesis')
        self.assertEqual(first['verifier_failures'], 0)
        self.assertEqual(first['evidence'], {})
        self.assertEqual(self.path.read_text(encoding='utf-8').count(SCHEMA), 1)

        reloaded = SharedNotebook(self.path)
        self.assertEqual(len(reloaded), 2)
        self.assertEqual(reloaded.get('N001')['claim'], 'Bell numbers satisfy a recurrence')
        self.assertEqual(reloaded.get('N002')['depends_on'], ['N001'])
        self.assertEqual(reloaded.add_claim('third')['id'], 'N003')

    def test_file_is_valid_json_and_written_atomically(self):
        self.notebook.add_claim('claim')
        state = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(state['schema'], SCHEMA)
        self.assertEqual(state['next_id'], 2)
        self.assertEqual(sorted(state['entries']), ['N001'])
        self.assertEqual([p.name for p in self.directory.glob('.notebook-*.tmp')], [])

    def test_empty_claim_and_read_only_copies(self):
        with self.assertRaises(ValueError):
            self.notebook.add_claim('   ')
        with self.assertRaises(ValueError):
            self.notebook.add_claim(None)  # type: ignore[arg-type]
        entry = self.notebook.add_claim('claim')
        entry['status'] = 'refuted'
        self.assertEqual(self.notebook.get('N001')['status'], 'hypothesis')
        self.notebook.list_entries()[0]['claim'] = 'mutated'
        self.assertEqual(self.notebook.get('N001')['claim'], 'claim')
        with self.assertRaises(KeyError):
            self.notebook.get('N999')


class DependencyTests(NotebookTestBase):
    def test_unknown_dependency_is_rejected(self):
        with self.assertRaises(ValueError):
            self.notebook.add_claim('child', depends_on=['N404'])

    def test_cycle_detection(self):
        a = self.notebook.add_claim('a')
        b = self.notebook.add_claim('b', depends_on=[a['id']])
        self.assertTrue(self.notebook.has_cycle(a['id'], [b['id']]))
        self.assertTrue(self.notebook.has_cycle(a['id'], [a['id']]))
        self.assertFalse(self.notebook.has_cycle(b['id'], [a['id']]))
        self.assertFalse(self.notebook.has_cycle(a['id'], []))

    def test_refuted_dependency_blocks_every_promotion(self):
        parent = self.notebook.add_claim('parent')
        child = self.notebook.add_claim('child', depends_on=[parent['id']])
        self.notebook.mark_refuted(parent['id'], 'counterexample on page 41')
        sources = [source_of(self.node)]
        with self.assertRaises(ValueError):
            self.notebook.promote_source_backed(child['id'], sources, self.db)
        with self.assertRaises(ValueError):
            self.notebook.promote_test_checked(child['id'], 'check', {'status': 'ok'},
                                               receipt=self.receipt('check'))
        with self.assertRaises(ValueError):
            self.notebook.promote_lean_verified(child['id'], exit_code=0, code='theorem t : True := trivial')
        self.assertEqual(self.notebook.get(child['id'])['status'], 'hypothesis')


class SourceGateTests(NotebookTestBase):
    def test_exact_hash_promotes(self):
        entry = self.notebook.add_claim('B_0 = 1')
        promoted = self.notebook.promote_source_backed(entry['id'], [source_of(self.node)], self.db)
        self.assertEqual(promoted['status'], 'source_backed')
        stored = promoted['evidence']['sources'][0]
        self.assertEqual(stored['content_sha256'], self.node['content_sha256'])
        self.assertEqual(stored['trust'], 'verified_region')
        self.assertEqual(stored['source'], self.node['source'])

    def test_manipulated_hash_is_rejected(self):
        entry = self.notebook.add_claim('B_0 = 1')
        altered = dict(source_of(self.node), content_sha256='0' * 64)
        with self.assertRaises(ValueError):
            self.notebook.promote_source_backed(entry['id'], [altered], self.db)
        self.assertEqual(self.notebook.get(entry['id'])['status'], 'hypothesis')

    def test_missing_node_and_missing_reader_are_rejected(self):
        entry = self.notebook.add_claim('B_0 = 1')
        missing = {'document': 'wilf', 'version': 'v1', 'page': 99, 'node': 'nope', 'content_sha256': 'a' * 64}
        with self.assertRaises(ValueError):
            self.notebook.promote_source_backed(entry['id'], [missing], self.db)
        with self.assertRaises(ValueError):
            self.notebook.promote_source_backed(entry['id'], [source_of(self.node)], None)
        with self.assertRaises(ValueError):
            self.notebook.promote_source_backed(entry['id'], [], self.db)
        self.assertEqual(self.notebook.get(entry['id'])['status'], 'hypothesis')


class TestGateTests(NotebookTestBase):
    def test_ok_result_promotes(self):
        entry = self.notebook.add_claim('1 + 1 = 2')
        receipt = self.receipt('arithmetic', {'status': 'ok', 'value': '2'})
        promoted = self.notebook.promote_test_checked(entry['id'], 'arithmetic',
                                                      {'status': 'ok', 'value': '2'}, receipt=receipt)
        self.assertEqual(promoted['status'], 'test_checked')
        self.assertEqual(promoted['evidence']['test']['check_name'], 'arithmetic')
        self.assertEqual(promoted['evidence']['test']['check_result']['value'], '2')
        self.assertNotIn('receipt_sig', promoted['evidence']['test'])

    def test_error_result_and_empty_name_are_rejected(self):
        entry = self.notebook.add_claim('1 + 1 = 3')
        with self.assertRaises(ValueError):
            self.notebook.promote_test_checked(entry['id'], 'arithmetic', {'status': 'error'})
        with self.assertRaises(ValueError):
            self.notebook.promote_test_checked(entry['id'], '  ', {'status': 'ok'})
        with self.assertRaises(ValueError):
            self.notebook.promote_test_checked(entry['id'], 'arithmetic', 'ok')  # type: ignore[arg-type]
        self.assertEqual(self.notebook.get(entry['id'])['status'], 'hypothesis')


class LeanGateTests(NotebookTestBase):
    CODE = 'theorem bell_zero : B 0 = 1 := by simp [B]'

    def test_clean_proof_promotes(self):
        entry = self.notebook.add_claim('B 0 = 1')
        promoted = self.notebook.promote_lean_verified(entry['id'], exit_code=0, code=self.CODE,
                                                       stdout='no goals')
        self.assertEqual(promoted['status'], 'lean_verified')
        lean = promoted['evidence']['lean']
        self.assertEqual(lean['code_sha256'], hashlib.sha256(self.CODE.encode('utf-8')).hexdigest())
        self.assertEqual((lean['exit_code'], lean['stdout']), (0, 'no goals'))

    def test_non_zero_exit_is_rejected(self):
        entry = self.notebook.add_claim('B 0 = 1')
        with self.assertRaises(ValueError):
            self.notebook.promote_lean_verified(entry['id'], exit_code=1, code=self.CODE)
        self.assertEqual(self.notebook.get(entry['id'])['status'], 'hypothesis')

    def test_sorry_and_axiom_are_rejected(self):
        entry = self.notebook.add_claim('B 0 = 1')
        for code in ('theorem t : B 0 = 1 := by sorry',
                     'axiom cheat : B 0 = 1\ntheorem t : B 0 = 1 := cheat',
                     'axiom\tcheat : False'):
            with self.assertRaises(ValueError, msg=code):
                self.notebook.promote_lean_verified(entry['id'], exit_code=0, code=code)
        self.assertEqual(self.notebook.get(entry['id'])['status'], 'hypothesis')

    def test_identifiers_containing_keywords_are_allowed(self):
        entry = self.notebook.add_claim('B 0 = 1')
        promoted = self.notebook.promote_lean_verified(
            entry['id'], exit_code=0, code='theorem t : B 0 = 1 := by simp [my_lemma_free, axiom_free]')
        self.assertEqual(promoted['status'], 'lean_verified')

    def test_empty_code_is_rejected(self):
        entry = self.notebook.add_claim('B 0 = 1')
        with self.assertRaises(ValueError):
            self.notebook.promote_lean_verified(entry['id'], exit_code=0, code='   ')


class VerifierTests(NotebookTestBase):
    def test_packet_is_isolated_and_uses_fresh_sources(self):
        entry = self.notebook.add_claim('B 0 = 1')
        self.notebook.promote_source_backed(entry['id'], [source_of(self.node)], self.db)
        parent = self.notebook.add_claim('parent claim')
        child = self.notebook.add_claim('child claim', depends_on=[entry['id'], parent['id']])
        self.db.calls.clear()

        packet = build_verifier_packet(self.notebook, child['id'], self.db)
        self.assertEqual(sorted(packet), ['dependencies', 'entry', 'fresh_sources'])
        self.assertEqual(sorted(packet['entry']),
                         ['claim', 'depends_on', 'evidence', 'id', 'status', 'verifier_failures'])
        self.assertEqual([d['id'] for d in packet['dependencies']], ['N001', 'N002'])
        self.assertEqual([sorted(d) for d in packet['dependencies']],
                         [['claim', 'id', 'status'], ['claim', 'id', 'status']])
        self.assertEqual(packet['fresh_sources'], [])
        self.assertEqual(self.db.calls, [])

        cited = build_verifier_packet(self.notebook, entry['id'], self.db)
        self.assertEqual(self.db.calls, [('wilf', 'v1', 40, 'n1')])
        self.assertEqual(cited['fresh_sources'][0]['text'], 'original text of node 1')
        self.assertEqual(cited['fresh_sources'][0]['review_approved'], True)
        serialized = json.dumps(packet)
        self.assertNotIn('reasoning', serialized + json.dumps(cited))
        self.assertNotIn('messages', serialized)
        self.assertNotIn('transcript', serialized)

    def test_judge_sees_candidate_evidence_and_fresh_sources(self):
        entry = self.notebook.add_claim('B_0 = 1 follows from the quoted series')
        seen = []

        def judge(packet):
            self.assertEqual(self.notebook.get(entry['id'])['status'], 'hypothesis')
            seen.append(packet)
            return {'verdict': 'accept', 'reason': 'packet matches the original text'}

        result = verify_entry(self.notebook, entry['id'], target_status='source_backed',
                              evidence={'sources': [source_of(self.node)]}, db=self.db, judge_fn=judge)
        self.assertTrue(result['accepted'])
        packet = seen[0]
        self.assertEqual(packet['entry']['status'], 'hypothesis')
        self.assertEqual(packet['entry']['evidence']['sources'][0]['content_sha256'],
                         self.node['content_sha256'])
        self.assertEqual(len(packet['fresh_sources']), 1)
        self.assertEqual(packet['fresh_sources'][0]['text'], 'original text of node 1')
        self.assertEqual(packet['fresh_sources'][0]['trust'], 'verified_region')
        self.assertEqual(self.db.calls, [('wilf', 'v1', 40, 'n1')] * 2)
        self.assertEqual(self.notebook.get(entry['id'])['status'], 'source_backed')

    def test_accept_promotes_through_deterministic_gate(self):
        entry = self.notebook.add_claim('B 0 = 1')
        verdicts = []

        def judge(packet):
            verdicts.append(packet)
            return {'verdict': 'accept', 'reason': 'proof matches the source'}

        result = verify_entry(self.notebook, entry['id'], target_status='test_checked',
                              evidence=self.receipt('arithmetic'),
                              judge_fn=judge)
        self.assertTrue(result['accepted'])
        self.assertEqual(result['stage'], 'verifier')
        self.assertEqual(result['status'], 'test_checked')
        self.assertEqual(len(verdicts), 1)
        self.assertEqual(self.notebook.get(entry['id'])['status'], 'test_checked')

    def test_gate_failure_never_calls_the_judge(self):
        entry = self.notebook.add_claim('B 0 = 1')
        called = []
        result = verify_entry(self.notebook, entry['id'], target_status='test_checked',
                              evidence={'check_name': 'arithmetic', 'check_result': {'status': 'error'}},
                              judge_fn=lambda packet: called.append(packet) or {'verdict': 'accept'})
        self.assertFalse(result['accepted'])
        self.assertEqual(result['stage'], 'deterministic_gate')
        self.assertEqual(called, [])
        self.assertEqual(self.notebook.get(entry['id'])['verifier_failures'], 1)
        self.assertEqual(self.notebook.get(entry['id'])['status'], 'hypothesis')

    def test_refute_abstain_and_invalid_verdicts(self):
        refuted = self.notebook.add_claim('wrong claim')
        result = verify_entry(self.notebook, refuted['id'], target_status='test_checked',
                              evidence=self.receipt('c'),
                              judge_fn=lambda packet: {'verdict': 'refute', 'reason': 'counterexample'})
        self.assertEqual((result['accepted'], result['status']), (False, 'refuted'))
        self.assertEqual(self.notebook.get(refuted['id'])['log'][-1]['reason'], 'counterexample')

        abstained = self.notebook.add_claim('unclear claim')
        result = verify_entry(self.notebook, abstained['id'], target_status='test_checked',
                              evidence=self.receipt('c'),
                              judge_fn=lambda packet: {'verdict': 'abstain', 'reason': 'ambiguous'})
        self.assertEqual((result['accepted'], result['status']), (False, 'abstained'))

        invalid = self.notebook.add_claim('odd judge')
        result = verify_entry(self.notebook, invalid['id'], target_status='test_checked',
                              evidence=self.receipt('c'),
                              judge_fn=lambda packet: 'accept')
        self.assertEqual((result['accepted'], result['status']), (False, 'hypothesis'))
        self.assertEqual(self.notebook.get(invalid['id'])['verifier_failures'], 1)

    def test_repeated_failures_end_in_abstained(self):
        entry = self.notebook.add_claim('repeatedly failing claim')
        failing = {'check_name': 'c', 'check_result': {'status': 'error'}}
        first = verify_entry(self.notebook, entry['id'], target_status='test_checked', evidence=failing)
        self.assertEqual(first['status'], 'hypothesis')
        second = verify_entry(self.notebook, entry['id'], target_status='test_checked', evidence=failing)
        self.assertEqual(second['status'], 'abstained')
        self.assertFalse(second['accepted'])
        self.assertEqual(self.notebook.get(entry['id'])['verifier_failures'], 2)

    def test_broken_judge_counts_as_failure(self):
        entry = self.notebook.add_claim('claim')
        def judge(packet):
            raise RuntimeError('judge crashed')

        result = verify_entry(self.notebook, entry['id'], target_status='test_checked',
                              evidence=self.receipt('c'),
                              judge_fn=judge)
        self.assertEqual((result['accepted'], result['stage']), (False, 'verifier'))
        self.assertIn('judge crashed', result['reason'])

    def test_promotions_are_persisted(self):
        entry = self.notebook.add_claim('persisted claim')
        verify_entry(self.notebook, entry['id'], target_status='source_backed',
                     evidence={'sources': [source_of(self.node)]}, db=self.db)
        reloaded = SharedNotebook(self.path)
        self.assertEqual(reloaded.get(entry['id'])['status'], 'source_backed')
        self.assertEqual(len(reloaded.get(entry['id'])['evidence']['sources']), 1)


class PilotTaskCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(tempfile.mkdtemp(prefix='notebook-task-'))
        self.notebook = SharedNotebook(self.directory / 'notebook.json')
        self.events = []

    def task(self, arm, **kwargs):
        return Task(arm, lambda *a, **k: self.events.append((a, k)), 60, **kwargs)

    def test_specs_unchanged_without_notebook(self):
        self.assertEqual(self.task('A').specs(), {})
        self.assertEqual(self.task('B').specs(), {})
        self.assertEqual(sorted(self.task('C').specs()),
                         ['science_calculate', 'science_knowledge', 'science_polynomial'])
        self.assertEqual(sorted(self.task('D').specs()),
                         ['science_calculate', 'science_knowledge', 'science_polynomial'])

    def test_notebook_tool_only_for_cd(self):
        self.assertEqual(self.task('A', notebook=self.notebook).specs(), {})
        self.assertEqual(self.task('B', notebook=self.notebook).specs(), {})
        for arm in 'CD':
            specs = self.task(arm, notebook=self.notebook).specs()
            self.assertIn('science_notebook', specs)
            description, props, required, handler = specs['science_notebook']
            self.assertEqual(required, ['action'])
            self.assertEqual(props['action']['enum'], ['add', 'get', 'list'])
            self.assertNotIn('status', props)
            self.assertTrue(callable(handler))
            self.assertTrue(description)

    def test_agent_can_only_add_and_read_hypotheses(self):
        task = self.task('C', notebook=self.notebook)
        added = task.invoke('science_notebook', {'action': 'add', 'claim': 'B 0 = 1'})
        self.assertEqual(added['status'], 'ok')
        self.assertEqual(added['entry']['id'], 'N001')
        self.assertEqual(added['entry']['status'], 'hypothesis')

        fetched = task.invoke('science_notebook', {'action': 'get', 'entry_id': 'N001'})
        self.assertEqual(fetched['entry']['claim'], 'B 0 = 1')
        listed = task.invoke('science_notebook', {'action': 'list'})
        self.assertEqual([e['id'] for e in listed['entries']], ['N001'])

        status_attempt = task.invoke('science_notebook',
                                     {'action': 'add', 'claim': 'x', 'status': 'lean_verified'})
        self.assertEqual(status_attempt['status'], 'error')
        self.assertNotIn('N002', [e['id'] for e in self.notebook.list_entries()])

        unknown = task.invoke('science_notebook', {'action': 'get', 'entry_id': 'N404'})
        self.assertEqual(unknown['status'], 'error')
        self.assertEqual(task.totals()['tool_calls'], 5)

    def test_unknown_action_is_rejected(self):
        task = self.task('C', notebook=self.notebook)
        self.assertEqual(task.invoke('science_notebook', {'action': 'promote'})['status'], 'error')


class TerminalStatusTests(NotebookTestBase):
    def test_refuted_entry_cannot_be_promoted(self):
        entry = self.notebook.add_claim('refuted claim')
        self.notebook.mark_refuted(entry['id'], 'counterexample on page 41')
        for attempt in (lambda: self.notebook.promote_source_backed(entry['id'], [source_of(self.node)], self.db),
                        lambda: self.notebook.promote_test_checked(entry['id'], 'c', {'status': 'ok'},
                                                                   receipt=self.receipt('c')),
                        lambda: self.notebook.promote_lean_verified(entry['id'], exit_code=0,
                                                                    code='theorem t : True := trivial')):
            with self.assertRaisesRegex(ValueError, 'Cannot promote terminal status: refuted'):
                attempt()
        self.assertEqual(self.notebook.get(entry['id'])['status'], 'refuted')

    def test_abstained_entry_cannot_be_promoted(self):
        entry = self.notebook.add_claim('abstained claim')
        self.notebook.mark_abstained(entry['id'], 'ambiguous wording')
        with self.assertRaisesRegex(ValueError, 'Cannot promote terminal status: abstained'):
            self.notebook.promote_source_backed(entry['id'], [source_of(self.node)], self.db)
        result = verify_entry(self.notebook, entry['id'], target_status='source_backed',
                              evidence={'sources': [source_of(self.node)]}, db=self.db)
        self.assertEqual((result['accepted'], result['stage'], result['status']),
                         (False, 'deterministic_gate', 'abstained'))
        self.assertIn('Cannot promote terminal status: abstained', result['reason'])
        self.assertEqual(self.notebook.get(entry['id'])['status'], 'abstained')


class TrustHardeningTests(NotebookTestBase):
    """P1a: Quellen-Trust, Einmal-Token, Lean-Platzhalter, abstained-Abhaengigkeit, Packet-Robustheit."""

    def _node_with_trust(self, trust, node_id):
        sha = hashlib.sha256(('text ' + node_id).encode('utf-8')).hexdigest()
        return self.db.add('wilf', 'v1', 40, node_id, sha, trust=trust, text='text ' + node_id)

    def test_source_trust_below_t1_is_rejected(self):
        for index, trust in enumerate(('T0', None)):
            node = self._node_with_trust(trust, 'low%d' % index)
            entry = self.notebook.add_claim('claim with trust %r' % (trust,))
            with self.assertRaisesRegex(ValueError, 'Insufficient source trust'):
                self.notebook.promote_source_backed(entry['id'], [source_of(node)], self.db)
            self.assertEqual(self.notebook.get(entry['id'])['status'], 'hypothesis')

    def test_allowed_source_trust_levels_are_accepted(self):
        for index, trust in enumerate(('T1', 'T3', 'verified_region')):
            node = self._node_with_trust(trust, 'ok%d' % index)
            entry = self.notebook.add_claim('claim with trust %s' % trust)
            promoted = self.notebook.promote_source_backed(entry['id'], [source_of(node)], self.db)
            self.assertEqual(promoted['status'], 'source_backed')
            self.assertEqual(promoted['evidence']['sources'][0]['trust'], trust)

    def test_commit_requires_the_matching_one_time_token(self):
        entry = self.notebook.add_claim('B 0 = 1')
        evidence = self.receipt('c')
        with self.assertRaisesRegex(ValueError, 'Invalid or missing validation token'):
            self.notebook.commit(entry['id'], 'test_checked', evidence)
        normalized, token = self.notebook.validate_with_token(entry['id'], 'test_checked', evidence)
        with self.assertRaisesRegex(ValueError, 'Invalid or missing validation token'):
            self.notebook.commit(entry['id'], 'test_checked', normalized, validation_token='foreign-token')
        with self.assertRaisesRegex(ValueError, 'Invalid or missing validation token'):
            self.notebook.commit(entry['id'], 'lean_verified', normalized, validation_token=token)
        tampered = dict(normalized, extra='later edit')
        with self.assertRaisesRegex(ValueError, 'Invalid or missing validation token'):
            self.notebook.commit(entry['id'], 'test_checked', tampered, validation_token=token)
        committed = self.notebook.commit(entry['id'], 'test_checked', normalized, validation_token=token)
        self.assertEqual(committed['status'], 'test_checked')
        with self.assertRaisesRegex(ValueError, 'Invalid or missing validation token'):
            self.notebook.commit(entry['id'], 'test_checked', normalized, validation_token=token)

    def test_commit_replaces_instead_of_merging_evidence(self):
        entry = self.notebook.add_claim('B 0 = 1')
        self.notebook.promote_test_checked(entry['id'], 'first', {'status': 'ok'},
                                           receipt=self.receipt('first'))
        self.assertIn('test', self.notebook.get(entry['id'])['evidence'])
        normalized, token = self.notebook.validate_with_token(
            entry['id'], 'lean_verified', {'exit_code': 0, 'code': 'theorem t : True := trivial'})
        committed = self.notebook.commit(entry['id'], 'lean_verified', normalized, validation_token=token)
        self.assertEqual(sorted(committed['evidence']), ['lean'])

    def test_lean_placeholders_are_rejected(self):
        codes = ('theorem t : B 0 = 1 := by sorry',
                 'theorem t : B 0 = 1 := by exact sorryAx _',
                 'axiom cheat : False',
                 'theorem t : B 0 = 1 := by admit',
                 'theorem t : B 0 = 1 := by native_decide')
        for code in codes:
            entry = self.notebook.add_claim(code)
            with self.assertRaisesRegex(ValueError, 'forbidden token'):
                self.notebook.promote_lean_verified(entry['id'], exit_code=0, code=code)
            self.assertEqual(self.notebook.get(entry['id'])['status'], 'hypothesis')

    def test_abstained_dependency_blocks_promotion(self):
        premise = self.notebook.add_claim('abstained premise')
        self.notebook.mark_abstained(premise['id'], 'ambiguous wording')
        entry = self.notebook.add_claim('dependent claim', depends_on=[premise['id']])
        with self.assertRaisesRegex(ValueError, 'refuted or abstained'):
            self.notebook.promote_test_checked(entry['id'], 'c', {'status': 'ok'},
                                               receipt=self.receipt('c'))
        self.assertEqual(self.notebook.get(entry['id'])['status'], 'hypothesis')

    def test_packet_skips_malformed_source_entries(self):
        entry = self.notebook.add_claim('claim')
        packet = build_verifier_packet(
            self.notebook, entry['id'], self.db,
            candidate_evidence={'sources': [{'document': 'wilf'}, 'junk', None, {}]})
        self.assertEqual(packet['fresh_sources'], [])

    def test_veto_discards_the_unused_token(self):
        entry = self.notebook.add_claim('claim')
        result = verify_entry(self.notebook, entry['id'], target_status='test_checked',
                              evidence=self.receipt('c'),
                              judge_fn=lambda packet: {'verdict': 'refute', 'reason': 'counterexample'})
        self.assertEqual((result['accepted'], result['status']), (False, 'refuted'))
        self.assertEqual(self.notebook._pending_tokens, {})


class ExecutionReceiptTests(NotebookTestBase):
    """P1b: test_checked nur mit signiertem Ausfuehrungsbeleg derselben Instanz."""

    def test_self_reported_result_is_rejected(self):
        entry = self.notebook.add_claim('1 + 1 = 2')
        with self.assertRaisesRegex(ValueError, 'signed execution receipt'):
            self.notebook.promote_test_checked(entry['id'], 'fancy', {'status': 'ok'})
        with self.assertRaisesRegex(ValueError, 'signed execution receipt'):
            self.notebook.validate(entry['id'], 'test_checked',
                                   {'check_name': 'fancy', 'check_result': {'status': 'ok'}})
        self.assertEqual(self.notebook.get(entry['id'])['status'], 'hypothesis')

    def test_receipts_are_bound_to_the_instance_and_the_payload(self):
        entry = self.notebook.add_claim('1 + 1 = 2')
        receipt = self.receipt('c')
        with self.assertRaisesRegex(ValueError, 'signed execution receipt'):
            self.notebook.promote_test_checked(
                entry['id'], 'c', receipt['check_result'],
                receipt=dict(receipt, receipt_sig='0' * 64))
        with self.assertRaisesRegex(ValueError, 'does not match'):
            self.notebook.promote_test_checked(entry['id'], 'c',
                                               {'status': 'ok', 'value': 'other'},
                                               receipt=receipt)
        forged = dict(receipt, check_result={'status': 'ok', 'value': 'forged'})
        with self.assertRaisesRegex(ValueError, 'signed execution receipt'):
            self.notebook.promote_test_checked(entry['id'], 'c',
                                               {'status': 'ok', 'value': 'forged'},
                                               receipt=forged)
        foreign_book = SharedNotebook(self.directory / 'foreign.json')
        foreign = foreign_book.run_check('c', lambda: {'status': 'ok'})
        with self.assertRaisesRegex(ValueError, 'signed execution receipt'):
            self.notebook.promote_test_checked(entry['id'], 'c', foreign['check_result'],
                                               receipt=foreign)
        self.assertEqual(self.notebook.get(entry['id'])['status'], 'hypothesis')

    def test_crashing_and_failing_checks_cannot_promote(self):
        entry = self.notebook.add_claim('boom')
        crashing = self.notebook.run_check('c', lambda: 1 / 0)
        self.assertEqual(crashing['check_result']['status'], 'error')
        with self.assertRaisesRegex(ValueError, 'status must be ok'):
            self.notebook.promote_test_checked(entry['id'], 'c', crashing['check_result'],
                                               receipt=crashing)
        failing = self.receipt('c', {'status': 'error', 'message': 'no'})
        with self.assertRaisesRegex(ValueError, 'status must be ok'):
            self.notebook.promote_test_checked(entry['id'], 'c', failing['check_result'],
                                               receipt=failing)
        self.assertEqual(self.notebook.get(entry['id'])['status'], 'hypothesis')

    def test_subprocess_check_runs_bounded(self):
        entry = self.notebook.add_claim('1 + 1 = 2')
        receipt = self.notebook.run_subprocess_check('print-ok',
                                                     [sys.executable, '-c', 'print("ok")'])
        self.assertEqual(receipt['check_result']['status'], 'ok')
        self.assertEqual(receipt['check_result']['stdout'].strip(), 'ok')
        promoted = self.notebook.promote_test_checked(entry['id'], 'print-ok',
                                                      receipt['check_result'], receipt=receipt)
        self.assertEqual(promoted['status'], 'test_checked')
        rejected = self.notebook.add_claim('1 + 1 = 3')
        bad = self.notebook.run_subprocess_check('exit-1',
                                                 [sys.executable, '-c', 'raise SystemExit(1)'])
        self.assertEqual(bad['check_result']['status'], 'error')
        with self.assertRaisesRegex(ValueError, 'status must be ok'):
            self.notebook.promote_test_checked(rejected['id'], 'exit-1', bad['check_result'],
                                               receipt=bad)

    def test_receipts_keep_the_notebook_byte_reproducible(self):
        other = SharedNotebook(self.directory / 'other.json')
        first = self.receipt('c')
        second = other.run_check('c', lambda: {'status': 'ok'})
        self.assertNotEqual(first['receipt_sig'], second['receipt_sig'])
        for book, receipt in ((self.notebook, first), (other, second)):
            entry = book.add_claim('1 + 1 = 2')
            book.promote_test_checked(entry['id'], 'c', receipt['check_result'], receipt=receipt)
        self.assertEqual(self.path.read_bytes(), (self.directory / 'other.json').read_bytes())
        self.assertNotIn(b'receipt_sig', self.path.read_bytes())

    def test_polynomial_checker_is_cross_platform(self):
        identity = '(x+1)^2 = x^2 + 2*x + 1'
        entry = self.notebook.add_claim(identity)
        promoted = self.notebook.run_and_promote_test_checked(
            entry['id'], 'polynomial', lambda: polynomial(identity))
        self.assertEqual(promoted['status'], 'test_checked')
        self.assertEqual(promoted['evidence']['test']['check_result']['status'], 'ok')
        self.assertIn('check', promoted['evidence']['test']['check_result'])


class StatusConstantTests(unittest.TestCase):
    def test_statuses_are_frozen(self):
        self.assertEqual(STATUSES, ('hypothesis', 'source_backed', 'test_checked',
                                    'lean_verified', 'refuted', 'abstained'))


if __name__ == '__main__':
    unittest.main()
