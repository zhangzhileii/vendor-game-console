import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import test from 'node:test';
import { createWorklist } from './worklist.mjs';
import {manualConditions,panelFacts} from './panel-conditions.mjs';
import {events} from './browser-tests/panel-events.mjs';
import { launchIssue } from './tes.mjs';

const games = ['tes-1','tes-2','tes-3','tes-4'];
const id = n => n.toString(16).padStart(32,'0');
const source = (game_id,open_windows=[],windows=[])=>({game_id,open_windows,windows,errors:[],available:false});

test('总页刷新短暂缺窗暂停领票，持续恢复超时才写入游戏问题',async t=>{
  let time=Date.now(), restoring=false;
  const gameId=games[0];
  const w=createWorklist(games,{now:()=>time,captureReader:async()=>{
    if (restoring) throw Object.assign(new Error('录制总页正在恢复窗口'),{code:'restoring'});
    return [];
  }});
  t.after(()=>w.dispose());
  const first=(await w.change({action:'enqueue',gameId,quantity:1},'tab')).queue.next;
  await w.change({action:'next',id:first.id},'tab');
  restoring=true;
  assert.equal((await w.read('tab')).captureAvailable,false);
  time+=29999;
  await w.read('tab');
  assert.equal(w.gameMessages({gameId}).messages.length,0);
  time++;
  await w.read('tab');
  assert.equal(w.gameMessages({gameId}).messages[0].code,'recorder_observation_failed');
});

test('首屏并发在标签页间共享、重启后保留，且随最大窗数下调',async () => {
  const stateDir=mkdtempSync(join(tmpdir(),'fp-load-setting-'));
  const open=()=>createWorklist(games,{stateDir,captureReader:async()=>[]});
  let work=open();
  try {
    assert.equal((await work.read('录制页')).loadConcurrency,4);
    await work.change({action:'loadConcurrency',value:7},'设置页');
    assert.equal((await work.read('录制页')).loadConcurrency,7);
    for (const value of [0,1.5,'4',11])
      await assert.rejects(work.change({action:'loadConcurrency',value},'设置页'),{statusCode:400});
    work.dispose();
    work=open();
    assert.equal(work.getLoadConcurrency(),7);
    await work.change({action:'maxWindows',value:3},'设置页');
    assert.equal(work.getLoadConcurrency(),3);
  } finally {
    work.dispose();
    rmSync(stateDir,{recursive:true,force:true});
  }
});

test('游戏列表批量移出同款任务，已开的窗保留回执和并发占位，旧操作不影响新入队任务',async t=>{
  const [game,other]=games, rounds=new Map(), getRounds=win=>rounds.get(win)||0;
  let recordings=[];
  const w=createWorklist(games,{captureReader:async()=>recordings,readRounds:getRounds});
  t.after(()=>w.dispose());
  const cmd=(action,data={})=>w.change({action,...data},'tab');
  await cmd('maxWindows',{value:1});
  await cmd('spinTarget',{target:5});
  const first=(await cmd('enqueue',{gameId:game,quantity:2})).queue.next;
  const claim=(await cmd('next',{id:first.id})).claimed;
  const win=claim.windowIds[0], archive=id(901);
  assert.equal(w.spinTarget(win,game),5);
  const spin=(action,args={})=>w.spinCommand(win,{action,...args},getRounds);
  spin('read',{batch:archive});spin('ready');
  assert.ok(spin('claim',{expected:0,attempt:id(902)}).granted);
  rounds.set(win,1);
  assert.equal(spin('read').confirmed,1);
  // 录制器还在工作，浏览器窗格暂未挂载。
  recordings=[source(game,[],[{id:archive,fp_window_id:win,state:'recording'}])];
  const before=await cmd('enqueue',{gameId:other,quantity:1});
  assert.equal(before.queue.pending[0].gameId,game);
  const remove={gameId:game,through:before.games[game].queueThrough};
  const removed=await cmd('removeGame',remove);
  assert.deepEqual(removed.queue.pending.map(b=>b.gameId),[other]);
  assert.equal(removed.queue.active.length,0);
  assert.equal(removed.games[game].openCount,1);
  assert.equal(removed.games[game].spinCount,1);
  assert.equal(removed.games[game].canComplete,false);
  await assert.rejects(cmd('next',{id:removed.queue.next.id}),{code:'capacity'});
  assert.ok(spin('claim',{expected:1,attempt:id(903)}).granted);
  rounds.set(win,2);
  assert.equal(spin('read').confirmed,2);
  w.closeWindow(win);recordings=[];
  await cmd('enqueue',{gameId:game,quantity:1});
  const repeated=await cmd('removeGame',remove);
  assert.deepEqual(repeated.queue.pending.map(b=>b.gameId),[other,game]);
  assert.equal(repeated.games[game].openCount,0);
  assert.equal(repeated.games[game].spinCount,2);
  assert.equal(repeated.queue.blocked.length,0);
  await assert.rejects(cmd('next',{id:first.id}),{statusCode:409});
});

