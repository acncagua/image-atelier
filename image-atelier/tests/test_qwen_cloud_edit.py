"""Phase 4. Synthetic PNGs and isolated local history only."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import uuid

from PIL import Image,ImageDraw

from core import Store
from imaging import png
import qwen_cloud as cloud
from qwen_cloud_http import png_info


class CloudEditTests(unittest.TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(TemporaryDirectory()))
        self.store=Store(self.folder)
        self.addCleanup(self.store.db.close)
        self.store.set_settings({'output':str(self.folder/'out')})
        self.enterContext(patch('credentials.read',side_effect=AssertionError('unexpected key access')))
        self.enterContext(patch('qwen_cloud_http.DashScope.call',side_effect=AssertionError('network')))
        self.enterContext(patch('core.time.sleep'))
        cfg=cloud.Profile('modelstudio','ap-northeast-1','global','ws-example','test','windows')
        cloud.save_config(self.folder,cloud.Config(),cfg,cloud.Permissions())
        self.base=self.store.asset(png(Image.new('RGB',(512,512),'navy')),cloud_input=True)
        self.data=dict(mode='polish',model=cloud.MODEL,provider='mock',width=512,height=512,
                       prompt='change only the color',target=self.base['id'],consistent_edit=True)

    def preview(self,**updates):
        return self.store.cloud.preview({**self.data,**updates})

    def run_job(self,**updates):
        raw={**self.data,**updates,'id':str(uuid.uuid4())}
        job=self.store.submit(raw)
        result=self.store.cloud.step(job['id'])
        self.assertEqual(result['status'],'completed',result.get('message'))
        return result

    def test_three_steps_two_branches_and_composite_survive_restart(self):
        first=self.run_job(n=2)
        selected=first['outputs'][1]
        second=self.run_job(target=selected['id'],mode='inpaint',strokes=[dict(points=[[80,90]],width=20)],
                            composite=True,n=2)
        composite=second['outputs'][3]
        self.assertEqual(composite['kind'],'composite')
        third=self.run_job(target=composite['id'])
        parent=third['outputs'][0]
        branches=[self.run_job(target=parent['id'],consistent_edit=mode) for mode in (True,False)]
        self.store.db.close()
        self.store=Store(self.folder)
        self.addCleanup(self.store.db.close)
        self.store.recover()
        self.assertEqual(len(self.store.jobs()),5)
        for branch in branches:
            item=self.store.job(branch['id'])['outputs'][0]
            self.assertEqual(self.store.describe(item['id'])['lineage'],item['lineage'])
            self.assertEqual(item['lineage']['step'],4)
            self.assertEqual(item['lineage']['parent_job_id'],third['id'])
            self.assertEqual(item['lineage']['parent_id'],parent['id'])
            self.assertEqual(item['lineage']['root_id'],self.base['id'])
            self.assertEqual(item['lineage']['series_id'],selected['lineage']['series_id'])
        self.assertEqual(parent['lineage']['parent_index'],1)
        self.assertEqual(parent['lineage']['parent_kind'],'composite')
        self.assertEqual(parent['lineage']['parent_id'],composite['id'])
        self.assertEqual(composite['lineage']['parent_id'],selected['id'])
        self.assertEqual(composite['lineage']['parent_index'],1)
        self.assertNotEqual(branches[0]['outputs'][0]['id'],branches[1]['outputs'][0]['id'])

    def test_generated_roots_and_exact_selected_output(self):
        generated=self.run_job(mode='generate',consistent_edit=False,target=None,n=2)
        a,b=generated['outputs']
        self.assertNotEqual(a['lineage']['root_id'],b['lineage']['root_id'])
        child=self.run_job(target=b['id'])['outputs'][0]
        self.assertEqual(child['lineage']['root_id'],b['id'])
        self.assertEqual(child['lineage']['parent_job_id'],generated['id'])
        self.assertEqual(child['lineage']['step'],1)

    def test_old_output_can_start_new_branch_without_rewriting_source(self):
        original=self.run_job(n=2)
        old=original['outputs'][1]
        del old['lineage'],old['pixels']
        with self.store.db:
            self.store.db.execute('UPDATE assets SET meta=? WHERE id=?',(json.dumps(old),old['id']))
        self.store.save_job(original)
        before=self.store.job(original['id'])
        info=self.store.describe(old['id'])
        self.assertEqual(info['lineage']['index'],1)
        self.assertEqual(info['lineage']['root_id'],self.base['id'])
        self.assertFalse(info['pixels']['transparent'])
        result=self.run_job(target=old['id'])['outputs'][0]
        self.assertEqual(result['lineage']['parent_job_id'],original['id'])
        self.assertEqual(result['lineage']['parent_index'],1)
        self.assertEqual(result['lineage']['step'],2)
        self.assertEqual(self.store.job(original['id']),before)
        self.assertEqual(self.store.meta(old['id']),old)

    def test_exclusive_modes_and_inactive_settings(self):
        for params in [dict(force_rgba=True),dict(target=None),dict(mode='generate'),
                       dict(experimental_multi=True),dict(experimental_multi='true'),
                       dict(rgb_background='transparent'),dict(consistent_edit=False,rgb_background='#ffffff')]:
            with self.assertRaises(ValueError):
                self.preview(**params)
        request=self.preview()
        actual=json.loads(request.body)['parameters']
        self.assertTrue(actual['consistent_edit'])
        self.assertFalse(actual['force_rgba'])
        self.assertFalse(actual['prompt_extend'])
        self.assertFalse({'prompt_extend_mode','enable_thinking'} & actual.keys())
        self.assertEqual(request.manifest['images'][0]['mode'],'RGB')

    def test_multiple_and_guide_require_consent_not_an_api_extension(self):
        ref=self.store.asset(png(Image.new('RGB',(512,512),'red')))
        guide=self.store.asset(png(Image.new('RGB',(512,512),'green')))
        refs=[dict(id=ref['id'],role='face',person='local-only')]
        with self.assertRaises(ValueError):
            self.preview(refs=refs)
        mask=dict(mode='inpaint',strokes=[dict(points=[[1,2]],width=20)],guide_id=guide['id'])
        with self.assertRaises(ValueError):
            self.preview(**mask)
        approved=self.preview(**mask,experimental_multi=True,refs=refs)
        self.assertEqual([i['role'] for i in approved.manifest['images']],['target','guide','face'])
        self.assertEqual(approved.manifest['quote']['amount'],.032508)
        self.assertNotIn(b'experimental_multi',approved.body)
        original=self.preview()
        hidden=self.preview(workspace_refs=refs)
        self.assertEqual(original.body,hidden.body)
        self.assertEqual(hidden.manifest['quote']['amount'],.018374)
        self.assertNotIn(b'local-only',hidden.body)
        self.assertEqual(self.run_job(workspace_refs=refs)['params']['workspace_refs'],refs)

    def test_alpha_matte_requires_consent_and_does_not_change_original(self):
        im=Image.new('RGBA',(512,512),(255,0,0,128))
        im.putpixel((0,0),(0,0,0,0))
        raw=png(im)
        source=self.store.asset(raw,cloud_input=True)
        with self.assertRaises(ValueError):
            self.preview(target=source['id'])
        req=self.preview(target=source['id'],rgb_background='#0000ff')
        self.assertNotIn(b'rgb_background',req.body)
        self.assertNotEqual(req.fingerprint,self.preview(target=source['id'],rgb_background='#ffffff').fingerprint)
        with Image.open(io.BytesIO(req.preview(0))) as out:
            self.assertEqual(out.mode,'RGB')
            self.assertEqual(out.getpixel((0,0)),(0,0,255))
            self.assertEqual(out.getpixel((1,1)),(128,0,127))
        job=self.run_job(target=source['id'],rgb_background='#0000ff')
        self.assertEqual(job['outputs'][0]['pixels']['channels'],'RGB')
        self.assertEqual(job['outputs'][0]['lineage']['parent_id'],source['id'])
        self.assertEqual((self.store.file(source['id']).parent/'original.bin').read_bytes(),raw)

    def test_channel_metadata_and_export_roundtrip(self):
        for mode,alpha in [('RGB',255),('RGBA',255),('RGBA',120),('RGBA',0)]:
            with self.subTest(mode=mode,alpha=alpha):
                im=Image.new(mode,(512,512),'white')
                ImageDraw.Draw(im).rectangle((0,0,128,128),fill='gray')
                if mode=='RGBA':
                    im.putpixel((0,0),(10,20,30,alpha))
                raw=png(im)
                info=png_info(raw)
                self.assertEqual(info['channels'],mode)
                self.assertEqual(info['transparent'],alpha<255)
                self.assertEqual(info['semitransparent'],0<alpha<255)
                asset=self.store.asset(raw,kind='raw',producer=(str(uuid.uuid4()),0))
                self.assertEqual(asset['pixels']['channels'],mode)
                self.assertEqual(asset['pixels']['alpha_min'],alpha)
                with Image.open(self.store.export(asset['id'])) as reloaded:
                    self.assertEqual(reloaded.convert('RGBA').tobytes(),im.convert('RGBA').tobytes())
        transparent=self.run_job(mode='generate',target=None,consistent_edit=False,force_rgba=True)
        self.assertEqual(transparent['params']['prompt_extend_mode'],'agent')
        self.assertTrue(transparent['outputs'][0]['pixels']['transparent'])
        self.assertEqual(transparent['outputs'][0]['pixels']['alpha_min'],0)
        self.store.db.close()
        self.store=Store(self.folder)
        self.addCleanup(self.store.db.close)
        reopened=self.store.job(transparent['id'])
        result=self.store.describe(reopened['outputs'][0]['id'])
        self.assertEqual(result['pixels'],transparent['outputs'][0]['pixels'])
        with Image.open(reopened['saved_path']) as exported:
            self.assertEqual(exported.getchannel('A').getextrema(),(0,255))
