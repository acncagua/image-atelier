import React,{useState,useEffect} from 'react';
import {api,imageURL} from './api';
import {roleNames} from './Inputs';
import {continuing,extension,extraCount,guideId,hasGuide,matteKey,recommended,sizes,usd,useRefs} from './qwenCloudOptions';

const purpose={normal:'通常',strict:'厳密な継続編集',multi:'複数画像で継続（試験）',rgba:'透過PNG'};
const fileSize=bytes=>bytes<1e6?(bytes/1000).toFixed(1)+' kB':(bytes/1e6).toFixed(2)+' MB';

function Matte({p,setP,target,refs}){
 const ids=[target.id,guideId(p),...(useRefs(p)?refs.map(r=>r.id):[])].filter(Boolean);
 const key=matteKey(p,target,refs);
 const [extra,setExtra]=useState([]);
 const lookup=JSON.stringify(ids.filter(id=>id!==target.id||!target.pixels));
 useEffect(()=>{
  let active=true;
  setExtra([]);
  Promise.all(JSON.parse(lookup).map(id=>api('assets/'+id))).then(images=>{
   if(active)setExtra(images.filter(item=>item.pixels?.transparent));
  }).catch(()=>{});
  return ()=>{active=false;};
 },[lookup]);
 const transparent=target.pixels?.transparent?[target,...extra]:extra;
 if(!transparent.length)return null;
 return <div className="qc-matte">
  <div className="qc-matte-samples">{transparent.map((a,i)=><img key={i} src={imageURL(a.id)} alt="背景合成プレビュー" style={{backgroundColor:p.cloudMatte}}/>)}</div>
  <div><label>透過部分の背景色 <input type="color" value={p.cloudMatte} onChange={e=>setP({...p,cloudMatte:e.target.value,cloudMatteFor:''})}/></label>
   <label><input type="checkbox" checked={p.cloudMatteFor===key} onChange={e=>setP({...p,cloudMatteFor:e.target.checked?key:''})}/>この背景で送信用のRGB画像を作る</label>
   <small>元の透過PNGは保持します。色や画像を変更した場合は再確認してください。</small></div>
 </div>;
}

