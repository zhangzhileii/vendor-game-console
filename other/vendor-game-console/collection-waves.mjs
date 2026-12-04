// 调度和续抓只读取当前工作单。旧名单文件保留作历史记录。
export function createCollectionWaves(db) {
  const roster='queue';
  const failed="(length(s.launch_issue)>0 OR (r.phase='failed' AND coalesce(r.failure_reason,'') NOT IN ('capture_limit','receipt_arrived')) OR r.interrupted>0)";
  const queued=db.prepare("SELECT batch_id AS task,coalesce(family,batch_id) AS root FROM queue_items WHERE phase IN ('current','pending','failed','unmet')");
  const errors=db.prepare(`SELECT q.game_id,count(*) AS n FROM queue_slots s JOIN queue_items q USING(batch_id)
    LEFT JOIN spin_runs r USING(window_id) WHERE ${failed} GROUP BY q.game_id`);
  function inspect() {
    const original=new Map(queued.all().map(row=>[row.task,row.root]));
    const failures=new Map(errors.all().map(row=>[row.game_id,row.n]));
    return {original,failures:game=>failures.get(game) || 0};
  }
  const last=db.prepare(`SELECT w.*,count(m.game_id) AS size FROM collection_waves w LEFT JOIN collection_wave_members m ON m.wave_id=w.id
    WHERE w.roster=? GROUP BY w.id ORDER BY w.id DESC LIMIT 1`);
  const member=db.prepare('SELECT * FROM collection_wave_members WHERE roster=? AND game_id=? AND original_id=?');
  const append=db.prepare('INSERT INTO collection_wave_members VALUES (?,?,?,?,?,?,?)');
  const update=db.prepare('UPDATE collection_wave_members SET task_id=?,window_id=? WHERE roster=? AND game_id=? AND original_id=?');
  const create=db.prepare('INSERT INTO collection_waves(roster,capacity,started_at) VALUES(?,?,?)');
  const list=db.prepare(`SELECT w.id,w.capacity,w.started_at,m.game_id,m.original_id,m.task_id,m.window_id,m.position
    FROM collection_waves w JOIN collection_wave_members m ON w.id=m.wave_id ORDER BY w.id,m.position`);
  const tried=db.prepare('SELECT 1 FROM collection_retries WHERE original_id=? AND carried=?');
  const remember=db.prepare('INSERT INTO collection_retries VALUES(?,?,?)');
  return {inspect,canRetry:(root,carried)=>!tried.get(root,carried),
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
    const live=new Set(state.original.values());
    for (const r of list.all()) {
      if (!live.has(r.original_id) && !state.original.has(r.task_id)) continue;
      if (waves.at(-1)?.id!==r.id) waves.push({id:r.id,capacity:r.capacity,startedAt:r.started_at,members:[]});
      waves.at(-1).members.push({gameId:r.game_id,originalId:r.original_id,taskId:r.task_id,windowId:r.window_id,
        position:r.position,failures:state.failures(r.game_id)});
    }
    return waves;
  }};
}
