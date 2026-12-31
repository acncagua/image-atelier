import React,{useId} from 'react';
import {imageURL} from './api';
export const roleNames={reference:'リファレンス（三面図・多方向）',face:'顔資料',body:'全身資料',style:'色・質感資料',outfit:'衣装・小物資料'};
Object.assign(roleNames,{background:'背景',pose:'ポーズ',composition:'構図',lighting:'光源・照明',palette:'配色'});
export function DropZone({title,onFiles,multiple=false,asset,cloud=false}){
  const pasteHintId=useId();

  function pasteImages(event){
    const images=Array.from(event.clipboardData.files).filter(file=>file.type.startsWith('image/'));
    if(!images.length)return;
    event.preventDefault();
    onFiles(images);
  }

  return <section>
    <h2>{title}</h2>
    <div className="drop" role="group" aria-label={title} aria-describedby={pasteHintId} tabIndex={0}
      onDragOver={e=>e.preventDefault()}
      onDrop={e=>{e.preventDefault();onFiles([...e.dataTransfer.files]);}}
      onPaste={pasteImages}>
      {asset?<img className="input-thumb" src={imageURL(asset.id)} alt={asset.name}/>:null}
      <p>{asset?asset.name:'画像をここにドラッグ＆ドロップ'}</p>
      <label className="file-button">ファイルを選択<input type="file" accept={'image/png,image/jpeg,image/webp'+(cloud?',image/bmp,image/tiff,image/gif':'')} multiple={multiple} onChange={e=>{onFiles([...e.target.files]);e.target.value='';}}/></label>
      <small className="drop-paste-hint" id={pasteHintId}>枠内をクリックして Ctrl+V で貼り付け</small>
    </div>
    <small>PNG / JPEG / WebP{cloud?' / BMP / TIFF / GIF（先頭画像）':''}・1枚20MB以下{cloud?'、送信時は変換後10MB以下':''}</small>
  </section>;
}
export function References({refs,setRefs}){
 const move=(i,delta)=>{
  const next=[...refs];
  [next[i],next[i+delta]]=[next[i+delta],next[i]];
  setRefs(next);
 };
 return <div className="references">{refs.map((r,i)=><div className="reference" key={r.id+'-'+i}><img src={imageURL(r.id)} alt="参照資料"/><div><select aria-label={`資料${i+1}の役割`} value={r.role} onChange={e=>setRefs(refs.map((v,j)=>i===j?{...v,role:e.target.value}:v))}>{Object.entries(roleNames).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select><input aria-label={`資料${i+1}の対象人物`} placeholder="対象人物の説明（任意）" value={r.person||''} onChange={e=>setRefs(refs.map((v,j)=>i===j?{...v,person:e.target.value}:v))}/><div className="qc-move"><button type="button" aria-label={`資料${i+1}を上へ`} disabled={!i} onClick={()=>move(i,-1)}>↑</button><button type="button" aria-label={`資料${i+1}を下へ`} disabled={i===refs.length-1} onClick={()=>move(i,1)}>↓</button></div></div><button aria-label={`資料${i+1}を削除`} onClick={()=>setRefs(refs.filter((_,j)=>i!==j))}>削除</button></div>)}</div>;}
