import 'fake-indexeddb/auto';
import assert from 'node:assert/strict';
import test from 'node:test';
import {Registration,writeRecord,readRecord,validateDraft,archiveDraft,listRecords} from '../src/workspace.js';
import {recoverDraft,resolveDraftAssets} from '../src/draftValidation.js';
import {readFileSync} from 'node:fs';
import {tagContext,insertTag} from '../src/tagCompletion.js';
import {upscalePlan,upscaleDefaults,restoreUpscaleOptions} from '../src/upscalePlan.js';
import {elapsedText} from '../src/jobResult.js';
import {sketchEnabled} from '../src/sketch.js';
import {promptEditorMode,restorePromptModes} from '../src/promptEditorMode.js';
import {api} from '../src/api.js';

test('overlapping polls share only pending GETs and release the gate after failures',async()=>{
 const original=globalThis.fetch;let release,calls=0;
 try{
  globalThis.fetch=async()=>{calls++;await new Promise(resolve=>release=resolve);return new Response('{"ok":true}');};
  const first=api('jobs'),second=api('jobs');assert.equal(first,second);assert.equal(calls,1);release();
  assert.deepEqual(await first,{ok:true});await second;
  globalThis.fetch=async()=>{calls++;return new Response('{"detail":"unavailable"}',{status:503});};
  await assert.rejects(api('jobs'),e=>e.status===503);assert.equal(calls,2);
  globalThis.fetch=async()=>{calls++;return new Response('{"ok":true}');};
  assert.deepEqual(await api('jobs'),{ok:true});assert.equal(calls,3);
  await Promise.all([api('jobs',{id:'first'}),api('jobs',{id:'second'})]);assert.equal(calls,5);
 }finally{release?.();globalThis.fetch=original;}
});

test('prompt editor defaults and per-model manual choices survive draft storage',async()=>{
 assert.equal(promptEditorMode('SDXL'),'tags');assert.equal(promptEditorMode('gpt-image-2.5-sunburst'),'instructions');
 const promptModes={SDXL:'instructions','gpt-image-2.5-sunburst':'tags'};
 const payload={promptModes,instructionEditors:{change:{selected:['background'],values:{background:'港'},extra:'original tags'},keep:{selected:['face'],values:{},extra:'keep text'}},p:{change:'original',keep:'keep',qwen_negative:'negative'}};
 const before=structuredClone(payload);await writeRecord('drafts',{id:'prompt-modes',revision:1,schema:1,payload});
 const restored=(await readRecord('drafts','prompt-modes')).payload;assert.deepEqual(restored,before);
 const preferences=restorePromptModes(restored.promptModes);
 assert.equal(promptEditorMode('SDXL',preferences),'instructions');assert.equal(promptEditorMode('gpt-image-2.5-sunburst',preferences),'tags');
 assert.equal(promptEditorMode('gpt-image-2.5-flare',preferences),'instructions');
 assert.deepEqual(restorePromptModes({SDXL:'unsupported',unknown:'tags'}),{});assert.deepEqual(restorePromptModes(null),{});
 assert.equal(promptEditorMode('SDXL',restorePromptModes(undefined)),'tags');
});

test('Sketch color strokes, opacity and undo survive draft restoration',async()=>{
 const {localDefaults,selectLocalModel}=await import('../src/localModels.js');
 const defaults=selectLocalModel({...localDefaults,...qwenDefaults,mode:'polish',provider:'comfyui',quality:'medium'},'SDXL');
 const p={...defaults,sketch:true,sketch_color:'#00ff00',sketch_opacity:.5};
 const stroke={width:30,points:[[20,40]],color:'#ff0000',opacity:.7};
 const saved={p,strokes:[stroke],redo:[{...stroke,erase:true}],refs:[]};
 const restored=recoverDraft(saved,defaults).payload;assert.deepEqual(restored.p,p);assert.deepEqual(restored.strokes,saved.strokes);assert.deepEqual(restored.redo,saved.redo);
 assert.equal(sketchEnabled(p),true);assert.equal(sketchEnabled({...p,mode:'inpaint'}),true);assert.equal(sketchEnabled({...p,mode:'generate'}),false);assert.equal(sketchEnabled({...p,model:'Qwen-Image-2.1'}),false);
 const bad=recoverDraft({...saved,strokes:[{...stroke,color:'bad'}]},defaults);assert.deepEqual(bad.payload.strokes,[]);assert.ok(bad.warnings.length);
});

