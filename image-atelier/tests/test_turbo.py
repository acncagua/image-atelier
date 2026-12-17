import unittest
from unittest.mock import patch
import httpx
from PIL import Image
from core import Worker, canonical_input, fingerprint
from imaging import png
import comfy_backend as c
import local_models as models
import test_comfy as fixtures


TURBO='Qwen-Image-2.1-Turbo'
BASE='Qwen-Image-2.1'
DIFFUSION='qwen_image_2.1_turbo_int8_convrot.safetensors'
SIGMAS=[1.0,0.978453,0.95418,0.926626,0.89508,0.845148,0.704534,0.414568,0.0]


class Turbo(unittest.TestCase):
    setUpBase=fixtures.Comfy.setUpBase
    tearDown=fixtures.Comfy.tearDown
    client=fixtures.Comfy.client

    def setUp(self):
        fixtures.Comfy.setUp(self)
        self.base_config=self.config
        self.config=c.configure(self.s,{**self.config,'model':TURBO,'diffusion':DIFFUSION})
        self.missing=None

    def params(self,**extra):
        return {**fixtures.Comfy.params(self),'model':TURBO,'provider':'comfyui','qwen_steps':8,**extra}

    def handler(self,request):
        response=fixtures.Comfy.handler(self,request)
        if request.url.path=='/object_info':
            info=response.json()
            info.update({name:{} for name in c.TURBO_REQUIRED if name not in info})
            info['UNETLoader']['input']['required']['unet_name'][0].append(DIFFUSION)
            info['LoraLoaderModelOnly']={'input':{'required':{'lora_name':[['style.safetensors']]}}}
            if self.missing:info.pop(self.missing,None)
            return httpx.Response(200,json=info)
        return response

    def test_official_schedule_seed_cfg_and_lora_reach_custom_sampler(self):
        p=self.params(qwen_cfg=1.5,loras=[{'name':'style.safetensors','strength_model':.7,'strength_clip':0}])
        graph=c.workflow(p,self.config,42,[],'turbo')
        self.assertEqual(graph['6']['class_type'],'SamplerCustomAdvanced')
        self.assertNotIn('KSampler',[n['class_type'] for n in graph.values()])
        inputs=graph['6']['inputs']
        self.assertEqual(graph[inputs['noise'][0]]['inputs']['noise_seed'],42)
        guider=graph[inputs['guider'][0]]
        self.assertEqual(guider['inputs']['model'],['lora_0',0])
        self.assertEqual(guider['inputs']['positive'],['4',0])
        self.assertEqual(guider['inputs']['negative'],['4',1])
        self.assertEqual(guider['inputs']['cfg'],1.5)
        self.assertEqual(graph[inputs['sampler'][0]]['inputs']['sampler_name'],'euler')
        sigmas=graph[inputs['sigmas'][0]]['inputs']['sigmas']
        self.assertEqual([float(value) for value in sigmas.split(',')],SIGMAS)
        self.assertEqual(graph['7']['inputs']['samples'],['6',0])

    def test_base_still_uses_editable_steps_and_simple_scheduler(self):
        graph=c.workflow(self.params(model=BASE,qwen_steps=37),self.base_config,42,[],'base')
        self.assertEqual(graph['6']['class_type'],'KSampler')
        self.assertEqual(graph['6']['inputs']['steps'],37)
        self.assertEqual(graph['6']['inputs']['scheduler'],'simple')
        self.assertNotIn('ManualSigmas',[n['class_type'] for n in graph.values()])

    def test_defaults_validation_and_model_identity(self):
        p=canonical_input({'model':TURBO,'provider':'comfyui','mode':'generate'})
        self.assertEqual(p['qwen_steps'],8)
        self.assertEqual(p['qwen_cfg'],1)
        models.validate(p)
        self.assertNotEqual(fingerprint(p),fingerprint({**p,'model':BASE}))
        for steps in (7,9,40):
            with self.assertRaisesRegex(ValueError,'8固定'):models.validate({**p,'qwen_steps':steps})

    def test_model_lists_and_profiles_do_not_mix_turbo_with_base(self):
        with self.client(self.config) as client:
            self.assertEqual(c.inspect(client,TURBO)['diffusion'],[DIFFUSION])
            self.assertEqual(c.inspect(client,BASE)['diffusion'],['qwen21.safetensors'])
            with self.assertRaises(ValueError):c.validate_models(client,{**self.config,'diffusion':'qwen21.safetensors'})
            with self.assertRaises(ValueError):c.validate_models(client,{**self.base_config,'diffusion':DIFFUSION})
        job=self.s.submit(self.params())
        c.configure(self.s,{**self.config,'diffusion':'sub/'+DIFFUSION})
        self.assertEqual(job['local_machine']['diffusion'],DIFFUSION)
        self.assertEqual(c.configuration(self.s,BASE)['diffusion'],'qwen21.safetensors')
        self.assertEqual(c.configuration(self.s,TURBO)['diffusion'],'sub/'+DIFFUSION)

    def test_turbo_gguf_still_uses_its_dedicated_loader(self):
        name='nested/Qwen-Image-2.1-Turbo-Q8_0.gguf'
        self.assertTrue(c.compatible(TURBO,'diffusion',name))
        self.assertFalse(c.compatible(BASE,'diffusion',name))
        graph=c.workflow(self.params(),{**self.config,'diffusion':name},42,[],'gguf')
        self.assertEqual(graph['1']['class_type'],'UnetLoaderGGUF')
        self.assertEqual(graph['11']['inputs']['model'],['1',0])

    def test_missing_turbo_nodes_fail_before_remote_submission(self):
        for name in ('ManualSigmas','SamplerCustomAdvanced','CFGGuider','RandomNoise','KSamplerSelect'):
            with self.subTest(node=name):
                self.missing=name
                job=self.s.submit(self.params())
                with patch.object(c,'client',self.client):Worker(self.s).run(job['id'])
                result=self.s.job(job['id'])
                self.assertEqual(result['status'],'failed')
                self.assertIn(name,result['message'])
        self.assertFalse(any(path=='/prompt' for _,path,_ in self.calls))
        with self.client(self.base_config) as client:self.assertEqual(c.inspect(client,BASE)['missing'],[])

    def test_generation_editing_and_mask_composition_use_turbo(self):
        base=self.s.asset(png(Image.new('RGB',(512,512),'red')))
        for mode in ('generate','polish','inpaint'):
            with self.subTest(mode=mode):
                extra={} if mode=='generate' else {'target':base['id']}
                if mode=='inpaint':extra.update(composite=True,feather=0,strokes=[{'width':32,'points':[[256,256]]}])
                job=self.s.submit(self.params(mode=mode,refs=[{'id':base['id'],'role':'style'}],**extra))
                with patch.object(c,'client',self.client):Worker(self.s).run(job['id'])
                result=self.s.job(job['id'])
                self.assertEqual(result['status'],'completed',result['message'])
                self.assertEqual(result['params']['model'],TURBO)
                self.assertEqual(result['params']['qwen_steps'],8)
                self.assertEqual(self.graph['6']['class_type'],'SamplerCustomAdvanced')
                self.assertEqual(self.graph['10']['inputs']['noise_seed'],result['qwen_seed_used'])
                count={'generate':1,'polish':2,'inpaint':3}[mode]
                for index in range(1,count+1):self.assertIn(f'images.image_{index}',self.graph['4']['inputs'])
                if mode=='inpaint':
                    with Image.open(self.s.file(result['outputs'][-1]['id'])) as image:
                        self.assertEqual(image.getpixel((0,0))[:3],(255,0,0))
                        self.assertEqual(image.getpixel((256,256))[:3],(0,0,255))
