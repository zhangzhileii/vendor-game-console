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