test('finished recovered jobs without a duration do not keep counting elapsed time',()=>{
 for(const status of ['completed','failed','cancelled','unknown','local_error']){
  const job={status,started:100};assert.equal(elapsedText(job,200000),'時間未記録');assert.equal(elapsedText(job,2000000),'時間未記録');
 }
 assert.equal(elapsedText({status:'sending',started:100},103000),'3秒');
 assert.equal(elapsedText({status:'completed',started:100,elapsed:57.63},200000),'57.63秒');
});

test('tag completion replaces the tag around the caret and preserves later tags',()=>{
 const text='1girl, blu_hair, smile',caret=text.indexOf('blu')+3;
 const context=tagContext(text,caret);assert.equal(context.query,'blu');
 const completed=insertTag(text,context,'blue_hair');assert.equal(completed.value,'1girl, blue hair, smile');assert.equal(completed.caret,completed.value.indexOf('smile'));
 const ending='long h';assert.equal(insertTag(ending,tagContext(ending,ending.length),'long_hair').value,'long hair, ');
 const newline='long h\nsmile';assert.equal(insertTag(newline,tagContext(newline,6),'long_hair').value,'long hair\nsmile');
});

test('tag completion inserts before existing prompt text without swallowing its next tag',()=>{
 const suffix=' fuzichoco, incredibly absurdres, highres, masterpiece, newest, ';
 const text='1girl,shig'+suffix,caret='1girl,shig'.length;
 const result=insertTag(text,tagContext(text,caret),'shigure_(kancolle)');
 assert.equal(result.value,'1girl,shigure \\(kancolle\\),'+suffix);
 assert.equal(result.caret,result.value.indexOf('fuzichoco'));
 const adjacent='1girl, shigfuzichoco, highres';
 const inserted=insertTag(adjacent,tagContext(adjacent,'1girl, shig'.length),'shigure_(kancolle)');
 assert.equal(inserted.value,'1girl, shigure \\(kancolle\\), fuzichoco, highres');
 const negative='lowres, bad h bad anatomy, watermark';
 assert.equal(insertTag(negative,tagContext(negative,'lowres, bad h'.length),'bad_hands').value,'lowres, bad hands, bad anatomy, watermark');
 const weighted='(shig fuzichoco:1.2), highres';
 assert.equal(insertTag(weighted,tagContext(weighted,5),'shigure_(kancolle)').value,'(shigure \\(kancolle\\), fuzichoco:1.2), highres');
});

test('tag completion consumes matching continuations without duplicating an existing tag suffix',()=>{
 for(const text of ['blu_hair, smile','blue hair, smile']){
  const result=insertTag(text,tagContext(text,3),'blue_hair');
  assert.equal(result.value,'blue hair, smile');
 }
 const spaced='long hair, smile';
 assert.equal(insertTag(spaced,tagContext(spaced,4),'long_hair').value,'long hair, smile');
 const sameTag='fuzfuzichoco, highres';
 assert.equal(insertTag(sameTag,tagContext(sameTag,3),'fuzichoco').value,'fuzichoco, fuzichoco, highres');
});

test('tag completion keeps attention weights and escapes tag-name parentheses',()=>{
 const weighted='1girl, (long h:1.2), smile';
 const result=insertTag(weighted,tagContext(weighted,weighted.indexOf(':')),'long_hair');assert.equal(result.value,'1girl, (long hair:1.2), smile');
 const final='(long h:1.2)';assert.equal(insertTag(final,tagContext(final,7),'long_hair').value,'(long hair:1.2), ');
 const unfinished='(long h';assert.equal(insertTag(unfinished,tagContext(unfinished,unfinished.length),'long_hair').value,'(long hair');
 assert.equal(insertTag('miku',tagContext('miku',4),'hatsune_miku_(vocaloid)').value,'hatsune miku \\(vocaloid\\), ');
 assert.equal(tagContext(weighted,weighted.indexOf(':')+2),null);
});

test('tag completion ignores selected text, short input, Japanese and network/wildcard syntax',()=>{
 for(const text of ['x','日本語','<lora:test','__wildcard',''])assert.equal(tagContext(text,text.length),null);
 assert.equal(tagContext('long hair',2,5),null);
 assert.equal(tagContext('1girl, ',7),null);
 assert.equal(tagContext('1girl,  long h',14).query,'long h');
});

