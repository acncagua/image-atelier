"""Chat-bound Qwen workflow. The bridge never handles a provider credential."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

import httpx

from toolspec import QWEN_MODEL, QWEN_FIELDS
from atelier import AtelierError, summary

MODES = ('qwen_mock','qwen_live')
REPLAY = ('mode','target','refs','prompt','change','keep','strokes','composite','feather',
          'width','height','n','format',*QWEN_FIELDS)


def mode(ia):
    return 'qwen_live' if ia.provider=='openai' else 'qwen_mock'


def require_chat(ia):
    if not ia.history or not ia.history.chat:
        raise AtelierError('Qwenには会話識別情報が必要です。この会話を識別できないため操作を停止しました。')
    return ia.history.chat


def check_link(ia,job_id):
    require_chat(ia)
    entry=ia.history.link(job_id)
    if ia.history.relation(entry)!='same_chat' or entry.get('kind')!=mode(ia):
        raise AtelierError('この会話・実行モードのQwenジョブだけを使用できます。')
    return entry


async def discovery(ia):
    info=await ia.api('mcp/qwen',allow_missing=True)
    if not info:
        return None,None
    channel=info.pop('channel',None)
    if not isinstance(channel,str) or not re.fullmatch(r'ia-mcp-[a-z0-9_]{8}',channel):
        raise AtelierError('IAのローカル接続を確認できません。')
    info['ready']=bool(ia.history and ia.history.chat and info['worker']=='running'
                       and (ia.provider=='mock' or info['enabled']))
    info['recovery_enabled']=bool(info['recovery_enabled'] and ia.provider=='openai')
    info['mode']='mock' if ia.provider=='mock' else 'live'
    info['requires_confirmation']=True
    return info,channel


async def call(ia,action,**payload):
    chat=require_chat(ia)
    info,channel=await discovery(ia)
    if not info:
        raise AtelierError('このIAはQwenのMCP連携に未対応です。')
    try:
        ticket=(Path(tempfile.gettempdir())/channel/'channel').read_text(encoding='utf-8')
    except OSError:
        raise AtelierError('同じPC・同じユーザーのIAとMCPを起動してください。') from None
    if not re.fullmatch('[0-9a-f]{64}',ticket):
        raise AtelierError('IAのローカル接続を確認できません。')
    boot=await ia.api('bootstrap?no_credentials=true')
    return await ia.api('mcp/qwen',token=boot['token'],bridge=ticket,
                        body=dict(payload,action=action,chat=chat,live=ia.provider=='openai'),
                        allow_missing=action=='read')


async def job(ia,ident):
    check_link(ia,ident)
    return await call(ia,'read',job_id=ident)


async def action(ia,job_id,operation):
    check_link(ia,job_id)
    return summary(await call(ia,operation,job_id=job_id))


def signature(tool,args):
    # File URLs can expire or rotate. Bind to the attachment IDs instead.
    data={k:v for k,v in args.items() if k not in ('confirmation','request_id')}
    if 'target' in data:
        data['target']=data['target']['file_id']
    if 'references' in data:
        data['references']=[f['file_id'] for f in data['references']]
    raw=json.dumps([tool,data],sort_keys=True,ensure_ascii=False,allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def read_preview(history,job_id):
    path=history.directory/'qwen-previews'/(uuid.UUID(job_id).hex+'.json')
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None


def save_preview(history,job_id,record):
    folder=history.directory/'qwen-previews'
    folder.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as temporary:
        source=Path(temporary)/'preview.json'
        source.write_text(json.dumps(record),encoding='utf-8')
        try:
            os.link(source,folder/(uuid.UUID(job_id).hex+'.json'))
        except FileExistsError:
            if read_preview(history,job_id)!=record:
                raise AtelierError('見積条件が変わりました。新しいrequest_idで見積もりを取り直してください。') from None


async def prepare(ia,tool,args,boot,cached):
    source_id=args.get('source_job_id')
    if source_id:
        check_link(ia,source_id)
        source=await ia.job(source_id)
        if source['status']!='completed':
            raise AtelierError('完了したQwenジョブを再生成元に指定してください。')
        p={k:source['params'][k] for k in REPLAY if k in source['params']}
        if 'prompt' in args:
            p.update(prompt=args['prompt'],change=args['prompt'],keep='')
    else:
        edit=tool=='ia_edit'
        if edit and (('target' in args)==('target_id' in args)):
            raise AtelierError('targetまたはtarget_idを1つ指定してください。')
        if not args['prompt'].strip():
            raise AtelierError('指示文を入力してください。')
        strokes=args.get('strokes',[])
        p=dict(mode=('inpaint' if strokes else 'polish') if edit else 'generate',prompt=args['prompt'],
               change=args['prompt'],strokes=strokes,composite=args.get('composite',False),
               feather=args.get('feather',0),width=1920,height=1088,n=1,format='png')
        if (p['composite'] and not strokes) or (p['feather'] and not p['composite']):
            raise AtelierError('局所合成と境界ぼかしの条件を確認してください。')
        files=args.get('references',[])
        ids=args.get('reference_ids',[])
        count=len(files)+len(ids)
        roles=args.get('reference_roles',['reference']*count)
        people=args.get('reference_people',['']*count)
        if len(roles)!=count or len(people)!=count or count+edit+bool(args.get('guide_from_mask'))>10:
            raise AtelierError('元画像・ガイド・資料は合計10枚までです。役割と人物は資料ごとに指定してください。')
        await ia.history.check_images(ia,args,strict=True)
        if ia.provider=='mock' and (files or 'target' in args):
            raise AtelierError('Qwenモックは外部添付を取得しません。同じ会話の画像IDを使用してください。')
        if edit:
            p['target']=(cached['target'] if cached else
                         args.get('target_id') or await ia.upload(args['target'],boot,None,cloud=True))
            if 'width' not in args and not args.get('auto_size'):
                meta=await ia.api('assets/'+p['target'])
                p.update(width=meta['width'],height=meta['height'])
        images=(cached['images'] if cached else
                [await ia.upload(file,boot,None,cloud=True) for file in files]+ids)
        p['refs']=[dict(id=i,role=r,person=s) for i,r,s in zip(images,roles,people,strict=True)]
    if ('width' in args)!=('height' in args) or ('width' in args and args.get('auto_size')):
        raise AtelierError('幅と高さの組か、自動サイズを指定してください。')
    if 'width' in args:
        p['auto_size']=False
    if 'seed' in args and args['seed'] is None:
        p.pop('seed',None)
    for key in ('width','height','n',*QWEN_FIELDS):
        if key in args and args[key] is not None:
            p[key]=args[key]
    if p.get('consistent_edit') and p.get('force_rgba'):
        raise AtelierError('継続編集とRGBA強制出力は併用できません。')
    if not p.get('consistent_edit'):
        if 'rgb_background' in args or args.get('experimental_multi'):
            raise AtelierError('RGB背景色と複数画像での継続指定は継続編集専用です。')
        p.pop('rgb_background',None)
        p.pop('experimental_multi',None)
    p.update(provider='mock' if ia.provider=='mock' else 'qwen_cloud',model=QWEN_MODEL)
    return p


async def submit(ia,tool,args):
    chat=require_chat(ia)
    if args.get('allow_other_chat') or args.get('format','png')!='png' or {'complexity','quality'} & args.keys():
        raise AtelierError('Qwenは同じ会話のPNG出力専用です。GPT Image用の設定は指定できません。')
    if args.get('confirmation') and not args.get('request_id'):
        raise AtelierError('見積もり時のrequest_idが必要です。')
    request=args.get('request_id') or uuid.uuid4().hex
    ident=str(uuid.uuid5(uuid.NAMESPACE_URL,'image-atelier-mcp:'+request))
    digest=signature(tool,args)
    cached=read_preview(ia.history,ident)
    if args.get('confirmation') and (not cached or args['confirmation']!=cached['confirmation']):
        raise AtelierError('この会話で見積もりを取得してください。')
    if cached and (cached['chat']!=chat or cached['kind']!=mode(ia) or cached['digest']!=digest):
        raise AtelierError('同じrequest_idの会話・実行モード・入力条件が一致しません。')
    link=ia.history.link(ident)
    if link:
        check_link(ia,ident)
        if not cached:
            raise AtelierError('見積記録を確認できません。状態だけを照会してください。')
        previous=await job(ia,ident)
        if previous:
            return {**summary(previous),'request_id':request,'existing':True}
    info,_=await discovery(ia)
    if not info or not info['ready']:
        raise AtelierError('Qwenの実行条件が揃っていません。IAの許可・プロファイル・MCPのモードを確認してください。')
    boot=await ia.api('bootstrap?no_credentials=true')
    try:
        async with asyncio.timeout(75):
            p=await prepare(ia,tool,args,boot,cached)
    except TimeoutError:
        raise AtelierError('添付の準備が時間切れになりました。未送信です。') from None
    p['id']=ident
    data=dict(params=p,source_job_id=args.get('source_job_id'))
    if not args.get('confirmation'):
        preview=await call(ia,'preview',**data)
        save_preview(ia.history,ident,dict(chat=chat,kind=mode(ia),digest=digest,
                     target=p.get('target'),images=[r['id'] for r in p['refs']],confirmation=preview['confirmation']))
        return {**preview,'request_id':request,'model':QWEN_MODEL,'provider':p['provider'],
                'status':'preview','submitted':False,'message':'見積もりのみ。確認後に同じ入力とrequest_idにconfirmationを付けて登録してください。'}
    ia.history.reserve(ident,args.get('source_job_id'),None,kind=mode(ia),private=True)
    try:
        created=await call(ia,'register',confirmation=args['confirmation'],**data)
    except (httpx.HTTPError, ValueError):
        raise AtelierError(f'受付結果が不明です。job_id={ident} を照会してください。自動再送しません。') from None
    return {**summary(created),'request_id':request}
