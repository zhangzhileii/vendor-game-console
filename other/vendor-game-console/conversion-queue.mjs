import {createHash} from 'node:crypto';
import {updateProduct} from './converter/index.mjs';
import {existsSync,lstatSync,readFileSync,realpathSync} from 'node:fs';
import {basename,dirname,isAbsolute,join,relative,resolve,sep} from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import {conversionChecks,storedChecks,publicationEligibility} from './conversion-checks.mjs';
import {createArchiveReader} from './conversion-archives.mjs';

const problem=(code,message)=>Object.assign(Error(message),{statusCode:code});
const active=s=>s==='running'||s==='queued';
const conversionStages=['archive','client','protocol','rules','typescript','service','delivery'];
const checkNames={archive:'归档身份与同版记录',client:'原版客户端资源',protocol:'原版协议与完整回合',rules:'盘面和计奖规则',typescript:'TypeScript 独立复算',service:'本地玩家与服务接口',delivery:'成品文件与交付清单'};
function conditionMessage(detail,fallback){
  const label=String(detail.label||'').trim(), reason=String(detail.reason||'').trim();
  if(!label||!reason)return reason||label||fallback;
  return reason.startsWith(label)?reason:label+' · '+reason;
}
function validDecision(d){
  return d && typeof d.id==='string' && d.id.length>0 && d.id.length<=256 &&
    typeof d.label==='string' && d.label.length>0 && typeof d.reason==='string' && d.reason.length>0 && conversionStages.includes(d.stage);
}
export function createConversionQueue({db,transaction,lockFile,games,archiveRoot,completedDir,workDir,readStates,readGameRounds,readRounds,syncArchives,refreshCaptures,conversionReady,runner,automationInterval=2000,autoAllowed=()=>true}){
  completedDir=resolve(completedDir);
  workDir=resolve(workDir || join(dirname(completedDir),'instance','conversions'));
  const archives=createArchiveReader(archiveRoot);
  const rows=()=>db.prepare("SELECT * FROM conversion_jobs WHERE status!='removed' ORDER BY id DESC").all();
  const get=id=>db.prepare('SELECT * FROM conversion_jobs WHERE id=?').get(id);
  const canRetry=(job,latest,source)=>!!source && job.id===latest?.id && (['rejected','failed'].includes(job.status) || job.status==='success' && job.delivery_mode==='manual');
  const logs=db.prepare('SELECT job_id,stage,state,message,progress,at FROM conversion_events ORDER BY id');
  const log=db.prepare('INSERT OR IGNORE INTO conversion_events(job_id,stage,state,message,progress,at) VALUES(?,?,?,?,?,?)');
  const record=(id,stage,state,message,progress)=>log.run(id,stage,state,String(message).slice(0,1800),progress,Date.now());
  // 只缓存展示用的分类和说明，避免每次刷新重复解析整份逐局报告。
  const diagnoses=new Map();
  function reportIssues(job){
    if(!job.failure_report || (!job.decision_json && job.status!=='failed'))return {};
    const path=join(workDir,job.failure_report);
    if(!diagnoses.has(path)){
      const summary={};
      try{
        if(reportFile(job.id,path)){
          const report=JSON.parse(readFileSync(path,'utf8'));
          summary.kind=report.failure_kind || report.audit?.failure_kind || null;
          summary.issues=(report.audit?.issues || []).filter(v=>['needs_capture','needs_adapter'].includes(v.kind)
            && typeof v.reason==='string').map(v=>({kind:v.kind,reason:v.reason.slice(0,1800)}));
        }
      }catch{ /* 旧报告不可读时由重新核对给出诊断。 */ }
      diagnoses.set(path,summary);
    }
    return diagnoses.get(path);
  }
  function jobList(items,data,latest,compact=false){
    const heads=new Map();
    for(const j of items)if(j.status==='success'&&!heads.has(j.game_id))heads.set(j.game_id,j.delivery_sha256);
    const history=new Map();
    for(const {job_id,...event} of compact ? [] : logs.all()){
      if(!history.has(job_id))history.set(job_id,[]);
      history.get(job_id).push(event);
    }
    return items.map(j=>{
    const g=games.get(j.game_id);
    const decision=JSON.parse(j.decision_json), manual=j.delivery_mode==='manual', artifact=JSON.parse(j.artifact_json);
    const approved=JSON.parse(j.skipped_json), diagnosis=compact ? {} : reportIssues(j);
    const historical=j.status==='success'&&heads.get(j.game_id)!==j.delivery_sha256;
    const checks=storedChecks(j), deliveryMode=artifact?.scope || j.delivery_mode;
    const eligibility=publicationEligibility({status:j.status,deliveryMode,checks,historical,hasDigest:/^[0-9a-f]{64}$/.test(j.delivery_sha256)});
    return {historical,id:j.id,gameId:j.game_id,externalId:g?.externalId||j.game_id.slice(4),nameEn:g?.nameEn||'',nameZh:g?.name||'',brand:g?.brand||'',
      status:decision?'awaiting_decision':j.status==='failed'&&j.failure_kind==='ended'?'ended':j.status,
      decision,skipped:artifact?approved.filter(d=>artifact.applied.includes(d.id)):approved,components:artifact?.components||null,
      events:history.get(j.id)||[],interactive:!!j.interactive,deliveryMode,issues:artifact?.issues || diagnosis.issues || [],
      canPublish:eligibility.allowed, publicationBlockers:eligibility.blockers, revision:j.revision, deliverySha256:j.delivery_sha256,
      checks,stage:j.verification_stage,automatic:!!j.automatic,failureKind:decision?.kind || j.failure_kind || diagnosis.kind || null,progress:j.progress,message:j.message,output:j.output,createdAt:j.created_at,finishedAt:j.finished_at,
      canRetry:canRetry(j,latest.get(j.game_id),data.get(j.game_id)),
      canReconvert:j.status==='success'&&!manual&&latest.get(j.game_id)?.id===j.id&&data.has(j.game_id),
      manifestUrl:j.status==='success'&&!manual?'/api/conversion/jobs/'+j.id+'/manifest':null,
      reportUrl:(j.failure_report&&(decision||['failed','rejected'].includes(j.status)) || j.status==='success'&&(manual||storedChecks(j).local_playable))?'/api/conversion/jobs/'+j.id+'/report':null};
    });
  }
  const saveManual=db.prepare("INSERT INTO game_status(game_id,manual_status) VALUES(?,'rework') ON CONFLICT(game_id) DO UPDATE SET manual_status='rework'");
  const clearManual=db.prepare("UPDATE game_status SET manual_status=NULL WHERE game_id=? AND manual_status='rework'");
  const currentRun=db.prepare("SELECT id,owner_pid,automatic,resume_requested FROM conversion_jobs WHERE status='running'");
  const insertJob=db.prepare("INSERT INTO conversion_jobs(game_id,revision,status,message,created_at,interactive) VALUES(?,?,'queued',?,?,?)");
  const pendingChecks=db.prepare(`SELECT v.* FROM capture_verifications v WHERE v.job_id IS NULL AND v.queue_dismissed=0 AND
    v.scope=(SELECT coalesce(q.family,q.batch_id) FROM queue_items q WHERE q.game_id=v.game_id AND q.phase<>'removed' ORDER BY sequence DESC LIMIT 1)
    AND NOT EXISTS(SELECT 1 FROM queue_items q WHERE q.game_id=v.game_id AND q.phase NOT IN ('finished','removed'))`);
  const waiting=db.prepare('UPDATE capture_verifications SET message=? WHERE game_id=? AND scope=? AND message<>?');
  const attach=db.prepare("UPDATE capture_verifications SET job_id=?,message='' WHERE game_id=? AND scope=?");
  const sameRevision=db.prepare(`SELECT * FROM conversion_jobs WHERE game_id=? AND revision=? AND status<>'removed'
    ORDER BY (status='success') DESC,(status='success' AND delivery_mode='verified') DESC,id DESC LIMIT 1`);
  const autoQueued=db.prepare("SELECT 1 FROM conversion_jobs WHERE (automatic=1 OR resume_requested=1) AND decision_json IS NULL AND status='queued' LIMIT 1");
  const openCaptures=db.prepare(`SELECT 1 FROM queue_items q LEFT JOIN queue_slots t USING(batch_id)
    LEFT JOIN spin_runs s USING(window_id) WHERE q.phase='current' OR (q.phase='unmet' AND (t.goal=t.carried OR s.confirmed=s.target)) LIMIT 1`);
  const captureRequests=db.prepare('SELECT DISTINCT game_id FROM capture_verifications');
  const requeue=db.prepare("UPDATE conversion_jobs SET status='queued',progress=0,checks_json='{}',verification_stage=NULL,message='等待恢复自动验算',owner_pid=NULL WHERE id=? AND status='running'");
  const spinGoals=db.prepare(`WITH latest AS (
      SELECT game_id,coalesce(family,batch_id) AS scope FROM queue_items q
      WHERE phase<>'removed' AND sequence=(SELECT max(x.sequence) FROM queue_items x WHERE x.game_id=q.game_id AND x.phase<>'removed')
    )
    SELECT q.game_id,s.batch_id AS archive,t.window_id,(t.carried=t.goal) AS manual,
      (q.phase='finished' AND coalesce(q.family,q.batch_id)<>latest.scope) AS historical,
      (q.phase='finished' AND (t.carried=t.goal OR (s.closed AND s.archived
        AND (CASE WHEN s.spin_mode='dynamic' THEN s.phase='completed' AND s.ready_entry IS NOT NULL
             ELSE s.confirmed=s.target AND t.carried+s.confirmed>=t.goal END)))) AS met
    FROM queue_items q JOIN latest ON latest.game_id=q.game_id LEFT JOIN queue_slots t USING(batch_id) LEFT JOIN spin_runs s ON s.window_id=t.window_id
    WHERE q.phase<>'removed' AND t.returned_to IS NULL AND
      (t.window_id IS NOT NULL OR q.phase<>'finished')
      AND (q.phase<>'finished' OR t.goal>0 OR coalesce(q.family,q.batch_id)=latest.scope)
      AND NOT EXISTS(SELECT 1 FROM queue_slots c WHERE c.source_id=t.window_id)`);
  const notReady='还有窗口尚未满足所选模式的固定 Spin 目标或动态采集条件，或缺少已归档的规则、赔付表页面证据。';
  const blockedRevision=db.prepare("SELECT status FROM conversion_jobs WHERE game_id=? AND revision=? AND status IN ('success','rejected') ORDER BY id DESC LIMIT 1");
  const interrupted=db.prepare("UPDATE conversion_jobs SET status='failed',message='工作台在转换期间中断，请重新加入队列核对产物。',finished_at=?,owner_pid=NULL WHERE id=? AND status='running'");
  // 单独的 SQLite 文件只作为跨进程互斥锁。进程终止会释放系统文件锁，与 PID 复用无关。
  let ownership, held=false;
  function acquire(){
    if(held)return false;
    ownership??=new DatabaseSync(lockFile);
    try{
      ownership.exec('BEGIN IMMEDIATE');
      held=true;
      return true;
    }catch(error){
      if(error.errcode===5 || error.errcode===6)return false;
      throw error;
    }
  }
  function release(){
    if(held){
      ownership.exec('ROLLBACK');
      held=false;
    }
  }
  const store=join(dirname(completedDir),'instance','conversion-history',basename(completedDir));
  const pending=join(store,'pending.json');
  function reconcileMerge(){
    if(!existsSync(pending))return;
    const committed=Object.fromEntries(db.prepare("SELECT id,delivery_sha256 FROM conversion_jobs WHERE status='success'").all().map(j=>[j.id,j.delivery_sha256]));
    updateProduct('recover',completedDir,committed);
  }
  function recoverInterrupted(){
    const current=currentRun.get();
    if((!current && !existsSync(pending)) || !acquire())return;
    try {
      reconcileMerge();
      if(current){
        if(current.automatic||current.resume_requested)requeue.run(current.id);
        else interrupted.run(Date.now(),current.id);
      }
    }finally{release();}
  }
  recoverInterrupted();
  let executing=null,controller=null,closing=false,polling=null,manualDrain=false;
  async function inputs(force){
    await syncArchives?.();
    const observations=await archives.read(force);
    const submitted=new Set(captureRequests.all().map(r=>r.game_id));
    return new Map(observations.filter(a=>games.has(a.id) && games.get(a.id).brand===a.brand &&
      (submitted.has(a.id)||a.entered||a.windows.some(id=>Number(readRounds?.(id))>0))).map(a=>[a.id,a]));
  }
  function readySources(sources){
    const ready=new Map([...sources].filter(([,source])=>conversionReady(source)));
    for (const goal of spinGoals.all()) {
      const source=ready.get(goal.game_id);
      if (!source) continue;
      const hasWindow=source.panelWindows.some(w=>w.window_id===goal.window_id && (goal.manual || w.batch_id===goal.archive));
      // 旧版成品任务已将 Spin 窗位绑定到这个批号。旧清单可缺少窗号，但不能与已有窗号矛盾。
      const legacy=goal.historical && !goal.manual && source.legacySpinSessions.includes(goal.archive);
      if (!goal.met || (!hasWindow && !legacy)) ready.delete(goal.game_id);
    }
    return ready;
  }
  function requireSource(id,sources,ready){
    if (!sources.has(id)) throw problem(409,'该游戏缺少可核对的成功抓取归档。');
    if (!ready.has(id)) throw problem(409,notReady);
    return ready.get(id);
  }
  let cachedReady=new Map(), cachedSourceIds=null, cachedOverviewGames=[];
  function latestJobs(jobs){
    const latest=new Map();
    for(const job of jobs)if(!latest.has(job.game_id))latest.set(job.game_id,job);
    return latest;
  }
  function progress(){
    const jobs=rows();
    return {jobs:jobList(jobs,cachedReady,latestJobs(jobs)),running:!!executing||jobs.some(j=>j.status==='running')};
  }
  function view(data){
    cachedSourceIds=new Set(data.keys());
    data=readySources(data);
    cachedReady=data;
    const jobs=rows(), latest=latestJobs(jobs), blocked=new Set();
    for(const job of jobs){
      if(['success','rejected'].includes(job.status))blocked.add(job.game_id+'/'+job.revision);
    }
    const state=readStates(), totals=readGameRounds?.(db.prepare('SELECT wallet_rowid FROM spin_counter_epoch WHERE id=1').get().wallet_rowid);
    const available=[];
    for(const [id,a] of data){
      const g=games.get(id),s=state[id];
      available.push({gameId:id,externalId:g.externalId,nameEn:g.nameEn||'',nameZh:g.name||'',brand:g.brand,sessionCount:a.sessionCount,
        fileCount:a.fileCount,spinResponseCount:a.spinResponseCount,spinCount:Math.max(s?.spinCount||0,totals?.get(String(g.externalId))||0),
        status:s?.status==='unseen'?'success':s?.status||'success',
        canQueue:!active(latest.get(id)?.status) && !blocked.has(id+'/'+a.revision)});
    }
    available.sort((a,b)=>a.brand.localeCompare(b.brand)||a.externalId.localeCompare(b.externalId,'en',{numeric:true}));
    cachedOverviewGames=available.map(({gameId,canQueue})=>({gameId,canQueue}));
    return {games:available,jobs:jobList(jobs,data,latest),running:!!executing||jobs.some(j=>j.status==='running')};
  }
  function outputDir(path,root=completedDir){
    const safe=resolve(path), rel=relative(root,safe);
    if(!rel||isAbsolute(rel)||rel==='..'||rel.startsWith('..'+sep)||realpathSync(safe)!==safe||!lstatSync(safe).isDirectory())throw Error('成品不在本机 completed 目录内。');
    return safe;
  }
  function historicalManifest(j){
    if(!j.output?.startsWith('completed/') || !/^[a-f0-9]{64}$/.test(j.delivery_sha256||''))throw Error('任务缺少清单摘要');
    const manual=j.delivery_mode==='manual',limited=JSON.parse(j.artifact_json)?.scope==='base_lines';
    for(const [path,root] of [[join(completedDir,j.output.slice(10)),completedDir],[join(store,'versions',j.delivery_sha256),join(store,'versions')]]){
      try{
        const f=manifest(path,manual,limited,root);
        if(createHash('sha256').update(readFileSync(f)).digest('hex')===j.delivery_sha256)return f;
      }catch{/* 当前版已更换时按任务原始摘要查找。 */}
    }
    throw Error('未找到与本任务一致的交付版本。');
  }
  function manifest(path,manual=false,limited=false,root=completedDir){
    const name=limited?'普通局清单.json':manual?'人工放行清单.json':'GTT交付清单.json';
    const f=join(outputDir(path,root),name);
    if(realpathSync(f)!==f||!lstatSync(f).isFile())throw Error('交付清单缺失。');
    return f;
  }
  function reportFile(id,path){
    if (typeof path!=='string' || !isAbsolute(path)) return null;
    const name=basename(path);
    if (!new RegExp('^failure-'+id+'-[0-9a-f]{8}\\.json$').test(name) || join(workDir,name)!==path) return null;
    try {
      if(realpathSync(path)===path && lstatSync(path).isFile()) return name;
    } catch { /* 失败原因仍保留在队列，诊断文件不可用时不提供下载。 */ }
    return null;
  }
  const event=db.prepare("UPDATE conversion_jobs SET progress=max(progress,?),message=?,checks_json=?,verification_stage=? WHERE id=? AND status='running'");
  const finish=db.prepare("UPDATE conversion_jobs SET status=?,progress=?,message=?,output=?,failure_report=?,checks_json=?,verification_stage=?,finished_at=?,owner_pid=NULL,resume_requested=0 WHERE id=? AND status='running'");
  async function drain(){
    if(!acquire())return;
    try{
      // 崩溃可能发生在本次页面状态查询后、领取工作锁前。
      const abandoned=currentRun.get();
      if(abandoned) { if(abandoned.automatic||abandoned.resume_requested) requeue.run(abandoned.id); else interrupted.run(Date.now(),abandoned.id); }
      await runQueuedJobs();
    }finally{release();}
  }
  async function runQueuedJobs(archiveJob){
    while(!closing){
      const job=transaction(()=>{
        if(currentRun.get())return;
        const next=archiveJob?get(archiveJob.id):db.prepare(`SELECT * FROM conversion_jobs WHERE status='queued' AND decision_json IS NULL
          AND (automatic=1 OR resume_requested=1 OR ?) AND (interactive=0 OR NOT EXISTS(
            SELECT 1 FROM conversion_jobs p WHERE p.status='queued' AND p.decision_json IS NOT NULL))
          ORDER BY resume_requested DESC,id LIMIT 1`).get(Number(manualDrain));
        if(next)db.prepare("UPDATE conversion_jobs SET status='running',progress=max(1,progress),message='正在核对抓取清单',owner_pid=?,resume_requested=interactive WHERE id=?").run(process.pid,next.id);
        return next;
      });
      if(!job)break;
      controller=new AbortController();
      const skipped=JSON.parse(job.skipped_json);
      let checks={},stage=null,highWater=job.progress;
      function onProgress(n,msg,reported,reportedStage,phase,detail){
        if(closing||!Number.isFinite(n))return;
        highWater=Math.max(highWater,Math.min(99,Math.max(1,Math.trunc(n))));
        const current=conversionStages.includes(phase)?phase:conversionStages.find(k=>reported?.[k]==='running');
        const message=String(msg||'正在转换').slice(0,1000);
        for(const k of conversionStages){
          if(reported?.[k]==='passed' && checks[k]!=='passed' && !skipped.some(d=>d.stage===k))
            record(job.id,k,'passed',checkNames[k]+'验证通过',highWater);
        }
        if(current){
          if(detail && ['passed','failed','skipped','running'].includes(detail.status))
            record(job.id,current,detail.status,conditionMessage(detail,message),highWater);
          else record(job.id,current,'running',typeof detail==='string'?detail:message,highWater);
        }
        event.run(highWater,message,updateChecks(reported),updateStage(reportedStage),job.id);
      }
      function updateStage(value){
        if(value==='preflight' || value==='conversion')stage=value;
        return stage;
      }
      function updateChecks(reported,finished=false){
        checks=conversionChecks({...checks,...conversionChecks(reported)},finished);
        for(const d of skipped)checks[d.stage]='skipped';
        return JSON.stringify(checks);
      }
      try{
        let a=archiveJob?.source;
        if(!a){
          const data=await inputs(true);
          a=requireSource(job.game_id,data,readySources(data));
        }
        if(a.revision!==job.revision)throw Object.assign(Error('入队后抓取归档已经更新，请将最新记录重新加入队列。'),{code:'revision_changed',verification_stage:'preflight',checks:{archive:'failed'}});
        if(closing || controller.signal.aborted)throw Error('自动验算等待工作台恢复。');
        const convert=runner||(await import('./converter/index.mjs')).convertGame;
        const out=await convert({deferMerge:true,game:games.get(job.game_id),archiveDir:a.directory,archiveRevision:a.revision,completedDir,workDir,jobId:String(job.id),signal:controller.signal,
          interactive:!!job.interactive,skipped,onProgress});
        // 某项在这次重跑重新通过，按最终实际使用的决定记入验收结果。
        const applied=out.skipped||[], limited=out.delivery_mode==='base_lines', manual=limited||out.delivery_mode==='manual';
        const granted=new Set(skipped.map(d=>d.id));
        if(!Array.isArray(applied)||manual!==(limited||applied.length>0)||applied.some(d=>!granted.has(d.id)) ||
          (!manual&&Object.values(out.checks||{}).includes('skipped')))throw Error('成品跳过记录与本次人工决定不一致。');
        checks=conversionChecks(out.checks || checks,true);
        for(const d of applied)checks[d.stage]='skipped';
        updateStage(out.verification_stage);
        const after=(await archives.read(true)).find(a=>a.id===job.game_id);
        if(!after || after.revision!==job.revision)throw Object.assign(Error('验算期间归档已经更新，等待核对新的修订。'),{code:'revision_changed'});
        let target,deliveryHash,components=out.components||null;
        try {
          const root=runner?completedDir:join(store,'candidates');
          target=outputDir(out.output,root);
          const bytes=readFileSync(manifest(target,manual,limited,root));
          if(manual){
            const report=join(target,'docs','逐局验收.json');
            if(realpathSync(report)!==report||!lstatSync(report).isFile())throw Error('缺少逐局报告。');
            const doc=JSON.parse(bytes);
            if(doc.kind!==(limited?'local-base-lines':'local-manual-export') || doc.publication_ready!==false || doc.game?.id!==job.game_id
                || !Array.isArray(doc.skipped) || JSON.stringify(doc.skipped.map(d=>d.id).sort())!==JSON.stringify(applied.map(d=>d.id).sort()))
              throw Error('人工清单的游戏或已使用的决定不一致。');
            components=doc.components;
            if(limited && (!components?.calculation || !components?.launch_script || !Array.isArray(doc.issues)))
              throw Error('普通局产物缺少计算服务、启动脚本或待处理清单。');
            if(limited)out.issues=doc.issues;
            if(!components||['frontend','calculation','launch_script'].some(k=>typeof components[k]!=='boolean'))throw Error('人工清单缺少产物组成。');
          }
          deliveryHash=createHash('sha256').update(bytes).digest('hex');
        } catch(error) {
          throw Object.assign(Error('成品交付清单无法读取或校验。',{cause:error}),{verification_stage:'conversion',checks:{delivery:'failed'}});
        }
        if(!runner){
          const busy=db.prepare("SELECT 1 FROM gtt_publications p JOIN conversion_jobs c ON p.conversion_id=c.id WHERE c.game_id=? AND p.status IN ('queued','running') LIMIT 1").get(job.game_id);
          if(busy)throw Error('本款游戏正在发布，已保留候选，请待发布结束再合并。');
          target=outputDir(updateProduct('merge',completedDir,{candidate:target,expected:deliveryHash,job:job.id,game_id:job.game_id,revision:job.revision}));
        }
        transaction(()=>{
          if(!runner)db.prepare("UPDATE conversion_jobs SET output=? WHERE game_id=? AND status='success'").run(['completed',...relative(completedDir,target).split(sep)].join('/'),job.game_id);
          finish.run('success',100,String(out.message||'转换成功，待发布到 GTT。').slice(0,2000),['completed',...relative(completedDir,target).split(sep)].join('/'),'',JSON.stringify(checks),stage,Date.now(),job.id);
          db.prepare('UPDATE conversion_jobs SET delivery_sha256=?,delivery_mode=?,artifact_json=? WHERE id=?').run(deliveryHash,manual?'manual':'verified',
            JSON.stringify({components,applied:applied.map(d=>d.id),...(limited?{scope:'base_lines',issues:out.issues}:{})}),job.id);
          record(job.id,'delivery',checks.delivery==='skipped'?'skipped':'passed',limited?'已生成本地普通局，特殊玩法见待处理清单':manual?'已生成本地人工放行产物':'成品交付清单已核对',100);
          if(!job.automatic && !archiveJob) {
            const scope=db.prepare("SELECT coalesce(family,batch_id) AS scope FROM queue_items WHERE game_id=? AND phase<>'removed' ORDER BY sequence DESC LIMIT 1").get(job.game_id)?.scope || 'manual';
            // 人工发起的实际验算也可佐证这份已归档任务。仍在收集的下一份任务独立判断。
            if(!db.prepare("SELECT 1 FROM queue_items WHERE game_id=? AND phase NOT IN ('removed','finished') LIMIT 1").get(job.game_id))
              db.prepare('INSERT INTO capture_verifications(game_id,scope,job_id) VALUES(?,?,?) ON CONFLICT(game_id,scope) DO UPDATE SET job_id=excluded.job_id').run(job.game_id,scope,job.id);
          }
          if(!archiveJob)clearManual.run(job.game_id);
        });
        if(!runner)reconcileMerge();
      }catch(e){
        if(!runner && existsSync(pending))reconcileMerge();
        const report=reportFile(job.id,e.report)||'';
        transaction(()=>{
          if(closing && (job.automatic || job.interactive)) { requeue.run(job.id); return; }
          if(job.interactive && validDecision(e.decision) && !skipped.some(d=>d.id===e.decision.id)){
            const {id,label,reason,stage:phase}=e.decision;
            const decision={id,label:label.slice(0,160),reason:reason.slice(0,1800),stage:phase};
            if(['needs_capture','needs_adapter','failed'].includes(e.decision.kind))decision.kind=e.decision.kind;
            record(job.id,phase,'failed',conditionMessage(decision,decision.reason),highWater);
            db.prepare(`UPDATE conversion_jobs SET status='queued',message=?,decision_json=?,failure_report=?,checks_json=?,
              verification_stage=?,owner_pid=NULL,resume_requested=0 WHERE id=? AND status='running'`).run(
              decision.reason,JSON.stringify(decision),report,updateChecks({...e.checks,[phase]:'failed'},true),updateStage(e.verification_stage),job.id);
            return;
          }
          finish.run('failed',get(job.id)?.progress||0,String(e.message||'转换器执行失败。').slice(0,2000),'',report,updateChecks(e.checks,true),updateStage(e.verification_stage),Date.now(),job.id);
          const kind=['needs_capture','needs_adapter'].includes(e.failureKind) ? e.failureKind : 'failed';
          db.prepare('UPDATE conversion_jobs SET failure_kind=? WHERE id=?').run(kind,job.id);
          if(e.code==='revision_changed')db.prepare('UPDATE capture_verifications SET job_id=NULL WHERE job_id=?').run(job.id);
        });
      }
      finally{controller=null;}
      if(archiveJob)break;
    }
  }
  function run(manual=false){
    if(closing || !manual && !autoAllowed())return;
    if(manual)manualDrain=true;
    if(!executing)executing=drain().catch(error=>{
      console.error('转换队列暂时无法继续。',error?.code||'');
    }).finally(()=>{executing=null;manualDrain=false;});
  }
  function reconcile(data){
    const ready=readySources(data);
    transaction(()=>{
      for(const request of pendingChecks.all()){
        const source=ready.get(request.game_id);
        if(!source){
          const reason=data.has(request.game_id) ? '等待核对本任务各窗口的归档和菜单证据。' : '等待在本机原件目录确认这款游戏的有效归档。';
          waiting.run(reason,request.game_id,request.scope,reason);
          continue;
        }
        let job=sameRevision.get(request.game_id,source.revision);
        if(!job){
          const previous=db.prepare("SELECT id,status,decision_json FROM conversion_jobs WHERE game_id=? AND status IN ('queued','running')").get(request.game_id);
          if(previous?.status==='running'||previous?.decision_json)continue;
          if(previous)db.prepare("UPDATE conversion_jobs SET status='failed',failure_kind='failed',verification_stage='preflight',checks_json=?,message='归档已经更新，改验新修订。',finished_at=? WHERE id=?").run(JSON.stringify({archive:'failed'}),Date.now(),previous.id);
          const id=insertJob.run(request.game_id,source.revision,'采集已归档，等待自动验算',Date.now(),0).lastInsertRowid;
          job=get(id);
        }
        if(job.status==='success'){
          let intact=false;
          try{
            const file=historicalManifest(job);
            intact=job.output.startsWith('completed/') && createHash('sha256').update(readFileSync(file)).digest('hex')===job.delivery_sha256;
          }catch { /* 旧交付文件可能移动；保留历史成功记录。 */ }
          if(!intact){
            const issue=db.prepare(`INSERT INTO conversion_jobs(game_id,revision,status,message,created_at,finished_at,automatic,failure_kind,verification_stage,checks_json)
              VALUES(?,?,'failed','此修订的历史交付清单缺失或校验和变化，请重新验证。',?,?,1,'failed','conversion',?)`)
              .run(request.game_id,source.revision,Date.now(),Date.now(),JSON.stringify({delivery:'failed'}));
            job=get(issue.lastInsertRowid);
          }
        }
        if(job.status==='queued'&&!job.interactive)db.prepare('UPDATE conversion_jobs SET automatic=1 WHERE id=?').run(job.id);
        attach.run(job.id,request.game_id,request.scope);
      }
    });
  }
  async function poll(){
    if(closing || !autoAllowed())return;
    if(openCaptures.get())await refreshCaptures();
    if(closing || !autoAllowed())return;
    recoverInterrupted();
    if(pendingChecks.get()){
      const data=await inputs(false);
      if(closing || !autoAllowed())return;
      reconcile(data);
    }
    if(autoQueued.get())run();
  }
  function tick(){
    if(!closing && !polling)polling=poll().catch(error=>{
      console.error('自动验算暂时无法核对归档。',error?.code||'');
    }).finally(()=>{polling=null;});
    return polling;
  }
  const timer=setInterval(tick,automationInterval);
  timer.unref();
  return {
    busy:()=>!!executing,
    progress,
    // 明确指定一份已归档的输入，可在采集配额之外独立验算。沿用队列的原版验收、合并及修订检查。
    async convertArchive(gameId,revision){
      if(closing || !games.has(gameId) || !/^[0-9a-f]{64}$/.test(revision))throw problem(400,'归档游戏或修订无效。');
      if(!acquire())throw problem(409,'转换工作台已有任务在运行。');
      try{
        if(currentRun.get())throw problem(409,'转换工作台已有运行记录，请先核对。');
        reconcileMerge();
        const source=(await archives.read(true)).find(a=>a.id===gameId && a.brand===games.get(gameId).brand);
        if(!source || source.revision!==revision)throw problem(409,'指定的游戏归档已变化或不可读取。');
        const id=Number(insertJob.run(gameId,revision,'正在逐款验算指定归档',Date.now(),0).lastInsertRowid);
        await runQueuedJobs({id,source});
        return get(id);
      }finally{release();}
    },
    overview(){
      const jobs=rows();
      return {games:cachedOverviewGames, sourceIds:cachedSourceIds,
        jobs:jobList(jobs,cachedReady,latestJobs(jobs),true)};
    },
    async read(){recoverInterrupted();return view(await inputs(false));},
    async change(input){
      if(closing)throw problem(503,'转换控制台正在关闭。');
      // 人工决定始终比归档扫描先落盘。重新运行时独立核对入队修订。
      if(['skip','end','recheck'].includes(input.action)){
        if(!Number.isSafeInteger(input.id)||input.id<1||typeof input.conditionId!=='string')throw problem(400,'缺少任务或验证编号。');
        transaction(()=>{
          const job=get(input.id);
          if(!job)throw problem(404,'转换任务不存在。');
          const decision=JSON.parse(job.decision_json);
          if(job.status!=='queued' || !decision || decision.id!==input.conditionId)throw problem(409,'这项验证已处理或已经变化，请刷新队列。');
          if(input.action==='recheck'){
            // 「重新核对本款」暂停上次整队启动留下的手工续跑标记。未执行任务仍在原位。
            db.prepare("UPDATE conversion_jobs SET resume_requested=0 WHERE id<>? AND status='queued' AND automatic=0 AND decision_json IS NULL AND resume_requested=1").run(job.id);
            manualDrain=false;
            db.prepare(`UPDATE conversion_jobs SET decision_json=NULL,resume_requested=1,progress=0,
              checks_json='{}',failure_kind='',failure_report='',message='使用当前转换器重新核对' WHERE id=?`).run(job.id);
            record(job.id,decision.stage,'running','重新核对上次未通过的条件',0);
          }else if(input.action==='skip'){
            const skipped=JSON.parse(job.skipped_json);
            skipped.push(decision);
            db.prepare(`UPDATE conversion_jobs SET skipped_json=?,decision_json=NULL,resume_requested=1,
                checks_json=?,message='已跳过该项验证，等待继续转换' WHERE id=?`).run(
                JSON.stringify(skipped),JSON.stringify({...storedChecks(job),[decision.stage]:'skipped'}),job.id);
            record(job.id,decision.stage,'skipped',conditionMessage(decision,decision.reason),job.progress);
          }else{
            db.prepare(`UPDATE conversion_jobs SET status='failed',failure_kind='ended',decision_json=NULL,resume_requested=0,
              finished_at=?,message=? WHERE id=?`).run(Date.now(),'已结束转换。'+decision.reason,job.id);
            record(job.id,decision.stage,'ended','操作员结束了本次转换',job.progress);
          }
        });
        run(input.action!=='recheck');
        return view(await inputs(false));
      }
      const data=await inputs(true);
      transaction(()=>{
        recoverInterrupted();
        const ready=readySources(data);
        const latest=id=>db.prepare("SELECT * FROM conversion_jobs WHERE game_id=? AND status!='removed' ORDER BY id DESC LIMIT 1").get(id);
        switch(input.action){
          case 'enqueue':{
            if(!Array.isArray(input.gameIds)||!input.gameIds.length||input.gameIds.length>games.size)throw problem(400,'请选择要转换的游戏。');
            const selected=[...new Set(input.gameIds)];
            for(const id of selected){
              const source=requireSource(id,data,ready);
              const last=latest(id);
              if(last && active(last.status))continue;
              const blocked=blockedRevision.get(id,source.revision);
              if(blocked)throw problem(409,blocked.status==='rejected'?'此版归档已驳回。补抓后可加入队列，转换器更新后可在任务中点「重新验证」。':'此版归档已转换成功。');
              insertJob.run(id,source.revision,'等待转换',Date.now(),1);
            }
            break;
          }
          case 'start':
            if(!db.prepare("SELECT id FROM conversion_jobs WHERE status IN ('queued','running')").get())throw problem(409,'转换队列为空。');
            // 用户从转换台明确启动的队列使用逐项决策，包括已排队但还未执行的自动任务。
            db.prepare("UPDATE conversion_jobs SET interactive=1,resume_requested=1 WHERE status='queued' AND decision_json IS NULL").run();
            break;
          case 'retry':
          case 'reconvert':
          case 'reject':
          case 'remove':{
            if(!Number.isSafeInteger(input.id)||input.id<=0)throw problem(400,'任务编号无效。');
            const j=get(input.id);
            if(!j)throw problem(404,'转换任务不存在。');
            if(input.action==='retry'||input.action==='reconvert'){
              const source=requireSource(j.game_id,data,ready);
              const allowed=input.action==='reconvert'
                ? j.status==='success'&&j.delivery_mode==='verified'&&latest(j.game_id)?.id===j.id
                : canRetry(j,latest(j.game_id),source);
              if(!allowed)throw problem(409,'请从该游戏最近一次已结束的任务重新转换。');
              // 值守复验不弹出人工放行选项。缺件须生成正式失败报告，供原票按剩余额度补录。
              const strict=input.strict===true;
              const nextId=insertJob.run(j.game_id,source.revision,'等待重新验证',Date.now(),strict?0:1).lastInsertRowid;
              if(strict)db.prepare('UPDATE conversion_jobs SET resume_requested=1 WHERE id=?').run(nextId);
              // 已验收的正式版在新候选合入前继续生效。
              const changed=j.status==='success'&&j.delivery_mode==='verified'?{changes:0}:
                db.prepare('UPDATE capture_verifications SET job_id=? WHERE job_id=?').run(nextId,j.id);
              if(changed.changes)db.prepare('UPDATE conversion_jobs SET automatic=1 WHERE id=?').run(nextId);
            }else if(input.action==='remove'){
              if(j.status!=='queued'||j.decision_json)throw problem(409,'只能移除等待中的任务。');
              if(j.automatic)db.prepare("UPDATE conversion_jobs SET status='failed',failure_kind='failed',message='已取消这次自动验算，可重新验证。',finished_at=? WHERE id=?").run(Date.now(),j.id);
              else db.prepare("UPDATE conversion_jobs SET status='removed' WHERE id=?").run(j.id);
            }else{
              if(j.status!=='failed'||latest(j.game_id)?.id!==j.id)throw problem(409,'只能驳回该游戏最近一次失败的转换。');
              if(data.has(j.game_id)&&data.get(j.game_id).revision!==j.revision)throw problem(409,'此游戏已有新归档，请直接将最新记录入队。');
              db.prepare("UPDATE conversion_jobs SET status='rejected' WHERE id=?").run(j.id);
              saveManual.run(j.game_id);
            }
            break;
          }
          default:throw problem(400,'转换操作无效。');
        }
      });
      if(input.action==='start')run(true);
      else if(input.action==='retry' && input.strict===true)run();
      else if(autoQueued.get())run();
      return view(data);
    },
    manifestPath(id){
      const j=get(id);
      if(!j||j.status!=='success'||j.delivery_mode==='manual'||!j.output.startsWith('completed/'))throw problem(404,'此任务没有可发布的交付清单。');
      try{return historicalManifest(j);}catch{throw problem(404,'交付清单不存在或位置已改变。');}
    },
    reportPath(id){
      const job=get(id);
      if(job?.status==='success' && job.output.startsWith('completed/')){
        try {
          const file=historicalManifest(job),report=join(dirname(file),'docs','逐局验收.json');
          const entry=JSON.parse(readFileSync(file)).files?.find(f=>f.path==='docs/逐局验收.json');
          if(realpathSync(report)===report && lstatSync(report).isFile() &&
            (runner&&!entry || entry?.sha256===createHash('sha256').update(readFileSync(report)).digest('hex')))return report;
        } catch {}
      }
      if (job?.failure_report && (job.decision_json || ['failed','rejected'].includes(job.status))) {
        const path=join(workDir,job.failure_report);
        if(reportFile(id,path)===job.failure_report)return path;
      }
      throw problem(404,'此任务没有可下载的验收报告。');
    },
    async close(){closing=true;clearInterval(timer);controller?.abort();try{await polling;await executing;}finally{archives.close();ownership?.close();}},
  };
}