test('frozen registration survives editing and lost acknowledgement without extra job',async()=>{
 const accepted=new Map();let submits=0;let lose=true;
 const request=async(path,body)=>{
  if(body){submits++;accepted.set(body.id,structuredClone(body));if(lose){lose=false;throw new Error('lost');}return {id:body.id};}
  const id=path.split('/')[1];if(!accepted.has(id)){let e=new Error('missing');e.status=404;throw e;}return {id};
 };
 const manager=new Registration('tab-one',request);const draft={prompt:'A',refs:[{id:'reference',role:'face'}]};
 await assert.rejects(manager.begin(draft));draft.prompt='B';draft.refs[0].role='style';
 const pending=await readRecord('registrations','tab-one');assert.equal(pending.payload.prompt,'A');assert.equal(pending.payload.refs[0].role,'face');
 const restored=new Registration('tab-one',request);restored.record=pending;await restored.reconcile();assert.equal(submits,1);
 await restored.begin(draft);assert.equal(submits,2);assert.equal(accepted.size,2);
});
test('double-click creates one registration',async()=>{
 let release;const hold=new Promise(r=>release=r);let sends=0;
 const manager=new Registration('double',async(_,p)=>{sends++;await hold;return {id:p.id};});
 const first=manager.begin({prompt:'same'});await assert.rejects(manager.begin({prompt:'same'}));
 release();await first;assert.equal(sends,1);
});
test('local persistence failure never registers a job',async()=>{
 let sends=0;const manager=new Registration('failure',async()=>sends++,async()=>{throw new Error('disk');});
 await assert.rejects(manager.begin({prompt:'A'}));assert.equal(sends,0);
});
test('unavailable lookup retains the original ID',async()=>{
 const manager=new Registration('lookup',async()=>{throw new Error('offline');});
 manager.record={payload:{id:'unchanged',prompt:'A'},state:'unconfirmed'};
 await assert.rejects(manager.reconcile(),/確認できません/);assert.equal(manager.record.payload.id,'unchanged');
});
test('404 reconciliation archives the frozen request and unlocks without sending it',async()=>{
 let posted;const manager=new Registration('lookup404',async(path,body)=>{if(body){posted=body;return {id:body.id};}let e=new Error('missing');e.status=404;throw e;});
 manager.record={id:'lookup404',revision:1,payload:{id:'fixed',prompt:'unchanged'},state:'unconfirmed'};
 assert.equal(await manager.reconcile(),null);assert.equal(posted,undefined);assert.equal(manager.record.state,'not_found');
 const archive=(await listRecords('archives')).find(r=>r.registration?.id==='lookup404');
 assert.equal(archive.registration.payload.id,'fixed');assert.equal(archive.payload.prompt,'unchanged');
 await manager.begin({prompt:'new input'});assert.notEqual(posted.id,'fixed');assert.equal(posted.prompt,'new input');
});

test('a saved failed job acknowledges the registration without any network request',async()=>{
 const manager=new Registration('known-failure',async()=>{throw new Error('must not request or POST');});
 manager.record={id:'known-failure',revision:1,state:'unconfirmed',payload:{id:'failed-job',prompt:'original'}};
 assert.equal(await manager.confirmExisting({id:'unrelated',status:'failed'}),null);
 const job={id:'failed-job',status:'failed'};assert.equal(await manager.confirmExisting(job),job);
 assert.equal(manager.record.state,'accepted');assert.equal(manager.record.payload.prompt,'original');
 assert.equal((await readRecord('registrations','known-failure')).jobId,'failed-job');
});

