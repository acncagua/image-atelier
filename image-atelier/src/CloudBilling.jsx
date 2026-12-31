import React,{useState} from 'react';
import {api} from './api';
import {usd} from './qwenCloudOptions';

const labels={qwen:'Qwen Cloud',total:'クラウド合計'};
const periods={day:'今日',month:'今月'};
const phases={acceptance_unknown:'受付不明',expired:'照会期限切れ',download_hold:'生成済み・取得保留',recovery_hold:'照会保留',save_failed:'保存失敗',exported:'保存済み',remote_end:'クラウド処理終了'};
export function CloudTotals({usage}){
 if(!usage?.cloud)return null;
 return <div className="qc-totals">{Object.entries(usage.cloud).map(([key,row])=><div key={key}>
  <strong>{labels[key]}</strong>
  <span>今日 {usd(row.totals.day)} ／ 今月 {usd(row.totals.month)}</span>
  <span>未確定・予約 {usd(row.held)}</span>
  {row.mode!=='off'?<span>{periods[row.period]}の判定額 {usd(row.used)} ／ {usd(row.amount)}<br/>残額 {usd(row.remaining)}</span>:null}
  {row.notice?<span className="warning">{labels[key]}の通知額に達しました。</span>:null}
 </div>)}</div>;
}
function Settlement({row,refresh}){
 const [choice,setChoice]=useState('pending');
 const [amount,setAmount]=useState('');
 const [reason,setReason]=useState('');
 const [error,setError]=useState('');
 const [busy,setBusy]=useState(false);
 async function save(){
  if(!reason.trim()||busy)return;
  if(!window.confirm('サービスの明細と照合した内容でIAの記録を更新しますか？'))return;
  setBusy(true);
  try{
   await api('qwen-cloud/settlements/'+row.id,{operation:crypto.randomUUID(),version:row.settlement_version,choice,amount,reason});
   await refresh();
  }catch(e){setError(e.message);}
  finally{setBusy(false);}
 }
 return <details className="qc-item"><summary>{row.needs_review?'要照合':row.unconfirmed?'未確定':'精算済み'} · {row.id.slice(0,8)} · {usd(row.unconfirmed||row.estimate||0)}</summary>
  <p>ジョブ {row.id}<br/>送信 {new Date(row.sent_at).toLocaleString('ja-JP',{timeZone:'Asia/Tokyo'})}（日本時間）<br/>
   予約日 {row.reservation_date} · 予約額 {usd(row.initial_reservation)} · 計上 {usd(row.estimate)}<br/>
   {row.can_resume?'結果を照会可能':'現在は照会不可'} · {phases[row.phase]||'状態の確認が必要です'}</p>
  {row.needs_review?<p className="warning">後から届いた使用量は {usd(row.late_estimate)} です。確認額を維持しています。</p>:null}
  {row.settlements?.map(item=><p key={item.operation}>{new Date(item.at).toLocaleString('ja-JP')} · {usd(item.before)} → {usd(item.after)} ／ 予約 {usd(item.held_before)} → {usd(item.held_after)}<br/>{item.reason}</p>)}
  <div className="qc-fields">
   <label>照合結果<select aria-label="照合結果" value={choice} onChange={e=>setChoice(e.target.value)}><option value="pending">未確定</option><option value="paid">課金済み</option><option value="free">非課金</option></select></label>
   {choice==='paid'?<label>確認額（USD）<input aria-label="確認額（USD）" type="number" min="0.000001" step="0.000001" value={amount} onChange={e=>setAmount(e.target.value)}/></label>:null}
   <label>変更理由<input aria-label="変更理由" value={reason} maxLength={300} onChange={e=>setReason(e.target.value)} placeholder="明細との照合内容"/></label>
  </div>
  <button disabled={busy||!reason.trim()||(choice==='paid'&&!(Number(amount)>0))} onClick={save}>明細と照合して記録</button>
  {error?<p role="alert">{error}</p>:null}
 </details>;
}
export default function CloudBilling({settings,onChange,usage,onRefresh}){
 const [rows,setRows]=useState(null);
 const [error,setError]=useState('');
 const limits=settings.cloud_limits;
 if(!limits)return null;
 function set(key,change){onChange({...settings,cloud_limits:{...limits,[key]:{...limits[key],...change}}});}
 async function refresh(){
  try{setRows(await api('qwen-cloud/settlements',{}));setError('');await onRefresh();}
  catch(e){setError(e.message);}
 }
 return <section className="qc-billing">
  <h3>クラウドの予算と精算</h3>
  <CloudTotals usage={usage}/>
  <small>日本時間・予約日基準。期間をまたぐ未確定分も一度だけ差し引きます。合計にはOpenAIの概算と仮計上を含みます。</small>
  {Object.keys(labels).map(k=><fieldset key={k}><legend>{labels[k]}</legend><div className="qc-fields">
   <label>制限方法<select aria-label={labels[k]+'の制限方法'} value={limits[k].mode} onChange={e=>set(k,{mode:e.target.value})}>
    <option value="off">記録のみ</option><option value="notify">通知のみ</option><option value="stop">上限で停止</option>
   </select></label>
   <label>集計期間<select value={limits[k].period} onChange={e=>set(k,{period:e.target.value})}><option value="day">日ごと</option><option value="month">月ごと</option></select></label>
   <label>金額（USD）<input aria-label={labels[k]+'の金額'} type="number" min="0" step="0.000001" value={limits[k].amount} onChange={e=>set(k,{amount:e.target.value})}/></label>
  </div></fieldset>)}
  <p><small>精算はIA内の記録だけを更新します。設定の保存とは別に、照合の確定時に反映されます。</small></p>
  <button onClick={refresh}>未確定・精算履歴を取得</button>
  {rows?.length===0?<p>明細照合が必要なQwenジョブはありません。</p>:null}
  {rows?.map(row=><Settlement key={row.id+':'+row.settlement_version} row={row} refresh={refresh}/>)}
  {error?<p role="alert">{error}</p>:null}
 </section>;
}
