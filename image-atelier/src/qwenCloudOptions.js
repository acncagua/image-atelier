export const CLOUD='qwen-image-3.5';
export const cloudDefaults={
 cloudExtend:'auto',cloudThinking:true,cloudSeed:'',cloudAuto:false,cloudWatermark:false,
 cloudLanguage:'ja',cloudRefs:true,
 cloudEdit:'normal',cloudMatte:'#ffffff',cloudMatteFor:'',cloudGuide:'',cloudMaskGuide:false,
};
export const sizes=['1024x1024','832x1216','1536x1024','1920x1088','2048x1152','1536x2048','2048x2048'];
export const continuing=p=>['strict','multi'].includes(p.cloudEdit);
export const recommended=p=>continuing(p)||hasGuide(p)?'off':p.cloudEdit==='rgba'||p.mode==='generate'?'agent':'direct';
export const extension=p=>p.cloudExtend==='auto'?recommended(p):p.cloudExtend;
export const useRefs=p=>p.mode==='generate'?p.send_generation_refs:p.cloudRefs;
export const guideId=p=>p.mode==='inpaint'?p.cloudGuide||'':'';
export const maskGuide=p=>p.mode==='inpaint'&&p.cloudMaskGuide===true;
export const hasGuide=p=>maskGuide(p)||!!guideId(p);
export const extraCount=(p,refs)=>(useRefs(p)?refs.length:0)+Number(hasGuide(p));
export const matteKey=(p,target,refs)=>JSON.stringify([target?.id,maskGuide(p)?'mask':guideId(p),...(useRefs(p)?refs.map(r=>r.id):[]),p.cloudMatte]);
export function startCloudEdit(source,asset,branch=false){
 return {model:CLOUD,provider:'mock',mode:'polish',format:'png',width:asset.width,height:asset.height,
  change:'',keep:source?.keep??'',n:1,composite:false,reference_sheets:!!source?.reference_sheets,
  ...cloudDefaults,cloudLanguage:source?.role_language??source?.cloudLanguage??'ja',
  cloudRefs:false,cloudEdit:branch?'normal':'strict'};
}
export function cloudProblem(p,target,refs,strokes){
 if(continuing(p)&&(!target||p.mode==='generate'))return '継続編集には元画像が必要です。';
 if(continuing(p)&&p.force_rgba)return '継続編集とRGBA強制出力は併用できません。';
 if(p.mode!=='generate'&&!target)return '編集対象を選んでください。';
 if(p.cloudEdit==='strict'&&extraCount(p,refs))return '厳密な継続編集では元画像だけを送信できます。';
 if(maskGuide(p)&&guideId(p))return '編集ガイドを1枚だけ選択してください。';
 if(p.mode==='inpaint'&&strokes&&!strokes.some(s=>!s.erase&&s.points.length))return '元画像の変更範囲をブラシで塗ってください。';
 if(p.cloudEdit==='multi'&&!extraCount(p,refs))return '複数画像での継続には資料かガイドが必要です。';
 if(continuing(p)&&target?.pixels?.transparent&&p.cloudMatteFor!==matteKey(p,target,refs))return '透過部分の背景色を確認し、送信用のRGB変換に同意してください。';
 if(!p.cloudAuto){
  const {width:w,height:h}=p;
  if(!Number.isInteger(w)||!Number.isInteger(h)||Math.min(w,h)<1||w*h<262144||w*h>4194304||Math.max(w,h)>8*Math.min(w,h))
   return '出力は262,144〜4,194,304画素、縦横比1対8〜8対1です。寸法プリセットまたは自動サイズを選んでください。';
 }
 if(p.cloudSeed!==''&&(!/^\d+$/.test(p.cloudSeed)||Number(p.cloudSeed)>2147483647))return 'Seedは空欄または0〜2147483647の整数です。';
 if(!['ja','en'].includes(p.cloudLanguage)||!['off','direct','agent'].includes(extension(p)))return '補強と役割説明の設定を確認してください。';
 if(!Number.isInteger(p.n)||p.n<1||p.n>6)return '生成枚数は1〜6枚です。';
 if(p.mode==='inpaint'&&p.composite&&(p.cloudAuto||p.width!==target.width||p.height!==target.height))return '局所合成には元画像と同じ固定寸法が必要です。';
 if(extraCount(p,refs)+(p.mode==='generate'?0:1)>10)return '元画像とガイド、資料を合わせて10枚までにしてください。';
 return '';
}
export function cloudPayload(p,target,refs,strokes){
 const rewrite=extension(p);
 return {model:CLOUD,provider:p.provider==='qwen_cloud'?'qwen_cloud':'mock',mode:p.mode,
  target:p.mode==='generate'?null:target?.id||null,refs:useRefs(p)?refs:[],change:p.change,keep:p.keep,
  ...(!useRefs(p)&&refs.length?{workspace_refs:refs}:{}),
  consistent_edit:continuing(p),force_rgba:p.cloudEdit==='rgba',
  ...(p.cloudEdit==='multi'?{experimental_multi:true}:{}),
  ...(guideId(p)?{guide_id:guideId(p)}:{}),
  ...(maskGuide(p)?{guide_from_mask:true}:{}),
  ...(continuing(p)&&p.cloudMatteFor===matteKey(p,target,refs)?{rgb_background:p.cloudMatte}:{}),
  reference_sheets:useRefs(p)&&p.reference_sheets,role_language:p.cloudLanguage,
  format:'png',n:p.n,auto_size:p.cloudAuto,...(!p.cloudAuto?{width:p.width,height:p.height}:{}),
  prompt_extend:rewrite!=='off',...(rewrite==='off'?{}:{prompt_extend_mode:rewrite,enable_thinking:p.cloudThinking}),
  watermark:p.cloudWatermark,...(p.cloudSeed===''?{}:{seed:Number(p.cloudSeed)}),
  ...(p.mode==='inpaint'?{strokes,composite:p.composite,feather:p.feather}:{})};
}
export function restoreCloud(p){
 if(p.model!==CLOUD)return p;
 const {consistent_edit,experimental_multi,force_rgba,rgb_background,guide_id,guide_from_mask,...other}=p;
 const next={...other,provider:'mock',format:'png',
  cloudEdit:consistent_edit?(experimental_multi?'multi':'strict'):force_rgba?'rgba':p.cloudEdit??'normal',
  cloudGuide:guide_id??p.cloudGuide??'',cloudMatte:rgb_background??p.cloudMatte??'#ffffff',
  cloudMaskGuide:guide_from_mask??p.cloudMaskGuide??false,
  cloudExtend:p.prompt_extend===false?'off':p.prompt_extend_mode??p.cloudExtend??'auto',
  cloudThinking:p.enable_thinking??p.cloudThinking??true,
  cloudSeed:p.seed!=null?String(p.seed):p.cloudSeed??'',
  cloudWatermark:p.watermark??p.cloudWatermark??false,cloudAuto:p.auto_size??p.cloudAuto??false,
  cloudLanguage:p.role_language??p.cloudLanguage??'ja'};
 if(p.workspace_refs?.length){
  if(p.mode==='generate')next.send_generation_refs=false;else next.cloudRefs=false;
 }
 if(rgb_background)next.cloudMatteFor=matteKey(next,{id:p.target},p.refs||[]);
 return next;
}
export const usd=n=>Number.isFinite(n)?'$'+n.toFixed(6):'未確認';
