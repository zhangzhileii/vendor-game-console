const panels = ['rules', 'paytable'];
const validId = value => typeof value === 'string' && /^[a-f0-9]{32}$/.test(value);
export const supportsRewardEntry = gameId => gameId==='tes-110' || gameId==='tes-118';

export function panelFacts(row) {
  const archived = new Map(), active = new Map(), evidence = [], previous=[], endings=new Map();
  for (const w of row?.available ? row.archived_windows || [] : []) {
    if (validId(w.window_id) && validId(w.batch_id)) {
      archived.set(w.batch_id,w.window_id);
      if (w.end_reason) endings.set(w.batch_id,w.end_reason);
    }
  }
  for (const w of row?.windows || []) {
    if (validId(w.id) && validId(w.fp_window_id) && ['starting','recording','stopping'].includes(w.state)) {
      active.set(w.id,w.fp_window_id);
      for(const kind of panels) {
        if(w.previous_panel_kinds?.includes(kind)) previous.push({kind,batch_id:w.id,window_id:w.fp_window_id});
      }
    }
  }
  for (const event of row?.panel_evidence || []) {
    if (!event || event.game_id !== row.game_id || !panels.includes(event.kind) ||
        typeof event.observed_at!=='string' || !Number.isFinite(Date.parse(event.observed_at)) ||
        !validId(event.window_id) || !validId(event.batch_id) || !/^[a-f0-9]{64}$/.test(event.content_sha256)) continue;
    if (archived.get(event.batch_id) === event.window_id) evidence.push({...event, archived:true});
    else if (active.get(event.batch_id) === event.window_id) evidence.push({...event, archived:false});
  }
  const protocols=[];
  for (const event of row?.protocol_evidence || []) {
    if (!event || event.game_id!==row.game_id || !validId(event.batch_id) || !validId(event.window_id) ||
      !/^[a-f0-9]{64}$/.test(event.source_sha256) || !Number.isFinite(Date.parse(event.observed_at))) continue;
    if(archived.get(event.batch_id)===event.window_id) protocols.push({...event,archived:true});
    else if(active.get(event.batch_id)===event.window_id) protocols.push({...event,archived:false});
  }
  return {active, archived, evidence, protocols,previous,endings};
}

const protocolChecks=['startup','gameInfo','paidRounds','winning','losing','wallet'];
const countValue=value=>Number.isSafeInteger(value) && value>=0 ? value : null;
const sha=value=>typeof value==='string' && /^[a-f0-9]{64}$/.test(value) ? value : null;
const actions=new Set(['wait','collect_samples','open_panels','reload_entry','needs_adapter','review','ready']);
function readiness(record) {
  const r=record?.rule_readiness;
  if(!r || !['checking','needs_capture','needs_adapter','ready','failed'].includes(r.status))return null;
  const entryRow=countValue(r.entry_row),throughSpinRow=countValue(r.through_spin_row);
  let action=actions.has(r.action) ? r.action : null;
  let required=panels.filter(k=>Array.isArray(r.panels) && r.panels.includes(k));
  if (!action) {
    action=({needs_adapter:'needs_adapter',failed:'review',checking:'wait'})[r.status] || null;
    if (!action && r.status==='needs_capture' && record.checks?.gameInfo===false) action='reload_entry';
    if (!action && r.status==='needs_capture' && record.checks?.gameInfo && Array.isArray(r.rule_sources)) {
      required=panels.filter(k=>!r.rule_sources.some(s=>s?.[k]));
      action=required.length?'open_panels':'collect_samples';
    }
  }
  return {status:r.status,current:r.current===true && entryRow!==null && entryRow===record.entry_row && !record.checking,
    action, panels:required,
    reason:typeof r.reason==='string' ? r.reason.slice(0,400) : '',gaps:Array.isArray(r.gaps)?r.gaps.filter(x=>typeof x==='string').slice(0,20):[],
    family:typeof r.family==='string'?r.family:null,entryRow,throughSpinRow,sourceSha256:sha(r.source_sha256),
    ruleSources:Array.isArray(r.rule_sources)?r.rule_sources.filter(s=>typeof s?.path==='string' && sha(s.sha256)):[],
    checkedSteps:countValue(r.checked_steps),checkedRounds:countValue(r.checked_rounds)};
}
function payoutCounts(record) {
  const ready=record?.checking ? null : record;
  return {winningRounds:countValue(ready?.winning_rounds),losingRounds:countValue(ready?.losing_rounds),
    holdoutPaidSteps:countValue(ready?.holdout_paid_steps),holdoutZeroSteps:countValue(ready?.holdout_zero_steps)};
}
function protocolStatus(facts,eligible) {
  let best, highest=-1;
  for(const p of facts?.protocols || []) {
    if(!eligible(p))continue;
    const score=2*protocolChecks.filter(k=>p.checks?.[k]===true).length+Number(p.archived);
    if(score>highest || score===highest && p.observed_at>best.observed_at){best=p;highest=score;}
  }
  const checks=Object.fromEntries(protocolChecks.map(k=>[k,best?.checks?.[k]===true]));
  const observed=Object.values(checks).every(Boolean) && best?.blocked!==true && best?.checking!==true;
  return {...payoutCounts(best),materialKinds:best?.material_kinds,savedSample:best?.saved_sample || null,ruleReadiness:readiness(best),entryRow:countValue(best?.entry_row),observed,archived:observed && !!best?.archived,blocked:best?.blocked===true,checking:best?.checking===true,checks,paidRounds:Number(best?.paid_rounds)||0,
    observedSteps:Number(best?.observed_steps)||0,issue:typeof best?.issue==='string' ? best.issue.slice(0,300) : ''};
}

