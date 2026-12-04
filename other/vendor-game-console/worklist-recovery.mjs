import {randomBytes} from 'node:crypto';

const newId = () => randomBytes(16).toString('hex');
const conflict = message => Object.assign(new Error(message),{statusCode:409,code:'conflict'});

export function createSpinRecovery(db,walletClosed,needsPanels) {
  const groups = db.prepare('SELECT recorder_group FROM spin_runs WHERE rowid>(SELECT run_rowid FROM spin_counter_epoch WHERE id=1) AND interrupted<>0 AND recorder_group IS NOT NULL GROUP BY recorder_group ORDER BY max(revision) DESC');
  const candidates = db.prepare(`SELECT s.window_id,s.game_id,s.confirmed,s.target,s.batch_id,s.interrupted,s.spin_mode,s.failure_reason,s.phase,s.pending,
      t.goal,t.carried,coalesce(q.family,q.batch_id) AS family,child.batch_id AS child_batch, cq.phase AS child_phase, cq.resume_group AS child_group
    FROM spin_runs s JOIN queue_slots t ON t.window_id=s.window_id
    JOIN queue_items q ON q.batch_id=t.batch_id
    LEFT JOIN queue_slots child ON child.source_id=s.window_id LEFT JOIN queue_items cq ON cq.batch_id=child.batch_id
    WHERE s.recorder_group=? AND s.rowid>(SELECT run_rowid FROM spin_counter_epoch WHERE id=1) AND s.interrupted<>0
      AND t.returned_to IS NULL AND q.phase<>'removed'
    ORDER BY q.priority DESC,coalesce(q.fifo,q.sequence),q.sequence,t.position`);
  const insertBatch = db.prepare("INSERT INTO queue_items(batch_id,game_id,quantity,phase,resume_group,spin_target,family,spin_mode) VALUES(?,?,?,'pending',?,?,?,?)");
  const insertSlot = db.prepare('INSERT INTO queue_slots(window_id,batch_id,position,goal,carried,source_id) VALUES(?,?,?,?,?,?)');
  const pending = db.prepare("SELECT batch_id FROM queue_items WHERE resume_group=? AND phase='pending' ORDER BY sequence");
  const prioritizeGroup = db.prepare(`UPDATE queue_items SET priority=1,fifo=0 WHERE phase='pending' AND batch_id IN
    (SELECT t.batch_id FROM queue_slots t JOIN spin_runs s ON s.window_id=t.source_id WHERE s.recorder_group=? AND s.interrupted<>0)`);

  function items(group,archives) {
    return candidates.all(group).filter(row=>(row.spin_mode==='dynamic' ? !row.pending && row.phase!=='completed' && !['capture_limit','menu_timeout','needs_adapter','review','open_panels','reload_entry'].includes(row.failure_reason) && row.confirmed<row.target :
      row.confirmed<row.target || needsPanels(row.game_id,row.family)) && archives.has(row.batch_id) && (row.interrupted!==2 || !walletClosed(row.window_id)) &&
      (!row.child_batch || row.child_phase==='pending' && row.child_group===group));
  }

  function preview(archives) {
    const available=[];
    for (const {recorder_group:group} of groups.all()) {
      const rows=items(group,archives);
      if (rows.length) available.push({group,windows:rows.map(r=>({gameId:r.game_id,remaining:r.target-r.confirmed}))});
    }
    return available;
  }

  function prepare(group,archives,prioritize=false) {
    const rows=items(group,archives);
    if (!rows.length && !pending.all(group).length) throw conflict('这组窗口已无可续抓任务，请刷新后重试。');
    const games = new Map();
    for (const row of rows) {
      if (row.child_batch) continue;
      if (!games.has(row.family)) games.set(row.family,[]);
      games.get(row.family).push(row);
    }
    for (const [family,slots] of games) {
      const id = newId();
      insertBatch.run(id,slots[0].game_id,slots.length,group,slots[0].goal,family,slots[0].spin_mode);
      slots.forEach((s,i)=>insertSlot.run(newId(),id,i,s.goal,s.carried+s.confirmed,s.window_id));
    }
    if (prioritize) prioritizeGroup.run(group);
    return pending.all(group).map(row=>row.batch_id);
  }
  return {preview,prepare};
}
