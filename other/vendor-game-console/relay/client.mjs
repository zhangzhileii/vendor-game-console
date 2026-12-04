import { randomUUID, createHash, createHmac } from 'node:crypto';
import { setTimeout as delay } from 'node:timers/promises';
import { slots, paths } from './catalog.mjs';

const conflict=message=>Object.assign(Error(message),{statusCode:409});
export function walletKey(key,id) {
  return createHmac('sha256',key).update('local-wallet:'+id).digest('hex');
}
export function connectRelay({origin,key},handle,{transport=fetch}={}) {
  if (new URL(origin).origin!==origin || !origin.startsWith('https://') || !/^[a-f0-9]{64}$/.test(key))
    throw Error('固定中继地址或设备登记格式无效');
  const run=randomUUID(), stop=new AbortController();
  let info={slot:'',rev:0,slots:slots.map(s=>({...s,status:'unknown'}))}, seen=0, issue='正在连接固定中继', changing=false;
  const claims=new Map();
  const gameStatuses=new Map();
  let statusCursor=0, statusSupported=false;
  let pairingRequired=false;
  let loginIssue='正在连接 GTT 中继，请稍候。';
  let cursor=0,protocol=0,newestState=0,requestCount=0;
  const online=()=>seen>0 && Date.now()-seen<30000;
  const ready=()=>online() && (protocol===1 || protocol===2 && !!info.profile?.name) && !changing && info.slots.some(s=>s.id===info.slot && s.status==='mine');
  async function post(action,data,signal) {
    return transport(origin+'/device/'+action,{method:'POST',redirect:'error',
      headers:{Authorization:'Bearer '+key,'Content-Type':'application/json'},
      body:JSON.stringify({...data,run}),signal:AbortSignal.any([stop.signal,signal||AbortSignal.timeout(action==='poll'?20000:8000)])});
  }
  function available() {
    if (!online() || protocol!==2) throw conflict('设备协同尚未连接，请核对 GTT 中继版本。');
    if (!info.profile?.name) throw conflict('请先为本机保存设备名称。');
  }
  async function sync(action,data) {
    const order=++requestCount;
    let res;
    try {res=await post(action,{...data,since:cursor,statusSince:statusCursor});}
    catch {throw Object.assign(Error('中继响应未确认，原操作已保留待核对。'),{statusCode:503,retryable:true});}
    if (!res.ok) {
      if ([403,409,400].includes(res.status)) {
        const error=await res.json();
        throw Object.assign(conflict(error.msg),{definitive:true,pairingRequired:res.status===403 && error.pairingRequired===true});
      }
      throw Object.assign(Error('中继未确认操作，正在等待重连。'),{statusCode:503,retryable:true});
    }
    const next=await res.json();
    if (!Array.isArray(next.slots) || !Number.isSafeInteger(next.rev) || (next.slot && !slots.some(s=>s.id===next.slot)))
      throw Error('绑定响应无效');
    if (next.protocol===2 && Array.isArray(next.claims)) {
      for (const row of next.claims) if (!claims.has(row.gameId) || row.changed>=claims.get(row.gameId).changed) claims.set(row.gameId,row);
      cursor=Math.max(cursor,next.cursor);
    }
    if (Array.isArray(next.statusRows) && Number.isSafeInteger(next.statusCursor)) {
      statusSupported=true;
      for (const row of next.statusRows) {
        if (row.rev>(gameStatuses.get(row.gameId)?.rev || 0)) gameStatuses.set(row.gameId,row);
      }
      statusCursor=Math.max(next.statusCursor,statusCursor);
    }
    if (order>=newestState && next.rev>=info.rev) {
      newestState=order;
      protocol=next.protocol || 1;
      info={slot:next.slot,rev:next.rev,slots:next.slots,protocol,profile:next.profile,migration:next.migration,retired:next.retired || [],owners:next.owners || []}; seen=Date.now();
      issue=info.slots.some(s=>s.id===info.slot && s.status==='mine')?'':info.slot?'原绑定不可用，保留绑定。':'暂无可分配的普通商户，可手动选择。';
      if (!info.slot && info.slots.length && info.slots.every(s=>s.status==='unconfigured'))
        issue='中继尚未配置任何编号商户（0/'+info.slots.length+'）。待开任务已保留，配置生效后自动检查绑定。';
      if (protocol===2 && !info.profile?.name) issue='请先为本机保存设备名称。';
      if (protocol===1 && info.slot) issue='GTT 中继待升级，跨设备归属尚未启用。';
    }
    return next.jobs||[];
  }
  async function deliver(job) {
    if (!paths.includes(job.path) || !slots.some(s=>s.id===job.slot)) throw Error('回调类型无效');
    const result=handle(job.slot,job.path,job.payload);
    const res=await post('result',{id:job.id,result});
    if (!res.ok) throw Error('回调送达未确认');
    await res.body?.cancel();
  }
  async function loop() {
    let failures=0;
    while (!stop.signal.aborted) {
      try {
        const jobs=await sync('poll',{first:!online()});
        failures=0; pairingRequired=false;
        // 依次提交本机钱包事务，结果并发回传。超时由原订单幂等处理。
        if (!stop.signal.aborted)
          for (const job of jobs) deliver(job).catch(()=>{issue='回执送达未确认，请核对原订单。';});
      } catch(e) {
        pairingRequired=e.pairingRequired===true;
        seen=0;
        loginIssue=e.message==='设备未登记' ? 'GTT 尚未登记本机。请管理员将本机设备摘要追加到 GTT 中继的 devices 列表，并重新加载中继。设备摘要：'+createHash('sha256').update(key).digest('hex')
          : e.statusCode===409 ? 'GTT 返回设备冲突，请核对是否有另一台工作台使用了同一设备身份。'
          : '本机尚未与 GTT 完成连接，请检查中继地址、网络及中继服务。';
        issue=(e.statusCode?e.message:'固定中继不可达')+'，正在自动重连。';
        await delay(Math.min(30000,500*2**Math.min(6,failures++))+Math.random()*250,null,{signal:stop.signal}).catch(()=>{});
      }
    }
  }
  void loop();
  const inspect=()=>({state:ready()?'ready':'down',kind:'fixed-relay',base:origin,generation:info.rev});
  return {
    ready,link:{inspect,connect:async()=>inspect()},
    read:()=>({...info,online:online(),issue,origin}),
    async saveProfile(name,profileRev) { await sync('profile',{name,profileRev}); },
    coordination:{
      async pair(action,data) {
        const res=await post(action,data);
        const result=await res.json();
        if (!res.ok) throw Object.assign(Error(result.msg || '中继拒绝配对操作'),{statusCode:res.status});
        if (action==='pair') pairingRequired=false;
        return result;
      },
      snapshot:()=>({pairingRequired,loginIssue:online() ? (protocol===2?'':'GTT 已连接，但中继未提供 v2 设备账号接口，请核对中继版本。') : loginIssue,protocol,online:online() && protocol===2,profile:info.profile,migration:info.migration,retired:info.retired || [],owners:info.owners || [],claims,gameStatuses,statusSupported}),
      async saveStatuses(rows) {
        available();
        if (!statusSupported) throw conflict('GTT 尚未启用游戏状态同步。');
        try { await sync('game-status/change',{rows}); }
        catch (error) {
          if (error.definitive) await sync('game-status/query',{}).catch(()=>{});
          throw error;
        }
      },
      available,
      async acknowledge(gameId){available();await sync('acknowledge',{gameId});},
      async inventory(games){available();await sync('inventory',{games});},
      async refresh(){ available(); await sync('game-claims/query',{}); },
      async change(command) {
        available();
        try { await sync('game-claims/change',command); }
        catch(error) {
          if (error.statusCode===409) await sync('game-claims/query',{}).catch(()=>{});
          throw error;
        }
      }
    },
    async select(slot,rev) {
      if (changing || !online()) throw conflict('请等待中继连接恢复。');
      changing=true;
      try { await sync('switch',{slot,rev}); }
      catch(e) { if(e.statusCode) throw e; seen=0; throw conflict('切换结果待核对，重连后以服务器绑定为准。'); }
      finally { changing=false; }
    },
    transport:id=>async (_url,{body,signal})=>{
      if (!ready() || info.slot!==id) throw conflict('固定中继未连接或商户已切换。');
      const {operator_token,secret_key,...request}=JSON.parse(body);
      const claim=claims.get('tes-'+request.game_id);
      if (protocol===2 && (!claim?.owner || claim.owner!==info.profile?.id)) throw conflict('当前设备没有该游戏的开窗归属。');
      return post('sign',{slot:id,rev:info.rev,claimRev:claim?.rev,request},signal);
    },
    dispose(){stop.abort();seen=0;}
  };
}