export function activeProtocol(facts,windowId,batchId,archived=false) {
  const current=facts?.protocols.filter(p=>p.archived===archived && p.window_id===windowId && p.batch_id===batchId)
    .sort((a,b)=>Date.parse(b.observed_at)-Date.parse(a.observed_at))[0];
  if(!current)return null;
  const usable=current.round_open===true && !current.checking && !current.blocked;
  const digest=value=>usable && typeof value==='string' && /^[a-f0-9]{64}$/.test(value) ? value : null;
  const settled=sha(current.settled_reward_sha256);
  const closedReward=supportsRewardEntry(current.game_id) && !archived && !current.checking && !current.blocked &&
    current.checks?.startup===true && current.checks.gameInfo===false && current.round_open===false &&
    settled && settled===current.last_response_sha256;
  const rule=readiness(current);
  const settledModelGap=!archived && !current.targeted_menu &&
    ['unmatched_grouped_ways','verified_payout_missing_generator'].includes(current.rule_readiness?.failure_code) &&
    rule?.current && rule.status==='needs_adapter' && rule.action==='needs_adapter' && !current.blocked &&
    current.round_open===false && protocolChecks.every(k=>current.checks?.[k]===true) &&
    sha(current.entry_sha256) && sha(current.last_response_sha256) && rule.sourceSha256===current.source_sha256 &&
    rule.throughSpinRow!==null && rule.throughSpinRow===current.last_spin_row &&
    rule.checkedRounds>=8 && rule.checkedRounds===current.paid_rounds &&
    rule.checkedSteps>=rule.checkedRounds && rule.checkedSteps===current.observed_steps;
  return {...payoutCounts(current),entrySha256:sha(current.entry_sha256),entryRow:countValue(current.entry_row),checking:current.checking===true,roundOpen:typeof current.round_open==='boolean' ? current.round_open : null,blocked:current.blocked===true,
    ...(closedReward ? {settledRewardSha256:settled} : {}),
    ...(current.checks?.startup===true && current.checks?.gameInfo===true ? {verifiedEntry:true} : {}),
    ...(settledModelGap ? {settledModelGap:true} : {}),
    openStepSha256:digest(current.open_step_sha256),openResponseSha256:digest(current.open_response_sha256),
    observedAt:current.observed_at,sourceSha256:current.source_sha256,lastSpinRow:countValue(current.last_spin_row),
    rewardActivity:countValue(current.reward_activity),rewardStepSha256:sha(current.reward_step_sha256),
    launchGatewayRow:countValue(current.launch_gateway_row),
    lastResponseSha256:sha(current.last_response_sha256),ruleReadiness:rule};
}

