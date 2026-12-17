import React from 'react';
import {loraProblem} from './loraOptions';

export default function LoraControls({p,change,models,busy,onRefresh}){
 const values=Array.isArray(p.loras)?p.loras:[],sdxl=p.model==='SDXL';
 const files=models?.loras||[],problem=loraProblem(p.loras,p.model);
 function update(index,key,value){change('loras',values.map((item,i)=>i===index?{...item,[key]:value}:item));}
 return <fieldset className="lora-controls"><legend>LoRA（任意）</legend>
 <small>{sdxl?'SDXL用LoRAを選択してください。モデル・CLIPの強度を別々に指定できます。HiresFixの両段に適用します。':`${p.model==='Anima'?'Anima':'Qwen Image 2.1'}用LoRAを選択してください。画像生成モデルのみに適用します。`}</small>
 {p.model==='Qwen-Image-2.1-Turbo'?<small>Turbo対応のLoRAを選択してください。FUSALなど通常版専用のLoRAは非対応です。Turbo本体に高速化LoRAを追加する必要はありません。</small>:null}
 <small>ComfyUIのmodels/lorasにファイルを置いて一覧を更新します。表示順に適用し、0は効果なしです。ファイルの対応モデルは配布元で確認してください。</small>
 <button disabled={busy} onClick={onRefresh}>LoRA一覧を更新</button>
 {models&&typeof models.lora_available!=='boolean'?<p className="warning">Atelier本体がLoRA対応前の状態で動いています。Atelierの起動ターミナルでCtrl+Cを押し、start.cmdから起動し直して、この画面を再読み込みしてください。ComfyUIの更新は不要です。</p>:null}
 {models?.lora_available===false?<p className="warning">LoRAローダーがありません。ComfyUIを更新してください。</p>:null}
 {models?.lora_available&&!files.length?<small>LoRAファイルが見つかりません。配置後に一覧を更新してください。</small>:null}
 {values.map((item,index)=><div className="lora-entry" key={index}>
 <label className="field">LoRA {index+1}<select aria-label={`LoRA ${index+1}`} value={item.name} onChange={e=>update(index,'name',e.target.value)}><option value="">選択してください</option>{[...new Set([item.name,...files])].filter(Boolean).map(name=><option key={name} value={name}>{name}</option>)}</select></label>
 <div className="inline"><label>モデル強度<input aria-label={`LoRA ${index+1} モデル強度`} type="number" min="-2" max="2" step="0.05" value={item.strength_model} onChange={e=>update(index,'strength_model',e.target.value===''?'':Number(e.target.value))}/></label>
 {sdxl?<label>CLIP強度<input aria-label={`LoRA ${index+1} CLIP強度`} type="number" min="-2" max="2" step="0.05" value={item.strength_clip} onChange={e=>update(index,'strength_clip',e.target.value===''?'':Number(e.target.value))}/></label>:null}
 <button aria-label={`LoRA ${index+1} を削除`} onClick={()=>change('loras',values.filter((_,i)=>i!==index))}>削除</button></div>
 {models&&!files.includes(item.name)?<small className="warning">このファイルは現在の一覧にありません。再取得または選択し直してください。</small>:null}
 </div>)}
 <button disabled={busy||!files.length||values.length>=8} onClick={()=>change('loras',[...values,{name:files[0],strength_model:1,strength_clip:sdxl?1:0}])}>LoRAを追加</button>
 {problem?<p className="warning">{problem}</p>:null}
 <small>最大8個。選択・強度は下書きと履歴に保存します。モデルの種類を切り替えるとLoRAの選択を解除します。</small>
 </fieldset>;
}