export function CloudControls({p,change,setP,status,problem,target,refs}){
 const ext=extension(p);
 const size=p.width+'x'+p.height;
 const extras=extraCount(p,refs);
 function choose(mode){
  if(mode===p.cloudEdit)return;
  if(((continuing(p)&&mode==='rgba')||(p.cloudEdit==='rgba'&&['strict','multi'].includes(mode)))
     &&!window.confirm('継続編集と透過PNGは併用できません。「'+purpose[mode]+'」に切り替えますか？'))return;
  if(mode==='strict'&&hasGuide(p)&&!window.confirm('厳密な継続編集に切り替えるため、ガイドの送信を解除しますか？'))return;
  setP(old=>({...old,cloudEdit:mode,cloudMatteFor:'',...(mode==='strict'?{cloudRefs:false,cloudGuide:'',cloudMaskGuide:false}:{})}));
 }
 return <section className="qc-controls" aria-label="Qwen 生成設定">
  <div className="qc-head"><strong>Qwen-Image-3.5</strong>
   <span>{status?.profile?[status.profile.service,status.profile.region,status.profile.scope].join(' · '):'接続先未確認'}</span>
   <span>{p.provider==='mock'?'モック · 外部送信なし':'クラウド · 有料'}</span>
  </div>
  <div className="qc-purpose" role="group" aria-label="生成・編集方式">
   {Object.entries(purpose).map(([key,label])=>key==='multi'&&p.cloudEdit!=='multi'&&!(continuing(p)&&extras)?null:
    <button key={key} type="button" aria-pressed={p.cloudEdit===key} onClick={()=>choose(key)}
     disabled={['strict','multi'].includes(key)&&(p.mode==='generate'||!target)}>{label}</button>)}
  </div>
  {p.cloudEdit==='rgba'?<small>透過させたい箇所を指示に書いてください。RGBA出力後に透過ピクセルの有無を確認できます。</small>:null}
  {continuing(p)&&target?<><small>基準画像はRGBです。追加資料は作業欄に残したまま送信をOFFにできます。</small>
   {extras?<div className="qc-choice" role="alert">
    <p>資料やガイドを加えると補強後の順序で基準画像が変わる場合があります。補強OFFでも基準の固定は保証できません。</p>
    {p.cloudEdit==='strict'?<><button type="button" onClick={()=>choose('normal')}>通常編集に変更</button>
     <button type="button" onClick={()=>choose('multi')}>複数画像で続ける（試験）</button>
     <button type="button" onClick={()=>setP({...p,cloudRefs:false,cloudGuide:'',cloudMaskGuide:false,cloudMatteFor:''})}>元画像だけに戻す</button></>:null}
   </div>:null}
   <Matte p={p} setP={setP} target={target} refs={refs}/>
  </>:null}
  <div className="qc-fields">
   <label>出力サイズ<select aria-label="出力サイズ" value={p.cloudAuto?'auto':sizes.includes(size)?size:'custom'} onChange={e=>{
    const value=e.target.value;
    if(value==='auto'||value==='custom')change('cloudAuto',value==='auto');
    else{const [width,height]=value.split('x').map(Number);setP(old=>({...old,width,height,cloudAuto:false}));}
   }}>
    <option value="auto">自動（2Kで予約）</option>
    <option value="custom">手入力</option>
    {sizes.map(s=><option key={s} value={s}>{s.replace('x',' × ')}</option>)}
   </select></label>
   {!p.cloudAuto?<><label>幅<input aria-label="幅" type="number" min="1" step="1" value={p.width} onChange={e=>change('width',Number(e.target.value))}/></label>
   <label>高さ<input aria-label="高さ" type="number" min="1" step="1" value={p.height} onChange={e=>change('height',Number(e.target.value))}/></label></>:null}
   <label>生成枚数<select aria-label="生成枚数" value={p.n} onChange={e=>change('n',Number(e.target.value))}>{[1,2,3,4,5,6].map(n=><option key={n} value={n}>{n}枚</option>)}</select></label>
   <label>補強<select aria-label="補強" value={p.cloudExtend} onChange={e=>change('cloudExtend',e.target.value)}>
    <option value="auto">推奨（{{agent:'Agent',direct:'Direct',off:'OFF'}[recommended(p)]}）</option><option value="off">OFF</option><option value="direct">Direct</option><option value="agent">Agent</option>
   </select></label>
   <label>Seed<input aria-label="Seed" inputMode="numeric" placeholder="ランダム" value={p.cloudSeed} onChange={e=>change('cloudSeed',e.target.value)}/></label>
   <label>役割の説明<select aria-label="役割の説明" value={p.cloudLanguage} onChange={e=>change('cloudLanguage',e.target.value)}><option value="ja">日本語</option><option value="en">英語</option></select></label>
  </div>
  <div className="qc-flags">
   <label><input type="checkbox" disabled={ext==='off'} checked={ext!=='off'&&p.cloudThinking} onChange={e=>change('cloudThinking',e.target.checked)}/>Thinking</label>
   <label><input type="checkbox" checked={p.cloudWatermark} onChange={e=>change('cloudWatermark',e.target.checked)}/>透かし</label>
   <span>PNG · {p.cloudAuto?'自動':p.width*p.height>2250000?'2K':'1K'}</span>
   {status?.live?<label>接続方式<select value={p.provider} onChange={e=>change('provider',e.target.value)}><option value="mock">モック</option><option value="qwen_cloud">クラウド（有料）</option></select></label>:null}
  </div>
  {problem?<p className="warning" role="alert">{problem}</p>:null}
 </section>;
}

