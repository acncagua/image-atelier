import React,{useState} from 'react';
import {sketchEnabled} from './sketch';
import {CLOUD,hasGuide,guideId,usd} from './qwenCloudOptions';

function GuideControls({p,setP,target,cost}){
 const [choose,setChoose]=useState(false);
 const active=hasGuide(p);
 const mismatch=!!target&&(p.cloudAuto||target.width!==p.width||target.height!==p.height);
 function apply(enabled,mode=p.cloudEdit){
  setChoose(false);
  setP({...p,cloudMaskGuide:enabled,cloudGuide:'',cloudEdit:mode,cloudMatteFor:''});
 }
 function toggle(){
  if(active)return apply(false);
  if(p.cloudEdit==='strict'||p.cloudEdit==='rgba'){setChoose(true);return;}
  apply(true);
 }
 return <section className="qc-guide" aria-label="部分修正の設定">
  <div>
   <label><input type="checkbox" checked={active} disabled={!target&&!active} onChange={toggle}/>
    {guideId(p)?'保存済みガイドを送信':'着色ガイドを送信'}（試験）</label>
   <small>{active?'画像2として送信 · 入力1枚分 '+usd(cost)+' を加算':'OFF · 範囲を示す画像は送りません'}</small>
   {choose&&!active?<div className="qc-choice" role="alert">
    <p>{p.cloudEdit==='strict'?'厳密な継続編集にはガイドを追加できません。複数画像では基準が変わる場合があります。':'通常編集に切り替えて透過PNGを解除しますか？'}</p>
    <button type="button" onClick={()=>apply(true,'normal')}>通常編集でガイドを使う</button>
    {p.cloudEdit==='strict'?<button type="button" onClick={()=>apply(true,'multi')}>複数画像で続ける（試験）</button>:null}
    <button type="button" onClick={()=>setChoose(false)}>取りやめる</button>
   </div>:null}
   {active?<small>着色はモデルへの目印です。指定範囲どおりに編集される保証はありません。</small>:null}
  </div>
  <div>
   <label><input type="checkbox" checked={p.composite} onChange={e=>setP({...p,composite:e.target.checked})}/>変更範囲だけ合成（ローカル）</label>
   <small>{p.composite?'塗った範囲だけを元画像に合成し、生出力も残します。':'OFF · 生成結果の範囲外も変わることがあります。'}</small>
   {p.composite?<label>境界ぼかし <input aria-label="境界ぼかし" type="number" min="0" max="100" value={p.feather} onChange={e=>setP({...p,feather:Number(e.target.value)})}/> px</label>:null}
   {p.composite&&mismatch?<button type="button" onClick={()=>setP({...p,cloudAuto:false,width:target.width,height:target.height})}>元画像と同じ固定寸法にする</button>:null}
  </div>
  <small>合成用マスクは送信しません。{!active&&!p.composite?'両方OFFでは、塗った範囲は編集に反映されません。変更箇所を指示文で指定してください。':''}</small>
 </section>;
}

export default function DrawingControls({p,change,setP,guideCost,target,strokes,setStrokes,redo,setRedo,tool,setTool,brush,setBrush,supported=false}){
 const capable=supported&&p.model==='SDXL'&&['polish','inpaint'].includes(p.mode),sketch=capable&&sketchEnabled(p);
 const onlyMasked=p.model==='SDXL'&&p.inpaint_area==='masked';
 if(p.mode!=='inpaint'&&!capable)return null;
 return <>{p.model===CLOUD?<GuideControls key={p.cloudEdit} p={p} setP={setP} target={target} cost={guideCost}/>:null}
 <div className="mask-toolbar">
 {capable?<label><input type="checkbox" disabled={!target} checked={sketch} onChange={e=>{change('sketch',e.target.checked);setTool(e.target.checked?'brush':'pan');}}/>{p.mode==='inpaint'?'Inpaint Sketch（色で誘導）':'Sketch（色で誘導）'}</label>:null}
 {p.mode==='inpaint'||sketch?<>
 {['pan','brush','erase'].map((value,i)=><button key={value} className={tool===value?'selected':''} onClick={()=>setTool(value)}>{['移動','ブラシ','消しゴム'][i]}</button>)}
 <label>ブラシ径 <input aria-label="ブラシ径" type="range" min="2" max="300" value={brush} onChange={e=>setBrush(e.target.value)}/>{brush}px</label>
 <button disabled={!strokes.length} onClick={()=>{setRedo([...redo,strokes.at(-1)]);setStrokes(strokes.slice(0,-1));}}>取り消し</button>
 <button disabled={!redo.length} onClick={()=>{setStrokes([...strokes,redo.at(-1)]);setRedo(redo.slice(0,-1));}}>やり直し</button>
 <button onClick={()=>{setStrokes([]);setRedo([]);}}>全消去</button>
 </>:null}
 {sketch?<><label>描画色 <input aria-label="描画色" type="color" value={p.sketch_color} onChange={e=>change('sketch_color',e.target.value)}/></label>
 <label>描画の不透明度 <input aria-label="描画の不透明度" type="range" min="0.05" max="1" step="0.05" value={p.sketch_opacity} onChange={e=>change('sketch_opacity',Number(e.target.value))}/>{Math.round(p.sketch_opacity*100)}%</label>
 <small>元絵に描いた色を手がかりに生成します。{p.mode==='inpaint'?'塗った範囲だけを修正します。':'ブラッシュアップは画像全体を再生成します。'}デノイズ強度を下げると描いた色・形を残しやすくなります。消しゴムは描画を消して元絵を戻します。</small></>:capable&&p.mode==='polish'?<small>SketchをONにすると、元絵に色を描いてブラッシュアップできます。</small>:null}
 {p.mode==='inpaint'&&p.model!==CLOUD?<><label><input type="checkbox" checked={onlyMasked||p.composite} disabled={onlyMasked} onChange={e=>change('composite',e.target.checked)}/>変更範囲だけ合成</label>
 <label>境界ぼかし <input aria-label="境界ぼかし" type="number" min="0" max="100" value={p.feather} onChange={e=>change('feather',Number(e.target.value))}/>px</label>
 <small>{sketch?'描画した範囲が修正マスクになります。不透明度は色の混ざり方に使い、修正範囲は変わりません。':'塗った場所＝変更範囲。'}{onlyMasked?'Only maskedでは変更範囲だけの合成が常に有効です。':'範囲外の画素を保護するには「変更範囲だけ合成」を選んでください。'}</small></>:null}
 </div></>;
}
