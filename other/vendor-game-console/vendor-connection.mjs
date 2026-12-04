import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {closeSync,openSync,readFileSync} from 'node:fs';
import {isIP} from 'node:net';
import path from 'node:path';
import {randomBytes} from 'node:crypto';
import {launchIssue} from './tes.mjs';

const callbackOrigin = 'http://127.0.0.1:18119';
const callbackNames = ['verifySession','cashGet','cashTransferInOut','preBetDecision'];
const freshFor = 5 * 60_000;
const tunnelErrors = {
  OWNER:'工作台与已登记的监听或隧道进程归属不符。',
  LOCAL:'本机 18119 的四项回调未通过检查。',
  EXISTING:'登记的隧道进程仍在运行，但公网回调未通。请检查该连接器的日志。',
  BINARY:'找不到受信任的 cloudflared 程序，请检查工作台配置的安装路径和签名。',
  DNS:'连接器未能解析 Cloudflare 隧道服务的 DNS 记录，公网回调尚未接通。',
  EXIT:'cloudflared 在就绪前已退出，请检查本次隧道日志。',
  TIMEOUT:'等待隧道超时，未能通过全部四项公网回调检查。'
};

function publicOrigin(value, quickOnly = false) {
  try {
    const u = new URL(value);
    if (u.protocol !== 'https:' || u.username || u.password || u.port || u.pathname !== '/' || u.search || u.hash) return '';
    if (!u.hostname.includes('.') || isIP(u.hostname) || u.hostname.endsWith('.localhost')) return '';
    if (quickOnly && !/^[a-z0-9-]+\.trycloudflare\.com$/.test(u.hostname)) return '';
    return u.origin;
  } catch { return ''; }
}

function readRecord(file) {
  try { return JSON.parse(readFileSync(file,'utf8').replace(/^\uFEFF/,'')); } catch { return null; }
}

async function checkPublicCallbacks(base,names=callbackNames) {
  const results = await Promise.all(names.map(async name => {
    try {
      const r = await fetch(base+'/api/v1/callbacks/fp/'+name,{method:'POST',headers:{'Content-Type':'application/json'},
        body:'{}',redirect:'error',signal:AbortSignal.timeout(6000)});
      const body = r.ok && await r.json();
      return body?.code === 1204 && body.msg === 'Invalid FP credentials';
    } catch { return false; }
  }));
  return results.every(Boolean);
}

