import test from 'node:test';
import assert from 'node:assert/strict';
import {loraProblem} from '../src/loraOptions.js';
import {selectLocalModel,localDefaults} from '../src/localModels.js';
import {recoverDraft} from '../src/draftValidation.js';
import {qwenDefaults} from '../src/qwenOptions.js';
import {writeRecord,readRecord} from '../src/workspace.js';
import 'fake-indexeddb/auto';

const adapter={name:'folder/style.safetensors',strength_model:.8,strength_clip:0};
test('LoRA selection and strengths survive draft storage and history-style defaults',async()=>{
 const defaults={...qwenDefaults,...localDefaults,model:'Qwen-Image-2.1',mode:'generate',provider:'mock',quality:'medium',format:'png'};
 const p={...defaults,loras:[adapter]};
 await writeRecord('drafts',{id:'loras',revision:1,schema:1,payload:{p,strokes:[],redo:[],refs:[]}});
 const saved=(await readRecord('drafts','loras')).payload;
 assert.deepEqual(recoverDraft(saved,defaults).payload.p.loras,[adapter]);
 assert.deepEqual({...defaults,...p}.loras,[adapter]);
 assert.deepEqual(recoverDraft({p:{model:p.model}},defaults).payload.p.loras,[]);
});
test('switching model clears adapters and staying on the same model preserves them',()=>{
 const p={model:'Qwen-Image-2.1',loras:[adapter]};
 assert.deepEqual(selectLocalModel(p,'SDXL').loras,[]);
 assert.deepEqual(selectLocalModel(p,'gpt-image-2.5-sunburst').loras,[]);
 assert.deepEqual(selectLocalModel(p,p.model).loras,[adapter]);
});
test('malformed LoRAs do not break draft restoration and invalid values block generation',()=>{
 for(const values of [null,{},[null],[{}],[{...adapter,strength_model:NaN}],[{...adapter,strength_model:''}],[{...adapter,strength_clip:3}],Array(9).fill(adapter)]){
  assert.ok(loraProblem(values,'Qwen-Image-2.1'));
  const restored=recoverDraft({p:{model:'Qwen-Image-2.1',loras:values}},{model:'Qwen-Image-2.1',loras:[]});
  assert.deepEqual(restored.payload.p.loras,[]);assert.ok(restored.warnings.length);
 }
 assert.equal(loraProblem([adapter],'Anima'),'');
 const restored=recoverDraft({p:{model:'Anima',loras:[adapter]}},{model:'Anima',loras:[]});
 assert.deepEqual(restored.payload.p.loras,[adapter]);
 assert.ok(loraProblem([{...adapter,strength_clip:1}],'Anima'));
 assert.ok(loraProblem([adapter],'FLUX.1-dev'));
 assert.ok(loraProblem([{...adapter,strength_clip:1}],'Qwen-Image-2.1'));
 assert.equal(loraProblem([{...adapter,strength_clip:1}],'SDXL'),'');
});
