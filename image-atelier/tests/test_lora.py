import json
import unittest
from unittest.mock import patch
import httpx
import lora
import comfy_backend as c
import sdxl_backend as s
from core import Worker,canonical_input,fingerprint,JobConflict
import test_comfy as fixtures
from test_sdxl import object_info

def adapter(name='style.safetensors',model=1,clip=0):
    return {'name':name,'strength_model':model,'strength_clip':clip}

class Lora(unittest.TestCase):
    def params(self,model='Qwen-Image-2.1',**extra):
        return canonical_input({'model':model,'provider':'comfyui','mode':'generate','width':512,'height':512,'prompt':'cup',**extra})

    def test_qwen_and_anima_chain_model_only_without_changing_encoder(self):
        configs={
            'Qwen-Image-2.1':{'diffusion':'qwen21.gguf','text_encoder':'qwen3vl.gguf','vae':'qwen21vae.safetensors'},
            'Anima':{'diffusion':'anima-base-v1.0.safetensors','text_encoder':'qwen_3_06b_base.safetensors','vae':'qwen_image_vae.safetensors'},
        }
        for model,config in configs.items():
            p=self.params(model,loras=[adapter(),adapter('detail.safetensors',.5)])
            for mode,images in [('generate',[]),('polish',['source']),('inpaint',['source','mask'])]:
                with self.subTest(model=model,mode=mode):
                    graph=c.workflow({**p,'mode':mode},{**config,'model':model},42,images,'test')
                    self.assertEqual(graph['lora_0']['class_type'],'LoraLoaderModelOnly')
                    self.assertEqual(graph['lora_0']['inputs']['model'],['1',0])
                    self.assertEqual(graph['lora_1']['inputs']['model'],['lora_0',0])
                    self.assertEqual(graph['lora_1']['inputs']['strength_model'],.5)
                    self.assertEqual(graph['6']['inputs']['model'],['lora_1',0])
                    self.assertEqual(graph['4']['inputs']['clip'],['2',0])
                    self.assertNotIn('strength_clip',graph['lora_0']['inputs'])

    def test_sdxl_applies_clip_before_skip_and_both_hires_models(self):
        p=self.params('SDXL',loras=[adapter(clip=.7),adapter('detail.safetensors',.4,.2)],hires_fix=True)
        for hires in ('','XL.safetensors','OtherXL.safetensors'):
            graph=s.workflow(p,{'checkpoint':'XL.safetensors','hires_checkpoint':hires},42,[],'test')
            self.assertEqual(graph['lora_0']['class_type'],'LoraLoader')
            self.assertEqual(graph['lora_0']['inputs']['clip'],['1',1])
            self.assertEqual(graph['lora_1']['inputs']['clip'],['lora_0',1])
            self.assertEqual(graph['2']['inputs']['clip'],['lora_1',1])
            self.assertEqual(graph['6']['inputs']['model'],['lora_1',0])
            if hires=='OtherXL.safetensors':
                self.assertEqual(graph['hires_lora_0']['inputs']['model'],['30',0])
                self.assertEqual(graph['31']['inputs']['clip'],['hires_lora_1',1])
                self.assertEqual(graph['41']['inputs']['model'],['hires_lora_1',0])
            else:self.assertEqual(graph['41']['inputs']['model'],['lora_1',0])

    def test_discovery_and_unavailable_files_or_nodes_are_rejected(self):
        info=object_info()
        info['LoraLoader']={'input':{'required':{'lora_name':['COMBO',{'options':['style.safetensors']}]}}}
        available=s.inspect(info);self.assertEqual(available['loras'],['style.safetensors'])
        p=self.params('SDXL',loras=[adapter()])
        s.validate_models(available,{'checkpoint':'XL.safetensors'},p)
        for changed in ({**available,'loras':[]},{**available,'lora_available':False}):
            with self.assertRaisesRegex(ValueError,'LoRA'):s.validate_models(changed,{'checkpoint':'XL.safetensors'},p)

    def test_validation_rejects_bad_shapes_strengths_and_wrong_family(self):
        for values in (None,{},[None],[{}],[adapter(model=float('nan'))],[adapter(model=True)],[adapter(model=3)],[adapter(name='')],[adapter()]*9):
            with self.subTest(values=values),self.assertRaises(ValueError):lora.validate(values,'qwen')
        for family in ('qwen','anima'):
            with self.subTest(family=family),self.assertRaises(ValueError):lora.validate([adapter(clip=1)],family)
        with self.assertRaises(ValueError):lora.validate([adapter()],'flux')
        lora.validate([adapter(model=-2,clip=2)],'sdxl')

    def test_empty_preserves_graph_and_parameters_affect_fingerprint(self):
        config={'diffusion':'qwen21.safetensors','text_encoder':'qwen3vl.safetensors','vae':'qwen21vae.safetensors'}
        p=self.params();self.assertEqual(p['loras'],[])
        graph=c.workflow(p,config,42,[],'empty')
        self.assertEqual(graph['6']['inputs']['model'],['1',0])
        self.assertFalse(any(n['class_type'].startswith('Lora') for n in graph.values()))
        changed=self.params(loras=[adapter()]);self.assertNotEqual(fingerprint(p),fingerprint(changed))
        self.assertNotEqual(fingerprint(changed),fingerprint(self.params(loras=[adapter(model=.5)])))

class LoraJob(unittest.TestCase):
    setUp=fixtures.Comfy.setUp
    tearDown=fixtures.Comfy.tearDown
    setUpBase=fixtures.Comfy.setUpBase
    params=fixtures.Comfy.params
    client=fixtures.Comfy.client

    def handler(self,request):
        response=fixtures.Comfy.handler(self,request)
        if request.url.path=='/object_info':
            info=response.json()
            info['LoraLoaderModelOnly']={'input':{'required':{'lora_name':[['style.safetensors']]}}}
            return httpx.Response(200,json=info)
        return response

    def test_job_records_adapter_and_submits_wired_graph(self):
        values=[adapter()];job=self.s.submit(self.params(loras=values))
        values[0]['strength_model']=.2
        with patch.object(c,'client',self.client):Worker(self.s).run(job['id'])
        result=self.s.job(job['id']);self.assertEqual(result['status'],'completed',result['message'])
        self.assertEqual(result['params']['loras'],[adapter()])
        self.assertEqual(self.graph['6']['inputs']['model'],['lora_0',0])
        with self.assertRaises(JobConflict):self.s.submit({**result['params'],'id':job['id'],'loras':[adapter(model=.5)]})

    def test_missing_file_fails_without_remote_generation(self):
        job=self.s.submit(self.params(loras=[adapter('missing.safetensors')]))
        with patch.object(c,'client',self.client):Worker(self.s).run(job['id'])
        self.assertEqual(self.s.job(job['id'])['status'],'failed')
        self.assertFalse(any(path=='/prompt' for _,path,_ in self.calls))
