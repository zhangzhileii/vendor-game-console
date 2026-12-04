import assert from 'node:assert/strict';
import {randomBytes} from 'node:crypto';
import {mkdirSync,mkdtempSync,rmSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import test from 'node:test';
import {events} from './browser-tests/panel-events.mjs';
import {createWorklist} from './worklist.mjs';
import {createBatchSampling} from './batch-sampling.mjs';

test('持续采样实时跟随队列，移出、固定次数、已转交或已有续窗均不放行',t=>{
  const db=new DatabaseSync(':memory:');
  t.after(()=>db.close());
  db.exec(`CREATE TABLE queue_items(batch_id,game_id,phase,spin_mode);
    CREATE TABLE queue_slots(batch_id,window_id,returned_to,source_id);
    INSERT INTO queue_items VALUES(1,'A','current','dynamic');
    INSERT INTO queue_slots VALUES(1,'w',NULL,NULL)`);
  const eligible=createBatchSampling(db);
  assert.equal(eligible('w','A'),true);
  assert.equal(eligible('w','B'),false);
  db.exec("UPDATE queue_items SET phase='removed'");
  assert.equal(eligible('w','A'),false);
  db.exec("UPDATE queue_items SET phase='current',spin_mode='fixed'");
  assert.equal(eligible('w','A'),false);
  db.exec("UPDATE queue_items SET spin_mode='dynamic'; UPDATE queue_slots SET returned_to='other'");
  assert.equal(eligible('w','A'),false);
  db.exec("UPDATE queue_slots SET returned_to=NULL; INSERT INTO queue_slots VALUES(1,'new',NULL,'w')");
  assert.equal(eligible('w','A'),false);
  assert.equal(eligible('new','A'),true);
});

const id=()=>randomBytes(16).toString('hex');

test('关闭绑定已开始写盘时等待实际结果，迟到成功与写盘失败分别处理',async()=>{
  const {readFileSync}=await import('node:fs');
  const {runInNewContext}=await import('node:vm');
  const source=readFileSync(new URL('./public/app.js',import.meta.url),'utf8');
  const start=source.indexOf('  function captureBinding('),end=source.indexOf('  function endCapture(',start);
  assert.ok(start>=0 && end>start);
  for(const fail of [false,true]){
    const timers=new Map();
    let finish;
    const window={__fpCaptureClose:()=>new Promise((ok,bad)=>{finish=fail?bad:ok;})};
    const bind=runInNewContext(source.slice(start,end)+';captureBinding',{window,
      setTimeout(fn){timers.set(fn,fn);return fn;},clearTimeout(fn){timers.delete(fn);}});
    const result=bind('__fpCaptureClose','窗');
    await Promise.resolve();
    assert.equal(timers.size,0);
    finish({status:'stopped'});
    if(fail)await assert.rejects(result,/未确认/);
    else assert.equal((await result).status,'stopped');
  }
});

test('归档已完成但窗位尚未释放时拒绝新局',async t=>{
  const f=fixture(t),[a]=await f.start(5,1);
  a.archive(false);
  await f.read();
  assert.equal(a.api('claim',{attempt:id(),expected:0}).granted,false);
});

const sha=n=>String(n).padStart(64,'0');
const game='tes-108';
function batchPolicy(dir,tasks,removed={}) {
  const folder=join(dir,'本批');
  mkdirSync(folder,{recursive:true});
  writeFileSync(join(folder,'原开窗队列清单.json'),JSON.stringify({games:tasks,removedCatalogTickets:removed}));
  writeFileSync(join(dir,'持续采集原队列.json'),JSON.stringify({batch:'本批'}));
}
function reportModelGap(w,n,overrides={},rule={}) {
  w.report(n,'needs_adapter',{entry_sha256:sha(22),blocked:false,checks:{startup:true,gameInfo:true,paidRounds:true,
    winning:true,losing:true,wallet:true},paid_rounds:n,observed_steps:n,rule_readiness:{
      entry_row:1,through_spin_row:n+3,source_sha256:sha(9),checked_steps:n,checked_rounds:n,status:'needs_adapter',
      action:'needs_adapter',current:true,failure_code:'unmatched_grouped_ways',reason:'本款计奖方式尚未匹配',...rule},...overrides});
}
function fixture(t,stateDir,gameId=game,enter=true) {
  const row={game_id:gameId,available:true,session_count:0,file_count:0,errors:[],windows:[],open_windows:[],
    archived_windows:[],archived_batch_ids:[],protocol_evidence:[],panel_evidence:[]};
  const rounds=new Map();
  const book=createWorklist([gameId,'tes-2'],{stateDir,captureReader:async()=>[row],readRounds:id=>rounds.get(id)||0});
  t.after(()=>book.dispose());
  const work=(action,p={})=>book.change({action,...p},'tab');
  async function start(cap,quantity=1,mode='dynamic'){
    await work('spinTarget',{target:cap,mode});
    const batch=(await work('enqueue',{gameId,quantity})).queue.next;
    const claimed=(await work('next',{id:batch.id})).claimed;
    return claimed.windowIds.map(win=>open(win));
  }
  function open(win){
    const batch=id(),api=(action,p={})=>book.spinCommand(win,{action,...p},()=>rounds.get(win)||0);
    book.spinTarget(win,gameId);
    row.windows.push({id:batch,fp_window_id:win,state:'recording'});
    row.open_windows.push({id:win,ready:true});
    api('read',{batch});if(enter)api('ready');
    function report(n,status='needs_capture',extra={}) {
      row.protocol_evidence=row.protocol_evidence.filter(p=>p.window_id!==win);
      row.protocol_evidence.push({game_id:gameId,window_id:win,batch_id:batch,entry_row:1,source_sha256:sha(9),
        last_response_sha256:sha(n),last_spin_row:n+3,round_open:false,observed_at:new Date().toISOString(),rule_readiness:{
          current:true,status,entry_row:1,through_spin_row:n+3,checked_steps:12,checked_rounds:9,source_sha256:sha(8),reason:'等待独立有奖留样'},...extra});
    }
    function pay(n) {
      assert.equal(api('claim',{expected:n-1,attempt:id()}).granted,true);
      rounds.set(win,n);api('read',{batch});
    }
    function archive(close=true){
      row.windows=row.windows.filter(w=>w.id!==batch);row.open_windows=row.open_windows.filter(w=>w.id!==win);
      row.archived_windows.push({window_id:win,batch_id:batch});row.archived_batch_ids.push(batch);
      row.session_count++;row.file_count++;if(close)book.closeWindow(win);
    }
    return {win,batch,api,pay,report,archive,menus:()=>row.panel_evidence.push(...events(gameId,win,batch))};
  }
  return {book,row,start,open,work,rounds,read:()=>book.read('tab')};
}

test('原票后继结算齐全时等待最新回包后继续，达到原上限归档保留缺口',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'fp-sample-scope-'));
  const f=fixture(t,dir),[first]=await f.start(20);
  t.after(()=>rmSync(dir,{force:true,recursive:true}));
  first.report(0);
  const root=(await f.read()).queue.active[0].id;
  first.menus();
  for(let i=1;i<=8;i++) first.pay(i);
  reportModelGap(first,8,{blocked:true}); await f.read();
  assert.equal(first.api('archive_gap',{batch:first.batch,entry:1,expected:8,kind:'needs_adapter'}).reason,'needs_adapter');
  first.archive();await f.read();
  const retry=(await f.work('retry',{id:root})).queue.next;
  const child=f.open((await f.work('next',{id:retry.id})).claimed.windowIds[0]);
  batchPolicy(dir,[{gameId:game,tasks:[{id:root,spinMode:'dynamic'}]}]);
  assert.equal(child.api('read').target,12);
  child.menus();
  for(let n=1;n<=8;n++) child.pay(n);
  reportModelGap(child,8);await f.read();
  assert.equal(child.api('read').decision.action,'collect_samples');
  reportModelGap(child,8,{}, {failure_code:'verified_payout_missing_generator'});await f.read();
  assert.equal(child.api('read').decision.action,'collect_samples');
  reportModelGap(child,8,{round_open:true}, {failure_code:'verified_payout_missing_generator'});await f.read();
  assert.notEqual(child.api('read').decision.action,'collect_samples');
  reportModelGap(child,8);await f.read();
  const archive=(n)=>child.api('archive_gap',{batch:child.batch,entry:1,expected:n,kind:'needs_adapter'});
  assert.equal(archive(8).phase,'ready');
  assert.equal(child.api('claim',{expected:8,attempt:id()}).granted,true);
  assert.equal(child.api('read').decision.action,'wait','钱包未回执，不能继续');
  assert.equal(archive(8).phase,'awaiting');
  f.rounds.set(child.win,9);
  assert.equal(child.api('read').decision.action,'wait','新钱包回执仍需本次游戏正文');
  reportModelGap(child,9);await f.read();
  assert.equal(child.api('read').decision.action,'collect_samples');
  for(let n=10;n<=12;n++) {
    child.pay(n);reportModelGap(child,n);await f.read();
  }
  assert.equal(child.api('claim',{expected:12,attempt:id()}).granted,false);
  assert.equal(archive(12).reason,'needs_adapter');
  child.archive();const done=await f.read();
  assert.equal(done.queue.blocked[0].confirmed,20);
  assert.equal(done.queue.pending.length,0);
  assert.equal(done.games[game].captureComplete,false);
  assert.equal(done.games[game].canComplete,false);
  assert.equal(done.recentWindowResults[0].archived,true);
});