test('队列行可移出未达标、失败和开窗中的优先重试；重启后继续保留其他批次的顺序',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'fp-remove-queue-'));
  const open=()=>createWorklist(games,{stateDir:dir,captureReader:async()=>[],readRounds:()=>0});
  let w=open();t.after(()=>{w.dispose();rmSync(dir,{recursive:true,force:true});});
  const cmd=(action,data={})=>w.change({action,...data},'tab');
  await cmd('spinTarget',{target:4});
  for(const [index,gameId] of games.slice(0,3).entries()){
    const batch=(await cmd('enqueue',{gameId,quantity:1})).queue.next;
    const win=(await cmd('next',{id:batch.id})).claimed.windowIds[0];
    w.spinTarget(win,gameId);w.spinCommand(win,{action:'read',batch:id(910+index)},()=>0);
    if(index===1) w.spinCommand(win,{action:'fail_setup',reason:'setup_failed'},()=>0);
    else w.spinCommand(win,{action:'ready'},()=>0);
    w.closeWindow(win);
  }
  const [unmet,failed,anchor]=(await w.read('tab')).queue.blocked;
  assert.equal(unmet.phase,'unmet');assert.equal(failed.phase,'failed');
  await cmd('remove',{id:failed.id});await cmd('remove',{id:failed.id});
  const other=(await cmd('enqueue',{gameId:games[3],quantity:1})).queue.next;
  const retry=await cmd('retry',{id:anchor.id});
  assert.equal(retry.queue.retryPositions[0].batch.id,anchor.id);
  await cmd('remove',{id:anchor.id,through:retry.games[anchor.gameId].queueThrough});
  w.dispose();w=open();
  const after=await w.read('tab');
  assert.deepEqual(after.queue.blocked.map(b=>b.id),[unmet.id]);
  assert.deepEqual(after.queue.pending.map(b=>b.id),[other.id]);
  await cmd('remove',{id:unmet.id});
  assert.equal((await w.read('tab')).queue.blocked.length,0);
  await assert.rejects(cmd('retry',{id:unmet.id}),{statusCode:409});
});

test('游戏列表移出与后台拆窗同时发生时，连同拆出的余量一起移出',async t=>{
  const w=createWorklist(games,{captureReader:async()=>[]});
  t.after(()=>w.dispose());
  const gameId=games[0], cmd=(action,args={})=>w.change({action,...args},'tab');
  await cmd('maxWindows',{value:1});
  const seen=await cmd('enqueue',{gameId,quantity:3});
  const action={gameId,through:seen.games[gameId].queueThrough};
  const split=await cmd('next',{id:seen.queue.next.id});
  assert.equal(split.queue.pending[0].quantity,2);
  assert.ok(split.games[gameId].queueThrough>action.through);
  const result=await cmd('removeGame',action);
  assert.equal(result.queue.pending.length,0);
  assert.equal(result.queue.active.length,0);
  assert.equal(result.games[gameId].queueThrough,undefined);
});

test('移出工作台的验算条目保留报告状态，新验算单独显示，重放旧移出不会隐藏新任务',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'fp-remove-verification-')), w=createWorklist(games,{stateDir:dir,captureReader:async()=>[]});
  const db=new DatabaseSync(join(dir,'worklist.sqlite')), gameId=games[0];
  t.after(()=>{db.close();w.dispose();rmSync(dir,{recursive:true,force:true});});
  db.prepare("INSERT INTO capture_verifications(game_id,scope) VALUES(?,'manual')").run(gameId);
  const key={action:'removeVerification',gameId,scope:'manual',jobId:null};
  assert.equal((await w.read('tab')).queue.verification[0].scope,'manual');
  const hidden=await w.change(key,'tab');
  assert.equal(hidden.queue.verification.length,0);
  assert.equal(hidden.games[gameId].conversion.status,'waiting');
  const job=db.prepare("INSERT INTO conversion_jobs(game_id,revision,status,message,created_at) VALUES(?,'r2','failed','验算失败',1)").run(gameId);
  db.prepare("UPDATE capture_verifications SET job_id=? WHERE game_id=? AND scope='manual'").run(job.lastInsertRowid,gameId);
  const newer=await w.change(key,'tab');
  assert.equal(newer.queue.verification[0].jobId,job.lastInsertRowid);
  assert.equal(newer.games[gameId].conversion.status,'failed');
  const queued=await w.change({action:'enqueue',gameId,quantity:1},'tab');
  assert.equal(queued.queue.verification.length,0);
  const cleared=await w.change({action:'removeGame',gameId,through:queued.games[gameId].queueThrough},'tab');
  assert.equal(cleared.queue.pending.length,0);
  assert.equal(cleared.queue.verification.length,0);
  assert.equal(cleared.games[gameId].conversion.jobId,job.lastInsertRowid);
});