test('a failed archive write leaves the registration locked and never transmits',async()=>{
 const manager=new Registration('archive-full',async(path,body)=>{assert.equal(body,undefined);const e=new Error('missing');e.status=404;throw e;},async()=>false);
 manager.record={id:'archive-full',revision:1,state:'unconfirmed',payload:{id:'protected',prompt:'original'}};
 await assert.rejects(manager.reconcile(),/保管/);assert.equal(manager.record.state,'unconfirmed');assert.equal(manager.record.payload.id,'protected');
});
test('generation guard rejects out-of-order saves',async()=>{
 await writeRecord('drafts',{id:'ordered',revision:5,schema:1,payload:{prompt:'new'}});
 assert.equal(await writeRecord('drafts',{id:'ordered',revision:4,schema:1,payload:{prompt:'old'}}),false);
 assert.equal((await readRecord('drafts','ordered')).payload.prompt,'new');
});
test('draft roundtrip retains mask, undo, references and manually edited prompt',async()=>{
 const payload={targetId:'original',refs:[{id:'one',role:'face'},{id:'two',role:'style'}],prompt:'MANUALLY EDITED',promptValid:true,strokes:[{width:20,points:[[10,30]]}],redo:[{width:40,points:[[20,60]]}],p:{provider:'openai'}};
 await writeRecord('drafts',{id:'roundtrip',revision:1,schema:1,payload});assert.deepEqual((await readRecord('drafts','roundtrip')).payload,payload);
});
test('separate tab IDs never overwrite each other',async()=>{
 await Promise.all(['tab-A','tab-B'].map(id=>writeRecord('drafts',{id,revision:1,payload:{prompt:id}})));
 assert.equal((await readRecord('drafts','tab-A')).payload.prompt,'tab-A');assert.equal((await readRecord('drafts','tab-B')).payload.prompt,'tab-B');
});
test('legacy or malformed drafts remain recoverable in archives',async()=>{
 const record={schema:0,payload:{prompt:'legacy text',targetId:'missing'}};
 assert.equal(validateDraft(record).length,1);await archiveDraft(record,'legacy');
 assert.ok((await listRecords('archives')).some(r=>r.payload.payload.prompt==='legacy text'));
 assert.ok(validateDraft({schema:1,payload:null}).length);
});
test('invalid shapes cannot destroy recoverable manual text',()=>{
 const defaults={mode:'polish',provider:'mock',model:'gpt-image-2.5-sunburst',quality:'medium',format:'png',width:1920,height:1088};
 const saved={p:{model:'missing',width:'bad'},prompt:'keep this text',refs:[null],strokes:[{width:NaN,points:[]}],redo:[],pan:'invalid'};
 const {payload,warnings}=recoverDraft(saved,defaults);
 assert.equal(payload.prompt,'keep this text');assert.equal(payload.p.model,defaults.model);assert.deepEqual(payload.strokes,[]);assert.ok(warnings.length);
});
test('missing assets warn without changing text or source IDs',async()=>{
 const saved={targetId:'missing',refs:[{id:'missing-reference'}],prompt:'protected text'};
 const result=await resolveDraftAssets(saved,async()=>{const e=new Error('missing');e.status=404;throw e;});
 assert.equal(result.base,null);assert.equal(result.warnings.length,2);assert.equal(saved.prompt,'protected text');assert.equal(saved.targetId,'missing');
});
test('acknowledgement persistence failure keeps registration unconfirmed',async()=>{
 let writes=0;const manager=new Registration('ack-failure',async(_,body)=>({id:body.id}),async()=>{if(++writes===2)throw new Error('storage full');});
 await assert.rejects(manager.begin({prompt:'A'}));assert.equal(manager.record.state,'unconfirmed');
 await assert.rejects(manager.begin({prompt:'B'}));
});
test('persistent registration write failure blocks POST even after 404 reconciliation',async()=>{
 let posts=0;
 const manager=new Registration('write-failed',async(path,body)=>{if(body){posts++;return {id:body.id};}const e=new Error('missing');e.status=404;throw e;},async()=>{throw new Error('full');});
 await assert.rejects(manager.begin({prompt:'fixed'}));
 await assert.rejects(manager.reconcile());await assert.rejects(manager.reconcile());
 assert.equal(posts,0);
 assert.equal(manager.record.state,'unsaved');
});
test('transient draft asset failure must not return null assets',async()=>{
 const saved={targetId:'existing',resultId:'existing-result',refs:[],prompt:'keep'};
 await assert.rejects(resolveDraftAssets(saved,async()=>{const e=new Error('temporary');e.status=503;throw e;}));
 assert.equal(saved.targetId,'existing');assert.equal(saved.resultId,'existing-result');
});
test('missing registration is cleared without POST after storage recovers',async()=>{
 let full=true;let posts=0;let sent;
 const save=async()=>{if(full)throw new Error('full');return true;};
 const manager=new Registration('restore-storage',async(path,body)=>{if(body){posts++;sent=structuredClone(body);return {id:body.id};}const e=new Error('missing');e.status=404;throw e;},save);
 await assert.rejects(manager.begin({prompt:'fixed'}));const id=manager.record.payload.id;
 await assert.rejects(manager.reconcile());assert.equal(posts,0);
 full=false;await manager.reconcile();assert.equal(posts,0);assert.equal(manager.record.state,'not_found');
 await manager.begin({prompt:'fixed'});assert.equal(posts,1);assert.notEqual(sent.id,id);assert.equal(sent.prompt,'fixed');
});
test('stale persistence refusal is not considered a successful save',async()=>{
 let posts=0;const manager=new Registration('stale',async()=>posts++,async()=>false);
 await assert.rejects(manager.begin({prompt:'A'}));assert.equal(posts,0);assert.equal(manager.record.state,'unsaved');
});
test('offline draft load preserves IDs until the successful retry',async()=>{
 const saved={targetId:'target',resultId:'result',refs:[{id:'ref'}],prompt:'manual'};
 const snapshot=structuredClone(saved);
 await assert.rejects(resolveDraftAssets(saved,async()=>{throw new TypeError('Failed to fetch');}));
 assert.deepEqual(saved,snapshot);
 const restored=await resolveDraftAssets(saved,async id=>({id,width:1024,height:1024}));
 assert.equal(restored.base.id,'target');assert.equal(restored.out.id,'result');assert.deepEqual(restored.warnings,[]);
});
test('SwinIR preview follows the same round-half-up sizes and limits',()=>{
 const limits=JSON.parse(readFileSync(new URL('../upscale_limits.json',import.meta.url)));
 for(const [factor,width,height] of [[2,3840,2176],[1.5,2880,1632],[4,7680,4352]]){
  const p=upscalePlan(1920,1088,{...upscaleDefaults,factor},limits);assert.equal(p.width,width);assert.equal(p.height,height);
 }
 assert.equal(upscalePlan(11,13,{...upscaleDefaults,factor:1.5},limits).width,17);
 for(const options of [{factor:NaN},{factor:5},{tile:193},{overlap:192},{mode:'size',width:100,height:100}])assert.throws(()=>upscalePlan(1920,1088,{...upscaleDefaults,...options},limits));
});
test('old drafts gain SwinIR defaults; new drafts retain local options',async()=>{
 assert.deepEqual(restoreUpscaleOptions(undefined),upscaleDefaults);
 const options={...upscaleDefaults,mode:'size',width:3000,height:2000,fit:'crop',tile:128,overlap:16};
 await writeRecord('drafts',{id:'upscale-options',revision:1,payload:{upscaleOptions:options}});
 assert.deepEqual(restoreUpscaleOptions((await readRecord('drafts','upscale-options')).payload.upscaleOptions),options);
});

