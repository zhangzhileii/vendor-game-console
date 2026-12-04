import assert from 'node:assert/strict';
import {mkdirSync,mkdtempSync,rmSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import test from 'node:test';
import {createWorklist} from './worklist.mjs';

test('值守仅领原票，失败少者先开，同款一窗，按开窗次序跨重启保留批次',async t=>{
  const ids=['tes-1','tes-2','tes-3','tes-4','tes-5'], stateDir=mkdtempSync(join(tmpdir(),'fp-waves-'));
  let live=[];
  const open=()=>createWorklist(ids,{stateDir,walletClosed:()=>true,captureReader:async()=>live});
  let work=open();t.after(()=>{work.dispose();rmSync(stateDir,{recursive:true,force:true});});
  const cmd=(action,data={})=>work.change({action,...data},'tab');
  await cmd('maxWindows',{value:2});
  await cmd('spinTarget',{target:10});
  const rows=[];
  for(const gameId of ids) {
    const r=await cmd('enqueue',{gameId,quantity:gameId===ids[2]?2:1});
    rows.push(r.queue.pending.find(b=>b.gameId===gameId));
  }
  const old=(await cmd('next',{id:rows[0].id})).claimed.windowIds[0];
  live=[{game_id:ids[0],available:true,windows:[],errors:[],open_windows:[{id:old}]}];
  work.dispose();
  mkdirSync(join(stateDir,'批次'));
  const tasks=rows.filter(b=>b.gameId!==ids[4]);
  writeFileSync(join(stateDir,'批次','原票.json'),JSON.stringify({items:tasks.map(b=>({originalWindowTask:b.id,game_id:b.gameId}))}));
  writeFileSync(join(stateDir,'自动开窗批次.json'),JSON.stringify({名单:'批次/原票.json'}));
  // 造一条属于第二款游戏原票的历史开窗失败，不改变待执行的原票。
  const seed=new DatabaseSync(join(stateDir,'worklist.sqlite')), attempt='b'.repeat(32), failed='e'.repeat(32);
  seed.prepare("INSERT INTO queue_items(batch_id,game_id,quantity,phase,spin_target,family) VALUES (?,?,1,'finished',10,?)")
    .run(attempt,ids[1],rows[1].id);
  seed.prepare("INSERT INTO queue_slots(window_id,batch_id,position,goal,launch_issue) VALUES (?,?,0,10,'签发失败')").run(failed,attempt);
  seed.close();
  work=open();
  let state=await work.read('tab');
  assert.equal(state.queue.collectionWaves[0].members[0].windowId,old);
  assert.equal(state.queue.next.gameId,ids[2]);
  await assert.rejects(cmd('next',{id:rows[4].id}),{statusCode:409});
  const second=(await cmd('next',{id:rows[2].id})).claimed;
  assert.equal(second.windowIds.length,1);
  state=await work.read('tab');
  assert.equal(state.queue.next.gameId,ids[3]);
  await assert.rejects(cmd('next',{id:rows[3].id}),{code:'capacity'});
  work.dispose();work=open();
  await cmd('maxWindows',{value:3});
  state=await cmd('next',{id:rows[3].id});
  assert.deepEqual(state.queue.collectionWaves.map(w=>w.members.map(m=>m.gameId)),[[ids[0],ids[2]],[ids[3]]]);
  assert.deepEqual(state.queue.collectionWaves.map(w=>w.capacity),[2,3]);
  assert.equal(state.queue.next.gameId,ids[1]);
});

test('原票优先，空位按候补的历史失败次数补齐，仅领取已登记队列票',async t=>{
  const stateDir=mkdtempSync(join(tmpdir(),'fp-wave-reserve-'));
  const ids=['tes-1','tes-2','tes-3','tes-4'];
  const open=()=>createWorklist(ids,{stateDir,captureReader:async()=>[]});
  let work=open();
  t.after(()=>{work.dispose();rmSync(stateDir,{recursive:true,force:true});});
  const cmd=(action,data={})=>work.change({action,...data},'tab');
  await cmd('maxWindows',{value:2});
  const tickets=[];
  for(const gameId of ids) {
    const s=await cmd('enqueue',{gameId,quantity:1});
    tickets.push(s.queue.pending.find(q=>q.gameId===gameId).id);
  }
  work.dispose();
  mkdirSync(join(stateDir,'批次'));
  const items=indexes=>indexes.map(i=>({game_id:ids[i],originalWindowTask:tickets[i]}));
  for(const [name,indices] of [['原票',[3]],['候补',[0,1]]])
    writeFileSync(join(stateDir,'批次',name+'.json'),JSON.stringify({items:items(indices)}));
  writeFileSync(join(stateDir,'自动开窗批次.json'),JSON.stringify({名单:'批次/原票.json',候补名单:'批次/候补.json'}));
  const seed=new DatabaseSync(join(stateDir,'worklist.sqlite'));
  const old='a'.repeat(32),win='d'.repeat(32);
  seed.prepare("INSERT INTO queue_items(batch_id,game_id,quantity,phase) VALUES(?,?,1,'finished')").run(old,ids[0]);
  seed.prepare("INSERT INTO queue_slots(batch_id,position,window_id,goal,carried,launch_issue) VALUES(?,0,?,10,0,'历史失败')").run(old,win);
  seed.close();
  work=open();
  assert.equal((await work.read('tab')).queue.next.id,tickets[3]);
  const config=join(stateDir,'自动开窗批次.json');
  writeFileSync(config,JSON.stringify({名单:'批次/原票.json'}));
  assert.equal((await cmd('next',{id:tickets[3]})).queue.next,null);
  writeFileSync(config,JSON.stringify({名单:'批次/原票.json',候补名单:'批次/候补.json'}));
  assert.equal((await work.read('tab')).queue.next.id,tickets[1]);
  await assert.rejects(cmd('next',{id:tickets[2]}));
  await cmd('next',{id:tickets[1]});
  await assert.rejects(cmd('next',{id:tickets[0]}));
});

test('同一断点只为可核对的中断签一张续票，未结回合继续等待',async t=>{
  const stateDir=mkdtempSync(join(tmpdir(),'fp-wave-retry-')),ids=['tes-2','tes-3'];
  let live=[];
  const open=()=>createWorklist(ids,{stateDir,walletClosed:()=>true,captureReader:async()=>live});
  let work=open();t.after(()=>{work.dispose();rmSync(stateDir,{recursive:true,force:true});});
  const cmd=(action,data={})=>work.change({action,...data},'tab');
  await cmd('spinTarget',{target:100});
  const items=[],windows=[];
  for (const [i,game] of ids.entries()) {
    const queued=await cmd('enqueue',{gameId:game,quantity:1});
    const task=queued.queue.next.id;
    const win=(await cmd('next',{id:task})).claimed.windowIds[0];
    const recording=(i+1).toString().repeat(32);
    work.spinTarget(win,game);
    work.spinCommand(win,{action:'read',batch:recording},()=>0);
    windows.push(win);items.push({originalWindowTask:task,game_id:game});
    live.push({game_id:game,available:true,open_windows:[],windows:[],errors:[],archived_batch_ids:[recording],
      archived_windows:[{window_id:win,batch_id:recording,end_reason:'recorder_interrupted'}]});
  }
  work.dispose();
  mkdirSync(join(stateDir,'批次'));
  writeFileSync(join(stateDir,'批次','原票.json'),JSON.stringify({items}));
  writeFileSync(join(stateDir,'自动开窗批次.json'),JSON.stringify({名单:'批次/原票.json'}));
  const seed=new DatabaseSync(join(stateDir,'worklist.sqlite'));
  seed.prepare("UPDATE spin_runs SET pending=? WHERE window_id=?").run('d'.repeat(32),windows[1]);
  seed.close();
  work=open();
  let state=await work.read('tab');
  assert.equal(state.queue.next?.gameId,ids[0]);
  assert.notEqual(state.queue.next.id,items[0].originalWindowTask);
  const next=state.queue.next.id;
  assert.equal((await work.read('tab')).queue.next.id,next);
  await cmd('next',{id:next});
  state=await work.read('tab');
  assert.equal(state.queue.next,null);
  assert.equal(state.queue.collectionWaves[0].members[0].originalId,items[0].originalWindowTask);
  assert.equal(state.queue.collectionWaves[0].members[0].failures,1);
});

test('普通队列有批次，同商户恢复实证到达前不自动重复执行入场失败票',async t=>{
  const game='tes-7', recording='f'.repeat(32);
  let restored=false,live=[];
  const work=createWorklist([game],{walletClosed:()=>true,captureReader:async()=>live,readRounds:()=>0,setupRestored:()=>restored});
  t.after(()=>work.dispose());
  const cmd=(action,data={})=>work.change({action,...data},'tab');
  await cmd('spinTarget',{target:8});
  const original=(await cmd('enqueue',{gameId:game,quantity:1})).queue.next.id;
  const win=(await cmd('next',{id:original})).claimed.windowIds[0];
  work.spinTarget(win,game);work.spinCommand(win,{action:'read',batch:recording},()=>0);
  work.spinCommand(win,{action:'fail_setup',reason:'setup_failed'},()=>0);
  work.closeWindow(win);
  live=[{game_id:game,available:true,windows:[],errors:[],open_windows:[],archived_batch_ids:[recording],
    archived_windows:[{window_id:win,batch_id:recording}]}];
  let state=await work.read('tab');
  assert.equal(state.queue.next,null);
  assert.equal(state.queue.collectionWaves[0].members[0].failures,1);
  restored=true;
  state=await work.read('tab');
  assert.equal(state.queue.next?.gameId,game);
  assert.equal(state.queue.next.target,8);
  assert.notEqual(state.queue.next.id,original);
  assert.equal((await work.read('tab')).queue.next.id,state.queue.next.id);
});

test('归档独立核销可恢复末导航未知的中断，保留商户断线、奖励和迟到回执门槛',async t=>{
  const stateDir=mkdtempSync(join(tmpdir(),'fp-wave-settlement-')),game='tes-53';
  let live=[],connected=false,walletMatches=true;
  const work=createWorklist([game],{stateDir,walletClosed:()=>true,setupRestored:()=>connected,
    matchesArchivedSettlement:()=>walletMatches,captureReader:async()=>live});
  const db=new DatabaseSync(join(stateDir,'worklist.sqlite'));
  t.after(()=>{db.close();work.dispose();rmSync(stateDir,{recursive:true,force:true});});
  const cmd=(action,data={})=>work.change({action,...data},'tab');
  await cmd('spinTarget',{target:20});
  const orig=(await cmd('enqueue',{gameId:game,quantity:1})).queue.next.id;
  const win=(await cmd('next',{id:orig})).claimed.windowIds[0],recording='b'.repeat(32),claim='e'.repeat(64);
  work.spinTarget(win,game);
  work.spinCommand(win,{action:'read',batch:recording},()=>0);
  db.prepare('UPDATE spin_runs SET entered=1,confirmed=7,claim_response_sha256=? WHERE window_id=?').run(claim,win);
  const protocol={window_id:win,batch_id:recording,game_id:game,round_open:null,source_sha256:'f'.repeat(64),observed_at:new Date().toISOString()};
  live=[{game_id:game,available:true,windows:[],open_windows:[],errors:[],archived_batch_ids:[recording],
    archived_windows:[{window_id:win,batch_id:recording,end_reason:'recorder_interrupted'}],protocol_evidence:[protocol]}];
  const next=async()=>(await work.read('tab')).queue.next;
  connected=true;
  assert.equal(await next(),null);
  const proof={window:win,batch:recording,game,expected:7,claim,recoveredRow:112};
  db.prepare('INSERT INTO archived_run_settlements VALUES (?,?,?)').run(win,JSON.stringify(proof),1);
  connected=false;
  assert.equal(await next(),null);
  connected=true;protocol.round_open=true;
  assert.equal(await next(),null);
  protocol.round_open=null;protocol.last_spin_row=113;
  assert.equal(await next(),null);
  protocol.last_spin_row=null;walletMatches=false;
  assert.equal(await next(),null);
  walletMatches=true;
  const continuation=await next();
  assert.equal(continuation?.confirmed,7);
  assert.equal(continuation.target,20);
  walletMatches=false;
  assert.equal(await next(),null);
  await assert.rejects(cmd('next',{id:continuation.id}),{statusCode:409});
  walletMatches=true;connected=false;
  assert.equal(await next(),null);
  connected=true;
  assert.equal((await cmd('next',{id:continuation.id})).claimed.id,continuation.id);
});
