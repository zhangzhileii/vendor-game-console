import test from 'node:test';
import assert from 'node:assert/strict';
import {randomBytes,randomUUID,createHash} from 'node:crypto';
import {mkdtempSync,mkdirSync,writeFileSync,rmSync,readFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {setTimeout as sleep} from 'node:timers/promises';
import {createRelay} from './service.mjs';
import {slots,paths} from './catalog.mjs';
import {createMerchantProfiles} from '../merchant-profiles.mjs';

async function until(fn) {
  for(let i=0;i<160;i++){if(fn()) return; await sleep(40);}
  assert.fail('等待超时 '+fn);
}
test('中继在线但十五个编号均未配置时保留队列，不能回退到已配置的本机商户',async t=>{
  const root=mkdtempSync(join(tmpdir(),'relay-empty-'));
  mkdirSync(join(root,'instance'));
  writeFileSync(join(root,'instance','gtt-relay.private.json'),JSON.stringify({origin:'https://capture.example',key:randomBytes(32).toString('hex')}));
  const c=createMerchantProfiles(root,{FP_OPERATOR_TOKEN:'fixture',FP_SECRET_KEY:'fixture-secret'},{
    transport:async(url,opt)=>{
      assert.equal(new URL(url).pathname,'/device/poll');
      await sleep(20,null,{signal:opt.signal});
      return Response.json({slot:'',rev:0,slots:slots.map(s=>({...s,status:'unconfigured'}))});
    }
  });
  t.after(()=>{c.dispose();rmSync(root,{recursive:true,force:true});});
  await until(()=>c.list().relay.online);
  assert.equal(c.tes.ready,false);
  assert.match(c.vendorConnection.read().issue,/0\/15/);
  assert.throws(()=>c.checkQueueReady(),/0\/15/);
  assert.throws(()=>c.tes.open('108','unused'),/0\/15/);
  assert.throws(()=>c.tes.renew('108','unused'),/0\/15/);
});
test('两台电脑固定绑定、断线重连、手动换绑、旧回执归属与去重',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'relay-'));
  const keys=Array.from({length:4},()=>randomBytes(32).toString('hex'));
  const devices=keys.slice(0,3).map(k=>createHash('sha256').update(k).digest('hex'));
  const normal=slots[0].id, second=slots[1].id, demo=slots[10].id;
  assert.equal(slots.filter(s=>s.mode==='normal').length,10);
  assert.equal(slots.filter(s=>s.mode==='demo').length,5);
  const merchants=Object.fromEntries([normal,second,demo].map(id=>[id,{operator:'operator-'+id,secret:'test-only-'+id}]));
  let server,base,clock=Date.now(),last,broken=false;
  const all=[];
  const close=async()=>{if(server?.listening){await new Promise(done=>{server.close(done);server.closeAllConnections();});}};
  t.after(async()=>{for(const c of all)c.dispose();await close();rmSync(dir,{recursive:true,force:true});});
  const post=async (path,b)=>fetch(base+path,{method:'POST',body:JSON.stringify(b)}).then(r=>r.json());
  async function start(port=0) {
    server=createRelay({database:join(dir,'relay.sqlite'),devices,merchants},{
      now:()=>clock,pollMs:100,replyMs:1600,upstream:async(url,opt)=>{
        assert.equal(url,'https://api.mmga1.com/api/gameUrl');
        const b=JSON.parse(opt.body);
        assert.equal(b.secret_key,merchants[normal].secret);
        last={operator_token:b.operator_token,secret_key:b.secret_key,operator_player_session:b.operator_player_session};
        return Response.json({code:0,data:'https://example.com/test'});
      }});
    await new Promise(done=>server.listen(port,'127.0.0.1',done));
    base='http://127.0.0.1:'+server.address().port;
  }
  function pc(i) {
    const root=join(dir,String(i));
    mkdirSync(join(root,'instance'),{recursive:true});
    writeFileSync(join(root,'instance','gtt-relay.private.json'),JSON.stringify({origin:'https://capture.example',key:keys[i]}));
    const c=createMerchantProfiles(root,{}, {transport:(url,opt)=>{
      if(broken) throw Error('模拟掉线');
      return fetch(base+new URL(url).pathname,opt);
    }});
    all.push(c);return c;
  }
  await start();
  const a=pc(0);await until(()=>a.list().relay.online);
  assert.equal(a.list().active,'');assert.equal(a.tes.ready,false);
  await a.saveProfile({name:'采集机甲',rev:0});
  const b=pc(1);await until(()=>b.list().relay.online);
  await assert.rejects(b.saveProfile({name:'采集机甲',rev:0}),/已被使用/);
  await b.saveProfile({name:'采集机乙',rev:0});
  const c=pc(2);await until(()=>c.list().relay.online);
  await c.saveProfile({name:'采集机丙',rev:0});
  assert.equal(a.list().active,normal);assert.equal(b.list().active,second);
  assert.equal(c.list().active,'');assert.equal(c.tes.ready,false);
  const waiting=c.vendorConnection.read();
  assert.equal(waiting.label,'GTT 在线 · 等待商户');
  assert.equal(waiting.callback.kind,'fixed-relay');
  assert.equal(waiting.queueBlocked,true);
  assert.equal(waiting.signing.state,'unchecked');
  assert.throws(()=>c.checkQueueReady());
  assert.throws(()=>c.tes.open('108','unused'));
  assert.equal(a.vendorConnection.read().callback.kind,'fixed-relay');
  assert.equal(a.vendorConnection.read().callbackUrls.length,3);
  assert(!JSON.stringify(a.list()).includes(keys[0]));
  const denied=pc(3);await until(()=>denied.list().relay.issue.includes('未登记'));
  const clone=pc(0);await until(()=>clone.list().relay.issue.includes('已在运行'));clone.dispose();
  await assert.rejects(b.update({active:normal,rev:1}),/绑定其他电脑/);
  await assert.rejects(a.update({active:demo,rev:0}),/已变更/);
  const id='a'.repeat(32);
  const claim={gameId:'tes-42',action:'acquire',expectedRev:0,operationId:randomUUID()};
  await a.coordination.change(claim);
  await a.coordination.change(claim);
  await assert.rejects(b.coordination.change({...claim,operationId:randomUUID()}),/采集机甲/);
  await a.tes.open('42',id,null,{ip:'127.0.0.1'});
  assert.equal((await post(paths[0],{...last,secret_key:'wrong'})).code,1204);
  const verify=await post(paths[0],last);
  assert.equal(verify.code,0);assert.equal(a.vendorConnection.read().state,'connected');
  const round={...last,player_name:verify.data.player_name,game_id:'42',bet_id:'17',parent_bet_id:'17',
    bet_amount:2,win_amount:1,transfer_amount:-1,updated_time:Date.now()};
  const first=await post(paths[2],round);assert.equal(first.code,0);
  assert.equal((await post(paths[1],round)).code,0);
  assert.equal(a.readRounds(id),1);
  assert.notEqual(a.handle(paths[2],round).code,0);
  a.tes.close(id);
  const race=await Promise.allSettled([a.update({active:demo,rev:1}),b.update({active:demo,rev:1})]);
  assert.equal(race.filter(r=>r.status==='fulfilled').length,1);
  if(b.list().active===demo){
    c.dispose();await b.update({active:second,rev:2});await a.update({active:demo,rev:1});
  }
  assert.equal(a.list().active,demo);
  assert.equal((await post(paths[2],round)).code,0);
  assert.equal(a.readRounds(id),1);assert.equal(b.readGameRounds(0).get('42'),undefined);
  broken=true;await until(()=>!a.tes.ready);assert.throws(()=>a.checkReady());
  broken=false;await until(()=>a.tes.ready);assert.equal(a.list().active,demo);
  const port=server.address().port;await close();await until(()=>!a.tes.ready);
  await start(port);await until(()=>a.tes.ready);
  assert.equal(a.list().active,demo);assert.equal((await post(paths[2],round)).code,0);
  a.dispose();clock+=40000;
  const again=pc(0);await until(()=>again.tes.ready);
  assert.equal(again.list().active,demo);assert.equal(again.readRounds(id),1);
  assert.equal((await post(paths[2],round)).code,0);
});

