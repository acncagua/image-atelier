import React from 'react';

export default function InpaintArea({p,change}){
 if(p.model!=='SDXL'||p.mode!=='inpaint')return null;
 const masked=p.inpaint_area==='masked';
 return <section className="inpaint-area-settings">
  <fieldset className="inpaint-area-control"><legend>Inpaint area</legend>
   <div className="inpaint-area-options">{[['whole','Whole picture'],['masked','Only masked']].map(([value,label])=><label key={value}>
    <input type="radio" name="inpaint-area" value={value} checked={p.inpaint_area===value} onChange={()=>change('inpaint_area',value)}/>{label}
   </label>)}</div>
  </fieldset>
  {masked?<label className="inpaint-padding">マスク周辺の余白（px）<input aria-label="マスク周辺の余白（px）" type="number" min="0" max="256" step="1" value={p.inpaint_padding} onChange={e=>change('inpaint_padding',Number(e.target.value))}/></label>:null}
  <small>{masked?'マスク周辺を上部の幅・高さで処理し、塗った範囲だけを元画像へ戻します。出力は元画像と同じ寸法で、範囲外の画素を維持します。':'画像全体を上部の幅・高さに合わせ、マスクで塗った範囲を修正します。範囲外の画素を保護するには「変更範囲だけ合成」を使ってください。'}</small>
 </section>;
}
