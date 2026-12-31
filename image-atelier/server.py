import qwen_backend
import comfy_backend
from pe_jobs import PEJobs
import base64
import io
import json
import math
import os
import secrets
import sqlite3
import uuid
import httpx
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from json_routes import PrimitiveJSONRoute
from core import ROOT, CAP, ROLES, Store, Worker, prompt_for, JobConflict, JobNotFound, AssetNotFound
from persistence import now, safe_id
from imaging import normalize, png
from PIL import Image, ImageOps
from local_config import api_key
import qwen_cloud
import qwen_cloud_billing as cloud_billing
import mcp_bridge
from openai_http import OpenAICertificateError, openai_client
from upscale_jobs import UpscaleJobs
from upscale_geometry import plan as upscale_plan
from output_paths import FIELDS as OUTPUT_FIELDS,category_for_mode,LABELS as OUTPUT_LABELS
import tag_completion
import strata_client
import gpu_status

def enable_fault_diagnostics(folder):
    """Keep native failure stacks in a local log, without recording prompt values."""
    import faulthandler
    try:
        folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
        log=(folder/'native-crash.log').open('a',encoding='utf-8')
        log.write('\n=== '+now()+' PID '+str(os.getpid())+' ===\n');log.flush()
        faulthandler.enable(file=log,all_threads=True)
        return log
    except OSError:
        faulthandler.enable(all_threads=True)
        return None