test('手动打开规则和赔付表时显示本窗实时证据，关窗后分别显示已归档',async t=>{
  const game=games[0], win=id(15), batch=id(16), prior=id(17), priorBatch=id(18);
  const row={...source(game,[{id:win,ready:true}],[{id:batch,fp_window_id:win,state:'recording'}]),available:true,
    session_count:1,file_count:3,archived_batch_ids:[priorBatch],archived_windows:[{window_id:prior,batch_id:priorBatch}],
    panel_evidence:events(game,prior,priorBatch,['paytable'])};
  const w=createWorklist(games,{captureReader:async()=>[row]});t.after(()=>w.dispose());
  const conditions=async()=>(await w.read('owner')).games[game].conditions;
  row.windows[0].previous_panel_kinds=['rules'];
  assert.deepEqual((await conditions()).previous,['rules']);
  assert.deepEqual((await conditions()).missing,['rules','paytable']);
  assert.deepEqual((await conditions()).observed,[]);
  row.panel_evidence.push(...events(game,win,batch,['rules']));
  assert.deepEqual((await conditions()).observed,['rules']);
  row.panel_evidence.push(...events(game,win,batch,['paytable']));
  let c=await conditions();
  assert.deepEqual(c.observed,['rules','paytable']);assert.deepEqual(c.archived,[]);
  row.windows=[];row.open_windows=[];
  row.archived_batch_ids.push(batch);row.archived_windows.push({window_id:win,batch_id:batch});
  c=await conditions();
  assert.deepEqual(c.archived,['rules','paytable']);
});

test('零局开窗失败回到同一行，保留原状态、顺序和剩余次数；重放旧请求不会再开窗',async t=>{
  const stateDir=mkdtempSync(join(tmpdir(),'fp-retry-order-')), wallet=new Map();
  const readRounds=win=>wallet.get(win)||0;
  const open=()=>createWorklist(games,{stateDir,captureReader:async()=>[],readRounds});
  let w=open();
  t.after(()=>{w.dispose();rmSync(stateDir,{recursive:true,force:true});});
  const cmd=(action,data={})=>w.change({action,...data},'tab');
  const spin=(win,action,data={})=>w.spinCommand(win,{action,...data},readRounds);
  await cmd('spinTarget',{target:3});
  for (const gameId of games) {
    const next=(await cmd('enqueue',{gameId,quantity:1})).queue.next;
    const win=(await cmd('next',{id:next.id})).claimed.windowIds[0];
    w.spinTarget(win,gameId);
    spin(win,'read',{batch:id(27)});spin(win,'ready');
    spin(win,'claim',{attempt:id(10),expected:0});wallet.set(win,1);spin(win,'read');
    if (gameId===games[2]) {
      spin(win,'claim',{attempt:id(11),expected:1});
      spin(win,'fail',{batch:id(27),expected:1,reason:'receipt_timeout'});
    }
    w.closeWindow(win);
  }
  const before=(await w.read('tab')).queue.blocked;
  const fields=rows=>rows.map(b=>[b.id,b.phase,b.confirmed,b.target]);
  const issue=launchIssue({code:'TES_REJECTED',vendorCode:9000,category:'api_whitelist'});
  for (const i of [1,2]) {
    const original=before[i];
    const action={id:original.id,afterAttempt:null};
    const queued=await cmd('retry',action);
    const retry=queued.queue.next;
    assert.deepEqual(queued.queue.retryPositions.map(r=>[r.position,r.batch.id,r.batch.phase]),[[i,original.id,original.phase]]);
    const issued=await cmd('next',{id:retry.id}), win=issued.claimed.windowIds[0];
    assert.equal(issued.queue.retryPositions[0].batch.id,original.id);
    assert.equal(w.spinTarget(win,original.gameId),2);
    w.missedEntry(win,issue);
    spin(win,'fail_setup',{reason:'setup_failed'});
    w.closeWindow(win);w.closeWindow(win);
    w.dispose();w=open();
    const state=await w.read('tab'), returned=state.queue.blocked[i];
    assert.deepEqual(fields(state.queue.blocked),fields(before));
    assert.equal(returned.failureDetail,issue);
    assert.equal(returned.lastAttempt,win);
    assert.equal(state.games[original.gameId].status,original.phase);
    assert.equal((await cmd('retry',action)).queue.pending.length,0);
  }
  const parent=(await w.read('tab')).queue.blocked[1];
  let retry=(await cmd('retry',{id:parent.id,afterAttempt:parent.lastAttempt})).queue.next;
  const win=(await cmd('next',{id:retry.id})).claimed.windowIds[0];
  assert.equal(w.spinTarget(win,parent.gameId),2);
  spin(win,'ready');spin(win,'claim',{attempt:id(11),expected:0});wallet.set(win,1);spin(win,'read');
  w.closeWindow(win);
  const actual=(await w.read('tab')).queue.blocked.find(b=>b.gameId===parent.gameId);
  assert.equal(actual.id,retry.id);
  assert.deepEqual([actual.confirmed,actual.target,actual.failureDetail],[2,3,undefined]);
});

