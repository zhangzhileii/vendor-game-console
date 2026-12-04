const stages = ['archive','client','protocol','rules','typescript','service','delivery','local_playable','full_verification','source_wallet','all_features','rule_boards','rule_observed','local_fixture','history'];
const states = new Set(['pending','running','passed','failed','skipped']);

export function conversionChecks(source, finished=false) {
  const checks = {};
  for (const stage of stages) {
    const status = source?.[stage];
    if (states.has(status)) checks[stage] = finished && status==='running' ? 'pending' : status;
  }
  return checks;
}

export function storedChecks(row) {
  return conversionChecks(JSON.parse(row.checks_json || '{}'),!['queued','running'].includes(row.status));
}

const requiredForPublication = [
  ['local_playable','本地原版试玩'], ['all_features','全部玩法'],
  ['source_wallet','原站钱包'], ['history','History'],
  ['full_verification','完整验收'], ['delivery','成品交付'],
];

export function publicationEligibility({status, deliveryMode, checks = {}, historical, hasDigest}) {
  const blockers = [];
  if (status !== 'success') blockers.push('等待正式转换生成成品');
  if (historical) blockers.push('该任务对应历史产物，请选择当前成品');
  if (deliveryMode === 'base_lines') blockers.push('仅普通局，待补齐特殊玩法');
  else if (deliveryMode === 'manual') blockers.push('包含人工跳过的验证，仅供诊断');
  else if (deliveryMode !== 'verified') blockers.push('成品交付范围待核对');
  if (!hasDigest) blockers.push('缺少转换任务绑定的交付清单摘要');
  for (const [key, name] of requiredForPublication) {
    if (checks[key] === 'passed') continue;
    const state = checks[key] === 'failed' ? '未通过' : checks[key] === 'skipped' ? '已跳过' : '待核对';
    blockers.push(name + ' · ' + state);
  }
  return {allowed: !blockers.length, blockers};
}
