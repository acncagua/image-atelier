// Only one history request at a time. An individual job can still finish
// while the history snapshot is downloading, including on older servers.
export function createJobPoller(read,publish){
 let rows=[],cursor='',legacy=false,nextSnapshot=0,history=null,failed=false;
 const checking=new Set();

 function merge(changes){
  if(!changes.length)return;
  const byId=new Map(changes.map(job=>[job.id,job]));
  const updated=rows.map(job=>{
   const next=byId.get(job.id);
   byId.delete(job.id);
   return next||job;
  });
  // New jobs can be interleaved with updates to older jobs. Preserve the
  // newest-first ordering used for the price forecast as well as history.
  rows=byId.size?[...byId.values(),...updated].sort((a,b)=>Date.parse(b.created)-Date.parse(a.created)):updated;
  publish(rows);
 }

 async function snapshot(){
  const newer=new Map();
  history=newer;
  try{
   const result=await read('jobs?since='+cursor);
   legacy=Array.isArray(result);
   if(legacy)nextSnapshot=Date.now()+30000;
   else cursor=result.cursor;
   // Do not let a late snapshot replace a result already shown by check().
   // Conversely the snapshot itself may have reached the server later and
   // already contain the completed job.
   const changes=legacy?result:result.jobs;
   for(const job of changes){
    if(newer.has(job.id)&&!['queued','sending'].includes(job.status))newer.delete(job.id);
   }
   if(legacy||result.reset){
    rows=changes;
    if(!newer.size)publish(rows);
   }else merge(changes.filter(job=>!newer.has(job.id)));
   merge([...newer.values()]);
   failed=false;
  }catch(error){failed=true;throw error;}
  finally{history=null;}
 }

 async function check(id){
  checking.add(id);
  const previous=rows.find(job=>job.id===id);
  try{
   const job=await read('jobs/'+id);
   // A history response received in the meantime takes precedence.
   if(previous!==rows.find(row=>row.id===id)&&['queued','sending'].includes(job.status))return;
   history?.set(id,job);
   merge([job]);
  }catch(error){
   // An unconfirmed submission can genuinely be absent. Only the explicit
   // registration check may clear it and unlock another submission.
   if(error.status!==404)throw error;
  }finally{checking.delete(id);}
 }

 function poll(id,force=false){
  const reads=[];
  if(id&&(history||legacy||failed)&&!checking.has(id))reads.push(check(id));
  if(!history&&(force||Date.now()>=nextSnapshot))reads.push(snapshot());
  return Promise.all(reads);
 }
 return poll;
}
