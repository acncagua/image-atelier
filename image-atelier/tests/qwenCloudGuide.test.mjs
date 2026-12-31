import test from 'node:test';
import assert from 'node:assert/strict';
import {CLOUD,cloudDefaults,cloudPayload,cloudProblem,extraCount,extension,restoreCloud,hasGuide} from '../src/qwenCloudOptions.js';
import {referenceLimit} from '../src/qwenOptions.js';
import {recoverDraft} from '../src/draftValidation.js';

const p={...cloudDefaults,model:CLOUD,provider:'mock',mode:'inpaint',width:512,height:512,
 format:'png',quality:'medium',n:1,composite:false,feather:8,send_generation_refs:true};
const target={id:'target',width:512,height:512};
const stroke=[{width:22,erase:false,points:[[25,35]]}];
const refs=Array.from({length:9},(_,i)=>({id:'image'+i,role:'palette'}));

test('guide and local merge are independent and disabled by default',()=>{
 assert.equal(hasGuide(p),false);
 assert.equal(extension(p),'direct');
 for(const guide of [true,false])for(const composite of [true,false]){
  const edit={...p,cloudMaskGuide:guide,composite};
  const body=cloudPayload(edit,target,[],stroke);
  assert.equal(body.composite,composite);
  assert.equal(!!body.guide_from_mask,guide);
  assert.equal(body.consistent_edit,false);
  assert.equal(body.force_rgba,false);
  assert.equal(body.prompt_extend,!guide);
  if(guide){
   assert.equal('enable_thinking' in body,false);
   assert.equal('prompt_extend_mode' in body,false);
  }
  assert.equal(restoreCloud(body).cloudMaskGuide,guide);
 }
 assert.equal(extension({...p,cloudExtend:'direct',cloudMaskGuide:true}),'direct');
});

test('only guided inpaint reserves the second image slot',()=>{
 const guided={...p,cloudMaskGuide:true};
 assert.equal(extraCount(guided,refs.slice(1)),9);
 assert.equal(referenceLimit(guided),8);
 assert.equal(referenceLimit(p),9);
 assert.equal(cloudProblem(guided,target,refs.slice(1),stroke),'');
 assert.ok(cloudProblem(guided,target,refs,stroke));
 assert.equal(cloudProblem({...guided,cloudRefs:false},target,refs,stroke),'');
 assert.equal(referenceLimit({...guided,mode:'generate'}),10);
 assert.equal('guide_from_mask' in cloudPayload({...guided,mode:'polish'},target,[],stroke),false);
 assert.equal(restoreCloud({...p,guide_id:'old'}).cloudGuide,'old');
 assert.equal(hasGuide(restoreCloud({...p,guide_id:'old'})),true);
});

test('guard empty selection, incompatible modes and restored drafts',()=>{
 const guided={...p,cloudMaskGuide:true};
 assert.ok(cloudProblem(guided,target,[],[]));
 assert.ok(cloudProblem(guided,target,[],[{...stroke[0],erase:true}]));
 assert.ok(cloudProblem({...guided,cloudEdit:'strict'},target,[],stroke));
 assert.ok(cloudProblem({...guided,cloudAuto:true,composite:true},target,[],stroke));
 assert.ok(cloudProblem({...guided,width:768,composite:true},target,[],stroke));
 const restored=recoverDraft({p:guided,refs:refs.slice(1),strokes:stroke,redo:[]},p);
 assert.equal(restored.payload.p.cloudMaskGuide,true);
 assert.deepEqual(restored.payload.strokes,stroke);
 assert.equal(restored.payload.p.provider,'mock');
});
