import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash,randomBytes,randomUUID} from 'node:crypto';
import {mkdtempSync,mkdirSync,writeFileSync,rmSync,readFileSync} from 'node:fs';
import {join} from 'node:path';
import {tmpdir} from 'node:os';
import {DatabaseSync} from 'node:sqlite';
import {setTimeout as delay} from 'node:timers/promises';
import {createRelay} from './relay/service.mjs';
import {createMerchantProfiles} from './merchant-profiles.mjs';
import {createDeviceQueue} from './device-queue.mjs';
import {releaseOffline} from './relay/release-offline.mjs';
import {createConsole} from './server.mjs';
import {createCoordination,migrateCoordination} from './relay/coordination.mjs';

const catalog=JSON.parse(readFileSync(new URL('./tes-catalog.json',import.meta.url),'utf8')).games;
const row=catalog.find(r=>r.externalId==='108'), gameId='tes-108';
async function until(read) {
  for(let i=0;i<100;i++){const result=await read();if(result)return result;await delay(30);}
  assert.fail('设备状态未在期限内同步');
}
async function listen(server) {
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  return 'http://127.0.0.1:'+server.address().port;
}
const close=s=>new Promise(resolve=>{s.close(resolve);s.closeAllConnections();});
test('两台工作台从真实目录入队、开窗、移除、释放，过期写入和重复认领被阻止',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'workbench-pair-')),keys=[0,1].map(()=>randomBytes(32).toString('hex'));
  const devices=keys.map(k=>createHash('sha256').update(k).digest('hex'));
  const merchants=Object.fromEntries([1,2].map(i=>['sds_fp_normal_0'+i,{operator:'op'+i,secret:'secret'+i}]));
  let signs=0;
  const relay=createRelay({database:join(dir,'routes.sqlite'),devices,merchants},{pollMs:120,upstream:async()=>{
    signs++;return Response.json({code:0,data:'https://example.com/local-test'});
  }});
  const origin=await listen(relay), pcs=[];
  t.after(async()=>{for(const p of pcs){await close(p.server);p.m.dispose();}await close(relay);await delay(50);rmSync(dir,{recursive:true,force:true});});
  async function computer(i) {
    const root=join(dir,String(i)),instance=join(root,'instance');
    mkdirSync(instance,{recursive:true});
    writeFileSync(join(instance,'gtt-relay.private.json'),JSON.stringify({origin:'https://relay.invalid',key:keys[i]}));
    const faults={drop:false};
    const m=createMerchantProfiles(root,{}, {transport:async(url,opts)=>{
      const path=new URL(url).pathname, response=await fetch(origin+path,opts);
      if(faults.drop && path.endsWith('/change')) {faults.drop=false;await response.text();throw Error('模拟认领提交后响应丢失');}
      return response;
    }});
    const observed=[];
    const server=createConsole({catalog:[row],merchants:m,tes:m.tes,vendorConnection:m.vendorConnection,stateDir:instance,readCaptureGames:async()=>observed});
    const local=await listen(server);
    let cookie=(await fetch(local+'/api/catalog')).headers.get('set-cookie').split(';')[0];
    async function req(path,body,method=body?'POST':'GET') {
      return fetch(local+path,{method,headers:{Cookie:cookie,Origin:local,'Content-Type':'application/json'},body:body && JSON.stringify(body)});
    }
    const pc={m,server,req,faults,observed,instance,work:body=>req('/api/worklist',body),state:async()=>(await req('/api/worklist')).json()};
    pcs.push(pc);
    await until(()=>m.list().relay.online);
    assert.equal(m.list().active,'');
    if (i===1) await until(()=>pcs.some(other=>other.m.list().relay.profile?.name==='采集机-0'));
    if (i===1) assert.equal((await req('/api/device-account',{name:'采集机-0'})).status,409);
    const login=await req('/api/device-account',{name:'采集机-'+i});
    assert.equal(login.status,200);
    cookie+='; '+login.headers.get('set-cookie').split(';')[0];
    return pc;
  }
  const pcsReady=await Promise.all([computer(0),computer(1)]);
  const enqueue={action:'enqueue',gameId,quantity:1,claimRevision:0};
  const race=await Promise.all(pcsReady.map(pc=>pc.work(enqueue)));
  assert.deepEqual(race.map(r=>r.status).sort(),[200,409]);
  const win=pcsReady[race.findIndex(r=>r.ok)], other=pcsReady.find(p=>p!==win);
  const initial=await win.state(), batch=initial.queue.pending[0], id='a'.repeat(32);
  assert.equal(batch.gameId,gameId);
  assert.equal((await other.state()).queue.pending.length,0);
  assert.equal((await other.req('/api/windows/'+id+'/launch',{gameId})).status,409);
  assert.equal((await win.req('/api/windows/'+id+'/launch',{gameId})).status,200);
  assert.equal((await win.state()).deviceQueue.games[gameId].windows,0);
  win.observed.push({game_id:gameId,open_windows:[{id,ready:true}],errors:[],windows:[],available:true,session_count:0,file_count:0});
  await until(async()=>{await win.state();return (await other.state()).deviceQueue.games[gameId]?.windows===1;});
  // 同款旧窗已有归档，但超时的回执标志仍留作对账，旧会话已过期。
  const history=new DatabaseSync(join(win.instance,'worklist.sqlite'));
  const historicalWindow='c'.repeat(32);
  history.prepare('INSERT INTO queue_slots(window_id,batch_id,position,goal) VALUES(?,?,0,1)').run(historicalWindow,batch.id);
  history.prepare(`INSERT INTO spin_runs(window_id,game_id,target,closed,archived,phase,pending,failure_reason)
    VALUES(?,?,1,1,1,'failed','old-receipt','receipt_timeout')`).run(historicalWindow,gameId);
  // 更早结束的任务也可能入场失败，没有归档，并且随后才被别的票移出队列。
  const oldBatch='e'.repeat(32),oldWindow='f'.repeat(32);
  history.prepare("INSERT INTO queue_items(batch_id,game_id,quantity,phase) VALUES(?,?,1,'finished')").run(oldBatch,gameId);
  history.prepare('INSERT INTO queue_slots(window_id,batch_id,position,goal) VALUES(?,?,0,1)').run(oldWindow,oldBatch);
  history.prepare(`INSERT INTO spin_runs(window_id,game_id,target,closed,archived,phase,batch_id,failure_reason)
    VALUES(?,?,1,1,0,'failed','old-recording','setup_failed')`).run(oldWindow,gameId);
  history.close();
  assert.equal((await win.work({action:'removeGame',gameId,through:initial.games[gameId].queueThrough})).status,200);
  assert.equal((await other.work({...enqueue,claimRevision:undefined})).status,409);
  assert.equal((await win.req('/api/windows/'+id,null,'DELETE')).status,204);
  win.observed.length=0;
  await until(async()=>{await win.state();return !(await other.state()).deviceQueue.games[gameId];});
  assert.equal((await other.work(enqueue)).status,409);
  other.faults.drop=true;
  assert.equal((await other.work({...enqueue,claimRevision:undefined})).ok,false);
  await until(async()=>{await other.state();return (await other.state()).queue.pending.length===1;});
  const end=await other.state();
  assert.equal(end.queue.pending.length,1);
  assert.equal(end.deviceQueue.games[gameId].mine,true);
  assert.equal(signs,1);
  t.diagnostic(row.name+' · 两台工作台 · 竞争入队 HTTP 200/409 · 上游模拟签发 1 次');
});

