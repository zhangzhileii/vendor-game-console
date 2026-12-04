import {randomBytes} from 'node:crypto';
import {launchIssue} from './tes.mjs';

const callbackNames = ['verifySession','cashGet','cashTransferInOut','preBetDecision'];
const freshFor = 5 * 60_000;
export function createVendorConnection({link,initialRejection=null,now=Date.now,observeAddress=async()=>''}) {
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
