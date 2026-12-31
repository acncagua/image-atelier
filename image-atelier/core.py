from billing import usage_summary
import local_models
import edit_lineage
import qwen_cloud
from qwen_cloud_backend import CloudJobs
import qwen_cloud_billing as cloud_billing
from output_paths import FIELDS as OUTPUT_FIELDS,category_for_mode
from strata_client import DEFAULTS as STRATA_DEFAULTS
import qwen_session
import copy
import base64
import hashlib
import io
import json
import math
import os
import sqlite3
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from datetime import datetime, timezone
from PIL import Image, ImageDraw, ImageOps
import httpx
from local_config import api_key
from openai_http import openai_client
from persistence import atomic_write, publish_new, migrate, now, safe_id
from imaging import normalize, png, mask_image, api_mask, composite, source_info

ROOT = Path(__file__).resolve().parent
CAP = json.loads((ROOT / 'capabilities.json').read_text('utf-8'))
ROLES = {'reference':'人物のリファレンス資料（三面図・多方向）','face':'顔立ちのみ。肌の塗り・光は編集対象に合わせる', 'body':'体型・髪型・全体の特徴', 'style':'色・肌・陰影・線・塗りの質感', 'outfit':'衣装・小物の形と配色'}
ROLES.update(background='背景',pose='ポーズ',composition='構図',lighting='光源・照明',palette='配色')
EN_ROLES = dict(reference='multiple views of one character',face='face only',body='body and hair',
                style='visual style',outfit='clothes and accessories',background='background',
                pose='pose',composition='composition',lighting='lighting',palette='color palette')

def usage_cost(usage):
    """Only calculate when the returned token breakdown is unambiguous."""
    try:
        details=usage['input_tokens_details']
        text_tokens=details['text_tokens']; image_tokens=details['image_tokens']; output=usage['output_tokens']
        if usage.get('cached_tokens',0) or details.get('cached_tokens',0): return None
        if any(type(v) is not int or v<0 for v in (text_tokens,image_tokens,output)): return None
        if text_tokens+image_tokens != usage['input_tokens']: return None
        price=CAP['price_per_million']
        return (text_tokens*price['text_input']+image_tokens*price['image_input']+output*price['image_output'])/1_000_000
    except (TypeError,KeyError): return None

def validate_size(w, h):
    d = CAP['dimensions']
    if (type(w) is not int or type(h) is not int or min(w,h) <= 0 or
        w % d['multiple'] or h % d['multiple'] or max(w,h) > d['max_edge'] or
        not d['min_pixels'] <= w*h <= d['max_pixels'] or max(w,h)/min(w,h) > d['max_ratio']):
        raise ValueError('未対応の寸法です。各辺16の倍数、比率1:3〜3:1、各辺3840以下、655,360〜8,294,400画素。候補: 1920×1088 / 2048×1152（16:9） / 1024×1024。自動変更はしません。')

def uses_target(p):
    return p.get('mode')!='generate' or (p.get('format')=='gif' and bool(p.get('target')))

def input_references(p):
    if (p.get('mode')=='generate' and p.get('format')!='gif'
            and not local_models.is_local(p.get('model')) and p.get('send_generation_refs') is False):
        return []
    return p.get('refs',[])

def reference_instructions(p):
    if not p.get('reference_sheets'):return []
    offset=2 if uses_target(p) else 1
    return [f'<image{index+offset}>は、同じ人物の複数方向を描いたリファレンス資料です。\nこの画像内の各人物像を、別々の人物として扱わないでください。'
            for index,ref in enumerate(input_references(p)) if ref['role']=='reference']