test('旧名单不再限制当前动态窗，规则、回包与钱包必须逐项匹配',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'fp-sample-proof-'));
  const f=fixture(t,dir),[w]=await f.start(12);
  t.after(()=>rmSync(dir,{force:true,recursive:true}));
  w.report(0);
  const root=(await f.read()).queue.active[0].id;
  for(let n=1;n<=8;n++) w.pay(n);
  w.menus();reportModelGap(w,8);await f.read();
  const task={id:root,spinMode:'dynamic'};
  for(const [scope,removed] of [
    [[{gameId:game,tasks:[{...task,id:id()}]}],{}],
    [[{gameId:'tes-2',tasks:[task]}],{}],
    [[{gameId:game,tasks:[task]}],{[game]:root}],
  ]) {
    batchPolicy(dir,scope,removed);assert.equal(w.api('read').decision.action,'collect_samples');
  }
  batchPolicy(dir,[{gameId:game,tasks:[task]}]);
  assert.equal(w.api('read').decision.action,'collect_samples');
  for(const [override,rule] of [
    [{checks:{startup:true,gameInfo:true,wallet:false}},{}],[{round_open:true},{}],[{blocked:true},{}],
    [{last_response_sha256:null},{}],[{entry_sha256:null},{}],[{targeted_menu:{matched_version:true}},{}],[{}, {through_spin_row:3}],
    [{}, {source_sha256:sha(11)}],[{}, {checked_steps:7}],[{}, {checked_rounds:3}],
    [{}, {failure_code:'unknown_field'}],[{}, {action:'review',status:'failed'}],
  ]) {
    reportModelGap(w,8,override,rule);await f.read();
    assert.equal(w.api('claim',{expected:8,attempt:id()}).granted,false);
  }
});

