"""Loopback mock IA and real MCP protocol, no cloud generation."""
import base64
import io
from PIL import Image
from contextlib import asynccontextmanager
import json
import secrets
from unittest.mock import patch

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from test_bridge import Backend
from ia_mcp import http_app,make_server
from toolspec import QWEN_MODEL


class QwenBridge(Backend):
    @asynccontextmanager
    async def connect(self,live=False):
        secret=secrets.token_urlsafe(32)
        server=make_server(self.port,live,web=True,history_dir=self.folder/'links')
        app=http_app(server,18796,secret)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app),headers={'Authorization':'Bearer '+secret}) as http,
            streamable_http_client('http://127.0.0.1:18796/mcp',http_client=http) as (r,w,_),
            ClientSession(r,w) as client,
        ):
            await client.initialize()
            self.client=client
            yield

    async def tool(self,name,args,chat='A',error=False):
        meta={'openai/session':'private-session-'+chat} if chat else {}
        response=await self.client.call_tool(name,args,meta=meta)
        self.assertEqual(response.isError,error,response.content[0].text[:120])
        for private in ('private-session-','ws-example','download_url','task_id','saved_path','sk-dummy','private-task',
                        'qwen-previews','X-Atelier','cloud_binding','Signature=','ia-mcp-'):
            self.assertNotIn(private,response.model_dump_json())
        return response

    async def call(self,*args,**kwargs):
        return (await self.tool(*args,**kwargs)).structuredContent

    async def submit(self,tool,args):
        preview=await self.call(tool,args)
        self.assertFalse(preview['submitted'])
        self.assertEqual(preview['status'],'preview')
        confirmed={**args,'request_id':preview['request_id'],'confirmation':preview['confirmation']}
        sent=await self.call(tool,confirmed)
        status=await self.call('ia_get_status',dict(job_id=sent['job_id'],wait_seconds=10))
        self.assertEqual(status['status'],'completed')
        return preview,confirmed,status

    async def test_qwen_end_to_end(self):
        raw=dict(model=QWEN_MODEL,prompt='生成用の合成画像',request_id='qwen-00001',
                 width=512,height=512,n=2,force_rgba=True,seed=0)
        async with self.connect():
            caps=await self.call('ia_get_capabilities',{})
            self.assertTrue(caps['qwen_cloud']['ready'])
            self.assertEqual(caps['defaults']['model'],'gpt-image-2.6-sunburst')
            self.assertEqual(caps['qwen_cloud']['limits']['max_outputs'],6)
            self.assertNotIn('channel',caps['qwen_cloud'])
            await self.tool('ia_generate',raw,chat=None,error=True)
            await self.tool('ia_generate',dict(raw,quality='high'),error=True)
            view,confirmed,status=await self.submit('ia_generate',raw)
            self.assertEqual(view['quote']['amount'],.022614)
            self.assertEqual(status['provider'],'mock')
            self.assertEqual(status['acquired'],2)
            self.assertEqual(status['outputs'][1]['pixels']['channels'],'RGBA')
            root=status['job_id']
            target=status['outputs'][1]['id']
            self.assertTrue((await self.call('ia_generate',confirmed))['existing'])
            await self.tool('ia_generate',dict(confirmed,prompt='different'),error=True)
            await self.tool('ia_generate',confirmed,chat='B',error=True)
            self.assertEqual(len((await self.http.get('jobs')).json()),1)
            await self.tool('ia_edit',dict(model=QWEN_MODEL,target_id=target,prompt='change',
                                           consistent_edit=True,force_rgba=True),error=True)
            edit=dict(model=QWEN_MODEL,target_id=target,prompt='指定箇所を変更',consistent_edit=True,
                      rgb_background='#ffffff')
            preview,confirm,updated=await self.submit('ia_edit',edit)
            self.assertEqual(preview['input_roles'],['target'])
            self.assertEqual(updated['outputs'][0]['lineage']['parent_id'],target)
            self.assertEqual(updated['outputs'][0]['lineage']['parent_index'],1)
            edited=updated['job_id']
            details=await self.call('ia_get_result',{'job_id':edited})
            self.assertFalse(details['settings']['prompt_extend'])
            self.assertNotIn('seed',details['settings'])
            r=await self.tool('ia_get_result',dict(job_id=edited,asset_id=updated['outputs'][0]['id'],image_part=0))
            self.assertTrue(base64.b64decode(r.meta['imagePart']).startswith(b'\x89PNG'))
            replay,_,recreated=await self.submit('ia_regenerate',{'source_job_id':edited,'seed':0})
            self.assertEqual(replay['model'],QWEN_MODEL)
            guided=dict(model=QWEN_MODEL,target_id=target,prompt='画像2の範囲を修正',
                        strokes=[dict(width=32,points=[[250,250]])],guide_from_mask=True,composite=True,
                        reference_ids=[updated['outputs'][0]['id']],reference_roles=['palette'])
            guide,_,completed=await self.submit('ia_edit',guided)
            self.assertEqual(guide['input_roles'],['target','guide','palette'])
            self.assertEqual(guide['quote']['amount'],.032508)
            self.assertEqual([x['kind'] for x in completed['outputs']],['composite','raw'])
            display=await self.call('ia_get_result',dict(job_id=completed['job_id']))
            self.assertEqual(display['display_ids'],[completed['outputs'][0]['id']])
            self.assertEqual(display['outputs'][0]['alternate_id'],completed['outputs'][1]['id'])
            prev=await self.call('ia_get_history',dict(job_id=recreated['job_id']))
            self.assertEqual([x['job_id'] for x in prev['items']],[recreated['job_id'],edited,root])
            self.assertEqual((await self.call('ia_recover',{'job_id':root,'operation':'reprocess'}))['status'],'completed')
            await self.tool('ia_recover',{'job_id':root,'operation':'resume'},error=True)
            for name,p in [
                ('ia_get_status',{'job_id':root}),('ia_get_result',{'job_id':root}),
                ('ia_get_result',dict(job_id=root,asset_id=target,image_part=0)),
                ('ia_cancel',{'job_id':root}),('ia_recover',dict(job_id=root,operation='reprocess')),
                ('ia_edit',dict(edit,allow_other_chat=True)),('ia_regenerate',{'source_job_id':root}),
                ('ia_edit',dict(target_id=target,prompt='foreign',allow_other_chat=True)),
                ('ia_upscale',dict(source_job_id=root,allow_other_chat=True))]:
                await self.tool(name,p,chat='B',error=True)
            for scope in ('chat','all'):
                self.assertEqual((await self.call('ia_get_history',{'scope':scope},chat='B'))['items'],[])
            self.assertEqual(len((await self.http.get('jobs')).json()),4)
            up=await self.call('ia_upscale',dict(source_id=target,factor=2))
            up_job=await self.call('ia_get_status',dict(job_id=up['job_id'],wait_seconds=12))
            self.assertEqual(up_job['status'],'completed')
            await self.tool('ia_edit',dict(prompt='foreign',target_id=up_job['outputs'][0]['id'],
                                           allow_other_chat=True),chat='B',error=True)
            self.assertEqual((await self.call('ia_get_history',{'scope':'all'},chat='B'))['items'],[])
        async with self.connect(live=True):
            await self.tool('ia_generate',confirmed,error=True)
            await self.tool('ia_get_result',{'job_id':root},error=True)
            await self.tool('ia_generate',dict(raw,request_id='another-123'),error=True)
        for file in (self.folder/'links').rglob('*.json'):
            content=file.read_text(encoding='utf-8')
            for field in ('private-session-','ws-example','Signature=','生成用の合成画像'):
                self.assertNotIn(field,content)

    async def test_invalid_inputs_and_preview_only(self):
        args=dict(model=QWEN_MODEL,prompt='mock',request_id='preview-0002',n=6)
        async with self.connect(), self.no_remote_files():
            result=await self.call('ia_generate',args)
            self.assertEqual(result['output_count'],6)
            for extra in (dict(n=7),dict(seed=-1),dict(width=512),dict(format='jpeg'),
                          dict(reference_ids=['a'*32]),dict(confirmation='0'*64),
                          dict(references=[{'file_id':'dummy','download_url':'https://files.openai.com/test?Signature=test'}])):
                await self.tool('ia_generate',{**args,**extra},error=True)
            self.assertEqual((await self.http.get('jobs')).json(),[])

    @asynccontextmanager
    async def no_remote_files(self):
        with patch('atelier.download_file',side_effect=AssertionError('unexpected external attachment')) as download:
            yield
            download.assert_not_called()


