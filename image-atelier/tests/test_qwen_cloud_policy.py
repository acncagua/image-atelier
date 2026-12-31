"""Phase 1 acceptance. No personal configuration, credentials or external requests."""
import itertools
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import qwen_cloud as cloud
from qwen_policy import Permissions, decide, registration
from core import Store, Worker, JobConflict, fingerprint
from server import create_app
from managed_child import child_environment

DUMMY = 'sk-dummy-only-test'
ALL = Permissions(True, True, True)


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tokyo = cloud.Profile('modelstudio','ap-northeast-1','global','ws-example','test','windows')
        self.keys = {}
        self.read = self.enterContext(patch('credentials.read',side_effect=lambda name:self.keys.get(name,'')))
        self.enterContext(patch('credentials.write',side_effect=self.keys.__setitem__))
        self.enterContext(patch('credentials.delete',side_effect=lambda name:self.keys.pop(name,None)))
        # Windows asyncio uses a loopback socket pair for its own event loop.
        connect = socket.socket.connect
        self.external = []
        def guarded(sock, address):
            if address[0] in ('127.0.0.1', '::1'):
                return connect(sock, address)
            self.external.append(True)
            raise AssertionError('external network')
        self.enterContext(patch.object(socket.socket, 'connect', guarded))
        self.enterContext(patch('local_config.CONFIG_PATH', self.folder/'absent.json'))
        self.enterContext(patch('server.api_key',return_value=''))
        self.payload = dict(id=str(uuid.uuid4()), model=cloud.MODEL, mode='generate',
                            provider='mock', prompt='test', width=512, height=512)

    def tearDown(self):
        self.assertFalse(self.external)

    def save(self, fields=None, permissions=ALL, **changes):
        return cloud.save_config(self.folder, cloud.read_config(self.folder), fields or self.tokyo,
                                 permissions, **changes)

    def recover(self,binding,**changes):
        config = cloud.read_config(self.folder)
        options = dict(task_id='mock-task',deadline='2030-01-01T00:00:00Z',
                       access=True,credentials_available=True)
        return decide(config,binding,'poll',**{**options,**changes})

    def test_endpoint_pinned_across_restart(self):
        original = self.save(new_key=DUMMY)
        job = registration(original,'live','ui')
        self.save(replace(self.tokyo,region='ap-southeast-1'), new_key=DUMMY+'-other')
        saved = json.loads(json.dumps(job))
        config = cloud.read_config(self.folder)
        self.assertEqual(self.recover(saved).endpoint, original.current.host)
        self.assertEqual(config.resolve(saved['connection']).key(),DUMMY)
        self.assertEqual(decide(config,saved,'submit',access=True,budget=True,
                                credentials_available=True).state,'review')
        unavailable = self.recover(saved,credentials_available=False)
        self.assertEqual(unavailable.state,'hold')
        self.assertTrue(unavailable.deadline)
        self.assertFalse(unavailable.endpoint)
        for key,value in [('host','untrusted.example'),('workspace','ws-other'),('generation',99)]:
            corrupted = {**job,'connection':{**job['connection'],key:value}}
            self.assertEqual(self.recover(corrupted).state,'hold')
        self.assertEqual(self.recover(job,expired=True).state,'expired')
        self.assertEqual(self.recover(job,attempted=True,task_id=None).state,'unknown')

    def test_rename_rotate_delete_and_recreate(self):
        original = self.save(new_key=DUMMY)
        first = registration(original,'live','api')
        renamed = self.save(replace(self.tokyo,name='new'))
        self.assertEqual(renamed.current.profile_id,original.current.profile_id)
        self.assertEqual(renamed.current.version,original.current.version)
        self.assertEqual(renamed.current.target,original.current.target)
        self.assertEqual(self.recover(first).state,'poll')
        changed = self.save(new_key=DUMMY+'-new')
        self.assertEqual(len(self.keys),1)
        self.assertGreater(changed.current.generation,original.current.generation)
        self.assertEqual(self.recover(first).state,'hold')
        second = registration(changed,'live','api')
        deleted = self.save(remove=True)
        self.assertFalse(self.keys)
        self.assertEqual(self.recover(second).state,'hold')
        self.assertEqual(deleted.current.key(),'')
        other = self.save(create=True,new_key=DUMMY)
        self.assertNotEqual(deleted.current.profile_id,other.current.profile_id)
        self.assertNotEqual(other.current.target,original.current.target)
        self.assertEqual(self.recover(second).state,'hold')
        other_source = self.save(replace(self.tokyo,source='env'))
        self.assertNotEqual(other_source.current.reference,other.current.reference)
        self.assertEqual(self.recover(registration(other_source,'live','api')).state,'hold')

    def test_recovery_checks_original_credential_only_after_permission(self):
        original = self.save(new_key=DUMMY)
        job = dict(params={'provider':cloud.PROVIDER,'model':cloud.MODEL},task_id='test',
                   cloud_binding=registration(original,'live','ui'),cloud_deadline='2030-01-01T00:00:00Z')
        singapore=replace(self.tokyo,region='ap-southeast-1')
        self.save(singapore,permissions=Permissions(),new_key=DUMMY+'-second')
        self.assertEqual(cloud.job_decision(self.folder,job,'poll',access=True).state,'hold')
        self.save(singapore,permissions=Permissions(network=True))
        self.assertEqual(cloud.job_decision(self.folder,job,'poll').state,'hold')
        self.assertEqual(cloud.job_decision(self.folder,job,'local').state,'local')
        self.read.assert_not_called()
        self.assertEqual(cloud.job_decision(self.folder,job,'poll',access=True).endpoint,original.current.host)
        del self.keys[original.current.target]
        self.assertEqual(cloud.job_decision(self.folder,job,'download',access=True).state,'hold')
        self.assertEqual([c.args for c in self.read.call_args_list],[(original.current.target,)]*2)

    def test_interrupted_credential_update_blocks_lookup(self):
        previous = self.save(new_key=DUMMY)
        with patch('credentials.write',side_effect=ValueError('interrupted')), self.assertRaises(ValueError):
            self.save(new_key=DUMMY+'-new')
        config = cloud.read_config(self.folder)
        self.assertTrue(config.pending)
        self.assertEqual(config.permissions,Permissions())
        self.assertEqual(self.recover(registration(previous,'live','ui')).state,'hold')
        with self.assertRaises(ValueError):
            cloud.check(self.folder,config.check_params,explicit=True,origin='setup')
        with self.assertRaises(ValueError):
            cloud.save_config(self.folder,previous,self.tokyo,ALL)
        self.read.assert_not_called()
        self.assertFalse(self.save(new_key=DUMMY+'-resume').pending)

    def test_external_rotation_holds_even_with_replaced_variable(self):
        fields=replace(self.tokyo,source='env')
        first=self.save(fields)
        with patch.dict(os.environ,{first.current.variable:DUMMY}):
            self.assertEqual(first.current.key(),DUMMY)
            job=registration(first,'live','ui')
            rotated=self.save(fields,rotate=True)
            self.assertEqual(rotated.current.profile_id,first.current.profile_id)
            self.assertGreater(rotated.current.generation,first.current.generation)
            self.assertNotEqual(rotated.current.variable,first.current.variable)
            self.assertEqual(rotated.current.key(),'')
            self.assertEqual(self.recover(job).state,'hold')
            self.assertEqual(self.recover(registration(rotated,'live','api')).state,'hold')
        self.read.assert_not_called()

    def test_pending_counts_and_nearest_deadline(self):
        with closing((store:=Store(self.folder)).db):
            for i,state in enumerate(('queued','sending','unknown','completed')):
                job=store.submit({**self.payload,'id':str(uuid.uuid4())})
                job['params']['provider']=cloud.PROVIDER
                job.update(status=state,cloud_deadline=f'2030-01-0{5-i}T00:00:00Z')
                store.save_job(job)
            self.assertEqual(cloud.pending_summary(self.folder),
                             '未送信 1件、送信済み・不明 2件。最短の回収期限 2030-01-03T00:00:00Z')

    @unittest.skipUnless(os.name=='nt','Windows setup tool')
    def test_legacy_setup_preserves_reference_without_implicit_read(self):
        import tkinter as tk
        from qwen_setup import Setup
        path=self.folder/cloud.PROFILE
        raw={k:v for k,v in asdict(self.tokyo).items() if k in ('service','region','scope','workspace','name','source')}
        path.write_text(json.dumps(raw),encoding='utf-8')
        self.keys[self.tokyo.target]=DUMMY
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        editor=Setup(root,self.folder)
        editor.check()
        self.read.assert_not_called()
        with patch('tkinter.messagebox.askyesno',return_value=False):
            editor.save()
        self.assertTrue(cloud.read_config(self.folder).legacy)
        with patch('tkinter.messagebox.askyesno',return_value=True):
            editor.save()
            editor.flags['network'].set(True)
            editor.save()
            self.read.assert_not_called()
            self.assertEqual(editor.config.current.target,self.tokyo.target)
            self.assertEqual(editor.config.permissions,Permissions(True,False,False))
            editor.inspect()
            self.read.assert_called_once_with(self.tokyo.target)
            self.assertIn('登録済み',editor.result.get())
            editor.flags['network'].set(False)
            editor.save()
            self.assertEqual(cloud.read_config(self.folder).permissions,Permissions())
        self.assertEqual(self.keys,{self.tokyo.target:DUMMY})

    def test_permission_matrix_with_mock_transport(self):
        for network,paid,mcp in itertools.product((False,True),repeat=3):
            permissions = Permissions(network,paid,mcp)
            config = self.save(permissions=permissions,new_key=DUMMY)
            with self.subTest(network=network,paid=paid,mcp=mcp):
                for origin in ('ui','api','setup'):
                    with patch('qwen_cloud._lookup',return_value='mock') as lookup:
                        if network:
                            cloud.check(self.folder,config.check_params,explicit=True,origin=origin)
                        else:
                            with self.assertRaises(ValueError):
                                cloud.check(self.folder,config.check_params,explicit=True,origin=origin)
                        self.assertEqual(lookup.call_count,int(network))
                for origin in ('ui','api','mcp'):
                    for mode in ('mock','live'):
                        identity = registration(config,mode,origin)
                        ctx = dict(access=True,budget=True,credentials_available=True,mcp_live=mode=='live')
                        result = decide(config,identity,'submit',**ctx)
                        expected = network and paid and (origin!='mcp' or mcp) and mode=='live'
                        self.assertEqual(result.state=='submit',expected)
                        self.assertEqual(result.state=='mock',mode=='mock')
                        for operation in ('poll','download','cancel'):
                            opts = dict(ctx,task_id='task',explicit=True,pending=True)
                            self.assertEqual(decide(config,identity,operation,**opts).state==operation,
                                             network and mode=='live')
                            for override in (dict(offline=True),dict(access=False)):
                                self.assertFalse(decide(config,identity,operation,**{**opts,**override}).endpoint)
                        for override in (dict(budget=False),dict(offline=True),dict(access=False)):
                            self.assertFalse(decide(config,identity,'submit',**{**ctx,**override}).endpoint)
                        self.assertEqual(decide(config,identity,'local').state,'local')
        self.read.assert_not_called()
        for conditions in (dict(origin='mcp',mcp_live=False),dict(origin='unknown'),dict(origin='setup')):
            self.assertFalse(ALL.allows('submit',mode='live',budget=True,access=True,**conditions))
        self.assertFalse(ALL.allows('cancel',origin='api',mode='live',access=True,pending=True))
        self.assertFalse(ALL.allows('cancel',origin='api',mode='live',access=True,explicit=True))
        self.assertFalse(ALL.allows('check',origin='ui',mode='live'))
        self.assertFalse(ALL.allows('check',origin='setup',mode='live',explicit=True,offline=True))

    def test_permissions_revoked_and_restored_do_not_restart(self):
        previous = self.save(new_key=DUMMY)
        live = registration(previous,'live','ui')
        mock = registration(previous,'mock','ui')
        self.save(permissions=Permissions(True,False,False))
        self.assertEqual(self.recover(live).state,'poll')
        self.save(permissions=Permissions())
        self.assertEqual(self.recover(live).state,'hold')
        self.save()
        current = cloud.read_config(self.folder)
        self.assertEqual(decide(current,live,'submit',access=True,credentials_available=True,budget=True).state,'review')
        self.assertEqual(decide(current,mock,'submit').state,'mock')
        self.assertEqual(decide(current,{},'submit').state,'review')
        self.read.assert_not_called()

    def test_mock_registration_conflicts_and_real_dispatch_stays_closed(self):
        config = self.save(new_key=DUMMY)
        with closing((store:=Store(self.folder)).db):
            store.set_settings(dict(output=str(self.folder/'output'),live=True))
            job = store.submit(self.payload,origin='ui')
            self.assertEqual(job,store.submit(self.payload,origin='ui'))
            binding = job['cloud_binding']
            self.assertEqual(binding['mode'],'mock')
            self.assertNotEqual(job['fingerprint'],fingerprint(self.payload,{**binding,'mode':'live'}))
            with self.assertRaises(JobConflict):
                store.submit(self.payload,origin='api')
            with self.assertRaises(JobConflict):
                store.submit({**self.payload,'provider':cloud.PROVIDER},origin='ui')
            for changes in (dict(new_key=DUMMY+'-rotated'),dict(create=True)):
                self.save(**changes)
                with self.assertRaises(JobConflict):
                    store.submit(self.payload,origin='ui')
            self.assertNotIn(DUMMY,json.dumps(store.jobs()))
            self.assertNotIn(DUMMY,(self.folder/cloud.PROFILE).read_text(encoding='utf-8'))
            with patch('core.real_request',side_effect=AssertionError('live')):
                Worker(store).run(job['id'])
            self.assertEqual(store.job(job['id'])['status'],'completed')
            # Model a future paid row interrupted by restart without admitting a paid job.
            job['params']['provider']=cloud.PROVIDER
            job.update(status='sending',task_id='example',cloud_binding=registration(config,'live','ui'))
            store.save_job(job)
        with closing((reopened:=Store(self.folder)).db):
            reopened.recover()
            held=reopened.job(job['id'])
            self.assertEqual(held['phase'],'recovery_hold')
            self.assertEqual(held['cloud_binding'],job['cloud_binding'])
            self.assertEqual(held['task_id'],'example')
        self.read.assert_not_called()

    def test_api_origin_and_private_fields(self):
        self.save(new_key=DUMMY,permissions=Permissions())
        app=create_app(self.folder,run_worker=False)
        with closing(app.state.store.db),TestClient(app) as client:
            headers={'X-Atelier-Token':app.state.token}
            status=client.get('/api/qwen-cloud/status').json()
            response=client.post('/api/qwen-cloud/connection-check',headers=headers,json=status['profile']['check_params'])
            self.assertEqual(response.status_code,400)
            self.assertEqual(client.post('/api/jobs',headers=headers,json={**self.payload,
                             'provider':'qwen_cloud'}).status_code,400)
            posted=client.post('/api/jobs',headers=headers,json={**self.payload,'origin':'mcp',
                               'cloud_binding':{'mode':'live'}})
            self.assertEqual(posted.status_code,200)
            stored=app.state.store.job(self.payload['id'])
            self.assertEqual(stored['cloud_binding']['origin'],'api')
            self.assertEqual(stored['cloud_binding']['mode'],'mock')
            for data in (status,posted.json(),client.get('/api/jobs').json(),
                         client.post('/api/jobs/'+stored['id']+'/cancel',headers=headers,json={}).json()):
                for secret in (DUMMY,self.tokyo.workspace,'cloud_binding'):
                    self.assertNotIn(secret,json.dumps(data))
        self.read.assert_not_called()

    def test_legacy_profile_and_fingerprints(self):
        path=self.folder/cloud.PROFILE
        raw={k:v for k,v in asdict(self.tokyo).items() if k in ('service','region','scope','workspace','name','source')}
        path.write_text(json.dumps(raw),encoding='utf-8')
        before=path.read_bytes()
        old=cloud.read_config(self.folder)
        self.assertEqual(old.permissions,Permissions())
        self.assertEqual(Permissions.parse(dict(network=1,paid='true',mcp=[])),Permissions())
        self.assertFalse(cloud.status(self.folder,False)['key_set'])
        self.assertEqual(path.read_bytes(),before)
        with self.assertRaises(ValueError):
            self.save()
        migrated=self.save(adopt=True,permissions=Permissions())
        self.assertEqual(migrated.current.target,self.tokyo.target)
        self.read.assert_not_called()
        for model,provider,expected in [
            ('gpt-image-2.6-sunburst','mock','9ff72d0caa437916e3095fbbc0262822db6853deb299b92519f52f48d9fcc44b'),
            ('Qwen-Image-2.1','comfyui','ed23ae9138963a911c470d011db02a58fb36d1281822c1272abfe7a51441f6fd')]:
            self.assertEqual(fingerprint(dict(model=model,provider=provider,mode='generate',prompt='sample')),expected)

    def test_child_environment_real_process(self):
        parent = {'IA_QWEN_API_KEY_TEST': DUMMY, 'OTHER_AUTH': DUMMY,'CUDA_VISIBLE_DEVICES':'0',
                  'OPENAI_API_KEY': DUMMY,'UNRELATED_PASSWORD':DUMMY}
        with patch.dict(os.environ,parent):
            code = ("import sys,os;print(int(not any(x in os.environ for x in "
                    "('IA_QWEN_API_KEY_TEST','OTHER_AUTH','OPENAI_API_KEY','UNRELATED_PASSWORD')) "
                    "and os.getenv('CUDA_VISIBLE_DEVICES')=='0' and len(sys.argv)==1))")
            result=subprocess.run([sys.executable,'-I','-c',code],capture_output=True,env=child_environment(),
                                  text=True,check=True,timeout=10)
            self.assertEqual(result.stdout.strip(),'1')
            self.assertEqual(os.environ['IA_QWEN_API_KEY_TEST'],DUMMY)
