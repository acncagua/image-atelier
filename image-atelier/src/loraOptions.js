import {localSpec} from './localModels.js';
export const supportsLora=model=>['qwen','anima','sdxl'].includes(localSpec(model)?.family);
export function loraProblem(values=[],model){
 if(!Array.isArray(values)||values.length>8)return 'LoRAは8個以下で指定してください。';
 if(values.length&&!supportsLora(model))return 'LoRAはQwen Image 2.1、Anima、SDXLに対応しています。';
 for(const item of values){
  if(!item||typeof item.name!=='string'||!item.name.trim()||item.name.length>1024)return 'LoRAファイルを選択してください。';
  if(['strength_model','strength_clip'].some(k=>!Number.isFinite(item[k])||item[k]<-2||item[k]>2))return 'LoRAの強度は-2〜2で指定してください。';
  if(localSpec(model)?.family!=='sdxl'&&item.strength_clip!==0)return 'モデルのみにLoRAを適用する場合は、CLIP強度を0にしてください。';
 }
 return '';
}