test('v1 孤立 current 可无损升级，三个待开游戏的顺序和窗数保持', async () => {
  const stateDir = mkdtempSync(join(tmpdir(),'fp-worklist-migration-'));
  let work;
  try {
    const db = new DatabaseSync(join(stateDir,'worklist.sqlite'));
    const original = readFileSync(new URL('./worklist-0001.sql',import.meta.url),'utf8');
    db.exec('CREATE TABLE worklist_migrations(version INTEGER PRIMARY KEY, checksum TEXT NOT NULL)');
    db.exec(original);
    db.prepare('INSERT INTO worklist_migrations VALUES(1,?)').run(createHash('sha256').update(original).digest('hex'));
    const insert=db.prepare('INSERT INTO queue_items(batch_id,game_id,phase,quantity,window_ids,owner_tab) VALUES(?,?,?,?,?,?)');
    insert.run(id(1),games[0],'current',1,JSON.stringify([id(99)]),'original-tab');
    for (let i=1;i<games.length;i++) insert.run(id(i+1),games[i],'pending',i+1,'[]',null);
    db.close();
    work = createWorklist(games,{stateDir,captureReader:async()=>[]});
    const {queue} = await work.read('new-tab');
    assert.deepEqual(queue.active,[]);
    assert.equal(queue.current,null);
    assert.equal(queue.next.id,id(2));
    assert.deepEqual(queue.pending.map(b=>[b.gameId,b.quantity]),[[games[1],2],[games[2],3],[games[3],4]]);
    assert.equal((await work.change({action:'next',id:id(2)},'new-tab')).claimed.quantity,2);
  } finally {
    work?.dispose();
    rmSync(stateDir,{recursive:true,force:true});
  }
});

test('精确领取跳过已开同款，不越过队首窗数；并行批次的单窗与全部关闭独立结清',async () => {
  let rows = [], time = 100000;
  const w = createWorklist(games,{captureReader:async()=>rows,now:()=>time});
  const tab='tab', cmd=(body,owner=tab)=>w.change(body,owner);
  const enqueue=(gameId,quantity)=>cmd({action:'enqueue',gameId,quantity});
  const next=(batch,owner=tab)=>cmd({action:'next',id:batch.id},owner);
  try {
    await enqueue(games[0],2);
    await enqueue(games[1],2);
    await enqueue(games[2],1);
    const {queue} = await w.read(tab);
    const [a,b,c] = queue.pending;
    const a1 = (await next(a)).claimed, b1=(await next(b)).claimed;
    const retry = await next(a);
    assert.deepEqual(retry.claimed,a1);
    assert.deepEqual(retry.queue.current,a1);
    assert.deepEqual((await w.read(tab)).queue.active.map(x=>x.id),[a.id,b.id]);
    await assert.rejects(next(a,'another-tab'),{statusCode:409});
    assert.equal((await w.read('another-tab')).queue.active.every(x=>!x.ownedByTab&&!x.windowIds.length),true);
    await enqueue(games[0],1);
    await enqueue(games[3],1);
    rows=[source(games[0],a1.windowIds.map(id=>({id,ready:false}))),
      source(games[1],b1.windowIds.map(id=>({id,ready:false}))),source(games[2],[{id:id(77),ready:false}])];
    assert.equal((await w.read(tab)).queue.next.gameId,games[3]);
    await assert.rejects(next(c),{statusCode:409});
    w.closeWindow(a1.windowIds[0]);
    rows[0].open_windows.shift();
    const partial=(await next(a)).claimed;
    assert.deepEqual(partial.closedWindowIds,[a1.windowIds[0]]);
    assert.deepEqual(partial.windowIds,a1.windowIds);
    w.closeWindow(a1.windowIds[1]);
    rows[0].open_windows=[{id:id(88),ready:false}]; // 原批已终止，另一张直接开窗的同款卡片还在。
    let view=await w.read(tab);
    assert.deepEqual(view.queue.active.map(b=>b.id),[b.id]);
    assert.equal(view.games[games[0]].mountedCount,1);
    assert.equal(view.queue.next.gameId,games[3]);
    rows[0].open_windows=[];
    view=await w.read(tab);
    assert.equal(view.queue.next.gameId,games[0]);
    rows[1].open_windows=[];
    assert.deepEqual((await w.read(tab)).queue.active,[]);
    await assert.rejects(next(a),{statusCode:409});
    const reopened = (await next(view.queue.next)).claimed;
    time+=20000;
    assert.equal((await w.read(tab)).queue.active[0].id,reopened.id);
    time+=15000;
    assert.deepEqual((await w.read(tab)).queue.active,[]);
  } finally { w.dispose(); }
});

