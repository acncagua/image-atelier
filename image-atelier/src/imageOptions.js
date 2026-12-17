import capabilities from '../capabilities.json' with {type:'json'};

export const gifLimits=capabilities.gif;
export const gifDefaults={
 gif_auto_size:true,
 frame_count:gifLimits.frame_count.default,
 frame_duration_ms:gifLimits.frame_duration_ms.default,
 complexity:'high',
};

export const canGenerateGif=p=>['generate','polish'].includes(p.mode)&&!!capabilities.models[p.model]?.generation_formats?.includes('gif');
export function normalizeImageFormat(p){
 return p.format==='gif'&&!canGenerateGif(p)?{...p,format:'png'}:p;
}

export const outputLabel=asset=>asset?.format==='gif'?'GIF':'PNG';
export function outputDimensions(p){
 return p.format==='gif'&&p.gif_auto_size?'自動':`${p.width} × ${p.height}`;
}
