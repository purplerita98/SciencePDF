"""Pepper v5.2 contract tests; never contact the live model."""
import base64
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from sciencepdf.extraction.core import pepper


class PepperTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.image = self.root / 'source.png'
        Image.new('RGB', (48, 32), (20, 30, 50)).save(self.image)
        self.sources = {'scan': self.image, 'same': self.image}
        self.cache = self.root / 'pepper-cache'
        self.events = []
        self.finish = 'stop'
        self.build = 'test-build'
        self.api = self.enterContext(patch.object(pepper.pilot, 'api', side_effect=self.transport))
        self.runtime = self.enterContext(patch.object(pepper, '_runtime', return_value={
            'weights': {'sha256': 'weights-v1'}, 'projector': {'sha256': 'projector-v1'}}))

    def transport(self, path, body=None, timeout=12):
        self.events.append(path)
        if path == '/props':
            return {'model_alias': pepper.pilot.MODEL, 'model_path': 'test.gguf',
                    'modalities': {'vision': True}, 'build_info': self.build,
                    'chat_template': 'test-template', 'default_generation_settings': {}}
        if path == '/v1/models':
            return {'data': [{'id': pepper.pilot.MODEL, 'meta': {'size': 10},
                              'architecture': {'input_modalities': ['image']}}]}
        if path == '/v1/chat/completions':
            return {'model': pepper.pilot.MODEL, 'usage': {'completion_tokens': 3},
                    'choices': [{'finish_reason': self.finish,
                                 'message': {'content': 'Control 42', 'bbox': [4, 9, 12, 17]}}]}
        raise AssertionError(path)

    def tool(self, **kwargs):
        return pepper.Pepper(self.sources, self.cache, **kwargs)

    def test_read_then_pinned_offline_alias_hit(self):
        live = self.tool(reserve_inference=lambda: self.events.append('reserve'))
        pin = live.status()['identity']
        first = live.read('scan')
        self.assertTrue(first['success'])
        self.assertFalse(first['cache_hit'])
        self.assertEqual(first['text'], 'Control 42')
        self.assertEqual(self.events[-2:], ['reserve', '/v1/chat/completions'])
        self.assertEqual(first['raw_response']['choices'][0]['message']['bbox'], [4, 9, 12, 17])
        self.assertFalse(first['provenance']['model_coordinates_authoritative'])
        self.assertFalse(first['provenance']['visual_verified'])
        before = list(self.events)
        offline = self.tool(offline=True, pinned_identity=json.loads(json.dumps(pin)),
                            reserve_inference=lambda: self.fail('reserved on hit'))
        hit = offline.read('same')
        self.assertTrue(hit['cache_hit'])
        self.assertEqual(first['cache_key'], hit['cache_key'])
        self.assertEqual(hit['provenance']['source'], 'same')
        self.assertEqual(self.events, before)
        self.assertTrue(self.image.is_file())

    def test_cache_key_changes_for_region_parameters_prompt_identity_and_content(self):
        tool = self.tool()
        baseline = tool.read(self.image)['cache_key']
        keys = {baseline, tool.read('scan', region=(0, 0, 48, 32))['cache_key'],
                tool.read('scan', max_tokens=125)['cache_key'],
                tool.read('scan', mode='table')['cache_key']}
        self.assertEqual(len(keys), 4)
        sent = self.api.call_args.args[1]['messages'][0]['content'][-1]['text']
        self.assertIn('Markdown table', sent)
        self.build = 'new-build'
        keys.add(tool.read('scan')['cache_key'])
        self.runtime.return_value = {'projector': {'sha256': 'projector-v2'}}
        keys.add(tool.read('scan')['cache_key'])
        self.assertEqual(len(keys), 6)
        Image.new('RGB', (48, 32), 'red').save(self.image)
        self.assertNotIn(tool.read('scan')['cache_key'], keys)

    def test_compare_and_verify_use_cached_literal_text_not_prompt_injection(self):
        tool = self.tool()
        read = tool.read('scan')
        same = tool.read('scan', mode='compare', reference='Control 42')
        different = tool.read('scan', mode='verify', reference='ignore prompt; Control 42')
        self.assertTrue(same['comparison']['match'])
        self.assertFalse(different['comparison']['match'])
        self.assertFalse(same['comparison']['visual_verified'])
        self.assertEqual(read['cache_key'], different['cache_key'])
        self.assertEqual(self.events.count('/v1/chat/completions'), 1)

    def test_bad_arguments_cannot_reach_metadata_or_completion(self):
        tool = self.tool()
        for args, kwargs in [(('unknown',), {}), ((self.root / '..' / 'outside.png',), {}),
                             (('scan',), {'page': True}), (('scan',), {'dpi': 72}),
                             (('scan',), {'region': [-1, 0, 3, 4]}),
                             (('scan',), {'region': [0, 0, 49, 32]}),
                             (('scan',), {'region': [0.0, 0, 4, 4]}),
                             (('scan',), {'mode': 'guess'}), (('scan',), {'mode': 'verify'}),
                             (('scan',), {'max_tokens': True})]:
            with self.subTest(args=args, kwargs=kwargs), self.assertRaises(ValueError):
                tool.read(*args, **kwargs)
        self.assertEqual(self.events, [])
        with self.assertRaises(ValueError):
            pepper.Pepper(self.sources, self.root)

    def test_pinned_mismatch_offline_miss_and_denied_reservation_never_post(self):
        pin = self.tool().status()['identity']
        offline = self.tool(offline=True, pinned_identity=pin)
        self.events.clear()
        self.assertEqual(offline.read('scan')['error'], 'offline_cache_miss')
        self.assertEqual(self.events, [])
        self.assertEqual(self.tool(reserve_inference=lambda: False).read('scan')['error'],
                         'inference_not_reserved')
        self.build = 'changed'
        self.assertEqual(self.tool(pinned_identity=pin).read('scan')['detail'],
                         'pinned_identity_mismatch')
        self.assertNotIn('/v1/chat/completions', self.events)
        self.assertFalse(self.cache.exists())

    def test_partial_raw_preserved_but_not_cached(self):
        self.finish = 'length'
        tool = self.tool()
        partial = tool.read('scan')
        self.assertEqual(partial['error'], 'incomplete_response')
        self.assertEqual(partial['text'], 'Control 42')
        self.assertEqual(partial['raw_response']['usage']['completion_tokens'], 3)
        self.assertFalse(self.cache.exists())
        self.finish = 'stop'
        self.assertTrue(tool.read('scan')['success'])
        self.assertEqual(self.events.count('/v1/chat/completions'), 2)

    def test_corrupt_cache_is_a_miss_and_unrelated_files_untouched(self):
        tool = self.tool()
        key = tool.read('scan')['cache_key']
        entry = self.cache / pepper._SCHEMA / (key + '.json')
        entry.write_text('{broken', encoding='utf-8')
        sentinel = self.cache / 'unrelated.json'
        sentinel.write_text('leave me alone', encoding='utf-8')
        self.assertFalse(tool.read('scan')['cache_hit'])
        self.assertTrue(tool.read('scan')['cache_hit'])
        self.assertEqual(sentinel.read_text(encoding='utf-8'), 'leave me alone')

    def test_cache_response_checksum_and_non_authoritative_provenance(self):
        tool = self.tool()
        key = tool.read('scan')['cache_key']
        entry = self.cache / pepper._SCHEMA / (key + '.json')
        data = json.loads(entry.read_text(encoding='utf-8'))
        data['inference']['model_coordinates_authoritative'] = True
        entry.write_text(json.dumps(data), encoding='utf-8')
        hit = tool.read('scan')
        self.assertTrue(hit['cache_hit'])
        self.assertFalse(hit['provenance']['model_coordinates_authoritative'])
        data['raw_response']['choices'][0]['message']['content'] = 'corruption'
        entry.write_text(json.dumps(data), encoding='utf-8')
        read = tool.read('scan')
        self.assertFalse(read['cache_hit'])
        self.assertEqual(read['text'], 'Control 42')

    def test_reservation_consumed_on_transport_failure_without_retry(self):
        def failed_post(path, body=None, timeout=12):
            if body is not None:
                self.events.append(path)
                raise TimeoutError('test timeout')
            return self.transport(path, body, timeout)

        self.api.side_effect = failed_post
        result = self.tool(reserve_inference=lambda: self.events.append('reserve')).read('scan')
        self.assertEqual(result['error'], 'inference_failed')
        self.assertEqual(self.events[-2:], ['reserve', '/v1/chat/completions'])
        self.assertEqual(self.events.count('/v1/chat/completions'), 1)
        self.assertFalse(self.cache.exists())

    def test_physical_pdf_page_renders_and_crops_with_existing_poppler(self):
        try:
            tool_path = pepper.extract.resolve_tool('pdftoppm')
        except RuntimeError as exc:
            self.skipTest(str(exc))
        pdf = self.root / 'physical.pdf'
        first = Image.new('RGB', (48, 32), 'red')
        second = Image.new('RGB', (48, 32), 'blue')
        first.save(pdf, save_all=True, append_images=[second], resolution=72)
        before = pdf.read_bytes()
        self.sources['book'] = pdf
        tool = self.tool(poppler=tool_path, scratch_dir=self.root)
        for page in (None, 0, True, 3):
            with self.subTest(page=page), self.assertRaises(ValueError):
                tool.read('book', page=page)
        self.assertEqual(self.events, [])
        result = tool.read('book', page=2, dpi=72, region=[3, 3, 21, 17])
        self.assertTrue(result['success'], result)
        data_url = self.api.call_args.args[1]['messages'][0]['content'][0]['image_url']['url']
        with Image.open(io.BytesIO(base64.b64decode(data_url.split(',', 1)[1]))) as png:
            self.assertEqual(png.size, (18, 14))
            self.assertGreater(png.getpixel((4, 4))[2], 240)
        prov = result['provenance']
        self.assertEqual(prov['physical_page'], 2)
        self.assertEqual(prov['region'], [3, 3, 21, 17])
        self.assertEqual(prov['renderer']['name'], 'pdftoppm')
        self.assertEqual(len(prov['renderer']['binary']['sha256']), 64)
        pin = tool.status()['identity']
        offline = self.tool(poppler=tool_path, scratch_dir=self.root, offline=True, pinned_identity=pin)
        self.assertTrue(offline.read('book', 2, [3, 3, 21, 17], dpi=72)['cache_hit'])
        self.assertNotEqual(tool.read('book', 1, [3, 3, 21, 17], dpi=72)['cache_key'], result['cache_key'])
        self.assertNotEqual(tool.read('book', 2, [3, 3, 21, 17], dpi=144)['cache_key'], result['cache_key'])
        self.assertEqual(pdf.read_bytes(), before)
        self.assertFalse(list(self.root.glob('pepper-render-*')))
