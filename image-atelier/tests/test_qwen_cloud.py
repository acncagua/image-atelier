import json
import os
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

from fastapi.testclient import TestClient
import httpx
from PIL import Image

import qwen_cloud as cloud
from core import Store, Worker, fingerprint
from imaging import png
from server import create_app

DUMMY = 'sk-test-dummy-only'


class CloudTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / '試験'
        self.profile = cloud.Profile('modelstudio', 'ap-northeast-1', 'global',
                                     'ws-example', 'default', 'windows')
        self.reader = self.enterContext(patch('credentials.read', return_value=DUMMY))
        self.writer = self.enterContext(patch('credentials.write'))
        self.enterContext(patch('credentials.delete'))

    def configure(self, *, network=False, key=''):
        return cloud.save_config(self.path, cloud.Config(), self.profile,
                                 cloud.Permissions(network=network), new_key=key)

    def test_profile_never_stores_key_or_enables_generation(self):
        saved = self.configure(key=DUMMY)
        self.assertEqual(cloud.load(self.path), saved.current)
        status = cloud.status(self.path, False)
        self.assertTrue(status['key_set'])
        self.reader.assert_not_called()
        self.assertFalse(status['live'] or status['mcp'])
        self.assertNotIn(DUMMY, json.dumps(status))
        self.assertNotIn(DUMMY, (self.path/cloud.PROFILE).read_text(encoding='utf-8'))
        self.assertNotIn(self.profile.workspace, json.dumps(status))

    def test_profile_is_scoped_and_no_fallback(self):
        p = self.profile
        others = [replace(p, region='ap-southeast-1'), replace(p, name='two'),
                  replace(p, workspace='ws-different'), replace(p, service='qwencloud', workspace='')]
        self.assertEqual(len({x.target for x in [p, *others]}), 5)
        self.reader.return_value = ''
        with patch.dict(os.environ, {p.variable: DUMMY}), patch('qwen_cloud._read_config', return_value={p.variable:DUMMY}):
            self.assertEqual(p.key(), '')
            self.assertEqual(replace(p, source='env').key(), DUMMY)
            self.assertEqual(replace(p, source='file').key(), DUMMY)
            self.assertEqual(replace(others[0], source='env').key(), '')
            self.assertEqual(replace(others[1], source='file').key(), '')

    def test_reject_invalid_settings(self):
        for change in [dict(region='localhost'), dict(scope='international'), dict(service='fake'),
                       dict(workspace='ws-a.invalid'), dict(workspace=DUMMY), dict(source='url'),
                       dict(name='../abc'), dict(name=DUMMY), dict(workspace='')]:
            with self.assertRaises(ValueError):
                replace(self.profile, **change)
        for bad in ['sk-sp-dummyonly', 'wrong', 'sk-dummy\nAuthorization: other', None, 123]:
            with self.assertRaises(ValueError) as error:
                cloud.validate_key(bad)
            self.assertNotIn(str(bad), str(error.exception))

    @unittest.skipUnless(os.name == 'nt', 'Windows setup tool')
    def test_native_editor_keeps_secret_out_of_file_and_resets_on_switch(self):
        import tkinter as tk
        from qwen_setup import Setup
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        saved = {}
        self.reader.side_effect = lambda target: saved.get(target, '')
        with patch('credentials.write', side_effect=lambda k,v: saved.update({k:v})), \
                patch('credentials.delete', side_effect=saved.pop), \
                patch('tkinter.messagebox.askyesno', return_value=True):
            editor = Setup(root, self.path)
            editor.save()
            self.assertFalse(self.path.exists())
            editor.fields['workspace'].set(self.profile.workspace)
            for key in [DUMMY, DUMMY+'-updated']:
                editor.fields['key'].set(key)
                editor.save()
                self.assertEqual(cloud.load(self.path).key(), key)
                self.assertNotIn(DUMMY, (self.path/cloud.PROFILE).read_text(encoding='utf-8'))
                self.assertEqual(editor.value('key'), '')
            editor.remove()
            self.assertFalse(saved)
            editor.fields['key'].set(DUMMY)
            editor.fields['service'].set('QwenCloud')
            self.assertEqual(editor.value('key'), '')
            self.assertEqual(editor.value('workspace'), '')
            editor.fields['region'].set('シンガポール')
            editor.fields['scope'].set('international')
            editor.fields['region'].set('日本（東京）')
            self.assertEqual(editor.value('scope'), 'global')

    def test_model_lookup_only(self):
        saved = self.configure(network=True)
        calls = []
        def reply(request):
            calls.append(request)
            self.assertEqual(request.method, 'GET')
            self.assertEqual(request.url.host, 'ws-example.ap-northeast-1.maas.aliyuncs.com')
            self.assertEqual(request.url.path, '/api/v1/models')
            self.assertEqual(request.url.params['model'], cloud.MODEL)
            self.assertEqual(request.headers['Authorization'], 'Bearer '+DUMMY)
            return httpx.Response(200, json={'output':{'models':[{'model':cloud.MODEL}]}})
        transport = httpx.MockTransport(reply)
        self.assertIn('一覧で', cloud.check(self.path,saved.check_params,origin='setup',explicit=True,transport=transport))
        other = replace(self.profile, service='qwencloud', workspace='')
        changed = cloud.save_config(self.path, saved, other, saved.permissions)
        self.assertIn('未対応', cloud.check(self.path,changed.check_params,origin='setup',explicit=True,transport=transport))
        self.assertEqual(len(calls), 1)
        self.reader.assert_called_once_with(saved.current.target)

    def test_no_redirect_or_error_echo(self):
        saved = self.configure(network=True)
        for status in [200, 301, 401, 403, 429, 500]:
            calls = []
            def reply(request):
                calls.append(request)
                return httpx.Response(status, headers={'Location':'https://example.invalid'}, text=DUMMY)
            with self.assertRaises(ValueError) as error:
                cloud.check(self.path,saved.check_params,origin='api',explicit=True,transport=httpx.MockTransport(reply))
            self.assertEqual(len(calls), 1)
            self.assertNotIn(DUMMY, str(error.exception))

    def test_isolation_and_token(self):
        self.configure(network=True)
        app = create_app(self.path, run_worker=False, mock_gate=threading.Event())
        with closing(app.state.store.db), TestClient(app) as client, patch('qwen_cloud.check') as check:
            status = client.get('/api/qwen-cloud/status').json()
            self.assertFalse(status['key_set'])
            token = client.get('/api/bootstrap').json()['token']
            route = '/api/qwen-cloud/connection-check'
            self.assertEqual(client.post(route,json={}).status_code, 403)
            self.assertEqual(client.post(route,json=status['profile']['check_params'],
                                         headers={'X-Atelier-Token':token}).status_code,400)
            check.assert_not_called()
            self.reader.assert_not_called()

    def test_profile_change_requires_new_check(self):
        saved = self.configure(network=True)
        app = create_app(self.path, run_worker=False)
        with closing(app.state.store.db), TestClient(app) as client, patch('qwen_cloud._lookup',return_value='ok') as check:
            params = client.get('/api/qwen-cloud/status').json()['profile']['check_params']
            headers = {'X-Atelier-Token':app.state.token}
            route = '/api/qwen-cloud/connection-check'
            self.assertEqual(client.post(route,json=params,headers=headers).json(),{'message':'ok'})
            cloud.save_config(self.path, saved, replace(self.profile, name='changed'), saved.permissions)
            self.assertEqual(client.post(route,json=params,headers=headers).status_code,400)
            check.assert_called_once_with(saved.current,None)

    def test_mock_identity_and_limits(self):
        store = Store(self.path)
        self.addCleanup(store.db.close)
        store.set_settings({'output':str(self.path/'out'), 'live':True})
        p = dict(model=cloud.MODEL, provider='mock', mode='generate', prompt='dummy',
                 width=512, height=512, seed=0, n=6, prompt_extend=False)
        for change in [dict(provider=x) for x in ('openai','qwen','comfyui','qwen_cloud')] + [
                dict(n=7), dict(seed=-1), dict(seed=2147483648), dict(width=511), dict(width=5000),
                dict(format='jpeg'), dict(consistent_edit=True), dict(watermark=1)]:
            with self.assertRaises(ValueError):
                store.submit({**p, **change, 'id':str(uuid.uuid4())})
        self.assertNotEqual(fingerprint(p),fingerprint({**p,'seed':1}))
        ref = store.asset(png(Image.new('RGB',(16,16))))
        p['refs'] = [{'id':ref['id'],'role':'face'}]*10
        with self.assertRaises(ValueError):
            store.submit({**p,'id':str(uuid.uuid4()), 'refs':p['refs']*2})
        p['id'] = str(uuid.uuid4())
        job = store.submit(p)
        self.assertEqual(job['params']['seed'],0)
        self.assertNotIn('enable_thinking', job['params'])
        with patch('core.real_request',side_effect=AssertionError('Unexpected live request')):
            Worker(store).run(job['id'])
        saved = store.job(job['id'])
        self.assertEqual(saved['status'],'completed')
        self.assertEqual(len(saved['outputs']),6)
        self.reader.assert_not_called()
