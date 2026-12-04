import {randomUUID} from 'node:crypto';

const fail=(status,message)=>{throw Object.assign(Error(message),{httpStatus:status});};
const uuid=s=>typeof s==='string' && /^[0-9a-f-]{36}$/.test(s);
export function migrateCoordination(db) {
  db.exec(`BEGIN IMMEDIATE;
    CREATE TABLE device_profile(device TEXT PRIMARY KEY,public_id TEXT NOT NULL UNIQUE,name TEXT NOT NULL,
      name_key TEXT NOT NULL UNIQUE,rev INTEGER NOT NULL);
    CREATE TABLE game_claim(game_key TEXT PRIMARY KEY,game_id TEXT NOT NULL,device TEXT,windows INTEGER NOT NULL,
      rev INTEGER NOT NULL,changed INTEGER NOT NULL UNIQUE);
    CREATE TABLE claim_operation(device TEXT NOT NULL,id TEXT NOT NULL,request TEXT NOT NULL,PRIMARY KEY(device,id));
    CREATE TABLE legacy_device(device TEXT PRIMARY KEY,reported INTEGER NOT NULL DEFAULT 0);
    INSERT INTO legacy_device(device) SELECT device FROM binding UNION SELECT device FROM presence;
    CREATE TABLE legacy_game(game_id TEXT NOT NULL,device TEXT NOT NULL,windows INTEGER NOT NULL,PRIMARY KEY(game_id,device));
    CREATE TABLE retired_game(game_id TEXT NOT NULL,device TEXT NOT NULL,PRIMARY KEY(game_id,device));
    CREATE TABLE claim_release_audit(game_key TEXT NOT NULL,device TEXT NOT NULL,rev INTEGER NOT NULL,at INTEGER NOT NULL,evidence TEXT NOT NULL);
    PRAGMA user_version=2; COMMIT;`);
}