// 只有用户点击连接才启动隧道。状态轮询不启动进程，也不更改商户登记的地址。
export function createCallbackLink(root, fixedUrl, {probe=checkPublicCallbacks,now=Date.now}={}) {
  const dir = path.join(root,'instance');
  const recordFile = path.join(dir,'callback-tunnel.json');
  const fixed = publicOrigin(fixedUrl);
  // 旧启动记录可能保留短时断线结果。按地址和进程合并检查，不签发、不启动隧道。
  let last=null;
  function observed(base,generation) {
    if (!last || last.base!==base || last.generation!==generation)
      last={base,generation,at:0,checking:null};
    const entry=last;
    if (!entry.checking && (!entry.at || now()-entry.at>=30000)) {
      entry.checking=Promise.resolve().then(()=>probe(base,callbackNames.slice(0,3)))
        .catch(()=>false).then(ok=>{
          entry.ok=ok; entry.at=now(); entry.checking=null;
          return ok;
        });
    }
    return entry;
  }
  function inspect() {
    if (fixedUrl) return {state:fixed ? 'unchecked' : 'invalid',base:fixed,kind:'fixed'};
    const r = readRecord(recordFile);
    const base = publicOrigin(r?.url,true);
    const same = r?.origin === callbackOrigin && r.workingDirectory === root;
    if (!same || !base) return {state:'down',base:'',kind:'quick'};
    let alive = false;
    if (['ready','unreachable'].includes(r.status) && Number.isSafeInteger(r.pid) && r.pid > 0) {
      try { process.kill(r.pid,0); alive=true; } catch { /* 登记文件可以比进程存活得更久。 */ }
    }
    const generation=String(r.created)+'/'+r.pid;
    if (!alive) { last=null; return {state:'down',base,kind:'quick',generation}; }
    const entry=observed(base,generation);
    return {state:entry.at && !entry.ok?'failed':'unchecked',base,kind:'quick',generation,
      checkedAt:entry.ok?entry.at:0};
  }
  return {inspect, async connect() {
    const before = inspect();
    if (before.state === 'invalid') throw Error('固定回调地址格式无效，请核对 FP_CALLBACK_PUBLIC_URL。');
    if (fixed) {
      if (!await checkPublicCallbacks(fixed)) throw Error('固定域名未通过四项回调检查，请核对固定连接器和 18119 回调服务。');
      return {...before,state:'ready',changed:false};
    }
    if (before.generation && before.state!=='down') {
      const entry=observed(before.base,before.generation);
      if (entry.checking) await entry.checking;
      const live=inspect();
      if (live.base===before.base && live.generation===before.generation && live.checkedAt)
        return {...live,state:'ready',changed:false};
    }
    const owner = readRecord(path.join(dir,'console-run.json'));
    if (process.platform !== 'win32' || owner?.pid !== process.pid || owner.workingDirectory !== root ||
        owner.command !== 'node server.mjs' || !owner.ports?.includes(18119) ||
        typeof owner.chat !== 'string' || !owner.chat || /^-|[\r\n\0]/.test(owner.chat))
      throw Error('当前服务与本机工作台启动记录不符，请通过项目的工作台启动脚本打开。');
    const shell = path.join(process.env.SystemRoot || 'C:\\Windows','System32','WindowsPowerShell','v1.0','powershell.exe');
    const diagnostic = path.join(dir,'callback-tunnel-start.err.log');
    const fd = openSync(diagnostic,'w',0o600);
    try {
      // 隧道要在启动脚本退出后继续运行，不能等它释放继承的 Node 输出管道。
      const child = spawn(shell,['-NoProfile','-NonInteractive','-ExecutionPolicy','RemoteSigned','-File',
        path.join(root,'Start-CallbackTunnel.ps1'),'-ChatId',owner.chat],
        {cwd:root,windowsHide:true,timeout:165000,stdio:['ignore','ignore',fd]});
      const [exitCode] = await once(child,'exit');
      if (exitCode !== 0) throw Error('启动脚本未成功退出');
    } catch {
      const code=/\[FP_TUNNEL_([A-Z]+)\]/.exec(readFileSync(diagnostic,'latin1'))?.[1];
      throw Error(tunnelErrors[code] || '未能确认公网隧道。检查本机 18119 监听、cloudflared 连接及工作台的隧道日志后可重新连接。');
    } finally { closeSync(fd); }
    const after = inspect();
    if (!after.base || after.state !== 'unchecked') throw Error('隧道启动后未找到有效的运行记录。');
    return {...after,state:'ready',changed:after.base !== before.base};
  }};
}

// 同一 TES 域名的边缘观测仅用于白名单排查，不代替经过商户认证的启动请求。
export async function observeTesAddress(fetchImpl = fetch) {
  try {
    const r = await fetchImpl('https://api.mmga1.com/cdn-cgi/trace',{redirect:'error',signal:AbortSignal.timeout(5000)});
    if (!r.ok) return '';
    const text = (await r.text()).slice(0,4096);
    const ip = /^ip=([^\s]+)$/m.exec(text)?.[1];
    return /^h=api\.mmga1\.com$/m.test(text) && isIP(ip || '') ? ip : '';
  } catch { return ''; }
}

