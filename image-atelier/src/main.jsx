import React,{useState,useEffect,useRef,useMemo} from 'react';
import {createRoot} from 'react-dom/client';
import {api,bootstrap,upload} from './api';
import {CloudControls,CloudReview} from './QwenCloudControls';
import {CLOUD,cloudDefaults,cloudPayload,cloudProblem,restoreCloud,useRefs,startCloudEdit,continuing,hasGuide,maskGuide} from './qwenCloudOptions';
import CloudBilling,{CloudTotals} from './CloudBilling';
import CloudSettings from './CloudSettings';
import Canvas from './Canvas';
import LocalControls from './LocalControls';
import OutputFolders from './OutputFolders';
import VramControls from './VramControls';
import StrataSettings from './StrataSettings';
import {localModels,localSpec,isLocalModel,supportsReferences,localDefaults,selectLocalModel,selectMode,localOutputSize} from './localModels';
import {followedResult,nextResultEdit,pixelLabel,stageLabel} from './jobResult';
import {createJobPoller} from './jobPolling';
import {promptInputKey} from './promptRevision';
import {QWEN_MODEL,qwenDefaults,qwenProblem,referenceLimit} from './qwenOptions';
import ImageViewer from './ImageViewer';
import GifPreview from './GifPreview';
import {canGenerateGif,gifDefaults,gifLimits,normalizeImageFormat,outputLabel,outputDimensions} from './imageOptions';
import PromptEnhancer from './PromptEnhancer';
import {DropZone,References} from './Inputs';
import HistoryTabs from './HistoryTabs';
import UsagePanel from './UsagePanel';
import {forecastCost} from './usageData';
import PromptPanel from './PromptPanel';
import {promptEditorMode} from './promptEditorMode';
import TagTextarea from './TagTextarea';
import {sdxlInitialPrompt,sdxlInitialNegative} from './sdxlPrompts';
import {composeInstructions,restoreInstructions,parseInstructions} from './instructionPresets';
import './styles.css';
import useDraft from './useDraft';
import {Registration,readRecord,listRecords,writeRecord,archiveDraft} from './workspace';
import DrawingControls from './DrawingControls';
import InpaintArea from './InpaintArea';
import {sketchEnabled} from './sketch';
import UpscaleControls,{upscaleDefaults} from './Upscale';
import {restoreUpscaleOptions} from './upscalePlan';
import {recoverDraft,resolveDraftAssets} from './draftValidation';