test('同父局奖励恢复用尽才留存未结算原件，过期入场、其他游戏和未核对的票据不关闭',async t=>{
  for(const gid of ['tes-18','tes-26','tes-29','tes-86','tes-108']){
    const f=fixture(t,undefined,gid),[w]=await f.start(5);
    w.pay(1);w.report(1,'needs_capture',{blocked:true,round_open:null,reward_activity:5,reward_step_sha256:sha(31)});await f.read();
    const params={batch:w.batch,phase:'ready',expected:1,entry:1,row:4,retries:2,seconds:20,activity:5,step:sha(31)};
    for(const stale of [{entry:2},{row:3},{expected:0},{batch:id()},{retries:1},{seconds:2},{step:sha(30)},{activity:4}])
      assert.equal(w.api('reward_timeout',{...params,...stale}).phase,'ready');
    // 仍是同一条普通 Spin。首先只有奖励请求到达，然后同父局奖励回包出现。
    w.report(1,'needs_capture',{blocked:true,round_open:null,reward_activity:6,reward_step_sha256:sha(31)});await f.read();
    assert.equal(w.api('reward_timeout',params).phase,'ready');
    w.report(1,'needs_capture',{blocked:true,round_open:null,reward_activity:7,reward_step_sha256:sha(32)});await f.read();
    assert.equal(w.api('reward_timeout',{...params,activity:6}).phase,'ready');
    assert.equal(w.api('reward_timeout',{...params,activity:7}).phase,'ready');
    const result=w.api('reward_timeout',{...params,activity:7,step:sha(32)});
    assert.equal(result.confirmed,1);
    if(gid==='tes-108')assert.equal(result.phase,'ready');
    else{
      assert.equal(result.phase,'failed');assert.equal(result.reason,'reward_timeout');
      assert.match(result.failureDetail,/奖励局尚未结算.*20 秒.*2 次/);
      assert.equal(result.rewardTimeoutRevision,7);
      assert.equal(w.api('reward_recheck',{batch:w.batch}).phase,'failed');
      w.report(1,'needs_capture',{blocked:true,round_open:null,reward_activity:8,reward_step_sha256:sha(33)});await f.read();
      assert.equal(w.api('reward_recheck',{batch:id()}).phase,'failed');
      assert.equal(w.api('reward_recheck',{batch:w.batch}).phase,'ready');
    }
  }
});

test('星旅淘金在钱包票据待核销时继续等待，同会话重试耗尽也不结束原窗',async t=>{
  const f=fixture(t,undefined,'tes-86'),[w]=await f.start(5);
  assert.equal(w.api('claim',{expected:0,attempt:id()}).granted,true);
  w.report(1,'needs_capture',{blocked:false,round_open:true,reward_activity:5,reward_step_sha256:sha(31)});await f.read();
  const p={batch:w.batch,phase:'awaiting',expected:0,entry:1,row:4,retries:2,seconds:20,activity:5,step:sha(31)};
  assert.equal(w.api('reward_timeout',p).phase,'awaiting');
  f.rounds.set(w.win,1);
  assert.equal(w.api('read').confirmed,1);
  assert.equal(w.api('read').phase,'ready');
});

test('奖励超时留存待核对的钱包票据，迟到正式回执仅核销原票一次',async t=>{
  const f=fixture(t,undefined,'tes-29'),[w]=await f.start(5);
  assert.equal(w.api('claim',{expected:0,attempt:id()}).granted,true);
  w.report(1,'needs_capture',{blocked:true,round_open:null,reward_activity:5,reward_step_sha256:sha(31)});await f.read();
  const p={batch:w.batch,phase:'awaiting',expected:0,entry:1,row:4,retries:2,seconds:20,activity:5,step:sha(31)};
  assert.equal(w.api('reward_timeout',{...p,phase:'ready'}).phase,'awaiting');
  assert.match(w.api('reward_timeout',p).failureDetail,/钱包票据仍待核对/);
  f.rounds.set(w.win,1);
  assert.equal(w.api('read').confirmed,1);assert.equal(w.api('read').confirmed,1);
  assert.equal(w.api('read').phase,'failed');
});

test('动态模式在上限内认本窗最新闭局，末次刚达标可保存；同任务多窗各自核对',async t=>{
  const f=fixture(t),[a,b]=await f.start(2,2);
  a.pay(1);a.menus();a.report(1,'ready');
  await f.read();
  assert.equal(a.api('read').captureReady,true);
  assert.equal(b.api('read').captureReady,false);
  assert.equal(a.api('save',{batch:a.batch,responseSha256:sha(1)}).phase,'ready');
  a.pay(2);a.report(2,'ready');await f.read();
  assert.equal(a.api('save',{batch:a.batch}).phase,'ready');
  assert.equal(a.api('save',{batch:a.batch,responseSha256:sha(2)}).phase,'saving');
  a.archive();
  const live=await f.read();
  assert.deepEqual(live.queue.active[0].conditions.observed,[]);
  assert.deepEqual(live.games[game].conditions.observed,[]);
  assert.equal(a.api('read').phase,'completed');
  assert.deepEqual(live.recentWindowResults.map(r=>[r.windowId,r.status,r.confirmed,r.archived]),[[a.win,'success',2,true]]);
  b.menus();b.report(0,'needs_capture');await f.read();
  b.pay(1);b.report(11,'needs_capture');await f.read();
  b.pay(2);b.report(11,'ready');await f.read();
  assert.equal(b.api('read').captureReady,false,'钱包已确认两局，上一局回包不能保存');
  b.report(12,'ready',{checking:true});await f.read();
  assert.equal(b.api('save',{batch:b.batch,responseSha256:sha(12)}).phase,'ready');
  b.report(12,'ready');await f.read();
  assert.equal(b.api('limit',{batch:b.batch,responseSha256:sha(12)}).phase,'saving','上限最后一局达标优先成功');
  b.archive();
  const done=await f.read();
  assert.equal(done.games[game].captureComplete,true);
  assert.equal(done.games[game].spinCount,4);
  assert.deepEqual([done.games[game].conversion.spinConfirmed,done.games[game].conversion.spinTarget],[4,4]);
  assert.equal(done.games[game].canComplete,false);
});