export function readyNavigation(protocol) {
  const r=protocol?.ruleReadiness;
  return !!(r?.current && r.status==='ready' && !protocol.checking && !protocol.blocked && protocol.roundOpen===false &&
    protocol.lastResponseSha256 && r.throughSpinRow!==null && r.throughSpinRow===protocol.lastSpinRow &&
    r.checkedSteps>0 && r.checkedRounds>0 && r.sourceSha256);
}

export function captureDecision(evidence) {
  if (evidence.unavailable) return {action:'wait',reason:'等待录制器恢复并核对本窗原件。'};
  const p=evidence.protocol, r=p?.ruleReadiness;
  if (p?.checking || r && !r.current) return {action:'wait',reason:'正在核对本次导航的最新回包。'};
  if (!r) return evidence.watching && !p ? {action:'reload_entry',reason:'尚未记录本窗的原版数字入口和 GameInfo。'} : null;
  if (r.status==='needs_adapter' || r.status==='failed') return {action:r.status==='needs_adapter'?'needs_adapter':'review',reason:r.reason};
  if (r.action==='ready' && evidence.missing?.length)
    return {action:'open_panels',reason:'尚缺打开原版面板后取得的正文。',panels:evidence.missing};
  return r.action ? {action:r.action,reason:r.reason,panels:r.panels} : null;
}

export function panelConditions(facts, windows) {
  const eligible=e=>windows.has(e.window_id) && (!windows.get(e.window_id) || windows.get(e.window_id)===e.batch_id);
  const evidence = (facts?.evidence || []).filter(eligible);
  const observed = panels.filter(p=>evidence.some(e=>e.kind===p));
  const previous=panels.filter(kind=>facts?.previous?.some(e=>e.kind===kind && eligible(e)));
  return {protocol:protocolStatus(facts,eligible),required:panels, observed,
    ...(previous.length ? {previous} : {}),
    reused:panels.filter(p=>evidence.some(e=>e.kind===p && validId(e.source_batch)) && !evidence.some(e=>e.kind===p && !e.source_batch)),
    historical:panels.filter(p=>facts?.evidence.some(e=>e.kind===p && e.archived)),
    archived:panels.filter(p=>evidence.some(e=>e.kind===p && e.archived)),
    missing:panels.filter(p=>!observed.includes(p))};
}

// 手动开窗也能实时显示采集进度。多窗同时打开时，显示最近取得菜单证据的一窗。
export function liveManualConditions(facts) {
  if (!facts?.active?.size) return null;
  let chosen;
  for (const event of facts.evidence) {
    if (event.archived || facts.active.get(event.batch_id)!==event.window_id) continue;
    if (!chosen || event.observed_at>=chosen.observed_at) chosen=event;
  }
  const [batch,win]=chosen ? [chosen.batch_id,chosen.window_id] : [...facts.active][0];
  return panelConditions(facts,new Map([[win,batch]]));
}

// 手动录制的两项必须出自同一窗、同一批，结束后从已落盘的归档读取。
export function manualConditions(facts) {
  const live=liveManualConditions(facts);
  if (live) return live;
  const batches=new Map();
  for (const [batch,windowId] of facts?.archived || [])
    batches.set(batch,{batch,windowId,menus:new Set(),checks:0,seen:0});
  for (const event of facts?.evidence || []) {
    const item=batches.get(event.batch_id);
    if (event.archived && item) {
      item.menus.add(event.kind);
      item.seen=Math.max(item.seen,Date.parse(event.observed_at));
    }
  }
  for (const protocol of facts?.protocols || []) {
    const item=batches.get(protocol.batch_id);
    if (protocol.archived && item) {
      item.checks=Math.max(item.checks,protocolChecks.filter(key=>protocol.checks?.[key]===true).length);
      item.seen=Math.max(item.seen,Date.parse(protocol.observed_at));
    }
  }
  // 先按菜单完整度选一批，同等时看协议覆盖和观测时间。展示的所有当前条件都从该批取。
  const [best]=[...batches.values()].sort((a,b)=>b.menus.size-a.menus.size || b.checks-a.checks || b.seen-a.seen);
  return panelConditions(facts,best ? new Map([[best.windowId,best.batch]]) : new Map());
}

export function panelsArchived(conditions) {
  return conditions.archived.length === panels.length;
}
