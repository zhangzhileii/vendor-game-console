// 一次原生点击对应一笔待确认操作。网络超时仍保留该操作，只凭本窗钱包的回合回执推进。
import {captureDecision,supportsRewardEntry} from './panel-conditions.mjs';
const bad = message => Object.assign(new Error(message), {statusCode:400});
const validId = value => typeof value === 'string' && /^[a-f0-9]{32}$/.test(value);
const validSha = value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const validSid = value => typeof value === 'string' && /^[1-9][0-9]{0,23}$/.test(value);
const recoveredReasons = new Set(['game_stalled','awaiting_reconciliation','receipt_arrived','reload_entry','reward_unsettled']);
const watchdogExhausted=(input,policy)=>Number.isSafeInteger(input.retries) && input.retries>=policy.retries &&
  input.seconds===(policy.seconds ?? 20);

export function createSpinRuns(db, withUnsettledRejection, batchSampling=()=>false,stopWhenReady=()=>false) {
  const find = db.prepare('SELECT * FROM spin_runs WHERE window_id=?');
  const watchdogPolicy=db.prepare('SELECT no_spin_seconds AS seconds,entry_seconds AS entrySeconds,max_spin_retries AS retries FROM worklist_settings WHERE id=1');
  const nextRevision = '(SELECT coalesce(max(revision),0)+1 FROM spin_runs)';
  const add = db.prepare(`INSERT OR IGNORE INTO spin_runs(window_id,game_id,target,revision,recorder_group,spin_mode)
    SELECT ?,?,target,${nextRevision},?,mode FROM (SELECT coalesce(
      (SELECT s.goal-s.carried FROM queue_slots s JOIN queue_items q ON q.batch_id=s.batch_id WHERE s.window_id=? AND q.game_id=?),
      spin_target) AS target,coalesce((SELECT q.spin_mode FROM queue_slots s JOIN queue_items q USING(batch_id) WHERE s.window_id=?),spin_mode) AS mode
      FROM worklist_settings WHERE id=1) WHERE target>0`);
  const writePhase = db.prepare(`UPDATE spin_runs SET phase=?,entered=max(entered,?),revision=${nextRevision} WHERE window_id=? AND closed=0`);
  const claim = db.prepare("UPDATE spin_runs SET pending=?,baseline=?,claim_response_sha256=?,phase='awaiting' WHERE window_id=? AND confirmed=? AND pending IS NULL AND closed=0");
  const confirm = db.prepare(`UPDATE spin_runs SET confirmed=confirmed+1,pending=NULL,baseline=NULL,
    failure_reason=CASE WHEN failure_reason='awaiting_reconciliation' THEN 'receipt_arrived' ELSE failure_reason END,
    phase=CASE WHEN phase='failed' OR closed=1 THEN phase ELSE 'ready' END WHERE window_id=? AND pending=? AND confirmed<target`);
  const release = db.prepare("UPDATE spin_runs SET pending=NULL,baseline=NULL,phase='ready' WHERE window_id=? AND pending=? AND closed=0");
  const reloadEntry = db.prepare(`UPDATE spin_runs SET entry_retry=1,reward_entry_sha256=coalesce(reward_entry_sha256,?)
    WHERE window_id=? AND closed=0 AND pending IS NULL AND (entry_retry=0 OR (reward_entry_sha256 IS NULL AND ? IS NOT NULL))`);
  const save = db.prepare("UPDATE spin_runs SET batch_id=?,phase='saving' WHERE window_id=? AND confirmed=target AND pending IS NULL AND closed=0");
  const dynamicSave = db.prepare("UPDATE spin_runs SET ready_entry=?,ready_response_sha256=?,phase='saving' WHERE window_id=? AND batch_id=? AND pending IS NULL AND closed=0");
  const failCapture = db.prepare("UPDATE spin_runs SET phase='failed',failure_reason=?,capture_issue=?,revision="+nextRevision+" WHERE window_id=? AND pending IS NULL");
  const failReward=db.prepare("UPDATE spin_runs SET phase='failed',failure_reason='reward_timeout',capture_issue=?,reward_timeout_revision=?,revision="+nextRevision+" WHERE window_id=? AND closed=0");
  const resumeReward=db.prepare(`UPDATE spin_runs SET phase=CASE WHEN pending IS NULL THEN 'ready' ELSE 'awaiting' END,
    failure_reason=NULL,capture_issue=NULL,reward_timeout_revision=NULL,revision=${nextRevision} WHERE window_id=? AND closed=0`);
  const resumeSettled=db.prepare(`UPDATE spin_runs SET phase='ready',confirmed=?,pending=NULL,baseline=NULL,
    failure_reason=NULL,capture_issue=NULL,entry_retry=0,reward_entry_sha256=NULL,recovered_spin_sha256=?,
    revision=${nextRevision} WHERE window_id=? AND closed=0`);
  const trackTask=db.prepare(`INSERT INTO adaptation_tasks(game_id,version,kind,reason,evidence_sha,window_id,batch_id,updated)
    VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(game_id,version) DO UPDATE SET kind=excluded.kind,reason=excluded.reason,
    evidence_sha=excluded.evidence_sha,window_id=excluded.window_id,batch_id=excluded.batch_id,updated=excluded.updated
    WHERE kind!=excluded.kind OR reason!=excluded.reason OR evidence_sha IS NOT excluded.evidence_sha OR window_id!=excluded.window_id`);
  const taskFor=db.prepare('SELECT id FROM adaptation_tasks WHERE game_id=? AND version=?');
  function track(run,protocol,decision) {
    const version=protocol?.entrySha256 || run.batch_id;
    trackTask.run(run.game_id,version,decision.action,decision.reason || '等待原包核对',protocol?.sourceSha256 || null,
      run.window_id,run.batch_id,Date.now());
    const {id}=taskFor.get(run.game_id,version);
    if(run.adaptation_id!==id) db.prepare('UPDATE spin_runs SET adaptation_id=? WHERE window_id=?').run(id,run.window_id);
  }
  const fail = db.prepare(`UPDATE spin_runs SET phase='failed',failure_reason=?,revision=${nextRevision}
    WHERE window_id=? AND confirmed=? AND confirmed<target AND batch_id=? AND closed=0`);
  const park = db.prepare(`UPDATE spin_runs SET phase='failed',failure_reason=?,revision=${nextRevision}
    WHERE window_id=? AND confirmed=? AND batch_id=? AND closed=0`);
  const closed = db.prepare(`UPDATE spin_runs SET closed=1,revision=${nextRevision},interrupted=?,phase=CASE WHEN phase IN ('saving','failed') THEN phase WHEN entered=1 THEN 'cancelled' ELSE 'not_entered' END WHERE window_id=? AND closed=0`);
  const individual = db.prepare('UPDATE spin_runs SET interrupted=0 WHERE window_id=? AND interrupted<>0');
  const archived = db.prepare('UPDATE spin_runs SET archived=1 WHERE game_id=? AND batch_id=? AND archived=0');
  const published = db.prepare(`UPDATE spin_runs SET phase='completed',closed=1,revision=${nextRevision}
    WHERE game_id=? AND batch_id=? AND (confirmed=target OR ready_entry IS NOT NULL) AND phase NOT IN ('completed','failed')`);
  const bind = db.prepare("UPDATE spin_runs SET batch_id=? WHERE window_id=? AND closed=0 AND phase!='saving'");
  const activeBatches = db.prepare(`SELECT * FROM spin_runs WHERE game_id=? AND batch_id IS NOT NULL AND
    (closed=0 OR archived=0 OR (confirmed=target AND phase NOT IN ('completed','failed')))`);
  const byGame = db.prepare('SELECT game_id,entered,phase,closed FROM spin_runs ORDER BY revision DESC');
  const clearManual = db.prepare('UPDATE game_status SET manual_status=NULL WHERE game_id=?');
  const rejectedLaunch=db.prepare("SELECT 1 FROM queue_slots WHERE window_id=? AND launch_issue LIKE 'TES 拒绝启动游戏，返回代码 %'");
  const noInput = {target:0, confirmed:0, phase:'manual', granted:false};

  function readyVersion(run,protocol) {
    return run.adaptation_id && taskFor.get(run.game_id,protocol?.entrySha256 || run.batch_id)?.id===run.adaptation_id;
  }

  // 只在工作台明确受理刷新后，允许新入场沿用已核过的末局恢复操作。旧回包不能再增加计数。
  const refreshChecks=new Map();
  function prepareRefresh(id,batch,entry) {
    const run=find.get(id);
    if(!run || run.batch_id!==batch || run.closed || run.pending || run.phase!=='failed' ||
       run.failure_reason!=='game_stalled' || !run.recovered_spin_sha256 || !Number.isSafeInteger(entry) || entry<1) return null;
    return ()=>{
      for(const [key,item] of refreshChecks) if(item.until<=Date.now()) refreshChecks.delete(key);
      refreshChecks.set(id,{batch,entry,stamp:run.recovered_spin_sha256,confirmed:run.confirmed,until:Date.now()+180000});
    };
  }
  function recoverSettled(run, input, readRounds, evidence) {
    const proof=input.proof;
    const protocol=evidence.protocol;
    const awaiting=run.phase==='awaiting' && run.pending!==null;
    const parked=run.phase==='failed' && recoveredReasons.has(run.failure_reason);
    if (run.closed || !run.entered || (!awaiting && !parked) ||
        input.batch!==run.batch_id || input.expected!==run.confirmed || (input.attempt ?? null)!==run.pending ||
        !/^tes-[0-9]+$/.test(run.game_id) || !evidence.watching || evidence.unavailable ||
        !proof || !Number.isSafeInteger(proof.entry) || proof.entry<1 || proof.entry!==protocol?.entryRow ||
        !Number.isSafeInteger(proof.row) || proof.row<1 || !validSha(proof.stamp) ||
        (protocol.lastSpinRow && protocol.lastSpinRow!==proof.row) ||
        !validSid(proof.terminalSid) ||
        !Array.isArray(proof.hashes) || !proof.hashes.includes(proof.stamp) ||
        !Array.isArray(proof.settlements)) return false;
    if (run.pending && (!proof.hashes.includes(run.claim_response_sha256) ||
        awaiting && proof.stamp===run.claim_response_sha256)) return false;
    const rounds=readRounds(run.window_id);
    if (proof.paidTail) {
      // 重入只证明已计数的末笔结清，不能用于补次数或取消在途请求。
      const tail=proof.paidTail;
      if (!parked || run.failure_reason!=='game_stalled' || run.pending || rounds!==run.confirmed ||
          tail.source!=='settled_game_info' || !Number.isSafeInteger(tail.request) || !Number.isSafeInteger(tail.gameInfo) ||
          !(proof.row<tail.request && tail.request<proof.entry && proof.entry<tail.gameInfo) ||
          protocol.blocked || protocol.checking || protocol.roundOpen || protocol.lastSpinRow ||
          proof.settlements.length!==1 || proof.settlements[0]?.parent!==proof.terminalSid ||
          proof.settlements[0]?.ledger?.length!==1 || proof.settlements[0].ledger[0]?.[2]!==0) return false;
    }
    if(proof.stamp===run.recovered_spin_sha256) {
      const fresh=refreshChecks.get(run.window_id);
      if(!fresh || fresh.until<=Date.now() || fresh.batch!==run.batch_id || fresh.stamp!==proof.stamp ||
         proof.entry<=fresh.entry || proof.row>=proof.entry || run.pending || run.failure_reason!=='game_stalled' ||
         rounds!==fresh.confirmed || rounds!==run.confirmed || protocol.roundOpen===true || protocol.lastSpinRow ||
         protocol.blocked || protocol.checking || !protocol.verifiedEntry) return false;
    }
    const prior=run.pending ? run.baseline : run.confirmed;
    if (!Number.isSafeInteger(rounds) || rounds<prior || (run.pending && rounds!==prior) ||
        proof.settlements.length!==Math.max(1,rounds-prior)) return false;
    for (const settlement of proof.settlements) {
      const {parent,ledger}=settlement || {};
      if (!validSid(parent) || !Array.isArray(ledger) || ledger[0]?.[0]!==parent || ledger[0]?.[1]<=0 ||
          !ledger.every(row=>Array.isArray(row) && row.length===4 && validSid(row[0]) &&
            row.slice(1).every(n=>Number.isSafeInteger(n) && n>=0))) return false;
    }
    const confirmed=Math.min(run.target,run.confirmed+rounds-prior);
    const lastCash=proof.settlements.at(-1).ledger.at(-1)[0];
    const matched=withUnsettledRejection?.(run.window_id,run.game_id.slice(4),rounds,lastCash,proof.balance,
      ()=>resumeSettled.run(confirmed,proof.stamp,run.window_id).changes===1,true,proof.settlements)===true;
    if(matched) refreshChecks.delete(run.window_id);
    return matched;
  }

  function command(id, input, readRounds, evidence={}) {
    let run = find.get(id);
    if (!run) return noInput;
    let granted = false, walletMatched = false;
    const launchRejected=input.action==='fail_setup' && !run.entered && !run.confirmed && !run.pending && !run.closed && !!rejectedLaunch.get(id);
    // 在同一同步事务中读取本地已验签的回执和更新计数。重试、重复派彩或 HTTP 重复返回都不会重复计数。
    if (run.pending) {
      const rounds = readRounds(id);
      if (Number.isSafeInteger(rounds) && rounds > run.baseline) {
        confirm.run(id,run.pending);
        run = find.get(id);
      }
    }
    if (input.action==='recover_settled') {
      walletMatched=recoverSettled(run,input,readRounds,evidence);
      run=find.get(id);
      return {target:run.target,spinMode:run.spin_mode,confirmed:run.confirmed,phase:run.phase,entered:!!run.entered,granted,
        ...(walletMatched ? {walletMatched:true} : {}),...(run.pending ? {pendingAttempt:run.pending} : {}),
        ...(run.failure_reason ? {reason:run.failure_reason} : {})};
    }
    const dynamic=run.spin_mode==='dynamic';
    const protocol=evidence.protocol, response=protocol?.lastResponseSha256;
    if(input.action==='reward_recheck' && run.phase==='failed' && !run.closed && run.failure_reason==='reward_timeout' &&
       input.batch===run.batch_id && evidence.watching && !evidence.unavailable && run.reward_timeout_revision>0 &&
       protocol?.rewardActivity>run.reward_timeout_revision) {
      resumeReward.run(id);
      run=find.get(id);
    }
    const matching=!!run.batch_id && (!input.batch || input.batch===run.batch_id);
    // 首次中转超时后，原窗可能在刷新后才收到有效初始化。只恢复等待界面就绪，
    // 不替录制器确认进场，不改次数，也不对已有扣注、未结局或已保存窗口重发操作。
    if (input.action==='read' && dynamic && run.phase==='failed' && run.failure_reason==='launch_timeout' &&
        !run.closed && !run.archived && !run.entered && !run.confirmed && !run.pending &&
        validId(input.batch) && input.batch===run.batch_id && evidence.watching && !evidence.unavailable &&
        protocol?.verifiedEntry && protocol.entryRow>0 && validSha(protocol.entrySha256) &&
        !protocol.checking && !protocol.blocked && protocol.roundOpen!==true && !protocol.lastSpinRow &&
        !response && protocol.ruleReadiness?.current && protocol.ruleReadiness.entryRow===protocol.entryRow &&
        protocol.ruleReadiness.action==='collect_samples' && protocol.ruleReadiness.throughSpinRow===null &&
        validSha(protocol.sourceSha256) && protocol.ruleReadiness.sourceSha256===protocol.sourceSha256 &&
        readRounds(id)===0) {
      db.prepare(`UPDATE spin_runs SET phase='loading',failure_reason=NULL,capture_issue=NULL,
        revision=${nextRevision} WHERE window_id=? AND batch_id=? AND closed=0 AND pending IS NULL`).run(id,input.batch);
      run=find.get(id);
    }
    let decision=dynamic && matching ? captureDecision(evidence) : null;
    const safeToStop=!run.pending && protocol?.roundOpen!==true;
    let recoverEntry=false;
    const captureReady=dynamic && run.confirmed>0 && !run.pending && evidence.ready===true && response!==run.claim_response_sha256;
    const modelSampling=dynamic && run.entered && run.confirmed>0 && run.confirmed<run.target &&
      decision?.action==='needs_adapter' && evidence.watching && evidence.missing?.length===0 &&
      protocol?.settledModelGap && batchSampling(id,run.game_id);
    const modelReceipts=modelSampling ? readRounds(id) : null;
    const modelSettled=!run.pending && Number.isSafeInteger(modelReceipts) && modelReceipts>=run.confirmed &&
      response!==run.claim_response_sha256;
    if (input.action==='read' && !run.closed && matching && run.phase==='failed' &&
        !run.pending && evidence.watching && !evidence.unavailable && protocol?.ruleReadiness?.current &&
        (['needs_adapter','review','open_panels','reload_entry'].includes(run.failure_reason) &&
          (decision?.action==='collect_samples' || decision?.action==='ready' || captureReady || modelSettled) ||
          run.failure_reason==='receipt_arrived' && protocol.roundOpen===false && response && response!==run.claim_response_sha256)) {
      resumeReward.run(id);
      run=find.get(id);
    }
    // 补抓只在本次导航、最新回包、规则、菜单及钱包均核实后停止。归档后还要再次核对同一回包。
    if (['read','claim'].includes(input.action) && matching && !run.closed && run.phase==='ready' &&
        captureReady && run.confirmed<run.target && safeToStop && evidence.watching && !evidence.unavailable &&
        !evidence.missing?.length && protocol?.roundOpen===false && !protocol.checking &&
        protocol.ruleReadiness?.current && protocol.ruleReadiness.status==='ready' &&
        validSha(response) && protocol.entryRow>0 && stopWhenReady(id,run.game_id) && readRounds(id)===run.confirmed) {
      dynamicSave.run(protocol.entryRow,response,id,run.batch_id);
      run=find.get(id);
    }
    const active=!run.closed && run.phase!=='saving' && run.phase!=='failed';
    if (active && captureReady && safeToStop && run.confirmed<run.target && !evidence.missing?.length &&
        (!decision || decision.action==='ready'))
      decision={action:'collect_samples',reason:'当前采集条件已满足，继续到本窗 Spin 上限。'};
    if (active && modelSampling) {
      track(run,protocol,decision);
      decision=modelSettled ? {action:'collect_samples',reason:'已登记玩法适配缺口，按本任务原上限继续采集。'}
        : {action:'wait',reason:'已登记玩法适配缺口，正在核对最近一次投注的回包和钱包回执。'};
    }
    const gap=decision?.action;
    const rewardReceipt=active && safeToStop && gap==='reload_entry' && protocol?.ruleReadiness?.current &&
      supportsRewardEntry(run.game_id) && !run.reward_entry_sha256 ? protocol.settledRewardSha256 : null;
    const terminalGap=gap==='needs_adapter' || gap==='review';
    if (active && terminalGap && (run.entered || protocol?.entryRow>0)) {
      track(run,protocol,decision);
    }
    if (active && matching && captureReady && !evidence.missing?.length && readyVersion(run,protocol)) {
      db.prepare("UPDATE adaptation_tasks SET kind='verified',updated=? WHERE id=? AND kind!='verified'").run(Date.now(),run.adaptation_id);
    }
    if (active) {
      switch (input.action) {
        case 'recover_connection':
        case 'reward_recheck': break;
        case 'read':
          if (validId(input.batch) && input.batch !== run.batch_id) bind.run(input.batch,id);
          break;
        case 'not_entered':
          if (!run.entered && run.phase !== 'not_entered') {
            writePhase.run('not_entered',0,id);
            clearManual.run(run.game_id);
          }
          break;
        case 'ready':
          if (!run.entered) {
            writePhase.run('ready',1,id);
            clearManual.run(run.game_id);
          }
          break;
        case 'claim': {
          if (!validId(input.attempt) || !Number.isSafeInteger(input.expected)) throw bad('Spin 操作编号或回合序号无效。');
          if (!run.closed && !run.archived && run.entered && run.confirmed < run.target && run.confirmed === input.expected && !run.pending &&
              !(dynamic && (!matching || decision && decision.action!=='collect_samples' ||
                  protocol?.checking || protocol?.ruleReadiness?.status==='checking'))) {
            const rounds = readRounds(id);
            if (Number.isSafeInteger(rounds) && rounds >= 0)
              granted = claim.run(input.attempt,rounds,response || null,id,input.expected).changes === 1;
          }
          break;
        }
        case 'launch_timeout': {
          const policy=watchdogPolicy.get();
          if(!dynamic || !evidence.watching || evidence.unavailable || !validId(input.batch) || run.batch_id!==input.batch ||
              run.entered || run.confirmed || run.pending || protocol?.entryRow!==0 || !Number.isSafeInteger(input.gateway) ||
              input.gateway<1 || input.gateway!==protocol.launchGatewayRow || !watchdogExhausted(input,{...policy,seconds:policy.entrySeconds})) break;
          failCapture.run('launch_timeout',`厂商中转页未打开原游戏入口，每次等待 ${input.seconds} 秒，已尝试 ${input.retries} 次恢复；未取得原游戏文档或 GameInfo。`,id);
          break;
        }
        case 'reward_timeout': {
          const policy=watchdogPolicy.get();
          if(!evidence.watching || evidence.unavailable || !['tes-18','tes-26','tes-29','tes-35','tes-86'].includes(run.game_id) ||
              (run.game_id==='tes-86' && !!run.pending) || !validId(input.batch) || input.batch!==run.batch_id ||
              !run.entered || !['ready','awaiting'].includes(run.phase) || input.phase!==run.phase ||
              input.expected!==run.confirmed || captureReady ||
              !watchdogExhausted(input,policy) ||
              !Number.isSafeInteger(input.activity) || input.activity<1 || input.activity!==protocol?.rewardActivity ||
              typeof input.step!=='string' || !/^[0-9a-f]{64}$/.test(input.step) || input.step!==protocol?.rewardStepSha256 ||
              input.entry!==(protocol?.entryRow ?? null) || input.row!==(protocol?.lastSpinRow ?? null)) break;
          // 有未核销的钱包票据时一并保留，迟到的正式回执仍走原有核对。
          failReward.run(`已付费奖励局尚未结算。连续 ${input.seconds} 秒没有可核实的新奖励回包，已用尽 ${input.retries} 次同会话恢复；需核对本款奖励交互。`+
            (run.pending?' 本局钱包票据仍待核对。':''),input.activity,id);
          break;
        }
        case 'recover_evidence':
        case 'archive_gap': {
          if (!decision || !validId(input.batch) || input.batch!==run.batch_id ||
              input.expected!==run.confirmed || input.entry!==(protocol?.entryRow ?? null) || input.kind!==decision?.action) break;
          if (!safeToStop) break;
          if(input.action==='recover_evidence' && decision.action==='reload_entry' &&
              (!run.entry_retry || rewardReceipt && input.rewardReceipt===rewardReceipt)) {
            recoverEntry=reloadEntry.run(rewardReceipt ?? null,id,rewardReceipt ?? null).changes===1;
          } else if(input.action==='archive_gap' && (terminalGap || gap==='open_panels' || gap==='reload_entry' && run.entry_retry && !rewardReceipt)) {
            if (run.entered || protocol?.entryRow>0) track(run,protocol,decision);
            failCapture.run(gap,(run.entered ? '' : '尚未确认进入游戏。')+decision.reason,id);
          }
          break;
        }
        case 'limit':
        case 'save': {
          if (!validId(input.batch)) throw bad('采集批次编号无效。');
          if (input.action==='limit' && input.cause==='round_timeout') {
            if (!safeToStop && (terminalGap || gap==='open_panels' || gap==='reload_entry')) break;
            if (run.batch_id===input.batch && !run.pending && run.confirmed>=run.target && input.expected===run.confirmed)
              failCapture.run('capture_limit','达到本窗采集上限。已停止新投注，等待最后一局续步结算或取得回包超时。',id);
            break;
          }
          if (!dynamic) {
            if(input.action==='save') save.run(input.batch,id);
            else if(run.batch_id===input.batch && input.expected===run.confirmed && run.confirmed===run.target &&
                    evidence.watching && evidence.missing?.length && safeToStop)
              failCapture.run('capture_limit','达到本窗固定局数，补录超时，缺少'+evidence.missing.map(p=>p==='rules'?'规则表':'赔付表').join('、')+'正文。',id);
            break;
          }
          if(run.batch_id!==input.batch || run.pending) break;
          const currentResponse=typeof input.responseSha256==='string' && /^[a-f0-9]{64}$/.test(input.responseSha256) && input.responseSha256===response;
          if(run.target>0 && run.confirmed>=run.target && captureReady && currentResponse && !evidence.missing?.length)
            dynamicSave.run(protocol.entryRow,response,id,input.batch);
          else if(input.action==='limit' && run.confirmed>=run.target) {
            const menus=(evidence.missing || []).map(p=>p==='rules'?'规则表':'赔付表');
            const reason=[menus.length?'缺少'+menus.join('、')+'正文':'',!currentResponse?'最后一次 Spin 回包尚未核实':'',
              protocol?.roundOpen ? '最后一局尚未闭合' : '',protocol?.checking ? '最新回包尚未核实' : '',
              !captureReady ? protocol?.ruleReadiness?.gaps?.join('；') || protocol?.ruleReadiness?.reason || '同一导航的规则、原版资源和派彩样本尚未通过预检' : ''].filter(Boolean).join('。');
            if (safeToStop) failCapture.run(terminalGap?gap:'capture_limit','达到本窗采集上限。'+reason.slice(0,900),id);
          }
          break;
        }
        case 'verify_settled': {
          if (input.batch===run.batch_id && !run.pending && input.expected===run.confirmed &&
              /^tes-[0-9]+$/.test(run.game_id) && /^[0-9]{1,24}$/.test(input.sid) && Number.isFinite(input.balance)) {
            walletMatched=withUnsettledRejection?.(id,run.game_id.slice(4),readRounds(id),input.sid,input.balance,()=>true,true)===true;
          }
          break;
        }
        case 'recovery_exhausted': {
          const policy=watchdogPolicy.get();
          if (input.batch!==run.batch_id || !validId(input.batch) || input.expected!==run.confirmed ||
              input.phase!==run.phase || (input.attempt ?? null)!==run.pending ||
              !watchdogExhausted(input,{...policy,seconds:run.entered ? policy.seconds : policy.entrySeconds}) ||
              input.activity!==(protocol?.rewardActivity ?? null) || input.lastRow!==(protocol?.lastSpinRow ?? null) ||
              (captureReady && !input.disputed) || !['awaiting','ready','loading','not_entered'].includes(run.phase)) break;
          park.run(input.disputed===true ? 'settlement_mismatch' : protocol?.roundOpen===true ? 'reward_unsettled' : run.pending ? 'awaiting_reconciliation' : 'game_stalled',id,input.expected,input.batch);
          break;
        }
        case 'fail':
          if (!validId(input.batch) || !Number.isSafeInteger(input.expected) ||
              !['receipt_timeout','game_stalled','rejected_unreconciled'].includes(input.reason)) throw bad('Spin 超时信息无效。');
          // 普通看门狗超时不能代替动态采集的规则判定。
          if (dynamic) break;
          if (input.reason==='game_stalled' && (run.pending || captureReady)) break;
          if (input.reason!=='game_stalled' && (run.phase!=='awaiting' || !run.pending)) break;
          fail.run(input.reason,id,input.expected,input.batch);
          break;
        case 'fail_setup':
          if (input.reason!=='setup_failed') throw bad('窗口启动失败原因无效。');
          if ((!dynamic || launchRejected) && !run.entered && !run.pending) db.prepare(`UPDATE spin_runs SET phase='failed',failure_reason='setup_failed',revision=${nextRevision} WHERE window_id=?`).run(id);
          break;
        case 'release_rejected': {
          const settled=input.lastSettledSid!==undefined;
          const sid=settled ? input.lastSettledSid : input.rejectedSid;
          if (!validId(input.attempt) || !Number.isSafeInteger(input.expected) || input.expected<0 ||
              typeof sid!=='string' || !/^[0-9]{1,24}$/.test(sid) || (settled && (input.rejectedSid!==undefined || !input.expected || sid==='0')) ||
              !Number.isFinite(input.recoveredBalance) || input.recoveredBalance<0) throw bad('重连回合核对信息无效。');
          if (run.phase==='awaiting' && run.pending===input.attempt && run.confirmed===input.expected &&
              /^tes-[0-9]+$/.test(run.game_id)) {
            withUnsettledRejection?.(id,run.game_id.slice(4),run.baseline,sid,input.recoveredBalance,
              ()=>release.run(id,input.attempt).changes===1,settled);
          }
          break;
        }
        case 'release':
          if (!validId(input.attempt)) throw bad('Spin 操作编号无效。');
          release.run(id,input.attempt);
          break;
        default: throw bad('不支持该 Spin 操作。');
      }
    }
    run = find.get(id);
    return {target:run.target,spinMode:run.spin_mode,captureReady,
      ...(dynamic && run.phase==="saving" && run.ready_entry!=null && run.confirmed<run.target && !run.pending ? {supplementReady:true} : {}),confirmed:run.confirmed,phase:run.phase,entered:!!run.entered,granted,
      ...(launchRejected ? {launchRejected:true} : {}),...(walletMatched ? {walletMatched:true} : {}),...(run.pending ? {pendingAttempt:run.pending} : {}),...(decision ? {decision} : {}),...(run.entry_retry ? {entryRetried:true} : {}),...(recoverEntry ? {recoverEntry:true} : {}),
      ...(rewardReceipt && !run.reward_entry_sha256 ? {rewardEntryReceipt:rewardReceipt} : {}),
      ...(run.reward_timeout_revision ? {rewardTimeoutRevision:run.reward_timeout_revision} : {}),
      ...(run.failure_reason ? {reason:run.failure_reason} : {}),...(run.capture_issue ? {failureDetail:run.capture_issue} : {}),
      ...(input.action==='read' && (run.phase==='awaiting' ||
        run.phase==='failed' && recoveredReasons.has(run.failure_reason)) ?
        {walletRounds:readRounds(id)} : {})};
  }

  return {
    start(id,gameId,group=null) { add.run(id,gameId,group,id,gameId,id); return find.get(id)?.target || 0; },
    command,
    batchId(id) {return find.get(id)?.batch_id;},
    prepareRefresh,
    tracksConditions(id) { const r=find.get(id); return !!r && (r.spin_mode==='dynamic' || r.confirmed===r.target ||
      ['tes-18','tes-26','tes-29','tes-35'].includes(r.game_id)) && !r.closed; },
    missed(id,preserveManual=false) {
      const run=find.get(id);
      if (run && !run.entered && !run.closed && !['not_entered','failed'].includes(run.phase)) {
        writePhase.run('not_entered',0,id);
        if (!preserveManual) clearManual.run(run.game_id);
      }
    },
    close(id) { closed.run(0,id); individual.run(id); },
    savedAndClosed(id, archives) {
      const row = find.get(id);
      return !!row?.closed && archives.has(row.batch_id);
    },
    observe(gameId,row,finalEvidence,resumeRemaining) {
      if (!row?.available || !Array.isArray(row.archived_batch_ids)) return;
      for (const run of activeBatches.all(gameId)) {
        if (!row.archived_batch_ids.includes(run.batch_id)) continue;
        archived.run(gameId,run.batch_id);
        if (row.archived_windows?.some(w=>w.window_id===run.window_id && w.batch_id===run.batch_id && w.end_reason==='recorder_interrupted')) {
          // 暂存索引可救回原件，进程中断前的最终验算不可推定通过。
          if (run.phase!=='failed' && (run.phase==='saving' || run.confirmed===run.target)) {
            failCapture.run('archive_mismatch','录制进程未正常收尾，已恢复原件，需重新核对归档。',run.window_id);
            if (run.confirmed<run.target) resumeRemaining(run.window_id);
          }
          closed.run(1,run.window_id);
          continue;
        }
        if(run.spin_mode==='dynamic' && run.phase!=='failed' && (run.phase==='saving' || run.closed && run.confirmed===run.target) && !run.pending) {
          const e=finalEvidence(run.window_id,run.batch_id);
          if(e.ready && !e.missing.length && run.confirmed>0 && e.protocol.lastResponseSha256!==run.claim_response_sha256 &&
              (run.ready_entry===null || run.ready_entry===e.protocol.entryRow && run.ready_response_sha256===e.protocol.lastResponseSha256)) {
            db.prepare('UPDATE spin_runs SET ready_entry=?,ready_response_sha256=? WHERE window_id=?').run(e.protocol.entryRow,e.protocol.lastResponseSha256,run.window_id);
            published.run(gameId,run.batch_id);
            clearManual.run(gameId);
          }else {
            const remaining=run.confirmed<run.target;
            const action=captureDecision(e)?.action,terminal=['needs_adapter','review'].includes(action);
            failCapture.run(terminal?action:remaining?'archive_mismatch':'capture_limit','归档内缺少与本次导航相符的完整采集条件。'+(e.protocol?.ruleReadiness?.reason || ''),run.window_id);
            if (remaining && !terminal) resumeRemaining(run.window_id);
          }
        } else if (run.spin_mode!=='dynamic' && (run.phase === 'saving' || run.closed && run.confirmed===run.target && run.phase!=='failed')) {
          published.run(gameId,run.batch_id);
          clearManual.run(gameId);
        } else if (Array.isArray(row.open_windows) && !row.open_windows.some(w=>w.id===run.window_id)) {
          closed.run(1,run.window_id);
        }
      }
    },
    statuses() {
      const latest = new Map(), running = new Set();
      for (const row of byGame.all()) {
        if (!row.closed && row.entered && row.phase!=='failed') running.add(row.game_id);
        if (latest.has(row.game_id)) continue;
        const state = {cancelled:'unmet',failed:'failed',not_entered:'not_entered',completed:'completed',loading:'unseen'}[row.phase] || 'recording';
        latest.set(row.game_id,state);
      }
      for (const gameId of running) latest.set(gameId,'recording');
      return latest;
    }
  };
}