test('v1 绑定和回调路由原样保留，多机冲突在有证据释放前拦截签发',()=>{
  const db=new DatabaseSync(':memory:');
  try {
    db.exec("CREATE TABLE binding(device TEXT PRIMARY KEY,slot TEXT UNIQUE,rev INTEGER);CREATE TABLE presence(device TEXT PRIMARY KEY,run TEXT,until_ms INTEGER);CREATE TABLE route(slot TEXT,kind TEXT,digest TEXT,device TEXT);INSERT INTO binding VALUES('A','商户1',19),('B','商户2',8);INSERT INTO route VALUES('商户1','player','old-digest','A');");
    migrateCoordination(db);
    const c=createCoordination(db,[row],Date.now);
    c.saveName('A',{name:'甲',profileRev:0});c.saveName('B',{name:'乙',profileRev:0});
    const acq={action:'acquire',gameId,expectedRev:0,operationId:randomUUID()};
    c.inventory('A',{games:[{gameId,windows:1}]});
    assert.throws(()=>c.change('A',acq),/旧队列/);
    c.inventory('B',{games:[{gameId,windows:0}]});
    assert.deepEqual(c.view('A').migration.collisions[gameId],['甲','乙']);
    assert.throws(()=>c.own('A',gameId,1),/多台设备/);
    c.inventory('B',{games:[]});
    assert.equal(c.view('A').claims[0].windows,1);
    c.own('A',gameId,1);
    assert.throws(()=>c.change('B',acq),/甲/);
    const request={game:gameId,device:'甲',rev:1,evidence:'已核对本机归档与钱包回执凭据'};
    assert.throws(()=>releaseOffline(db,request),/保留归属/);
    c.change('A',{...acq,action:'report',expectedRev:1,windows:0,operationId:randomUUID()});
    releaseOffline(db,{...request,rev:2});
    assert.throws(()=>c.change('A',{...acq,expectedRev:3,operationId:randomUUID()}),/人工解除/);
    assert.equal(db.prepare('SELECT count(*) AS n FROM claim_release_audit').get().n,1);
    assert.equal(db.prepare("SELECT rev FROM binding WHERE device='A'").get().rev,19);
    assert.equal(db.prepare('SELECT device FROM route').get().device,'A');
  } finally {db.close();}
});