test('unified upscale mode and selected source survive validated draft recovery',async()=>{
 const payload={p:{mode:'upscale'},upscaleSource:'result',upscaleOptions:{...upscaleDefaults,factor:1.5},targetId:'base',resultId:'generated'};
 await writeRecord('drafts',{id:'unified-upscale',revision:1,payload});
 const recovered=recoverDraft((await readRecord('drafts','unified-upscale')).payload,{mode:'polish'});
 assert.equal(recovered.payload.p.mode,'upscale');assert.equal(recovered.payload.upscaleSource,'result');
 assert.equal(recovered.payload.upscaleOptions.factor,1.5);
 const assets=await resolveDraftAssets(recovered.payload,async id=>({id,width:1024,height:800}));
 assert.equal(assets.base.id,'base');assert.equal(assets.out.id,'generated');
});
import {instructionPresets,composeInstructions,parseInstructions,restoreInstructions} from '../src/instructionPresets.js';
test('instruction presets compose selected templates and extra text without duplication',()=>{
 const e={selected:['polish','expression'],values:{expression:'少し困った笑顔'},extra:'文字は読みやすくしてください。'};
 const text=composeInstructions('change',e);
 assert.ok(text.includes('【少し困った笑顔】'));assert.ok(text.startsWith(e.extra));
 assert.deepEqual(parseInstructions('change',text),e);
 assert.equal(composeInstructions('change',{...e,selected:[]}),e.extra);
});
test('all 18 templates roundtrip including parameter defaults',()=>{
 assert.equal(instructionPresets.change.length,10);assert.equal(instructionPresets.keep.length,8);
 for(const kind of ['change','keep'])for(const preset of instructionPresets[kind]){
  const text=composeInstructions(kind,{selected:[preset[0]],values:{},extra:''});
  const restored=parseInstructions(kind,text);assert.deepEqual(restored.selected,[preset[0]]);
  assert.equal(composeInstructions(kind,restored),text);
 }
});
test('legacy manual instructions and mixed historical ordering are preserved exactly',()=>{
 for(const text of ['顔立ちを維持する。\n自由な指示\n','手入力\n'+instructionPresets.keep[0][2],'']){
  assert.equal(composeInstructions('keep',restoreInstructions('keep',text,null)),text);
 }
});
test('draft restore retains deselected parameter values but rejects stale selections',()=>{
 const e={selected:[],values:{expression:'怒った顔'},extra:'手入力'};
 assert.deepEqual(restoreInstructions('change','手入力',e),e);
 assert.deepEqual(restoreInstructions('change','別の履歴の指示',e),{selected:[],values:{},extra:'別の履歴の指示'});
 assert.deepEqual(restoreInstructions('change','元の文章',{selected:['unknown'],values:{},extra:''}),{selected:[],values:{},extra:'元の文章'});
});