export function createCoordination(db,catalog,now) {
  const keys=new Map();
  for (const {externalId,brand} of catalog) {
    const id='tes-'+externalId;
    if (!brand || !/^tes-[0-9]+$/.test(id) || keys.has(id)) throw Error('TES 目录身份缺失或冲突。');
    keys.set(id,JSON.stringify(['FP',brand,String(externalId)]));
  }
  const profile=d=>db.prepare('SELECT public_id AS id,name,rev FROM device_profile WHERE device=?').get(d);
  const latest=()=>db.prepare('SELECT coalesce(max(changed),0) AS n FROM game_claim').get().n;
  const lookup=id=>db.prepare('SELECT * FROM game_claim WHERE game_key=?').get(keys.get(id) || '');
  const statuses=new Set(['unseen','recording','not_entered','unmet','failed','success','completed','rework','needs_adapter']);
  function statusView(since) {
    if (!Number.isSafeInteger(since) || since<0) return {};
    const cursor=db.prepare('SELECT coalesce(max(changed),0) AS n FROM shared_game_status').get().n;
    const rows=db.prepare(`SELECT s.game_id AS gameId,p.public_id AS writer,s.auto,s.manual,s.captured,s.rev
      FROM shared_game_status s JOIN device_profile p ON p.device=s.writer WHERE changed>?`).all(since>cursor?0:since);
    return {statusCursor:cursor,statusRows:rows};
  }
  function saveStatuses(d,b) {
    if (!profile(d)) fail(409,'请先填写设备名称。');
    if (!Array.isArray(b.rows) || !b.rows.length || b.rows.length>32) fail(400,'状态提交数量无效。');
    for (const row of b.rows) {
      if (!row || !keys.has(row.gameId) || !['observe','mark'].includes(row.kind) ||
          !statuses.has(row.auto) || !(row.manual===null || statuses.has(row.manual)) ||
          typeof row.captured!=='boolean' || !Number.isSafeInteger(row.rev) || !Number.isSafeInteger(row.claimRev))
        fail(400,'游戏状态或版本无效。');
      checkInventory(row.gameId);
      const claim=lookup(row.gameId);
      if ((claim?.rev || 0)!==row.claimRev || (claim?.device && claim.device!==d))
        fail(409,'游戏归属已变化，请刷新游戏列表。');
      const old=db.prepare('SELECT * FROM shared_game_status WHERE game_id=?').get(row.gameId);
      if ((old?.rev || 0)!==row.rev) fail(409,'游戏状态已更新，请刷新后重试。');
      if (row.kind==='observe' && old && old.writer!==d && !claim?.device)
        fail(409,'该游戏的状态由上次采集设备维护。');
      const auto=row.kind==='mark' && old ? old.auto : row.auto;
      let manual=row.kind==='observe' && old ? old.manual : row.manual;
      if (row.kind==='observe' && manual==='completed' && !row.passedJob) manual=null;
      if ((row.kind==='observe' && row.auto==='completed' || row.manual==='completed') &&
          !(Number.isSafeInteger(row.passedJob) && row.passedJob>0)) fail(409,'已完成需要正式转换作业。');
      const writer=row.kind==='mark' && old ? old.writer : d;
      db.prepare(`INSERT OR REPLACE INTO shared_game_status VALUES(?,?,?,?,?,?,
        (SELECT coalesce(max(changed),0)+1 FROM shared_game_status))`)
        .run(row.gameId,writer,auto,manual,Number(row.captured || !!old?.captured),row.rev+1);
    }
  }
  function saveName(d,b) {
    if (typeof b.name!=='string') fail(400,'请输入设备名称。');
    const name=b.name.normalize('NFKC').trim(), key=name.toLowerCase();
    if (!name || [...name].length>32 || /[\p{Cc}\p{Cf}]/u.test(name)) fail(400,'设备名称须为 1 至 32 个可见字符。');
    const old=profile(d);
    if (old?.name===name) return;
    if (b.profileRev!==(old?.rev || 0)) fail(409,'设备名称已变化，请刷新。');
    if (db.prepare('SELECT 1 FROM device_profile WHERE name_key=? AND device<>?').get(key,d)) fail(409,'此设备名称已被使用。');
    db.prepare(`INSERT INTO device_profile VALUES(?,?,?,?,1) ON CONFLICT(device) DO UPDATE SET
      name=excluded.name,name_key=excluded.name_key,rev=device_profile.rev+1`).run(d,old?.id || randomUUID(),name,key);
  }
  const pending=()=>db.prepare('SELECT count(*) AS n FROM legacy_device WHERE reported=0').get().n;
  const conflicts=()=>db.prepare('SELECT game_id,device FROM legacy_game ORDER BY game_id,device').all();
  function inventory(d,b) {
    if (!profile(d) || !db.prepare('SELECT 1 FROM legacy_device WHERE device=?').get(d)) fail(409,'本设备无需导入旧队列。');
    if (!Array.isArray(b.games) || b.games.length>keys.size || b.games.some(r=>!keys.has(r?.gameId) ||
        !Number.isSafeInteger(r.windows) || r.windows<0) || new Set(b.games.map(r=>r.gameId)).size!==b.games.length)
      fail(400,'旧队列清单无效。');
    const first=pending()>0;
    const held=first?null:new Set(db.prepare('SELECT game_id FROM legacy_game WHERE device=?').all(d).map(r=>r.game_id));
    db.prepare('DELETE FROM legacy_game WHERE device=?').run(d);
    const insert=db.prepare('INSERT INTO legacy_game VALUES(?,?,?)');
    for (const row of b.games) if (first || held.has(row.gameId)) insert.run(row.gameId,d,row.windows);
    db.prepare('UPDATE legacy_device SET reported=1 WHERE device=?').run(d);
    if (pending()) return;
    const singles=db.prepare('SELECT game_id, min(device) AS device,max(windows) AS windows FROM legacy_game GROUP BY game_id HAVING count(*)=1').all();
    for (const row of singles) {
      const old=lookup(row.game_id);
      if (old?.device && old.device!==row.device) continue;
      db.prepare('INSERT OR REPLACE INTO game_claim VALUES(?,?,?,?,?,?)')
        .run(keys.get(row.game_id),row.game_id,row.device,row.windows,(old?.rev || 0)+1,latest()+1);
      db.prepare('DELETE FROM legacy_game WHERE game_id=?').run(row.game_id);
    }
  }
  function checkInventory(id) {
    if (pending()) fail(409,'正在核对升级前各设备的旧队列，请先完成设备登记。');
    if (db.prepare('SELECT 1 FROM legacy_game WHERE game_id=?').get(id)) fail(409,'多台设备已有此游戏，请先核对和移除重复待开任务。');
  }
  function own(d,id,rev) {
    checkInventory(id);
    const row=lookup(id);
    if (!profile(d) || row?.device!==d || row.rev!==rev) fail(409,'游戏归属已变化或工作台尚未升级，请核对设备队列。');
  }
  function change(d,b) {
    if (!profile(d)) fail(409,'请先保存设备名称。');
    const {gameId,expectedRev,operationId,action,windows=0}=b;
    if (!keys.has(gameId) || !uuid(operationId) || !Number.isSafeInteger(expectedRev) || expectedRev<0 ||
        !['acquire','report','release'].includes(action) || !Number.isSafeInteger(windows) || windows<0 ||
        (action!=='report' && windows!==0)) fail(400,'游戏归属请求无效。');
    const request=JSON.stringify([gameId,expectedRev,action,windows]);
    const previous=db.prepare('SELECT request FROM claim_operation WHERE device=? AND id=?').get(d,operationId);
    if (previous) {
      if (request!==previous.request) fail(409,'操作编号已用于其他请求。');
      return;
    }
    checkInventory(gameId);
    if (db.prepare('SELECT 1 FROM retired_game WHERE game_id=? AND device=?').get(gameId,d))
      fail(409,'该设备的旧归属已经人工解除，请先核对并移除旧队列。');
    const old=lookup(gameId);
    if (action==='release' && old?.windows>0) fail(409,'活动窗口尚未确认关闭。');
    if ((old?.rev || 0)!==expectedRev || (action==='acquire' ? old?.device && old.device!==d : old?.device!==d))
      fail(409,old?.device?'游戏归属已变化，当前设备为 '+(profile(old.device)?.name || '待补名设备')+'。':'游戏归属版本已变化，请刷新。');
    const owner=action==='release'?null:d, count=action==='acquire'?(old?.windows || 0):windows;
    if (!old || owner!==old.device || count!==old.windows) {
      db.prepare(`INSERT INTO game_claim VALUES(?,?,?,?,?,?) ON CONFLICT(game_key) DO UPDATE SET
        device=excluded.device,windows=excluded.windows,rev=excluded.rev,changed=excluded.changed`)
        .run(keys.get(gameId),gameId,owner,count,expectedRev+1,latest()+1);
    }
    db.prepare('INSERT INTO claim_operation VALUES(?,?,?)').run(d,operationId,request);
  }
  function view(d,since) {
    const cursor=latest(), after=Number.isSafeInteger(since) && since>=0 && since<=cursor?since:0;
    const owners=db.prepare(`SELECT p.public_id AS id,p.name,l.until_ms FROM device_profile p LEFT JOIN presence l USING(device)`).all()
      .map(r=>({id:r.id,name:r.name,online:r.until_ms>now(),lastSeen:r.until_ms? r.until_ms-35000:null}));
    const claims=db.prepare(`SELECT c.game_id AS gameId,p.public_id AS owner,c.windows,c.rev,c.changed
      FROM game_claim c LEFT JOIN device_profile p ON p.device=c.device WHERE c.changed>? ORDER BY c.changed`).all(after);
    const legacy=conflicts(), waiting=pending(), self=db.prepare('SELECT reported FROM legacy_device WHERE device=?').get(d);
    const collisions={};
    if (!waiting) for (const r of legacy) (collisions[r.game_id] ||= []).push(profile(r.device)?.name || '旧设备');
    const migration={waiting,report:!!self && (!self.reported || legacy.some(r=>r.device===d)),collisions};
    const retired=db.prepare('SELECT game_id FROM retired_game WHERE device=?').all(d).map(r=>r.game_id);
    return {protocol:2,retired,migration,profile:profile(d) || {name:'',rev:0},owners,after,cursor,claims};
  }
  function acknowledge(d,b) {
    if (!keys.has(b.gameId)) fail(400,'游戏身份无效。');
    db.prepare('DELETE FROM retired_game WHERE game_id=? AND device=?').run(b.gameId,d);
  }
  return {profile,saveName,own,change,view,inventory,acknowledge,statusView,saveStatuses};
}
