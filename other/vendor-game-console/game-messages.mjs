import {randomBytes} from 'node:crypto';

const problem=(statusCode,message)=>Object.assign(new Error(message),{statusCode});
export const spinIssueLabels = {settlement_mismatch:'待对账：钱包已扣注，本局结果与重入盘面尚未核对。',reward_unsettled:'奖励局仍待核对：已保留母局及回包。',awaiting_reconciliation:'待对账：未收到可对应本窗的付费局回执。',receipt_arrived:'迟到回执已核对，已计入原窗。',setup_failed:'开窗失败，未能确认游戏已进入。',game_stalled:'游戏长时间没有继续推进。',receipt_timeout:'等待 Spin 结算超时，未确认新的付费局。',

    rejected_unreconciled:'厂商拒绝了本次 Spin（1034），重连后仍未能对上局号和钱包记录，已停止追加投注。'};

const repairGuidance={
  launch:'核对原票签发结果、窗口导航和 GameInfo。核实当前商户及回调状态后，沿原窗验证入场。',
  spin:'从本窗原始请求和回包定位最后一次有效推进，用同局标识核对钱包回执及奖励是否结清。保留待对账请求。',
  adapter:'读取该款该版本规则、赔付表与证据哈希对应的回包。定位第一个无法解析或验算的字段，用独立留出局及失败反例复测。',
  capture:'检查本窗录制日志和原件写盘结果，核对涉及资源的请求、响应和归档版本。',
  conversion:'打开本消息对应的正式转换报告，按第一处差异检查本款原包及转换器，修正后重跑同款正式转换。'
};
function displayText(text) {
  return String(text || '').replace(/(https?:\/\/[^\s?#]+)[?#][^\s]*/gi,'$1')
    .replace(/((?:token|signature|secret|password|authorization)\s*[=:]\s*)[^\s,&;]+/gi,'$1[已隐藏]').slice(0,2000);
}
export function createGameMessages(db,ids,now) {
  const input=db.prepare('INSERT INTO game_message_input VALUES(?,?,?,?,?,?,?,?,?,?)');
  const byWindow=db.prepare(`SELECT q.game_id,s.batch_id FROM queue_slots a JOIN queue_items q USING(batch_id)
    LEFT JOIN spin_runs s USING(window_id) WHERE a.window_id=?`);
  const find=db.prepare('SELECT * FROM game_messages WHERE id=? AND game_id=?');
  const conversionFamilies=db.prepare('SELECT scope FROM capture_verifications WHERE job_id=? AND game_id=?');
  const sources=db.prepare(`SELECT p.window_id AS windowId,p.recording AS recordingId,p.job_id AS conversionJobId,p.first_sha AS firstSha,p.last_sha AS lastSha,
    a.batch_id AS ticketId,coalesce(q.family,q.batch_id) AS familyId,s.confirmed,s.target,s.phase,s.archived,s.pending IS NOT NULL AS pendingWallet,
    j.status AS conversionStatus,j.failure_kind AS failureKind,j.failure_report AS hasReport
    FROM game_message_sources p LEFT JOIN queue_slots a ON a.window_id=p.window_id LEFT JOIN queue_items q ON q.batch_id=a.batch_id
    LEFT JOIN spin_runs s ON s.window_id=p.window_id LEFT JOIN conversion_jobs j ON j.id=p.job_id WHERE p.message_id=? ORDER BY p.rowid`);
  function game(gameId) {
    if(!ids.has(gameId)) throw problem(404,'需指定 FP 目录中的游戏 ID。');
    return gameId;
  }
  function view(m) {
    const evidence=sources.all(m.id).map(({hasReport,...s})=>({...s,conversionFamilyIds:s.conversionJobId ? conversionFamilies.all(s.conversionJobId,m.game_id).map(r=>r.scope) : [],reportUrl:hasReport ? '/api/conversion/jobs/'+s.conversionJobId+'/report':null}));
    return {id:m.id,gameId:m.game_id,status:m.status,stage:m.stage,code:m.code,detail:displayText(m.detail===m.code ? spinIssueLabels[m.code]||m.detail : m.detail),version:m.version,
      repairNote:displayText(m.repair_note),firstSeen:m.first_seen,lastSeen:m.last_seen,occurrences:m.occurrences,worker:m.worker,leaseUntil:m.lease_until,
      resolvedAt:m.resolved_at,resolution:displayText(m.resolution),sources:evidence,repairHint:repairGuidance[m.stage]};
  }
  const record=(gameId,stage,code,detail,windowId,recording)=>input.run(gameId,stage,code,displayText(detail),null,now(),windowId,recording,null,null);
  const remember=db.prepare('INSERT OR IGNORE INTO game_recorder_symptoms(game_id,detail) VALUES(?,?)');
  const previous=db.prepare('SELECT detail FROM game_recorder_symptoms WHERE game_id=?');
  const forget=db.prepare('DELETE FROM game_recorder_symptoms WHERE game_id=? AND detail=?');
  return {
    recordWindowIssue(id,code,detail,recording,stage='spin',signedGame) {
      const row=byWindow.get(id) || (ids.has(signedGame) ? {game_id:signedGame,batch_id:null} : null);
      if(!row||signedGame&&signedGame!==row.game_id)throw problem(404,'未找到本窗游戏。');
      if(recording && (!/^[a-f0-9]{32}$/.test(recording) || (row.batch_id && row.batch_id!==recording)))throw problem(409,'录制批次已经改变。');
      if(typeof code!=='string'||!/^[a-z][a-z0-9_]{1,63}$/.test(code)||typeof detail!=='string'||!detail.trim()||detail.length>1000)
        throw problem(400,'问题代码或具体症状无效。');
      const batch=recording||row.batch_id||'', description=displayText(detail.trim());
      const prior=db.prepare(`SELECT 1 FROM game_message_sources s JOIN game_messages m ON m.id=s.message_id
        WHERE s.window_id=? AND s.recording=? AND m.game_id=? AND m.stage=? AND m.code=? AND m.detail=? AND m.status!='resolved'`);
      if(!prior.get(id,batch,row.game_id,stage,code,description))record(row.game_id,stage,code,description,id,batch);
      return {ok:true};
    },
    recorderErrors(gameId,errors) {
      if(!Array.isArray(errors)) return;
      const seen=new Set(errors.filter(e=>typeof e==='string' && e.trim()).map(displayText));
      for(const e of previous.all(gameId)) if(!seen.has(e.detail))forget.run(gameId,e.detail);
      for(const e of seen) if(remember.run(gameId,e).changes)record(gameId,'capture','recorder_error',e,null,null);
    },
    read({gameId,status='outstanding',after=0,limit=50}) {
      game(gameId);
      if(!['outstanding','open','claimed','resolved','all'].includes(status)||!Number.isSafeInteger(after)||after<0||
          !Number.isSafeInteger(limit)||limit<1||limit>100)throw problem(400,'消息查询条件无效。');
      const fetched=db.prepare(`SELECT * FROM game_messages WHERE game_id=? AND id>? AND
        (?='all' OR status=? OR (?='outstanding' AND status!='resolved')) ORDER BY id LIMIT ?`).all(gameId,after,status,status,status,limit+1);
      const more=fetched.length>limit;
      const messages=fetched.slice(0,limit).map(view);
      return {gameId,messages,nextAfter:more ? messages.at(-1).id:null};
    },
    change(args) {
      const {action,gameId}=args;
      game(gameId);
      const ts=now();
      if(action==='claim') {
        if(typeof args.worker!=='string'||!args.worker.trim()||args.worker.length>100)throw problem(400,'领取者标识无效。');
        if(args.id!=null&&(!Number.isSafeInteger(args.id)||args.id<1))throw problem(400,'消息编号无效。');
        const leaseToken=randomBytes(16).toString('hex');
        const row=db.prepare(`UPDATE game_messages SET status='claimed',worker=?,lease_until=?,lease_token=?,claimed_occurrences=occurrences
          WHERE id=(SELECT id FROM game_messages WHERE game_id=? AND (? IS NULL OR id=?) AND
          (status='open' OR (status='claimed' AND lease_until<=?)) ORDER BY id LIMIT 1) RETURNING *`)
          .get(args.worker.trim(),ts+600000,leaseToken,gameId,args.id??null,args.id??null,ts);
        return row ? {message:view(row),leaseToken} : {message:null};
      }
      if(!['resolve','release','renew'].includes(action))throw problem(400,'未知消息操作。');
      if(!Number.isSafeInteger(args.id)||typeof args.leaseToken!=='string')throw problem(400,'需要有效的消息编号和领取凭据。');
      const row=find.get(args.id,gameId);
      if(!row||row.status!=='claimed'||row.lease_token!==args.leaseToken||row.lease_until<=ts)throw problem(409,'领取已过期或归属不匹配。');
      if(action==='renew') {
        db.prepare('UPDATE game_messages SET lease_until=? WHERE id=?').run(ts+600000,row.id);
      } else if(action==='resolve') {
        if(typeof args.evidence!=='string'||args.evidence.trim().length<8||args.evidence.length>2000)throw problem(400,'解决消息须填写复验窗口、回合或报告及验证结果。');
        if(row.claimed_occurrences!==row.occurrences)throw problem(409,'领取期间收到新的同类问题，请释放并重新领取核对最新证据。');
        db.prepare("UPDATE game_messages SET status='resolved',lease_until=NULL,lease_token=NULL,resolution=?,resolved_at=? WHERE id=?")
          .run(displayText(args.evidence.trim()),ts,row.id);
      } else {
        if(args.evidence!=null && (typeof args.evidence!=='string'||args.evidence.length>2000))throw problem(400,'进展记录最多 2000 字。');
        const note=displayText(args.evidence?.trim()||row.repair_note);
        db.prepare("UPDATE game_messages SET status='open',worker=NULL,lease_until=NULL,lease_token=NULL,repair_note=? WHERE id=?").run(note,row.id);
      }
      return {message:view(find.get(row.id,gameId))};
    }
  };
}