class LiveModeMock(Backend):
    fake_api=True
    fake_qwen=True
    connect=QwenBridge.connect
    tool=QwenBridge.tool
    call=QwenBridge.call

    async def test_signed_input_and_attachment_replay(self):
        buf=io.BytesIO()
        Image.new('RGB',(512,512),'teal').save(buf,format='PNG')
        args=dict(model=QWEN_MODEL,prompt='色だけ変更',request_id='attached-test-001',
                  target={'file_id':'upload-001','download_url':'https://files.openai.com/mock?Signature=private'})
        async with self.connect(live=True):
            with patch('atelier.download_file',return_value=buf.getvalue()) as download:
                view=await self.call('ia_edit',args)
                self.assertEqual(view['quote']['amount'],.018374)
                self.assertEqual(view['provider'],'qwen_cloud')
                self.assertFalse((self.folder/'qwen-requests').exists())
                confirmed=dict(args,confirmation=view['confirmation'])
                sent=await self.call('ia_edit',confirmed)
                done=await self.call('ia_get_status',{'job_id':sent['job_id'],'wait_seconds':12})
                self.assertEqual(done['status'],'completed')
                self.assertEqual(done['estimated_usd'],.018374)
                self.assertEqual(done['rewrite_status'],'fallback')
                history=await self.call('ia_get_history',{'job_id':sent['job_id']})
                self.assertEqual(history['items'][0]['rewrite_status'],'fallback')
                again=await self.call('ia_edit',confirmed)
                self.assertTrue(again['existing'])
                self.assertEqual(download.await_count,1)
                self.assertEqual((self.folder/'qwen-requests').read_text(encoding='utf-8'),'submit\n')
                for file in (self.folder/'links').rglob('*.json'):
                    self.assertNotIn('Signature=',file.read_text(encoding='utf-8'))
