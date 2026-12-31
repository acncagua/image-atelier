import React,{useEffect,useState} from 'react';
import {api} from './api';

export default function CloudSettings(){
 const [status,setStatus]=useState(null);
 const [notice,setNotice]=useState('');
 const [busy,setBusy]=useState(false);
 const profile=status?.profile;

 async function refresh(){
  setBusy(true);
  setNotice('');
  try{setStatus(await api('qwen-cloud/status'));}
  catch(error){setStatus(null);setNotice(error.message);}
  finally{setBusy(false);}
 }
 useEffect(()=>{refresh();},[]);

 async function check(){
  setBusy(true);
  setNotice('モデル一覧を確認中です。');
  try{setNotice((await api('qwen-cloud/connection-check',profile.check_params)).message);}
  catch(error){setNotice(error.message);}
  finally{setBusy(false);}
 }

 return <section className="cloud-settings" aria-label="Qwen Cloud 接続設定">
  <div className="inline"><strong>Qwen-Image-3.5</strong><span>{status?.live?'有料生成の選択可':'モックのみ'} · MCP有料生成 {status?.mcp?'有効':'無効'}</span></div>
  <p>IAフォルダーの <code>setup-qwen-cloud.cmd</code> で接続先・キー・許可を設定します。有料生成にはWindows資格情報と料金対応地域が必要です。</p>
  {status?.permissions?<div className="cloud-permissions">
   {Object.entries({network:'クラウド通信',paid:'有料生成',mcp:'MCP有料生成'}).map(([key,label])=>
    <span key={key}>{label} <strong>{status.permissions[key]?'ON':'OFF'}</strong></span>)}
  </div>:null}
  {profile?<p>{profile.service} · {profile.region} / {profile.scope} · {profile.name}
   {profile.legacy?'（旧設定）':' · v'+profile.version}<br/>{profile.source} · {status.key_set?'登録記録あり（未照合）':'キー未照合'}</p>
   :status&&!status.error?<p>接続設定は未登録です。</p>:null}
  {profile?.legacy?<p>旧設定です。専用ツールで既存の参照先を引き継いで保存してください。</p>:null}
  {profile?.pending?<p role="alert">更新が未完了です。専用ツールでキーを再登録または削除してください。</p>:null}
  {status?.error?<p role="alert">{status.error}</p>:null}
  <div className="inline">
   <button type="button" disabled={busy} onClick={refresh}>登録状態を更新</button>
   {profile?.can_check?<button type="button" disabled={!status.permissions.network||profile.pending||profile.legacy||busy} onClick={check}>モデル一覧を照会（生成なし）</button>:null}
  </div>
  {profile&&!profile.can_check?<small>QwenCloudの認証は未確認です。モデル一覧の照会には対応していません。</small>:null}
  {profile?.can_check?<small>{status.permissions.network?'照会時だけ選択したModel Studioにキーを送ります。画像や指示文は送りません。':'通信OFFのため照会できません。登録状態の更新ではキーを読み取りません。'}</small>:null}
  <div role="status">{notice}</div>
 </section>;
}