test('仅真实 ready 窗口切到进行中；首次就绪覆盖旧人工状态，后续轮询保持新人工状态', async () => {
  const wid=id(50);
  let rows=[source(games[0],[{id:wid,ready:false}],[{fp_window_id:wid,state:'recording'}])];
  const w=createWorklist(games,{captureReader:async()=>rows});
  try {
    let get=async()=> (await w.read('tab')).games[games[0]];
    let view=await get();
    assert.deepEqual([view.status,view.openCount,view.mountedCount,view.readyCount,view.recordingCount],['unseen',1,1,0,1]);
    await w.change({action:'status',gameId:games[0],status:'failed'},'tab');
    rows[0].open_windows[0].ready=true;
    view=await get();
    assert.deepEqual([view.status,view.manualStatus,view.readyCount],['recording',null,1]);
    await w.change({action:'status',gameId:games[0],status:'success'},'tab');
    assert.equal((await get()).status,'success');
    await w.change({action:'status',gameId:games[0],status:null},'tab');
    assert.equal((await get()).status,'recording');
    rows=[];
    assert.equal((await get()).openCount,0);
  } finally { w.dispose(); }
});

test('剩余窗位先从队首部分领取，释放一窗后同款余量先于后续游戏执行',async () => {
  const w=createWorklist(games,{captureReader:async()=>[]});
  const cmd=body=>w.change(body,'tab');
  try {
    for (const [gameId,quantity] of [[games[0],6],[games[1],5],[games[2],1]]) await cmd({action:'enqueue',gameId,quantity});
    const [a,b,c]=(await w.read('tab')).queue.pending;
    const first=(await cmd({action:'next',id:a.id})).claimed;
    assert.equal((await w.read('tab')).queue.next.id,b.id);
    const second=(await cmd({action:'next',id:b.id})).claimed;
    assert.equal(second.quantity,4);
    const rest=(await w.read('tab')).queue.next;
    assert.equal(rest.quantity,1);
    assert.equal(rest.gameId,b.gameId);
    assert.notEqual(rest.id,b.id);
    await assert.rejects(cmd({action:'next',id:rest.id}),{statusCode:409,code:'capacity'});
    await assert.rejects(cmd({action:'next',id:c.id}),{statusCode:409});
    w.closeWindow(first.windowIds[0]);
    assert.deepEqual((await cmd({action:'next',id:b.id})).claimed.windowIds,second.windowIds);
    assert.equal((await cmd({action:'next',id:rest.id})).claimed.windowIds.length,1);
    assert.equal((await w.read('tab')).queue.next.id,c.id);
  } finally { w.dispose(); }
});

test('最大窗位按配置和已预留数校验；大批等待期间不分配全部窗号',async t=>{
  const root=mkdtempSync(join(tmpdir(),'fp-worklist-limit-'));
  const open=()=>createWorklist(games,{stateDir:root,captureReader:async()=>[]});
  let w=open();
  t.after(()=>{w.dispose();rmSync(root,{recursive:true,force:true});});
  const cmd=(action,more)=>w.change({action,...more},'tab');
  await cmd('maxWindows',{value:12});
  const snap=await cmd('enqueue',{gameId:games[0],quantity:1000000});
  assert.equal(snap.queue.next.quantity,1000000);
  const {claimed}=await cmd('next',{id:snap.queue.next.id});
  assert.equal(claimed.quantity,12);
  assert.equal(w.canLaunch(id(9)),false);
  assert.equal(w.canLaunch(claimed.windowIds[3]),true);
  await assert.rejects(cmd('maxWindows',{value:11}),{statusCode:409});
  await cmd('maxWindows',{value:13});
  await cmd('maxWindows',{value:12});
  w.dispose();w=open();
  assert.equal(w.getLimit(),12);
  assert.equal((await w.read('tab')).queue.next.quantity,999988);
});

