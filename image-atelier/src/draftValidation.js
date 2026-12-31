import {localModels} from './localModels.js';
import {CLOUD} from './qwenCloudOptions.js';
import {validSketchColor} from './sketch.js';
import {restorePromptModes} from './promptEditorMode.js';
import {loraProblem} from './loraOptions.js';
import capabilities from '../capabilities.json' with {type:'json'};
import {gifLimits,normalizeImageFormat} from './imageOptions.js';
// Keep recoverable text while rejecting shapes that would break the editor.
export function recoverDraft(saved,defaults){
 const warnings=[];
 if(!saved||typeof saved!=='object')return {payload:{p:{...defaults}},warnings:['不正な下書きです。原データを保護しました。']};
 const payload={...saved,p:{...defaults}};
 payload.promptModes=restorePromptModes(saved.promptModes);
 for(const key of Object.keys(defaults)){
  const value=saved.p?.[key];if(value===undefined)continue;
  if(typeof value!==typeof defaults[key]||(typeof value==='number'&&!Number.isFinite(value))){warnings.push('不正な設定 '+key+' を既定値で表示します。');continue;}
  payload.p[key]=value;
 }
 for(const [key,allowed] of Object.entries({mode:['generate','polish','inpaint','upscale'],provider:['mock','openai','qwen','comfyui','qwen_cloud'],model:[CLOUD,...Object.keys(capabilities.models),...Object.keys(localModels)],quality:['low','medium','high','xhigh','max','auto'],format:[...capabilities.formats,'gif']})){
  if(!allowed.includes(payload.p[key])){warnings.push('未対応の設定 '+key+' を原データに保持しました。');payload.p[key]=defaults[key];}
 }
 payload.p=normalizeImageFormat(payload.p);
 if(payload.p.model===CLOUD||payload.p.provider==='qwen_cloud')payload.p.provider='mock';
 if(payload.p.model===CLOUD)payload.p.format='png';
 if('cloudEdit' in defaults){
  if(!['normal','strict','multi','rgba'].includes(payload.p.cloudEdit)){
   warnings.push('編集方式を確認してください。');payload.p.cloudEdit='normal';payload.p.cloudRefs=false;
  }
  if(!/^#[a-f0-9]{6}$/i.test(payload.p.cloudMatte)){
   payload.p.cloudMatte='#ffffff';payload.p.cloudMatteFor='';
  }
 }
 if(!['off','auto','agent','direct'].includes(payload.p.cloudExtend)&&'cloudExtend' in defaults)payload.p.cloudExtend='auto';
 for(const [key,limits] of Object.entries(gifLimits)){
  const value=payload.p[key];
  if(value!==undefined&&(!Number.isInteger(value)||value<limits.min||value>limits.max||(key==='frame_duration_ms'&&value%10))){
   payload.p[key]=limits.default;warnings.push('不正なGIF設定 '+key+' を既定値で表示します。');
  }
 }
 if(loraProblem(payload.p.loras,payload.p.model)){
  payload.p.loras=[];warnings.push('不正なLoRA設定は原データに保持し、選択を解除しました。');
 }
 const validStroke=s=>s&&Number.isFinite(s.width)&&s.width>0&&Array.isArray(s.points)&&s.points.every(p=>Array.isArray(p)&&p.length===2&&p.every(Number.isFinite))&&(s.color===undefined||validSketchColor(s.color))&&(s.opacity===undefined||(Number.isFinite(s.opacity)&&s.opacity>=0&&s.opacity<=1));
 for(const key of ['strokes','redo']){
  const values=Array.isArray(saved[key])?saved[key]:[];
  payload[key]=values.filter(validStroke);
  if(!Array.isArray(saved[key])||payload[key].length!==values.length)warnings.push('不正・旧形式の '+key+' を原データに保持しました。');
 }
 payload.refs=(Array.isArray(saved.refs)?saved.refs:[]).filter(r=>r&&typeof r.id==='string'&&['face','body','style','outfit','reference','background','pose','composition','lighting','palette'].includes(r.role)).map(r=>({...r,person:typeof r.person==='string'?r.person:''}));
 if(payload.refs.length!==(saved.refs?.length||0))warnings.push('不正な参照資料を原データに保持しました。');
 payload.pan=Array.isArray(saved.pan)&&saved.pan.length===2&&saved.pan.every(Number.isFinite)?saved.pan:[0,0];
 payload.zoom=Number.isFinite(saved.zoom)?saved.zoom:0;
 payload.prompt=typeof saved.prompt==='string'?saved.prompt:null;
 payload.promptArchive=Array.isArray(saved.promptArchive)?saved.promptArchive.filter(x=>typeof x==='string'):[];
 return {payload,warnings};
}

export async function resolveDraftAssets(saved,load){
 const warnings=[];
 const get=async id=>{if(!id)return null;try{return await load(id);}catch(error){
  if(error.status===404){warnings.push('欠損画像 '+id+' は表示できません。下書きの原データは保護しました。');return null;}
  throw new Error('画像の取得を一時的に確認できません。元の画像IDを保持し、下書きの自動保存を停止しています。通信復旧後に「下書き復元を再試行」を押してください。');
 }};
 const [base,out]=await Promise.all([get(saved.targetId),get(saved.resultId)]);
 for(const ref of saved.refs||[])await get(ref.id);
 return {base,out,warnings};
}
