import {DatabaseSync} from 'node:sqlite';
import {pathToFileURL} from 'node:url';
import {existsSync} from 'node:fs';

export function releaseOffline(db,{game,device,rev,evidence},now=Date.now()) {
  if (!/^tes-[0-9]+$/.test(game) || !device || !Number.isSafeInteger(rev) || rev<=0 ||
      typeof evidence!=='string' || evidence.trim().length<8 || evidence.length>500)
    throw Error('需要游戏编号、设备名称、当前版本及已核实的归档和回执依据。');
  db.exec('BEGIN IMMEDIATE');
  try {
    const row=db.prepare(`SELECT c.*,p.name,l.until_ms FROM game_claim c JOIN device_profile p ON p.device=c.device
      LEFT JOIN presence l ON l.device=c.device WHERE c.game_id=? AND p.name=?`).get(game,device);
    if (!row || row.rev!==rev || row.windows || row.until_ms>now ||
        db.prepare('SELECT 1 FROM legacy_game WHERE game_id=?').get(game) ||
        db.prepare('SELECT 1 FROM legacy_device WHERE reported=0').get())
      throw Error('设备、版本、在线窗口或旧队列仍待核实，已保留归属。');
    db.prepare('INSERT INTO claim_release_audit VALUES(?,?,?,?,?)').run(row.game_key,row.device,rev,now,evidence.trim());
    db.prepare('INSERT INTO retired_game VALUES(?,?)').run(game,row.device);
    db.prepare('UPDATE game_claim SET device=NULL,windows=0,rev=rev+1,changed=(SELECT max(changed)+1 FROM game_claim) WHERE game_key=? AND rev=?')
      .run(row.game_key,rev);
    db.exec('COMMIT');
  } catch(e) {db.exec('ROLLBACK');throw e;}
}

if (process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) {
  const [file,game,device,version,evidence]=process.argv.slice(2);
  if (!file || !existsSync(file)) throw Error('请指定既有中继数据库。');
  const db=new DatabaseSync(file,{readOnly:!version});
  try {
    if (!version) console.log(db.prepare(`SELECT c.game_id AS game,p.name AS device,c.rev,c.windows,l.until_ms AS onlineUntil
      FROM game_claim c JOIN device_profile p ON c.device=p.device LEFT JOIN presence l ON l.device=p.device WHERE c.game_id=?`).get(game));
    else {releaseOffline(db,{game,device,rev:Number(version),evidence});console.log('已登记核对依据并释放，旧设备的积压任务已隔离。');}
  } finally {db.close();}
}