test('动态窗口在上限前拒绝旧页面的超时终止请求，迟到回执只计一次',async t=>{
  const f=fixture(t),[w]=await f.start(3);
  const fail=reason=>w.api('fail',{reason,expected:1,batch:w.batch});
  w.pay(1);
  assert.equal(fail('game_stalled').phase,'ready');
  assert.equal(w.api('claim',{expected:1,attempt:id()}).granted,true);
  for (const reason of ['receipt_timeout','rejected_unreconciled']) assert.equal(fail(reason).phase,'awaiting');
  assert.equal(w.api('claim',{expected:1,attempt:id()}).granted,false);
  f.rounds.set(w.win,2);
  assert.equal(fail('receipt_timeout').confirmed,2);
  assert.equal(w.api('read').phase,'ready');
  w.pay(3);
  assert.equal(w.api('limit',{batch:w.batch}).phase,'failed');
  w.archive();
  assert.equal((await f.read()).queue.blocked[0].confirmed,3);
});

test('同商户双窗超时串行复测，迟到回执回到原窗',async t=>{
  const f=fixture(t),[a,b]=await f.start(5,2);
  const attempts=[id(),id()];
  for (const [i,w] of [a,b].entries()) assert.equal(w.api('claim',{attempt:attempts[i],expected:0}).granted,true);
  const probe=w=>w.api('recover_connection',{batch:w.batch,expected:0,phase:'awaiting'});
  assert.equal(probe(a).allowRecovery,true);
  assert.equal(probe(b).allowRecovery,false);
  const timeout={batch:a.batch,phase:'awaiting',expected:0,seconds:20,retries:2,attempt:attempts[0],activity:null,lastRow:null};
  assert.equal(a.api('recovery_exhausted',{...timeout,attempt:id()}).phase,'awaiting');
  assert.equal(a.api('recovery_exhausted',timeout).reason,'awaiting_reconciliation');
  a.archive();
  assert.equal(probe(b).allowRecovery,true);
  f.rounds.set(a.win,1);
  assert.equal(a.api('read').confirmed,1);
  assert.equal(a.api('read').confirmed,1);
});

test('同一窗根据规则原件和样本决定能否投注，缺初始化只准补录一次',async t=>{
  const f=fixture(t),[w]=await f.start(2000);
  const claim=()=>w.api('claim',{expected:0,attempt:id()});
  async function observe(action,panels=[]) {
    w.report(0,'needs_capture',{rule_readiness:{status:'needs_capture',current:true,entry_row:1,
      action,panels,reason:'本次原件核对',source_sha256:sha(9)}});
    await f.read();
  }
  await observe('open_panels',['rules']);
  assert.deepEqual(w.api('read').decision.panels,['rules']);
  assert.equal(claim().granted,false);
  await observe('collect_samples');
  const attempt=id();
  assert.equal(w.api('claim',{expected:0,attempt}).granted,true);
  w.api('release',{attempt});
  await observe('reload_entry');
  const bound={batch:w.batch,entry:1,kind:'reload_entry',expected:0};
  assert.equal(claim().granted,false);
  assert.equal(w.api('recover_evidence',{...bound,batch:id()}).recoverEntry,undefined);
  assert.equal(w.api('recover_evidence',bound).recoverEntry,true);
  assert.equal(w.api('recover_evidence',bound).recoverEntry,undefined);
  assert.equal(w.api('archive_gap',{...bound,entry:2}).phase,'ready');
  assert.equal(w.api('archive_gap',bound).reason,'reload_entry');
  assert.equal(w.api('read').phase,'failed');
  assert.equal(claim().granted,false);
  w.archive();
  const state=await f.read();
  assert.equal(state.queue.pending.length,0);
  assert.equal(state.queue.blocked[0].adaptation.kind,'reload_entry');
});

for (const gameId of ['tes-110','tes-118']) test(gameId+' 暖启动免费局结清后只凭同窗最新原包额外重进一次',async t=>{
  const f=fixture(t,undefined,gameId),[w]=await f.start(2000);
  const bound={batch:w.batch,entry:1,kind:'reload_entry',expected:0};
  async function observe(receipt,extra={}) {
    w.report(8,'needs_capture',{checks:{startup:true,gameInfo:false},round_open:false,last_response_sha256:sha(8),
      ...(receipt ? {settled_reward_sha256:receipt} : {}),rule_readiness:{current:true,status:'needs_capture',
        entry_row:1,action:'reload_entry',source_sha256:sha(9),reason:'重新核对入场'},...extra});
    await f.read();
  }
  await observe(null);
  assert.equal(w.api('recover_evidence',bound).recoverEntry,true);
  await observe(null,{round_open:true});
  assert.equal(w.api('archive_gap',bound).phase,'ready');
  await observe(sha(7));
  assert.equal(w.api('read').rewardEntryReceipt,undefined);
  await observe(sha(8),{round_open:true});
  assert.equal(w.api('read').rewardEntryReceipt,undefined);
  await observe(sha(8));
  assert.equal(w.api('read').rewardEntryReceipt,sha(8));
  assert.equal(w.api('read').decision.action,'reload_entry');
  assert.equal(w.api('recover_evidence',{...bound,rewardReceipt:sha(7)}).recoverEntry,undefined);
  assert.equal(w.api('recover_evidence',{...bound,rewardReceipt:sha(8)}).recoverEntry,true);
  assert.equal(w.api('recover_evidence',{...bound,rewardReceipt:sha(8)}).recoverEntry,undefined);
  await observe(sha(9),{last_response_sha256:sha(9)});
  assert.equal(w.api('read').rewardEntryReceipt,undefined);
});