test('GTT 已成功而本机在写回队列前重启，恢复仍使用原操作和原批次',async()=>{
  const dir=mkdtempSync(join(tmpdir(),'claim-restart-'));
  const claims=new Map(),operations=new Set(),batches=new Set(),submitted=[];
  let interrupt=true;
  const remote={available(){},snapshot:()=>({protocol:2,online:true,profile:{id:'me',name:'甲'},owners:[],claims}),
    async change(cmd) {
      submitted.push(cmd.operationId);
      if (!operations.has(cmd.operationId)) {
        assert.equal(cmd.expectedRev,0);
        claims.set(gameId,{owner:'me',rev:1,windows:0});operations.add(cmd.operationId);
      }
      if (interrupt) {interrupt=false;throw Error('模拟连接中断');}
    }};
  let device=createDeviceQueue(remote,dir);
  try {
    device.onRestore(()=>assert.fail('响应丢失时不能提前提交本机队列'));
    await assert.rejects(device.enqueue({action:'enqueue',gameId,quantity:1}),/连接中断/);
    await device.close();
    device=createDeviceQueue(remote,dir);
    device.onRestore((input,batch)=>{assert.equal(input.gameId,gameId);batches.add(batch);});
    await device.reconcile(()=>new Map());
    assert.equal(operations.size,1);
    assert.equal(submitted.length,2);
    assert.equal(submitted[0],submitted[1]);
    assert.equal(batches.size,1);
  } finally {await device.close();rmSync(dir,{recursive:true,force:true});}
});

test('设备登录由 GTT 身份确认，普通账号不能通过改名、直接网址或转换接口获得管理员权限',async t=>{
  let profile={id:'fixture-device',name:'采集机',rev:1}, online=true;
  const m={coordination:{snapshot:()=>({profile,online,protocol:2,claims:new Map(),owners:[]})},
    async saveProfile(input){profile={...profile,name:input.name,rev:profile.rev+1}; return {relay:{profile}};}};
  const server=createConsole({catalog:[],tes:{ready:false},merchants:m,readCaptureGames:async()=>[]});
  const origin=await listen(server);t.after(()=>close(server));
  let cookie=(await fetch(origin+'/api/device-account')).headers.get('set-cookie').split(';')[0];
  const get=path=>fetch(origin+path,{headers:{Cookie:cookie}});
  const post=(path,data)=>fetch(origin+path,{method:'POST',headers:{Cookie:cookie,Origin:origin,'Content-Type':'application/json'},body:JSON.stringify(data)});
  const login=name=>post('/api/device-account',{name});
  assert.equal((await get('/')).status,401);
  assert.equal((await get('/api/conversion')).status,401);
  assert.equal((await login('a-lei')).status,409);
  let res=await login('采集机'); assert.equal(res.status,200);
  const workspace=cookie; cookie+='; '+res.headers.get('set-cookie').split(';')[0];
  assert.equal((await get('/')).status,200);
  assert.equal((await (await get('/api/catalog')).json()).conversionAvailable,false);
  for (const path of ['/conversion.html?direct=1','/api/conversion','/api/conversion/history','/api/conversion/progress',
    '/api/conversion/jobs/1/report','/api/conversion/jobs/1/manifest','/api/analysis/games','/api/archive-recheck','/api/publication'])
    assert.equal((await get(path)).status,403,path);
  assert.equal((await post('/api/publication',{})).status,403);
  assert.equal((await post('/api/conversion',{})).status,403);
  assert.equal((await post('/api/device-profile',{name:'Ａ-Lei',rev:1})).status,403);
  profile={id:'admin-fixture',name:'a-lei',rev:2};
  assert.equal((await get('/conversion.html')).status,401);
  res=await login('a-lei');assert.equal(res.status,200);
  cookie=workspace+'; '+res.headers.get('set-cookie').split(';')[0];
  assert.equal((await get('/conversion.html')).status,200);
  assert.equal((await (await get('/api/catalog')).json()).conversionAvailable,true);
  online=false;
  assert.equal((await get('/api/conversion/progress')).status,403);
});