const defaults={...cloudDefaults,...qwenDefaults,...localDefaults,...gifDefaults,reference_sheets:false,send_generation_refs:true,mode:'polish',provider:'mock',model:'gpt-image-2.6-sunburst',quality:'medium',width:1920,height:1088,n:1,format:'png',change:'',keep:'顔立ち、表情、構図、髪型、衣装を維持する。肌の塗りと光は編集対象に合わせる。',composite:false,feather:8};
function App(){
 const [viewerAsset,setViewerAsset]=useState(null);
 const [peApplied,setPEApplied]=useState(null);
 const [qwenKeep,setQwenKeep]=useState(false);
 const [vram,setVram]=useState(null);
 const [localReady,setLocalReady]=useState(false);
 const [localConfigRevision,setLocalConfigRevision]=useState(0);
 const [recovering,setRecovering]=useState(false);
 const sessionRequests=useRef(Promise.resolve());
 const [peResultId,setPEResultId]=useState(null);
 const [usage,setUsage]=useState(null),[usageError,setUsageError]=useState(''),[retrySource,setRetrySource]=useState(null);
 const refreshUsage=()=>api('usage-summary').then(value=>{setUsage(value);setUsageError('');}).catch(()=>setUsageError('料金集計を取得できません。'));
 const [instructionEditors,setInstructionEditors]=useState(()=>({change:parseInstructions('change',defaults.change),keep:parseInstructions('keep',defaults.keep)}));
 const [promptModes,setPromptModes]=useState({});
 function loadParameters(next,saved){next=restoreCloud(next);const editors={change:restoreInstructions('change',next.change||'',saved?.change),keep:restoreInstructions('keep',next.keep||'',saved?.keep)};const normalized=normalizeImageFormat({...next,change:composeInstructions('change',editors.change),provider:['qwen','comfyui'].includes(next.provider)?'mock':next.provider});setP(normalized);setInstructionEditors(editors);return normalized;}
 function updateInstructions(kind,editor){setInstructionEditors(old=>({...old,[kind]:editor}));setP(old=>({...old,[kind]:composeInstructions(kind,editor)}));}
 const [boot,setBoot]=useState(null),[p,setP]=useState(defaults),[target,setTarget]=useState(null),[refs,setRefs]=useState([]),[result,setResult]=useState(null),[jobs,setJobs]=useState([]),[message,setMessage]=useState(''),[settingsOpen,setSettingsOpen]=useState(false),[settings,setSettings]=useState(null),[presets,setPresets]=useState([]),[presetName,setPresetName]=useState(''),[prompt,setPrompt]=useState(null),[promptOpen,setPromptOpen]=useState(false),[busy,setBusy]=useState(false),[tool,setTool]=useState('pan'),[brush,setBrush]=useState(40),[strokes,setStrokes]=useState([]),[redo,setRedo]=useState([]),[zoom,setZoom]=useState(0),[pan,setPan]=useState([0,0]),[lockRatio,setLockRatio]=useState(false),[adjust,setAdjust]=useState('crop');
 const [upscaleSource,setUpscaleSource]=useState('target'),[upscaleOptions,setUpscaleOptions]=useState(upscaleDefaults),[gpuJobs,setGpuJobs]=useState([]),[upscaleReady,setUpscaleReady]=useState(false);
 const gate=useRef(false),registration=useRef(null);
 const [promptSourceKey,setPromptSourceKey]=useState(null);
 const [promptValid,setPromptValid]=useState(false),[promptArchive,setPromptArchive]=useState([]),[pending,setPending]=useState(null),[tracked,setTracked]=useState([]),[follow,setFollow]=useState(null),[registrationReady,setRegistrationReady]=useState(false),[localEdits,setLocalEdits]=useState([]),[health,setHealth]=useState(null),[draftOptions,setDraftOptions]=useState([]);
 const sourceKey=promptInputKey(p,refs,target?.id||null,strokes);
 const latestSourceKey=useRef(sourceKey);latestSourceKey.current=sourceKey;
 const promptCurrent=promptValid&&promptSourceKey===sourceKey;
 const isLocal=isLocalModel(p.model);
 const isCloud=p.model===CLOUD;
 const [cloudStatus,setCloudStatus]=useState(null);
 const [reviewError,setReviewError]=useState('');
 const [settingsError,setSettingsError]=useState('');
 const modelOutputs=useRef(new Map());
 const cloudIssue=isCloud&&p.mode!=='upscale'?cloudProblem(p,target,refs,strokes):'';
 useEffect(()=>{
  if(!isCloud||settingsOpen)return;
  let active=true;
  api('qwen-cloud/status').then(s=>{if(active)setCloudStatus(s);}).catch(()=>{if(active)setCloudStatus(null);});
  return ()=>{active=false;};
 },[isCloud,settingsOpen]);
 function chooseModel(model){
  modelOutputs.current.set(p.model,{width:p.width,height:p.height,n:p.n,format:p.format});
  const saved=modelOutputs.current.get(model);
  setP(old=>{
   const next=selectLocalModel(old,model);
   if(model===CLOUD){
    const base=target&&old.mode!=='generate'?target:{width:1920,height:1088};
    return {...next,provider:'mock',format:'png',n:1,width:base.width,height:base.height,...saved};
   }
   if(old.model===CLOUD)return normalizeImageFormat({...next,provider:'mock',n:1,...saved});
   return normalizeImageFormat(next);
  });
  setPromptValid(false);
 }
 useEffect(()=>{
  if(isLocal)return;
  refreshUsage();
  const timer=setInterval(refreshUsage,60000);
  return()=>clearInterval(timer);
 },[isLocal,jobs]);
 const resultJob=useMemo(()=>result?jobs.find(job=>job.outputs?.some(output=>output.id===result.id)):null,[jobs,result]);
 const resultSeed=resultJob?.qwen_seed_used;
 const canUseResultSeed=Number.isInteger(resultSeed)&&resultSeed>=0&&resultSeed<=4294967295;
 const inputMode=promptEditorMode(p.model,promptModes);
 const drawingSketch=!!boot?.sketch_available&&sketchEnabled(p);
 const spec=localSpec(p.model);
 const gifOutput=p.format==='gif';
 const autoGifSize=gifOutput&&p.gif_auto_size;
 const modelCapabilities=boot?.capabilities.models[p.model];
 const maxReferences=referenceLimit({...p,target:target?.id});
 const referenceEnabled=supportsReferences(p.model)&&maxReferences>0;
 const canSkipReferences=isCloud||(!isLocal&&p.mode==='generate'&&!gifOutput);
 const sendsReferences=referenceEnabled&&(isCloud?useRefs(p):!canSkipReferences||p.send_generation_refs);
 const inputRefs=sendsReferences?refs:[];
 const sourceImage=!!target&&(p.mode!=='generate'||gifOutput);
 const change=(k,v)=>setP(old=>({...old,[k]:v}));
 const act=async fn=>{try{return await fn();}catch(e){setMessage(e.message);}};
 const refreshVram=()=>api('vram/status').then(setVram).catch(e=>setMessage(e.message));
 const vramAction=action=>act(async()=>{setVram(s=>s?{...s,busy:true}:s);try{setVram(await api('vram/'+action,{}));}finally{await refreshVram();}});
 const strataEnabled=vram?.config.enabled??boot?.settings.strata?.enabled??false;
 const vramBlocked=isLocal&&(!!vram?.busy||!!vram?.pending||(strataEnabled&&(!vram||!vram.ready_for_generation)));
 const gpuBusy=!!vram?.gpu_jobs_busy||jobs.some(j=>['qwen','comfyui'].includes(j.params.provider)&&['queued','sending'].includes(j.status))||gpuJobs.some(j=>['queued','loading','upscaling','adjusting','saving','cancel_requested'].includes(j.status));
 useEffect(()=>{if(!boot||!(isLocal||settingsOpen||vram?.managed))return;let alive=true;const refresh=()=>api('vram/status').then(s=>{if(alive)setVram(s);}).catch(()=>{});refresh();const timer=setInterval(refresh,2500);return()=>{alive=false;clearInterval(timer);};},[!!boot,isLocal,settingsOpen,!!vram?.managed]);

 const [pollJobs]=useState(()=>createJobPoller(api,setJobs));
 const [pollFailed,setPollFailed]=useState(false);
 const refresh=()=>Promise.all([pollJobs(null,true),api('local-edits').then(setLocalEdits)]);
 const snapshot=useMemo(()=>({instructionOrderVersion:1,qwenPromptVersion:2,qwenKeep,peResultId,peApplied,retrySource,instructionEditors,promptModes,upscaleSource,upscaleOptions,p,targetId:target?.id||null,refs,resultId:result?.id||null,prompt,promptValid,promptSourceKey,promptArchive,strokes,redo,zoom,pan,brush,tool,lockRatio,tracked,follow}),[qwenKeep,peResultId,peApplied,retrySource,instructionEditors,promptModes,upscaleSource,upscaleOptions,p,target,refs,result,prompt,promptValid,promptSourceKey,promptArchive,strokes,redo,zoom,pan,brush,tool,lockRatio,tracked,follow]);
 async function restoreDraft(saved,warnings=[]){
  if(!saved||typeof saved!=='object'){setMessage('下書きの形式を確認できません。原データを保護しました。');return;}
  const recovered=recoverDraft(saved,defaults);
  if(recovered.warnings.length){await archiveDraft(saved,'不正・旧形式の下書き原データ');warnings.push(...recovered.warnings);}
  saved=recovered.payload;
  setPromptModes(saved.promptModes);
  if(saved.instructionOrderVersion!==1||(saved.p?.model===QWEN_MODEL&&saved.qwenPromptVersion!==2)){saved={...saved,prompt:null,promptValid:false,peApplied:null,promptArchive:[...(saved.promptArchive||[]),...(saved.prompt?[saved.prompt]:[])]};}
  const assets=await resolveDraftAssets(saved,id=>api('assets/'+id));
  const {base,out}=assets;warnings.push(...assets.warnings);
  const next={...defaults};for(const key of Object.keys(defaults))if(saved.p&&key in saved.p)next[key]=saved.p[key];
  const references=Array.isArray(saved.refs)?saved.refs:[];
  if(!Array.isArray(saved.strokes)||!Array.isArray(saved.redo))warnings.push('古いマスク形式を原データに保護しました。');
  if(warnings.length)await archiveDraft(saved,'警告付き下書きの原データ');
  setUpscaleSource(saved.upscaleSource==='result'?'result':'target');setUpscaleOptions(restoreUpscaleOptions(saved.upscaleOptions));
  setRetrySource(typeof saved.retrySource==='string'?saved.retrySource:null);loadParameters(next,saved.instructionEditors);setTarget(base);setResult(out);setRefs(references);
  setStrokes(Array.isArray(saved.strokes)?saved.strokes:[]);setRedo(Array.isArray(saved.redo)?saved.redo:[]);
  setPrompt(typeof saved.prompt==='string'?saved.prompt:null);setPromptValid(saved.promptValid===true);setPromptArchive(Array.isArray(saved.promptArchive)?saved.promptArchive:[]);
  setPEApplied(saved.peApplied?.id?saved.peApplied:null);
  setQwenKeep(saved.qwenKeep===true);
  setPEResultId(saved.peResultId||saved.peApplied?.id||null);
  setPromptSourceKey(saved.promptSourceKey||null);
  setZoom(typeof saved.zoom==='number'?saved.zoom:0);setPan(Array.isArray(saved.pan)?saved.pan:[0,0]);setBrush(saved.brush||40);setTool(saved.tool||'pan');setLockRatio(!!saved.lockRatio);setTracked(Array.isArray(saved.tracked)?saved.tracked:[]);setFollow(saved.follow||null);
  if(warnings.length)setMessage(warnings.join(' / '));
 }
 const draft=useDraft(snapshot,restoreDraft);
 useEffect(()=>{if(!boot||!draft.ready)return;sessionRequests.current=sessionRequests.current.catch(()=>{}).then(()=>api('comfy/session',{selected:isLocal&&p.mode!=='upscale',keep:qwenKeep})).catch(e=>setMessage(e.message));},[!!boot,draft.ready,isLocal,p.mode,qwenKeep]);
 useEffect(()=>{Promise.all([bootstrap(),api('presets'),api('local-edits')]).then(([b,pr,l])=>{setBoot(b);setSettings(b.settings);setPresets(pr);setLocalEdits(l);}).catch(e=>setMessage(e.message));let mounted=true;const timer=setInterval(()=>{
  api('upscale/jobs').then(j=>{if(mounted)setGpuJobs(j);}).catch(()=>{});
  api('worker/health').then(h=>{if(mounted)setHealth(h);}).catch(()=>{if(mounted)setHealth({state:'unavailable',message:'サーバーの状態を確認できません。'});});
 },1500);return()=>{mounted=false;clearInterval(timer);};},[]);
 const followedJobId=pending?.state==='unconfirmed'?pending.payload.id:tracked.includes(follow)?follow:null;
 useEffect(()=>{
  let active=true;
  const check=()=>pollJobs(followedJobId).then(reads=>{
   if(active&&reads.length)setPollFailed(false);
  }).catch(()=>{if(active)setPollFailed(true);});
  check();
  const timer=setInterval(check,1500);
  return()=>{active=false;clearInterval(timer);};
 },[pollJobs,followedJobId]);
 useEffect(()=>{if(!draft.id)return;let alive=true;const manager=new Registration(draft.id,api);registration.current=manager;
  readRecord('registrations',draft.id).then(record=>{if(!alive)return;manager.record=record||null;setPending(record||null);if(record?.jobId)setTracked(ids=>[...new Set([...ids,record.jobId])]);const legacy=sessionStorage.getItem('pending-job');if(legacy){api('jobs/'+legacy).then(job=>{setTracked(ids=>[...new Set([...ids,job.id])]);sessionStorage.removeItem('pending-job');setMessage('旧版の未確認ジョブを照会しました。自動再送はしていません。');}).catch(()=>setMessage('旧版の登録状況を確認できません。ID '+legacy+' を保持しています。新規登録は別操作です。'));}setRegistrationReady(true);}).catch(e=>setMessage(e.message));
  return()=>{alive=false;};
 },[draft.id]);
 const registeredPendingJob=jobs.find(j=>j.id===pending?.payload?.id);
 useEffect(()=>{
  if(!registrationReady||pending?.state!=='unconfirmed'||!registeredPendingJob)return;
  let alive=true;const manager=registration.current;
  manager.confirmExisting(registeredPendingJob).then(job=>{if(alive&&job){setPending(manager.record);setTracked(ids=>[...new Set([...ids,job.id])]);setFollow(job.id);setPromptOpen(false);setMessage('同じIDのジョブを確認しました。生成は再送していません。');}}).catch(e=>{if(alive)setMessage(e.message);});
  return()=>{alive=false;};
 },[registrationReady,pending?.state,registeredPendingJob?.id,draft.id]);
 useEffect(()=>{if(draft.ready&&promptSourceKey!==sourceKey){setPEApplied(null);setPEResultId(null);}},[sourceKey,promptSourceKey,draft.ready]);
 useEffect(()=>{if(!follow)return;const job=[...jobs,...gpuJobs].find(j=>j.id===follow);const next=followedResult(job);if(next.image)setResult(next.image);if(next.done)setFollow(current=>current===follow?null:current);},[jobs,gpuJobs,follow]);
 function acknowledge(job){if(!job)return;setRetrySource(null);setTracked(ids=>[...new Set([...ids,job.id])]);setFollow(job.id);setPending(registration.current.record);setPromptOpen(false);setMessage('ジョブを受け付けました。別の実行は新しいIDで登録できます。');}
 async function reconcile(){await act(async()=>{setBusy(true);try{await bootstrap();const job=await registration.current.reconcile();if(job)acknowledge(job);else if(registration.current.record?.state==='not_found')setMessage('サーバーに未登録であることを確認し、生成ボタンを解除しました。元の送信条件は保管済みです。再送・再生成はしていません。');}finally{setPending(registration.current.record);setBusy(false);}});}
 async function loadSavedDraft(record){await act(async()=>{await draft.flush();const id=crypto.randomUUID();const payload=record.payload?.payload||record.payload;await writeRecord('drafts',{...record,payload,id,revision:1,updated:Date.now()});sessionStorage.setItem('atelier-draft-id',id);window.location.reload();});}
 async function adjustAsset(asset,input,options={width:p.width,height:p.height,method:adjust}){await act(async()=>{
  if(input&&strokes.length&&!window.confirm('寸法変更に伴い現在のマスクを消去します。変更前の画像・マスク・指示は下書きの履歴へ保持します。続けますか？'))return;
  await archiveDraft(snapshot,'寸法調整前の作業');
  const adjusted=await api('resize',{id:asset.id,...options,context:{...params(),mode:p.mode==='upscale'?'polish':p.mode}});
  if(input){setBase(adjusted);setP(old=>({...old,width:adjusted.width,height:adjusted.height}));setMessage('入力を別画像へ調整しました。出力寸法を '+adjusted.width+'×'+adjusted.height+' に設定し、マスクをリセットしました。');}
  else{setResult(adjusted);setFollow(null);setMessage('ローカル編集として履歴に保存しました（無料）。');}
  await refresh();
 });}
 const inputSizeWarning=target&&(target.width%16||target.height%16||Math.max(target.width,target.height)>3840||Math.max(target.width,target.height)/Math.min(target.width,target.height)>3||target.width*target.height<655360||target.width*target.height>8294400);
 async function refreshGPU(){setGpuJobs(await api('upscale/jobs'));}
 async function recoverJobs(){await act(async()=>{setRecovering(true);try{const results=await api('comfy/recover',{});setMessage(results.length?results.map(r=>r.id+': '+(r.recovered?'照合完了':r.message)).join(' / '):'未確認のジョブはありません。');await Promise.all([refresh(),refreshGPU()]);}finally{setRecovering(false);}});}
 async function restoreUpscale(job){await act(async()=>{const image=await api('assets/'+job.params.source_id);setFollow(null);setBase(image);setResult(job.output||null);loadParameters({...defaults,...job.params.context,mode:'upscale'});setRefs(job.params.context?.refs||[]);setUpscaleOptions(restoreUpscaleOptions(job.params.options));setUpscaleSource('target');setTool('pan');window.scrollTo({top:0,behavior:'instant'});});}

 async function clearBase(){await act(async()=>{await archiveDraft(snapshot,'元画像クリア前の作業');setBase(null);setP(old=>({...old,cloudGuide:'',cloudMaskGuide:false,cloudMatteFor:''}));setTool('pan');setPromptValid(false);setPEApplied(null);setMessage('元画像とマスクを解除しました。参照資料・指示・結果・履歴は保持しています。');});}
 function setBase(a,maskStrokes=[]){setTarget(a);setStrokes(maskStrokes);setRedo([]);setZoom(0);setPan([0,0]);}
 async function branchFrom(job,asset,branch=false){
  if(!asset||asset.format==='gif')return;
  await act(async()=>{
   const selected=await api('assets/'+asset.id);
   const materials=job.params.workspace_refs||job.params.refs||[];
   await archiveDraft(snapshot,branch?'別案の作成前':'継続編集の開始前');
   setFollow(null);setRetrySource(null);setPEApplied(null);setPEResultId(null);
   loadParameters({...defaults,...startCloudEdit(job.params,selected,branch)});
   setRefs(materials.map(({id,role,person})=>({id,role,person:person||''})));
   setBase(selected);setTool('pan');setResult(null);setViewerAsset(null);
   setPrompt(null);setPromptValid(false);setPromptSourceKey(null);setPromptOpen(false);setReviewError('');
   setMessage((branch?'選択画像から別案を作成します（通常編集）。':'選択画像から厳密な継続編集を開始します。')+'維持指示と実寸法を引き継ぎ、資料の送信をOFFにしました。新しい変更指示を入力してください。');
   window.scrollTo({top:0,behavior:'instant'});
  });
 }
 function switchMode(mode){
  const reset=isCloud&&continuing(p)&&mode==='generate';
  if(reset&&!window.confirm('新規生成には元画像を送信できません。継続編集を解除して通常生成に切り替えますか？'))return;
  setP(old=>normalizeImageFormat(selectMode({...old,...(reset?{cloudEdit:'normal',cloudMatteFor:''}:{}),...(isCloud&&mode!=='inpaint'?{cloudGuide:'',cloudMaskGuide:false}:{})},mode)));
  setTool('pan');
 }
 function editResult(){
  const {mode,strokes}=nextResultEdit(resultJob,result);
  setFollow(null);setBase(result,strokes);setTool('pan');
  setP(old=>normalizeImageFormat({...old,mode,cloudGuide:'',cloudMaskGuide:false,cloudMatteFor:'',format:result.format==='gif'?'png':old.format,width:result.width,height:result.height}));
  setMessage(result.format==='gif'?'GIFの先頭フレームを編集対象にしました。':'結果を次の編集対象にしました。資料と指示を引き継ぎます。');
 }
 function editHistory(job,asset){
  setRetrySource(null);
  const next={...defaults};
  const previous=restoreCloud(job.params);
  for(const key of Object.keys(defaults))if(key in previous)next[key]=previous[key];
  const {mode,strokes}=nextResultEdit(job,asset);
  loadParameters({...next,mode,cloudGuide:'',cloudMaskGuide:false,cloudMatteFor:'',format:asset.format==='gif'?'png':next.format,width:asset.width,height:asset.height,n:1,composite:mode==='inpaint'&&next.composite});
  setRefs((job.params.workspace_refs||job.params.refs||[]).map(ref=>({...ref})));
  setFollow(null);setPromptValid(false);setPromptOpen(false);setViewerAsset(null);
  setBase(asset,strokes);setResult(null);setTool('pan');
  setMessage(asset.format==='gif'?'GIFの先頭フレームを編集対象にしました。':'履歴の画像を次の編集対象にしました。参照資料と変更・維持指示を引き継ぎました。変更内容を調整してから指示文を確認してください。');
  window.scrollTo({top:0,behavior:'instant'});
 }
 async function files(fs,isRef=false){await act(async()=>{if(!fs.length)return;if(isRef&&refs.length+fs.length>maxReferences){setMessage('このモードの参照資料は'+maxReferences+'枚までです。既存の資料を減らしてから追加してください。');return;}const assets=[];for(const f of (isRef?fs:fs.slice(0,1)))assets.push(await upload(f,isCloud));if(isRef)setRefs(old=>[...old,...assets.map(a=>({id:a.id,role:'face',person:''}))]);else{const image=assets[0];setRetrySource(null);setBase(image);setP(old=>({...old,width:image.width,height:image.height,cloudGuide:'',cloudMaskGuide:false,cloudMatteFor:''}));}});}
 const params=()=>isCloud?cloudPayload(p,target,refs,strokes):({...p,...(p.model==='SDXL'?{sketch:drawingSketch}:{}),...(spec?.prompt_enhancement&&promptCurrent&&peApplied&&prompt===peApplied.result?.rewritten_prompt?{pe_job_id:peApplied.id}:{}),provider:isLocal?'comfyui':p.provider,target:target?.id||null,refs:inputRefs,strokes});
 async function preview(){setReviewError('');await act(async()=>{if(!promptCurrent){const expected=sourceKey;const r=await api('prompt',params());if(latestSourceKey.current!==expected){setMessage('入力が変更されたため古い送信指示文を破棄しました。もう一度確認してください。');return;}if(prompt)setPromptArchive(old=>[...old,prompt]);setPrompt(r.prompt);setPromptSourceKey(expected);setPromptValid(true);}setPromptOpen(true);});}
 async function execute(confirmation){
  if(p.model==='SDXL'&&!localReady){setMessage('SDXLのモデル設定を保存してから実行してください。');return;}
  if(p.mode==='upscale')return;
  if(vramBlocked){setMessage(vram?.message||'VRAM操作の状態を確認してください。');return;}
  if(qwenProblem(p,target)){setMessage(qwenProblem(p,target));return;}
  if(gate.current||!registrationReady)return;
  if(['unconfirmed','unsaved'].includes(pending?.state)){setMessage('未確認の登録を先に確認してください。確定済みのIDと入力を保持しています。');return;}
  if(!promptCurrent||(isCloud&&typeof confirmation!=='string')){await preview();return;}
  if(!isLocal&&['openai','qwen_cloud'].includes(p.provider)&&retrySource&&!window.confirm('結果不明の履歴から新しいジョブを実行します。前回分と今回分の両方が課金される可能性があります。実行しますか？'))return;
  gate.current=true;setBusy(true);
  try{await draft.flush();acknowledge(await registration.current.begin({...params(),prompt,...(isCloud?{confirmation}:{})}));}
  catch(error){if(isCloud){setReviewError(error.message);if(error.status===409)setPromptOpen(false);}setMessage(error.message+(['unconfirmed','unsaved'].includes(registration.current?.record?.state)?' / 登録状況を確認してください。':''));}
  finally{setPending(registration.current?.record);gate.current=false;setBusy(false);}
 }
 async function restore(j){await act(async()=>{const base=j.params.target?await api('assets/'+j.params.target):null;if(j.params.model==='SDXL'&&j.comfy_models){await api('comfy/config',{model:'SDXL',...j.comfy_models});setLocalConfigRevision(n=>n+1);}setFollow(null);setRetrySource(j.status==='unknown'?j.id:null);setPrompt(j.params.prompt);setPromptValid(true);setPEApplied(j.prompt_enhancement||null);setPEResultId(j.prompt_enhancement?.id||null);const normalized=loadParameters({...defaults,...j.params});const restoredRefs=j.params.workspace_refs||j.params.refs||[];setPromptSourceKey(promptInputKey(normalized,restoredRefs,base?.id||null,j.params.strokes||[]));setRefs(restoredRefs);setBase(base);setStrokes(j.params.strokes||[]);setResult(j.outputs.at(-1)||null);setMessage('条件を復元しました。再実行する場合は送信指示文を確認してください。同一画像の再現は保証されません。');});}
 async function crop(rect){await act(async()=>{const a=await api('crop',{id:target.id,...rect});setRefs(r=>[...r,{id:a.id,role:'face',person:''}]);setTool('pan');setMessage('選択範囲を顔資料として追加しました。');});}
 function dimension(key,value){const next=Number(value);setP(old=>({...old,[key]:next,...(lockRatio?{[key==='width'?'height':'width']:Math.round(next*(key==='width'?old.height/old.width:old.width/old.height)/(isLocal?32:16))*(isLocal?32:16)}:{})}));}
 const predictedCost=forecastCost(jobs,p);
 const execution=<>
  <div className="run-actions"><div className="run-meta">
   {isLocal?<span>{p.model} · ローカルGPU・API料金なし</span>:<details className="usage-details"><summary>料金・利用状況{p.provider==='mock'?' · モック（外部APIなし）':isCloud?' · 送信前に見積もり':predictedCost?' · 今回の予想 $'+predictedCost.amount.toFixed(4):' · 今回の予想は不明'}</summary>{isCloud?<CloudTotals usage={usage}/>:<UsagePanel usage={usage} error={usageError} jobs={jobs} p={p}/>}</details>}
   {p.mode!=='upscale'&&promptArchive.length?<details><summary>以前の送信指示文（回収用）</summary>{promptArchive.map((text,i)=><pre key={i}>{text}</pre>)}</details>:null}
  </div><div className="run-buttons"><button hidden={p.mode==='upscale'} onClick={preview}>指示文を確認・編集</button>{p.mode==='upscale'?<button className="primary" type="submit" form="upscale-execution" disabled={!upscaleReady||!!vram?.busy||!!vram?.pending}>アップスケール実行</button>:<button className="primary" disabled={busy||!registrationReady||vramBlocked||(p.model==='SDXL'&&!localReady)||!!qwenProblem(p,target)||inputRefs.length>maxReferences||['unconfirmed','unsaved'].includes(pending?.state)} onClick={()=>execute()}>{busy?'登録中…':isLocal?p.model+'で実行（ローカル）':isCloud?'送信内容と料金を確認':p.provider==='mock'?'モックで実行':'実APIで生成（有料）'}</button>}</div></div>
  {usage?.cloud?.total?.notice&&!isLocal?<p className="warning">クラウド合計が通知額に達しています。</p>:null}
  {isCloud&&usage?.cloud?.qwen?.notice?<p className="warning">Qwenの利用額が通知額に達しています。</p>:null}
  {vramBlocked?<p className="warning" role="status">生成停止: {vram?.message||'VRAM操作の状態を確認中です。'}</p>:isLocal&&strataEnabled&&vram&&!vram.lease?<small>VRAM未確保でも生成できます。速度を改善したい場合は、VRAM管理で任意に確保してください。</small>:null}
  {p.model==='SDXL'&&!localReady?<small role="status">SDXLのモデル設定を確認してください。「モデル・生成設定」からチェックポイントを保存できます。</small>:null}
 </>;
 if(!boot||!draft.ready)return <main className="loading">{!draft.ready?draft.status:(message||'Image Atelier を起動しています…')}<p>{health?.message}</p><button onClick={()=>window.location.reload()}>{!draft.ready?'下書き復元を再試行':'再読み込み'}</button></main>;
 return <><header><h1>Image Atelier</h1><div><span className="connection">{p.mode==='upscale'?'ローカルGPU':isLocal?p.model+' ローカルGPU':p.provider==='mock'?'モック接続':isCloud?'Qwen Cloud・有料':boot.key_set?'APIキー設定済み・アクセス未検証':'APIキー未設定'}</span><button disabled={recovering} onClick={recoverJobs}>{recovering?'中断ジョブを照合中…':'中断ジョブを照合・残処理を取消'}</button><button onClick={()=>act(async()=>{const r=await api('output-folder/open',{mode:p.mode});setMessage('画像フォルダーを開きました: '+r.path);})}>画像フォルダーを開く</button><button onClick={()=>{setSettingsError('');setSettingsOpen(!settingsOpen);}}>設定</button></div></header>
 {message?<div className="notice" role="status">{message}<button onClick={()=>setMessage('')}>閉じる</button></div>:null}
 {pollFailed?<div className="notice" role="status">ジョブの状態を再確認中です。生成の再送はしません。</div>:null}
 <div className="workspace-status">{boot.test_mode?<><button onClick={()=>act(()=>api('__test/mock-gate',{open:true}))}>テスト:処理を進める</button><button onClick={()=>act(()=>api('__test/mock-gate',{open:false}))}>テスト:処理を止める</button></>:null}<span>下書き: {draft.status} · {draft.id?.slice(0,8)}</span>{draft.notice?<span>{draft.notice}</span>:null}<button onClick={()=>act(()=>draft.flush())}>下書きを保存</button><details><summary>他の下書き・調整前の状態</summary><button onClick={()=>act(async()=>setDraftOptions([...(await listRecords()),...(await listRecords('archives'))]))}>一覧を表示</button>{draftOptions.map(d=><button key={d.id} onClick={()=>loadSavedDraft(d)}>{d.label||'下書き'} · {new Date(d.updated).toLocaleString('ja-JP')} · {d.id.slice(0,6)}</button>)}</details><span>ワーカー: {({running:'稼働中',fault:'障害で一時停止',stopped:'停止中',unavailable:'確認不能'})[health?.state]||'確認中'} {health?.current_job?'実行中 '+health.current_job.slice(0,8):''}</span>{health?.state==='fault'?<><span>{health.message}</span><button onClick={()=>act(async()=>setHealth(await api('worker/resume',{})))}>ワーカーを再開（API再送なし）</button></>:null}</div>
 {['unconfirmed','unsaved'].includes(pending?.state)?<div className="notice"><span>{pending.state==='unsaved'?'保存失敗・未送信の登録':'送信結果が未確認の登録'}: {pending.payload.id}。送信時の入力を固定して保持しています。</span><button disabled={busy} onClick={reconcile}>登録状況を確認（再送なし）</button></div>:null}
 <div className="app-layout prompt-workspace"><aside>
 <DropZone cloud={isCloud} title="編集対象" asset={target} onFiles={fs=>files(fs)}/>
 {isCloud&&target?.lineage?<small>編集元 {stageLabel(target)}</small>:null}
 <button disabled={!target} onClick={clearBase}>元画像をクリア</button>{target?<div className="inline"><button onClick={()=>{setTool('crop');setMessage('元画像上をドラッグして顔資料の範囲を選択してください。');}}>顔を切り出す</button><button onClick={()=>{change('width',target.width);change('height',target.height);}}>元画像の寸法</button></div>:null}
 {target&&!isCloud&&(target.width%(isLocal?32:16)!==0||target.height%(isLocal?32:16)!==0)?<div className="input-alignment"><button onClick={()=>adjustAsset(target,true,{width:Math.ceil(target.width/(isLocal?32:16))*(isLocal?32:16),height:Math.ceil(target.height/(isLocal?32:16))*(isLocal?32:16),method:'pad'})}>{isLocal?32:16}の倍数に調整</button><small>{target.width}×{target.height} → {Math.ceil(target.width/(isLocal?32:16))*(isLocal?32:16)}×{Math.ceil(target.height/(isLocal?32:16))*(isLocal?32:16)}（透明余白を追加）</small></div>:null}
 {target&&p.mode!=='upscale'?<details><summary>編集対象の寸法を調整</summary><p>現在 {target.width}×{target.height} → 上部の指定 {p.width}×{p.height}</p>{inputSizeWarning&&!isLocal&&!isCloud?<p className="warning">入力寸法はAPI条件外です。16pxの倍数などの条件に合わせ、方法を選んで調整してください。候補: {Math.ceil(target.width/(isLocal?32:16))*(isLocal?32:16)}×{Math.ceil(target.height/(isLocal?32:16))*(isLocal?32:16)}（余白）または1920×1088。自動変形はしません。</p>:null}<select aria-label="入力の寸法調整方法" value={adjust} onChange={e=>setAdjust(e.target.value)}><option value="crop">中央を切り抜き</option><option value="pad">透明余白を追加</option><option value="resize">リサイズ（変形を含む）</option></select><button onClick={()=>adjustAsset(target,true)}>入力を別画像として調整</button></details>:null}
 <div hidden={p.mode==='upscale'}>{referenceEnabled?<><DropZone cloud={isCloud} title="参照資料" multiple onFiles={fs=>files(fs,true)}/><References refs={refs} setRefs={setRefs}/>{canSkipReferences?<label><input type="checkbox" checked={useRefs(p)} onChange={e=>setP({...p,[p.mode==='generate'?'send_generation_refs':'cloudRefs']:e.target.checked,cloudMatteFor:''})}/>{p.mode==='generate'?'新規生成で参照資料を送信する':'参照資料を送信する'}</label>:null}{isLocal&&p.mode==='generate'&&refs.length>0?<small>参照資料の特徴を使って新しく描きます。作りたい場面・構図・ポーズを指示してください。</small>:null}<button disabled={!refs.length} onClick={()=>{setRefs([]);setPromptValid(false);setPEApplied(null);setMessage('参照資料をすべて解除しました。元画像と履歴は保持しています。');}}>参照資料をクリア</button>{!refs.length?<small>参照画像なし</small>:null}{p.mode==='generate'?<small>{gifOutput?'GIFでは編集対象の元画像と参照資料を送信します。':canSkipReferences&&!sendsReferences?'今回の生成はテキストのみです。':'新規生成では、編集対象の元画像・前回の結果は入力しません。'}</small>:null}<small>参照資料 {refs.length} / {maxReferences}枚{spec?.family==='qwen'?'（元画像・マスクを含め全10枚）':''}</small>{inputRefs.length>maxReferences?<p className="warning">参照資料が上限を超えています。資料を減らしてください。</p>:null}
 </>:<small>このモデル・モードでは追加の参照資料を使いません。元画像はブラッシュアップ／部分修正で使用します。</small>}
 <details hidden={isLocal}><summary>キャラクター資料と維持指示の保存</summary><input aria-label="プリセット名" placeholder="キャラクター名など" value={presetName} onChange={e=>setPresetName(e.target.value)}/><button onClick={()=>act(async()=>setPresets(await api('presets',{name:presetName,keep:p.keep,refs}))) }>資料と維持指示を保存</button>{presets.map(pr=><button key={pr.name} onClick={()=>{updateInstructions('keep',parseInstructions('keep',pr.keep||''));setRefs(pr.refs);}}>{pr.name}</button>)}</details>
 </div>{p.mode==='upscale'?execution:null}
 <small hidden={p.mode==='upscale'}>{isLocal?'参照画像は画像として送信します。役割・対象人物の説明はプロンプトに自動追加しません。':'資料の役割は指示文による指定です。顔の同一性や塗りの一致を保証するものではありません。'}</small>
 </aside><main>
 <div className="toolbar"><select aria-label="モード" value={p.mode} onChange={e=>switchMode(e.target.value)}><option value="polish">ブラッシュアップ</option><option value="generate">新規生成</option><option value="inpaint">部分修正</option><option value="upscale">アップスケール</option></select>{p.mode==='upscale'?<select aria-label="アップスケーラー" defaultValue="swinir"><option value="swinir">SwinIR</option></select>:<><select aria-label="モデル" value={p.model} onChange={e=>chooseModel(e.target.value)}>
 <optgroup label="OpenAI API">{Object.keys(boot.capabilities.models).map(m=><option key={m}>{m}</option>)}</optgroup>
 <optgroup label="Qwen Cloud API"><option value={CLOUD}>Qwen-Image-3.5</option></optgroup>
 <optgroup label="ローカル">{Object.keys(localModels).map(m=><option key={m} value={m}>{m}（ローカル）</option>)}</optgroup>
 </select>{!isCloud?<><select hidden={isLocal} aria-label="品質" value={p.quality} onChange={e=>change('quality',e.target.value)}>{(modelCapabilities?.qualities||[]).map(q=><option key={q}>{q}</option>)}</select><div className="dimensions"><input aria-label="幅" disabled={autoGifSize} type="number" step={isLocal?32:16} value={p.width} onChange={e=>dimension('width',e.target.value)}/><span>×</span><input aria-label="高さ" disabled={autoGifSize} type="number" step={isLocal?32:16} value={p.height} onChange={e=>dimension('height',e.target.value)}/></div><select disabled={isLocal} aria-label="出力形式" value={p.format} onChange={e=>change('format',e.target.value)}>{[...boot.capabilities.formats,...(canGenerateGif(p)?modelCapabilities.generation_formats:[])].map(f=><option key={f} value={f}>{f.toUpperCase()}</option>)}</select><select disabled={isLocal} aria-label="生成枚数" value={p.n} onChange={e=>change('n',Number(e.target.value))}>{[1,2,3,4].map(n=><option key={n} value={n}>{n}枚</option>)}</select></>:null}</>}</div>
 {isCloud&&p.mode!=='upscale'?<CloudControls target={target} refs={refs} p={p} setP={setP} change={change} status={cloudStatus} problem={cloudIssue}/>:null}
 {isLocal&&p.mode!=='upscale'?<div className="inline seed-controls">
  <label>Seed<input type="number" min="-1" max="4294967295" step="1" value={p.qwen_seed} onChange={e=>change('qwen_seed',Number(e.target.value))}/></label>
  <button type="button" onClick={()=>change('qwen_seed',-1)}>ランダム（-1）</button>
  <button type="button" disabled={!canUseResultSeed} onClick={()=>change('qwen_seed',resultSeed)}>結果のSeedを使う{canUseResultSeed?`（${resultSeed}）`:''}</button>
 </div>:null}
 <div className="subtoolbar" hidden={isCloud||p.mode==='upscale'||autoGifSize}><button onClick={()=>setP({...p,width:p.height,height:p.width})}>縦横交換</button><label><input type="checkbox" checked={lockRatio} onChange={e=>setLockRatio(e.target.checked)}/>比率保持（{isLocal?32:16}px単位）</label><select aria-label="寸法プリセット" value={['960x544','1920x1088','2048x1152','1024x1024'].includes(`${p.width}x${p.height}`)?`${p.width}x${p.height}`:''} onChange={e=>{if(e.target.value){const [width,height]=e.target.value.split('x').map(Number);setP({...p,width,height});}}}><option value="">寸法プリセット</option><option value="960x544">960×544［hires用］</option><option value="1920x1088">1920×1088（SD）</option><option value="2048x1152">2048×1152（16:9）</option><option value="1024x1024">1024×1024</option></select>{isLocal&&(spec.family==='sdxl'||(spec.family!=='qwen'&&p.mode!=='generate'))?<label className="denoise-control" title={spec.family==='sdxl'?'編集とHiresの再生成に使用します。新規生成の1段目は1.0です。':'小さいほど元画像を残します。部分修正は塗った領域にノイズマスクを適用します。'}>デノイズ強度<input aria-label="デノイズ強度" type="number" min={spec.family==='sdxl'?0:0.01} max="1" step="0.05" value={p.denoise} onChange={e=>change('denoise',Number(e.target.value))}/></label>:null}{result?.format==='gif'?null:<span>比較はズーム・移動が連動</span>}</div>
 <InpaintArea p={p} change={change}/>
 {p.mode!=='upscale'&&modelCapabilities?.complexities?<div className="toolbar">
 <label>構成の複雑さ <select value={p.complexity} onChange={e=>change('complexity',e.target.value)}>
  {modelCapabilities.complexities.map(level=><option key={level}>{level}</option>)}
 </select></label>
 {gifOutput?<><label><input type="checkbox" checked={p.gif_auto_size} onChange={e=>change('gif_auto_size',e.target.checked)}/>フレーム寸法を自動で決める</label>
 {Object.entries(gifLimits).map(([key,limits])=><label key={key}>{key==='frame_count'?'フレーム数':'1フレームの表示間隔（ms）'} <input type="number" min={limits.min} max={limits.max} step={key==='frame_count'?1:10} value={p[key]} onChange={e=>change(key,Number(e.target.value))}/></label>)}
 <small>動きとループの仕方を指示文に書いてください。送信画像 {Number(sourceImage)+refs.length}枚（元画像 {Number(sourceImage)}枚・参照資料 {refs.length}枚）。</small></>:null}
 </div>:null}
 {p.mode!=='upscale'?<PromptPanel mode={inputMode} onMode={mode=>setPromptModes(old=>({...old,[p.model]:mode}))} local={isLocal} p={p} editors={instructionEditors} onInstructions={updateInstructions} onNegative={text=>change('qwen_negative',text)} referenceEnabled={sendsReferences&&p.reference_sheets} onReferenceChange={sendsReferences?enabled=>change('reference_sheets',enabled):undefined} onInitialPrompt={p.model==='SDXL'?()=>{updateInstructions('change',parseInstructions('change',sdxlInitialPrompt));change('qwen_negative',sdxlInitialNegative);setPromptValid(false);setPEApplied(null);setPEResultId(null);setMessage('SDXLの初期プロンプトを入力しました。');}:null} actions={execution}/>:null}
 {isLocal&&p.mode!=='upscale'?<details className="generation-settings"><summary>モデル・生成設定 · {p.model} · {p.qwen_steps} Step · CFG {p.qwen_cfg}{p.model==='SDXL'?' · '+p.sampler+' / '+p.scheduler:''}</summary><LocalControls key={p.model+':'+localConfigRevision} keep={qwenKeep} onKeep={setQwenKeep} onReady={setLocalReady} strataManaged={!!vram?.managed} p={p} change={change} target={target}/></details>:null}
 {isLocal&&!settingsOpen?<details className="generation-settings vram-settings"><summary>VRAM管理（確保は任意） · {vram?.busy?'操作中':vram?.pending?'操作結果の確認が必要':vram?.lease?'確保済み':'未確保でも生成可能'}</summary><VramControls state={vram} jobBusy={gpuBusy} onAction={vramAction} onRefresh={refreshVram}/></details>:null}
 {!isLocal&&!isCloud&&p.mode!=='upscale'&&!autoGifSize&&p.width*p.height>2560*1440?<p className="warning">2560×1440を超える解像度は実験的です。</p>:null}
 <DrawingControls setP={setP} guideCost={cloudStatus?.guide_cost} supported={!!boot?.sketch_available} p={p} change={change} target={target} strokes={strokes} setStrokes={setStrokes} redo={redo} setRedo={setRedo} tool={tool} setTool={setTool} brush={brush} setBrush={setBrush}/>
 <div hidden={p.mode!=='upscale'}><UpscaleControls asset={upscaleSource==='target'?target:result} onAvailability={setUpscaleReady} source={upscaleSource} setSource={setUpscaleSource} context={{...params(),mode:'polish'}} options={upscaleOptions} setOptions={setUpscaleOptions} draftId={draft.id} flushDraft={draft.flush} jobs={gpuJobs} onRefresh={refreshGPU} onRegistered={job=>{if(job?.params?.kind!=='diagnostic')setFollow(job.id);}}/></div>
 <div className="compare"><Canvas label="元画像" asset={target} guide={isCloud&&maskGuide(p)} strokes={p.mode==='inpaint'||drawingSketch?strokes:[]} setStrokes={updater=>{setStrokes(updater);setRedo([]);}} tool={p.mode==='inpaint'||drawingSketch||tool==='crop'?tool:'pan'} brush={brush} sketch={drawingSketch} color={p.sketch_color} opacity={p.sketch_opacity} zoom={zoom} setZoom={setZoom} pan={pan} setPan={setPan} onCrop={crop}/>{result?.format==='gif'
  ?<GifPreview key={result.id} asset={result} onOpen={()=>{setFollow(null);setViewerAsset(result);}}/>
  :<Canvas label="結果" asset={result} onOpen={()=>{setFollow(null);setViewerAsset(result);}} zoom={zoom} setZoom={setZoom} pan={pan} setPan={setPan}/>}</div>
 {result?<div className="result-actions"><button onClick={()=>setViewerAsset(result)}>大きく表示</button><strong>{result.lineage?stageLabel(result):result.kind==='composite'?'局所合成':result.name}</strong>
 {result.pixels?<small>{pixelLabel(result.pixels)}</small>:null}
 {resultJob?.params.model===CLOUD&&result.format!=='gif'?<>
  <button onClick={()=>branchFrom(resultJob,result,false)}>この画像から継続編集</button>
  <button onClick={()=>branchFrom(resultJob,result,true)}>別案を作成</button>
  {result.lineage?.parent_id?<button onClick={()=>setViewerAsset(result)}>編集系列・比較</button>:null}
 </>:null}<button onClick={editResult}>{result.format==='gif'?'先頭フレームを編集対象にする':'次の編集対象にする'}</button><button onClick={()=>act(async()=>{const r=await api('export',{id:result.id});setMessage('保存しました: '+r.path);})}>設定フォルダーに{outputLabel(result)}保存</button><a href={'/api/assets/'+result.id+'/download'} download>{outputLabel(result)}ダウンロード</a><details hidden={p.mode==='upscale'||result.format==='gif'}><summary>寸法を明示的に調整</summary><p>上部の幅・高さに合わせて別画像を作成します。</p><select aria-label="寸法調整方法" value={adjust} onChange={e=>setAdjust(e.target.value)}><option value="crop">中央を切り抜き</option><option value="pad">透明余白を追加</option><option value="resize">リサイズ（変形を含む）</option></select><button onClick={()=>adjustAsset(result,false)}>別画像として作成</button></details></div>:null}
 <HistoryTabs onBranch={branchFrom} onResume={id=>act(async()=>{await api('jobs/'+id+'/cloud-resume',{});await refresh();})} mode={p.mode} localEdits={localEdits} onLocalEdit={entry=>editHistory({params:entry.context||defaults},entry.result)} onGPULoad={restoreUpscale} jobs={jobs} gpuJobs={gpuJobs} onGPURefresh={refreshGPU} onLoad={restore} onEdit={editHistory} onResult={asset=>{setFollow(null);setResult(asset);setViewerAsset(asset);}} onReprocess={id=>act(async()=>{await api('jobs/'+id+'/reprocess',{});await refresh();setMessage('保存済み結果を再処理しました。再生成はしていません。');})} onCancel={id=>act(async()=>{await api('jobs/'+id+'/cancel',{});await refresh();})}/>

 </main></div>
 {viewerAsset?<ImageViewer key={viewerAsset.id} asset={viewerAsset} jobs={jobs} onBranch={branchFrom} onClose={()=>setViewerAsset(null)}/>:null}
 {promptOpen?<div className="modal-backdrop"><section role="dialog" aria-modal="true" aria-label="送信指示文" className="modal"><h2>送信指示文</h2><p>{isLocal?'ここに表示した文章だけを指示プロンプトとして送信します。':'画像の順序と役割を確認してください。ここで編集した文章をそのまま送信します。'}</p><p>送信画像 {Number(sourceImage)+inputRefs.length+Number(isCloud&&hasGuide(p))}枚（元画像 {Number(sourceImage)}枚・参照資料 {inputRefs.length}枚{isCloud&&hasGuide(p)?'・ガイド1枚':''}）</p><TagTextarea enabled={isLocal} aria-label="送信指示文" value={prompt||''} onChange={text=>{setPrompt(text);setPEApplied(null);setPEResultId(null);setPromptSourceKey(sourceKey);setPromptValid(true);}}/>{isLocal?<><p>CFG: {p.qwen_cfg??1} · ネガティブプロンプト{(p.qwen_cfg??1)===1?'（CFG 1では無効）':''}</p><pre>{p.qwen_negative||'未指定'}</pre></>:null}{spec?.prompt_enhancement?<PromptEnhancer resultId={peResultId} onResult={setPEResultId} appliedId={promptCurrent?peApplied?.id:null} context={params()} onRestore={text=>{setPromptArchive(old=>[...old,prompt]);setPrompt(text);setPromptSourceKey(sourceKey);setPEApplied(null);setPEResultId(null);setPromptValid(true);}} prompt={prompt} draftId={draft.id} flushDraft={draft.flush} onApply={job=>{setPEApplied({id:job.id,source_prompt:job.params.prompt,result:job.result});setPromptArchive(old=>[...old,prompt]);setPrompt(job.result.rewritten_prompt);setPromptSourceKey(sourceKey);setPromptValid(true);}}/>:null}{isCloud?<CloudReview payload={{...params(),prompt}} error={reviewError} problem={cloudIssue} onBack={()=>setPromptOpen(false)} onRun={execute} busy={busy||!registrationReady||['unconfirmed','unsaved'].includes(pending?.state)}/>:<><p>今回の予想: {isLocal?'API料金なし（ローカル処理）':p.provider==='mock'?'対象外（外部APIは呼びません）':predictedCost?'約 $'+predictedCost.amount.toFixed(4)+'（同条件の履歴に基づく目安）':'不明（比較できる履歴なし）'} · {gifOutput?outputDimensions(p):localOutputSize(p,target).join('×')} · {p.format.toUpperCase()} · {p.n}枚{gifOutput?` · ${p.frame_count}フレーム × ${p.frame_duration_ms} ms`:''}</p><div className="inline"><button onClick={()=>setPromptOpen(false)}>戻る</button><button className="primary" disabled={busy||!registrationReady||vramBlocked||(p.model==='SDXL'&&!localReady)||!!qwenProblem(p,target)||inputRefs.length>maxReferences||['unconfirmed','unsaved'].includes(pending?.state)} onClick={execute}>この指示文で実行</button></div></>}</section></div>:null}
 {settingsOpen?<div className="modal-backdrop"><section role="dialog" aria-modal="true" aria-label="設定" className="modal"><h2>設定</h2><CloudSettings/><CloudBilling settings={settings} onChange={setSettings} usage={usage} onRefresh={async()=>{await refreshUsage();await refresh();}}/><h3>OpenAI API</h3><button onClick={()=>act(async()=>{const r=await api('connection-check',{});window.alert(r.message+'\n'+Object.entries(r.models).map(([model,available])=>model+': '+(available?'一覧にあり':'一覧にありません')).join('\n'));})}>OpenAIの接続を確認（生成なし）</button><label className="field">OpenAI接続方式<select aria-label="接続方式" disabled={isCloud} value={isCloud?'mock':p.provider} onChange={e=>change('provider',e.target.value)}><option value="mock">モック（外部通信なし）</option><option value="openai">OpenAI API（有料）</option></select></label><p>APIキー: {boot.key_set?'ローカル設定済み。モデルアクセスは未検証。':'未設定。アプリ直下の config.local.json の openai_api_key に保存し、画面を再読み込みしてください。環境変数 OPENAI_API_KEY も使えます。'}</p><OutputFolders value={settings} onChange={setSettings}/><StrataSettings value={settings.strata} onChange={strata=>setSettings({...settings,strata})} state={vram}/><VramControls state={vram} jobBusy={gpuBusy} onAction={vramAction} onRefresh={refreshVram}/><label className="field">OpenAIの料金制限<select value={settings.limit_mode||'notify'} onChange={e=>setSettings({...settings,limit_mode:e.target.value})}><option value="off">制限なし（記録のみ）</option><option value="notify">通知のみ（標準）</option><option value="stop">上限で停止</option></select></label>{settings.limit_mode!=='off'?<><label className="field">集計期間<select value={settings.budget_period||'day'} onChange={e=>setSettings({...settings,budget_period:e.target.value})}><option value="day">今日（日本時間）</option><option value="month">今月（日本時間）</option><option value="all">累計</option></select></label><label className="field">{settings.limit_mode==='stop'?'停止上限':'通知額'}（USD）<input type="number" min="0" step="0.1" value={settings.budget} onChange={e=>setSettings({...settings,budget:e.target.value})}/></label><small>通知額0は通知なしです。OpenAIのクレジット残高とは連動しません。</small></>:null}{settings.limit_mode==='stop'||settings.cloud_limits?.total?.mode==='stop'?<details><summary>停止判定の詳細設定</summary><label className="field">1枚の仮計上額（USD）<input type="number" min="0.01" step="0.01" value={settings.reservation} onChange={e=>setSettings({...settings,reservation:e.target.value})}/></label><p>待機・処理中・料金不明のジョブに仮計上します。過去期間の未精算分も判定に含みます。予想料金ではなく、実料金が上回る場合があります。</p></details>:null}<label><input type="checkbox" checked={settings.live} onChange={e=>setSettings({...settings,live:e.target.checked})}/>OpenAI実APIの送信を有効にする</label>{isLocal?<p>{p.model} · ローカルGPU・API料金なし</p>:<UsagePanel usage={usage} error={usageError} jobs={jobs} p={p}/>}<p>価格表確認日: {boot.capabilities.checked}。料金を算出できない処理は「料金不明」として残します。</p><div className="inline"><button onClick={()=>setSettingsOpen(false)}>閉じる</button><button className="primary" onClick={async()=>{
 if(Object.values(settings.cloud_limits||{}).some(rule=>rule.mode!=='off'&&!(Number(rule.amount)>0))){
  setSettingsError('通知・停止の金額は0より大きい値を指定してください。');return;
 }
 try{const s=await api('settings',settings);setSettings(s);await refreshUsage();await refreshVram();setSettingsOpen(false);setMessage('設定を保存しました。');}catch(e){setSettingsError(e.message);}}}>設定を保存</button>{settingsError?<p role="alert" className="warning">{settingsError}</p>:null}</div></section></div>:null}
 </>;
}
createRoot(document.getElementById('root')).render(<App/>);