export function createVendorConnection({link,initialRejection=null,now=Date.now,observeAddress=observeTesAddress}) {
  let signing = {state:'unchecked',at:0};
  // 历史记录只保存拒绝，可能早已恢复。仅本次运行明确被拒绝时暂停，直到同商户签发成功。
  let queueBlocked=false;
  if (initialRejection) signing={state:'history',at:initialRejection.at,code:initialRejection.code,category:initialRejection.category};
  let callback, verifiedAt=0, connectedAt=0, nextCleanup=0, address='', stage='', pending=null, issue='', callbackIssue='';
  const recent=new Map();
  const operations=new Set();
  function witness(id,kind) {
    if (!id) return;
    const at=now();
    if (at>=nextCleanup) {
      for (const [key,value] of recent) if (value.at < at-freshFor) recent.delete(key);
      nextCleanup=at+60000;
    }
    const previous=recent.get(id);
    const pair=previous && previous.at >= at-freshFor ? previous : {};
    pair[kind]=true; pair.at=at; recent.set(id,pair);
    if (pair.signed && pair.verified) connectedAt=at;
  }
  function signed(error,id) {
    if (!error) queueBlocked=false;
    else if (['api_whitelist','source_ip'].includes(error.category)) queueBlocked=true;
    address='';
    if (error) { connectedAt=0; recent.clear(); }
    signing = error ? {state:error.code === 'TES_REJECTED' ? 'rejected' : 'unavailable',at:now(),
      code:error.vendorCode || null,category:error.category || '',message:launchIssue(error)} : {state:'signed',at:now()};
    if (!error) witness(id,'signed');
  }
  function read() {
    const seen = link.inspect();
    const verified = callback?.base === seen.base && callback?.generation === seen.generation && seen.state === 'unchecked';
    // 公网可达仅说明入口有响应，仍须另行核对厂商签发与真实回调。
    const recorded = seen.state === 'unchecked' && seen.checkedAt > 0 && seen.checkedAt <= now() &&
      (!verified || seen.checkedAt > callback.at);
    const recovered=seen.state==='unchecked' && seen.checkedAt>0 && seen.checkedAt<=now() && callback?.state==='failed';
    const current = recorded || recovered ? {...seen,state:'ready',at:seen.checkedAt} : verified ? callback : seen;
    const cutoff=now()-freshFor;
    const activeCallback = verifiedAt > 0 && verifiedAt >= cutoff && current.state !== 'invalid' &&
      current.state !== 'failed' && !(current.base && current.state === 'down');
    const freshSign = signing.at >= cutoff && signing.state === 'signed';
    const confirmed = connectedAt > 0 && connectedAt >= cutoff && activeCallback;
    let state = 'unchecked', label = '厂商连接待验证';
    if (stage) { state='connecting'; label=stage; }
    else if (signing.state === 'rejected' || signing.state === 'history') {
      state='rejected';
      const reason = ['api_whitelist','source_ip'].includes(signing.category) ? '白名单拒绝' : '拒绝签发';
      label=(signing.state === 'history' || signing.at < cutoff ? '上次厂商' : '厂商')+reason+'（'+signing.code+'）';
    } else if (signing.state === 'unavailable') { state='unavailable'; label='厂商签发未确认'; }
    else if (signing.state === 'signed' && confirmed) { state='connected'; label='厂商已连接'; }
    else if (freshSign) { state='partial'; label='厂商已签发 · 待厂商回调'; }
    else if (signing.state === 'signed' || activeCallback) { state='unchecked'; label='厂商连接待复验'; }
    else if (current.state === 'down' || current.state === 'invalid') { state='down'; label='厂商待验证 · 回调未连接'; }
    return {state,label,busy:!!pending,signing,queueBlocked,callback:{state:current.state,kind:current.kind,base:current.base,
      changed:current.changed || false,at:current.at || null,verifiedAt:verifiedAt || null},
      address,issue:[recorded || recovered ? '' : callbackIssue,issue].filter(Boolean).join(' '),
      callbackUrls:current.state === 'ready' && current.base ? callbackNames.map(n=>current.base+'/api/v1/callbacks/fp/'+n) : []};
  }
  return {read,signed,verified(id){verifiedAt=now(); witness(id,'verified');},busy:()=>!!pending,
    start(operation,tes,game,ip) {
      if (operations.has(operation)) return read();
      operations.add(operation);
      if (operations.size>64) operations.delete(operations.values().next().value);
      if (pending) return read();
      issue=''; callbackIssue=''; address=''; stage='正在连接回调';
      pending=Promise.resolve().then(async () => {
        try {
          callback={...await link.connect(),at:now()};
          if (callback.changed) { recent.clear(); verifiedAt=0; connectedAt=0; }
        }
        catch(error) { callback={...link.inspect(),state:'failed',at:now()}; callbackIssue=error.message; }
        stage='正在验证厂商签发';
        const id=randomBytes(16).toString('hex');
        const previous=signing;
        try { await tes.open(game.externalId,id,null,{ip}); if (signing === previous) signed(null,id); }
        catch(error) { if (signing === previous) signed(error,id); }
        finally { try { await tes.close(id); } catch { issue='测试会话关闭失败，请核对本地测试钱包。'; } }
        if (['api_whitelist','source_ip'].includes(signing.category)) {
          const rejected=signing;
          const observed=await observeAddress();
          if (signing === rejected) address=observed;
        }
      }).catch(()=>{issue='本次连接检查未完成，可重新连接。';}).finally(()=>{stage='';pending=null;});
      return read();
    }};
}
