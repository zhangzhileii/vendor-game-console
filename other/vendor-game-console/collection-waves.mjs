import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {join} from 'node:path';

// 只有值守名单内的原票和沿窗位派生的续票可参与自动补位。
function readRoster(stateDir) {
  if (!stateDir) return null;
  let config;
  try { config=JSON.parse(readFileSync(join(stateDir,'自动开窗批次.json'),'utf8')); }
  catch (error) { if (error.code==='ENOENT') return null; throw error; }
  function load(file) {
    if (typeof file!=='string' || !/^[\p{L}\d_-]+\/[\p{L}\d_-]+\.json$/u.test(file))
      throw Error('自动开窗批次的名单路径无效。');
    const manifest=JSON.parse(readFileSync(join(stateDir,file),'utf8'));
    const roots=manifest.items.map(row=>[row.originalWindowTask,row.game_id]);
    if (!roots.length || roots.some(([id,game])=>!/^[a-f0-9]{32}$/.test(id) || typeof game!=='string') ||
        new Set(roots.map(r=>r[0])).size!==roots.length) throw Error('自动开窗批次的原票清单无效。');
    return roots;
  }
  const primary=load(config['名单']);
  const reserve=config['候补名单'] ? load(config['候补名单']) : [];
  const seen=new Set(primary.map(r=>r[0]));
  if(reserve.some(r=>seen.has(r[0]))) throw Error('候补与原票重复。');
  const priority=config['优先续抓原任务'] ?? [];
  const allowed=new Set([...primary,...reserve].map(([id])=>id));
  if(!Array.isArray(priority) || new Set(priority).size!==priority.length || priority.some(id=>!allowed.has(id)))
    throw Error('优先续抓须对应原批或已授权候补的原票。');
  return {primary,reserve,priority};
}

export function createCollectionWaves(db,stateDir) {
  const batch=readRoster(stateDir);
  const roots=batch && [...batch.primary,...batch.reserve];
  const roster=!batch ? 'queue' : createHash('sha256').update(JSON.stringify([...batch.primary].sort())).digest('hex');
  const failed="(length(s.launch_issue)>0 OR (r.phase='failed' AND coalesce(r.failure_reason,'') NOT IN ('capture_limit','receipt_arrived')) OR r.interrupted>0)";
  const tree=db.prepare(`WITH RECURSIVE lineage(root,task,game) AS (
    SELECT q.batch_id,q.batch_id,q.game_id FROM json_each(?) e JOIN queue_items q
      ON q.batch_id=json_extract(e.value,'$[0]') AND q.game_id=json_extract(e.value,'$[1]') WHERE q.phase<>'removed'
    UNION SELECT l.root,q.batch_id,l.game FROM lineage l JOIN queue_items q ON q.family=l.task AND q.game_id=l.game WHERE q.phase<>'removed'
    UNION SELECT l.root,q.batch_id,l.game FROM lineage l JOIN queue_slots orig ON orig.batch_id=l.task
      JOIN queue_slots s ON s.source_id=orig.window_id OR s.returned_to=orig.window_id
      JOIN queue_items q ON q.batch_id=s.batch_id AND q.game_id=l.game WHERE q.phase<>'removed'
  ) SELECT l.*,s.window_id,${failed} AS failed
    FROM lineage l LEFT JOIN queue_slots s ON s.batch_id=l.task LEFT JOIN spin_runs r USING(window_id)`);
  const queued=db.prepare("SELECT batch_id AS task,coalesce(family,batch_id) AS root FROM queue_items WHERE phase IN ('current','pending','failed','unmet')");
  const errors=db.prepare(`SELECT q.game_id,count(*) AS n FROM queue_slots s JOIN queue_items q USING(batch_id)
    LEFT JOIN spin_runs r USING(window_id) WHERE ${failed} GROUP BY q.game_id`);
  function inspect() {
    const original=new Map(),failed=new Map();
    if (!roots) {
      for (const row of queued.all()) original.set(row.task,row.root);
      const failures=new Map(errors.all().map(row=>[row.game_id,row.n]));
      return {original,failures:game=>failures.get(game) || 0};
    }
    // 主名单决定历史批次归属。候补和优先顺序按本次调度快照读取，撤回立即生效。
    const current=readRoster(stateDir);
    if (!current || JSON.stringify(current.primary)!==JSON.stringify(batch.primary))
      throw Error('原队列名单已改变，请核对后重新加载工作台。');
    const standby=new Set(current.reserve.map(r=>r[0]));
    const resumeFirst=new Set(current.priority);
    const input=JSON.stringify([...current.primary,...current.reserve]);
    for (const row of tree.all(input)) {
      original.set(row.task,row.root);
      if (row.failed) {
        if (!failed.has(row.game)) failed.set(row.game,new Set());
        failed.get(row.game).add(row.window_id);
      }
    }
    const history=standby.size ? new Map(errors.all().map(row=>[row.game_id,row.n])) : new Map();
    return {original,failures:game=>failed.get(game)?.size || 0,
      resumeFirst:id=>resumeFirst.has(original.get(id)),
      isStandby:id=>standby.has(original.get(id)),historyFailures:game=>history.get(game) || 0};
  }
  const last=db.prepare(`SELECT w.*,count(m.game_id) AS size FROM collection_waves w LEFT JOIN collection_wave_members m ON m.wave_id=w.id
    WHERE w.roster=? GROUP BY w.id ORDER BY w.id DESC LIMIT 1`);
  const member=db.prepare('SELECT * FROM collection_wave_members WHERE roster=? AND game_id=? AND original_id=?');
  const append=db.prepare('INSERT INTO collection_wave_members VALUES (?,?,?,?,?,?,?)');
  const update=db.prepare('UPDATE collection_wave_members SET task_id=?,window_id=? WHERE roster=? AND game_id=? AND original_id=?');
  const create=db.prepare('INSERT INTO collection_waves(roster,capacity,started_at) VALUES(?,?,?)');
  const list=db.prepare(`SELECT w.id,w.capacity,w.started_at,m.game_id,m.original_id,m.task_id,m.window_id,m.position
    FROM collection_waves w JOIN collection_wave_members m ON w.id=m.wave_id WHERE w.roster=? ORDER BY w.id,m.position`);
  const tried=db.prepare('SELECT 1 FROM collection_retries WHERE roster=? AND original_id=? AND carried=?');
  const remember=db.prepare('INSERT INTO collection_retries VALUES(?,?,?)');
  return {restricted:!!roots,inspect,canRetry:(root,carried)=>!tried.get(roster,root,carried),
    rememberRetry:(root,carried)=>remember.run(roster,root,carried), record(state,row,window,capacity,stamp) {
    const root=state.original.get(row.batch_id);
    if (!root || !window) return;
    const existing=member.get(roster,row.game_id,root);
    if (existing) {
      if(existing.window_id!==window) update.run(row.batch_id,window,roster,row.game_id,root);
      return;
    }
    let wave=last.get(roster);
    if (!wave || wave.size>=wave.capacity) wave={id:create.run(roster,capacity,stamp).lastInsertRowid,size:0};
    append.run(roster,row.game_id,root,wave.id,wave.size+1,row.batch_id,window);
  }, list(state) {
    const waves=[];
    for (const r of list.all(roster)) {
      if (waves.at(-1)?.id!==r.id) waves.push({id:r.id,capacity:r.capacity,startedAt:r.started_at,members:[]});
      waves.at(-1).members.push({gameId:r.game_id,originalId:r.original_id,taskId:r.task_id,windowId:r.window_id,
        position:r.position,failures:state.failures(r.game_id)});
    }
    return waves;
  }};
}
