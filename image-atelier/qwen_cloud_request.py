"""The preview, confirmation hash and HTTP request share the same sanitized pixels."""
import base64
from dataclasses import dataclass, field
import hashlib
import io
import json
import re
import threading

from PIL import Image

import qwen_cloud as cloud
from imaging import normalize, mask_image, edit_guide
from qwen_cloud_billing import quote
from persistence import safe_id

# IA memory guard, not a claim about a provider's upload limit.
BODY_LIMIT = 32 * 1024 * 1024
_preparing = threading.BoundedSemaphore(1)
OPTIONS = ('n', 'seed', 'prompt_extend', 'prompt_extend_mode', 'enable_thinking',
           'consistent_edit', 'force_rgba', 'watermark')


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(',', ':')).encode('utf-8')


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def clean_png(raw,background=None,*,guide_mask=None):
    # Apply EXIF orientation and transform to sRGB before dropping all containers.
    image = normalize(raw)
    if guide_mask is not None:
        image = edit_guide(image,guide_mask)
    if background:
        base=Image.new('RGB',image.size,background)
        base.paste(image,mask=image.getchannel('A'))
        image=base
    elif image.getchannel('A').getextrema() == (255, 255):
        image = image.convert('RGB')
    image.info.clear()
    out = io.BytesIO()
    image.save(out, format='PNG')
    return out.getvalue(), image.size, image.mode


@dataclass(frozen=True)
class Prepared:
    params: dict
    body: bytes = field(repr=False)
    manifest: dict
    fingerprint: str
    thumbnails: tuple = field(default=(),repr=False)

    def preview(self, index):
        if type(index) is not int or not 0 <= index < len(self.manifest['images']):
            raise ValueError('送信画像番号が不正です。')
        items = json.loads(self.body)['input']['messages'][0]['content']
        return base64.b64decode(items[index]['image'].split(',',1)[1], validate=True)


def prepare(store, raw, binding, *, service_limit=None):
    with _preparing:
        return _prepare(store, raw, binding, service_limit=service_limit)


