import test from 'node:test';
import assert from 'node:assert/strict';
import {CLOUD,cloudDefaults,cloudPayload,cloudProblem,startCloudEdit,extension,restoreCloud,matteKey} from '../src/qwenCloudOptions.js';
import {pixelLabel,seriesOutputs,stageLabel} from '../src/jobResult.js';
import {recoverDraft} from '../src/draftValidation.js';

const asset={id:'first',width:640,height:512,pixels:{channels:'RGBA',transparent:true,semitransparent:true}};
const refs=[{id:'material',role:'pose',person:'A'}];
const standard={...cloudDefaults,model:CLOUD,provider:'mock',mode:'generate',width:512,height:512,
 format:'png',n:3,quality:'medium',keep:'keep this',change:'old instruction',send_generation_refs:true};
const strict={...standard,...startCloudEdit(standard,asset)};

test('a new edit clears previous changes, mask and output settings but retains keep and dimensions',()=>{
 assert.equal(strict.width,640);
 assert.equal(strict.height,512);
 assert.equal(strict.keep,'keep this');
 assert.equal(strict.change,'');
 assert.equal(strict.composite,false);
 assert.equal(strict.n,1);
 assert.equal(extension(strict),'off');
 const request=cloudPayload(strict,asset,refs,[{width:20}]);
 assert.deepEqual(request.refs,[]);
 assert.deepEqual(request.workspace_refs,refs);
 assert.equal(request.consistent_edit,true);
 assert.equal(request.force_rgba,false);
 assert.equal(request.prompt_extend,false);
 for(const key of ['strokes','prompt_extend_mode','enable_thinking','rgb_background'])assert.ok(!(key in request));
 assert.equal(extension(startCloudEdit(standard,asset,true)),'direct');
});

test('RGB conversion approval is tied to the input set and color',()=>{
 assert.ok(cloudProblem(strict,asset,refs));
 const ok={...strict,cloudMatteFor:matteKey(strict,asset,refs)};
 assert.equal(cloudProblem(ok,asset,refs),'');
 assert.equal(cloudPayload(ok,asset,refs,[]).rgb_background,'#ffffff');
 assert.ok(cloudProblem({...ok,cloudMatte:'#123456'},asset,refs));
 assert.ok(cloudProblem(ok,{...asset,id:'different'},refs));
 assert.ok(cloudProblem({...ok,cloudRefs:true},asset,refs));
 assert.ok(cloudProblem(ok,null,refs));
 assert.ok(cloudProblem({...ok,force_rgba:true},asset,refs));
 const multi={...ok,cloudEdit:'multi',cloudRefs:true};
 assert.ok(cloudProblem(multi,asset,refs));
 const accepted={...multi,cloudMatteFor:matteKey(multi,asset,refs)};
 assert.equal(cloudProblem(accepted,asset,refs),'');
 const payload=cloudPayload(accepted,asset,refs,[]);
 assert.equal(payload.experimental_multi,true);
 assert.deepEqual(payload.refs,refs);
 assert.equal(restoreCloud(payload).cloudEdit,'multi');
});

test('draft and history retain explicit choices without rearming live generation',()=>{
 const rgba={...standard,cloudEdit:'rgba'};
 assert.equal(extension(rgba),'agent');
 assert.equal(extension({...rgba,cloudExtend:'off'}),'off');
 const saved=recoverDraft({p:rgba,refs},standard);
 assert.equal(saved.payload.p.cloudEdit,'rgba');
 const request=cloudPayload(rgba,null,refs,[]);
 assert.equal(request.force_rgba,true);
 assert.equal(request.consistent_edit,false);
 const history=restoreCloud({...standard,...request,provider:'qwen_cloud'});
 assert.equal(history.provider,'mock');
 assert.equal(history.cloudEdit,'rgba');
 assert.equal(history.n,3);
 const edit=restoreCloud({...standard,...cloudPayload(strict,asset,refs,[]),change:'old change'});
 assert.equal(edit.cloudEdit,'strict');
 assert.equal(edit.cloudRefs,false);
 assert.equal(edit.change,'old change');
});

test('series is independent of history pagination and labels distinguish transparent pixels',()=>{
 const parent={id:'parent',lineage:{series_id:'S',step:1,index:1},kind:'composite'};
 const child={id:'child',lineage:{series_id:'S',step:2,index:0},kind:'raw'};
 assert.deepEqual(seriesOutputs([{outputs:[child]},{outputs:[asset,parent]}],child),[parent,child]);
 assert.ok(stageLabel(parent).includes('合成 2'));
 assert.equal(pixelLabel(asset.pixels),'RGBA · 半透明あり');
 assert.equal(pixelLabel({channels:'RGBA',transparent:false}),'RGBA · 透過なし');
 assert.equal(pixelLabel({channels:'RGB',transparent:false}),'RGB · 透過なし');
 assert.equal(pixelLabel({channels:'RGBA',transparent:true,alpha_max:0}),'RGBA · 全透明');
});
