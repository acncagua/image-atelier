"""Local, per-IA-process MCP channel. Provider keys never cross this boundary."""
from contextlib import contextmanager
from dataclasses import asdict
import os
from pathlib import Path
import re
import secrets
import tempfile

from fastapi import HTTPException
from persistence import safe_id
from qwen_cloud_request import BODY_LIMIT
import qwen_cloud as cloud
import qwen_cloud_billing as billing


@contextmanager
def local_channel():
    # Same OS user as IA. The ordinary bootstrap token alone cannot assert MCP identity.
    with tempfile.TemporaryDirectory(prefix='ia-mcp-') as folder:
        path=Path(folder)/'channel'
        secret=secrets.token_hex(32)
        with os.fdopen(os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'w',encoding='utf-8') as f:
            f.write(secret)
        yield path.parent.name,secret


def capabilities(store,enabled,offline):
    state=cloud.status(store.path,offline,live_mcp=enabled,fault=store.cloud.fault)
    p=state.get('profile')
    profile=cloud.load(store.path) if p else None
    rates=billing.rates_for(profile)
    allowed=state['permissions']
    return dict(model=cloud.MODEL,limits={**cloud.LIMITS,'max_input_edge':8000,
                'max_input_ratio':10,'max_body_bytes':BODY_LIMIT},enabled=state['mcp'],
                recovery_enabled=bool(enabled and not offline and allowed['network']),
                worker='fault' if store.cloud.fault else 'running',
                network=allowed['network'],permissions=allowed,
                destination={k:p[k] for k in ('service','region','scope','version')} if p else None,
                rates_micro_usd=asdict(rates) if rates else None,
                options=dict(prompt_extend_mode=['agent','direct'],enable_thinking=True,watermark=True,
                             seed=[0,2147483647],auto_size=True,consistent_edit=True,force_rgba=True,
                             guide_from_mask=True,experimental_multi=True,composite=True),
                mutually_exclusive=[['consistent_edit','force_rgba']])


def authorize(job,chat,live):
    binding=job.get('cloud_binding') or {}
    if (binding.get('origin')!='mcp' or binding.get('chat')!=chat
            or binding.get('mcp_live') is not live or job['params'].get('model')!=cloud.MODEL
            or job['params']['provider']!=(cloud.PROVIDER if live else 'mock')):
        raise HTTPException(403,'この会話・実行モードでは対象ジョブを使用できません。')


def public_job(store,job):
    data=store.cloud.public(job)
    if job.get('sent_at') and not cloud.read_config(store.path).permissions.network:
        data.update(can_resume=False,can_cancel=False)
    return {k:v for k,v in data.items() if k not in ('saved_path','saved_paths','fingerprint','manifest')}


def handle(store,body,enabled,offline):
    if not isinstance(body,dict):
        raise ValueError('MCPの依頼を確認してください。')
    chat,live,action=body.get('chat'),body.get('live'),body.get('action')
    if not isinstance(chat,str) or not re.fullmatch('[0-9a-f]{64}',chat) or type(live) is not bool:
        raise HTTPException(403,'会話と実行モードを確認できません。')
    if action in ('read','cancel','resume','reprocess'):
        ident=safe_id(body.get('job_id'))
        job=store.job(ident)
        authorize(job,chat,live)
        if action!='read':
            if action=='resume' and (not live or not job.get('task_id')):
                raise ValueError('このジョブには回収可能なクラウドタスクがありません。')
            if live and (not enabled or offline) and action!='reprocess':
                raise HTTPException(403,'MCPからのクラウド操作は無効です。')
            job=store.cloud.action(ident,action)
        return public_job(store,job)
    raw=body.get('params')
    if (action not in ('preview','register') or not isinstance(raw,dict)
            or raw.get('model')!=cloud.MODEL or raw.get('provider')!=(cloud.PROVIDER if live else 'mock')
            or any(k in raw for k in ('cloud_binding','origin','task_id','workspace_refs','guide_id'))):
        raise ValueError('MCPのモデル、実行モードまたは入力が不正です。')
    if live and not capabilities(store,enabled,offline)['enabled']:
        raise HTTPException(403,'Qwenの有料生成にはIA側の利用許可と接続設定が必要です。')
    if store.cloud.fault:
        raise HTTPException(503,'Qwenワーカーを確認してください。')
    # Uploaded inputs and non-Qwen results are checked by the authenticated bridge.
    # For Qwen outputs also verify the durable owner on the IA side.
    refs=raw.get('refs',[])
    if not isinstance(refs,list) or len(refs)>10 or not all(isinstance(ref,dict) for ref in refs):
        raise ValueError('参照資料を確認してください。')
    for ident in ([raw['target']] if raw.get('target') else [])+[ref.get('id') for ref in refs]:
        line=store.meta(safe_id(ident)).get('lineage')
        if line and line.get('job_id'):
            authorize(store.job(line['job_id']),chat,live)
    source=body.get('source_job_id')
    if source:
        old=store.job(safe_id(source))
        authorize(old,chat,live)
        p=cloud.load(store.path)
        if old['cloud_binding']['connection']!=(p.snapshot() if p else None):
            raise ValueError('元ジョブの接続条件が変わりました。再生成を保留しました。')
    if action=='preview':
        prepared=store.cloud.preview(raw,'mcp',chat=chat)
        m=prepared.manifest
        quote={k:v for k,v in m['quote'].items() if k!='profile'}
        if live:
            with store.lock:
                billing.check_budget(store,cloud.PROVIDER,quote['amount'])
        return dict(confirmation=prepared.fingerprint,quote=quote,input_count=m['input_count'],
                    parameters={k:prepared.params[k] for k in ('mode','n','auto_size','width','height',
                                'prompt_extend','prompt_extend_mode','enable_thinking','seed','watermark',
                                'force_rgba','consistent_edit','guide_from_mask','composite','feather')
                                if k in prepared.params and not (k in ('width','height') and prepared.params['auto_size'])},
                    output_count=m['output_count'],input_roles=[item['role'] for item in m['images']],
                    bytes=m['bytes'],ia_limit=m['ia_limit'],service_limit=m['service_limit'])
    job=store.cloud.register(raw,origin='mcp',chat=chat,confirmation=body.get('confirmation'))
    return public_job(store,job)
