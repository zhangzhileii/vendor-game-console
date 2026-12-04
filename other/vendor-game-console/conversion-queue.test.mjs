import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {mkdtempSync,mkdirSync,renameSync,rmSync,writeFileSync,readFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import {setTimeout as pause} from 'node:timers/promises';
import test from 'node:test';
import {createWorklist} from './worklist.mjs';
import {events} from './browser-tests/panel-events.mjs';
import {createArchiveReader} from './conversion-archives.mjs';

function reviewFixture(){
  const base=mkdtempSync(join(tmpdir(),'fp-review-')),archiveRoot=join(base,'archives'),completedDir=join(base,'completed');
  const games=new Map(['1','2','3'].map(n=>['tes-'+n,{id:'tes-'+n,brand:'PG',externalId:n,name:'测试'+n}]));
  for(const game of games.values()){
    const target={site:game.id,externalId:game.externalId,brand:'PG'},sid='a'.repeat(32),win='b'.repeat(32);
    const dir=join(archiveRoot,game.id);mkdirSync(dir,{recursive:true});
    writeFileSync(join(dir,'manifest.json'),JSON.stringify({target_game:target,rows:[],fp_archive:{version:2,objects:{},
      session_ids:[sid],sessions:{[sid]:{id:sid,target_game:target,state:'completed',entered_game:true,fp_window_id:win,
        panel_evidence:events(game.id,win,sid)}},file_count:1}}));
  }
  return {base,archiveRoot,completedDir,games};
}

test('原件移到 Converted 后保留修订，跨目录重复归档不能入队', async () => {
  const {base,archiveRoot} = reviewFixture();
  const reader = createArchiveReader(archiveRoot);
  try {
    const id = 'tes-1';
    const before = (await reader.read(true)).find(game => game.id === id);
    const target = join(archiveRoot,'Converted',id);
    mkdirSync(join(archiveRoot,'Converted'));
    renameSync(before.directory,target);
    const after = await reader.read(true);
    assert.equal(after.length,3);
    assert.equal(after.find(game => game.id === id).directory,target);
    assert.equal(after.find(game => game.id === id).revision,before.revision);
    mkdirSync(before.directory);
    writeFileSync(join(before.directory,'manifest.json'),readFileSync(join(target,'manifest.json')));
    assert.equal((await reader.read(true)).some(game => game.id === id),false);
  } finally {
    reader.close();
    rmSync(base,{recursive:true,force:true});
  }
});

test('单款重新核对可以同时提示补抓与适配，普通局成品不能发布，也不带跑其他游戏',async t=>{
  const {base,archiveRoot,completedDir,games}=reviewFixture();
  const work=createWorklist(games.keys(),{stateDir:join(base,'state'),captureReader:async()=>[]});
  const calls=[];
  const issues=[{kind:'needs_capture',reason:'请保存奖励结算'},{kind:'needs_adapter',reason:'需适配选择动作'}];
  async function runner({game,skipped}){
    calls.push(game.id);
    assert.deepEqual(skipped,[]);
    if(calls.length===1)throw Object.assign(Error('布局需适配'),{
      decision:{id:'layout',stage:'rules',label:'线图',reason:'布局需适配',kind:'needs_adapter'}});
    const output=join(completedDir,game.id);
    mkdirSync(join(output,'docs'),{recursive:true});
    writeFileSync(join(output,'docs','逐局验收.json'),'{}');
    writeFileSync(join(output,'普通局清单.json'),JSON.stringify({kind:'local-base-lines',game,skipped,issues,
      publication_ready:false,components:{frontend:true,calculation:true,launch_script:true}}));
    return {output,delivery_mode:'base_lines',issues,checks:{local_playable:'passed',full_verification:'pending'}};
  }
  const queue=work.conversions({games,archiveRoot,completedDir,runner,automationInterval:30});
  t.after(async()=>{await queue.close();work.dispose();rmSync(base,{recursive:true,force:true});});
  await queue.change({action:'enqueue',gameIds:['tes-1','tes-2']});
  await queue.change({action:'start'});
  async function wait(status){
    for(let i=0;i<200;i++){
      const state=queue.progress(), job=state.jobs.find(j=>j.gameId==='tes-1');
      if(job?.status===status && !state.running)return job;
      await pause(10);
    }
    assert.fail('没有到达 '+status);
  }
  const first=await wait('awaiting_decision');
  assert.equal(first.failureKind,'needs_adapter');
  await assert.rejects(queue.change({action:'recheck',id:first.id,conditionId:'wrong'}),{statusCode:409});
  await queue.change({action:'recheck',id:first.id,conditionId:'layout'});
  const result=await wait('success');
  assert.deepEqual(calls,['tes-1','tes-1']);
  assert.equal(result.deliveryMode,'base_lines');
  assert.deepEqual(result.issues,issues);
  assert.equal(result.canPublish,false);
  assert.equal(result.manifestUrl,null);
  assert.ok(result.reportUrl);
  assert.equal(queue.progress().jobs.find(j=>j.gameId==='tes-2').status,'queued');
});

test('逐项人工决策可跨重启恢复、拒绝旧决定、结束后运行下一款并保留交付范围',async t=>{
  const {base,archiveRoot,completedDir,games}=reviewFixture();
  const components={frontend:true,calculation:false,launch_script:false};
  const calls=[];
  async function runner({game,skipped,interactive,onProgress}){
    if(!interactive && game.id==='tes-2'){
      assert.deepEqual(skipped,[]);
      throw Object.assign(Error('仍缺独立样本'),{code:'needs_capture'});
    }
    assert.equal(interactive,true);
    calls.push(game.id);
    onProgress(16,'读取本款前端',{archive:'passed',client:'running'},'preflight','client');
    for(const [label,reason] of [['原版入口','/18/index.html'],['游戏代码','hood-vs-wolf'],['原版脚本','原版脚本已核对']]){
      onProgress(17,label+' · '+reason,{client:'running'},'preflight','client',{status:'passed',label,reason});
    }
    if(game.id!=='tes-3'){
      for(const [id,label] of [['image','配图'],['table','赔率']]){
        const d={id,stage:'rules',label,reason:label+'尚未核实'};
        if(!skipped.some(s=>s.id===id))throw Object.assign(Error(d.reason),{decision:d,checks:{rules:'failed'},verification_stage:'preflight'});
      }
      const output=join(completedDir,game.id);mkdirSync(join(output,'docs'),{recursive:true});
      writeFileSync(join(output,'docs','逐局验收.json'),'{}');
      writeFileSync(join(output,'人工放行清单.json'),JSON.stringify({kind:'local-manual-export',game,skipped,components,publication_ready:false}));
      return {output,skipped,delivery_mode:'manual',checks:{rules:'skipped',delivery:'passed'}};
    }
    const output=join(completedDir,game.id);mkdirSync(output,{recursive:true});
    writeFileSync(join(output,'GTT交付清单.json'),'{}');
    return {output};
  }
  let work,queue;
  function open(){
    work=createWorklist(games.keys(),{stateDir:join(base,'state'),captureReader:async()=>[]});
    queue=work.conversions({games,archiveRoot,completedDir,runner,automationInterval:30});
  }
  async function until(check){
    for(let i=0;i<150;i++){
      const state=queue.progress();
      if(check(state))return state;
      await pause(10);
    }
    assert.fail('交互转换等待超时');
  }
  open();
  t.after(async()=>{await queue.close();work.dispose();rmSync(base,{recursive:true,force:true});});
  await queue.change({action:'enqueue',gameIds:[...games.keys()]});
  await queue.change({action:'start'});
  const first=await until(s=>s.jobs.some(j=>j.status==='awaiting_decision')&&!s.running);
  const id=first.jobs.find(j=>j.gameId==='tes-1').id;
  assert.deepEqual(calls,['tes-1']);
  await queue.close();work.dispose();open();
  const waited=await queue.read();
  assert.equal(waited.jobs.find(j=>j.id===id).decision.id,'image');
  await queue.change({action:'skip',id,conditionId:'image'});
  await until(s=>s.jobs.find(j=>j.id===id)?.decision?.id==='table');
  await assert.rejects(queue.change({action:'end',id,conditionId:'image'}),{statusCode:409});
  await queue.change({action:'skip',id,conditionId:'table'});
  const second=await until(s=>s.jobs.find(j=>j.gameId==='tes-2')?.decision?.id==='image'&&!s.running);
  const exported=second.jobs.find(j=>j.id===id);
  assert.equal(exported.status,'success');assert.equal(exported.deliveryMode,'manual');assert.equal(exported.canPublish,false);
  assert.equal(exported.manifestUrl,null);assert.deepEqual(exported.components,components);
  assert.deepEqual(exported.skipped.map(s=>s.id),['image','table']);
  assert.ok(exported.events.some(e=>e.stage==='archive'&&e.state==='passed'));
  assert.deepEqual(exported.events.filter(e=>e.stage==='client'&&e.state==='passed').map(e=>e.message),
    ['原版入口 · /18/index.html','游戏代码 · hood-vs-wolf','原版脚本已核对']);
  assert.ok(exported.events.some(e=>e.stage==='rules'&&e.state==='failed'));
  assert.equal(exported.checks.rules,'skipped');assert.throws(()=>queue.manifestPath(id),{statusCode:404});
  assert.ok(queue.reportPath(id).endsWith('逐局验收.json'));
  const secondId=second.jobs.find(j=>j.gameId==='tes-2').id;
  await queue.change({action:'end',id:secondId,conditionId:'image'});
  const final=await until(s=>s.jobs.find(j=>j.gameId==='tes-3')?.status==='success'&&!s.running);
  assert.equal(final.jobs.find(j=>j.id===secondId).status,'ended');
  assert.equal(calls.filter(g=>g==='tes-2').length,1);
  await queue.change({action:'retry',id:secondId,strict:true});
  const strict=await until(s=>s.jobs.some(j=>j.gameId==='tes-2' && j.id!==secondId && j.status==='failed'));
  const result=strict.jobs.find(j=>j.gameId==='tes-2' && j.id!==secondId);
  assert.equal(result.interactive,false);
  assert.match(result.message,/仍缺独立样本/);
  const retry=await queue.change({action:'retry',id});
  assert.deepEqual(retry.jobs[0].skipped,[]);
});

test('自动任务逐窗达标且对应批次归档后才能转换，历史回合与跨窗钱包总数不能提前放行',async t=>{
  const base=mkdtempSync(join(tmpdir(),'fp-conversion-goal-'));
  const game={id:'tes-69',externalId:'69',brand:'PG',name:'比基尼天堂',nameEn:'Bikini Paradise'};
  const games=new Map([[game.id,game]]), archiveRoot=join(base,'fp'), dir=join(archiveRoot,game.id);
  mkdirSync(dir,{recursive:true});
  const old='a'.repeat(32),current='b'.repeat(32),wallet=new Map();
  const readRounds=win=>wallet.get(win)||0;
  let published=[old],calls=0,win;
  const owner=batch=>batch===old?'9'.repeat(32):win;
  const session=batch=>({id:batch,target_game:{site:game.id,externalId:game.externalId,brand:game.brand},state:'completed',entered_game:true,fp_window_id:owner(batch),
    panel_evidence:events(game.id,owner(batch),batch)});

  function record(ids){
    writeFileSync(join(dir,'manifest.json'),JSON.stringify({target_game:{site:game.id,externalId:game.externalId,brand:'PG'},rows:[],
      fp_archive:{version:2,objects:{},session_ids:ids,sessions:Object.fromEntries(ids.map(s=>[s,session(s)])),file_count:2}}));
  }
  record([old]);
  const work=createWorklist(games.keys(),{readRounds,captureReader:async()=>[{game_id:game.id,available:true,errors:[],open_windows:[],
    windows:[],file_count:2,session_count:published.length,archived_batch_ids:published,
    archived_windows:published.map(batch=>({window_id:owner(batch),batch_id:batch})),panel_evidence:published.flatMap(b=>session(b).panel_evidence)}]});
  const queue=work.conversions({games,archiveRoot,completedDir:join(base,'completed'),readRounds,
    readGameRounds:()=>new Map([['69',9999]]),runner:async()=>{calls++;throw Error('测试转换器已被调用');}});
  t.after(async()=>{await queue.close();work.dispose();rmSync(base,{recursive:true,force:true});});
  const cmd=(action,data={})=>work.change({action,...data},'tab');
  const enqueue=()=>queue.change({action:'enqueue',gameIds:[game.id]});
  const manual=await enqueue();
  assert.equal(manual.games[0].spinCount,9999);
  const job=manual.jobs[0].id;
  await cmd('spinTarget',{target:3});
  const pending=(await cmd('enqueue',{gameId:game.id,quantity:1})).queue.next;
  assert.equal((await queue.read()).games.length,0);
  await assert.rejects(enqueue(),/Spin 目标/);
  await queue.change({action:'start'});
  for(let i=0;i<100 && (await queue.read()).running;i++) await pause(10);
  assert.equal(calls,0);
  assert.match((await queue.read()).jobs[0].message,/Spin 目标/);
  await assert.rejects(queue.change({action:'retry',id:job}),/Spin 目标/);
  const source=(await cmd('next',{id:pending.id})).claimed.windowIds[0];
  const spin=(win,action,data={})=>work.spinCommand(win,{action,...data},readRounds);
  function play(win,n){
    spin(win,'ready');
    for(let i=0;i<n;i++){
      spin(win,'claim',{attempt:String(i+1).padStart(32,'0'),expected:i});
      wallet.set(win,i+1);spin(win,'read');
    }
  }
  work.spinTarget(source,game.id);play(source,2);work.closeWindow(source);
  const retry=(await cmd('retry',{id:pending.id})).queue.next;
  win=(await cmd('next',{id:retry.id})).claimed.windowIds[0];
  assert.equal(work.spinTarget(win,game.id),1);
  play(win,1);spin(win,'save',{batch:current});work.closeWindow(win);
  await assert.rejects(enqueue(),/Spin 目标/);
  published.push(current);
  assert.equal((await work.read('tab')).games[game.id].captureComplete,true);
  await assert.rejects(enqueue(),/Spin 目标/);
  record([old,current]);
  assert.equal((await enqueue()).jobs[0].status,'queued');
});

test('归档证据、串行转换、驳回返工、补抓重试与重启保存',async t=>{
  const base=mkdtempSync(join(tmpdir(),'fp-convert-'));
  const archiveRoot=join(base,'fp'),completedDir=join(base,'completed');
  const games=new Map(['1','2','3','4'].map(externalId=>{
    const id='tes-'+externalId;
    return [id,{id,externalId,name:'游戏'+externalId,nameEn:'Game '+externalId,brand:'PG'}];
  }));
  function record(id,{entered=false,responses=0,revision=1,response}={}){
    const game=games.get('tes-'+id),directory=join(archiveRoot,game.id);
    mkdirSync(directory,{recursive:true});
    const sid='a'.repeat(32),win='b'.repeat(32);
    const objects={};
    const rows=Array.from({length:responses},(_,i)=>{
      const si={sid:String(i+1),psid:'1',st:1,nst:1,rl:[1,1,1],tb:1,tw:0,blb:2,blab:1,bl:1};
      const bytes=response || Buffer.from(JSON.stringify({err:null,dt:{si}}));
      const sha256=createHash('sha256').update(bytes).digest('hex'),body='bodies/'+sha256+'.bin';
      objects[sha256]=bytes.length;
      mkdirSync(join(directory,'bodies'),{recursive:true});
      writeFileSync(join(directory,body),bytes);
      return {fp_batch_id:sid,id:i+1,url:'https://example.test/game-api/game/v2/Spin',
        method:'POST',status:200,state:'complete',body,size:bytes.length,sha256};
    });
    writeFileSync(join(directory,'manifest.json'),JSON.stringify({target_game:{site:game.id,externalId:id,brand:game.brand},rows,
      fp_archive:{version:2,objects,session_ids:[sid],sessions:{[sid]:{id:sid,target_game:{site:game.id,externalId:id,brand:game.brand},entered_game:entered,state:'completed',fp_window_id:win,panel_evidence:events(game.id,win,sid)}},file_count:10},revision}));
  }
  record('1',{responses:3});
  record('2',{entered:true});
  record('3');
  record('4',{entered:true});
  let release,work,queue,shouldFail=true;
  const calls=[];
  async function runner({game,archiveRevision,onProgress,workDir,jobId}){
    calls.push(game.id);
    assert.match(archiveRevision,/^[a-f0-9]{64}$/);
    onProgress(59,'正在逐局复算');
    onProgress(40,'正在复核清单');
    if(game.id==='tes-1'&&shouldFail){
      mkdirSync(workDir,{recursive:true});
      const report=join(workDir,'failure-'+jobId+'-a0b1c2d3.json');
      writeFileSync(report,JSON.stringify({reason:'缺少规则 A 的中奖样本'}));
      throw Object.assign(Error('缺少规则 A 的中奖样本'),{report});
    }
    if(game.id==='tes-2')await new Promise(resolve=>{release=resolve;});
    const output=join(completedDir,game.id);
    mkdirSync(output,{recursive:true});
    if(game.id==='tes-4')return {output,checks:{service:'passed',delivery:'passed'},verification_stage:'conversion'};
    writeFileSync(join(output,'GTT交付清单.json'),JSON.stringify({externalId:game.externalId}));
    return {output};
  }
  function open(){
    work=createWorklist(games.keys(),{stateDir:join(base,'state'),captureReader:async()=>[]});
    queue=work.conversions({games,archiveRoot,completedDir,runner});
  }
  t.after(async()=>{
    release?.();
    await queue?.close();
    work?.dispose();
    rmSync(base,{recursive:true,force:true});
  });
  async function until(check){
    for(let n=0;n<150;n++){
      const state=await queue.read();
      if(check(state))return state;
      await pause(20);
    }
    assert.fail('等待队列状态超时');
  }
  open();
  const available=await queue.read();
  assert.deepEqual(available.games.map(g=>[g.gameId,g.spinResponseCount,g.spinCount]),[['tes-1',3,0],['tes-2',0,0],['tes-4',0,0]]);
  await assert.rejects(queue.change({action:'enqueue',gameIds:['tes-1','tes-3']}),{statusCode:409});
  assert.equal((await queue.read()).jobs.length,0);
  const enqueue=gameIds=>queue.change({action:'enqueue',gameIds});
  await enqueue(['tes-1','tes-2']);
  await enqueue(['tes-1']);
  const removed=(await enqueue(['tes-4'])).jobs[0];
  assert.equal((await queue.change({action:'remove',id:removed.id})).jobs.length,2);
  await Promise.all([queue.change({action:'start'}),queue.change({action:'start'})]);
  const partial=await until(state=>state.jobs[0].progress===59);
  const peerWork=createWorklist(games.keys(),{stateDir:join(base,'state'),captureReader:async()=>[]});
  const peer=peerWork.conversions({games,archiveRoot,completedDir,runner});
  try {
    assert.equal((await peer.read()).jobs[0].status,'running');
    await peer.change({action:'start'});
    assert.equal((await peer.read()).jobs[0].status,'running');
  } finally {
    await peer.close();
    peerWork.dispose();
  }
  assert.deepEqual(calls,['tes-1','tes-2']);
  const fail=partial.jobs.find(j=>j.status==='failed');
  assert.equal(fail.gameId,'tes-1');
  assert.equal(fail.canRetry,true);
  assert.equal(fail.reportUrl,'/api/conversion/jobs/'+fail.id+'/report');
  assert.equal(JSON.parse(readFileSync(queue.reportPath(fail.id))).reason,fail.message);
  const rejected=await queue.change({action:'reject',id:fail.id});
  assert.equal(rejected.games[0].status,'rework');
  assert.equal((await work.read('tab')).games['tes-1'].reworkReason,'缺少规则 A 的中奖样本');
  await assert.rejects(enqueue(['tes-1']),{statusCode:409});
  assert.throws(()=>queue.manifestPath(fail.id),{statusCode:404});
  release();
  const success=(await until(state=>!state.running)).jobs.find(j=>j.status==='success');
  assert.equal(success.progress,100);
  assert.equal(success.output,'completed/tes-2');
  assert.equal(JSON.parse(readFileSync(queue.manifestPath(success.id))).externalId,'2');
  await assert.rejects(enqueue(['tes-2']),{statusCode:409});
  await queue.close();
  work.dispose();
  open();
  assert.equal((await work.read('tab')).games['tes-1'].reworkReason,fail.message);
  assert.deepEqual((await queue.read()).jobs.map(j=>j.status),['success','rejected']);
  assert.equal(JSON.parse(readFileSync(queue.reportPath(fail.id))).reason,fail.message);
  assert.throws(()=>queue.reportPath(success.id),{statusCode:404});
  const retry=id=>queue.change({action:'retry',id});
  await assert.rejects(retry(success.id),{statusCode:409});
  const prior={sid:'1',psid:'1',st:1,nst:1,rl:[1],tb:1,tw:0,blb:2,blab:1,bl:1};
  for(const response of [Buffer.from(JSON.stringify({dt:{si:prior},err:{cd:1302}})),Buffer.from([0x7f,0x01])]){
    record('1',{responses:1,response});
    await assert.rejects(retry(fail.id),{statusCode:409});
    assert.equal((await queue.read()).games.some(game=>game.gameId==='tes-1'),false);
  }
  record('1');
  await assert.rejects(retry(fail.id),{statusCode:409});
  record('1',{responses:3});
  const repeat=await retry(fail.id);
  assert.equal(repeat.jobs[0].message,'等待重新验证');
  assert.equal(repeat.jobs.find(job=>job.id===fail.id).canRetry,false);
  assert.equal((await work.read('tab')).games['tes-1'].reworkReason,fail.message);
  await assert.rejects(retry(fail.id),{statusCode:409});
  await queue.change({action:'start'});
  const stillFailed=(await until(state=>!state.running)).jobs[0];
  assert.equal(stillFailed.status,'failed');
  assert.equal(stillFailed.canRetry,true);
  await assert.rejects(enqueue(['tes-1']),{statusCode:409});
  await assert.rejects(retry(fail.id),{statusCode:409});
  shouldFail=false;
  await retry(stillFailed.id);
  await queue.change({action:'start'});
  assert.equal((await until(state=>!state.running)).jobs[0].status,'success');
  assert.notEqual((await work.read('tab')).games['tes-1'].status,'rework');
  await assert.rejects(retry(stillFailed.id),{statusCode:409});

  // 单独验证补抓途径，新的清单可按常规批量入队，成功前仍可在工作台看到返工原因。
  record('1',{responses:5,revision:2});
  shouldFail=true;
  await enqueue(['tes-1']);
  await queue.change({action:'start'});
  const otherRevision=(await until(state=>!state.running)).jobs[0];
  await queue.change({action:'reject',id:otherRevision.id});
  record('1',{responses:6,revision:3});
  shouldFail=false;
  await enqueue(['tes-1']);
  assert.equal((await work.read('tab')).games['tes-1'].reworkReason,otherRevision.message);
  await queue.change({action:'start'});
  assert.equal((await until(state=>!state.running)).jobs[0].status,'success');
  assert.notEqual((await work.read('tab')).games['tes-1'].status,'rework');
  await enqueue(['tes-4']);
  record('4',{entered:true,responses:2,revision:2});
  await queue.change({action:'start'});
  const stale=(await until(state=>!state.running)).jobs[0];
  assert.equal(stale.status,'failed');
  assert.equal(stale.stage,'preflight');
  assert.deepEqual(stale.checks,{archive:'failed'});
  assert.match(stale.message,/归档已经更新/);
  await assert.rejects(queue.change({action:'reject',id:stale.id}),{statusCode:409});
  assert.equal(calls.includes('tes-4'),false);

  // 模拟崩溃留下的 running，PID 已复用但运行锁已经释放。
  const db=new DatabaseSync(join(base,'state','worklist.sqlite'));
  try {
    db.prepare("UPDATE conversion_jobs SET status='running',owner_pid=? WHERE id=?").run(process.pid,stale.id);
  } finally { db.close(); }
  const recovered=(await queue.read()).jobs[0];
  assert.equal(recovered.status,'failed');
  assert.match(recovered.message,/中断/);
  await enqueue(['tes-4']);
  await queue.change({action:'start'});
  const missing=(await until(state=>!state.running)).jobs[0];
  assert.equal(missing.stage,'conversion');
  assert.equal(missing.status,'failed');
  assert.deepEqual(missing.checks,{service:'passed',delivery:'failed'});
  assert.match(missing.message,/交付清单/);
});

test('旧 Spin 成功批次缺窗号可在新任务补菜单后转换，已有矛盾身份和跨任务菜单不放行', async t=>{
  const base=mkdtempSync(join(tmpdir(),'fp-legacy-panels-'));
  const game={id:'tes-9',externalId:'9',brand:'PG'},games=new Map([[game.id,game]]);
  const archiveRoot=join(base,'fp'), directory=join(archiveRoot,game.id), stateDir=join(base,'state');
  mkdirSync(directory,{recursive:true});
  const id=n=>String(n).padStart(32,'0');
  const old=id(1), oldWin=id(2), oldManual=id(3), menu=id(4), oldBatch=id(5);
  const target_game={site:game.id,externalId:game.externalId,brand:game.brand};
  const row={game_id:game.id,available:true,session_count:1,file_count:1,errors:[],open_windows:[],windows:[],
    archived_batch_ids:[oldBatch],archived_windows:[],panel_evidence:[]};
  const work=createWorklist(games.keys(),{stateDir,captureReader:async()=>[row]});
  const db=new DatabaseSync(join(stateDir,'worklist.sqlite'));
  const add=db.prepare("INSERT INTO queue_items(batch_id,game_id,quantity,phase,spin_target) VALUES(?,?,1,'finished',?)");
  add.run(old,game.id,3);add.run(oldManual,game.id,0);
  const slot=db.prepare("INSERT INTO queue_slots(window_id,batch_id,position,goal) VALUES(?,?,0,?)");
  slot.run(oldWin,old,3);slot.run(id(7),oldManual,0);
  db.prepare("INSERT INTO spin_runs(window_id,game_id,target,confirmed,entered,phase,closed,archived,batch_id) VALUES(?,?,3,3,1,'completed',1,1,?)").run(oldWin,game.id,oldBatch);
  db.close();
  const queue=work.conversions({games,archiveRoot,completedDir:join(base,'completed')});
  t.after(async()=>{await queue.close();work.dispose();rmSync(base,{recursive:true,force:true});});
  const sessions={[oldBatch]:{entered_game:true,state:'completed'}};
  function record(){writeFileSync(join(directory,'manifest.json'),JSON.stringify({target_game,rows:[],
    fp_archive:{version:2,objects:{},sessions,session_ids:Object.keys(sessions),file_count:1}}));}
  record();
  const enqueue=()=>queue.change({action:'enqueue',gameIds:[game.id]});
  await assert.rejects(enqueue(),{statusCode:409});
  const pending=(await work.change({action:'enqueue',gameId:game.id,quantity:1},'tab')).queue.next;
  const win=(await work.change({action:'next',id:pending.id},'tab')).claimed.windowIds[0];
  assert.equal(work.spinTarget(win,game.id),0);
  work.closeWindow(win);
  row.archived_batch_ids.push(menu);row.archived_windows.push({window_id:win,batch_id:menu});
  row.panel_evidence=events(game.id,win,menu);
  assert.equal((await work.read('tab')).games[game.id].captureComplete,true);
  sessions[menu]={id:menu,target_game,fp_window_id:win,entered_game:true,state:'completed',panel_evidence:events(game.id,win,menu)};
  sessions[oldBatch].fp_window_id=id(88);record();
  await assert.rejects(enqueue(),{statusCode:409});
  delete sessions[oldBatch].fp_window_id;sessions[oldBatch].target_game={...target_game,site:'tes-8'};record();
  await assert.rejects(enqueue(),{statusCode:409});
  delete sessions[oldBatch].target_game;record();
  assert.equal((await enqueue()).jobs[0].status,'queued');
});

test('新采集自动串行验算，历史不批跑，失败同版不循环，补样本按一次授权另开同窗验算',async t=>{
  const base=mkdtempSync(join(tmpdir(),'fp-autoverification-'));
  const archiveRoot=join(base,'fp'),completedDir=join(base,'completed'),stateDir=join(base,'state');
  const games=new Map(['9','10'].map(externalId=>['tes-'+externalId,{id:'tes-'+externalId,externalId,brand:'PG'}]));
  const calls=[], rowMap=new Map(), manifests=new Map(), wallets=new Map();
  let release, mode='needs_capture', work, queue;
  async function runner({game,signal,onProgress}){
    calls.push(game.id);
    onProgress(10,'正在核对清单',{archive:'passed',client:'running',invalid:'passed'},'preflight');
    if(mode==='wait'){
      onProgress(73,'正在复算',{client:'passed',protocol:'passed',rules:'passed',typescript:'running'},'conversion');
      await new Promise((yes,no)=>{release=yes;signal.addEventListener('abort',()=>no(Error('中断')),{once:true});});
    }
    if(mode==='needs_capture')throw Object.assign(Error('缺少有奖完整局'),{failureKind:'needs_capture',
      checks:{client:'passed',protocol:'failed'},verification_stage:'preflight'});
    const output=join(completedDir,game.id);mkdirSync(output,{recursive:true});
    writeFileSync(join(output,'GTT交付清单.json'),JSON.stringify({game:game.id}));
    return {output,verification_stage:'conversion',checks:{client:'passed',protocol:'passed',rules:'passed',typescript:'passed',service:'passed',delivery:'passed'}};
  }
  function open() {
    work=createWorklist(games.keys(),{stateDir,captureReader:async()=>[...rowMap.values()],readRounds:id=>wallets.get(id)||0});
    queue=work.conversions({games,archiveRoot,completedDir,runner,automationInterval:20});
  }
  function archive(gameId,window_id,batch_id) {
    const game=games.get(gameId),target_game={site:gameId,brand:game.brand,externalId:game.externalId};
    const row=rowMap.get(gameId) || {game_id:gameId,available:true,windows:[],open_windows:[],errors:[],file_count:1,
      archived_windows:[],archived_batch_ids:[],panel_evidence:[]};
    const panel_evidence=events(gameId,window_id,batch_id);
    row.archived_windows.push({window_id,batch_id});row.archived_batch_ids.push(batch_id);
    row.panel_evidence.push(...panel_evidence);row.session_count=row.archived_batch_ids.length;rowMap.set(gameId,row);
    const sessions=manifests.get(gameId)||{};manifests.set(gameId,sessions);
    sessions[batch_id]={id:batch_id,fp_window_id:window_id,target_game,entered_game:true,state:'completed',panel_evidence};
    const dir=join(archiveRoot,gameId);mkdirSync(dir,{recursive:true});
    writeFileSync(join(dir,'manifest.json'),JSON.stringify({target_game,rows:[],fp_archive:{version:2,objects:{},session_ids:Object.keys(sessions),sessions,file_count:1}}));
  }
  async function until(expect){
    for(let n=0;n<250;n++) {
      const snapshot=await work.read('tab');
      if(expect(snapshot))return snapshot;
      await pause(20);
    }
    assert.fail('自动验算未达到预期状态');
  }
  const gid='tes-9',cmd=(action,more={})=>work.change({action,...more},'tab');
  archive('tes-10','e'.repeat(32),'a'.repeat(32));open();
  t.after(async()=>{release?.();await queue.close();work.dispose();rmSync(base,{recursive:true,force:true});});
  const first=(await cmd('enqueue',{gameId:gid,quantity:1})).queue.next;
  const win=(await cmd('next',{id:first.id})).claimed.windowIds[0];
  work.spinTarget(win,gid);work.closeWindow(win);archive(gid,win,'b'.repeat(32));
  const failed=(await until(s=>s.queue.verification.some(v=>v.status==='needs_capture'))).games[gid];
  assert.equal(failed.captureComplete,true);assert.equal(failed.canComplete,false);
  assert.equal(failed.status,'rework');
  assert.equal(failed.conversion.stage,'preflight');
  assert.deepEqual(failed.conversion.checks,{archive:'passed',client:'passed',protocol:'failed'});
  const listed=(await work.read('tab')).queue.verification[0];
  assert.deepEqual(listed.checks,failed.conversion.checks);
  assert.deepEqual([listed.spinConfirmed,listed.spinTarget],[0,0]);
  await assert.rejects(cmd('status',{gameId:gid,status:'completed'}),{statusCode:409});
  await pause(100);assert.deepEqual(calls,[gid]);
  const localSettings=(await work.read('tab')).spinTarget;
  await assert.rejects(cmd('supplement',{gameId:gid,target:0}),{statusCode:400});
  const supplement=(await cmd('supplement',{gameId:gid,target:1,mode:'fixed'})).queue.next;
  const second=(await cmd('next',{id:supplement.id})).claimed.windowIds[0];
  assert.equal(work.spinTarget(second,gid),1);assert.equal((await work.read('tab')).spinTarget,localSettings);
  const batch='c'.repeat(32),spin=(action,more={})=>work.spinCommand(second,{action,...more},id=>wallets.get(id)||0);
  spin('read',{batch});spin('ready');spin('claim',{expected:0,attempt:'d'.repeat(32)});wallets.set(second,1);spin('read');
  work.closeWindow(second);mode='wait';archive(gid,second,batch);
  const live=await until(s=>s.games[gid].conversion?.status==='running' && !!release);
  assert.equal(live.games[gid].conversion.stage,'conversion');
  assert.equal(live.games[gid].conversion.checks.typescript,'running');
  assert.equal(live.queue.verification[0].checks.protocol,'passed');
  await queue.close();work.dispose();
  const reopened=new DatabaseSync(join(stateDir,'worklist.sqlite'));
  try{
    assert.deepEqual({...reopened.prepare("SELECT checks_json,verification_stage FROM conversion_jobs WHERE status='queued'").get()},
      {checks_json:'{}',verification_stage:null},'重启重新核验时清空上一轮的执行阶段');
  }finally{reopened.close();}
  mode='ok';open();
  const done=(await until(s=>s.games[gid].conversion?.status==='passed')).games[gid];
  assert.equal(done.canComplete,true);assert.equal(done.status,'completed');
  assert.deepEqual([done.conversion.spinConfirmed,done.conversion.spinTarget],[1,1]);
  assert.equal(done.conversion.checks.delivery,'passed');
  assert.equal((await queue.read()).jobs[0].checks.typescript,'passed');
  assert.deepEqual(calls,[gid,gid,gid]);
  const confirmed=await cmd('status',{gameId:gid,status:'completed'});
  assert.equal(confirmed.games[gid].manualStatus,'completed');
  const jobs=(await queue.read()).jobs;
  assert.equal(jobs.length,2);assert.ok(jobs.every(j=>j.automatic));
  assert.equal(jobs.find(j=>j.status==='success').id,done.conversion.jobId);
});

test('升级时只从旧归档恢复的已达标窗位不触发批量自动转换',async t=>{
  const base=mkdtempSync(join(tmpdir(),'fp-old-worklist-'));
  const db=new DatabaseSync(join(base,'worklist.sqlite'));
  db.exec('CREATE TABLE worklist_migrations(version INTEGER PRIMARY KEY, checksum TEXT NOT NULL)');
  for(let n=1;n<=10;n++){
    const sql=readFileSync(new URL('./worklist-'+String(n).padStart(4,'0')+'.sql',import.meta.url),'utf8');
    db.exec(sql);db.prepare('INSERT INTO worklist_migrations VALUES(?,?)').run(n,createHash('sha256').update(sql).digest('hex'));
  }
  const rows=[];
  for(const n of [1,2]){
    const gameId='tes-'+n, id=d=>String(10*n+d).padStart(32,'0'), win=id(1),batch=id(2),scope=id(3);
    db.prepare("INSERT INTO queue_items(game_id,batch_id,quantity,phase,spin_target) VALUES(?,?,1,'unmet',0)").run(gameId,scope);
    db.prepare('INSERT INTO queue_slots(batch_id,position,goal,window_id) VALUES(?,0,0,?)').run(scope,win);
    rows.push({game_id:gameId,windows:[],open_windows:[],errors:[],available:true,session_count:1,file_count:1,
      archived_windows:[{window_id:win,batch_id:batch}],archived_batch_ids:[batch],panel_evidence:events(gameId,win,batch)});
  }
  db.close();
  const work=createWorklist(rows.map(r=>r.game_id),{stateDir:base,captureReader:async()=>rows});
  t.after(()=>{work.dispose();rmSync(base,{recursive:true,force:true});});
  const state=await work.read('tab');
  assert.equal(state.queue.blocked.length,0);assert.equal(state.queue.verification.length,0);
  for(const r of rows){
    assert.equal(state.games[r.game_id].captureComplete,true);
    assert.equal(state.games[r.game_id].canComplete,false);
    assert.equal(state.games[r.game_id].conversion,undefined);
  }
});

test('无需打开转换台，原转换器对缺启动的 PG 和已确认入口的未适配厂商返回不同失败报告',async t=>{
  const base=mkdtempSync(join(tmpdir(),'fp-real-auto-diagnosis-')), archiveRoot=join(base,'fp');
  const games=new Map(['PG','IGT'].map((brand,i)=>['tes-'+(i+1),{id:'tes-'+(i+1),brand,externalId:String(i+1)}]));
  const rows=[];
  const work=createWorklist(games.keys(),{captureReader:async()=>rows});
  const queue=work.conversions({games,archiveRoot,completedDir:join(base,'completed'),automationInterval:50});
  t.after(async()=>{await queue.close();work.dispose();rmSync(base,{recursive:true,force:true});});
  for(const [id,game] of games){
    const task=(await work.change({action:'enqueue',gameId:id,quantity:1},'tab')).queue.next;
    const win=(await work.change({action:'next',id:task.id},'tab')).claimed.windowIds[0];
    const batch=game.externalId.padStart(32,'0'),target_game={site:id,externalId:game.externalId,brand:game.brand,name:'Fixture'};
    const panel_evidence=events(id,win,batch),dir=join(archiveRoot,id), captured=[],objects={};
    mkdirSync(join(dir,'bodies'),{recursive:true});
    if(game.brand==='IGT'){
      const html=Buffer.from('<html><body>Fixture</body></html>'),sha=createHash('sha256').update(html).digest('hex');
      objects[sha]=html.length;writeFileSync(join(dir,'bodies',sha+'.bin'),html);
      captured.push({id:1,fp_batch_id:batch,type:'document',mime:'text/html',method:'GET',state:'complete',status:200,
        url:'https://example.test/index.html',body:'bodies/'+sha+'.bin',size:html.length,sha256:sha});
    }
    const session={id:batch,target_game,state:'completed',fp_window_id:win,entered_game:true,panel_evidence};
    writeFileSync(join(dir,'manifest.json'),JSON.stringify({target_game,rows:captured,fp_archive:{version:2,
      file_count:1,objects,object_extensions:{},sessions:{[batch]:session},session_ids:[batch]}}));
    work.closeWindow(win);
    rows.push({game_id:id,errors:[],windows:[],open_windows:[],available:true,session_count:1,file_count:1,
      panel_evidence,archived_batch_ids:[batch],archived_windows:[{window_id:win,batch_id:batch}]});
  }
  let state;
  for(let i=0;i<250;i++){
    state=await work.read('tab');
    if([...games.keys()].every(id=>state.games[id].conversion?.reportUrl))break;
    await pause(40);
  }
  for(const [id,kind] of [['tes-1','needs_capture'],['tes-2','needs_adapter']]){
    const result=state.games[id].conversion;
    assert.equal(result?.status,kind,result?.message);
    assert.equal(state.games[id].canComplete,false);
    const failedReport=JSON.parse(readFileSync(queue.reportPath(result.jobId)));
    assert.equal(failedReport.failure_kind,kind);
    assert.equal(result.stage,'preflight');
    assert.deepEqual(result.checks,id==='tes-1' ? {archive:'failed'} : {archive:'passed',protocol:'failed'});
    assert.deepEqual(result.checks,failedReport.checks);
    assert.deepEqual((await queue.read()).jobs.find(j=>j.id===result.jobId).checks,failedReport.checks);
  }
});
