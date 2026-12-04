import { randomUUID, createHmac } from 'node:crypto';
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
  const online=()=>seen>0 && Date.now()-seen<30000;
  const ready=()=>online() && !changing && info.slots.some(s=>s.id===info.slot && s.status==='mine');
  async function post(action,data,signal) {
    return transport(origin+'/device/'+action,{method:'POST',redirect:'error',
      headers:{Authorization:'Bearer '+key,'Content-Type':'application/json'},
      body:JSON.stringify({...data,run}),signal:AbortSignal.any([stop.signal,signal||AbortSignal.timeout(action==='poll'?20000:8000)])});
  }
  async function sync(action,data) {
    const res=await post(action,data);
    if (!res.ok) {
      if ([403,409,400].includes(res.status)) throw conflict((await res.json()).msg);
      throw Error('中继连接失败');
    }
    const next=await res.json();
    if (!Array.isArray(next.slots) || !Number.isSafeInteger(next.rev) || (next.slot && !slots.some(s=>s.id===next.slot)))
      throw Error('绑定响应无效');
    if (next.rev>=info.rev) {
      info={slot:next.slot,rev:next.rev,slots:next.slots}; seen=Date.now();
      issue=info.slots.some(s=>s.id===info.slot && s.status==='mine')?'':info.slot?'原绑定不可用，保留绑定。':'暂无可分配的普通商户，可手动选择。';
      if (!info.slot && info.slots.length && info.slots.every(s=>s.status==='unconfigured'))
        issue='中继尚未配置任何编号商户（0/'+info.slots.length+'）。待开任务已保留，配置生效后自动检查绑定。';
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
        failures=0;
        // 依次提交本机钱包事务，结果并发回传。超时由原订单幂等处理。
        if (!stop.signal.aborted)
          for (const job of jobs) deliver(job).catch(()=>{issue='回执送达未确认，请核对原订单。';});
      } catch(e) {
        seen=0; issue=(e.statusCode?e.message:'固定中继不可达')+'，正在自动重连。';
        await delay(Math.min(30000,500*2**Math.min(6,failures++))+Math.random()*250,null,{signal:stop.signal}).catch(()=>{});
      }
    }
  }
  void loop();
  const inspect=()=>({state:ready()?'ready':'down',kind:'fixed-relay',base:origin,generation:info.rev});
  return {
    ready,link:{inspect,connect:async()=>inspect()},
    read:()=>({...info,online:online(),issue,origin}),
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
      return post('sign',{slot:id,rev:info.rev,request},signal);
    },
    dispose(){stop.abort();seen=0;}
  };
}
