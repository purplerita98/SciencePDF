"""Offline tests for agent52.worker: no LLM server, no real Hermes installation."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from sciencepdf.knowledge.core import agent52
from sciencepdf.knowledge.core.pilot52 import Task

REGISTRY_STUB = '''"""Stub of the Hermes tool registry for offline tests."""
class Registry:
    def __init__(self):
        self.entries = {}

    def register(self, name, toolset, schema, handler):
        self.entries[name] = {'toolset': toolset, 'schema': schema, 'handler': handler}

    def names(self):
        return sorted(self.entries)


registry = Registry()
'''

RUN_AGENT_STUB = '''"""Stub of Hermes AIAgent for offline tests."""
import json
from tools.registry import registry

SCRIPT = []
INSTANCES = []


class AIAgent:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.tools = [{'type': 'function', 'function': {'name': name}} for name in registry.names()]
        self.interrupt = lambda: None
        self.session_id = 'stub-session'
        self.session_prompt_tokens = 11
        self.session_completion_tokens = 22
        self.session_reasoning_tokens = 0
        self.session_api_calls = 1
        self.prompts = []
        self.tool_results = []
        INSTANCES.append(self)

    def _build_api_kwargs(self, *args, **kwargs):
        return {'model': self.kwargs.get('model')}

    def run_conversation(self, prompt):
        self.prompts.append(prompt)
        for name, arguments in SCRIPT:
            handler = registry.entries[name]['handler']
            self.tool_results.append((name, json.loads(handler(arguments))))
        return 'stub final answer'
'''

BASE_TOOLS = ['science_calculate', 'science_knowledge', 'science_polynomial']


def _drop_stub_modules():
    for name in [n for n in sys.modules if n == 'run_agent' or n == 'tools' or n.startswith('tools.')]:
        del sys.modules[name]


class WorkerTestBase(unittest.TestCase):
    def setUp(self):
        self.directory = Path(tempfile.mkdtemp(prefix='agent52-test-'))
        self.addCleanup(shutil.rmtree, self.directory, True)
        self.tree = self.directory / 'hermes'
        (self.tree / 'tools').mkdir(parents=True)
        (self.tree / 'tools' / 'registry.py').write_text(REGISTRY_STUB, encoding='utf-8')
        (self.tree / 'run_agent.py').write_text(RUN_AGENT_STUB, encoding='utf-8')
        self.saved_path = list(sys.path)
        _drop_stub_modules()
        sys.path.insert(0, str(self.tree))

        def restore():
            sys.path[:] = self.saved_path
            _drop_stub_modules()

        self.addCleanup(restore)

    def make_run(self, arm, notebook, base_url='http://127.0.0.1:8081/v1'):
        run = self.directory / f'run-{arm}-{int(notebook)}-{len(list(self.directory.glob("run-*")))}'
        run.mkdir()
        request = {'base_url': base_url, 'arm': arm, 'seconds': 60, 'visual': False,
                   'prompt': 'Test prompt', 'model': 'stub-model', 'hermes_tree': str(self.tree),
                   'notebook': notebook, 'case': 'case-1', 'port': 8081, 'dataset_sha256': 'f' * 64,
                   'sources': {}}
        (run / 'request.json').write_text(json.dumps(request), encoding='utf-8')
        return run

    @contextmanager
    def isolated(self, run, **overrides):
        env = {'HERMES_HOME': str(run / 'profile'), 'HERMES_DISABLE_LAZY_INSTALLS': '1'}
        env.update(overrides)
        with mock.patch.dict(os.environ, env):
            yield

    @staticmethod
    def trace(run):
        return [json.loads(line) for line in (run / 'trace.jsonl').read_text(encoding='utf-8').splitlines()]

    def events(self, run, name):
        return [event for event in self.trace(run) if event['event'] == name]

    def stub(self):
        import run_agent
        getattr(run_agent, 'INSTANCES').clear()
        setattr(run_agent, 'SCRIPT', [])
        return run_agent

    @staticmethod
    def last(module):
        return getattr(module, 'INSTANCES')[-1]


class ArmCTests(WorkerTestBase):
    def test_without_notebook_keeps_the_base_catalog(self):
        run = self.make_run('C', False)
        stub = self.stub()
        with self.isolated(run):
            agent52.worker(run)

        tools = self.events(run, 'tools')[0]
        self.assertEqual(tools['advertised'], BASE_TOOLS)
        self.assertFalse((run / 'notebook.json').exists())
        self.assertEqual(sorted(t['function']['name'] for t in self.last(stub).tools), BASE_TOOLS)
        self.assertEqual(self.last(stub).kwargs['enabled_toolsets'], ['sciencepdf_pilot52'])
        self.assertEqual(self.last(stub).kwargs['ephemeral_system_prompt'], agent52.RULES)
        result = self.events(run, 'result')[0]
        self.assertNotIn('notebook_entries', result)
        self.assertEqual(self.events(run, 'result')[0]['totals']['tool_calls'], 0)

    def test_with_notebook_registers_tool_and_records_claim(self):
        run = self.make_run('C', True)
        stub = self.stub()
        setattr(stub, 'SCRIPT', [('science_notebook', {'action': 'add', 'claim': 'Test claim'})])
        with self.isolated(run):
            agent52.worker(run)

        self.assertEqual(self.events(run, 'tools')[0]['advertised'], sorted(BASE_TOOLS + ['science_notebook']))
        state = json.loads((run / 'notebook.json').read_text(encoding='utf-8'))
        self.assertEqual(sorted(state['entries']), ['N001'])
        self.assertEqual(state['entries']['N001']['claim'], 'Test claim')
        self.assertEqual(state['entries']['N001']['status'], 'hypothesis')
        self.assertEqual(state['entries']['N001']['verifier_failures'], 0)

        result = self.events(run, 'result')[0]
        self.assertEqual(result['notebook_entries'], 1)
        self.assertEqual(result['totals']['tool_calls'], 1)
        self.assertEqual(self.last(stub).tool_results[0][1]['entry']['status'], 'hypothesis')
        self.assertEqual(self.last(stub).kwargs['ephemeral_system_prompt'],
                         agent52.RULES + ' Nutze science_notebook, um Hypothesen und Abhängigkeiten festzuhalten.')
        self.assertTrue(self.last(stub).kwargs['ephemeral_system_prompt'].startswith(agent52.RULES))


class ArmATests(WorkerTestBase):
    def test_notebook_flag_never_reaches_arms_ab(self):
        run = self.make_run('A', True)
        stub = self.stub()
        with self.isolated(run):
            agent52.worker(run)

        self.assertEqual(self.events(run, 'tools')[0]['advertised'], [])
        self.assertFalse((run / 'notebook.json').exists())
        self.assertEqual(self.last(stub).kwargs['enabled_toolsets'], [])
        self.assertEqual(self.last(stub).kwargs['ephemeral_system_prompt'], agent52.RULES)
        self.assertNotIn('notebook_entries', self.events(run, 'result')[0])


class SecurityGateTests(WorkerTestBase):
    def test_disallowed_endpoints_are_rejected(self):
        for base_url in ('http://10.0.0.5:8081/v1',
                         'http://127.0.0.1:9999/v1',
                         'http://127.0.0.1:8081/v2',
                         'https://127.0.0.1:8081/v1'):
            run = self.make_run('C', False, base_url=base_url)
            with self.subTest(base_url=base_url), self.isolated(run), self.assertRaises(ValueError):
                agent52.worker(run)

    def test_missing_or_wrong_isolated_profile_is_rejected(self):
        run = self.make_run('C', False)
        with mock.patch.dict(os.environ, {'HERMES_HOME': str(self.directory / 'elsewhere'),
                                          'HERMES_DISABLE_LAZY_INSTALLS': '1'}):
            with self.assertRaises(RuntimeError):
                agent52.worker(run)
        with mock.patch.dict(os.environ, {'HERMES_HOME': str(run / 'profile'),
                                          'HERMES_DISABLE_LAZY_INSTALLS': '0'}):
            with self.assertRaises(RuntimeError):
                agent52.worker(run)
        with mock.patch.dict(os.environ, {'HERMES_DISABLE_LAZY_INSTALLS': '1'}):
            os.environ.pop('HERMES_HOME', None)
            with self.assertRaises(RuntimeError):
                agent52.worker(run)


class NotebookFlagPlumbingTests(unittest.TestCase):
    def test_task_defaults_stay_off(self):
        self.assertIsNone(Task('C', lambda *a, **k: None, 10).notebook)
        self.assertNotIn('science_notebook', Task('C', lambda *a, **k: None, 10).specs())

    def test_cli_exposes_notebook_flag(self):
        argv = ['agent52', '--frozen-sha256', 'f' * 64, '--case', 'case-1', '--arm', 'C', '--port', '8081']
        for extra, expected in (([], False), (['--notebook'], True)):
            with mock.patch.object(sys, 'argv', argv + extra), \
                    mock.patch.object(agent52, 'launch') as launch:
                agent52.main()
            launch.assert_called_once()
            self.assertIs(getattr(launch.call_args.args[0], 'notebook', None), expected)


if __name__ == '__main__':
    unittest.main()