def prompt_for(p):
    if p.get('model')==qwen_cloud.MODEL:
        english=p.get('role_language')=='en'
        lines=[]
        if uses_target(p):
            lines.append('Image 1: base image.' if english else '画像1: 編集対象。')
        if p.get('guide_from_mask'):
            lines.append('Image 2: use the pink overlay only to locate the edit on Image 1. Do not reproduce the overlay. Preserve the rest of Image 1.'
                         if english else '画像2: ピンクの着色部分は画像1の編集範囲を示すガイドです。着色は描き込まず、画像1の範囲外は維持してください。')
        elif p.get('guide_id'):
            lines.append('Image 2: editing guide.' if english else '画像2: 編集範囲のガイド。')
        for i,ref in enumerate(input_references(p),len(lines)+1):
            if ref.get('role') not in ROLES:raise ValueError('資料の役割が不正です。')
            role=(EN_ROLES if english else ROLES)[ref['role']]
            person=ref.get('person','')
            lines.append(f"{'Image ' if english else '画像'}{i}: {role}"+(f" ({person})" if person else ''))
        if p.get('reference_sheets'):
            lines.append('Views on each reference sheet depict one person.' if english else '三面図の複数の人物像は同一人物です。')
        lines.append(p.get('change',''))
        if p.get('keep'):lines.append(('Preserve: ' if english else '維持すること: ')+p['keep'])
        return '\n\n'.join(lines).strip()
    extra=reference_instructions(p)
    if local_models.is_local(p.get('model')):
        return '\n\n'.join([p.get('change',''),*extra]).strip() if extra else p.get('change','')
    lines=['モード: '+p['mode']];index=1
    if p.get('target') and uses_target(p):
        lines.append('画像1: アニメーションの元画像。キャラクターの外見・頭身・衣装の基準。' if p.get('format')=='gif' else '画像1: 編集対象。構図・ポーズ・背景・現在の仕上がりの基準。');index+=1
    for ref in input_references(p):
        lines.append(f"画像{index}: {ROLES[ref['role']]}。対象人物: {ref.get('person','指定なし')}");index+=1
    lines.extend(['変更すること:\n'+p.get('change',''),'維持すること:\n'+p.get('keep',''),*extra])
    return '\n\n'.join(lines)


class JobConflict(ValueError):
    pass

class JobNotFound(ValueError):
    pass

class AssetNotFound(ValueError):
    pass

class PreflightError(ValueError):
    pass

class ResponsePersistenceError(OSError):
    def __init__(self,content,request_id):
        super().__init__('受信応答を保存できません。')
        self.content=content
        self.request_id=request_id


def canonical_input(p):
    # Only fixed user inputs; no server snapshots, timestamps or execution state.
    defaults={'provider':'mock','mode':'polish','target':None,'refs':[],'prompt':'','change':'','keep':'',
              'model':'','quality':'medium','width':1920,'height':1088,'format':'png','n':1,
              'strokes':[],'composite':False,'feather':0}
    result={k:copy.deepcopy(p.get(k,v)) for k,v in defaults.items()}
    if result['provider']==qwen_cloud.PROVIDER and result['model']!=qwen_cloud.MODEL:
        raise ValueError('Qwen Cloudへの実送信は無効です。')
    if result['model']==qwen_cloud.MODEL:
        result.update(qwen_cloud.validated_options(p))
        result['role_language']=p.get('role_language','ja')
        if result['role_language'] not in ('ja','en'):raise ValueError('役割説明の言語が不正です。')
        result.pop('quality')
    result['refs']=[{'id':r['id'],'role':r['role'],'person':r.get('person','')} for r in result['refs']]
    result['strokes']=[{'width':float(r['width']),'erase':bool(r.get('erase',False)),
                       'points':[[float(x),float(y)] for x,y in r['points']],
                       **({'color':r['color']} if 'color' in r else {}),**({'opacity':r['opacity']} if 'opacity' in r else {})} for r in result['strokes']]
    if local_models.is_local(result['model']):
        result.update({k:copy.deepcopy(p.get(k,v)) for k,v in local_models.defaults_for(result['model']).items()})
        if result['model']=='SDXL':
            if result['mode']!='generate':result['hires_fix']=False
            if result['mode'] not in ('polish','inpaint'):result['sketch']=False
        if p.get('pe_job_id'):result['pe_job_id']=safe_id(p['pe_job_id'])
    if CAP['models'].get(result['model'],{}).get('complexities'):
        result['complexity']=p.get('complexity','high')
    if result['format']=='gif':
        result['gif_auto_size']=p.get('gif_auto_size',True)
        result.update({key:p.get(key,limits['default']) for key,limits in CAP['gif'].items()})
    if type(p.get('reference_sheets',False)) is not bool:raise ValueError('リファレンス指定が不正です。')
    if p.get('reference_sheets'):result['reference_sheets']=True
    if type(p.get('send_generation_refs',True)) is not bool:raise ValueError('参照資料の送信指定が不正です。')
    if p.get('send_generation_refs') is False:result['send_generation_refs']=False
    result['feather']=float(result['feather'])
    return result