import {historyPage} from '../src/historyPages.js';
test('history pagination shows all records exactly once across 20-item pages',()=>{
 const items=Array.from({length:41},(_,id)=>({id}));
 const pages=[1,2,3].map(n=>historyPage(items,n));
 assert.deepEqual(pages.map(p=>p.items.length),[20,20,1]);
 assert.deepEqual(pages.flatMap(p=>p.items),items);
 assert.equal(historyPage(items,99).page,3);
 assert.equal(historyPage([],3).page,1);assert.equal(historyPage([],3).start,0);
 assert.equal(historyPage(items.slice(0,20),2).page,1);
});

test('upscale input accepts 2048 square and rejects an oversized edge',()=>{
 const limits=JSON.parse(readFileSync(new URL('../upscale_limits.json',import.meta.url)));
 assert.equal(upscalePlan(2048,2048,upscaleDefaults,limits).width,4096);
 assert.equal(upscalePlan(1152,2048,upscaleDefaults,limits).height,4096);
 assert.throws(()=>upscalePlan(2049,2048,upscaleDefaults,limits));
 assert.throws(()=>upscalePlan(2048,2048,{...upscaleDefaults,factor:4},limits));
});

import {forecastCost} from '../src/usageData.js';
test('cost forecast excludes mocks, unknown prices and other settings',()=>{
 const p={mode:'polish',model:'test',quality:'medium',width:1024,height:1024,n:2};
 const j={params:{...p,provider:'openai',n:1},status:'completed',estimate:.04};
 assert.equal(forecastCost([{...j,estimate:null}],p),null);
 assert.deepEqual(forecastCost([j,{...j,estimate:10,params:{...j.params,provider:'mock'}},{...j,estimate:5,params:{...j.params,width:2048}}],p),{amount:.08,samples:1});
});

import {QWEN_MODEL,qwenDefaults,qwenProblem} from '../src/qwenOptions.js';
test('Qwen settings survive draft restore and validate partial editing sizes',()=>{
 const defaults={mode:'polish',provider:'mock',model:'gpt-image-2.5-sunburst',quality:'medium',format:'png',width:512,height:512,...qwenDefaults};
 const saved={p:{...defaults,model:QWEN_MODEL,qwen_steps:8,qwen_seed:123},refs:[],strokes:[],redo:[]};
 const result=recoverDraft(saved,defaults).payload.p;
 assert.equal(result.model,QWEN_MODEL);assert.equal(result.qwen_steps,8);assert.equal(result.qwen_seed,123);
 assert.equal(qwenProblem(result),'');assert.equal(qwenProblem({...result,mode:'inpaint'}),'');assert.ok(qwenProblem({...result,mode:'inpaint'},{width:1024,height:512}));
 assert.ok(qwenProblem({...result,width:513}));assert.ok(qwenProblem({...result,qwen_stride:512}));
});

import {referenceLimit} from '../src/qwenOptions.js';
test('Qwen reference capacities leave slots for source and edit mask',()=>{
 assert.equal(referenceLimit({model:QWEN_MODEL,mode:'generate'}),10);
 assert.equal(referenceLimit({model:QWEN_MODEL,mode:'polish'}),9);
 assert.equal(referenceLimit({model:QWEN_MODEL,mode:'inpaint'}),8);
 assert.equal(referenceLimit({model:'gpt-image-2.5-sunburst',mode:'inpaint'}),7);
});

test('random Qwen seed remains minus one in restored editor settings',()=>{
 const defaults={mode:'polish',provider:'mock',model:QWEN_MODEL,quality:'medium',format:'png',width:512,height:512,...qwenDefaults};
 const p={...defaults,qwen_seed:-1};
 assert.equal(qwenProblem(p),'');assert.ok(qwenProblem({...p,qwen_seed:-2}));
 assert.equal(recoverDraft({p,refs:[],strokes:[],redo:[]},defaults).payload.p.qwen_seed,-1);
});