for(const gap of ['open_panels','review']) test(gap+' 保留原因、原件和原有局数，旧版延后标记也不能再发 Spin',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'fp-held-gap-'));
  const f=fixture(t,dir),db=new DatabaseSync(join(dir,'worklist.sqlite'));
  t.after(()=>{db.close();rmSync(dir,{recursive:true,force:true});});
  const [w]=await f.start(2000);
  w.pay(1);
  const reason=gap==='open_panels'?'缺少原版赔付表正文':'该步派彩与原包金额不符';
  w.report(1,'needs_capture',{rule_readiness:{status:gap==='review'?'failed':'needs_capture',
    current:true,entry_row:1,action:gap,reason,panels:gap==='open_panels'?['paytable']:[]}});
  db.prepare('UPDATE spin_runs SET deferred_action=?,deferred_entry=1 WHERE window_id=?').run(gap,w.win);
  await f.read();
  assert.equal(w.api('read').decision.action,gap);
  assert.equal(w.api('claim',{expected:1,attempt:id()}).granted,false);
  assert.equal(w.api('archive_gap',{batch:w.batch,entry:1,expected:1,kind:gap}).failureDetail,reason);
  w.archive();
  const result=await f.read();
  assert.equal(result.queue.blocked[0].issueKind,gap);
  assert.deepEqual([result.queue.pending.length,result.queue.blocked[0].confirmed,result.recentWindowResults[0].archived],[0,1,true]);
});

test('待适配的在途票据等待真实回执后归档，固定局数仍独立执行',async t=>{
  const f=fixture(t),[w]=await f.start(2000);
  const attempt=id();
  assert.equal(w.api('claim',{expected:0,attempt}).granted,true);
  w.report(1,'needs_adapter');await f.read();
  const stop={batch:w.batch,expected:0,kind:'needs_adapter',entry:1};
  assert.equal(w.api('archive_gap',{...stop,expected:2}).phase,'awaiting');
  assert.equal(w.api('archive_gap',stop).phase,'awaiting');
  assert.equal(w.api('claim',{expected:0,attempt:id()}).granted,false);
  f.rounds.set(w.win,1);
  assert.equal(w.api('read').confirmed,1);
  assert.equal(w.api('read').phase,'ready');
  assert.equal(w.api('archive_gap',{...stop,expected:1}).reason,'needs_adapter');
  const fixed=fixture(t),[other]=await fixed.start(1,1,'fixed');
  other.report(1,'needs_adapter');await fixed.read();
  assert.equal(other.api('claim',{expected:0,attempt:id()}).granted,true);
});

test('待适配停止新投注，等待未结奖励，忽略过期判断并归档本窗原件',async t=>{
  const f=fixture(t),[a]=await f.start(20,1);
  assert.equal(a.api('claim',{expected:0,attempt:id()}).granted,true);
  a.report(1,'needs_adapter');await f.read();
  assert.equal(a.api('read').phase,'awaiting');
  f.rounds.set(a.win,1);
  a.report(2,'needs_adapter',{round_open:true});await f.read();
  assert.equal(a.api('read').phase,'ready');
  assert.equal(a.api('claim',{expected:1,attempt:id()}).granted,false);
  const stop={batch:a.batch,expected:1,entry:1,kind:'needs_adapter'};
  assert.equal(a.api('archive_gap',stop).phase,'ready');
  a.report(3,'needs_adapter',{entry_row:200});await f.read();
  assert.equal(a.api('read').phase,'ready');
  a.report(4,'needs_adapter',{checking:true});await f.read();
  assert.equal(a.api('archive_gap',stop).phase,'ready');
  a.report(5,'needs_adapter');await f.read();
  const running=a.api('read');
  assert.deepEqual([running.phase,running.decision.action,running.confirmed,running.target],['ready','needs_adapter',1,20]);
  const job=(await f.read()).queue.active[0].adaptation.id;
  assert.equal(a.api('claim',{expected:1,attempt:id()}).granted,false);
  a.report(6,'needs_adapter');await f.read();a.api('read');
  assert.equal((await f.read()).queue.active[0].adaptation.id,job);
  assert.equal(a.api('archive_gap',stop).reason,'needs_adapter');
  a.archive();
  const book=await f.read();
  assert.equal(book.queue.blocked[0].adaptation.id,job);
  assert.equal(book.queue.blocked[0].confirmed,1);
  assert.equal(book.queue.pending.length,0);
});

test('达到上限时旧版超时请求也不能关掉仍有奖励续步的待适配窗',async t=>{
  const f=fixture(t),[w]=await f.start(1);
  w.pay(1);w.report(1,'needs_adapter',{round_open:true});await f.read();
  assert.equal(w.api('limit',{batch:w.batch,expected:1,cause:'round_timeout'}).phase,'ready');
  w.report(2,'needs_adapter',{round_open:false});await f.read();
  assert.equal(w.api('archive_gap',{batch:w.batch,expected:1,entry:1,kind:'needs_adapter'}).reason,'needs_adapter');
});

test('续抓窗提前关闭后保留具体原因、本窗与继承次数，移出队列及重启后仍可查',async t=>{
  const root=mkdtempSync(join(tmpdir(),'fp-window-results-'));
  const f=fixture(t,root);
  t.after(()=>rmSync(root,{recursive:true,force:true}));
  const [first]=await f.start(20);
  first.pay(1);first.pay(2);first.archive();
  const old=(await f.read()).queue.blocked[0];
  const retry=(await f.work('retry',{id:old.id})).queue.next;
  const win=f.open((await f.work('next',{id:retry.id})).claimed.windowIds[0]);
  const reason='初始化回合含有尚未适配的字段 hr。';
  win.report(1,'needs_adapter',{rule_readiness:{current:true,status:'needs_adapter',entry_row:1,through_spin_row:4,reason}});
  assert.deepEqual((await f.read()).recentWindowResults.map(r=>r.windowId),[first.win]);
  assert.equal(win.api('read').decision.reason,reason);
  assert.equal(win.api('archive_gap',{batch:win.batch,expected:0,entry:1,kind:'needs_adapter'}).reason,'needs_adapter');
  win.archive();
  let book=await f.read();
  assert.deepEqual(book.recentWindowResults.map(r=>[r.windowId,r.confirmed,r.carried,r.target,r.archived]),
    [[win.win,0,2,20,true],[first.win,2,0,20,true]]);
  assert.equal(book.recentWindowResults[0].status,'needs_adapter');
  assert.ok(book.recentWindowResults[0].reason.includes(reason));
  book=await f.work('removeGame',{gameId:game,through:book.games[game].queueThrough});
  assert.equal(book.queue.blocked.length,0);
  const reopened=createWorklist([game],{stateDir:root,captureReader:async()=>[]});
  try {assert.deepEqual((await reopened.read('tab')).recentWindowResults,book.recentWindowResults);}
  finally {reopened.dispose();}
});