test('同批未达标窗立即释放、优先补剩余；达标且已归档才能完成，重放不重复建窗',async t=>{
  const gameId=games[0], wallet=new Map();
  let rows=[];
  const tab='owner', w=createWorklist(games,{captureReader:async()=>rows,readRounds:id=>wallet.get(id) || 0});
  t.after(()=>w.dispose());
  const cmd=(action,more)=>w.change({action,...more},tab);
  const spin=(win,action,more={})=>w.spinCommand(win,{action,...more},id=>wallet.get(id) || 0);
  async function spinTo(win,count,batch) {
    spin(win,'read',{batch});
    spin(win,'ready');
    for (let i=0;i<count;i++) {
      assert.equal(spin(win,'claim',{expected:i,attempt:id(i+1)}).granted,true);
      wallet.set(win,i+1);assert.equal(spin(win,'read').confirmed,i+1);
    }
  }
  await cmd('maxWindows',{value:2});
  await cmd('spinTarget',{target:3});
  const first=(await cmd('enqueue',{gameId,quantity:2})).queue.next;
  await cmd('enqueue',{gameId:games[1],quantity:1});
  const {claimed}=await cmd('next',{id:first.id});
  const [a,b]=claimed.windowIds;
  w.spinTarget(a,gameId);w.spinTarget(b,gameId);
  await cmd('spinTarget',{target:42});
  await spinTo(a,1,id(20));await spinTo(b,3,id(21));
  assert.equal(spin(a,'claim',{expected:1,attempt:id(31)}).granted,true);
  assert.equal(spin(a,'fail',{expected:0,batch:id(20),reason:'receipt_timeout'}).phase,'awaiting');
  assert.equal(spin(a,'fail',{expected:1,batch:id(22),reason:'receipt_timeout'}).phase,'awaiting');
  assert.equal(spin(a,'fail',{expected:1,batch:id(20),reason:'receipt_timeout'}).phase,'failed');
  assert.equal(spin(a,'claim',{expected:1,attempt:id(32)}).granted,false);
  w.closeWindow(a);
  const failed=(await w.read(tab)).queue.blocked[0];
  assert.deepEqual([failed.phase,failed.confirmed,failed.target],['failed',1,3]);
  await assert.rejects(cmd('finish',{id:failed.id}),{statusCode:409});
  await assert.rejects(cmd('finish',{id:first.id}),{statusCode:409});
  await assert.rejects(cmd('status',{gameId,status:'completed'}),{statusCode:409});
  const retry=(await cmd('retry',{id:failed.id})).queue.next;
  assert.deepEqual([retry.priority,retry.confirmed,retry.target,retry.gameId],[true,1,3,gameId]);
  assert.notEqual(retry.id,failed.id);
  assert.equal((await cmd('retry',{id:failed.id})).queue.next.id,retry.id);
  wallet.set(a,2); // 优先项尚在队列时，补认旧窗最后一个回执。
  const resumed=(await cmd('next',{id:retry.id})).claimed;
  assert.equal(resumed.confirmed,2);
  const c=resumed.windowIds[0];
  assert.equal(w.spinTarget(c,gameId),1);
  await spinTo(c,1,id(22));
  spin(c,'save',{batch:id(22)});w.closeWindow(c);
  spin(b,'save',{batch:id(21)});w.closeWindow(b);
  await assert.rejects(cmd('status',{gameId,status:'completed'}),{statusCode:409});
  rows=[{game_id:gameId,available:true,errors:[],file_count:3,session_count:3,open_windows:[],windows:[],archived_batch_ids:[id(20),id(21),id(22)]}];
  rows[0].archived_windows=[{window_id:b,batch_id:id(21)},{window_id:c,batch_id:id(22)}];
  rows[0].panel_evidence=[...events(gameId,b,id(21),['rules']),...events(gameId,c,id(22),['paytable'])];
  await assert.rejects(cmd('status',{gameId,status:'completed'}),{statusCode:409});
  const done=await w.read(tab);
  assert.equal(done.queue.blocked.length,0);
  assert.equal(done.games[gameId].spinCount,6);
  assert.equal(done.games[gameId].captureComplete,true);
  assert.equal(done.games[gameId].conversion.status,'waiting');
  assert.equal(done.queue.next.gameId,games[1]);
});

