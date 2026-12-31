// Local recovery states can also be observed between response receipt and save.
// Keep following them so a later completed snapshot still reaches the canvas.
export function followedResult(job){
 if(!job)return {image:null,done:false};
 const image=job.output||job.outputs?.at(-1)||null;
 const done=['failed','cancelled'].includes(job.status)||(job.status==='completed'&&!!image);
 return {image,done};
}

export function nextResultEdit(job,asset){
 if(!job?.outputs||job.params.mode!=='inpaint')return {mode:'polish',strokes:[]};
 const strokes=job.params.strokes??[];
 const source=job.params.input_snapshots?.[0]??job.mask;
 if(!source?.width||!source.height||(source.width===asset.width&&source.height===asset.height)){
  return {mode:'inpaint',strokes};
 }
 const scaleX=asset.width/source.width;
 const scaleY=asset.height/source.height;
 return {mode:'inpaint',strokes:strokes.map(stroke=>({
  ...stroke,
  width:stroke.width*Math.min(scaleX,scaleY),
  points:stroke.points.map(([x,y])=>[x*scaleX,y*scaleY]),
 }))};
}

export function elapsedText(job,now=Date.now()){
 if(Number.isFinite(job.elapsed)&&job.elapsed>=0)return job.elapsed+'秒';
 if(['queued','sending'].includes(job.status)&&Number.isFinite(job.started))return Math.max(0,Math.floor(now/1000-job.started))+'秒';
 return '時間未記録';
}

export function pixelLabel(pixels){
 if(!pixels)return '';
 const {channels,transparent,semitransparent,alpha_max}=pixels;
 const state=!transparent?'透過なし':alpha_max===0?'全透明':semitransparent?'半透明あり':'透過あり';
 return channels+' · '+state;
}

export function stageLabel(asset){
 const line=asset.lineage;
 if(!line)return asset.name;
 const stage=line.step===0?'最初の画像':`編集 ${line.step}`;
 return stage+' · '+(asset.kind==='composite'?'合成':'出力')+' '+(line.index+1)+' · '+asset.id.slice(0,6);
}

export function seriesOutputs(jobs,asset){
 const series=asset.lineage?.series_id;
 if(!series)return [];
 return jobs.flatMap(job=>job.outputs||[]).filter(item=>item.lineage?.series_id===series)
  .sort((a,b)=>a.lineage.step-b.lineage.step);
}