test('适配续抓用尽本窗预算后按原票再开，原件与历史保留，复验通过后提前归档',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'fp-adapter-retry-'));
  const f=fixture(t,dir),db=new DatabaseSync(join(dir,'worklist.sqlite'));
  t.after(()=>{db.close();rmSync(dir,{recursive:true,force:true});});
  await f.work('maxWindows',{value:1});
  const [first]=await f.start(5);
  first.pay(1);first.pay(2);first.pay(3);first.archive();
  const root=(await f.read()).queue.blocked[0];
  const resume=(await f.work('retry',{id:root.id})).queue.next;
  const w=f.open((await f.work('next',{id:resume.id})).claimed.windowIds[0]);
  assert.equal(w.api('read').target,2);
  w.pay(1);w.pay(2);
  w.report(2,'needs_adapter');await f.read();w.api('read');
  assert.equal(w.api('limit',{batch:w.batch}).reason,'needs_adapter');
  f.book.closeWindow(w.win);
  const retry={id:resume.id,afterAttempt:null};
  await assert.rejects(f.work('retry',retry),/录制器确认该窗口的原件归档/);
  w.archive();await f.read();
  // 另一个窗口的归档和正确的批次编号不能组合起来冒充本窗归档。
  const entry=f.row.archived_windows.find(r=>r.batch_id===w.batch);
  entry.window_id=first.win;
  await assert.rejects(f.work('retry',retry),/录制器确认该窗口的原件归档/);
  entry.window_id=w.win;
  await f.work('spinTarget',{mode:'fixed',target:9});
  const other=(await f.work('enqueue',{gameId:'tes-2',quantity:1})).queue.next;
  const otherWin=(await f.work('next',{id:other.id})).claimed.windowIds[0];
  const [state,repeated]=await Promise.all([f.work('retry',retry),f.work('retry',retry)]);
  const newTicket=state.queue.next;
  assert.equal(repeated.queue.pending.length,1);
  assert.equal(repeated.queue.next.id,newTicket.id);
  assert.deepEqual([newTicket.gameId,newTicket.spinMode,newTicket.confirmed,newTicket.target],[game,'dynamic',0,5]);
  assert.equal(state.games[game].canComplete,false);
  assert.equal(state.games[game].spinCount,5);
  const lineage=db.prepare('SELECT q.family,t.source_id FROM queue_items q JOIN queue_slots t USING(batch_id) WHERE q.batch_id=?').get(newTicket.id);
  assert.deepEqual([lineage.family,lineage.source_id],[root.id,w.win]);
  await assert.rejects(f.work('next',{id:newTicket.id}),{code:'capacity'});
  f.book.closeWindow(otherWin);
  const next=f.open((await f.work('next',{id:newTicket.id})).claimed.windowIds[0]);
  assert.equal(next.api('read').target,5);
  next.pay(1);next.menus();next.report(2,'ready');await f.read();
  for (let spin=2; spin<=5; spin++) {
    next.pay(spin);next.report(spin+1,'ready');await f.read();
  }
  assert.equal(next.api('save',{batch:next.batch,responseSha256:sha(6)}).phase,'saving');
  next.archive();
  const result=await f.read();
  assert.equal(result.games[game].captureComplete,true);
  assert.equal(result.games[game].spinCount,10);
  assert.equal(result.games[game].canComplete,false);
  assert.deepEqual(result.recentWindowResults.filter(r=>r.gameId===game).map(r=>[r.confirmed,r.carried,r.archived]),
    [[5,0,true],[2,3,true],[3,0,true]]);
});

test('达到上限的单窗可沿原票手动补录，零次自动旋转不会使采集达标',async t=>{
  const f=fixture(t),[a]=await f.start(1);
  a.pay(1);a.report(5);await f.read();
  assert.equal(a.api('limit',{batch:a.batch,responseSha256:sha(5)}).reason,'capture_limit');
  a.archive();
  const failed=(await f.read()).queue.blocked[0];
  await assert.rejects(f.work('retry',{id:failed.id,target:0}),/上限/);
  const req={id:failed.id,target:0,manual:true};
  const ticket=(await f.work('retry',req)).queue.next;
  assert.deepEqual([ticket.gameId,ticket.target,ticket.spinMode],[game,0,'dynamic']);
  assert.equal((await f.work('retry',req)).queue.pending.length,1);
  const [win]=(await f.work('next',{id:ticket.id})).claimed.windowIds;
  assert.equal(f.book.spinTarget(win,game),0);
  const recording=id();
  f.row.open_windows.push({id:win,ready:true});
  f.row.windows.push({id:recording,fp_window_id:win,state:'recording'});
  await f.read();
  f.row.windows=[];f.row.open_windows=[];
  f.row.archived_windows.push({window_id:win,batch_id:recording});
  f.row.archived_batch_ids.push(recording);
  f.book.closeWindow(win);
  const state=await f.read();
  assert.equal(state.games[game].captureComplete,false);
  assert.equal(state.games[game].canComplete,false);
});

