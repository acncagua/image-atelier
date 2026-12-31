import assert from 'node:assert/strict';
import test from 'node:test';
import {api} from '../src/api.js';
import {createJobPoller} from '../src/jobPolling.js';
import {followedResult} from '../src/jobResult.js';
import {Registration} from '../src/workspace.js';

const running={id:'sdxl',created:'2026-12-27T14:11:12Z',status:'sending',params:{model:'SDXL'},outputs:[]};
const completed={...running,status:'completed',outputs:[{id:'image'}]};
const old={...completed,id:'old',created:'2026-12-26T14:11:12Z'};

test('a missing submission acknowledgement keeps its ID and never dispatches twice',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});
 let sent;
 const fetch=t.mock.method(globalThis,'fetch',async(url,{method,signal,body})=>{
  assert.equal(method,'POST');
  sent=JSON.parse(body);
  return new Promise((resolve,reject)=>signal.addEventListener('abort',()=>reject(signal.reason),{once:true}));
 });
 const registration=new Registration('test',api,async()=>true);
 const registering=registration.begin(running.params);
 await Promise.resolve();
 t.mock.timers.tick(30000);
 await assert.rejects(registering,/タイムアウト/);
 assert.equal(registration.record.state,'unconfirmed');
 assert.equal(registration.record.payload.id,sent.id);
 await assert.rejects(registration.begin(running.params),/未確認/);
 await registration.confirmExisting({...completed,id:sent.id});
 assert.equal(registration.record.state,'accepted');
 assert.equal(fetch.mock.callCount(),1);
});

test('a stalled response body releases the shared GET and the next poll reads the result',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});
 const fetch=t.mock.method(globalThis,'fetch',async(url,{method,signal})=>{
  assert.equal(method,'GET');
  return {ok:true,json:()=>new Promise((resolve,reject)=>{
   signal.addEventListener('abort',()=>reject(signal.reason),{once:true});
  })};
 });
 const pending=api('jobs/sdxl');
 assert.equal(api('jobs/sdxl'),pending);
 await Promise.resolve();
 t.mock.timers.tick(10000);
 await assert.rejects(pending,/タイムアウト/);
 fetch.mock.mockImplementation(async()=>Response.json(completed));
 assert.deepEqual(await api('jobs/sdxl'),completed);
 assert.equal(fetch.mock.callCount(),2);
});

test('history uses one snapshot then only changed jobs and recovers after a server restart',async()=>{
 const responses=[
  {cursor:'a',reset:true,jobs:[old]},
  {cursor:'a',reset:false,jobs:[]},
  {cursor:'b',reset:false,jobs:[running]},
  {cursor:'c',reset:false,jobs:[completed]},
  {cursor:'d',reset:true,jobs:[completed]},
 ];
 const paths=[],updates=[];
 const poll=createJobPoller(async path=>{paths.push(path);return responses.shift();},rows=>updates.push(rows));
 await poll();await poll();
 assert.deepEqual(updates,[[old]]);
 await poll('sdxl');await poll('sdxl');
 assert.deepEqual(updates.at(-1),[completed,old]);
 await poll();
 assert.deepEqual(updates.at(-1),[completed]);
 assert.deepEqual(paths,['','a','a','b','c'].map(token=>'jobs?since='+token));
});

test('a blocked history request does not block the canvas or roll a completed job back to sending',async()=>{
 const delayed=Promise.withResolvers(),paths=[];
 let rows=[];
 const poll=createJobPoller(path=>{
  paths.push(path);
  if(path==='jobs?since=')return delayed.promise;
  if(path==='jobs/sdxl')return completed;
  return {cursor:'b',reset:false,jobs:[]};
 },value=>rows=value);
 const first=poll();
 await poll('sdxl');
 assert.deepEqual(followedResult(rows[0]),{done:true,image:{id:'image'}});
 delayed.resolve({cursor:'a',reset:true,jobs:[running,old]});
 await first;
 assert.deepEqual(rows,[completed,old]);
 await poll();
 assert.deepEqual(paths,['jobs?since=','jobs/sdxl','jobs?since=a']);
});

test('an older server can be used immediately after a UI reload, even during a slow history refresh',async()=>{
 const paths=[],delayed=Promise.withResolvers();
 let rows=[];
 const poll=createJobPoller(path=>{
  paths.push(path);
  if(paths.length===1)return [old];
  if(path==='jobs/sdxl')return completed;
  return delayed.promise;
 },value=>rows=value);
 await poll();
 await poll();
 const refresh=poll(null,true);
 await poll('sdxl');
 delayed.resolve([running,old]);await refresh;
 assert.deepEqual(paths,['jobs?since=','jobs?since=','jobs/sdxl']);
 assert.deepEqual(rows,[completed,old]);
});

test('a failed poll retains the cursor and checks the active job without resubmitting',async()=>{
 let rows=[];
 const paths=[];
 const poll=createJobPoller(async path=>{
  paths.push(path);
  if(paths.length===1)return {cursor:'a',reset:true,jobs:[running]};
  if(paths.length===2)throw Error('timeout');
  if(path==='jobs/sdxl')return completed;
  return {cursor:'b',reset:false,jobs:[completed]};
 },value=>rows=value);
 await poll();
 await assert.rejects(poll('sdxl'),/timeout/);
 await poll('sdxl');
 assert.deepEqual(rows,[completed]);
 assert.deepEqual(paths,['jobs?since=','jobs?since=a','jobs/sdxl','jobs?since=a']);
});
