"""IA-side MCP policy with synthetic conversations and a network-free transport."""
import itertools
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

from fastapi.testclient import TestClient
import httpx
from PIL import Image

import qwen_cloud as cloud
from imaging import png
from server import create_app


class MCPPolicy(unittest.TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.keys={}
        self.enterContext(patch('credentials.write',side_effect=self.keys.__setitem__))
        self.read=self.enterContext(patch('credentials.read',side_effect=self.keys.get))
        self.enterContext(patch('server.api_key',side_effect=AssertionError('no OpenAI lookup')))
        self.enterContext(patch('socket.create_connection',side_effect=AssertionError('no network')))
        self.profile=cloud.Profile('modelstudio','ap-northeast-1','global','ws-example','demo','windows')
        self.config=cloud.save_config(self.folder,cloud.Config(),self.profile,cloud.Permissions(True,True,True),
                                       new_key='sk-dummy-mcp-only')
        self.app=create_app(self.folder,run_worker=False,qwen_mcp_live=True)
        self.store=self.app.state.store
        self.addCleanup(self.store.db.close)
        self.store.set_settings({'output':str(self.folder/'exports')})
        self.client=self.enterContext(TestClient(self.app))
        self.headers={'X-Atelier-Token':self.app.state.token,'X-Atelier-MCP':self.app.state.mcp_channel[1]}
        self.requests=[]
        self.remote='SUCCEEDED'
        self.store.cloud.http.transport=httpx.MockTransport(self.reply)
        self.params=dict(id=str(uuid.uuid4()),model=cloud.MODEL,provider=cloud.PROVIDER,mode='generate',
                         prompt='合成試験',width=512,height=512)
        self.channel='/api/mcp/qwen'

    def permission(self,*flags):
        self.config=cloud.save_config(self.folder,self.config,self.profile,cloud.Permissions(*flags))

    def test_release_permissions_and_status(self):
        for flags in itertools.product((True,False),repeat=3):
            self.permission(*flags)
            status=cloud.status(self.folder,False,live_ui=True,live_mcp=True)
            self.assertEqual(status['live'],all(flags[:2]))
            self.assertEqual(status['mcp'],all(flags))
            self.assertEqual(self.client.get(self.channel,headers=self.headers).json()['enabled'],all(flags))
        self.permission(True,True,True)
        for options in (dict(isolated=True),dict(isolated=False,fault=True)):
            state=cloud.status(self.folder,live_ui=True,live_mcp=True,**options)
            self.assertFalse(state['live'] or state['mcp'])
        self.read.assert_not_called()
        with patch('credentials.delete'):
            cloud.save_config(self.folder,self.config,self.profile,self.config.permissions,remove=True)
        state=cloud.status(self.folder,False,live_ui=True,live_mcp=True)
        self.assertFalse(state['live'] or state['mcp'])

    def reply(self,request):
        self.requests.append(request.method)
        if request.url.host=='dashscope-result-sz.oss-cn-shenzhen.aliyuncs.com':
            self.assertNotIn('Authorization',request.headers)
            return httpx.Response(200,content=png(Image.new('RGB',(512,512),'orange')))
        if request.url.path.endswith('/cancel'):
            self.remote='CANCELED'
            return httpx.Response(200,json='ok')
        out={'task_id':'mock-task','task_status':'PENDING'}
        if request.method=='GET':
            out.update(task_status=self.remote,choices=[{'message':{'content':[
                {'image':'https://dashscope-result-sz.oss-cn-shenzhen.aliyuncs.com/image.png?Signature=private'}]}}])
        return httpx.Response(200,json={'output':out,'usage':dict(input_image_count=0,output_image_count=1,
                                          output_width=512,output_height=512)})

    def call(self,action,*,chat='a'*64,live=True,code=200,**body):
        response=self.client.post(self.channel,headers=self.headers,json=dict(action=action,chat=chat,live=live,**body))
        self.assertEqual(response.status_code,code,response.text[:90])
        for field in ('sk-dummy','mock-task','Signature=','ws-example','cloud_binding','saved_path'):
            self.assertNotIn(field,response.text)
        return response.json()

    def register(self):
        preview=self.call('preview',params=self.params)
        self.assertEqual(preview['quote']['amount'],.011307)
        self.call('register',params=self.params,confirmation=preview['confirmation'])
        return self.params['id']

    def test_all_permissions_and_modes(self):
        for flags in itertools.product([False,True],repeat=3):
            self.permission(*flags)
            for live in [False,True]:
                with self.subTest(flags=flags,live=live):
                    self.read.reset_mock()
                    params=dict(self.params,id=str(uuid.uuid4()),provider=cloud.PROVIDER if live else 'mock')
                    self.call('preview',params=params,live=live,chat=None,code=403)
                    if live and not all(flags):
                        self.call('preview',params=params,live=True,code=403)
                        self.call('register',params=params,confirmation='a'*64,code=403)
                    else:
                        preview=self.call('preview',params=params,live=live)
                        self.call('register',live=live,params=params,confirmation=preview['confirmation'])
                        ident=params['id']
                        binding=self.store.job(ident)['cloud_binding']
                        self.assertEqual(binding['origin'],'mcp')
                        self.assertEqual(binding['mcp_live'],live)
                        self.call('cancel',job_id=ident,chat='b'*64,live=live,code=403)
                        self.call('read',job_id=ident,live=not live,code=403)
                        self.call('cancel',job_id=ident,live=live)
                    if not live or not all(flags):
                        self.read.assert_not_called()
        self.assertFalse(self.requests)

    def test_recovery_with_generation_off_and_ownership(self):
        ident=self.register()
        self.store.cloud.step(ident)
        self.permission(False,True,True)
        self.store.cloud.step(ident)
        for op in ('resume','cancel'):
            self.call(op,job_id=ident,code=400)
        self.assertEqual(self.requests,['POST'])
        self.permission(True,False,False)
        self.call('resume',job_id=ident,chat='b'*64,code=403)
        self.call('resume',job_id=ident)
        self.store.cloud.step(ident)
        job=self.call('read',job_id=ident)
        self.assertEqual(job['status'],'completed')
        self.assertEqual(self.requests,['POST','GET','GET'])
        self.permission(False,False,False)
        self.read.reset_mock()
        self.call('reprocess',job_id=ident)
        self.read.assert_not_called()
        self.assertEqual(self.requests,['POST','GET','GET'])

    def test_permission_revocation_before_send(self):
        ident=self.register()
        response=self.client.post('/api/jobs/'+ident+'/cancel',headers={'X-Atelier-Token':self.app.state.token},json={})
        self.assertEqual(response.status_code,403)
        self.permission(True,True,False)
        self.read.reset_mock()
        self.assertEqual(self.store.cloud.step(ident)['phase'],'review_required')
        self.assertFalse(self.requests)
        self.read.assert_not_called()

    def test_cancel_when_generation_disabled(self):
        ident=self.register()
        self.store.cloud.step(ident)
        self.permission(True,False,False)
        self.call('cancel',job_id=ident)
        self.assertEqual(self.store.cloud.step(ident)['status'],'cancelled')
        self.assertEqual(self.requests,['POST','POST','GET'])

    def test_forged_identity_and_stale_confirmation(self):
        headers={'X-Atelier-Token':self.app.state.token}
        for fake in ('','a'*64):
            r=self.client.post(self.channel,json={'action':'preview','chat':'a'*64,'live':True,'params':self.params},
                               headers={**headers,'X-Atelier-MCP':fake})
            self.assertEqual(r.status_code,403)
        r=self.client.post('/api/jobs',json=dict(self.params,origin='mcp'),headers=headers)
        self.assertEqual(r.status_code,403)
        preview=self.call('preview',params=self.params)
        self.call('register',chat='b'*64,params=self.params,confirmation=preview['confirmation'],code=409)
        self.permission(True,False,True)
        self.permission(True,True,True)
        self.call('register',params=self.params,confirmation=preview['confirmation'],code=409)
        self.assertFalse(self.store.jobs())
        self.read.assert_not_called()