def fingerprint(p, binding=None):
    data = canonical_input(p)
    if binding is not None and data['model'] == qwen_cloud.MODEL:
        data['cloud'] = {k: binding[k] for k in ('mode', 'origin', 'connection')}
    return hashlib.sha256(json.dumps(data,sort_keys=True,allow_nan=False).encode()).hexdigest()

class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)
        (self.path/'assets').mkdir(exist_ok=True)
        self.lock = threading.RLock()
        self.gpu_execution = threading.RLock()
        self.qwen_session = qwen_session.Session(self)
        self.asset_lock = threading.RLock()
        self.export_lock = threading.Lock()
        # A cursor belongs to this server lifetime. Missed/expired cursors get
        # a fresh snapshot, including after a restart. No history is discarded.
        self._job_changes = deque([(uuid.uuid4().hex, None)], maxlen=512)
        self.db = sqlite3.connect(self.path/'history.sqlite3', check_same_thread=False)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript('CREATE TABLE IF NOT EXISTS assets (id TEXT PRIMARY KEY, meta TEXT); CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, fingerprint TEXT, body TEXT); CREATE TABLE IF NOT EXISTS settings (id TEXT PRIMARY KEY, body TEXT);')
        self.db.commit()
        migrate(self)
        self.db.execute("CREATE INDEX IF NOT EXISTS jobs_status ON jobs(json_extract(body,'$.status'))")
        from vram_manager import VRAMManager
        self.vram=VRAMManager(self)
        self.cloud=CloudJobs(self)

    def settings(self):
        with self.lock:
            row = self.db.execute("SELECT body FROM settings WHERE id='config'").fetchone()
        settings={'output':str(ROOT/'output'),'budget':5,'reservation':0.5,'live':False,'limit_mode':'notify','budget_period':'day',**(json.loads(row[0]) if row else {})}
        for key in OUTPUT_FIELDS.values():settings.setdefault(key,settings['output'])
        settings['cloud_limits']=cloud_billing.limits(settings.get('cloud_limits',{}))
        settings['strata']={**STRATA_DEFAULTS,**settings.get('strata',{})}
        return settings

    def set_settings(self, data):
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', ('config',json.dumps(data)))
            self.db.commit()

    def asset(self, raw, name='image', parent=None, kind='input', identity=None, operation=None, output_category=None, gif_output=False, cloud_input=False, producer=None):
        if kind == 'input' and len(raw) > CAP['max_file_bytes']:
            raise ValueError('ファイルは20MB以下にしてください。')
        ident=uuid.uuid5(uuid.NAMESPACE_URL,identity).hex if identity else uuid.uuid4().hex
        with self.asset_lock:
            with self.lock:
                row=self.db.execute('SELECT meta FROM assets WHERE id=?',(ident,)).fetchone()
            if row:return json.loads(row[0])
            if cloud_input:
                try:
                    image=normalize(raw,cloud_input=True)
                except (Image.DecompressionBombError,OSError,SyntaxError,ValueError,TypeError,OverflowError):
                    raise ValueError('入力を静止画に変換できません。4,000万画素以下の対応形式を選んでください。') from None
            else:
                image=normalize(raw,gif_output=True) if gif_output else normalize(raw)
            folder=self.path/'assets'/ident
            folder.mkdir(exist_ok=True)
            atomic_write(folder/'original.bin',raw)
            atomic_write(folder/'image.png',png(image))
            meta={'id':ident,'name':name[:240],'width':image.width,'height':image.height,
                  'parent':parent,'kind':kind,'sha256':hashlib.sha256(raw).hexdigest()}
            if producer:
                meta['lineage']=edit_lineage.output(self,ident,parent,producer)
            if producer or cloud_input:
                meta['pixels']=source_info(raw,image)
            if gif_output:meta['format']='gif'
            if output_category is not None:
                if output_category not in OUTPUT_FIELDS:raise ValueError('保存先の区分が不正です。')
                meta['output_category']=output_category
            with self.lock, self.db:
                self.db.execute('INSERT INTO assets VALUES (?,?)',(ident,json.dumps(meta)))
                if operation is not None:
                    edit={**operation,'id':ident,'source_id':parent,'result':meta}
                    self.db.execute('INSERT INTO local_edits VALUES (?,?)',(ident,json.dumps(edit,ensure_ascii=False)))
            return meta

    def local_edits(self):
        with self.lock:
            return [json.loads(row[0]) for row in self.db.execute('SELECT body FROM local_edits ORDER BY rowid DESC')]

    def response_file(self, ident):
        safe_id(ident);self.job(ident)
        return self.stored_response(ident)

    def stored_response(self, ident):
        # The history endpoints already have the row. Avoid a second database
        # query and JSON decode for every job in the snapshot.
        safe_id(ident)
        for prefix in ('response_','http_response_'):
            file=self.path/(prefix+ident+'.json')
            if file.is_file():return file
        return None

    def write_response(self,ident,content,request_id=None,http=False):
        safe_id(ident);self.job(ident)
        prefix='http_response_' if http else 'response_'
        atomic_write(self.path/(prefix+ident+'.json'),content)
        atomic_write(self.path/('response_meta_'+ident+'.json'),json.dumps({'request_id':request_id,'saved':now()}).encode())

    def error_response_file(self,ident):
        safe_id(ident);self.job(ident)
        file=self.path/('http_error_'+ident+'.bin')
        return file if file.is_file() else None

    def write_error_response(self,ident,content):
        safe_id(ident);self.job(ident)
        atomic_write(self.path/('http_error_'+ident+'.bin'),content)

    def meta(self, ident):
        with self.lock:
            row = self.db.execute('SELECT meta FROM assets WHERE id=?',(ident,)).fetchone()
        if not row:
            raise AssetNotFound('画像が見つかりません。')
        return json.loads(row[0])

    def file(self, ident):
        self.meta(ident)
        return self.path/'assets'/ident/'image.png'

    def describe(self, ident):
        meta=self.meta(ident)
        file=self.file(ident)
        if not file.is_file():raise AssetNotFound('画像ファイルが見つかりません。')
        if 'pixels' not in meta:
            original=file.with_name('original.bin')
            if original.is_file():
                meta['pixels']=source_info(original.read_bytes(),normalize(file.read_bytes()))
        if 'lineage' not in meta and meta['kind'] in ('raw','composite'):
            meta['lineage']=edit_lineage.ancestry(self,meta)
        return meta

    def output_file(self, ident):
        if self.meta(ident).get('format')=='gif':
            return self.path/'assets'/ident/'original.bin','gif'
        return self.path/'assets'/ident/'image.png','png'

    def job(self, ident):
        with self.lock:
            row = self.db.execute('SELECT body FROM jobs WHERE id=?',(ident,)).fetchone()
        if not row:
            raise JobNotFound('ジョブが見つかりません。')
        return json.loads(row[0])

    def jobs(self, status=None):
        with self.lock:
            if status is None:
                rows=self.db.execute('SELECT body FROM jobs ORDER BY rowid DESC').fetchall()
            else:
                rows=self.db.execute("SELECT body FROM jobs WHERE json_extract(body,'$.status')=? ORDER BY rowid DESC",(status,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def job_changes(self, since):
        with self.lock:
            cursor=self._job_changes[-1][0]
            changed={}
            for token,ident in reversed(self._job_changes):
                if token==since:
                    return cursor,False,[self.job(key) for key in changed]
                changed[ident]=None
        # Read the cursor BEFORE taking the snapshot. Any concurrent writes
        # can appear again in the next poll, but can never be skipped.
        return cursor,True,self.jobs()

    def save_job(self, job):
        with self.lock:
            estimate=job.get('estimate')
            if (job['status']=='completed' and job['params']['provider']=='openai'
                and type(estimate) in (int,float) and math.isfinite(estimate) and estimate>=0):
                job.setdefault('initial_reservation',job.get('reserved',0))
                job['reserved']=estimate
                job['budget_status']='settled_estimate'
            self.db.execute('UPDATE jobs SET body=? WHERE id=?',(json.dumps(job,ensure_ascii=False), job['id']))
            self.db.commit()
            self._job_changes.append((uuid.uuid4().hex,job['id']))

    def update_queued(self,ident,changes):
        """Linearization point shared by cancellation and dispatch admission."""
        with self.lock:
            job=self.job(ident)
            if job['status']!='queued':return None
            job.update(changes)
            self.save_job(job)
            return job

    def recover(self,cancel_queued=True):
        for job in self.jobs():
            if job.get('cloud_async'):
                if cancel_queued:
                    self.cloud.recover(job)
                continue
            if job['status']=='queued' and not cancel_queued:continue
            if job['params']['provider']==qwen_cloud.PROVIDER and job['status'] in ('sending','queued'):
                self.hold_cloud(job)
                continue
            if job['status'] in ('sending','queued'):
                job['status'] = 'unknown' if job['status']=='sending' else 'cancelled'
                job['message'] = '再起動を検出。自動再送していません。'
                if job['status']=='cancelled': job['reserved']=0
                self.save_job(job)
            elif job['status']=='completed':
                # Migrate old completed jobs using their recorded estimate, not today's prices.
                self.save_job(job)

    def hold_cloud(self, job):
        if job.get('task_id'):
            job.update(status='unknown', phase='recovery_hold',
                       message='回収を保留中です。元の接続設定と回収期限を確認してください。再送しません。')
        elif job['status']=='sending':
            job.update(status='unknown', phase='acceptance_unknown', message='受付不明のため再送しません。')
        else:
            job.update(status='unknown', phase='review_required',message='実行条件の再確認が必要です。送信していません。')
        self.save_job(job)

    def insert_job(self,job):
        with self.lock:
            with self.db:
                self.db.execute('INSERT INTO jobs VALUES (?,?,?)',
                                (job['id'],job['fingerprint'],json.dumps(job,ensure_ascii=False)))
            self._job_changes.append((uuid.uuid4().hex,job['id']))

    def submit(self, p, *, origin='api'):
        if p.get('model')==qwen_cloud.MODEL and p.get('provider')=='mock':
            return self.cloud.register(p,origin=origin)
        with self.lock:
            safe_id(p['id'])
            existing = self.db.execute('SELECT body FROM jobs WHERE id=?',(p['id'],)).fetchone()
            if p.get('model')==qwen_cloud.MODEL or p.get('provider')==qwen_cloud.PROVIDER:
                if existing:
                    raise JobConflict('同じジョブIDで実行モードを変更できません。')
                raise ValueError('Qwen Cloudへの実送信は無効です。モックを明示してください。')
            p={**canonical_input(p),'id':p['id']}
            if existing:
                job=json.loads(existing[0])
                if job.get('cloud_async') or fingerprint(job['params'])!=fingerprint(p):
                    raise JobConflict('同じジョブIDで異なる入力は登録できません。新しく実行する場合は新しいIDが必要です。')
                return job
            is_local=local_models.is_local(p['model']) or p['provider'] in ('qwen','comfyui')
            model=CAP['models'].get(p['model'],{})
            gif_output=p['format']=='gif'
            if is_local:local_models.validate(p)
            elif not gif_output:validate_size(p['width'],p['height'])
            if not is_local and p['quality'] not in model.get('qualities',[]):
                raise ValueError('未対応モデル・品質です。別モデルへの自動切替はしません。')
            if p['mode'] not in ('generate','polish','inpaint') or p['provider'] not in ('mock','openai','qwen','comfyui'):
                raise ValueError('モード・接続方式が不正です。')
            if type(p['n']) is not int or not 1<=p['n']<=CAP['max_outputs']:
                raise ValueError('生成枚数は1〜4枚から選んでください。')
            if 'complexity' in p and p['complexity'] not in model['complexities']:
                raise ValueError('構成の複雑さはlow・medium・highから選んでください。')
            if gif_output:
                if is_local or 'gif' not in model.get('generation_formats',[]) or p['mode'] not in ('generate','polish'):
                    raise ValueError('GIFはGPT Image 2.6の新規生成・ブラッシュアップで選べます。')
                if type(p['gif_auto_size']) is not bool:
                    raise ValueError('GIFのフレーム寸法の指定が不正です。')
                for key,limits in CAP['gif'].items():
                    if type(p[key]) is not int or not limits['min']<=p[key]<=limits['max']:
                        raise ValueError('GIFは2〜16フレーム、1フレーム20〜2000ミリ秒です。')
                if p['frame_duration_ms']%10:
                    raise ValueError('GIFの表示間隔は10ミリ秒単位で指定してください。')
                if not p['gif_auto_size']:
                    w,h=p['width'],p['height']
                    if any(type(v) is not int or not 0<v<=CAP['dimensions']['max_edge'] or v%16 for v in (w,h)):
                        raise ValueError('GIFの幅・高さは16の倍数で指定してください（各辺16〜3840px）。')
                    if p['provider']=='mock' and w*h*p['frame_count']>32_000_000:
                        raise ValueError('モックではフレーム寸法またはフレーム数を減らしてください。')
            elif p['format'] not in CAP['formats']:
                raise ValueError('出力形式はPNG・JPEG・WebPから選んでください。')
            if not p.get('prompt','').strip(): raise ValueError('送信指示文を確認してください。')
            if len(p['prompt'])>32000: raise ValueError('指示文は32,000文字以下にしてください。')
            feather=float(p.get('feather',0))
            if not math.isfinite(feather) or not 0<=feather<=100: raise ValueError('境界ぼかしは0〜100pxにしてください。')
            ids = []
            if uses_target(p):
                self.meta(p.get('target',''))
                ids.append(p['target'])
            for ref in input_references(p):
                if ref['role'] not in ROLES: raise ValueError('資料の役割が不正です。')
                self.meta(ref['id']); ids.append(ref['id'])
            if is_local:
                local_models.validate_inputs(p,ids)
            elif len(ids)>CAP['max_images']:raise ValueError('画像は編集対象を含め8枚までです（初期版の制限）。')
            p['input_ids']=ids
            for ident in ids:
                if self.file(ident).stat().st_size>=50_000_000: raise ValueError('変換後の入力PNGが50MBを超えています。')
            p['input_snapshots']=[self.meta(ident) for ident in ids]
            if p['mode']=='inpaint':
                m=self.meta(p['target']); mask=mask_image((m['width'],m['height']),p.get('strokes',[]))
                if not mask.getbbox(): raise ValueError('変更したい範囲をマスクで塗ってください。')
                if is_local and p['model']!='SDXL' and (p['width'],p['height'])!=(m['width'],m['height']):raise ValueError('ローカル部分修正では出力寸法を元画像と同じにしてください。32の倍数でない元画像は先に余白追加で調整してください。')
            digest=fingerprint(p)
            settings=self.settings()
            reserved=0
            if p['provider']=='openai':
                if not settings['live'] or not api_key():
                    raise ValueError('APIキーのローカル設定と設定画面の実API有効化が必要です。')
                cloud_billing.check_budget(self,'openai',settings['reservation']*p['n'])
                if settings['cloud_limits']['total']['mode']=='stop':
                    reserved=settings['reservation']*p['n']
                if settings['limit_mode']=='stop':
                    reserved=settings['reservation']*p.get('n',1)
                    accounted=usage_summary(self.jobs(),settings)['limit_accounted']
                    if reserved<=0 or accounted+reserved>settings['budget']:
                        raise ValueError('Atelierで設定した利用上限に達するため登録できません。設定の制限方法・金額を確認してください。OpenAIの残高不足ではありません。')
            job={'id':p['id'],'fingerprint':digest,'params':p,'status':'queued','created':datetime.now(timezone.utc).isoformat(),'reserved':reserved,'estimate':None,'message':'待機中','outputs':[]}
            if is_local:
                machine=local_models.ready_configuration(self,p)
                if machine.get('backend')=='comfyui':self.vram.registration_guard()
                job['local_machine']=machine
                if p['model']=='SDXL':job['comfy_models']={k:machine.get(k,'') for k in ('checkpoint','vae','hires_checkpoint')}
                if p.get('pe_job_id'):
                    from pe_jobs import read_record,input_context
                    enhancement=read_record(self,p['pe_job_id'])
                    if enhancement['status']!='completed':raise ValueError('採用できる補強結果ではありません。')
                    context=enhancement['params'].get('context')
                    if (context is not None and context!=input_context(p)) or (context is None and (p['mode']!='generate' or p['refs'])):raise ValueError('補強時と画像・編集範囲が異なります。再補強してください。')
                    job['prompt_enhancement']={'id':enhancement['id'],'source_prompt':enhancement['params']['prompt'],'result':enhancement['result'],'model':'Qwen-Image-2.1-PE-I2I' if context is not None else 'Qwen-Image-2.1-PE-T2I'}
            self.insert_job(job)
            return job

    def output_category(self,ident):
        seen=set();jobs=None
        while ident and ident not in seen:
            seen.add(ident);meta=self.meta(ident)
            if meta.get('kind')=='upscaled':return 'upscale'
            if meta.get('output_category') in OUTPUT_FIELDS:return meta['output_category']
            # Old assets have no category tag; recover it from their recorded job.
            if jobs is None:jobs=self.jobs()
            for job in jobs:
                if any(o['id']==ident for o in job.get('outputs',[])):return category_for_mode(job['params']['mode'])
            ident=meta.get('parent')
        return 'i2i'

    def output_folder(self,category):
        if category not in OUTPUT_FIELDS:raise ValueError('保存先の区分が不正です。')
        return Path(self.settings()[OUTPUT_FIELDS[category]]).expanduser()

    def export(self, ident, operation=None, category=None):
        source,extension=self.output_file(ident)
        content=source.read_bytes()
        folder=self.output_folder(category or self.output_category(ident))
        folder.mkdir(parents=True,exist_ok=True)
        stem=f"atelier_{operation}" if operation else f"atelier_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:12]}"
        dest=folder/f'{stem}.{extension}'
        digest=hashlib.sha256(content).hexdigest()[:16]
        # A Windows rename can make the name visible before a concurrent reader
        # can open it. Only serialize the compare/publish step, never generation.
        with self.export_lock:
            return self._publish_export(dest,content,digest,extension)

    @staticmethod
    def _publish_export(dest,content,digest,extension):
        candidate=dest
        for attempt in range(100):
            if candidate.exists():
                if candidate.read_bytes()==content:return str(candidate)
                # Preserve both valid user files and legacy partial exports. Recover
                # into a stable sibling so subsequent reprocessing is idempotent.
                suffix='' if attempt==0 else f'_{attempt}'
                candidate=dest.with_name(f'{dest.stem}_recovered_{digest}{suffix}.{extension}')
                continue
            try:
                publish_new(candidate,content)
                return str(candidate)
            except FileExistsError:
                continue  # A concurrent publisher won; compare its complete file.
        raise OSError('書き出し先で名前の競合が続いています。保存先を確認してください。')

def real_request(p, store):
    attempted=False
    try:
        data={k:p[k] for k in ('model','quality','prompt')}
        data.update(size=f"{p['width']}x{p['height']}", n=p.get('n',1), output_format=p.get('format','png'))
        if 'complexity' in p:data['complexity']=p['complexity']
        if data['output_format']=='gif':
            data.update({key:p[key] for key in CAP['gif']})
            if p['gif_auto_size']:data['size']='auto'
        headers={'Authorization':'Bearer '+api_key()}
        # No SDK retry loop. POST is attempted once; ambiguous failures stay unknown.
        operation = 'edit' if p['input_ids'] else 'generate'
        with openai_client(timeout=httpx.Timeout(300,connect=20), log_dir=store.path,
                           operation=operation, job_id=p['id']) as (client, extensions):
            if p['input_ids']:
                files=[('image[]',(f'image_{i+1}.png',store.file(ident).read_bytes(),'image/png')) for i,ident in enumerate(p['input_ids'])]
                if p['mode']=='inpaint':
                    m=store.meta(p['target']); mask=mask_image((m['width'],m['height']),p['strokes'])
                    files.append(('mask',('mask.png',api_mask(mask),'image/png')))
                attempted=True
                response=client.post('https://api.openai.com/v1/images/edits',data=data,files=files,headers=headers,extensions=extensions)
            else:
                attempted=True
                response=client.post('https://api.openai.com/v1/images/generations',json=data,headers=headers,extensions=extensions)
            response.raise_for_status()
            # Preserve successful HTTP bytes before decoding so malformed responses are recoverable.
            try:store.write_response(p['id'],response.content,response.headers.get('x-request-id'),http=True)
            except OSError:raise ResponsePersistenceError(response.content,response.headers.get('x-request-id')) from None
            body=response.json()
            job=store.job(p['id'])
            job.update(usage=body.get('usage'),estimate=usage_cost(body.get('usage')),
                       request_id=response.headers.get('x-request-id'),phase='response_saved',recovery=True)
            store.save_job(job)
            return [base64.b64decode(x['b64_json'],validate=True) for x in body['data']],body.get('usage'),response.headers.get('x-request-id')
    except Exception as error:
        if not attempted:raise PreflightError('外部送信前の準備に失敗しました。') from None
        raise

def mock_request(p, store):
    time.sleep(0.4)
    if p.get('format')=='gif':
        size=(512,512) if p['gif_auto_size'] else (p['width'],p['height'])
        frames=[]
        for i in range(p['frame_count']):
            image=Image.new('P',size)
            image.putpalette([229,238,238,32,76,80,7,139,149])
            draw=ImageDraw.Draw(image)
            draw.text((2,2),'MOCK GIF',fill=1)
            y=i%(size[1]-2)
            draw.rectangle((size[0]-8,y,size[0]-2,y+2),fill=2)
            frames.append(image)
        buffer=io.BytesIO()
        frames[0].save(buffer,format='GIF',save_all=True,append_images=frames[1:],duration=p['frame_duration_ms'],loop=0)
        return [buffer.getvalue()]*p['n'],None,'mock-'+uuid.uuid4().hex
    def encode(image):
        if p.get('format','png')=='png': return png(image)
        buffer=io.BytesIO()
        image.convert('RGB').save(buffer,format=p['format'].upper())
        return buffer.getvalue()
    if p['mode']!='generate':
        # Identity mock: never pretend to have improved the picture.
        return [encode(normalize(store.file(p['target']).read_bytes()))]*p.get('n',1),None,'mock-'+uuid.uuid4().hex
    rgba_mock=p.get('model')==qwen_cloud.MODEL and p.get('force_rgba')
    image=Image.new('RGBA' if rgba_mock else 'RGB',(p['width'],p['height']),
                    (0,0,0,0) if rgba_mock else '#e5eeee')
    draw=ImageDraw.Draw(image)
    for x in range(0,image.width,64): draw.line((x,0,x,image.height),fill='#c7d9d9')
    for y in range(0,image.height,64): draw.line((0,y,image.width,y),fill='#c7d9d9')
    draw.text((32,32),'MOCK - TEST PATTERN / NO AI GENERATION',fill='#204c50',font_size=24)
    return [encode(image)]*p.get('n',1),None,'mock-'+uuid.uuid4().hex

from worker import Worker
