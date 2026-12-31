let token='';
const pendingReads=new Map();
export function api(path,body){
  // Slow polling must not queue another identical read every 1.5 seconds.
  // Keep only in-flight GETs; mutations are never shared or retried here.
  // This POST only waits for registration, never for image generation. On a
  // lost acknowledgement Registration keeps the original ID for lookup.
  if(body!==undefined)return path==='jobs'?timedRequest(path,30000,body):request(path,body);
  if(!pendingReads.has(path)){
    const quickPoll=path.startsWith('jobs/')||path==='worker/health'||(path.startsWith('jobs?since=')&&path!=='jobs?since=');
    pendingReads.set(path,timedRequest(path,quickPoll?10000:60000).finally(()=>pendingReads.delete(path)));
  }
  return pendingReads.get(path);
}
async function timedRequest(path,timeout,body){
  // Bound both connection and body reads. Otherwise one stalled GET keeps
  // every subsequent poll attached to the same unresolved promise.
  const controller=new AbortController();
  const timer=setTimeout(()=>controller.abort(),timeout);
  try{return await request(path,body,controller.signal);}
  catch(error){
    if(controller.signal.aborted)throw new Error('サーバーの応答がタイムアウトしました。');
    throw error;
  }finally{clearTimeout(timer);}
}
async function request(path, body, signal){
  const response=await fetch('/api/'+path,{signal,method:body===undefined?'GET':'POST',headers:body===undefined?{}:{'Content-Type':'application/json','X-Atelier-Token':token},body:body===undefined?undefined:JSON.stringify(body)});
  const result=await response.json();
  if(!response.ok){const error=new Error(result.detail||'処理に失敗しました');error.status=response.status;throw error;}
  return result;
}
export async function bootstrap(){const data=await api('bootstrap');token=data.token;return data;}
export const imageURL=id=>'/api/assets/'+id+'/image';
export async function upload(file,cloud=false){
 if(file.size>20000000)throw new Error('画像は20MB以下にしてください。');
 const data=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=reject;reader.readAsDataURL(file);});
 return api('assets',{name:file.name,data,...(cloud?{cloud_input:true}:{})});
}