test('本任务只累计本窗和同批证据；Spin 达标后仅需零投注补菜单，落盘后可完成',async t=>{
  const gameId=games[0], batch=id(50), other=id(51), supplement=id(52);
  const row={game_id:gameId,available:true,errors:[],open_windows:[],windows:[],archived_windows:[],
    archived_batch_ids:[],panel_evidence:[],session_count:0,file_count:2};
  let rounds=0;
  const book=createWorklist(games,{captureReader:async()=>[row],readRounds:()=>rounds});
  t.after(()=>book.dispose());
  const cmd=(action,data)=>book.change({action,...data},'tab');
  const spin=(win,action,data={})=>book.spinCommand(win,{action,...data},()=>rounds);
  async function next() {
    const q=(await book.read('tab')).queue.next;
    return (await cmd('next',{id:q.id})).claimed;
  }
  await cmd('spinTarget',{target:1});
  await cmd('enqueue',{gameId,quantity:1});
  const task=await next(),win=task.windowIds[0];
  book.spinTarget(win,gameId);
  spin(win,'read',{batch});spin(win,'ready');
  spin(win,'claim',{expected:0,attempt:id(55)});rounds=1;
  row.open_windows=[{id:win,ready:true}];row.windows=[{id:batch,fp_window_id:win,state:'recording'}];
  row.panel_evidence.push(...events(gameId,win,batch,['rules']),...events(games[1],win,batch,['paytable']),
    ...events(gameId,id(99),other,['paytable']),...events(gameId,win,other,['paytable']));
  row.archived_windows=[{window_id:id(99),batch_id:other}];row.archived_batch_ids=[other];
  const live=(await book.read('tab')).games[gameId];
  const {protocol,...menus}=live.conditions;
  assert.equal(protocol.observed,false);
  assert.deepEqual(menus,{required:['rules','paytable'],observed:['rules'],archived:[],missing:['paytable'],
    historical:['paytable'],reused:[]});
  assert.equal(spin(win,'save',{batch}).phase,'ready');
  await assert.rejects(cmd('status',{gameId,status:'completed'}),{statusCode:409});
  book.closeWindow(win);
  row.archived_windows.push({window_id:win,batch_id:batch});row.archived_batch_ids.push(batch);
  row.windows=[];row.open_windows=[];
  const awaiting=(await book.read('tab')).queue.blocked[0];
  assert.deepEqual([awaiting.confirmed,awaiting.target,awaiting.conditions.archived],[1,1,['rules']]);
  await cmd('retry',{id:task.id});
  const pickup=await next(),repair=pickup.windowIds[0];
  assert.equal(book.spinTarget(repair,gameId),0);
  assert.equal(spin(repair,'claim',{attempt:id(60),expected:0}).granted,false);
  row.open_windows=[{id:repair,ready:true}];row.windows=[{id:supplement,fp_window_id:repair,state:'recording'}];
  row.panel_evidence.push(...events(gameId,repair,supplement,['paytable']));
  const collecting=(await book.read('tab')).games[gameId];
  assert.deepEqual(collecting.conditions.missing,[]);
  assert.deepEqual(collecting.conditions.archived,['rules']);
  assert.equal(collecting.canComplete,false);
  book.closeWindow(repair);row.open_windows=[];row.windows=[];
  assert.equal((await book.read('tab')).games[gameId].canComplete,false);
  row.archived_windows.push({window_id:repair,batch_id:supplement});row.archived_batch_ids.push(supplement);
  await assert.rejects(cmd('status',{gameId,status:'completed'}),{statusCode:409});
  const done=(await book.read('tab')).games[gameId];
  assert.deepEqual([done.captureComplete,done.spinCount,done.conditions.archived],[true,1,['rules','paytable']]);
  await cmd('enqueue',{gameId,quantity:1});
  const independent=await next();
  assert.deepEqual(independent.conditions.missing,['rules','paytable'],'下一份独立任务不能直接借用旧批次的页面');
});
test('手动归档的菜单和协议必须出自同一个窗口批次',()=>{
  const game='tes-1', w='1'.repeat(32), a='2'.repeat(32), b='3'.repeat(32);
  const base={game_id:game,window_id:w,observed_at:'2026-11-30T01:00:00Z'};
  const checks={startup:true,gameInfo:true,paidRounds:true,winning:true,losing:true,wallet:true};
  const row={game_id:game,available:true,archived_windows:[a,b].map(batch_id=>({batch_id,window_id:w})),
    panel_evidence:['rules','paytable'].map(kind=>({...base,batch_id:a,kind,content_sha256:'a'.repeat(64)})),
    protocol_evidence:[{...base,batch_id:b,source_sha256:'b'.repeat(64),checks,paid_rounds:12}]};
  const menus=manualConditions(panelFacts(row));
  assert.deepEqual(menus.missing,[]);
  assert.equal(menus.protocol.paidRounds,0);
  assert.equal(menus.protocol.observed,false);
  row.panel_evidence=[];
  assert.equal(manualConditions(panelFacts(row)).protocol.paidRounds,12);
});

