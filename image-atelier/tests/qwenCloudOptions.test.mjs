import test from 'node:test';
import assert from 'node:assert/strict';
import {CLOUD,cloudDefaults,cloudPayload,cloudProblem,extension,restoreCloud} from '../src/qwenCloudOptions.js';
import {referenceLimit} from '../src/qwenOptions.js';
import {recoverDraft} from '../src/draftValidation.js';
import {restorePromptModes} from '../src/promptEditorMode.js';
import {forecastCost} from '../src/usageData.js';

const initial={...cloudDefaults,model:CLOUD,mode:'generate',format:'png',provider:'mock',
 width:1024,height:1024,n:1,send_generation_refs:true,quality:'medium',qwen_negative:'old',loras:[]};
const target={id:'base',width:1024,height:1024};
const refs=[{id:'first',role:'palette',person:'A'},{id:'second',role:'pose',person:'B'}];

test('mode defaults follow the use case and retain explicit choices',()=>{
 assert.equal(extension(initial),'agent');
 assert.equal(extension({...initial,mode:'polish'}),'direct');
 assert.equal(extension({...initial,mode:'polish',cloudExtend:'off'}),'off');
 assert.equal(referenceLimit(initial),10);
 assert.equal(referenceLimit({...initial,mode:'polish'}),9);
 assert.equal(forecastCost([],initial),null);
});

test('only sent references and supported controls go to the preview',()=>{
 const p={...initial,cloudSeed:'0',cloudExtend:'off',cloudAuto:true};
 const sent=cloudPayload(p,target,refs,[]);
 assert.equal(sent.target,null);
 assert.deepEqual(sent.refs,refs);
 assert.equal(sent.seed,0);
 assert.equal(sent.prompt_extend,false);
 for(const field of ['width','height','enable_thinking','prompt_extend_mode','qwen_negative','loras','quality'])
  assert.equal(field in sent,false,field);
 assert.deepEqual(cloudPayload({...p,send_generation_refs:false},target,refs,[]).refs,[]);
 const edit=cloudPayload({...p,mode:'polish',cloudRefs:false},target,refs,[]);
 assert.equal(edit.target,target.id);
 assert.deepEqual(edit.refs,[]);
});

test('check seed, size and reference boundaries',()=>{
 for(const seed of ['','0','2147483647'])assert.equal(cloudProblem({...initial,cloudSeed:seed},null,refs),'');
 for(const seed of ['-1','0.1','2147483648'])assert.ok(cloudProblem({...initial,cloudSeed:seed},null,refs));
 for(const [w,h] of [[512,512],[2048,2048],[2048,256]])assert.equal(cloudProblem({...initial,width:w,height:h},null,refs),'');
 for(const [w,h] of [[511,512],[2049,2048],[2049,256]])assert.ok(cloudProblem({...initial,width:w,height:h},null,refs));
 assert.ok(cloudProblem({...initial,mode:'polish'},target,Array(10).fill(refs[0])));
 assert.equal(cloudProblem({...initial,mode:'polish',cloudRefs:false},target,Array(10).fill(refs[0])),'');
});

test('history and draft restoration never arms another provider',()=>{
 const history=restoreCloud({...initial,provider:'qwen_cloud',prompt_extend:false,seed:0,auto_size:true,watermark:true});
 assert.equal(history.provider,'mock');
 assert.equal(history.cloudExtend,'off');
 assert.equal(history.cloudSeed,'0');
 assert.equal(history.cloudAuto,true);
 assert.equal(history.cloudWatermark,true);
 assert.equal(restorePromptModes({[CLOUD]:'tags'})[CLOUD],'tags');
 for(const provider of ['openai','qwen_cloud','comfyui']){
  const draft=recoverDraft({p:{...initial,provider},refs},initial);
  assert.equal(draft.payload.p.provider,'mock');
  assert.equal(draft.payload.p.model,CLOUD);
  assert.deepEqual(draft.payload.refs,refs);
 }
});
