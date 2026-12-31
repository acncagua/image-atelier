"""DashScope contract tests: all images/keys are synthetic and all HTTP is intercepted."""
import io
import json
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

import httpx
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin

from core import Store, Worker, JobConflict
from imaging import png
from server import create_app
import qwen_cloud as cloud
import qwen_cloud_backend as backend
from qwen_cloud_http import CloudError, check_url
from qwen_cloud_request import clean_png, prepare

RATES=backend.Rates(7067,11307,22613,'2026-12-31')
BASE='https://dashscope-result-sz.oss-cn-shenzhen.aliyuncs.com/'
TASK='00000000-0000-4000-8000-000000000001'
DUMMY='sk-fake-testing-only'


def picture(size=(512,512),color=(40,80,120,255)):
    return png(Image.new('RGBA',size,color))


class CloudBackendTests(unittest.TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(tempfile.TemporaryDirectory()))/'試験'
        self.keys={}
        self.enterContext(patch('credentials.write',side_effect=self.keys.__setitem__))
        self.reader=self.enterContext(patch('credentials.read',side_effect=lambda name:self.keys.get(name,'')))
        self.enterContext(patch('server.api_key',return_value=''))
        self.enterContext(patch('socket.create_connection',side_effect=AssertionError('real network')))
        self.profile=cloud.Profile('modelstudio','ap-northeast-1','global','ws-sample','default','windows')
        self.cfg=cloud.save_config(self.folder,cloud.Config(),self.profile,cloud.Permissions(True,True),
                                   new_key=DUMMY)
        self.raw=dict(id=str(uuid.uuid4()),provider=cloud.PROVIDER,model=cloud.MODEL,mode='generate',
                      width=512,height=512,format='png',n=1,prompt='窓辺の猫 🐈',prompt_extend=False)
        self.time=1800000000.
        self.requests=[]
        self.posts=0
        self.downloads=[]
        self.states=['SUCCEEDED']
        self.fail=set()
        self.fail_submission=False
        self.no_usage=False
        self.cancel_code=200
        self.allow=True
        self.funds=True
        self.output=picture()
        self.open_store()

    def open_store(self):
        self.store=Store(self.folder)
        self.addCleanup(self.store.db.close)
        self.store.set_settings({'output':str(self.folder/'out')})
        self.jobs=self.store.cloud=backend.CloudJobs(self.store,transport=httpx.MockTransport(self.reply),
                        access=lambda job:self.allow,budget=lambda job:self.funds,clock=lambda:self.time)

    def reply(self,req):
        self.requests.append(req.method)
        if req.url.host.endswith('aliyuncs.com') and '.oss-' in req.url.host:
            self.assertNotIn('Authorization',req.headers)
            self.assertNotIn('cookie',req.headers)
            i=int(req.url.path[1:-4])
            self.downloads.append(i)
            if i in self.fail:
                return httpx.Response(503,content=b'not stored')
            return httpx.Response(200,content=self.output)
        self.assertEqual(req.url.host,self.profile.host)
        self.assertEqual(req.headers['Authorization'],'Bearer '+DUMMY)
        if req.url.path.endswith('/generation'):
            self.posts+=1
            self.assertEqual(req.method,'POST')
            self.assertEqual(req.headers['X-DashScope-Async'],'enable')
            self.sent=req.content
            if self.fail_submission:
                raise httpx.ReadTimeout('hidden response '+DUMMY)
            return httpx.Response(200,json={'output':{'task_id':TASK,'task_status':'PENDING'}})
        if req.url.path.endswith('/cancel'):
            self.assertEqual(req.method,'POST')
            self.assertEqual(req.url.path,'/api/v1/tasks/'+TASK+'/cancel')
            return httpx.Response(self.cancel_code,json='cancel-id')
        self.assertEqual(req.method,'GET')
        self.assertEqual(req.url.path,'/api/v1/tasks/'+TASK)
        state=self.states.pop(0) if len(self.states)>1 else self.states[0]
        if state=='THROTTLE':
            return httpx.Response(429,json={'message':DUMMY})
        out={'task_id':TASK,'task_status':state}
        if hasattr(self,'rewrite_status'):
            out['rewrite_status']=self.rewrite_status
        usage=None
        if state=='SUCCEEDED':
            payload=json.loads(self.sent)
            n=payload['parameters']['n']
            count=len(payload['input']['messages'][0]['content'])-1
            out['choices']=[{'message':{'content':[{'image':BASE+str(i)+'.png?Signature=hidden'}]}}
                            for i in range(n)]
            usage=dict(input_image_count=count,output_image_count=n,output_width=512,output_height=512,
                       output_image_type='qima_output_1k',other=DUMMY)
        return httpx.Response(200,json={'output':out,'usage':None if self.no_usage else usage,
                                        'request_id':str(uuid.uuid4())})

    def test_rewrite_fallback_is_visible_without_retry_or_raw_provider_text(self):
        self.raw.update(prompt_extend=True,prompt_extend_mode='agent')
        for status in ('fallback','success','not_use','failed','untrusted-secret-message'):
            self.rewrite_status=status
            self.raw['id']=str(uuid.uuid4())
            self.register()
            self.step()
            result=self.step()
            self.assertEqual(result['status'],'completed')
            public=self.jobs.public(self.store.job(result['id']))
            if status=='untrusted-secret-message':
                self.assertNotIn(status,str(result))
            else:
                self.assertEqual(public.get('rewrite_status'),status)
        self.assertEqual(self.posts,5)

    def test_receipt_survives_database_failure_at_acceptance(self):
        import sqlite3
        job=self.register()
        save=self.store.save_job
        def interrupted(row):
            if row.get('task_id'):
                raise sqlite3.OperationalError('interrupted')
            save(row)
        with patch.object(self.store,'save_job',side_effect=interrupted):
            with self.assertRaises(sqlite3.OperationalError):
                self.step()
        self.assertNotIn('task_id',self.store.job(job['id']))
        self.store.db.close()
        self.open_store()
        self.store.recover()
        self.assertEqual(self.store.job(job['id'])['task_id'],TASK)
        self.assertEqual(self.step()['status'],'completed')
        self.assertEqual(self.posts,1)

    def test_input_changed_after_approval_never_submits(self):
        asset=self.store.asset(self.output)
        self.raw.update(mode='polish',target=asset['id'])
        self.register()
        self.store.file(asset['id']).write_bytes(picture(color=(255,0,0,255)))
        self.assertEqual(self.step()['phase'],'review_required')
        self.assertEqual(self.posts,0)

    def test_unknown_usage_keeps_hold_and_budget_rechecked(self):
        self.register()
        self.funds=False
        self.assertEqual(self.step()['phase'],'review_required')
        self.assertEqual(self.posts,0)
        self.funds=True
        self.raw['id']=str(uuid.uuid4())
        self.no_usage=True
        self.register()
        self.step()
        job=self.step()
        self.assertEqual(job['status'],'completed')
        self.assertEqual(job['budget_status'],'unconfirmed')
        self.assertEqual(job['unconfirmed'],.011307)

    def test_wincred_legacy_binding_and_changed_key(self):
        legacy=replace(self.cfg.current,generation=0,recorded=False)
        self.cfg=replace(self.cfg,current=legacy)
        self.cfg.store(self.folder)
        with patch('credentials.read_entry',return_value=(DUMMY,123)) as read:
            self.register()
            self.step()
            read.return_value=(DUMMY+'-changed',124)
            self.assertEqual(self.step()['phase'],'recovery_hold')
            self.assertEqual(self.requests,['POST'])

    def test_recovery_uses_original_region_and_checks_permission_before_each_file(self):
        self.raw['n']=2
        self.register()
        self.step()
        changed=replace(self.profile,region='ap-southeast-1')
        cfg=cloud.save_config(self.folder,self.cfg,changed,cloud.Permissions(True,False),new_key=DUMMY+'-new')
        fetch=self.jobs.http.download
        def download_once(url):
            data=fetch(url)
            cloud.save_config(self.folder,cfg,changed,cloud.Permissions())
            return data
        with patch.object(self.jobs.http,'download',side_effect=download_once):
            paused=self.step()
            self.assertEqual(paused['phase'],'recovery_hold')
            self.assertEqual(len(paused['outputs']),1)
        self.assertEqual(self.downloads,[0])
        self.assertEqual(self.posts,1)

    def test_remote_failure_and_auth_error(self):
        self.states=['FAILED']
        self.register()
        self.step()
        self.assertEqual(self.step()['status'],'failed')
        self.raw['id']=str(uuid.uuid4())
        self.register()
        self.jobs.http.transport=httpx.MockTransport(lambda r:httpx.Response(403,text=DUMMY))
        failed=self.step()
        self.assertEqual(failed['phase'],'rejected')
        self.assertNotIn(DUMMY,str(failed))

    def test_no_redirect_or_mismatched_task(self):
        self.register()
        self.step()
        self.jobs.http.transport=httpx.MockTransport(lambda r:httpx.Response(
            200,json={'output':{'task_id':'other','task_status':'PENDING'}}))
        self.assertEqual(self.step()['phase'],'recovery_hold')
        self.jobs.http.transport=httpx.MockTransport(lambda r:httpx.Response(
            302,headers={'Location':'https://example.invalid/'}))
        with self.assertRaises(CloudError):
            self.jobs.http.download(BASE+'image.png')

    def register(self):
        preview=self.jobs.preview(self.raw)
        return self.jobs.register(self.raw,confirmation=preview.fingerprint,rates=RATES)

    def step(self):
        return self.jobs.step(self.raw['id'])

    def permissions(self,network=True,paid=True):
        self.cfg=cloud.save_config(self.folder,self.cfg,self.profile,cloud.Permissions(network,paid))

    def test_dedup_and_sanitized_results(self):
        job=self.register()
        self.assertEqual(self.register()['id'],job['id'])
        self.step()
        self.assertEqual(self.register()['task_id'],TASK)
        self.raw['prompt']='別の条件'
        with self.assertRaises(JobConflict):
            self.register()
        self.assertEqual(self.step()['status'],'completed')
        self.step()
        self.assertEqual(self.posts,1)
        done=self.store.job(job['id'])
        public=self.jobs.public(done)
        self.assertNotIn(TASK,json.dumps(public))
        self.assertEqual(public['acquired'],1)
        for item in (str(done),str(public)):
            for secret in ('Signature=',DUMMY,BASE):
                self.assertNotIn(secret,item)
        self.assertEqual(done['estimate'],.011307)
        self.assertEqual(done['unconfirmed'],0)
        self.assertEqual(done['settlement_version'],1)
        self.assertEqual(done['manifest']['bytes'],len(self.sent))
        self.assertNotIn('enable_thinking',json.loads(self.sent)['parameters'])

    def test_post_timeout_no_retry_even_after_restart(self):
        self.fail_submission=True
        job=self.register()
        after=self.step()
        self.assertEqual(after['phase'],'acceptance_unknown')
        self.assertEqual(job['reserved'],after['unconfirmed'])
        self.assertNotIn(DUMMY,str(after))
        self.store.db.close()
        self.open_store()
        self.store.recover()
        self.jobs.tick()
        with self.assertRaises(ValueError):
            self.jobs.action(job['id'],'resume')
        self.assertEqual(self.posts,1)

    def test_pending_restart_pause_and_resume(self):
        self.states=['RUNNING','SUCCEEDED']
        self.register()
        receipt=self.step()
        self.assertEqual(receipt['task_id'],TASK)
        self.permissions(False,False)
        self.store.db.close()
        self.open_store()
        self.store.recover()
        self.assertEqual(self.step()['phase'],'recovery_hold')
        self.assertEqual(self.requests,['POST'])
        self.permissions(True,False)
        self.jobs.action(receipt['id'],'resume')
        self.assertEqual(self.step()['remote_state'],'RUNNING')
        self.assertEqual(self.step()['status'],'completed')
        self.assertEqual(self.posts,1)

    def test_only_retry_missing_images_and_settle_once(self):
        self.raw['n']=6
        self.fail={1,4}
        self.register()
        self.step()
        partial=self.step()
        self.assertEqual(len(partial['outputs']),4)
        self.assertEqual(partial['estimate'],.067842)
        self.assertEqual(partial['unconfirmed'],0)
        self.assertEqual(partial['status'],'sending')
        self.fail.clear()
        self.store.db.close()
        self.open_store()
        self.store.recover()
        result=self.step()
        self.assertEqual(result['status'],'completed')
        self.assertEqual(self.downloads,[0,1,2,3,4,5,1,4])
        self.assertEqual(result['settlement_version'],1)
        self.assertEqual(len(set(o['id'] for o in result['outputs'])),6)
        self.assertEqual(len(list((self.folder/'out').glob('*.png'))),6)
        self.assertEqual(self.posts,1)

    def test_export_reprocess_is_local(self):
        self.register()
        self.step()
        with patch.object(self.store,'export',side_effect=OSError):
            job=self.step()
        self.assertEqual(job['status'],'local_error')
        self.assertEqual(job['estimate'],.011307)
        self.permissions(False,False)
        before=len(self.requests)
        self.reader.reset_mock()
        for _ in range(2):
            result=Worker(self.store).reprocess(job['id'])
            self.assertEqual(result['status'],'completed')
        self.reader.assert_not_called()
        self.assertEqual(len(self.requests),before)
        self.assertEqual(len(list((self.folder/'out').glob('*.png'))),1)

    def test_cancel_race_requeries_without_reposting(self):
        self.states=['RUNNING','SUCCEEDED']
        self.cancel_code=400
        job=self.register()
        self.step()
        pending=self.jobs.action(job['id'],'cancel')
        self.assertGreater(pending['unconfirmed'],0)
        self.assertEqual(self.step()['remote_state'],'RUNNING')
        with self.assertRaises(ValueError):
            self.jobs.action(job['id'],'cancel')
        self.assertEqual(self.step()['status'],'completed')
        self.assertEqual(self.posts,1)

    def test_cancel_confirmation_and_offline_block(self):
        self.states=['CANCELED']
        job=self.register()
        self.step()
        self.permissions(False,False)
        with self.assertRaises(ValueError):
            self.jobs.action(job['id'],'cancel')
        self.assertEqual(self.requests,['POST'])
        self.permissions(True,False)
        self.jobs.action(job['id'],'cancel')
        self.assertEqual(self.step()['status'],'cancelled')
        self.assertEqual(self.store.job(job['id'])['unconfirmed'],0)

    def test_no_admission_without_approval_or_after_revocation(self):
        with self.assertRaises(ValueError):
            self.store.submit(self.raw)
        self.funds=False
        with self.assertRaises(ValueError):
            self.register()
        self.funds=True
        self.register()
        self.permissions(True,False)
        self.assertEqual(self.step()['phase'],'review_required')
        self.permissions()
        self.jobs.tick()
        self.assertEqual(self.posts,0)

    def test_deadline_and_backoff(self):
        self.states=['THROTTLE']
        self.register()
        self.step()
        self.jobs.tick()
        self.assertEqual(self.requests,['POST'])
        for _ in range(backend.MAX_FAILURES):
            self.time+=120
            self.jobs.tick()
        job=self.store.job(self.raw['id'])
        self.assertEqual(job['phase'],'recovery_hold')
        self.jobs.action(job['id'],'resume')
        self.time+=backend.LIFETIME
        expired=self.step()
        self.assertEqual(expired['phase'],'expired')
        self.assertGreater(expired['unconfirmed'],0)
        self.assertEqual(self.posts,1)
        self.assertEqual(self.requests.count('GET'),backend.MAX_FAILURES)

    def test_common_worker_runs_during_poll(self):
        self.register()
        self.step()
        other=self.store.submit({**self.raw,'id':str(uuid.uuid4()),'model':'gpt-image-2.6-sunburst',
                                 'provider':'mock','width':1024,'height':1024,'quality':'medium'})
        worker=Worker(self.store)
        started,release=threading.Event(),threading.Event()
        def blocked_poll(req):
            started.set()
            release.wait(5)
            return self.reply(req)
        self.jobs.http.transport=httpx.MockTransport(blocked_poll)
        poll=threading.Thread(target=self.step)
        poll.start()
        try:
            self.assertTrue(started.wait(3))
            worker.tick()
            self.assertEqual(self.store.job(self.raw['id'])['status'],'sending')
        finally:
            release.set()
            poll.join(5)
        self.assertEqual(self.store.job(other['id'])['status'],'completed')
        self.assertEqual(self.store.job(self.raw['id'])['status'],'completed')

    def test_restart_with_unsent_job_needs_new_confirmation(self):
        job=self.register()
        self.store.recover()
        self.jobs.tick()
        self.assertEqual(self.store.job(job['id'])['phase'],'review_required')
        self.assertEqual(self.posts,0)

    def test_preview_index_and_job_changes_are_consistent(self):
        asset=self.store.asset(self.output)
        self.raw.update(mode='polish',target=asset['id'])
        self.raw['provider']='mock'
        cursor=self.store.job_changes('')[0]
        preview=self.jobs.preview(self.raw)
        self.assertEqual(preview.preview(0),clean_png(self.output)[0])
        with self.assertRaises(ValueError):
            preview.preview(-1)
        job=self.store.submit(self.raw)
        self.assertEqual(job['fingerprint'],preview.fingerprint)
        self.jobs.tick()
        _,reset,changes=self.store.job_changes(cursor)
        self.assertFalse(reset)
        self.assertEqual([j['status'] for j in changes],['completed'])
        self.reader.assert_not_called()

    def test_anonymous_png_download_only(self):
        for url in ('http://example.invalid/test','https://localhost/x','https://127.0.0.1/test',
                    BASE.replace('https://','https://user@'),BASE.replace('.com/', '.com.attacker.invalid/')):
            with self.assertRaises(CloudError):
                check_url(url)
        self.output=b'not a png'
        self.register()
        self.step()
        bad=self.step()
        self.assertFalse(bad['outputs'])
        self.assertEqual(bad['estimate'],.011307)

    def test_tokyo_accelerated_result_is_pinned_and_anonymous(self):
        from qwen_cloud_http import DashScope
        host='dashscope-a717.oss-accelerate.aliyuncs.com'
        def image(req):
            self.assertEqual(req.method,'GET')
            self.assertEqual(req.url.host,host)
            self.assertNotIn('authorization',req.headers)
            self.assertNotIn('cookie',req.headers)
            return httpx.Response(200,content=self.output)
        api=DashScope(httpx.MockTransport(image))
        self.assertEqual(api.download('https://'+host+'/test.png?Signature=dummy')[0],self.output)
        for wrong in [host+'.example.invalid',host+':443','user@'+host,
                      host.replace('a717','ffff'),host.replace('dashscope-a717','other')]:
            with self.assertRaises(CloudError):
                check_url('https://'+wrong+'/test.png')

    def test_actual_json_size_and_image_order(self):
        asset=self.store.asset(self.output)
        self.raw.update(mode='inpaint',target=asset['id'],guide_id=asset['id'],
                        strokes=[{'width':4,'points':[[12,15]]}],
                        refs=[dict(id=asset['id'],role='face') for _ in range(8)])
        preview=self.jobs.preview(self.raw)
        size=len(preview.body)
        self.assertEqual(preview.manifest['bytes'],size)
        self.assertEqual(preview.manifest['input_count'],10)
        self.assertIn('窓辺の猫'.encode(),preview.body)
        binding=backend.registration(self.cfg,'live','api')
        for limit in (size,size+1):
            self.assertEqual(prepare(self.store,self.raw,binding,service_limit=limit).body,preview.body)
        with self.assertRaisesRegex(ValueError,'上限'):
            prepare(self.store,self.raw,binding,service_limit=size-1)
        self.register()
        self.step()
        self.assertEqual(preview.body,self.sent)
        self.assertEqual(preview.manifest['images'][1]['role'],'guide')
        self.assertEqual(self.step()['estimate'],.081977)

    def test_derived_guide_matches_wire_and_is_charged_only_once(self):
        asset=self.store.asset(self.output)
        self.raw.update(mode='inpaint',target=asset['id'],guide_from_mask=True,composite=True,
                        strokes=[{'width':40,'points':[[85,85]]}],refs=[dict(id=asset['id'],role='pose')])
        preview=self.jobs.preview(self.raw)
        self.assertEqual(self.register()['reserved'],.032508)
        self.step()
        self.assertEqual(self.sent,preview.body)
        self.assertNotEqual(preview.preview(1),preview.preview(0))
        self.assertEqual(preview.preview(2),preview.preview(0))
        self.assertNotIn(b'guide_from_mask',self.sent)
        self.assertNotIn(b'strokes',self.sent)
        final=self.step()
        self.assertEqual(final['usage']['input_image_count'],3)
        self.assertEqual(final['estimate'],.032508)
        self.assertEqual(final['settlement_version'],1)
        self.assertEqual([o['kind'] for o in final['outputs']],['raw','composite'])

    def test_metadata_orientation_alpha_and_preview(self):
        raw=io.BytesIO()
        image=Image.new('RGBA',(510,520),(20,90,210,130))
        tags=PngImagePlugin.PngInfo()
        for name in ('workflow','parameters','Comment','LoRA','GPS'):
            tags.add_text(name,'test-embedded')
        exif=Image.Exif()
        exif[274]=6
        exif[34853]={1:'N',2:(35,0,0)}
        image.save(raw,format='PNG',pnginfo=tags,exif=exif)
        before=raw.getvalue()
        clean,size,mode=clean_png(before)
        self.assertEqual(size,(520,510))
        self.assertEqual(mode,'RGBA')
        with Image.open(io.BytesIO(clean)) as decoded:
            self.assertEqual(decoded.info,{})
            self.assertEqual(decoded.getpixel((0,0)),(20,90,210,130))
        asset=self.store.asset(before)
        self.raw.update(mode='polish',target=asset['id'])
        req=self.jobs.preview(self.raw)
        self.register()
        self.step()
        self.assertEqual(req.body,self.sent)
        self.assertEqual(req.preview(0),clean)
        self.assertEqual((self.store.file(asset['id']).parent/'original.bin').read_bytes(),before)

    def test_preview_and_ordinary_api_do_not_send(self):
        path=self.folder/'app'
        app=create_app(path,run_worker=False)
        with closing(app.state.store.db),TestClient(app) as client:
            headers={'X-Atelier-Token':app.state.token}
            raw={**self.raw,'provider':'mock'}
            preview=client.post('/api/qwen-cloud/preview',headers=headers,json=raw)
            self.assertEqual(preview.status_code,200)
            posted=client.post('/api/jobs',headers=headers,json=raw).json()
            self.assertEqual(preview.json()['fingerprint'],posted['fingerprint'])
            live=client.post('/api/jobs',headers=headers,json={**self.raw,'id':str(uuid.uuid4())})
            self.assertEqual(live.status_code,400)
            self.assertEqual(client.post('/api/jobs/'+raw['id']+'/cancel',headers=headers).json()['status'],'cancelled')
        self.reader.assert_not_called()
        self.assertFalse(self.requests)
