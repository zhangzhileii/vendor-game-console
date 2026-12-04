import {createCoordination,migrateCoordination} from './coordination.mjs';
import http from 'node:http';
import https from 'node:https';
import { createHash, randomUUID, timingSafeEqual } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';
import { existsSync,readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { slots, paths } from './catalog.mjs';

const hash=s=>createHash('sha256').update(s).digest('hex');
const same=(a,b)=>typeof a==='string' && timingSafeEqual(Buffer.from(hash(a)),Buffer.from(hash(b)));
const fail=(status,message)=>{throw Object.assign(new Error(message),{httpStatus:status});};
const missing=()=>fail(503,'原工作台暂未应答，请保留本局并核对回执。');
const validHash=s=>typeof s==='string' && /^[a-f0-9]{64}$/.test(s);
const object=x=>x && typeof x==='object' && !Array.isArray(x);
async function body(req) {
  let size=0; const parts=[];
  for await (const chunk of req) {
    if ((size+=chunk.length)>262144) fail(413,'请求过大');
    parts.push(chunk);
  }
  let value;
  try { value=JSON.parse(Buffer.concat(parts).toString()); } catch { fail(400,'请求格式错误'); }
  if (!object(value)) fail(400,'请求格式错误');
  return value;
}
function send(res,status,data) {
  if (res.destroyed || res.writableEnded) return;
  res.writeHead(status,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store'});
  res.end(JSON.stringify(data));
}

// 仅此请求固定 IPv4。禁止跟随重定向或依赖宿主机的全局代理设置。
function signIPv4(url,options) {
  return new Promise((resolve,reject)=>{
    const req=https.request(url,{method:'POST',family:4,headers:options.headers,signal:options.signal},res=>{
      const chunks=[]; let size=0;
      res.on('error',reject);
      res.on('data',part=>{
        if ((size+=part.length)>65536) res.destroy(Error('签发响应过大'));
        else chunks.push(part);
      });
      res.on('end',()=>{
        if (res.statusCode>=300 && res.statusCode<400) return reject(Error('拒绝签发重定向'));
        resolve({status:res.statusCode,json:()=>JSON.parse(Buffer.concat(chunks).toString())});
      });
    });
    req.on('error',reject); req.end(options.body);
  });
}

// 单实例运行。永久归属、历史钱包路由和短时进程占用各自独立。
export function createRelay({database,devices,merchants,catalogFile},{upstream=signIPv4,now=Date.now,pollMs=10000,replyMs=8000}={}) {
  if (!Array.isArray(devices) || !devices.every(validHash) || !object(merchants)) throw Error('设备或商户配置无效');
  const operators=new Set();
  for (const [id,m] of Object.entries(merchants)) {
    if (!slots.some(s=>s.id===id) || ![m.operator,m.secret].every(v=>typeof v==='string' && /^[!-~]{1,4096}$/.test(v))
        || operators.has(m.operator)) throw Error('商户编号或独立凭据无效');
    operators.add(m.operator);
  }
  const has=id=>Object.hasOwn(merchants,id);
  const db=new DatabaseSync(database);
  db.exec('PRAGMA busy_timeout=3000; PRAGMA synchronous=FULL');
  const version=db.prepare('PRAGMA user_version').get().user_version;
  if (!version) db.exec(`BEGIN IMMEDIATE;
    CREATE TABLE binding(device TEXT PRIMARY KEY,slot TEXT UNIQUE NOT NULL,rev INTEGER NOT NULL);
    CREATE TABLE route(slot TEXT,kind TEXT,digest TEXT,device TEXT NOT NULL,PRIMARY KEY(slot,kind,digest));
    CREATE TABLE presence(device TEXT PRIMARY KEY,run TEXT NOT NULL,until_ms INTEGER NOT NULL);
    PRAGMA user_version=1; COMMIT;`);
  else if (version!==1 && version!==2) throw Error('中继数据库版本不兼容');
  if (version<2) migrateCoordination(db);
  db.exec(`CREATE TABLE IF NOT EXISTS shared_game_status (
    game_id TEXT PRIMARY KEY, writer TEXT NOT NULL, auto TEXT NOT NULL, manual TEXT,
    captured INTEGER NOT NULL, rev INTEGER NOT NULL, changed INTEGER NOT NULL UNIQUE)`);
  db.exec('CREATE TABLE IF NOT EXISTS device_pairing (digest TEXT PRIMARY KEY, issuer TEXT NOT NULL, expires INTEGER NOT NULL, device TEXT UNIQUE)');
  const paired=d=>!!db.prepare('SELECT 1 FROM device_pairing WHERE device=?').get(d);
  const admitted=d=>devices.includes(d) || paired(d);
  const packaged=new URL('./game-identities.json',import.meta.url);
  const catalog=JSON.parse(readFileSync(catalogFile || (existsSync(packaged)?packaged:new URL('../tes-catalog.json',import.meta.url)),'utf8')).games;
  const coordination=createCoordination(db,catalog,now);
  const get=d=>db.prepare('SELECT slot,rev FROM binding WHERE device=?').get(d);
  const owner=s=>db.prepare('SELECT device FROM binding WHERE slot=?').get(s)?.device;
  const destination=(slot,kind,key)=>typeof key==='string' &&
    db.prepare('SELECT device FROM route WHERE slot=? AND kind=? AND digest=?').get(slot,kind,hash(key))?.device;
  function remember(slot,kind,key,d) {
    if (typeof key!=='string' || !key) fail(400,'缺少路由标识');
    db.prepare('INSERT OR IGNORE INTO route VALUES(?,?,?,?)').run(slot,kind,hash(key),d);
    if (destination(slot,kind,key)!==d) fail(409,'历史回调归属冲突');
  }
  const waiting=new Map(), pending=new Map(), signing=new Set();
  function bind(d,run,action,b) {
    db.exec('BEGIN IMMEDIATE');
    try {
      const live=db.prepare('SELECT * FROM presence WHERE device=?').get(d);
      if (live && live.run!==run && live.until_ms>now()) fail(409,'该设备身份已在运行，请为每台电脑独立登记。');
      if (action==='poll') db.prepare('INSERT OR REPLACE INTO presence VALUES(?,?,?)').run(d,run,now()+35000);
      else if (!live || live.run!==run || live.until_ms<=now()) missing();
      const old=get(d);
      if (action==='acknowledge') coordination.acknowledge(d,b);
      if (action==='inventory') coordination.inventory(d,b);
      if (action==='profile') coordination.saveName(d,b);
      if (action==='game-status/change') coordination.saveStatuses(d,b);
      if (action==='game-claims/change') {
        if (b.action==='release' && ([...signing].some(x=>x.device===d) || [...pending.values()].some(x=>x.device===d)))
          fail(409,'仍有签发或回调正在处理。');
        coordination.change(d,b);
      }
      if (action==='switch') {
        if (!coordination.profile(d)) fail(409,'请先为本机命名。');
        if (b.rev!==(old?.rev||0)) fail(409,'绑定已变更，请刷新商户列表。');
        if (!has(b.slot)) fail(400,'该商户尚未配置。');
        if (owner(b.slot) && owner(b.slot)!==d) fail(409,'此商户已绑定其他电脑，包括离线电脑。');
        if ([...signing].some(x=>x.device===d) || [...pending.values()].some(x=>x.device===d)) fail(409,'正在签发或等待回调，请稍后切换。');
        db.prepare('INSERT INTO binding VALUES(?,?,1) ON CONFLICT(device) DO UPDATE SET slot=excluded.slot,rev=binding.rev+1').run(d,b.slot);
      } else if (!old && coordination.profile(d) && (action==='poll' || action==='profile')) {
        const free=slots.find(s=>s.mode==='normal' && has(s.id) && !owner(s.id));
        if (free) db.prepare('INSERT INTO binding VALUES(?,?,1)').run(d,free.id);
      }
      db.exec('COMMIT');
    } catch(e) { db.exec('ROLLBACK'); throw e; }
  }
  function state(d,since,statusSince) {
    const bound=get(d);
    return {...coordination.view(d,since),...coordination.statusView(statusSince),slot:bound?.slot||'',rev:bound?.rev||0,slots:slots.map(s=>({...s,
      owner:coordination.profile(owner(s.id) || '')?.id || null,
      status:!has(s.id)?'unconfigured':bound?.slot===s.id?'mine':owner(s.id)?'occupied':'free'}))};
  }
  function flush(d) {
    const w=waiting.get(d);
    if (!w) return;
    waiting.delete(d); clearTimeout(w.timer);
    const jobs=[];
    for (const job of pending.values()) if (job.device===d && !job.sent && jobs.length<32) {
      job.sent=true; jobs.push(job.message);
    }
    send(w.res,200,{...state(d,w.since,w.statusSince),jobs});
  }
  async function callback(path,b,res) {
    const slot=Object.keys(merchants).find(id=>same(b.operator_token,merchants[id].operator));
    if (!slot || !same(b.secret_key,merchants[slot].secret))
      return send(res,200,{code:1204,data:null,msg:'Invalid FP credentials'});
    const verify=path===paths[0];
    const d=verify?destination(slot,'session',b.operator_player_session):destination(slot,'player',b.player_name);
    if (!d || !admitted(d) || pending.size>=512) missing();
    const id=randomUUID();
    const {operator_token,secret_key,...payload}=b;
    const result=await new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>{pending.delete(id);reject(Error('timeout'));},replyMs);
      pending.set(id,{device:d,message:{id,slot,path,payload},finish:value=>{
        clearTimeout(timer); pending.delete(id); resolve(value);
      }});
      flush(d);
    }).catch(missing);
    if (!Number.isInteger(result?.code)) missing();
    if (verify && result.code===0) remember(slot,'player',result.data?.player_name,d);
    send(res,200,result);
  }
  async function handle(req,res) {
    if (req.method==='GET' && req.url==='/health') return send(res,200,{service:'tes-relay',version:2});
    if (req.method!=='POST') fail(404,'无此接口');
    if (paths.includes(req.url)) return callback(req.url,await body(req),res);
    const action=/^\/device\/(pair|issue-code|poll|switch|result|sign|profile|inventory|acknowledge|game-claims\/query|game-claims\/change|game-status\/query|game-status\/change)$/.exec(req.url)?.[1];
    if (!action) fail(404,'无此接口');
    const key=/^Bearer ([a-f0-9]{64})$/.exec(req.headers.authorization||'')?.[1];
    const d=key && hash(key);
    if (!d) fail(403,'设备身份无效');
    if (action==='pair') {
      const {code}=await body(req);
      if (typeof code!=='string' || !/^[0-9a-f]{32}$/.test(code)) fail(400,'配对码格式无效');
      const digest=hash(code);
      if (db.prepare('SELECT 1 FROM device_pairing WHERE digest=? AND device=?').get(digest,d))
        return send(res,200,{paired:true});
      if (admitted(d)) fail(409,'本机已经登记');
      const used=db.prepare('UPDATE device_pairing SET device=? WHERE digest=? AND expires>? AND device IS NULL').run(d,digest,now());
      if (!used.changes) fail(403,'配对码无效、已使用或已过期。');
      return send(res,200,{paired:true});
    }
    if (!admitted(d)) return send(res,403,{msg:'设备未登记',pairingRequired:true});
    const b=await body(req), run=b.run;
    if (typeof run!=='string' || !/^[a-f0-9-]{36}$/.test(run)) fail(400,'设备连接标识无效');
    if (action==='issue-code') {
      if (!devices.includes(d) || coordination.profile(d)?.name!=='a-lei') fail(403,'仅已绑定的管理员可以签发配对码。');
      bind(d,run,action,b);
      const code=randomUUID().replaceAll('-',''), expires=now()+600000;
      db.prepare('DELETE FROM device_pairing WHERE device IS NULL AND expires<=?').run(now());
      db.prepare('INSERT INTO device_pairing(digest,issuer,expires) VALUES(?,?,?)').run(hash(code),d,expires);
      return send(res,200,{code,expires});
    }
    if (action==='profile' && paired(d) && typeof b.name==='string' && b.name.normalize('NFKC').trim().toLowerCase()==='a-lei')
      fail(403,'配对设备不可使用管理员名称。');
    if (action==='profile' && typeof b.name==='string' &&
        db.prepare('SELECT 1 FROM device_pairing WHERE digest=?').get(hash(b.name.normalize('NFKC').trim().toLowerCase())))
      fail(400,'配对码不能用作设备名称，请为电脑起一个名字。');
    bind(d,run,action,b);
    if (action==='poll') {
      flush(d);
      const w={res,since:b.since,statusSince:b.statusSince,timer:setTimeout(()=>flush(d),pollMs)};
      waiting.set(d,w);
      res.once('close',()=>{if(waiting.get(d)===w){waiting.delete(d);clearTimeout(w.timer);}});
      if (b.first || [...pending.values()].some(j=>j.device===d && !j.sent)) flush(d);
    } else if (['switch','profile','inventory','acknowledge','game-claims/query','game-claims/change','game-status/query','game-status/change'].includes(action)) {
      send(res,200,state(d,b.since,b.statusSince ?? (action==='game-status/query' ? 0 : undefined)));
    } else if (action==='result') {
      const job=pending.get(b.id);
      if (!job || job.device!==d || !job.sent) fail(409,'回调已结束或归属不符');
      job.finish(b.result); send(res,200,{received:true});
    } else {
      const bound=get(d);
      if (!bound || bound.slot!==b.slot || bound.rev!==b.rev || !has(b.slot)) fail(409,'本机商户绑定不匹配');
      const m=merchants[b.slot];
      const {operator_player_session,game_id,lang,ip,home_page}=b.request||{};
      if (!/^[a-f0-9]{32}$/.test(operator_player_session||'') || !game_id) fail(400,'签发参数无效');
      coordination.own(d,'tes-'+game_id,b.claimRev);
      remember(b.slot,'session',operator_player_session,d);
      const ticket={device:d}; signing.add(ticket);
      try {
        const r=await upstream('https://api.mmga1.com/api/gameUrl',{method:'POST',redirect:'error',
          headers:{'Content-Type':'application/json',Accept:'application/json'},signal:AbortSignal.timeout(10000),
          body:JSON.stringify({operator_token:m.operator,secret_key:m.secret,operator_player_session,game_id,lang,ip,home_page,ts:now()})});
        const result=await r.json();
        if (!Number.isInteger(result.code)) missing();
        send(res,r.status,{code:result.code,msg:result.code?'TES rejected':'',data:result.code?null:result.data});
      } finally { signing.delete(ticket); }
    }
  }
  const server=http.createServer((req,res)=>handle(req,res).catch(e=>send(res,e.httpStatus||503,
    {...(paths.includes(req.url)?{code:1500}:{}),data:null,msg:e.httpStatus?e.message:'中继未能确认结果，请核对原回执。'})));
  server.on('close',()=>{
    for (const w of waiting.values()) clearTimeout(w.timer);
    waiting.clear();
    for (const job of pending.values()) job.finish(null);
    db.close();
  });
  return server;
}
if (process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) {
  const config=JSON.parse(readFileSync(process.argv[2],'utf8'));
  const host=config.listen || '127.0.0.1';
  if (!/^(127\.0\.0\.1|10\.\d+\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+|192\.168\.\d+\.\d+)$/.test(host))
    throw Error('只允许监听回环或指定内网地址');
  createRelay(config).listen(19120,host);
}