test('十台模拟电脑各十窗，独立签发、余额和重复结算均按原窗处理',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'relay-load-'));
  const keys=Array.from({length:10},()=>randomBytes(32).toString('hex'));
  const devices=keys.map(k=>createHash('sha256').update(k).digest('hex'));
  const merchants=Object.fromEntries(slots.map(({id})=>[id,{operator:id,secret:'fixture-'+id}]));
  const clients=[],issued=new Map();
  const server=createRelay({database:join(dir,'routes.sqlite'),devices,merchants},{pollMs:150,upstream:async(_,opt)=>{
    const b=JSON.parse(opt.body);
    issued.set(b.game_id,b);
    return Response.json({code:0,data:'https://example.com/test'});
  }});
  await new Promise(done=>server.listen(0,'127.0.0.1',done));
  t.after(async()=>{
    clients.forEach(c=>c.dispose());
    await new Promise(done=>{server.close(done);server.closeAllConnections();});
    rmSync(dir,{recursive:true,force:true});
  });
  const base='http://127.0.0.1:'+server.address().port;
  for(const [i,key] of keys.entries()){
    const root=join(dir,String(i));
    mkdirSync(join(root,'instance'),{recursive:true});
    writeFileSync(join(root,'instance','gtt-relay.private.json'),JSON.stringify({origin:'https://capture.example',key}));
    clients.push(createMerchantProfiles(root,{}, {transport:(url,opt)=>fetch(base+new URL(url).pathname,opt)}));
  }
  await until(()=>clients.every(c=>c.list().relay.online));
  await Promise.all(clients.map((c,i)=>c.saveProfile({name:'测试机'+i,rev:0})));
  const catalogue=JSON.parse(readFileSync(new URL('../tes-catalog.json',import.meta.url),'utf8')).games;
  assert.equal(new Set(clients.map(c=>c.list().active)).size,10);
  const post=async(i,b)=>(await fetch(base+paths[i],{method:'POST',body:JSON.stringify(b)})).json();
  await Promise.all(Array.from({length:100},async(_,i)=>{
    const c=clients[i%10],id=randomBytes(16).toString('hex'),game=catalogue[i].externalId;
    await c.coordination.change({gameId:'tes-'+game,action:'acquire',expectedRev:0,operationId:randomUUID()});
    await c.tes.open(game,id,null,{ip:'127.0.0.1'});
    const auth=issued.get(game);
    assert.equal(auth.operator_token,c.list().active);
    const v=await post(0,auth);
    assert.equal(v.code,0);
    const b={...auth,player_name:v.data.player_name,bet_id:game,parent_bet_id:game,
      bet_amount:2,win_amount:1,transfer_amount:-1,updated_time:Date.now()};
    assert.equal((await post(1,b)).code,0);
    assert.equal((await post(2,b)).code,0);
    assert.equal((await post(2,b)).code,0);
    assert.equal(c.readRounds(id),1);
    c.tes.close(id);
  }));
});
test('管理员签发、先配对再命名、单机消费及超时拒绝',async t=>{
  const keys=Array.from({length:4},()=>randomBytes(32).toString('hex'));
  const devices=keys.slice(0,2).map(k=>createHash('sha256').update(k).digest('hex'));
  let clock=Date.now();
  const service=createRelay({database:':memory:',devices,merchants:{}},{now:()=>clock,pollMs:5});
  await new Promise(done=>service.listen(0,'127.0.0.1',done));
  t.after(()=>new Promise(done=>{service.close(done);service.closeAllConnections();}));
  const run=randomUUID(), origin='http://127.0.0.1:'+service.address().port;
  const post=(i,action,data={})=>fetch(origin+'/device/'+action,{method:'POST',headers:{authorization:'Bearer '+keys[i]},body:JSON.stringify({run,...data})});
  await post(0,'poll',{first:true}); await post(1,'poll',{first:true});
  assert.equal((await post(0,'profile',{name:'a-lei',profileRev:0})).status,200);
  assert.equal((await post(1,'issue-code')).status,403);
  assert.equal((await post(2,'profile',{name:'new',profileRev:0})).status,403);
  const {code}=await (await post(0,'issue-code')).json();
  assert.equal((await post(2,'pair',{code})).status,200);
  assert.equal((await post(2,'pair',{code})).status,200);
  assert.equal((await post(3,'pair',{code})).status,403);
  await post(2,'poll',{first:true});
  assert.equal((await post(2,'profile',{name:code,profileRev:0})).status,400);
  assert.equal((await post(2,'profile',{name:'Ａ-ＬＥＩ',profileRev:0})).status,403);
  assert.equal((await post(2,'profile',{name:'新电脑',profileRev:0})).status,200);
  const gameId='tes-89';
  const observed={gameId,kind:'observe',auto:'recording',manual:null,captured:true,rev:0,claimRev:0};
  const write=(device,row)=>post(device,'game-status/change',{rows:[row],statusSince:0});
  assert.equal((await write(2,observed)).status,200);
  const shared=await (await post(0,'game-status/query',{statusSince:0})).json();
  assert.equal(shared.statusRows.find(r=>r.gameId===gameId).auto,'recording');
  const mark={...observed,kind:'mark',manual:'rework',rev:1};
  const concurrent=await Promise.all([write(2,mark),write(0,mark)]);
  assert.deepEqual(concurrent.map(r=>r.status).sort(),[200,409]);
  assert.equal((await post(2,'game-claims/change',{gameId,action:'acquire',expectedRev:0,operationId:randomUUID()})).status,200);
  assert.equal((await write(0,{...mark,rev:2,claimRev:1})).status,409);
  assert.equal((await write(2,{...observed,auto:'success',rev:2,claimRev:1})).status,200);
  const changed=await (await post(0,'game-status/query',{statusSince:shared.statusCursor})).json();
  assert.deepEqual(changed.statusRows.map(r=>[r.auto,r.manual,r.rev]),[['success','rework',3]]);
  assert.equal((await post(2,'issue-code')).status,403);
  const next=await (await post(0,'issue-code')).json();
  clock=next.expires;
  assert.equal((await post(3,'pair',{code:next.code})).status,403);
});