test('多窗同批同时归档，待适配沿原任务续抓，其他上限失败保留新预算隔离',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'fp-mixed-adapter-retry-'));
  const f=fixture(t,dir),db=new DatabaseSync(join(dir,'worklist.sqlite'));
  t.after(()=>{db.close();rmSync(dir,{recursive:true,force:true});});
  const [a,b]=await f.start(1,2);
  a.pay(1);b.pay(1);
  a.report(1,'needs_adapter');b.report(1,'needs_capture');await f.read();a.api('read');
  assert.equal(a.api('limit',{batch:a.batch}).reason,'needs_adapter');
  assert.equal(b.api('limit',{batch:b.batch}).reason,'capture_limit');
  f.row.windows=[];f.row.open_windows=[];
  for(const w of [a,b]) {
    f.row.archived_windows.push({window_id:w.win,batch_id:w.batch});
    f.row.archived_batch_ids.push(w.batch);
  }
  const [failed]=(await f.read()).queue.blocked;
  assert.equal(failed.quantity,2);
  await assert.rejects(f.work('retry',{id:failed.id}),/明确设置/);
  const state=await f.work('retry',{id:failed.id,target:3});
  assert.equal(state.queue.pending.length,2);
  const sql=db.prepare('SELECT q.batch_id,q.family,t.goal,t.source_id FROM queue_items q JOIN queue_slots t USING(batch_id) WHERE q.phase=\'pending\'');
  const children=Object.fromEntries(sql.all().map(r=>[r.source_id,r]));
  assert.equal(children[a.win].goal,1);assert.equal(children[a.win].family,failed.id);
  assert.equal(children[b.win].goal,3);assert.equal(children[b.win].family,children[b.win].batch_id);
});

test('达到上限或菜单超时保留失败原件，重试必须重新授权。归档时仍会复核导航',async t=>{
  const f=fixture(t),[a]=await f.start(1);
  a.pay(1);a.report(5);await f.read();
  assert.equal(a.api('limit',{batch:id(),responseSha256:sha(5)}).phase,'ready');
  assert.equal(a.api('limit',{batch:a.batch,responseSha256:sha(5)}).phase,'failed');
  a.archive();
  let state=await f.read(),failed=state.queue.blocked[0];
  assert.equal(failed.needsNewBudget,true);assert.match(failed.failureDetail,/规则表.*赔付表.*独立有奖/);
  assert.equal(state.games[game].conversion,undefined);
  await assert.rejects(f.work('retry',{id:failed.id}),/上限/);
  const next=(await f.work('retry',{id:failed.id,target:3})).queue.next;
  assert.deepEqual([next.spinMode,next.confirmed,next.target],['dynamic',0,3]);
  const b=f.open((await f.work('next',{id:next.id})).claimed.windowIds[0]);
  b.pay(1);b.report(7,'ready');await f.read();
  assert.equal(b.api('limit',{batch:b.batch,responseSha256:sha(7)}).phase,'ready');
  assert.equal(b.api('limit',{batch:b.batch,responseSha256:sha(7),cause:'menu_timeout'}).phase,'ready');
  b.menus();await f.read();
  assert.equal(b.api('save',{batch:b.batch,responseSha256:sha(7)}).phase,'ready');
  b.pay(2);b.report(8,'ready');await f.read();b.pay(3);b.report(9,'ready');await f.read();
  assert.equal(b.api('save',{batch:b.batch,responseSha256:sha(9)}).phase,'saving');
  b.report(10,'needs_capture',{entry_row:200});b.archive();
  state=await f.read();
  assert.equal(state.games[game].captureComplete,false);
  assert.equal(state.queue.next,null);
  assert.match(state.queue.blocked[0].failureDetail,/归档/);
});

for (const mode of ['dynamic','fixed']) test(mode+' 已达到付费局数且末局续步超时，保留归档并记录原因',async t=>{
  const f=fixture(t),[win]=await f.start(2,1,mode);
  win.pay(1);win.menus();
  const limit=(batch,expected)=>win.api('limit',{batch,expected,cause:'round_timeout',responseSha256:sha(2)});
  assert.equal(limit(win.batch,1).phase,'ready');
  win.pay(2);win.report(2,'ready');await f.read();
  if (mode==='dynamic') assert.equal(win.api('read').captureReady,true);
  assert.equal(limit(id(),2).phase,'ready');
  assert.equal(limit(win.batch,1).phase,'ready');
  assert.equal(limit(win.batch,2).phase,'failed');
  win.archive();
  const state=await f.read();
  assert.equal(state.games[game].captureComplete,false);
  assert.match(state.queue.blocked[0].failureDetail,/最后一局续步/);
});

test('统计归零保留原件和已玩事实，旧失败任务以新预算和当前模式重新开始',async t=>{
  const root=mkdtempSync(join(tmpdir(),'fp-spin-epoch-test-'));
  const f=fixture(t,root),db=new DatabaseSync(join(root,'worklist.sqlite'));
  t.after(()=>{db.close();rmSync(root,{recursive:true,force:true});});
  const [old]=await f.start(3,1,'fixed');old.pay(1);old.menus();old.archive();
  let a=await f.read();
  assert.equal(a.games[game].spinCount,1);
  db.exec('UPDATE spin_counter_epoch SET run_rowid=(SELECT max(rowid) FROM spin_runs),queue_sequence=(SELECT max(sequence) FROM queue_items),wallet_rowid=13');
  await f.work('spinTarget',{mode:'dynamic',target:5});
  a=await f.read();
  assert.equal(a.spinWalletStart,13);assert.equal(a.games[game].spinCount,0);assert.equal(a.games[game].hasCaptureHistory,true);
  assert.equal(a.games['tes-2'].hasCaptureHistory,false);assert.equal(a.queue.blocked[0].confirmed,0);assert.equal(a.queue.blocked[0].needsNewBudget,true);
  assert.equal(a.resume,null);
  const oldId=a.queue.blocked[0].id;
  await assert.rejects(f.work('retry',{id:oldId}),/上限/);
  const next=(await f.work('retry',{id:oldId,target:2})).queue.next;
  assert.deepEqual([next.spinMode,next.confirmed,next.target,next.conditions.missing],['dynamic',0,2,['rules','paytable']]);
  const b=f.open((await f.work('next',{id:next.id})).claimed.windowIds[0]);
  b.pay(1);assert.equal((await f.read()).games[game].spinCount,1);
});

