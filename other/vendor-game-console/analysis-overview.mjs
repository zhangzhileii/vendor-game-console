const concluded = new Set(['needs_adapter', 'check_capture', 'recalculated']);

const archiveActions = {
  needs_adapter: ['转换器待适配','查看首次差异，修复后复验本款'],
  check_capture: ['核对材料','检查同版材料，确认缺件后准备定向补抓'],
  review_sources: ['继续核对原票','先检查同款剩余原票'],
  partial: ['部分原票已复算','查看各原票和剩余验收项'],
  recalculated: ['规则已复算','核对正式转换条件和独立验收证据'],
  queued: ['等待归档复验','等待后台核对已有原票'],
  running: ['归档复验中','等待本次复验结果'],
  changed: ['输入已变化','等待最新归档修订重新核对'],
  error: ['复验异常','查看当前归档复验的异常原因'],
  unscoped: ['原票待核对','先确认游戏身份和原票归属'],
};

function nextStep(row, job, product, ready, brand) {
  if (job?.status === 'awaiting_decision') return ['等待人工处理','查看未通过项并重新核对'];
  if (job?.status === 'running') return ['转换中','查看当前转换阶段'];
  if (job?.status === 'queued') return job.automatic
    ? ['等待自动转换','查看队列等待原因'] : ['等待手动启动','核对任务修订后从转换队列启动'];
  if (product?.canPublish && job?.id === product.id) return ['本地验收证据齐备','在验收与发布中核对目标环境'];
  if (row && archiveActions[row.state] && row.state !== 'queued') return archiveActions[row.state];
  if (job?.status === 'success') {
    if (job.deliveryMode === 'base_lines') return ['仅普通局','查明特殊玩法及验收缺口'];
    if (job.deliveryMode === 'manual') return ['诊断产物','复核人工跳过及其他待验项'];
    return ['已生成成品','查看当前成品的分项验收及发布资格'];
  }
  if (job?.status === 'failed') return ['上次转换未通过','查看失败报告和最新归档'];
  if (ready?.canQueue) return ['可以加入转换队列','核对拟使用的归档后提交转换'];
  if (row && archiveActions[row.state]) return archiveActions[row.state];
  if (brand !== 'PG') return ['待核对采集证据','当前自动复验覆盖 PG，可从抓取工作台查看'];
  return ['归档待确认','在抓取工作台检查已保存的材料'];
}

function jobSummary(job) {
  if (!job) return null;
  const {id,status,deliveryMode,revision,deliverySha256,checks,automatic,historical,canPublish,publicationBlockers,reportUrl,manifestUrl,stage} = job;
  return {id,status,deliveryMode,revision,deliverySha256,checks,automatic,historical,canPublish,publicationBlockers,reportUrl,manifestUrl,stage};
}

export function buildGameOverview({archive = {}, conversion = {}, catalog = [], capture = {}, gameId} = {}) {
  const archiveRows = new Map((archive.rows || []).map(row => [row.game, row]));
  const readyGames = new Map((conversion.games || []).map(game => [game.gameId, game]));
  const directory = new Map(catalog.map(game => [game.id, game]));
  const jobs = new Map();
  const products = new Map();
  for (const job of conversion.jobs || []) {
    if (!jobs.has(job.gameId) || jobs.get(job.gameId).id < job.id) jobs.set(job.gameId, job);
    if (job.status === 'success' && !job.historical && (!products.has(job.gameId) || products.get(job.gameId).id < job.id))
      products.set(job.gameId, job);
  }

  function game(id) {
    const item = directory.get(id);
    const source = archiveRows.get(id);
    const job = jobs.get(id), product = products.get(id), ready = readyGames.get(id);
    const brand = item?.brand || job?.brand || (source ? 'PG' : '');
    const results = source?.results || [];
    const [status, nextAction] = nextStep(source, job, product, ready, brand);
    const entry = !conversion.sourceIds ? '等待转换入口核对'
      : ready?.canQueue ? '可以入队'
      : ready ? '已列入，当前修订已有任务或已处理'
      : conversion.sourceIds.has(id) ? '当前原票的回合目标、规则或赔付表归档条件未满足'
      : '还没有可关联有效入场或回合的转换归档';
    return {
      gameId:id, externalId:item?.externalId || id.replace(/^tes-/, ''),
      nameZh:source?.name || item?.name || job?.nameZh || '', nameEn:item?.nameEn || job?.nameEn || '',
      brand, archiveState:source?.state || null, archiveRevision:source?.archive || null,
      archiveTickets:source?.scopes ?? results.length,
      completedTickets:results.filter(result => concluded.has(result.state)).length,
      listedInConversion:!!ready, canQueue:ready?.canQueue === true, conversionEntry:entry,
      status, nextAction, latest:jobSummary(job), product:jobSummary(product),
    };
  }

  const ids = new Set([...directory.keys(), ...archiveRows.keys(), ...readyGames.keys(), ...jobs.keys()]);
  if (gameId) {
    if (!ids.has(gameId)) return null;
    const row = archiveRows.get(gameId);
    return {...game(gameId), archive:row ? {results:row.results, history:row.history, message:row.message} : null};
  }
  const games = [...ids].map(game);
  const priority = ['等待人工处理','转换中','转换器待适配','核对材料','继续核对原票','部分原票已复算',
    '上次转换未通过','等待手动启动','可以加入转换队列','已生成成品','规则已复算','等待归档复验'];
  games.sort((a,b) => {
    const left = priority.indexOf(a.status), right = priority.indexOf(b.status);
    return (left < 0 ? priority.length : left) - (right < 0 ? priority.length : right)
      || a.brand.localeCompare(b.brand) || a.externalId.localeCompare(b.externalId,'en',{numeric:true});
  });
  const tickets = {};
  for (const row of archiveRows.values()) {
    for (const result of row.results || []) tickets[result.state]=(tickets[result.state] || 0)+1;
  }
  return {
    updated:archive.updated || null, archiveStatus:archive.status || 'waiting', tickets, capture,
    groups:archive.groups || [], games,
    summary:{
      total:games.length,
      archiveGames:archiveRows.size,
      unlisted:conversion.sourceIds ? games.filter(g=>g.archiveState && !g.listedInConversion).length : null,
      products:products.size,
      fullVerified:games.filter(g=>g.product?.canPublish).length,
    },
  };
}