def _prepare(store, raw, binding, *, service_limit=None):
    from core import canonical_input, input_references, ROLES
    if raw.get('model') != cloud.MODEL or raw.get('provider') not in ('mock',cloud.PROVIDER):
        raise ValueError('Qwenのモデルと接続方式を確認してください。')
    if (raw['provider']=='mock') != (binding['mode']=='mock'):
        raise ValueError('登録時の実行モードが一致しません。')
    if raw.get('format','png')!='png' or raw.get('mode','polish') not in ('generate','polish','inpaint'):
        raise ValueError('Qwenのモードと出力形式を確認してください。')
    try:
        p = canonical_input(raw)
        if (not isinstance(p['prompt'],str) or not p['prompt'].strip() or len(p['prompt'])>32000
                or not 0 <= p['feather'] <= 100):
            raise ValueError('指示文または境界ぼかしが不正です。')
        if type(p['composite']) is not bool or type(raw.get('auto_size',False)) is not bool:
            raise ValueError('合成または自動サイズの指定が不正です。')
        p['auto_size'] = raw.get('auto_size',False)
        if raw.get('workspace_refs'):
            hidden=raw['workspace_refs']
            if (not isinstance(hidden,list) or len(hidden)>10 or p['refs']
                    or not all(isinstance(r,dict) and r.get('role') in ROLES and
                               isinstance(r.get('person',''),str) for r in hidden)):
                raise ValueError('作業欄の参照資料を確認してください。')
            p['workspace_refs']=[dict(id=safe_id(r['id']),role=r['role'],person=r.get('person','')) for r in hidden]
        if 'experimental_multi' in raw:
            if type(raw['experimental_multi']) is not bool:
                raise ValueError('複数画像の継続編集は明示的に選択してください。')
            if raw['experimental_multi']:
                p['experimental_multi']=True
        if 'rgb_background' in raw:
            color=raw['rgb_background']
            if not p['consistent_edit'] or not isinstance(color,str) or not re.fullmatch('#[0-9A-Fa-f]{6}',color):
                raise ValueError('継続編集用の背景色を確認してください。')
            p['rgb_background']=color
        if p['auto_size']:
            # Inactive dimensions must not affect the fingerprint or allocate an unbounded mock image.
            p['width'],p['height']=1024,1024
        inputs = []
        if p['mode'] != 'generate':
            inputs.append((safe_id(p['target']),'target'))
        else:
            p['target'] = None
        if p.get('guide_from_mask'):
            # Generate in memory from the same immutable input. Never persist previews as assets.
            inputs.append((p['target'],'guide'))
        elif raw.get('guide_id') is not None:
            if p['mode']!='inpaint':
                raise ValueError('ガイドは部分修正で指定してください。')
            p['guide_id'] = safe_id(raw['guide_id'])
            inputs.append((p['guide_id'],'guide'))
        for ref in input_references(p):
            if ref['role'] not in ROLES or not isinstance(ref['person'],str):
                raise ValueError('資料の役割が不正です。')
            inputs.append((safe_id(ref['id']),ref['role']))
    except (TypeError, KeyError, AttributeError, IndexError):
        raise ValueError('Qwen送信条件の形式を確認してください。') from None
    if len(inputs)>cloud.LIMITS['max_images']:
        raise ValueError('編集対象とガイドを含め、送信画像は10枚までです。')
    if p.get('experimental_multi') and (not p['consistent_edit'] or len(inputs)<2):
        raise ValueError('試験的な複数画像編集には基準画像と資料またはガイドが必要です。')
    if p['consistent_edit'] and len(inputs)!=1 and not p.get('experimental_multi'):
        raise ValueError('厳密な継続編集は基準RGB画像1枚です。通常編集か試験的な複数画像編集を選択してください。')
    selection=None
    if p['mode']=='inpaint':
        meta=store.meta(p['target'])
        size=(meta['width'],meta['height'])
        if p.get('guide_id'):
            guide=store.meta(p['guide_id'])
            if (guide['width'],guide['height'])!=size:
                raise ValueError('ガイドと編集対象の寸法を合わせてください。')
        if any(not 0 < s['width'] <= 1000 for s in p['strokes']):
            raise ValueError('ブラシ径が不正です。')
        selection=mask_image(size,p['strokes'])
        if not selection.getbbox():
            raise ValueError('編集範囲を指定してください。')
        if p['composite'] and (p['auto_size'] or size!=(p['width'],p['height'])):
            raise ValueError('局所合成には元画像と同じ固定寸法が必要です。')
    if service_limit is not None and (type(service_limit) is not int or service_limit<=0):
        raise ValueError('接続先の容量設定を確認してください。')
    limit=min(BODY_LIMIT,service_limit or BODY_LIMIT)
    options={k:p[k] for k in OPTIONS if k in p}
    if not p['auto_size']:
        options['size']=f"{p['width']}*{p['height']}"
    # Assemble the final UTF-8 bytes incrementally. Never hold ten inflated PNGs at once.
    body=io.BytesIO()
    def append(data):
        if body.tell()+len(data)>limit:
            raise ValueError(f'送信JSONが上限（{limit:,}バイト）を超えます。画像の縮小・再変換か資料の削減を選んでください。')
        body.write(data)
    append(b'{"input":{"messages":[{"content":[')
    images=[]
    thumbnails=[]
    for ident,role in inputs:
        meta=store.meta(ident)
        w,h=meta['width'],meta['height']
        if max(w,h)>8000 or max(w,h)>10*min(w,h):
            raise ValueError(f'画像{len(images)+1}は各辺8,000px以下、長短辺比10以下に調整してください。')
        source=store.file(ident).read_bytes()
        derived=role=='guide' and p.get('guide_from_mask')
        if derived:
            data,(width,height),mode=clean_png(source,p.get('rgb_background'),guide_mask=selection)
        elif p.get('rgb_background'):
            data,(width,height),mode=clean_png(source,p['rgb_background'])
        else:
            data,(width,height),mode=clean_png(source)
        del source
        if (width,height)!=(w,h) or (p['consistent_edit'] and mode!='RGB'):
            raise ValueError('入力画像の寸法または透過を確認してください。透過がある場合は背景色を選び、RGB変換を確認してください。')
        if len(data)>cloud.LIMITS['max_file_bytes']:
            raise ValueError(f'画像{len(images)+1}が変換後10MBを超えます。縮小・再変換してください。')
        item=dict(id=ident,role=role,sha256=digest(data),bytes=len(data),width=w,height=h,mode=mode)
        if derived:
            item.update(id=None,source_id=ident,derived=True)
        images.append(item)
        if raw.get('thumbnails') is True:
            with Image.open(io.BytesIO(data)) as thumb:
                edge=640 if role=='guide' else 150
                thumb.thumbnail((edge,edge), Image.Resampling.LANCZOS)
                out=io.BytesIO()
                thumb.save(out,format='PNG')
                thumbnails.append('data:image/png;base64,'+base64.b64encode(out.getvalue()).decode('ascii'))
        append(b'{"image":"data:image/png;base64,')
        append(base64.b64encode(data))
        append(b'"},')
        del data
    append(encode({'text':p['prompt']}))
    append(b'],"role":"user"}]},"model":')
    append(encode(cloud.MODEL))
    append(b',"parameters":')
    append(encode(options))
    append(b'}')
    payload=body.getvalue()
    p['input_ids']=[item['id'] for item in images if item['id'] is not None]
    manifest=dict(images=images,bytes=len(payload),ia_limit=BODY_LIMIT,service_limit=service_limit,
                  sha256=digest(payload),input_count=len(images),output_count=p['n'])
    identity={k:binding[k] for k in ('mode','origin','connection','permission_epoch')}
    if binding['origin']=='mcp':
        identity['chat']=binding['chat']
    connection=binding['connection']
    if connection:
        profile=cloud.Profile(name=binding.get('profile_name','default'),**{k:v for k,v in connection.items() if k!='host'})
    else:
        profile=None
    manifest['quote']=quote(profile,manifest,p)
    fingerprint=digest(encode([identity,p,manifest]))
    return Prepared(p,payload,manifest,fingerprint,tuple(thumbnails))