test('old preset-first drafts restore with manual instruction first',()=>{
 const editor={selected:['hair-opaque'],values:{},extra:'二人がお茶会をしている\n背景は庭園'};
 const old=instructionPresets.change[0][2]+'\n'+editor.extra;
 for(const saved of [editor,null]){
  const restored=restoreInstructions('change',old,saved);
  assert.deepEqual(restored,editor);
  assert.equal(composeInstructions('change',restored),editor.extra+'\n'+instructionPresets.change[0][2]);
 }
});
import {enhancementState} from '../src/enhancementState.js';
test('PE restore is offered only for the currently adopted result',()=>{
 const job={id:'pe1',status:'completed',params:{prompt:'original'},result:{rewritten_prompt:'enhanced'}};
 assert.deepEqual(enhancementState(job,'original',true,null),{active:false,canApply:true,previous:false});
 assert.deepEqual(enhancementState(job,'enhanced',true,'pe1'),{active:true,canApply:false,previous:false});
 for(const [text,matching,id] of [['new prompt',true,'pe1'],['enhanced',false,'pe1'],['enhanced',true,null],['original',false,null]]){
  assert.deepEqual(enhancementState(job,text,matching,id),{active:false,canApply:false,previous:true});
 }
});

import {enhancementVisible} from '../src/enhancementState.js';
test('dismissed PE results stay hidden even when old registration is polled again',()=>{
 const job={id:'pe1',status:'completed',params:{prompt:'source'},result:{rewritten_prompt:'enhanced'}};
 assert.equal(enhancementVisible(job,'source',true,null,'pe1'),true);
 assert.equal(enhancementVisible(job,'enhanced',true,'pe1','pe1'),true);
 assert.equal(enhancementVisible(job,'new input',true,null,null),false);
 assert.equal(enhancementVisible(job,'source',true,null,null),false);
 assert.equal(enhancementVisible(job,'enhanced',false,null,null),false);
 // Explicit history restore is the only way to show the adopted result again.
 assert.equal(enhancementVisible(job,'enhanced',true,'pe1','pe1'),true);
});

import {followedResult,nextResultEdit} from '../src/jobResult.js';
test('Qwen result tracking survives the intermediate local recovery state',()=>{
 let following=true;let shown=null;const image={id:'new-result'};
 for(const job of [{status:'sending',outputs:[]},{status:'local_error',outputs:[]},{status:'completed',outputs:[image]}]){
  if(following){const next=followedResult(job);if(next.image)shown=next.image;if(next.done)following=false;}
 }
 assert.equal(shown,image);assert.equal(following,false);
});
test('recoverable and incomplete results remain followed; completed GPU output finishes',()=>{
 for(const status of ['local_error','unknown','interrupted','export_failed','completed'])assert.equal(followedResult({status,outputs:[]}).done,false);
 const image={id:'upscale'};assert.deepEqual(followedResult({status:'completed',output:image}),{image,done:true});
 assert.equal(followedResult({status:'cancelled'}).done,true);
 assert.equal(followedResult({status:'failed'}).done,true);
});

test('continuing an inpaint result preserves its mask and scales it to the new image',()=>{
 const source={width:1024,height:768};
 const strokes=[
  {width:40,points:[[256,384],[512,576]],color:'#125678',opacity:0.75},
  {width:20,points:[[512,576]],erase:true},
 ];
 const job={outputs:[],params:{mode:'inpaint',strokes,input_snapshots:[source]}};
 assert.deepEqual(nextResultEdit(job,source),{mode:'inpaint',strokes});
 assert.deepEqual(nextResultEdit(job,{width:512,height:576}),{mode:'inpaint',strokes:[
  {...strokes[0],width:20,points:[[128,288],[256,432]]},
  {...strokes[1],width:10,points:[[256,432]]},
 ]});
 assert.deepEqual(nextResultEdit({params:job.params},source),{mode:'polish',strokes:[]});
});

test('reference-sheet role and opt-in survive draft restoration',()=>{
 const saved={p:{reference_sheets:true},refs:[{id:'sheet',role:'reference',person:'A'}],strokes:[],redo:[]};
 const restored=recoverDraft(saved,{reference_sheets:false});
 assert.equal(restored.payload.p.reference_sheets,true);
 assert.equal(restored.payload.refs[0].role,'reference');
});


