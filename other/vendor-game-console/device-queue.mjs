import {DatabaseSync} from 'node:sqlite';
import {randomUUID} from 'node:crypto';
import {join} from 'node:path';

export function createDeviceQueue(remote,stateDir) {
  const db=new DatabaseSync(stateDir ? join(stateDir,'device-queue.sqlite') : ':memory:');
  db.exec('CREATE TABLE IF NOT EXISTS intent(game TEXT PRIMARY KEY,command TEXT NOT NULL)');
  db.exec('CREATE TABLE IF NOT EXISTS enqueue_intent(game TEXT PRIMARY KEY,batch TEXT NOT NULL,command TEXT NOT NULL,request TEXT NOT NULL)');
  let restoreEnqueue;
  let tail=Promise.resolve(), syncing=false,closed=false;
  const serialize=fn=>{
    const job=tail.then(()=>{if (closed) throw Error('设备队列已关闭。'); return fn();});
    tail=job.catch(()=>{});
    return job;
  };
  db.exec('CREATE TABLE IF NOT EXISTS activation(version INTEGER PRIMARY KEY)');
  let activated=!!db.prepare('SELECT 1 FROM activation WHERE version=2').get();
  const snapshot=()=>remote.snapshot();
  function enabled() {
    const {protocol}=snapshot();
    if (protocol===2 && !activated) {db.prepare('INSERT OR IGNORE INTO activation VALUES(2)').run();activated=true;}
    return activated || protocol!==1;
  }
  const claim=id=>snapshot().claims.get(id);
  const mine=id=>!!claim(id)?.owner && claim(id).owner===snapshot().profile?.id;
  async function send(command) {
    try { await remote.change(command); }
    catch(e) {
      // 业务冲突已有确定结果；传输中断则保留原操作编号等待重放。
      if (e.definitive) db.prepare('DELETE FROM intent WHERE game=?').run(command.gameId);
      throw e;
    }
    db.prepare('DELETE FROM intent WHERE game=?').run(command.gameId);
  }
  async function replay(id) {
    const prior=db.prepare('SELECT command FROM intent WHERE game=?').get(id);
    if (prior) await send(JSON.parse(prior.command));
  }
  async function write(id,action,windows=0) {
    const command={gameId:id,action,windows,expectedRev:claim(id)?.rev || 0,operationId:randomUUID()};
    db.prepare('INSERT INTO intent VALUES(?,?)').run(id,JSON.stringify(command));
    await send(command);
  }
  async function acquire(id) {
    await replay(id);
    if (mine(id)) return;
    await write(id,'acquire');
    if (!mine(id)) throw Object.assign(Error('归属已变化，请刷新后重新操作。'),{statusCode:409});
  }
  function run(ids,fn) {
    if (!enabled()) return fn();
    return serialize(async()=>{
      if (ids.length) remote.available();
      for (const id of new Set(ids)) await acquire(id);
      return fn();
    });
  }
  async function completeEnqueue(row) {
    const command=JSON.parse(row.command);
    try {
      await remote.change(command);
      if (!mine(row.game)) throw Object.assign(Error('本次认领已结束，请核对最新归属。'),{definitive:true,statusCode:409});
      restoreEnqueue(JSON.parse(row.request),row.batch);
    } catch(e) {
      if (e.definitive || e.statusCode===400 || e.statusCode===404)
        db.prepare('DELETE FROM enqueue_intent WHERE game=?').run(row.game);
      throw e;
    }
    db.prepare('DELETE FROM enqueue_intent WHERE game=?').run(row.game);
  }
  function enqueue(input) {
    return serialize(async()=>{
      remote.available();
      const game=input.gameId;
      let row=db.prepare('SELECT * FROM enqueue_intent WHERE game=?').get(game);
      if (row && JSON.parse(row.request).quantity!==input.quantity)
        throw Object.assign(Error('上一条入队操作正在核对，请等待后再调整窗数。'),{statusCode:409});
      if (!row) {
        const command={action:'acquire',gameId:game,operationId:randomUUID(),expectedRev:input.claimRevision ?? claim(game)?.rev ?? 0};
        const batch=randomUUID().replaceAll('-','');
        db.prepare('INSERT INTO enqueue_intent VALUES(?,?,?,?)').run(game,batch,JSON.stringify(command),JSON.stringify(input));
        row=db.prepare('SELECT * FROM enqueue_intent WHERE game=?').get(game);
      }
      await completeEnqueue(row);
    });
  }
  let issue='',lastInventory='';
  async function reconcile(getDemand,priorityId) {
    if ((!priorityId && syncing) || closed || !snapshot().online || !snapshot().profile?.name) return;
    if (!priorityId) syncing=true;
    try { await serialize(async()=>{
      const demand=getDemand();
      if (!demand) return;
      issue='';
      const migration=snapshot().migration;
      if (migration?.report) {
        const rows=[...demand].map(([gameId,windows])=>({gameId,windows})).sort((a,b)=>a.gameId.localeCompare(b.gameId));
        const signature=JSON.stringify([rows,migration.waiting,Object.keys(migration.collisions)]);
        if (signature!==lastInventory) {await remote.inventory(rows);lastInventory=signature;}
      }
      if (snapshot().migration?.waiting) {issue='等待 '+snapshot().migration.waiting+' 台旧设备核对队列。';return;}
      const retired=new Set(snapshot().retired || []);
      for (const id of retired) if (!demand.has(id)) await remote.acknowledge(id);
      const queued=db.prepare('SELECT * FROM enqueue_intent ORDER BY rowid LIMIT 8').all();
      for (const row of queued) {
        try {await completeEnqueue(row);if (!demand.has(row.game)) demand.set(row.game,0);}
        catch(e) {issue=e.message;if (!e.definitive) return;}
      }
      const replayIds=db.prepare('SELECT game FROM intent').all().map(r=>r.game);
      const ids=priorityId ? [priorityId] : new Set([...replayIds,...demand.keys(),...[...snapshot().claims].filter(([,r])=>r.owner && r.owner===snapshot().profile.id).map(([id])=>id)]);
      // 每次只推进一小批变更，优先把本机操作让给操作员。
      let changes=0;
      for (const id of ids) {
        if (closed || changes>=8) break;
        try {
          if (retired.has(id)) {issue='本机有已人工解除归属的旧任务，请核对后移出。';continue;}
          if (snapshot().migration?.collisions[id]) {issue='多台设备仍保有同款旧任务，请核对冲突游戏。';continue;}
          if (replayIds.includes(id)) await replay(id);
          const count=demand.get(id), row=claim(id);
          if (count!==undefined && !row?.owner) {await acquire(id);changes++;}
          if (count!==undefined && !mine(id)) {
            issue='旧队列存在跨设备归属冲突，已暂停相应游戏的新开窗。';continue;
          }
          if (!mine(id)) continue;
          if (count===undefined) {
            if (claim(id).windows) await write(id,'report',0);
            await write(id,'release');changes++;
          }
          else if (claim(id).windows!==count) {await write(id,'report',count);changes++;}
        } catch(e) {
          issue=e.message;
          if (e.statusCode!==409) break;
        }
      }
    }); } catch(e) { issue=e.message; } finally { if (!priorityId) syncing=false; }
  }
  return {run,reconcile,enabled,enqueue,onRestore:fn=>{restoreEnqueue=fn;},mine:id=>!enabled() || mine(id),foreign:id=>(snapshot().retired || []).includes(id) || !!snapshot().migration?.collisions[id] || !!claim(id)?.owner && !mine(id),
    view() {
      const {online,profile,migration,claims,owners}=snapshot();
      const ownerMap=new Map(owners.map(o=>[o.id,o]));
      const games={},revisions={};
      for (const [id,r] of claims) revisions[id]=r.rev;
      for (const [id,r] of claims) if (r.owner) {
        const o=ownerMap.get(r.owner);
        games[id]={mine:r.owner===profile?.id,name:o?.name || '待核对设备',online:online && !!o?.online,lastSeen:o?.lastSeen,windows:r.windows};
      }
      for (const [id,names] of Object.entries(migration?.collisions || {})) games[id]={conflict:true,name:names.join('、')};
      for (const id of snapshot().retired || []) games[id]={conflict:true,name:'本机旧归属已解除'};
      return {available:online && !!profile?.name && !migration?.waiting,online,name:profile?.name || '',games,revisions,issue};
    },
    async close(){closed=true;await tail;db.close();}
  };
}
