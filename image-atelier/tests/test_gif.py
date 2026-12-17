import base64
import io
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from core import mock_request, real_request, prompt_for, reference_instructions
from imaging import png
from server import create_app


class GifOutput(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        folder = Path(self.temp.name)
        self.app = create_app(folder / 'data', run_worker=False)
        self.store = self.app.state.store
        self.addCleanup(self.store.db.close)
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.store.set_settings({'live': True, 'limit_mode': 'off', 'output': str(folder / 'exports')})
        self.params = {
            'id': str(uuid.uuid4()), 'provider': 'openai', 'mode': 'generate',
            'model': 'gpt-image-2.6-flare', 'format': 'gif', 'quality': 'medium',
            'complexity': 'low', 'prompt': 'A smoothly looping test pattern',
            'frame_count': 4, 'frame_duration_ms': 120,
        }

    def test_animated_result_preserves_download_and_export_across_reprocessing(self):
        with patch('core.api_key', return_value='test'):
            job = self.store.submit(self.params)
            raw = mock_request(job['params'], self.store)[0][0]
            response = httpx.Response(
                200, request=httpx.Request('POST', 'https://api.openai.com/v1/images/generations'),
                json={'data': [{'b64_json': base64.b64encode(raw).decode()}]},
            )
            with patch('core.httpx.Client') as client:
                post = client.return_value.__enter__.return_value.post
                post.return_value = response
                self.app.state.worker.run(job['id'])
                self.assertEqual(post.call_args.args[0], str(response.request.url))
                self.assertEqual(post.call_args.kwargs['json'], {
                    'model': self.params['model'], 'quality': 'medium', 'prompt': self.params['prompt'],
                    'size': 'auto', 'n': 1, 'output_format': 'gif', 'complexity': 'low',
                    'frame_count': 4, 'frame_duration_ms': 120,
                })

        job = self.store.job(job['id'])
        self.assertEqual(job['status'], 'completed')
        self.assertEqual(job['message'], '完了')
        url = '/api/assets/' + job['outputs'][0]['id']
        preview = self.client.get(url + '/image?animation=true')
        download = self.client.get(url + '/download')
        self.assertEqual(preview.headers['content-type'], 'image/gif')
        self.assertEqual(download.content, raw)
        self.assertIn('.gif"', download.headers['content-disposition'])
        self.assertEqual(self.client.get(url + '/image').headers['content-type'], 'image/png')
        with Image.open(io.BytesIO(preview.content)) as gif:
            self.assertEqual(gif.n_frames, 4)
            self.assertEqual(gif.info['duration'], 120)
        saved = Path(job['saved_paths'][0])
        self.assertEqual(saved.suffix, '.gif')
        self.assertEqual(saved.read_bytes(), raw)
        self.assertEqual(self.app.state.worker.reprocess(job['id'])['saved_paths'], [str(saved)])

    def test_invalid_gif_options_and_edit_inputs_are_rejected(self):
        cases = [
            {'mode': 'inpaint'}, {'model': 'gpt-image-2.5-flare'},
            {'refs': [{'id': 'unused', 'role': 'face'}]},
            {'complexity': 'auto'}, {'frame_count': 17}, {'frame_count': 20}, {'frame_duration_ms': 125},
            {'gif_auto_size': False, 'width': 101, 'height': 112},
        ]
        with patch('core.api_key', return_value='test'):
            for changes in cases:
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    self.store.submit({**self.params, **changes})

    def test_sixteen_frames_are_accepted(self):
        with patch('core.api_key', return_value='test'):
            job = self.store.submit({**self.params, 'frame_count': 16})
        self.assertEqual(job['status'], 'queued')
        self.assertEqual(job['params']['frame_count'], 16)

    def test_gif_sends_source_and_character_reference_to_edits_in_order(self):
        source = self.store.asset(png(Image.new('RGB', (64, 64), 'blue')), 'source')
        reference = self.store.asset(png(Image.new('RGB', (64, 64), 'red')), 'character')
        params = {
            **self.params, 'target': source['id'], 'reference_sheets': True,
            'refs': [{'id': reference['id'], 'role': 'reference'}],
        }
        params['prompt'] = prompt_for(params)
        self.assertIn('画像1: アニメーションの元画像', params['prompt'])
        self.assertIn('画像2: 人物のリファレンス資料', params['prompt'])
        self.assertIn('<image2>', reference_instructions(params)[0])
        with patch('core.api_key', return_value='test'):
            job = self.store.submit(params)
            self.assertEqual(job['params']['input_ids'], [source['id'], reference['id']])
            self.assertEqual([asset['id'] for asset in job['params']['input_snapshots']], job['params']['input_ids'])
            with patch('core.httpx.Client') as client:
                post = client.return_value.__enter__.return_value.post
                post.return_value = httpx.Response(
                    200, request=httpx.Request('POST', 'https://api.openai.com/v1/images/edits'),
                    json={'data': [{'b64_json': base64.b64encode(b'gif-response').decode()}]},
                )
                real_request(job['params'], self.store)
                self.assertEqual(post.call_args.args[0], 'https://api.openai.com/v1/images/edits')
                sent = post.call_args.kwargs
                self.assertEqual(sent['data']['output_format'], 'gif')
                self.assertEqual(sent['data']['frame_count'], 4)
                self.assertEqual([field for field, _ in sent['files']], ['image[]', 'image[]'])
                self.assertEqual([item[1] for _, item in sent['files']], [
                    self.store.file(source['id']).read_bytes(), self.store.file(reference['id']).read_bytes(),
                ])
