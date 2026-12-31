"""Independent DashScope queue. The host controls paid admission."""
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid

import credentials
from imaging import composite, mask_image, normalize, png
from output_paths import category_for_mode
from persistence import atomic_write, safe_id
import qwen_cloud as cloud
from qwen_cloud_http import CloudError, DashScope, png_info, result_urls, task_id
from qwen_cloud_request import prepare
from qwen_cloud_billing import Rates, settle, rates_for, check_budget
from qwen_policy import decide, registration

MAX_FAILURES = 4
MAX_POLLS = 360
MAX_IN_FLIGHT = 2
LIFETIME = 24 * 3600
JST = timezone(timedelta(hours=9))


def iso(t):
    return datetime.fromtimestamp(t,timezone.utc).isoformat()



class Hold(Exception):
    """Only local, sanitized messages."""


class CloudJobs:
    def __init__(self,store,*,transport=None,access=None,budget=None,clock=time.time,
                 service_limit=None):
        self.store=store
        self.http=DashScope(transport)
        # Set only by a trusted host, not a request, settings file, or model selector.
        self.access=access
        self.budget=budget
        self.clock=clock
        self.service_limit=service_limit
        self.stop=threading.Event()
        self.thread=threading.Thread(target=self.loop,name='IA-Qwen-Cloud',daemon=True)
        self.lock=threading.RLock()
        self.fault=False

    def _authorized(self,job):
        binding=job.get('cloud_binding') or {}
        provider=job['params']['provider']
        mcp=binding.get('origin')=='mcp'
        trusted=(isinstance(binding.get('chat'),str) and re.fullmatch('[0-9a-f]{64}',binding['chat'])
                 and binding.get('mcp_live') is (provider==cloud.PROVIDER)) if mcp else binding.get('origin') in ('api','ui')
        return (job.get('cloud_async') is True and trusted
                and job['params']['model']==cloud.MODEL
                and ((provider=='mock' and binding.get('mode')=='mock') or
                     (provider==cloud.PROVIDER and binding.get('mode')=='live'
                      and self.access is not None and self.access(job) is True)))

    def public(self,job):
        fields=('id','fingerprint','params','created','phase','status','message','outputs','estimate','reserved',
                'unconfirmed','budget_status','reservation_date','settlement_version','usage',
                'remote_state','rewrite_status','cloud_deadline','received_count','sent_at','saved_path','saved_paths',
                'needs_review','manifest')
        data={k:job[k] for k in fields if k in job}
        done=job['status'] in ('completed','cancelled','failed')
        active=bool(job.get('task_id')) and self.clock()<job.get('expires',0) and not done
        local=self._complete_files(job)
        authorized=self._authorized(job)
        data.update(acquired=sum(bool(item.get('downloaded')) for item in job.get('processing_items',{}).values()),
                    recovery=local and authorized,
                    can_resume=active and authorized and not local and job['status']!='sending',
                    can_cancel=authorized and not done and (not job.get('sent_at') or
                               (active and not job.get('cancel_requested') and job.get('remote_state')=='PENDING'
                                and job['cloud_binding']['connection']['service']=='modelstudio')))
        return data

    def _binding(self,cfg,mode,origin,chat):
        binding=registration(cfg,mode,origin)
        if origin=='mcp':
            if not isinstance(chat,str) or not re.fullmatch('[0-9a-f]{64}',chat):
                raise ValueError('MCPの会話を確認できません。')
            binding.update(chat=chat,mcp_live=mode=='live')
        return binding

    def preview(self,raw,origin='api',*,chat=None):
        mode='mock' if raw.get('provider')=='mock' else 'live'
        binding=self._binding(cloud.read_config(self.store.path),mode,origin,chat)
        return prepare(self.store,raw,binding,service_limit=self.service_limit)

    def register(self,raw,*,origin='api',confirmation=None,rates=None,chat=None):
        """Internal admission. Public Store.submit only forwards mock jobs here."""
        from core import JobConflict
        ident=safe_id(raw['id'])
        live=raw.get('provider')==cloud.PROVIDER
        if origin not in ('ui','api','mcp') or ((live or origin=='mcp') and not confirmation):
            raise ValueError('実送信には承認済みの送信内容と予算が必要です。')
        cfg=cloud.read_config(self.store.path)
        if live:
            current=rates_for(cfg.current)
            if not current or (rates is not None and rates!=current):
                raise ValueError('送信先と単価を再確認してください。')
            rates=current
        binding=self._binding(cfg,'live' if live else 'mock',origin,chat)
        request=prepare(self.store,raw,binding,service_limit=self.service_limit)
        p=request.params
        now=self.clock()
        job=dict(id=ident,cloud_async=True,cloud_binding=binding,params=p,manifest=request.manifest,
                 fingerprint=request.fingerprint,created=iso(now),status='queued',phase='queued',
                 outputs=[],message='待機中',estimate=None,failures=0,polls=0,next_check=now,
                 reserved=0,unconfirmed=0,settlement_version=0,processing_items={},exported={})
        with self.store.lock:
            row=self.store.db.execute('SELECT body FROM jobs WHERE id=?',(ident,)).fetchone()
            if row:
                old=json.loads(row[0])
                if not self._authorized(old) or old['fingerprint']!=request.fingerprint:
                    raise JobConflict('同じジョブIDで送信内容や実行条件を変更できません。')
                return old
            if confirmation is not None and request.fingerprint!=confirmation:
                raise JobConflict('送信内容・接続設定・料金条件が変わりました。再確認してください。')
            if live:
                if confirmation!=request.fingerprint or not self._authorized(job):
                    raise ValueError('送信する画像と接続先を再確認してください。')
                total=request.manifest['quote']['amount']
                job.update(rates=asdict(rates),initial_reservation=total,reserved=total,
                           unconfirmed=total,budget_status='reserved',
                           reservation_date=datetime.fromtimestamp(now,JST).date().isoformat())
                try:
                    self._permit(job,'submit',registering=True)
                except Hold as exc:
                    raise ValueError(str(exc)) from None
            self.store.insert_job(job)
        return job

    def _budget(self,job):
        return self.budget is not None and self.budget(job) is True

    def _permit(self,job,operation,*,registering=False):
        """Recheck each operation, including every single download. No credential cache."""
        if self.stop.is_set() or not self._authorized(job) or job['params']['provider']!=cloud.PROVIDER:
            raise Hold('クラウド操作が無効です。送信先と権限を確認してください。')
        cfg=cloud.read_config(self.store.path)
        if not cfg.permissions.network:
            raise Hold('クラウド通信はOFFです。通信を許可してから結果を回収してください。')
        binding=job['cloud_binding']
        if operation=='submit' and not self._budget(job):
            raise Hold('予算を確認できないため送信できません。')
        if operation=='submit':
            try:
                check_budget(self.store,cloud.PROVIDER,job['reserved'],exclude=job['id'],
                             at=datetime.fromtimestamp(self.clock(),JST))
            except ValueError as error:
                raise Hold(str(error)) from None
        decision=decide(cfg,binding,operation,task_id=job.get('task_id'),access=True,
                        mcp_live=binding.get('mcp_live',False),
                        attempted=job.get('sent_at') is not None,credentials_available=True,
                        budget=operation=='submit',
                        explicit=operation=='cancel',pending=job.get('remote_state')=='PENDING',
                        expired=self.clock()>=job.get('expires',math.inf))
        if decision.state!=operation or not decision.endpoint:
            raise Hold(decision.message)
        profile=cfg.resolve(binding['connection'])
        if not profile or profile.source!='windows':
            raise Hold('回収時に世代を確認できるWindows資格情報が必要です。')
        if not profile.generation:
            # Adopted pre-versioning slots have no envelope. Bind their Windows write time.
            value,stamp=credentials.read_entry(profile.target)
            if not stamp or (not registering and binding.get('windows_written')!=stamp):
                raise Hold('登録時の資格情報を確認できません。元の設定と利用明細を確認してください。')
            if registering:
                binding['windows_written']=stamp
            key=cloud.validate_key(value)
        else:
            key=profile.key()
        if not key:
            raise Hold('元の接続先のキーがありません。元の資格情報と期限を確認してください。')
        return profile,key

    def _receipt(self,job):
        return self.store.path/'cloud-results'/safe_id(job['id'])/'receipt.json'

    def _save(self,job,**fields):
        job.update(fields)
        self.store.save_job(job)

    def _pause(self,job,phase,message):
        self._save(job,status='unknown',phase=phase,message=message)

    def _submit(self,job):
        receipt=self._receipt(job)
        if receipt.exists():
            raise Hold('受付記録が存在します。重複送信を防ぐため登録を保留しました。')
        receipt.parent.mkdir(parents=True,exist_ok=True)
        req=prepare(self.store,job['params'],job['cloud_binding'],service_limit=self.service_limit)
        if req.fingerprint!=job['fingerprint']:
            raise Hold('送信内容が変更されています。再確認してください。')
        with self.store.lock:
            profile,key=self._permit(job,'submit')
            now=self.clock()
            # From this durable transition onwards a retry may only poll, never submit.
            self._save(job,status='sending',phase='submitting',sent_at=iso(now),expires=now+LIFETIME,
                       cloud_deadline=iso(now+LIFETIME),message='クラウド受付中')
        reply=self.http.call(profile,key,'submit',body=req.body)
        state=reply['output'].get('task_status','PENDING')
        job.update(task_id=reply['output']['task_id'],phase='polling',
                   remote_state='PENDING' if state=='PENDING' else 'RUNNING',
                   message='クラウド受付済み',next_check=self.clock()+3)
        # If committing the job fails, startup can still recover this exact receipt.
        try:
            atomic_write(receipt,json.dumps({'task_id':job['task_id'],'fingerprint':job['fingerprint']}).encode())
        except OSError:
            pass  # The database remains authoritative when the extra receipt cannot be written.
        self._save(job)

    def _retry(self,job,error):
        count=job['failures']+1
        job['failures']=count
        if not error.retry or count>=MAX_FAILURES:
            self._pause(job,'download_hold' if job.get('received_count') else 'recovery_hold',
                        str(error)+' 生成は再送しません。期限内に回収を再開してください。')
        else:
            self._save(job,status='sending',message=str(error)+' 結果を再確認します。',
                       next_check=self.clock()+min(60,3*2**(count-1)))

    def _poll(self,job):
        profile,key=self._permit(job,'poll')
        self._save(job,polls=job['polls']+1)
        reply=self.http.call(profile,key,'poll',task=job['task_id'])
        out=reply['output']
        state=out.get('task_status')
        if state not in ('PENDING','RUNNING','SUCCEEDED','FAILED','CANCELED'):
            raise CloudError('クラウドの状態を確認できません。')
        if job.get('remote_state')=='SUCCEEDED' and state!='SUCCEEDED':
            raise CloudError('完了後の状態が一致しません。')
        job['remote_state']=state
        if state in ('PENDING','RUNNING'):
            elapsed=LIFETIME-(job['expires']-self.clock())
            self._save(job,phase='polling',status='sending',failures=0,
                       message='クラウド待機中' if state=='PENDING' else 'クラウド生成中',
                       next_check=self.clock()+(3 if elapsed<30 else 12))
        elif state in ('FAILED','CANCELED'):
            cancelled=state=='CANCELED'
            if job.get('settlements') and job['budget_status']=='manual_paid':
                self._save(job,status='cancelled' if cancelled else 'failed',phase='remote_end',
                           needs_review=True,late_estimate=0,settlement_version=job['settlement_version']+1,
                           message='クラウドの結果と手動精算が異なります。利用明細を再確認してください。')
                return
            self._save(job,status='cancelled' if cancelled else 'failed',phase='remote_end',
                       message='取消を確認しました。' if cancelled else 'クラウド生成失敗。自動再送しません。',
                       reserved=0,unconfirmed=0,budget_status='released',settlement_version=job['settlement_version']+1)
        else:
            settle(job,reply.get('usage'))
            if not job['settlement_version']:
                job['budget_status']='unconfirmed'
            rid=reply.get('request_id')
            if isinstance(rid,str) and re.fullmatch(r'[0-9a-fA-F-]{32,36}',rid):
                job['request_id']=rid
            if out.get('rewrite_status') in ('success','failed','not_use','fallback'):
                job['rewrite_status']=out['rewrite_status']
            self._save(job,phase='downloading',message='生成完了。画像を取得中です。')
            urls=result_urls(reply,job['params']['n'])
            if (job.get('received_count',len(urls))!=len(urls)
                    or job.get('usage',{}).get('output_image_count',len(urls))!=len(urls)):
                raise CloudError('生成枚数と画像一覧が一致しません。',True)
            self._save(job,received_count=len(urls))
            self._collect(job,urls)

    def _file(self,job,index):
        return self.store.path/'cloud-results'/safe_id(job['id'])/f'{index}.png'

    def _receive(self,job,index,data,info):
        file=self._file(job,index)
        file.parent.mkdir(parents=True,exist_ok=True)
        atomic_write(file,data)
        job['processing_items'][str(index)]={'downloaded':True,**info}
        self._save(job)

    def _collect(self,job,urls):
        failure=None
        for i,url in enumerate(urls):
            if self._file(job,i).is_file():
                continue
            try:
                self._permit(job,'download')
                data,info=self.http.download(url)
                self._receive(job,i,data,info)
            except CloudError as error:
                failure=error
                if not error.retry:
                    break
            except Hold:
                self._local(job)
                raise
        self._local(job)
        if failure:
            self._retry(job,failure)

    def _local(self,job):
        """Idempotent import/export using only validated, locally journalled bytes."""
        p=job['params']
        outputs=[]
        missing=False
        for i in range(job['received_count']):
            file=self._file(job,i)
            if not file.is_file():
                missing=True
                continue
            rec=job['processing_items'].setdefault(str(i),{})
            if 'raw' not in rec:
                data=file.read_bytes()
                rec.update(png_info(data),downloaded=True)
                rec['raw']=self.store.asset(data,'Qwen生出力' if p['provider']==cloud.PROVIDER else 'モック出力',
                    p.get('target'),'raw',identity=f"{job['id']}:raw:{i}",output_category=category_for_mode(p['mode']),
                    producer=(job['id'],i))
            result=rec['raw']
            outputs.append(result)
            if p['mode']=='inpaint' and p['composite']:
                base=normalize(self.store.file(p['target']).read_bytes())
                if base.size!=(result['width'],result['height']):
                    job['composite_warning']='元画像と寸法が異なるため生出力のみ保存しました。'
                elif 'composite' not in rec:
                    merged=composite(base,normalize(file.read_bytes()),mask_image(base.size,p['strokes']),p['feather'])
                    rec['composite']=self.store.asset(png(merged),'局所合成',p['target'],'composite',
                                                     identity=f"{job['id']}:composite:{i}",producer=(job['id'],i))
                if 'composite' in rec:
                    outputs.append(rec['composite'])
            self._save(job,outputs=outputs,phase='saving')
            for asset in (rec.get('raw'),rec.get('composite')):
                if not asset:
                    continue
                aid=asset['id']
                previous=job['exported'].get(aid)
                if (previous and Path(previous).is_file() and
                        self.store.output_file(aid)[0].read_bytes()==Path(previous).read_bytes()):
                    continue
                job['exported'][aid]=self.store.export(aid,operation=f"{job['id']}-{aid}")
                self._save(job,saved_paths=list(job['exported'].values()),saved_path=job['exported'][aid])
        if missing:
            self._save(job,phase='downloading',message='未取得の画像があります。')
        else:
            message='モック処理が完了しました。' if p['provider']=='mock' else '保存が完了しました。'
            if job['received_count']!=p['n']:
                message+=' 要求枚数と取得枚数が異なります。'
            self._save(job,status='completed',phase='exported',message=message+job.get('composite_warning',''))

    def _mock(self,job):
        from core import mock_request
        req=prepare(self.store,job['params'],job['cloud_binding'],service_limit=self.service_limit)
        if req.fingerprint!=job['fingerprint'] or job['cloud_binding']['mode']!='mock':
            raise Hold('モックの入力が変更されました。')
        self._save(job,status='sending',phase='mock',received_count=job['params']['n'])
        if job['params']['consistent_edit']:
            # Return the exact sanitized RGB base, including any approved matte.
            images=[req.preview(0)]*job['received_count']
        else:
            images,_,_=mock_request(job['params'],self.store)
        for i,data in enumerate(images):
            self._receive(job,i,data,png_info(data))
        self._local(job)

    def _complete_files(self,job):
        return bool(job.get('received_count')) and all(
            self._file(job,i).is_file() for i in range(job['received_count']))

    def step(self,ident):
        with self.lock:
            job=self.store.job(ident)
            if job['status'] not in ('queued','sending') or not job.get('cloud_async'):
                return job
            try:
                if not self._authorized(job):
                    raise Hold('このジョブのクラウド操作は許可されていません。')
                if self._complete_files(job):
                    self._local(job)
                elif job['params']['provider']=='mock':
                    self._mock(job)
                elif job.get('task_id'):
                    if self.clock()>=job['expires']:
                        self._pause(job,'expired','回収期限を過ぎました。予約を保持します。明細を確認してください。')
                    elif job['polls']>=MAX_POLLS:
                        self._pause(job,'recovery_hold','自動照会の上限です。期限内に回収を再開してください。')
                    else:
                        self._poll(job)
                elif job['status']=='queued' and not job.get('sent_at'):
                    self._submit(job)
                else:
                    self.store.hold_cloud(job)
            except Hold as error:
                self._pause(job,'recovery_hold' if job.get('task_id') else 'review_required',str(error))
            except CloudError as error:
                if not job.get('task_id'):
                    if error.status in (400,401,403,413,422,429):
                        self._save(job,status='failed',phase='rejected',message=str(error)+' 自動再送しません。',
                                   reserved=0,unconfirmed=0,budget_status='released',settlement_version=1)
                    else:
                        self._pause(job,'acceptance_unknown','受付を確認できません。生成を再送せず予約を保持します。')
                else:
                    self._retry(job,error)
            except (ValueError,OSError) as error:
                if job.get('received_count') and isinstance(error,OSError):
                    self._save(job,status='local_error',phase='save_failed',message='保存に失敗しました。ローカル再処理をお試しください。')
                else:
                    self._pause(job,'recovery_hold' if job.get('task_id') else 'review_required',
                                '入力・接続設定・認証情報を確認してください。自動再送しません。')
            return job

    def recover(self,job):
        if job['status'] not in ('queued','sending'):
            return
        if job.get('sent_at') and not job.get('task_id'):
            try:
                receipt=json.loads(self._receipt(job).read_text(encoding='utf-8'))
                if receipt['fingerprint']==job['fingerprint']:
                    job.update(task_id=task_id(receipt['task_id']),phase='polling')
            except (OSError,ValueError,KeyError,TypeError,CloudError):
                pass  # Missing/invalid receipt is ambiguous, never evidence to submit again.
        if not self._authorized(job):
            self.store.hold_cloud(job)
        elif job.get('task_id') or self._complete_files(job):
            self._save(job,status='sending',next_check=self.clock())
        elif job['params']['provider']=='mock':
            self._save(job,status='queued',next_check=self.clock())
        else:
            self.store.hold_cloud(job)

    def action(self,ident,operation):
        """Explicit local owner actions. Never accept a remote task ID from the caller."""
        with self.lock:
            job=self.store.job(ident)
            if not self._authorized(job):
                raise ValueError('対象ジョブを操作できません。')
            if operation=='reprocess':
                if not self._complete_files(job):
                    raise ValueError('取得済みファイルが不足しています。クラウド回収を確認してください。')
                try:
                    self._local(job)
                except OSError:
                    self._save(job,status='local_error',phase='save_failed',message='ローカルの保存先を確認してください。')
                return job
            if job['status'] in ('completed','cancelled','failed'):
                return job
            if operation=='cancel' and not job.get('task_id') and not job.get('sent_at'):
                self._save(job,status='cancelled',phase='cancelled',reserved=0,unconfirmed=0,
                           message='送信前に取り消しました。')
                return job
            if not job.get('task_id') or self.clock()>=job['expires']:
                raise ValueError('有効なタスクがありません。生成は再送しません。')
            try:
                if operation=='cancel':
                    if job.get('cancel_requested') or job.get('remote_state')!='PENDING':
                        raise ValueError('待機中のタスクのみ取消を要求できます。')
                    profile,key=self._permit(job,'cancel')
                    if profile.service!='modelstudio':
                        raise ValueError('このサービスの取消には対応していません。')
                    self._save(job,cancel_requested=True)
                    try:
                        self.http.call(profile,key,'cancel',task=job['task_id'])
                    except CloudError:
                        pass  # The task may have started. Poll the authoritative state.
                elif operation=='resume':
                    self._permit(job,'poll')
                else:
                    raise ValueError('操作を確認してください。')
            except Hold as error:
                raise ValueError(str(error)) from None
            self._save(job,status='sending',phase='polling',next_check=self.clock(),failures=0,polls=0,
                       message='元のタスクの結果を確認します。')
            return job

    def tick(self):
        now=self.clock()
        active=0
        for status in ('sending','queued'):
            for job in reversed(self.store.jobs(status)):
                if not job.get('cloud_async'):
                    continue
                if status=='sending':
                    active+=1
                elif active>=MAX_IN_FLIGHT:
                    return
                if job['next_check']<=now and not self.stop.is_set():
                    self.step(job['id'])
                    return

    def loop(self):
        while not self.stop.wait(.25):
            try:
                self.tick()
            except (OSError,sqlite3.Error,ValueError,TypeError,KeyError):
                self.fault=True
                return
