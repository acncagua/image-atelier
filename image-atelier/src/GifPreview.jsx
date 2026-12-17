import React,{useState} from 'react';
import {imageURL} from './api';

export default function GifPreview({asset,onOpen}){
 const [playing,setPlaying]=useState(()=>!window.matchMedia('(prefers-reduced-motion: reduce)').matches);
 return <section className="image-panel">
  <h2>アニメーションGIF<span>{asset.width} × {asset.height}</span></h2>
  <div className="viewport gif-preview">
   <img src={imageURL(asset.id)+(playing?'?animation=true':'')} alt={asset.name}/>
  </div>
  <div className="image-footer">
   <button onClick={()=>setPlaying(!playing)}>{playing?'先頭フレームを表示':'再生'}</button>
   {onOpen?<button onClick={onOpen}>拡大表示</button>:null}
  </div>
 </section>;
}
