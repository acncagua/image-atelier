import test from 'node:test';
import assert from 'node:assert/strict';
import {selectLocalModel,localDefaults} from '../src/localModels.js';
import {qwenDefaults,qwenProblem,referenceLimit} from '../src/qwenOptions.js';
import {recoverDraft} from '../src/draftValidation.js';
import {supportsLora,loraProblem} from '../src/loraOptions.js';

const base='Qwen-Image-2.1',turbo='Qwen-Image-2.1-Turbo';
const defaults={...qwenDefaults,...localDefaults,model:base,mode:'generate',provider:'comfyui',quality:'medium',format:'png',width:512,height:512};

test('switching Qwen variants applies eight or forty steps and clears incompatible LoRAs',()=>{
 const p=selectLocalModel({...defaults,loras:[{name:'base-only.safetensors',strength_model:1,strength_clip:0}]},turbo);
 assert.equal(p.model,turbo);assert.equal(p.qwen_steps,8);assert.equal(p.qwen_cfg,1);assert.deepEqual(p.loras,[]);
 assert.equal(qwenProblem(p),'');assert.match(qwenProblem({...p,qwen_steps:40}),/8固定/);
 const normal=selectLocalModel(p,base);
 assert.equal(normal.qwen_steps,40);assert.equal(qwenProblem({...normal,qwen_steps:25}),'');
 assert.equal(referenceLimit(p),10);assert.equal(referenceLimit({...p,mode:'polish'}),9);assert.equal(referenceLimit({...p,mode:'inpaint'}),8);
});

test('Turbo drafts keep their model, fixed schedule, and model-only LoRAs',()=>{
 const p=selectLocalModel(defaults,turbo),adapter={name:'turbo-style.safetensors',strength_model:.5,strength_clip:0};
 const restored=recoverDraft({p:{...p,loras:[adapter]},refs:[],strokes:[],redo:[]},defaults);
 assert.equal(restored.payload.p.model,turbo);assert.equal(restored.payload.p.qwen_steps,8);
 assert.deepEqual(restored.payload.p.loras,[adapter]);assert.equal(supportsLora(turbo),true);
 assert.equal(loraProblem([adapter],turbo),'');assert.match(loraProblem([{...adapter,strength_clip:1}],turbo),/CLIP強度/);
});