test('动态窗中断后，未确认的钱包票据不能沿旧限额重复下注；迟到回执不改新授权的预算',async t=>{
  const f=fixture(t),[a]=await f.start(2);
  a.pay(1);a.report(1);await f.read();
  assert.equal(a.api('claim',{expected:1,attempt:id()}).granted,true);
  a.archive();const state=await f.read(),prior=state.queue.blocked[0];
  assert.equal(prior.needsNewBudget,true);assert.match(prior.failureDetail,/钱包回执/);
  await assert.rejects(f.work('retry',{id:prior.id}),/上限/);
  const next=(await f.work('retry',{id:prior.id,target:3})).queue.next;
  f.rounds.set(a.win,2);
  const current=await f.read();assert.equal(current.games[game].spinCount,2);
  assert.equal(current.queue.next.id,next.id);assert.equal(current.queue.next.confirmed,0);
  assert.equal(current.queue.next.target,3);
});

test('已抓取事实跨轮询、离线和重启保存，开窗、空壳及人工标注不能算已抓',async t=>{
  const root=mkdtempSync(join(tmpdir(),'fp-capture-history-test-'));
  const games=['tes-1','tes-2','tes-3','tes-4','tes-5'],[archived,entered,starting,empty,manual]=games;
  const row={available:false,session_count:0,file_count:0,errors:[],open_windows:[],windows:[]};
  let data=[{...row,game_id:archived,available:true,session_count:1,file_count:1},
    {...row,game_id:entered,open_windows:[{id:id(),ready:true}]},
    {...row,game_id:starting,windows:[{id:id(),fp_window_id:id(),state:'starting'}]},
    {...row,game_id:empty,available:true,session_count:1}];
  function open(){return createWorklist(games,{stateDir:root,captureReader:async()=>{
    if(data===null)throw Error('录制器离线');return data;
  }});}
  let book=open();t.after(()=>{book.dispose();rmSync(root,{recursive:true,force:true});});
  await book.change({action:'status',gameId:manual,status:'success'},'tab');
  for(const next of [data,[],null]){
    data=next;
    let info=(await book.read('tab')).games;
    assert.deepEqual(games.map(g=>info[g].hasCaptureHistory),[true,true,false,false,false]);
  }
  book.dispose();book=open();
  const info=(await book.read('tab')).games;
  assert.deepEqual(games.map(g=>info[g].hasCaptureHistory),[true,true,false,false,false]);
});

test('仅授权的动态补抓族可在最新闭局通过后提前归档，保留真实次数',async t=>{
  const root=mkdtempSync(join(tmpdir(),'supplement-'));
  const f=fixture(t,root);
  t.after(()=>rmSync(root,{recursive:true,force:true}));
  const [w]=await f.start(1000);
  w.pay(1);w.menus();w.report(1,'ready');
  const family=(await f.read()).queue.active[0].id;
  const policy=gameId=>writeFileSync(join(root,'按证据结束补抓.json'),JSON.stringify({families:{[family]:gameId}}));
  policy('tes-2');assert.equal(w.api('read').phase,'ready');
  policy(game);w.report(1,'ready',{round_open:true});await f.read();
  assert.equal(w.api('read').phase,'ready');
  w.report(1,'ready');await f.read();
  const r=w.api('read');assert.equal(r.phase,'saving');assert.equal(r.supplementReady,true);
  assert.equal(r.confirmed,1);assert.equal(r.target,1000);
  w.archive();await f.read();assert.equal(w.api('read').phase,'completed');
});

test('中转超时后原窗迟到的有效初始化只恢复加载，错批次、有扣注或未结局继续保护',async t=>{
  const f=fixture(t,undefined,game,false),[w]=await f.start(10);
  const {batch}=w;
  w.report(0,'needs_capture',{entry_row:0,launch_gateway_row:3,last_spin_row:null,last_response_sha256:null});
  await f.read();
  const policy=w.api('read',{batch}).watchdog;
  assert.equal(w.api('launch_timeout',{batch,gateway:3,seconds:policy.entrySeconds,retries:policy.maxRetries}).reason,'launch_timeout');
  const valid={round_open:null,source_sha256:sha(7),entry_row:5,entry_sha256:sha(6),last_spin_row:null,last_response_sha256:null,
    checks:{startup:true,gameInfo:true},rule_readiness:{current:true,entry_row:5,status:'needs_capture',
    action:'collect_samples',source_sha256:sha(7),reason:'等待普通局'}};
  for(const change of [{source_sha256:sha(8)},{round_open:true},{blocked:true},{checking:true},{checks:{startup:true}},{last_spin_row:12}]){
    w.report(0,'needs_capture',{...valid,...change});await f.read();
    assert.equal(w.api('read',{batch}).reason,'launch_timeout');
  }
  w.report(0,'needs_capture',valid);await f.read();
  f.rounds.set(w.win,1);
  assert.equal(w.api('read',{batch}).reason,'launch_timeout');
  f.rounds.set(w.win,0);
  assert.equal(w.api('read').reason,'launch_timeout');
  const result=w.api('read',{batch});
  assert.equal(result.phase,'loading');
  assert.equal(result.entered,false);
  assert.equal(result.confirmed,0);
  assert.equal(w.api('claim',{batch,expected:0,attempt:id()}).granted,false);
  assert.equal(w.api('ready',{batch}).phase,'ready');
});