test('正式转换缺件的补录限定原窗、原族与原余额度，重复提交只签一张票',async t=>{
  const gameId='tes-40',scope=id(100),batch=id(101),win=id(102),recording=id(103);
  const request={action:'supplement',gameId,scope,sourceWindowId:win,jobId:20};
  function setup(t) {
    const stateDir=mkdtempSync(join(tmpdir(),'fp-source-supplement-'));
    const row={game_id:gameId,available:true,open_windows:[],windows:[],errors:[],session_count:1,file_count:1,
      archived_windows:[{window_id:win,batch_id:recording}],archived_batch_ids:[recording],panel_evidence:events(gameId,win,recording)};
    const open=()=>createWorklist([gameId,'tes-41'],{stateDir,captureReader:async()=>[row]});
    const a=open(), b=open(),db=new DatabaseSync(join(stateDir,'worklist.sqlite'));
    t.after(()=>{a.dispose();b.dispose();db.close();rmSync(stateDir,{recursive:true,force:true});});
    db.prepare(`INSERT INTO queue_items(batch_id,game_id,quantity,phase,spin_target,family,spin_mode)
      VALUES(?,?,1,'finished',1000,?,'dynamic')`).run(batch,gameId,scope);
    db.prepare('INSERT INTO queue_slots(window_id,batch_id,position,goal,carried) VALUES(?,?,0,1000,89)').run(win,batch);
    db.prepare(`INSERT INTO spin_runs(window_id,game_id,target,confirmed,entered,phase,closed,archived,batch_id,spin_mode,ready_entry)
      VALUES(?,?,911,10,1,'completed',1,1,?,'dynamic',2)`).run(win,gameId,recording);
    db.prepare(`INSERT INTO conversion_jobs(id,game_id,revision,status,message,created_at,automatic,failure_kind,failure_report)
      VALUES(20,?,'r20','failed','原菜单缺件',1,1,'needs_capture','failure-20.json')`).run(gameId);
    db.prepare('INSERT INTO capture_verifications(game_id,scope,job_id) VALUES(?,?,20)').run(gameId,scope);
    return {db,row,a,b};
  }
  await t.test('两连接并发、重复提交及领取后的迟到请求继承同一原窗',async t=>{
    const {db,a,b}=setup(t);
    const [one,two]=await Promise.all([a.change(request,'a'),b.change(request,'b')]);
    const next=one.queue.next;
    assert.equal(next.id,two.queue.next.id);
    assert.deepEqual([next.gameId,next.spinMode,next.priority,next.confirmed,next.target],[gameId,'dynamic',true,99,1000]);
    const claimed=(await a.change({action:'next',id:next.id},'a')).claimed.windowIds[0];
    assert.equal(a.spinTarget(claimed,gameId),901);
    await b.change(request,'b');
    const child=db.prepare('SELECT q.family,t.source_id,t.carried,t.goal FROM queue_slots t JOIN queue_items q USING(batch_id) WHERE t.window_id=?').get(claimed);
    assert.deepEqual({...child},{family:scope,source_id:win,carried:99,goal:1000});
    assert.equal(db.prepare('SELECT count(*) AS n FROM queue_items').get().n,2);
  });
  const rejections=[
    ['未提供原窗',{sourceWindowId:undefined},400],['无关游戏',{gameId:'tes-41'},409],
    ['跨任务组',{scope:id(200)},409],['陈旧报告',{jobId:19},409],
    ['超出原余额度',{target:902},400],['改写原模式',{mode:'fixed'},400],
    ['报告已撤回',{},409,({db})=>db.exec('UPDATE capture_verifications SET queue_dismissed=1')],
    ['验算已成功',{},409,({db})=>db.exec("UPDATE conversion_jobs SET status='success'")],
    ['应修适配',{},409,({db})=>db.exec("UPDATE conversion_jobs SET failure_kind='needs_adapter'")],
    ['缺正式报告',{},409,({db})=>db.exec("UPDATE conversion_jobs SET failure_report=''")],
    ['上一局待钱包',{},409,({db})=>db.exec("UPDATE spin_runs SET pending='待回执'")],
    ['原窗未关闭',{},409,({db})=>db.exec('UPDATE spin_runs SET closed=0')],
    ['归档属于另一窗',{},409,({row})=>{row.archived_windows[0].window_id=id(201);}],
    ['动态条件未通过',{},409,({db})=>db.exec("UPDATE spin_runs SET phase='failed'")],
    ['原额度已用尽',{},409,({db})=>db.exec('UPDATE queue_slots SET goal=99')],
    ['另有同游戏待开票',{},409,({db})=>db.prepare(
      "INSERT INTO queue_items(batch_id,game_id,quantity,phase,spin_target,family,spin_mode) VALUES(?,?,1,'pending',1000,?,'dynamic')").run(id(202),gameId,scope)],
    ['另有当前任务组',{},409,({db})=>db.prepare(
      "INSERT INTO queue_items(batch_id,game_id,quantity,phase,spin_target,family,spin_mode) VALUES(?,?,1,'finished',1000,?,'dynamic')").run(id(203),gameId,id(204))],
  ];
  for (const [title,overrides,statusCode,prepare] of rejections) await t.test(title,async t=>{
    const f=setup(t);prepare?.(f);
    await assert.rejects(f.a.change({...request,...overrides},'a'),{statusCode});
    assert.equal(f.db.prepare('SELECT count(*) AS n FROM queue_slots WHERE source_id=?').get(win).n,0);
  });
});