test('local model switches use selected defaults and preserve recoverable references', async()=>{
 const {localModels,selectLocalModel,supportsReferences}=await import('../src/localModels.js');
 for(const [model,spec] of Object.entries(localModels)){
  const selected=selectLocalModel({...qwenDefaults,mode:'inpaint',model:'Qwen-Image-2.1'},model);
  assert.equal(selected.qwen_cfg,spec.cfg);
  assert.equal(selected.qwen_steps,spec.steps);
  assert.equal(selected.composite,true);
  assert.equal(supportsReferences(model),spec.references);
  assert.equal(referenceLimit({...selected,mode:'generate'}),spec.references?spec.max_images:0);
 }
 assert.equal(referenceLimit({model:'FLUX.1-Kontext-dev',mode:'polish'}),0);
});

test('SDXL defaults and Hires geometry survive draft restoration',async()=>{
 const {selectLocalModel,localDefaults,localOutputSize}=await import('../src/localModels.js');
 const selected=selectLocalModel({...qwenDefaults,...localDefaults,provider:'comfyui',quality:'medium',model:'Anima',mode:'generate',width:512,height:512},'SDXL');
 assert.equal(selected.clip_skip,2);assert.equal(selected.denoise,.7);assert.equal(selected.qwen_cfg,7);assert.equal(qwenProblem(selected),'');
 assert.equal(selected.scheduler,'automatic');
 assert.equal(selected.qwen_seed,-1);assert.equal(selected.hires_fix,true);
 assert.deepEqual(localOutputSize(selected),[1920,1088]);
 const p={...selected,hires_fix:true,hires_scale:1.5,hires_steps:10,hires_upscaler:'model:4x-UltraSharp.pth',inpaint_area:'masked',inpaint_padding:64,sampler:'euler',scheduler:'normal'};
 const restored=recoverDraft({p,refs:[],strokes:[],redo:[]},selected).payload.p;
 assert.deepEqual(restored,p);assert.deepEqual(localOutputSize(restored),[1440,832]);
 assert.deepEqual(localOutputSize({...restored,mode:'inpaint'},{width:641,height:479}),[641,479]);
 assert.equal(qwenProblem({...restored,mode:'inpaint'},{width:641,height:479}),'');
 assert.ok(qwenProblem({...restored,qwen_cfg:31}));assert.ok(qwenProblem({...restored,width:2048,hires_scale:4}));
});

test('SDXL Automatic follows Neo defaults while manual schedules survive restore',async()=>{
 const {resolveSdxlScheduler}=await import('../src/sdxlScheduler.js');
 for(const [sampler,scheduler] of Object.entries({dpmpp_2m:'karras',dpmpp_sde_gpu:'karras',dpmpp_2m_sde:'exponential',dpmpp_3m_sde:'exponential',dpm_2:'karras',euler:'normal',euler_ancestral:'normal',uni_pc:'normal',ddim:'ddim_uniform'}))assert.equal(resolveSdxlScheduler(sampler),scheduler);
 assert.equal(resolveSdxlScheduler('euler','karras'),'karras');
 const {selectLocalModel,localDefaults}=await import('../src/localModels.js');
 const defaults=selectLocalModel({...qwenDefaults,...localDefaults,mode:'generate'},'SDXL');
 assert.equal(recoverDraft({p:{...defaults,scheduler:'automatic'}},defaults).payload.p.scheduler,'automatic');
 assert.equal(recoverDraft({p:{...defaults,scheduler:'exponential'}},defaults).payload.p.scheduler,'exponential');
});

test('SDXL edit modes ignore restored Hires flags and oversized second-pass settings',async()=>{
 const {selectLocalModel,localDefaults,localOutputSize,sdxlHiresEnabled}=await import('../src/localModels.js');
 const base={...selectLocalModel({...qwenDefaults,...localDefaults,mode:'generate'},'SDXL'),width:2048,height:1024};
 const old={...base,hires_fix:true,hires_scale:4,hires_steps:200};
 for(const mode of ['polish','inpaint']){
  const p={...old,mode};assert.equal(sdxlHiresEnabled(p),false);assert.deepEqual(localOutputSize(p),[2048,1024]);assert.equal(qwenProblem(p),'');
 }
 assert.deepEqual(localOutputSize({...old,mode:'inpaint',inpaint_area:'masked'},{width:641,height:479}),[641,479]);
 assert.equal(sdxlHiresEnabled(old),true);assert.ok(qwenProblem(old));
});
