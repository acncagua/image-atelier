import React,{useEffect,useMemo,useRef,useState} from 'react';
import Canvas from './Canvas';
import GifPreview from './GifPreview';
import {api} from './api';
import {pixelLabel,seriesOutputs,stageLabel} from './jobResult';

function useAsset(id,provided){
 const [state,setState]=useState(null);
 useEffect(()=>{
  if(!id||provided?.pixels||provided?.format==='gif')return;
  let active=true;
  api('assets/'+id).then(asset=>{if(active)setState({id,asset});})
   .catch(()=>{if(active)setState({id,error:true});});
  return ()=>{active=false;};
 },[id,provided]);
 return state?.id===id?state:{asset:provided};
}

export default function ImageViewer({asset,onClose,jobs=[],onBranch}){
 const dialog=useRef(null),close=useRef(onClose);
 const [selected,setSelected]=useState(asset);
 const [zoom,setZoom]=useState(0),[pan,setPan]=useState([0,0]);
 const [compare,setCompare]=useState('');
 const [background,setBackground]=useState('checker');
 const [custom,setCustom]=useState('#8094ae');
 const current=useAsset(selected.id,selected).asset||selected;
 const line=current.lineage;
 const series=useMemo(()=>seriesOutputs(jobs,current),[jobs,current]);
 const source=useAsset(compare==='parent'?line?.parent_id:compare==='root'?line?.root_id:null);
 const owner=jobs.find(job=>job.outputs?.some(o=>o.id===current.id));
 const view={zoom,setZoom,pan,setPan,backdrop:true};
 function reset(){setZoom(0);setPan([0,0]);}
 function inspect(id){
  const next=series.find(o=>o.id===id);
  if(next){setCompare('');reset();setSelected(next);}
 }
 close.current=onClose;
 useEffect(()=>{
  const previous=document.activeElement;
  const overflow=document.body.style.overflow;
  document.body.style.overflow='hidden';
  dialog.current.showModal();
  return()=>{document.body.style.overflow=overflow;previous?.focus?.();};
 },[]);
 return <dialog ref={dialog} className="image-viewer" aria-label="結果画像の拡大表示"
  onCancel={e=>{e.preventDefault();close.current();}}
  onClick={e=>{if(e.target===e.currentTarget){const r=e.currentTarget.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)close.current();}}}>
  <div className="viewer-heading"><div><strong>結果画像の拡大表示</strong><small>{current.format==='gif'?'Escで閉じる':'ホイールで拡大・縮小 ／ ドラッグで移動 ／ Escで閉じる'}</small></div><button autoFocus onClick={onClose}>閉じる</button></div>
  {current.format==='gif'?<GifPreview asset={current}/>:<>
   <div className="qc-view-tools">
    {series.length>1?<label>編集系列 <select value={current.id} aria-label="編集系列" onChange={e=>inspect(e.target.value)}>
     {series.map(o=><option key={o.id} value={o.id}>{stageLabel(o)}{o.lineage.parent_id?' ← '+o.lineage.parent_id.slice(0,6):''}</option>)}
    </select></label>:null}
    {line?.parent_id?<div className="qc-purpose" role="group" aria-label="比較対象">
     {[['','単独表示'],['parent','直前と比較'],['root','最初と比較']].map(([key,text])=>
      <button type="button" key={key} aria-pressed={compare===key} onClick={()=>{reset();setCompare(key);}}>{text}</button>)}
    </div>:null}
    {owner&&onBranch?<><button type="button" onClick={()=>onBranch(owner,current,false)}>この画像から継続編集</button>
     <button type="button" onClick={()=>onBranch(owner,current,true)}>別案を作成</button></>:null}
   </div>
   <div className="qc-view-tools">
    <strong>{pixelLabel(current.pixels)}</strong>
    <div className="qc-purpose" role="group" aria-label="プレビュー背景">
     {[['checker','市松模様'],['#ffffff','白'],['#000000','黒'],['custom','任意色']].map(([key,text])=>
      <button key={key} type="button" aria-pressed={background===key} onClick={()=>setBackground(key)}>{text}</button>)}
     <input aria-label="任意の背景色" type="color" value={custom} onChange={e=>{setCustom(e.target.value);setBackground('custom');}}/>
    </div>
   </div>
   <div className={'qc-comparison'+(compare?' paired':'')+(background==='checker'?' checker':'')}
        style={{'--qc-color':background==='custom'?custom:background}}>
    {compare?(source.asset?<Canvas asset={source.asset} label={(compare==='parent'?'直前':'最初')+' · '+source.asset.id.slice(0,6)} {...view}/>:
      <p role="status">{source.error?'比較元を取得できません。':'比較元を読込中…'}</p>):null}
    <Canvas asset={current} label={stageLabel(current)} {...view}/>
   </div>
  </>}
 </dialog>;
}