def create_app(data_path=None, run_worker=True, mock_gate=None, port=18791, gpu_runner=None, qwen_runner=None, pe_runner=None, *, qwen_live=False, qwen_mcp_live=False):
    store=Store(data_path or ROOT/'data')
    if qwen_runner is not None:store.qwen_runner=Path(qwen_runner)
    token=secrets.token_urlsafe(32)
    # Only an explicit host decision can open the paid UI. No activation by a draft or POST.
    live_ui=qwen_live is True and mock_gate is None
    live_mcp=qwen_mcp_live is True and mock_gate is None
    if live_ui or live_mcp:
        store.cloud.access=lambda job: {'ui':live_ui,'mcp':live_mcp}.get(job['cloud_binding']['origin'],False)
        store.cloud.budget=lambda job:job.get('initial_reservation',0)>0

    def require_local_ui(request):
        if (request.headers.get('sec-fetch-site')!='same-origin' or
                request.headers.get('origin')!='http://'+request.headers.get('host','')):
            raise HTTPException(403,'IAのローカル画面から操作してください。')
    worker=Worker(store,mock_gate=mock_gate)
    gpu=UpscaleJobs(store,runner=gpu_runner)
    pe=PEJobs(store,runner=pe_runner)
    store.vram.bind(worker,gpu,pe)
    @asynccontextmanager
    async def lifespan(app):
        lock_file=None
        if run_worker and os.name=='nt':
            import msvcrt
            lock_file=(store.path/'instance.lock').open('a+b')
            lock_file.seek(0); lock_file.write(b'0'); lock_file.flush(); lock_file.seek(0)
            try: msvcrt.locking(lock_file.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:
                lock_file.close()
                raise RuntimeError('Image Atelierは既に起動しています。二重起動を停止しました。')
        pe.recover()
        qwen_backend.recover(store)
        try:store.recover()
        except Exception as error:worker.fault(error)
        gpu.recover()
        if run_worker:
            worker.thread.start()
            store.cloud.thread.start()
        if run_worker: gpu.thread.start();pe.thread.start()
        with mcp_bridge.local_channel() as channel:
            app.state.mcp_channel=channel
            try:
                yield
            finally:
                app.state.mcp_channel=None
        worker.stop.set()
        store.cloud.stop.set()
        pe.shutdown()
        gpu.shutdown()
        if run_worker:
            worker.thread.join()
            store.cloud.thread.join()
        store.qwen_session.unload()
        if lock_file: lock_file.close()
    app=FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
    app.router.route_class=PrimitiveJSONRoute
    app.state.store=store
    app.state.mcp_channel=None
    app.state.token=token
    app.state.worker=worker
    app.state.gpu=gpu
    app.state.pe=pe
    app.state.vram=store.vram
    app.state.test_asset_fault=False

    @app.middleware('http')
    async def local_only(request, call_next):
        host=request.headers.get('host','')
        if host not in (f'127.0.0.1:{port}',f'localhost:{port}','testserver'):
            return JSONResponse({'detail':'ループバックの正規URLから開いてください。'},status_code=403)
        origin=request.headers.get('origin')
        if origin and origin not in (f'http://127.0.0.1:{port}',f'http://localhost:{port}'):
            return JSONResponse({'detail':'別サイトからのアクセスは許可されません。'},status_code=403)
        if request.method!='GET' and not secrets.compare_digest(request.headers.get('x-atelier-token',''),token):
            return JSONResponse({'detail':'ページを再読み込みしてください。'},status_code=403)
        response=await call_next(request)
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['Cache-Control']='no-store'
        response.headers['Content-Security-Policy']="default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'"
        return response

    @app.exception_handler(JobConflict)
    async def conflict(request,e): return JSONResponse({'detail':str(e)},status_code=409)

    @app.exception_handler(JobNotFound)
    async def missing(request,e): return JSONResponse({'detail':str(e)},status_code=404)

    @app.exception_handler(AssetNotFound)
    async def missing_asset(request,e): return JSONResponse({'detail':str(e)},status_code=404)

    @app.exception_handler(sqlite3.Error)
    async def database_error(request,e):
        worker.fault(e)
        return JSONResponse({'detail':'履歴DBを読み書きできません。ワーカーを一時停止しました。'},status_code=503)

    @app.get('/api/worker/health')
    def worker_health(): return {**worker.health(),'cloud_fault':store.cloud.fault}

    @app.post('/api/worker/resume')
    def worker_resume(): return worker.resume()

    if mock_gate is not None:
        @app.post('/api/__test/mock-gate')
        async def test_gate(request:Request):
            p=await request.json()
            mock_gate.set() if p['open'] else mock_gate.clear()
            return {'open':mock_gate.is_set()}

        @app.post('/api/__test/asset-fault')
        async def test_asset_fault(request:Request):
            p=await request.json();app.state.test_asset_fault=p.get('enabled') is True
            return {'enabled':app.state.test_asset_fault}

    @app.exception_handler(ValueError)
    async def invalid(request,e): return JSONResponse({'detail':str(e)},status_code=400)

    @app.exception_handler(OSError)
    async def io_error(request,e): return JSONResponse({'detail':'ファイルの読み書きに失敗しました。保存先の権限・空き容量を確認してください。結果はPNGダウンロードでも回収できます。'},status_code=507)

    async def body(request,limit=30_000_000):
        data=bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data)>limit: raise HTTPException(413,'リクエストが大きすぎます。')
        try: return json.loads(data)
        except Exception: raise ValueError('JSONの形式が不正です。')

    @app.get('/api/bootstrap')
    def bootstrap(no_credentials:bool=False):
        try:key_set=bool(api_key()) if mock_gate is None and not no_credentials else False;config_error=None
        except ValueError:key_set=False;config_error='APIキー設定ファイルを読み込めません。ローカル設定を確認してください。'
        return {'token':token,'capabilities':CAP,'settings':store.settings(),'key_set':key_set,'config_error':config_error,'roles':ROLES,'test_mode':mock_gate is not None,'sketch_available':True}

    @app.get('/api/tag-completions')
    def tag_completions(q:str='',limit:int=12):
        return tag_completion.suggestions(q,limit)

    @app.get('/evaluation')
    def evaluation():
        report=ROOT/'output'/'live-evaluation.html'
        if not report.exists(): raise HTTPException(404,'実API評価レポートはまだありません。')
        return FileResponse(report,media_type='text/html')

    @app.post('/api/assets')
    async def upload(request:Request):
        p=await body(request)
        try: raw=base64.b64decode(p['data'].split(',')[-1],validate=True)
        except Exception: raise ValueError('画像データが不正です。')
        return store.asset(raw,p.get('name','image'),cloud_input=p.get('cloud_input') is True)

    @app.get('/api/mcp/qwen')
    def mcp_info():
        channel=app.state.mcp_channel
        if not channel:raise HTTPException(503,'MCP接続の準備中です。')
        return {'channel':channel[0],**mcp_bridge.capabilities(store,live_mcp,mock_gate is not None)}

    @app.post('/api/mcp/qwen')
    async def mcp_qwen(request:Request):
        channel=app.state.mcp_channel
        if (not channel or request.headers.get('origin') or
                not secrets.compare_digest(request.headers.get('x-atelier-mcp',''),channel[1])):
            raise HTTPException(403,'MCP専用の接続が必要です。')
        return await run_in_threadpool(mcp_bridge.handle,store,await body(request),live_mcp,mock_gate is not None)

    @app.get('/api/qwen-cloud/status')
    def cloud_status():
        return qwen_cloud.status(store.path, mock_gate is not None, live_ui=live_ui,
                                 live_mcp=live_mcp, fault=store.cloud.fault)

    @app.post('/api/qwen-cloud/connection-check')
    async def cloud_check(request: Request):
        if mock_gate is not None:
            raise ValueError('隔離試験環境では外部通信を行いません。')
        expected=await body(request,512)
        return {'message':await run_in_threadpool(qwen_cloud.check,store.path,expected,
                                                  origin='api',explicit=True)}

    @app.post('/api/connection-check')
    def connection_check():
        if mock_gate is not None:raise ValueError('隔離試験環境では外部通信を行いません。')
        key=api_key()
        if not key: raise ValueError('APIキーが未設定です。config.local.jsonを確認してください。')
        try:
            with openai_client(timeout=20, log_dir=store.path, operation='connection_check') as (client, extensions):
                response=client.get('https://api.openai.com/v1/models',headers={'Authorization':'Bearer '+key},extensions=extensions)
            if response.status_code!=200:
                raise ValueError(f'接続確認に失敗しました（HTTP {response.status_code}）。認証・権限・利用制限を確認してください。')
            available={item['id'] for item in response.json()['data']}
            return {'authenticated':True,'models':{model:model in available for model in CAP['models']},'message':'認証成功。モデル一覧の確認のみです。画像生成・編集の成功や残高は未確認です。'}
        except OpenAICertificateError as error:
            raise ValueError(str(error)) from None
        except (httpx.HTTPError,KeyError,TypeError):
            raise ValueError('接続または応答の確認に失敗しました。ネットワーク設定を確認してください。キーは表示しません。') from None

    @app.get('/api/assets/{ident}')
    def meta(ident:str):
        if mock_gate is not None and app.state.test_asset_fault:raise HTTPException(503,'試験用の一時的な画像取得障害です。')
        return store.describe(ident)

    @app.get('/api/assets/{ident}/image')
    def image(ident:str,animation:bool=False):
        path,extension=store.output_file(ident) if animation else (store.file(ident),'png')
        return FileResponse(path,media_type=f'image/{extension}')

    @app.get('/api/assets/{ident}/download')
    def download(ident:str):
        path,extension=store.output_file(ident)
        return FileResponse(path,media_type=f'image/{extension}',filename=f'atelier_{ident}.{extension}')

    @app.get('/api/assets/{ident}/original')
    def original(ident:str):
        store.meta(ident)
        return FileResponse(store.path/'assets'/ident/'original.bin',media_type='application/octet-stream',filename=f'original_{ident}.bin')

    @app.post('/api/crop')
    async def crop(request:Request):
        p=await body(request); image=normalize(store.file(p['id']).read_bytes())
        x,y,w,h=[round(float(p[k])) for k in ('x','y','w','h')]
        if min(x,y)<0 or min(w,h)<=0 or x+w>image.width or y+h>image.height: raise ValueError('切り出し範囲が元画像の外です。')
        return store.asset(png(image.crop((x,y,x+w,y+h))),'顔の切り出し',p['id'],'crop')

    @app.post('/api/resize')
    async def resize(request:Request):
        p=await body(request); image=normalize(store.file(p['id']).read_bytes())
        w,h=int(p['width']),int(p['height'])
        if min(w,h)<=0 or w*h>40_000_000: raise ValueError('調整後の寸法が不正です。')
        if p['method']=='resize': result=image.resize((w,h),Image.Resampling.LANCZOS)
        elif p['method']=='crop':
            if w>image.width or h>image.height: raise ValueError('切り抜き寸法が画像を超えています。')
            x=(image.width-w)//2; y=(image.height-h)//2; result=image.crop((x,y,x+w,y+h))
        elif p['method']=='pad':
            if w<image.width or h<image.height: raise ValueError('余白追加では元画像より大きい寸法を指定してください。')
            result=Image.new('RGBA',(w,h),(0,0,0,0)); result.paste(image,((w-image.width)//2,(h-image.height)//2))
        else: raise ValueError('調整方法が不正です。')
        context=p.get('context')
        if context is not None:
            from core import canonical_input
            context=canonical_input(context)
        details={'source_size':[image.width,image.height]}
        if p['method']=='crop':details.update(x=x,y=y)
        if p['method']=='pad':details.update(x=(w-image.width)//2,y=(h-image.height)//2,color=[0,0,0,0])
        return store.asset(png(result),'明示的な寸法調整',p['id'],'adjusted',operation={
            'method':p['method'],'requested':[w,h],'details':details,'created':now(),'legacy':False,'context':context})

    @app.get('/api/local-edits')
    def local_edits():return store.local_edits()

    @app.post('/api/prompt')
    async def prompt(request:Request): return {'prompt':prompt_for(await body(request))}

    @app.get('/api/pe/config')
    def pe_config():return pe.config()

    @app.post('/api/pe/config')
    async def pe_configure(request:Request):return pe.configure(await body(request))

    @app.post('/api/pe/jobs')
    async def pe_submit(request:Request):
        if mock_gate is not None and pe_runner is None:raise HTTPException(403,'このテスト環境では補強を実行できません。')
        store.vram.busy_guard()
        return pe.submit(await body(request))

    @app.get('/api/pe/jobs/{ident}')
    def pe_get(ident:str):return pe.get(ident)

    @app.post('/api/pe/jobs/{ident}/cancel')
    def pe_cancel(ident:str):return pe.cancel(ident)

    @app.post('/api/comfy/session')
    @app.post('/api/qwen/session')
    async def qwen_selection(request:Request):
        p=await body(request);selected=p.get('selected');keep=p.get('keep',False)
        if type(selected) is not bool or type(keep) is not bool:raise ValueError('保持設定が不正です。')
        store.qwen_session.selected=False
        try:return await run_in_threadpool(comfy_backend.select_session,store,selected,keep)
        except httpx.HTTPError:raise ValueError('ComfyUIへモデル解放を要求できません。ComfyUIの起動・接続を確認してください。')

    @app.get('/api/comfy/config')
    @app.get('/api/qwen/config')
    def qwen_config(model:str=comfy_backend.DEFAULT_MODEL):return comfy_backend.configuration(store,model)

    @app.post('/api/comfy/config')
    @app.post('/api/qwen/config')
    async def qwen_configure(request:Request):return comfy_backend.configure(store,await body(request))

    @app.post('/api/comfy/check')
    async def comfy_check(request:Request):
        p=await body(request)
        return await run_in_threadpool(comfy_backend.check,store,p.get('model',comfy_backend.DEFAULT_MODEL),p.get('url'))

    @app.post('/api/comfy/recover')
    async def comfy_recover():return await run_in_threadpool(comfy_backend.recover,store,worker)

    @app.get('/api/vram/status')
    async def vram_status():return await run_in_threadpool(store.vram.status)

    @app.post('/api/vram/acquire')
    def vram_acquire():return store.vram.start('acquire')

    @app.post('/api/vram/release')
    def vram_release():return store.vram.start('release')

    @app.get('/api/upscale/config')
    def upscale_config():return gpu.public_config()

    @app.post('/api/upscale/config')
    async def upscale_configure(request:Request):return gpu.configure(await body(request))

    @app.post('/api/upscale/plan')
    async def upscale_preview(request:Request):
        p=await body(request);source=store.meta(p['source_id'])
        return upscale_plan(source['width'],source['height'],p.get('options',{}))

    @app.get('/api/upscale/jobs')
    def upscale_jobs():return [gpu.public(j) for j in gpu.jobs()]

    @app.get('/api/upscale/jobs/{ident}')
    def upscale_job(ident:str):return gpu.public(gpu.get(ident))

    @app.post('/api/upscale/jobs')
    async def upscale_submit(request:Request):
        store.vram.busy_guard()
        return await run_in_threadpool(gpu.submit,await body(request))

    @app.post('/api/upscale/jobs/{ident}/cancel')
    def upscale_cancel(ident:str):return gpu.cancel(ident)

    @app.post('/api/upscale/jobs/{ident}/save')
    def upscale_save(ident:str):return gpu.retry_save(ident)

    @app.post('/api/qwen-cloud/preview')
    async def cloud_preview(request:Request):
        data=await body(request)
        if not isinstance(data,dict):
            raise ValueError('送信条件の形式を確認してください。')
        origin='ui' if request.headers.get('origin') else 'api'
        prepared=await run_in_threadpool(store.cloud.preview,data,origin)
        if 'image_index' in data:
            return Response(prepared.preview(data['image_index']),media_type='image/png',
                            headers={'X-Atelier-Fingerprint':prepared.fingerprint})
        warning=None
        try:
            cloud_billing.check_budget(store,qwen_cloud.PROVIDER,prepared.manifest['quote']['amount'])
        except ValueError as error:
            warning=str(error)
        return {**prepared.manifest,'fingerprint':prepared.fingerprint,'thumbnails':prepared.thumbnails,
                'budget_warning':warning}

    @app.post('/api/jobs')
    async def submit(request:Request):
        p=await body(request)
        try: uuid.UUID(p['id'])
        except Exception: raise ValueError('ジョブIDが不正です。')
        if worker.health()['state']=='fault':raise HTTPException(503,'ワーカー障害中です。復旧後に登録を確認してください。')
        if mock_gate is not None and p.get('provider')!='mock' and not (p.get('provider') in ('qwen','comfyui') and qwen_runner is not None):raise HTTPException(403,'テスト環境はモックのみです。')
        if p.get('model') in comfy_backend.MODELS and store.vram.config()['enabled']:await run_in_threadpool(store.vram.status)
        # Both local clients have the same privileges. MCP cannot be asserted in JSON.
        origin='ui' if request.headers.get('origin') else 'api'
        if p.get('model')==qwen_cloud.MODEL:
            if p.get('provider')==qwen_cloud.PROVIDER and ('origin' in p or 'cloud_binding' in p):
                raise HTTPException(403,'依頼元は指定できません。')
            if store.cloud.fault:raise HTTPException(503,'Qwenのワーカーを確認してください。')
            if p.get('provider')==qwen_cloud.PROVIDER and live_ui:
                require_local_ui(request)
                job=await run_in_threadpool(store.cloud.register,p,origin='ui',confirmation=p.get('confirmation'))
            elif p.get('provider')=='mock' and 'confirmation' in p:
                job=await run_in_threadpool(store.cloud.register,p,origin=origin,confirmation=p['confirmation'])
            else:
                job=await run_in_threadpool(store.submit,p,origin=origin)
        else:
            job=store.submit(p,origin=origin)
        return expose_job(job) if 'cloud_binding' in job else job

    def expose_job(job):
        if job.get('cloud_async'):
            return store.cloud.public(job)
        return {**{k:v for k,v in job.items() if k not in ('local_machine','cloud_binding','task_id')},'recovery':store.stored_response(job['id']) is not None or (job['params']['provider']=='qwen' and qwen_backend.available(store,job))}

    def check_job_origin(request,job):
        if job.get('cloud_binding',{}).get('origin')=='mcp':
            require_local_ui(request)

    @app.get('/api/jobs')
    def jobs(since:str|None=None):
        # Existing clients (including MCP) expect the unfiltered list.
        if since is None:return [expose_job(job) for job in store.jobs()]
        cursor,reset,rows=store.job_changes(since)
        return {'cursor':cursor,'reset':reset,'jobs':[expose_job(job) for job in rows]}

    @app.get('/api/jobs/{ident}')
    def job(ident:str):
        safe_id(ident)
        return expose_job(store.job(ident))

    @app.get('/api/jobs/{ident}/recovery')
    def recovery(ident:str):
        safe_id(ident)
        if store.job(ident).get('cloud_async'):raise ValueError('Qwenの保存済み画像はローカル再処理で回収してください。')
        file=store.response_file(ident)
        if file is None:raise ValueError('回収用の応答記録がありません。')
        return FileResponse(file,media_type='application/octet-stream',filename='response_'+ident+'.json')

    @app.get('/api/jobs/{ident}/error-response')
    def error_response(ident:str):
        safe_id(ident)
        if store.job(ident).get('cloud_async'):raise HTTPException(404,'Qwenの生応答は保存しません。')
        file=store.error_response_file(ident)
        if file is None:raise HTTPException(404,'保存済みのHTTPエラー応答がありません。')
        return FileResponse(file,media_type='application/octet-stream',filename='http_error_'+ident+'.bin')

    @app.post('/api/jobs/{ident}/reprocess')
    def reprocess(ident:str,request:Request):
        safe_id(ident)
        existing=store.job(ident)
        check_job_origin(request,existing)
        if existing.get('cloud_async'):
            return expose_job(store.cloud.action(ident,'reprocess'))
        if worker.current is not None:raise HTTPException(409,'実行中の処理が完了してから再処理してください。')
        job=worker.reprocess(ident)
        return expose_job(job) if 'cloud_binding' in job else job

    @app.post('/api/jobs/{ident}/cloud-resume')
    def cloud_resume(ident:str,request:Request):
        safe_id(ident)
        check_job_origin(request,store.job(ident))
        return expose_job(store.cloud.action(ident,'resume'))

    @app.post('/api/jobs/{ident}/cancel')
    def cancel(ident:str,request:Request):
        existing=store.job(ident)
        check_job_origin(request,existing)
        if existing.get('cloud_async'):
            return expose_job(store.cloud.action(ident,'cancel'))
        if existing.get('local_machine',{}).get('backend')=='comfyui':return expose_job(comfy_backend.cancel(store,ident))
        if existing['params']['provider']=='qwen':return expose_job(qwen_backend.cancel(store,ident))
        job=store.update_queued(ident,{'status':'cancelled','reserved':0,'message':'待機取消'})
        if job is None:raise ValueError('取消できるのは待機中だけです。送信済み処理の課金は取り消せません。')
        return expose_job(job) if 'cloud_binding' in job else job

    @app.post('/api/output-folder/open')
    async def open_output_folder(request:Request):
        if os.name!='nt':raise HTTPException(400,'フォルダーを開く操作はWindowsで利用できます。')
        p=await body(request)
        category=store.output_category(p['id']) if p.get('id') else category_for_mode(p.get('mode','polish'))
        folder=store.output_folder(category).resolve()
        try:
            folder.mkdir(parents=True,exist_ok=True)
            os.startfile(str(folder),'explore')
        except OSError:
            raise HTTPException(400,'保存先フォルダーを開けません。設定の保存先とアクセス権を確認してください。') from None
        return {'path':str(folder),'category':category}

    @app.post('/api/export')
    async def export(request:Request): return {'path':store.export((await body(request))['id'])}

    @app.get('/api/usage-summary')
    def usage():return cloud_billing.report(store.jobs(),store.settings())

    @app.post('/api/qwen-cloud/settlements')
    def settlements(request:Request):
        require_local_ui(request)
        return [{**cloud_billing.record(j),'can_resume':store.cloud.public(j)['can_resume']}
                for j in store.jobs() if cloud_billing.eligible(j)]

    @app.post('/api/qwen-cloud/settlements/{ident}')
    async def settle_job(ident:str,request:Request):
        require_local_ui(request)
        return await run_in_threadpool(cloud_billing.resolve,store,ident,await body(request,4096))

    @app.post('/api/settings')
    async def settings(request:Request):
        p=await body(request)
        current=store.settings()
        config={'limit_mode':p.get('limit_mode','notify'),'budget_period':p.get('budget_period','day'),'output':str(p.get('output',current['output'])),'budget':float(p['budget']),'reservation':float(p['reservation']),'live':p['live'] is True}
        config['cloud_limits']=cloud_billing.limits(p.get('cloud_limits',current['cloud_limits']))
        if config['cloud_limits']['total']['mode']=='stop' and config['reservation']<=0:
            raise ValueError('合計予算で停止する場合はOpenAIの仮計上額を指定してください。')
        for key in OUTPUT_FIELDS.values():
            # Older clients still send just output; apply that common path to all categories.
            fallback=config['output'] if 'output' in p and not any(k in p for k in OUTPUT_FIELDS.values()) else current[key]
            config[key]=str(p.get(key,fallback))
        config['strata']=strata_client.validate_settings(p.get('strata',current['strata']))
        store.vram.settings_guard(config['strata'])
        if config['strata']['enabled']:
            devices=await run_in_threadpool(gpu_status.inventory)
            selected=next((g for g in devices if not config['strata']['gpu_uuid'] or g['uuid']==config['strata']['gpu_uuid']),None) if len(devices)==1 else None
            if selected and strata_client.target_mib(config['strata'])>selected['total_mib']:raise ValueError('目標空きVRAMが対象GPUの容量を超えています。')
        if any(not math.isfinite(config[k]) or config[k]<0 for k in ('budget','reservation')): raise ValueError('予算は0以上の数値で指定してください。')
        if config['limit_mode'] not in ('off','notify','stop') or config['budget_period'] not in ('day','month','all'):raise ValueError('料金管理の設定が不正です。')
        if config['limit_mode']=='stop' and (config['budget']<=0 or config['reservation']<=0):raise ValueError('停止上限と1枚の仮計上額は0より大きい値を指定してください。')
        if not Path(config['output']).is_absolute(): raise ValueError('保存先は絶対パスで指定してください。')
        for category,key in OUTPUT_FIELDS.items():
            if not Path(config[key]).is_absolute():raise ValueError(OUTPUT_LABELS[category]+'の保存先は絶対パスで指定してください。')
        store.set_settings(config); return config

    @app.get('/api/presets')
    def presets():
        with store.lock:
            row=store.db.execute("SELECT body FROM settings WHERE id='presets'").fetchone()
        return json.loads(row[0]) if row else []

    @app.post('/api/presets')
    async def save_preset(request:Request):
        p=await body(request)
        item={'name':str(p['name'])[:100], 'keep':str(p['keep'])[:32000], 'refs':p['refs']}
        if not item['name'].strip(): raise ValueError('プリセット名を入力してください。')
        for ref in item['refs']:
            store.meta(ref['id'])
            if ref['role'] not in ROLES: raise ValueError('資料の役割が不正です。')
        with store.lock:
            items=[x for x in presets() if x['name']!=item['name']]+[item]
            store.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('presets',json.dumps(items)))
            store.db.commit()
        return items

    if (ROOT/'dist').exists(): app.mount('/',StaticFiles(directory=ROOT/'dist',html=True),name='ui')
    return app

if __name__=='__main__':
    native_crash_log=enable_fault_diagnostics(ROOT/'data')
    import uvicorn
    uvicorn.run(create_app(qwen_live=True,qwen_mcp_live=True),host='127.0.0.1',port=18791,access_log=False)
