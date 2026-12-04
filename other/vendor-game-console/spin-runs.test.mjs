import assert from 'node:assert/strict';
import {mkdtempSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test from 'node:test';
import {createWorklist} from './worklist.mjs';
import {events} from './browser-tests/panel-events.mjs';
import {randomBytes} from 'node:crypto';

test('Spin 目标按窗固定，保留待确认操作，只用本次已发布批次认定完成', async t => {
  const root = mkdtempSync(join(tmpdir(),'fp-round-state-'));
  const game = 'tes-108', a = 'a'.repeat(32), b = 'b'.repeat(32), batch = 'c'.repeat(32);
  let records = [], rounds = 5;
  const open = () => createWorklist([game],{stateDir:root,captureReader:async()=>records});
  let book = open();
  t.after(()=>{book.dispose();rmSync(root,{recursive:true,force:true});});
  const command = (id,action,opts={})=>book.spinCommand(id,{action,...opts},()=>rounds);
  const set = target => book.change({action:'spinTarget',target},'tab');
  await assert.rejects(set(-1)); await assert.rejects(set(1.5)); await assert.rejects(set(10000));
  assert.equal(book.spinTarget('0'.repeat(32),game),0);
  await set(2);
  assert.equal(book.spinTarget(a,game),2);
  await set(1);
  assert.equal(book.spinTarget(b,game),1);
  const policy = fields=>book.change({action:'watchdog',...fields},'tab');
  assert.deepEqual({...command(a,'read').watchdog},{entrySeconds:90,timeoutSeconds:null,maxRetries:2});
  await policy({timeoutSeconds:15});await policy({maxRetries:0});
  await assert.rejects(policy({timeoutSeconds:0,maxRetries:8}),{statusCode:400});
  await assert.rejects(policy({maxRetries:1.5}),{statusCode:400});
  assert.deepEqual({...command(b,'read').watchdog},{entrySeconds:90,timeoutSeconds:15,maxRetries:0});
  assert.equal(command(a,'read').target,2);
  command(a,'not_entered');
  book.missedEntry(b);
  assert.equal((await book.read('tab')).games[game].status,'not_entered');
  command(a,'ready');
  assert.equal(command(a,'claim',{expected:0,attempt:a}).granted,true);
  assert.equal(command(a,'claim',{expected:0,attempt:b}).granted,false);
  book.dispose(); book=open();
  assert.deepEqual({...command(a,'read').watchdog},{entrySeconds:90,timeoutSeconds:15,maxRetries:0});
  await policy({timeoutSeconds:null});
  assert.deepEqual({...command(a,'read').watchdog},{entrySeconds:90,timeoutSeconds:null,maxRetries:0});
  assert.equal(command(a,'read').phase,'awaiting');
  assert.equal(command(a,'read').confirmed,0);
  rounds++;
  assert.equal(command(a,'read').confirmed,1);
  assert.equal(command(a,'claim',{expected:0,attempt:a}).granted,false);
  assert.equal(command(a,'claim',{expected:1,attempt:b}).granted,true);
  assert.equal(command(a,'release',{attempt:a}).phase,'awaiting');
  assert.equal(command(a,'release',{attempt:b}).phase,'ready');
  assert.equal(command(a,'claim',{expected:1,attempt:a}).granted,true);
  rounds++;
  assert.equal(command(a,'save',{batch}).phase,'ready','只有 Spin 回执不能触发自动保存');
  records=[{game_id:game,available:false,errors:[],open_windows:[{id:a,ready:true}],windows:[{id:batch,fp_window_id:a,state:'recording'}],
    panel_evidence:events(game,a,batch)}];
  await book.read('tab');
  assert.equal(command(a,'save',{batch}).phase,'saving');
  assert.equal(command(a,'claim',{expected:2,attempt:b}).granted,false);
  book.closeWindow(b); book.closeWindow(a);
  records=[{game_id:game,session_count:1,file_count:2,available:true,errors:[],windows:[],open_windows:[],archived_batch_ids:[a]}];
  assert.notEqual((await book.read('tab')).games[game].status,'completed');
  records[0].archived_batch_ids.push(batch);
  records[0].archived_windows=[{batch_id:batch,window_id:a}];
  records[0].panel_evidence=events(game,a,batch);
  const state=await book.read('tab');
  assert.equal(state.games[game].status,'unmet','同款的另一个窗口仍在待补队列');
  assert.equal(state.queue.blocked.length,1);
  assert.equal(state.games[game].spinCount,2);
  assert.equal(state.games[game].canComplete,false);
  assert.equal(command(a,'read').phase,'completed');
  assert.equal(command(b,'read').phase,'not_entered');
});

test('已达局数但录制进程未收尾，从索引恢复的批次须核对，不能判为采集完成', async t=>{
  const root=mkdtempSync(join(tmpdir(),'fp-abrupt-last-round-')),game='tes-108';
  const win=randomBytes(16).toString('hex'),batch=randomBytes(16).toString('hex');
  let records=[],rounds=0;
  const book=createWorklist([game],{stateDir:root,captureReader:async()=>records});
  t.after(()=>{book.dispose();rmSync(root,{recursive:true,force:true});});
  const cmd=(action,fields={})=>book.spinCommand(win,{action,...fields},()=>rounds);
  await book.change({action:'spinTarget',target:1},'tab');
  book.spinTarget(win,game);
  cmd('read',{batch});cmd('ready');
  assert.ok(cmd('claim',{expected:0,attempt:win}).granted);
  rounds=1;
  assert.equal(cmd('read').confirmed,1);
  records=[{game_id:game,available:true,errors:[],windows:[],open_windows:[],session_count:1,
    file_count:2,archived_batch_ids:[batch],archived_windows:[{window_id:win,batch_id:batch,end_reason:'recorder_interrupted'}]}];
  const state=await book.read('tab');
  assert.equal(cmd('read').phase,'failed');
  assert.equal(cmd('read').reason,'archive_mismatch');
  assert.equal(state.games[game].captureComplete,false);
});

test('总窗口中断后按各窗剩余次数续抓，迟到的末局回执、重试和已完成窗口分别处理', async t=>{
  const id=()=>randomBytes(16).toString('hex'), group=id(), owner='new-tab';
  const games=['tes-1','tes-2','tes-3','tes-4'], wallet=new Map();
  const a=id(), b=id(), individual=id(), done=id(), batches=[id(),id(),id(),id()];
  let records=[];
  const root=mkdtempSync(join(tmpdir(),'fp-interrupted-'));
  const open=()=>createWorklist(games,{stateDir:root,captureReader:async()=>records,readRounds:id=>wallet.get(id) || 0});
  let book=open();
  t.after(()=>{book.dispose();rmSync(root,{recursive:true,force:true});});
  const action=(win,kind,opts={})=>book.spinCommand(win,{action:kind,...opts},id=>wallet.get(id) || 0);
  for (const [i,win] of [a,b,individual,done].entries()) {
    await book.change({action:'spinTarget',target:i===3?1:6},owner);
    book.spinTarget(win,games[i],group);
    action(win,'read',{batch:batches[i]}); action(win,'ready');
    const count=i===0?2:1;
    for (let n=0;n<count;n++) {
      action(win,'claim',{expected:n,attempt:id()});
      wallet.set(win,n+1); action(win,'read');
    }
  }
  action(a,'claim',{expected:2,attempt:id()});
  action(done,'save',{batch:batches[3]});
  book.closeWindow(individual); book.closeWindow(done);
  records=games.map((game_id,i)=>({game_id,windows:[],open_windows:[],available:true,session_count:1,
    file_count:5,errors:[],archived_batch_ids:[batches[i]],
    archived_windows:[{batch_id:batches[i],window_id:[a,b,individual,done][i],end_reason:i===1?'recorder_interrupted':'renderer_crashed'}]}));
  await book.read(owner); book.dispose(); book=open();
  wallet.set(a,3);
  const interrupted=await book.read(owner);
  const resume=interrupted.resume;
  assert.match(interrupted.queue.blocked.find(row=>row.gameId===games[0]).failureDetail,/渲染进程崩溃/);
  assert.match(interrupted.queue.blocked.find(row=>row.gameId===games[1]).failureDetail,/从暂存索引恢复/);
  assert.deepEqual(resume,{group,windows:[{gameId:games[0],remaining:3},{gameId:games[1],remaining:5}]});
  await book.change({action:'spinTarget',target:0},owner);
  await book.change({action:'enqueue',gameId:games[3],quantity:1},owner);
  const first=await book.change({action:'resumeInterrupted',group},owner);
  const second=await book.change({action:'resumeInterrupted',group},'other-tab');
  assert.equal(first.resumeBatches.length,2);
  assert.deepEqual(first.resumeBatches,second.resumeBatches);
  assert.equal(first.queue.next.gameId,games[3]);
  const prioritized=await book.change({action:'resumeInterrupted',group,prioritize:true},owner);
  assert.deepEqual(prioritized.resumeBatches,first.resumeBatches);
  assert.equal(prioritized.queue.next.gameId,games[0]);
  const claimed=[];
  for (const batchId of first.resumeBatches) {
    const {claimed:c}=await book.change({action:'next',id:batchId},owner);
    claimed.push(c);
    const win=c.windowIds[0];
    assert.ok(![a,b].includes(win));
    assert.equal(book.spinTarget(win,c.gameId,id()),c.gameId===games[0]?3:5);
    assert.deepEqual((await book.change({action:'next',id:batchId},owner)).claimed.windowIds,[win]);
  }
  assert.equal((await book.read(owner)).resume,null);
  assert.equal((await book.read(owner)).spinTarget,0);
  assert.equal((await book.read(owner)).queue.next.gameId,games[3]);
});

test('整个工作台中断时可按本次任务续抓剩余菜单，继承已达标的 Spin',async t=>{
  const game='tes-123',win='c'.repeat(32),batch='a'.repeat(32),group='f'.repeat(32);
  let rounds=0,records=[];
  const work=createWorklist([game],{captureReader:async()=>records,readRounds:()=>rounds});
  t.after(()=>work.dispose());
  await work.change({action:'spinTarget',target:1},'tab');
  work.spinTarget(win,game,group);
  const spin=(action,data={})=>work.spinCommand(win,{action,...data},()=>rounds);
  spin('read',{batch});spin('ready');spin('claim',{expected:0,attempt:'d'.repeat(32)});
  rounds=1;assert.equal(spin('read').confirmed,1);
  records=[{game_id:game,available:true,session_count:1,file_count:1,open_windows:[],windows:[],errors:[],
    archived_batch_ids:[batch],archived_windows:[{window_id:win,batch_id:batch}],panel_evidence:events(game,win,batch,['rules'])}];
  assert.deepEqual((await work.read('tab')).resume,{group,windows:[{gameId:game,remaining:0}]});
  const recovery=await work.change({action:'resumeInterrupted',group},'tab');
  const next=(await work.change({action:'next',id:recovery.resumeBatches[0]},'tab')).claimed;
  assert.deepEqual([next.confirmed,next.target,next.conditions.missing],[1,1,['paytable']]);
  assert.equal(work.spinTarget(next.windowIds[0],game),0);
});

test('连续两次整页中断仍可单独续抓较早一组，重复操作不会重复分配预算',async t=>{
  const ids=['tes-1','tes-2'], groups=['a'.repeat(32),'b'.repeat(32)], records=[];
  const book=createWorklist(ids,{captureReader:async()=>records,readRounds:()=>0});
  t.after(()=>book.dispose());
  await book.change({action:'spinTarget',target:20,mode:'dynamic'},'t');
  for (const [i,game] of ids.entries()) {
    const windowId=String(i+1).repeat(32), batch=String(i+3).repeat(32);
    book.spinTarget(windowId,game,groups[i]);
    book.spinCommand(windowId,{action:'read',batch},()=>0);
    records.push({game_id:game,windows:[],open_windows:[],errors:[],available:true,session_count:1,file_count:1,
      archived_batch_ids:[batch],archived_windows:[{window_id:windowId,batch_id:batch}]});
    await book.read('t');
  }
  const state=await book.read('t');
  assert.deepEqual(state.resumeGroups.map(row=>row.group),groups.slice().reverse());
  assert.equal(state.resume.group,groups[1]);
  const older=await book.change({action:'resumeInterrupted',group:groups[0]},'t');
  assert.deepEqual(older.queue.pending.map(r=>r.gameId),[ids[0]]);
  assert.deepEqual((await book.change({action:'resumeInterrupted',group:groups[0]},'t')).resumeBatches,older.resumeBatches);
});

test('同一任务多窗的协议不拼接，决定等待续局的状态只取原窗当前录制',async t=>{
  const gid='tes-11',left='a'.repeat(32),right='b'.repeat(32);
  const row={game_id:gid,windows:[],open_windows:[],archived_windows:[],errors:[],available:false,protocol_evidence:[]};
  const w=createWorklist([gid],{captureReader:async()=>[row]});
  t.after(()=>w.dispose());
  await w.change({action:'spinTarget',target:1},'t');
  const q=(await w.change({action:'enqueue',gameId:gid,quantity:2},'t')).queue.next;
  const [a,b]=(await w.change({action:'next',id:q.id},'t')).claimed.windowIds;
  const checks={startup:true,gameInfo:true,paidRounds:true,winning:false,losing:true,wallet:true};
  const e=(id,batch,values,open)=>({game_id:gid,window_id:id,batch_id:batch,source_sha256:'e'.repeat(64),
    observed_at:'2026-11-28T09:30:00Z',checks:values,round_open:open});
  row.windows=[{fp_window_id:a,id:left,state:'recording'},{fp_window_id:b,id:right,state:'recording'}];
  row.protocol_evidence=[e(a,left,checks,true),e(b,right,{...checks,winning:true,losing:false},false)];
  w.spinTarget(a,gid);w.spinTarget(b,gid);await w.read('t');
  const read=(id,batch)=>w.spinCommand(id,{action:'read',batch},()=>0).conditions;
  assert.equal(read(a,left).protocol.observed,false);
  assert.equal(read(a,left).activeProtocol.roundOpen,true);
  assert.equal(read(b,right).activeProtocol.roundOpen,false);
  const counts=p=>[p.winningRounds,p.losingRounds,p.holdoutPaidSteps,p.holdoutZeroSteps];
  assert.deepEqual(counts(read(a,left).protocol),[null,null,null,null],'历史记录缺字段时保持未知');
  Object.assign(row.protocol_evidence[0],{winning_rounds:0,losing_rounds:8,holdout_paid_steps:0,holdout_zero_steps:2,entry_row:15,open_step_sha256:'c'.repeat(64),open_response_sha256:'f'.repeat(64)});
  Object.assign(row.protocol_evidence[1],{winning_rounds:4,losing_rounds:5,holdout_paid_steps:2,holdout_zero_steps:3,entry_row:27});
  row.protocol_evidence[1].checks.losing=true;
  const state=await w.read('t');
  assert.deepEqual(counts(state.games[gid].conditions.protocol),[4,5,2,3],'取第二个窗的同一导航，不相加');
  assert.deepEqual(counts(read(a,left).protocol),[4,5,2,3]);
  assert.deepEqual(counts(read(a,left).activeProtocol),[0,8,0,2],'原窗的可靠零值保留');
  assert.equal(read(a,left).activeProtocol.entryRow,15);
  assert.equal(read(a,left).activeProtocol.openStepSha256,'c'.repeat(64));
  assert.equal(read(a,left).activeProtocol.openResponseSha256,'f'.repeat(64));
  assert.equal(read(b,right).activeProtocol.openStepSha256,null);
  row.protocol_evidence[0].checking=true;await w.read('t');
  assert.equal(read(a,left).activeProtocol.openStepSha256,null);
  assert.equal(read(a,left).activeProtocol.openResponseSha256,null);
  assert.deepEqual(counts(read(a,left).activeProtocol),[null,null,null,null],'有新响应在解析时不把旧计数当成当前结果');
  assert.equal(read(a,left).protocol.observed,true);
  assert.equal(read(a,left).activeProtocol.roundOpen,true);
  row.protocol_evidence=[row.protocol_evidence[1]];await w.read('t');
  assert.equal(read(a,left).activeProtocol,null,'切换导航后不得沿用该窗旧报告');
});