export function CloudReview({payload,onRun,onBack,busy,problem,error}){
 const key=JSON.stringify(payload);
 const [state,setState]=useState(null);
 useEffect(()=>{
  if(problem)return;
  let active=true;
  const timer=setTimeout(()=>{
   api('qwen-cloud/preview',{...JSON.parse(key),thumbnails:true}).then(
    value=>{if(active)setState({key,value});},
    e=>{if(active)setState({key,error:e.message});});
  },280);
  return ()=>{active=false;clearTimeout(timer);};
 },[key,problem]);
 const current=state?.key===key?state:null;
 const preview=current?.value;
 const q=preview?.quote;
 const mock=payload.provider==='mock';
 const rewrite=payload.prompt_extend_mode;
 const warning=problem||current?.error||error;
 return <div className="qc-review">
  {warning?<p className="warning" role="alert">{warning}</p>:null}
  {preview?<><div className="qc-head"><strong>{mock?'モック · 外部送信なし':'実送信 · 有料'}</strong>
   <span>{q.service?[q.service,q.region,q.scope,q.profile,'v'+q.version].join(' / '):'未設定 · 単価未確認'}</span></div>
   <div className="qc-thumbs">{preview.images.map((im,i)=>{
    const ref=payload.refs[i-Number(!!payload.target)-Number(!!payload.guide_id||!!payload.guide_from_mask)];
    return <figure key={i}><img src={preview.thumbnails[i]} alt={'送信画像'+(i+1)}/><figcaption>{i+1} · {roleNames[im.role]||(im.role==='guide'?'編集ガイド':'編集対象')} {ref?.person}<small>{im.mode} · {im.width}×{im.height}<br/>{fileSize(im.bytes)}</small></figcaption></figure>;
   })}</div>
   {preview.images[1]?.role==='guide'?<div className="qc-guide-review">
    <img src={preview.thumbnails[1]} alt="画像2の送信ガイド"/>
    <div><strong>画像2 · 編集範囲ガイド（試験）</strong>
     <p>追加の入力1枚分 {usd(q.guide_cost)} は下の入力料金に含まれます。</p>
     <small>ガイドは目印です。着色が結果に残ったり、範囲外が変わったりする場合があります。</small></div>
   </div>:null}
   {payload.mode==='inpaint'?<p>局所合成 {payload.composite?'ON · 内側ぼかし '+payload.feather+' px':'OFF'} ／ 合成用マスクは送信しません。</p>:null}
   <p>入力 {preview.input_count}枚 → {q.auto?'自動（2K上限）':payload.width+'×'+payload.height+' · '+q.tier} PNG × {preview.output_count}枚</p>
   <p>方式 {payload.consistent_edit?(payload.experimental_multi?purpose.multi:purpose.strict):payload.force_rgba?purpose.rgba:purpose.normal}{payload.rgb_background?' ／ RGB背景 '+payload.rgb_background:''}</p>
   <p>補強 {rewrite||'OFF'}{rewrite?(payload.enable_thinking?' · Thinking ON':' · Thinking OFF'):''} · Seed {payload.seed??'ランダム'} · 透かし {payload.watermark?'ON':'OFF'}</p>
   {rewrite?<small>補強が有効です。クラウド側で指示文が書き換わる場合があります。</small>:null}
   <p>送信JSON {preview.bytes.toLocaleString()} バイト ／ IA上限 {preview.ia_limit/1048576} MiB<br/><small>接続先の総容量上限 {preview.service_limit?preview.service_limit+' バイト':'未確認'}</small></p>
   <div className="qc-cost"><span>{mock?'実送信時の参考額':q.auto?'予約上限':'今回の概算'}　</span><strong>{usd(q.amount)}</strong>
    <small>入力 {usd(q.input_cost)} ＋ 出力 {usd(q.output_cost)}{mock?' ／ 今回の課金なし':''}</small></div>
   {q.checked?<small>公開単価の確認日 {q.checked} · 請求確定額はサービスの利用明細で確認してください。</small>:null}
   {preview.budget_warning?<p className="warning">{preview.budget_warning}</p>:null}
  </>:!warning?<p role="status">画像と料金を確認中…</p>:null}
  <div className="inline"><button onClick={onBack}>戻る</button><button className="primary"
   disabled={busy||!!problem||!preview||(!mock&&(!Number.isFinite(q?.amount)||!!preview?.budget_warning))}
   onClick={()=>onRun(preview.fingerprint)}>{mock?'モックで確認（外部送信なし）':'Qwen-Image-3.5で生成（クラウド・有料）'}</button></div>
 </div>;
}
