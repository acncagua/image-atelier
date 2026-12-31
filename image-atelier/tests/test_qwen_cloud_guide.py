"""Offline guide, pricing and pixel-level local composition checks."""
from contextlib import closing
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

from PIL import Image, ImageChops, ImageDraw
from fastapi.testclient import TestClient

from core import Store, JobConflict, prompt_for
from imaging import mask_image, png
import qwen_cloud as cloud
from server import create_app


class GuideTests(unittest.TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store=Store(self.path)
        self.addCleanup(self.store.db.close)
        self.store.set_settings({'output':str(self.path/'out')})
        self.enterContext(patch('credentials.read',side_effect=AssertionError('real key')))
        self.enterContext(patch('qwen_cloud_http.DashScope.call',side_effect=AssertionError('network')))
        p=cloud.Profile('modelstudio','ap-northeast-1','global','ws-example','default','windows')
        cloud.save_config(self.path,cloud.Config(),p,cloud.Permissions())
        self.source=Image.new('RGBA',(512,512),(30,60,120,128))
        draw=ImageDraw.Draw(self.source)
        draw.rectangle((100,0,140,511),fill=(200,130,20,0))
        draw.rectangle((340,0,511,511),fill=(10,111,214,255))
        self.raw=png(self.source)
        self.base=self.store.asset(self.raw,cloud_input=True)
        self.ref=self.store.asset(png(Image.new('RGB',(512,512),'yellow')))
        self.strokes=[dict(width=80,points=[[0,0],[511,511]]),
                      dict(width=40,points=[[256,256]],erase=True)]
        self.p=dict(model=cloud.MODEL,provider='mock',mode='inpaint',target=self.base['id'],
                    width=512,height=512,n=1,change='花を描く',prompt='draw a flower',
                    guide_from_mask=True,strokes=self.strokes)

    def view(self,**changes):
        return self.store.cloud.preview({**self.p,**changes})

    def test_guide_is_sanitized_separate_and_tracks_stroke_changes(self):
        refs=[dict(id=self.ref['id'],role='palette',person='A')]
        before=self.store.db.execute('SELECT COUNT(*) FROM assets').fetchone()
        request=self.view(refs=refs,thumbnails=True)
        self.assertEqual([i['role'] for i in request.manifest['images']],['target','guide','palette'])
        self.assertEqual(len(request.thumbnails),3)
        with Image.open(io.BytesIO(request.preview(1))) as guide:
            self.assertEqual(guide.info,{})
            self.assertEqual(guide.size,self.source.size)
            self.assertEqual(guide.getpixel((256,256)),self.source.getpixel((256,256)))
            self.assertEqual(guide.getpixel((0,511)),self.source.getpixel((0,511)))
            self.assertNotEqual(guide.getpixel((0,0)),self.source.getpixel((0,0)))
            self.assertGreater(guide.getpixel((511,511))[0],100)
        self.assertEqual((self.store.file(self.base['id']).parent/'original.bin').read_bytes(),self.raw)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM assets').fetchone(),before)
        body=json.loads(request.body)
        options=body['parameters']
        self.assertFalse(options['consistent_edit'] or options['force_rgba'] or options['prompt_extend'])
        self.assertNotIn('enable_thinking',options)
        self.assertNotIn('prompt_extend_mode',options)
        self.assertEqual(len(body['input']['messages'][0]['content']),4)
        for field in ('guide_from_mask','strokes','mask','composite','feather'):
            self.assertNotIn(field,options)
        for lang,expected in [('ja',['画像1','画像2','画像3']),('en',['Image 1','Image 2','Image 3'])]:
            text=prompt_for({**self.p,'role_language':lang,'refs':refs})
            self.assertLess(text.index(expected[0]),text.index(expected[1]))
            self.assertLess(text.index(expected[1]),text.index(expected[2]))
            self.assertIn('A',text)
        changed=self.view(refs=refs,strokes=self.strokes[:1])
        self.assertNotEqual(request.fingerprint,changed.fingerprint)
        self.assertNotEqual(request.manifest['sha256'],changed.manifest['sha256'])
        with self.assertRaises(JobConflict):
            self.store.cloud.register({**self.p,'refs':refs,'id':str(uuid.uuid4()),'strokes':self.strokes[:1]},
                                      confirmation=request.fingerprint)

    def test_counts_cost_limits_and_explicit_extra_input(self):
        refs=[dict(id=self.ref['id'],role='style')]*8
        extra=self.view(refs=refs)
        base=self.view(refs=refs,guide_from_mask=False)
        self.assertEqual(extra.manifest['input_count'],10)
        self.assertEqual(extra.manifest['quote']['amount'],.081977)
        self.assertEqual(extra.manifest['quote']['guide_cost'],.007067)
        self.assertAlmostEqual(extra.manifest['quote']['amount']-base.manifest['quote']['amount'],.007067)
        self.assertGreater(extra.manifest['bytes'],base.manifest['bytes'])
        with self.assertRaises(ValueError):
            self.view(refs=refs+[refs[0]])
        self.assertEqual(self.view(refs=refs+[refs[0]],guide_from_mask=False).manifest['input_count'],10)
        self.store.cloud.service_limit=base.manifest['bytes']
        with self.assertRaisesRegex(ValueError,'上限'):
            self.view(refs=refs)
        self.store.cloud.service_limit=None
        with self.assertRaisesRegex(ValueError,'厳密'):
            self.view(consistent_edit=True)
        multiple=self.view(consistent_edit=True,experimental_multi=True,rgb_background='#ffffff')
        self.assertEqual([i['mode'] for i in multiple.manifest['images']],['RGB','RGB'])
        self.assertTrue(json.loads(multiple.body)['parameters']['consistent_edit'])
        self.assertEqual(json.loads(self.view(prompt_extend=True,prompt_extend_mode='direct').body)
                         ['parameters']['prompt_extend_mode'],'direct')

    def test_bad_conditions_stopped_before_dispatch(self):
        for bad in [dict(guide_from_mask=1),dict(guide_id=self.base['id']),dict(mode='polish'),
                    dict(strokes=[]),dict(strokes=[self.strokes[-1]]),
                    dict(strokes=[self.strokes[0],{**self.strokes[0],'erase':True}]),
                    dict(strokes=[dict(width=0,points=[[2,2]])]),
                    dict(composite=True,auto_size=True),dict(composite=True,width=1024)]:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.store.submit({**self.p,**bad,'id':str(uuid.uuid4())})
        self.assertEqual(self.store.jobs(),[])

    def finish(self,result,**changes):
        job=self.store.submit({**self.p,'id':str(uuid.uuid4()),**changes})
        with patch('core.mock_request',return_value=([png(result)],None,None)):
            saved=self.store.cloud.step(job['id'])
        self.assertEqual(saved['status'],'completed')
        return saved

    def test_local_composite_all_channels_including_edges_and_eraser(self):
        result=Image.new('RGBA',self.source.size,(247,201,34,59))
        mask=mask_image(self.source.size,self.strokes)
        self.assertEqual(mask.getpixel((256,256)),0)
        self.assertEqual(mask.getpixel((0,0)),255)
        self.assertEqual(mask.getpixel((511,511)),255)
        with Image.open(self.store.file(self.base['id'])) as original:
            for guide in (False,True):
                for feather in (0,14):
                    with self.subTest(guide=guide,feather=feather):
                        job=self.finish(result,composite=True,feather=feather,guide_from_mask=guide)
                        self.assertEqual([a['kind'] for a in job['outputs']],['raw','composite'])
                        self.assertEqual(job['manifest']['input_count'],1+int(guide))
                        with Image.open(job['saved_paths'][0]) as raw:
                            self.assertEqual(raw.tobytes(),result.tobytes())
                        with Image.open(job['saved_paths'][1]) as merged:
                            diff=ImageChops.difference(original,merged)
                            for channel in diff.split():
                                self.assertIsNone(ImageChops.multiply(channel,ImageChops.invert(mask)).getbbox())
                            self.assertNotEqual(merged.getpixel((0,0)),original.getpixel((0,0)))
                            self.assertEqual(merged.getpixel((256,256)),original.getpixel((256,256)))
                            if not feather:
                                self.assertEqual(merged.tobytes(),Image.composite(result,original,mask).tobytes())
                            else:
                                self.assertNotEqual(merged.getpixel((255,297)),result.getpixel((255,297)))
                        again=self.store.cloud.action(job['id'],'reprocess')
                        self.assertEqual(again['saved_paths'],job['saved_paths'])

    def test_mismatched_result_keeps_exact_raw_without_resizing(self):
        result=Image.new('RGB',(640,512),'red')
        job=self.finish(result,composite=True)
        self.assertEqual([a['kind'] for a in job['outputs']],['raw'])
        self.assertIn('寸法',job['message'])
        with Image.open(job['saved_path']) as raw:
            self.assertEqual(raw.size,result.size)
            self.assertEqual(raw.convert('RGB').tobytes(),result.tobytes())

    def test_local_post_returns_the_exact_guide(self):
        import threading
        app=create_app(self.path,run_worker=False,mock_gate=threading.Event())
        with closing(app.state.store.db),TestClient(app) as client:
            headers={'X-Atelier-Token':app.state.token}
            resp=client.post('/api/qwen-cloud/preview',headers=headers,json={**self.p,'image_index':1})
            self.assertEqual(resp.status_code,200)
            self.assertEqual(resp.content,self.view().preview(1))
            self.assertEqual(resp.headers['X-Atelier-Fingerprint'],self.view().fingerprint)
