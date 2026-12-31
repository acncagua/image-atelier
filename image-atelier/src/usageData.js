export function forecastCost(jobs,p){
 if(p.model==='qwen-image-3.5')return null;
 const gif=p.format==='gif';
 const keys=['model','quality','mode'];
 if(!gif||!p.gif_auto_size)keys.push('width','height');
 if(gif)keys.push('gif_auto_size','frame_count','frame_duration_ms','n');
 const samples=jobs.filter(j=>j.params.provider==='openai'&&j.status==='completed'&&Number.isFinite(j.estimate)&&j.estimate>=0
  &&(j.params.format==='gif')===gif&&(j.params.complexity??'high')===(p.complexity??'high')
  &&keys.every(k=>j.params[k]===p[k])).slice(0,10);
 if(!samples.length)return null;
 return {amount:samples.reduce((sum,j)=>sum+j.estimate/(j.params.n||1),0)/samples.length*p.n,samples:samples.length};
}
