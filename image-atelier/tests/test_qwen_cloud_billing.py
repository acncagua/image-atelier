"""Phase 3 pricing, authorization, concurrency and image constraints. No external service."""
import io
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

from fastapi.testclient import TestClient
from PIL import Image
import httpx

from core import Store,JobConflict
from server import create_app
import qwen_cloud as cloud
import qwen_cloud_billing as billing
from imaging import png


def uid():
    return str(uuid.uuid4())


class Phase3(unittest.TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch('server.api_key',return_value=''))
        self.enterContext(patch('local_config.CONFIG_PATH',self.path/'empty.json'))
        self.enterContext(patch('socket.create_connection',side_effect=AssertionError('external')))
        self.keys={}
        self.enterContext(patch('credentials.write',side_effect=self.keys.__setitem__))
        self.enterContext(patch('credentials.read',side_effect=self.keys.get))
        self.profile=cloud.Profile('modelstudio','ap-northeast-1','global','ws-example','test','windows')
        self.cfg=cloud.save_config(self.path,cloud.Config(),self.profile,cloud.Permissions(True,True),new_key='sk-test-dummy-only')
        self.store=Store(self.path)
        self.addCleanup(self.store.db.close)
        self.store.set_settings({'output':str(self.path/'output'),'live':True,'reservation':1})
        self.raw=dict(id=uid(),provider='mock',model=cloud.MODEL,mode='generate',prompt='test',width=1024,height=1024)
        self.asset=self.store.asset(png(Image.new('RGB',(16,16),'red')))
        self.ref=dict(id=self.asset['id'],role='palette',person='test')
        self.enterContext(patch('core.api_key',return_value='dummy'))

    def budgets(self,amount,mode='stop',only=None,period='month'):
        controls={k:dict(amount=amount,mode=mode,period=period) for k in ('qwen','total') if not only or only==k}
        self.store.set_settings({**self.store.settings(),'cloud_limits':billing.limits(controls)})

    def unresolved(self,amount=4):
        j=dict(id=uid(),fingerprint='dummy',params={'provider':cloud.PROVIDER,'n':1},
               created='2026-12-31T14:59:30+00:00',sent_at='2026-12-31T14:59:31+00:00',
               reservation_date='2026-12-31',status='unknown',phase='acceptance_unknown',
               reserved=amount,initial_reservation=amount,unconfirmed=amount,settlement_version=0,
               budget_status='reserved',estimate=None,rates=dict(input=7067,output_1k=11307,
               output_2k=22613,checked='2026-12-31'),manifest={'input_count':0})
        self.store.insert_job(j)
        return j

    def record(self,choice,amount=3):
        return dict(version=0,operation=uid(),choice=choice,amount=amount,reason='明細の照合')

    def report(self,next_month=False):
        at='2026-12-31T15:00:00+00:00' if next_month else '2026-12-31T14:59:59+00:00'
        return billing.report(self.store.jobs(),self.store.settings(),datetime.fromisoformat(at))['cloud']

    def test_three_independent_outcomes_and_repeat(self):
        self.budgets(10)
        base=self.unresolved(6)
        billing.resolve(self.store,base['id'],self.record('paid',6))
        for choice,remaining in [('paid',1),('free',4),('pending',0)]:
            with self.subTest(choice=choice):
                job=self.unresolved()
                data=self.record(choice)
                result=billing.resolve(self.store,job['id'],data)
                self.assertEqual(billing.resolve(self.store,job['id'],data),result)
                self.assertEqual(len(result['settlements']),1)
                with self.assertRaises(JobConflict):
                    billing.resolve(self.store,job['id'],self.record('free'))
                for value in self.report().values():
                    self.assertEqual(value['remaining'],remaining)
                billing.resolve(self.store,job['id'],{**self.record('free'),'version':1})

    def test_jst_new_month_and_late_usage_after_restart(self):
        self.budgets(10)
        job=self.unresolved()
        self.store.db.close()
        self.store=Store(self.path)
        self.addCleanup(self.store.db.close)
        for group in self.report(True).values():
            self.assertEqual((group['totals']['month'],group['held'],group['remaining']),(0,4,6))
        billing.resolve(self.store,job['id'],self.record('paid'))
        updated=self.store.job(job['id'])
        usage=dict(input_image_count=0,output_image_count=1,output_width=1024,output_height=1024)
        billing.settle(updated,usage)
        billing.settle(updated,usage)
        self.assertEqual(updated['estimate'],3)
        self.assertTrue(updated['needs_review'])
        self.assertEqual(updated['settlement_version'],2)
        self.store.save_job(updated)
        for group in self.report(True).values():
            self.assertEqual(group['totals'],dict(day=0,month=0,all=3))
            self.assertEqual(group['remaining'],10)
        self.assertEqual(self.report()['total']['remaining'],7)

    def test_authorization_and_manual_input(self):
        job=self.unresolved()
        app=create_app(self.path,run_worker=False)
        with closing(app.state.store.db),TestClient(app) as client:
            url='/api/qwen-cloud/settlements/'+job['id']
            headers={'X-Atelier-Token':app.state.token}
            self.assertEqual(client.post(url,json=self.record('free'),headers=headers).status_code,403)
            headers.update({'Origin':'http://localhost:18791','Sec-Fetch-Site':'same-origin'})
            self.assertEqual(client.post(url,json=self.record('free'),headers=headers).status_code,403)
            with TestClient(app,base_url='http://localhost:18791') as local:
                for bad in ['-1',0,'0.1234567','NaN','Infinity',False,'']:
                    self.assertEqual(local.post(url,json=self.record('paid',bad),headers=headers).status_code,400)
                self.assertEqual(local.post(url,json=self.record('paid'),headers=headers).status_code,200)
                self.assertEqual(local.post(url,json=self.record('free'),headers=headers).status_code,409)
                self.assertEqual(self.store.job(job['id'])['estimate'],3)

    def test_quote_thresholds_and_checked_profiles(self):
        view=self.store.cloud.preview
        for w,h,tier in [(1500,1500,'1K'),(1501,1500,'2K'),(2048,2048,'2K'),(512,512,'1K'),
                         (2048,256,'1K'),(256,2048,'1K')]:
            self.assertEqual(view({**self.raw,'width':w,'height':h}).manifest['quote']['tier'],tier)
        for w,h in [(511,512),(2049,2048),(2049,256),(256,2049),(0,1024)]:
            with self.assertRaises(ValueError):
                view({**self.raw,'width':w,'height':h})
        manifest=view({**self.raw,'mode':'polish','width':2048,'height':1152,'n':4,
                       'target':self.ref['id'],'refs':[self.ref]*3}).manifest
        self.assertEqual(manifest['quote']['amount'],.118720)
        self.assertIsNone(billing.rates_for(None))
        sg=replace(self.profile,region='ap-southeast-1',scope='international')
        self.assertEqual(billing.rates_for(sg).cost(4,4,True),.128)
        self.assertFalse(billing.is_2k(2250000))
        self.assertTrue(billing.is_2k(2250001))

    def test_limits_in_real_request_bytes(self):
        view=self.store.cloud.preview
        for n in (1,6):
            for count in (0,1,10):
                p={**self.raw,'refs':[self.ref]*count,'n':n,'seed':0,'auto_size':True,
                   'width':0,'height':0,'prompt_extend':False,'enable_thinking':True,'prompt_extend_mode':'agent'}
                req=view(p)
                params=json.loads(req.body)['parameters']
                self.assertEqual(params['seed'],0)
                self.assertEqual(req.manifest['quote']['tier'],'2K')
                self.assertFalse({'size','enable_thinking','prompt_extend_mode'} & params.keys())
                self.assertEqual(req.manifest['input_count'],count)
        self.assertEqual(view({**self.raw,'seed':2147483647}).params['seed'],2147483647)
        for bad in [dict(seed=2147483648),dict(seed=-1),dict(seed=True),dict(n=0),dict(n=7),dict(refs=[self.ref]*11)]:
            with self.assertRaises(ValueError):
                view({**self.raw,**bad})
        payload={**self.raw,'refs':[self.ref]}
        for length in [9_999_999,10_000_000,10_000_001]:
            with patch('qwen_cloud_request.clean_png',return_value=(bytes(length),(16,16),'RGB')):
                if length>10_000_000:
                    with self.assertRaises(ValueError):view(payload)
                else:self.assertEqual(view(payload).manifest['input_count'],1)
        for w,h,ok in [(8000,800,True),(8001,801,False),(8000,799,False)]:
            with patch.object(self.store,'meta',return_value={'width':w,'height':h}),patch(
                    'qwen_cloud_request.clean_png',return_value=(b'png',(w,h),'RGB')):
                if ok:self.assertEqual(view(payload).manifest['input_count'],1)
                else:
                    with self.assertRaises(ValueError):view(payload)

    def test_concurrent_reservation_blocks_combined_and_rechecks(self):
        self.budgets(.022613)
        jobs=self.store.cloud
        jobs.access=lambda job:True
        jobs.budget=lambda job:True
        def submit(_):
            raw={**self.raw,'provider':cloud.PROVIDER,'id':uid(),'auto_size':True}
            try:return jobs.register(raw,confirmation=jobs.preview(raw).fingerprint)['id']
            except ValueError:return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            admitted=list(filter(None,pool.map(submit,range(2))))
        self.assertEqual(len(admitted),1)
        self.assertEqual(self.store.job(admitted[0])['reserved'],.022613)
        with self.assertRaisesRegex(ValueError,'クラウド合計'):
            self.store.submit({**self.raw,'id':uid(),'model':'gpt-image-2.6-flare','provider':'openai'})
        self.budgets(.022612)
        self.assertEqual(jobs.step(admitted[0])['phase'],'review_required')
        jobs.action(admitted[0],'cancel')
        self.budgets(1,only='total')
        self.store.submit({**self.raw,'id':uid(),'model':'gpt-image-2.6-flare','provider':'openai'})
        self.assertIsNone(submit(0))

    def test_partial_usage_uses_original_rates_and_no_overcount(self):
        self.budgets(.018374,'notify')
        j=self.unresolved(.097519)
        j['manifest']['input_count']=1
        j['params']['n']=4
        usage=dict(input_image_count=1,output_image_count=1,output_width=1024,output_height=1024)
        with patch.dict(billing.PRICES,{('modelstudio','ap-northeast-1','global'):billing.Rates(1,2,3,'2027-01-01')}):
            billing.settle(j,usage)
        self.store.save_job(j)
        group=self.report()['qwen']
        self.assertTrue(group['notice'])
        self.assertEqual((group['held'],group['used']),(0,.018374))

    def test_mock_transport_and_stale_confirmations(self):
        app=create_app(self.path,run_worker=False,port=18791,qwen_live=True)
        submitted=[]
        def reply(req):
            submitted.append(json.loads(req.content))
            return httpx.Response(200,json={'output':dict(task_id='dummy-task',task_status='PENDING')})
        app.state.store.cloud.http.transport=httpx.MockTransport(reply)
        with closing(app.state.store.db),TestClient(app,base_url='http://localhost:18791') as client:
            headers={'X-Atelier-Token':app.state.token,'Origin':'http://localhost:18791','Sec-Fetch-Site':'same-origin'}
            raw={**self.raw,'provider':cloud.PROVIDER,'thumbnails':True,'refs':[self.ref],'prompt_extend':False}
            view=client.post('/api/qwen-cloud/preview',headers=headers,json=raw).json()
            raw['confirmation']=view['fingerprint']
            self.assertEqual(client.post('/api/jobs',headers=headers,json={**raw,'prompt':'changed'}).status_code,409)
            post=client.post('/api/jobs',headers=headers,json=raw)
            self.assertEqual(post.status_code,200,post.text[:80])
            app.state.store.cloud.step(raw['id'])
            self.assertEqual(len(submitted),1)
            self.assertEqual(len(submitted[0]['input']['messages'][0]['content']),2)
            self.assertEqual(post.json()['reserved'],view['quote']['amount'])
            self.assertEqual(len(view['thumbnails']),1)
            cloud.save_config(self.path,self.cfg,replace(self.profile,region='ap-southeast-1'),self.cfg.permissions)
            self.assertEqual(client.post('/api/jobs',headers=headers,json={**raw,'id':uid()}).status_code,409)

    def test_extended_formats_are_opt_in_and_first_frame(self):
        for fmt in ['GIF','BMP','TIFF']:
            f=io.BytesIO()
            image=Image.new('RGB',(12,20),'red')
            options={} if fmt=='BMP' else dict(save_all=True,append_images=[Image.new('RGB',image.size,'blue')])
            image.save(f,format=fmt,**options)
            with self.assertRaises(ValueError):self.store.asset(f.getvalue())
            asset=self.store.asset(f.getvalue(),cloud_input=True)
            with Image.open(self.store.file(asset['id'])) as output:
                self.assertEqual(output.getpixel((1,1))[:3],(255,0,0))
        with self.assertRaises(ValueError):
            self.store.asset(b'bad input',cloud_input=True)
