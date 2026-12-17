"""ComfyUI LoRA discovery, validation and ordered workflow wiring."""
import math

MAX_LORAS=8

def validate(values,family):
    if not isinstance(values,list) or len(values)>MAX_LORAS:
        raise ValueError('LoRAは8個以下のリストで指定してください。')
    if values and family not in ('qwen','anima','sdxl'):
        raise ValueError('LoRAはQwen Image 2.1、Anima、SDXLに対応しています。')
    for item in values:
        if not isinstance(item,dict) or not isinstance(item.get('name'),str) or not item['name'].strip() or len(item['name'])>1024:
            raise ValueError('LoRAファイルを選択してください。')
        for key in ('strength_model','strength_clip'):
            value=item.get(key)
            if type(value) not in (int,float) or not math.isfinite(value) or not -2<=value<=2:
                raise ValueError('LoRAの強度は-2〜2で指定してください。')
        if family!='sdxl' and item['strength_clip']!=0:
            raise ValueError('モデルのみにLoRAを適用する場合は、CLIP強度を0にしてください。')

def choices(info,node,key):
    entry=info.get(node,{}).get('input',{}).get('required',{}).get(key,[])
    if entry and isinstance(entry[0],(list,tuple)):return list(entry[0])
    if len(entry)>1 and entry[0]=='COMBO' and isinstance(entry[1],dict):return entry[1].get('options',[])
    return []

def inspect(info,family):
    node='LoraLoader' if family=='sdxl' else 'LoraLoaderModelOnly'
    return {'loras':choices(info,node,'lora_name'),'lora_available':node in info}

def validate_available(available,p,family):
    values=p.get('loras',[])
    validate(values,family)
    if not values:return
    if not available.get('lora_available'):raise ValueError('LoRAローダーがありません。ComfyUIを更新してください。')
    for item in values:
        if item['name'] not in available.get('loras',[]):
            raise ValueError('LoRAがComfyUIにありません。一覧を再取得してください: '+item['name'])

def apply(graph,values,model,clip=None,prefix='lora'):
    for index,item in enumerate(values):
        key=f'{prefix}_{index}'
        inputs={'model':model,'lora_name':item['name'],'strength_model':item['strength_model']}
        if clip is None:kind='LoraLoaderModelOnly'
        else:
            kind='LoraLoader';inputs.update(clip=clip,strength_clip=item['strength_clip'])
        graph[key]={'class_type':kind,'inputs':inputs}
        model=[key,0]
        if clip is not None:clip=[key,1]
    return model,clip
