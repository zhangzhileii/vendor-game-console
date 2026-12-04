import path from 'node:path';
import { createCallbacks } from './callbacks.mjs';
import { createTes } from './tes.mjs';
import { connectRelay, walletKey } from './relay/client.mjs';
import { slots, paths } from './relay/catalog.mjs';
import { existsSync } from 'node:fs';
import { deviceConfig } from './relay/device.mjs';
import { createVendorConnection } from './vendor-connection.mjs';

const invalid = message => Object.assign(new Error(message), { statusCode: 400 });
export function createMerchantProfiles(root, env, relayOptions) {
  const stateDir = path.join(root, 'instance');
  const profiles = new Map();
  const config = deviceConfig(stateDir);
  let relay;
  function build(id, operator, secret) {
    let vendor;
    const wallet = createCallbacks({ stateDir: path.join(stateDir, 'wallet-'+id),
      operatorToken: operator, secretKey: secret, currency: env.DEFAULT_WALLET_CURRENCY || 'USD',
      initialBalance: env.FP_TEST_INITIAL_BALANCE || undefined }, { onAuthenticatedCallback: key => vendor.verified(key) });
    let initialRejection;
    try { initialRejection = wallet.lastLaunchRejection(); } catch { /* 保留工作台的故障诊断入口。 */ }
    vendor = createVendorConnection({ link:relay.link, initialRejection,
      observeAddress: async()=>'' });
    const tes = createTes({}, { env: { ...env, FP_OPERATOR_TOKEN: operator, FP_SECRET_KEY: secret },
      sessions: wallet, fetchImpl: relay.transport(id), onSigning: vendor.signed });
    return { wallet, vendor, tes, operator };
  }
  function numbered(id) {
    if (!slots.some(s=>s.id===id)) throw invalid('无效的编号商户。');
    if (!profiles.has(id)) profiles.set(id,build(id,id,walletKey(config.key,id)));
    return profiles.get(id);
  }
  {
    relay=connectRelay(config,(id,route,payload)=>numbered(id).wallet.handle(route,{
      ...payload,operator_token:id,secret_key:walletKey(config.key,id)
    }),relayOptions);
    for (const {id} of slots) if (existsSync(path.join(stateDir,'wallet-'+id))) numbered(id);
  }
  const active=()=>relay.read().slot;
  const current=()=>active()?numbered(active()):undefined;
  const list=()=>({active:active(),relay:relay.read()});
  const checkReady=()=>{
    if (!relay.ready()) throw Object.assign(Error(relay.read().issue||'正在核对固定商户，请稍后重试。'),{statusCode:503,retryable:true});
  };
  function checkQueueReady() {
    checkReady();
    if (current().vendor.read().queueBlocked)
      throw Object.assign(Error('TES 拒绝了当前商户的出口 IP，待开任务已保留。请在商户接入恢复后点击「连接厂商」复验，签发成功后队列可继续。'),{statusCode:409});
  }
  function update(input) {
    if (!slots.some(slot=>slot.id===input.active)) throw invalid('请选择 GTT 编号商户。');
    return relay.select(input.active,input.rev).then(list);
  }
  // 同一窗口的签发、重连和关闭始终使用首次建钱包的商户，跨进程仍可追溯。
  function owner(id) {
    for (const profile of profiles.values()) if (profile.wallet.hasWindow(id)) return profile;
    return current();
  }
  return {
    list, update, saveProfile:async input=>{await relay.saveProfile(input.name,input.rev);return list();}, coordination:relay.coordination, checkReady, checkQueueReady, fixed:true,
    modeFor(id) {
      if (id) {
        const profile=owner(id);
        for (const [mode,p] of profiles) if (p===profile) return mode;
      }
      return active() || 'relay-pending';
    },
    tes: {
      get ready() { return relay.ready() && current().tes.ready; },
      open(game,id,...args) { checkReady(); const p=owner(id); if (p!==current()) throw invalid('原窗商户与本机绑定不同。'); return p.tes.open(game,id,...args); },
      renew(game,id,...args) { checkReady(); if (owner(id)!==current()) throw invalid('原窗商户与本机绑定不同。'); return owner(id).tes.renew(game,id,...args); },
      close: id => owner(id)?.tes.close(id),
    },
    vendorConnection: {
      read() {
        const merchants=list();
        if (!relay.ready()) {
          const {online,issue}=merchants.relay;
          return {state:'down',label:online?'GTT 在线 · 等待商户':'GTT 待连接',
            busy:false,queueBlocked:true,merchants,signing:{state:'unchecked'},callback:relay.link.inspect(),
            callbackUrls:paths.map(p=>config.origin+p),address:'',
            issue:issue.includes('未登记')?issue+' 设备登记摘要 '+config.digest:issue};
        }
        const data={...current().vendor.read(),merchants};
        data.callbackUrls=paths.map(p=>config.origin+p);
        data.issue=[relay.read().issue,data.issue].filter(Boolean).join(' ');
        return data;
      },
      start(operation,unused,game,ip) { checkReady(); return current().vendor.start(operation,current().tes,game,ip); },
      busy: () => Array.from(profiles.values()).some(profile => profile.vendor.busy()),
    },
    handle() {
      return { code: 1204, data: null, msg: 'Invalid FP credentials' };
    },
    readRounds: id => owner(id)?.wallet.confirmedSpinRounds(id) ?? 0,
    settlingWindows:()=>new Set([...profiles.values()].flatMap(p=>p.wallet.settlingWindows())),
    unclosedGames:()=>[...new Set([...profiles.values()].flatMap(p=>p.wallet.unclosedGames()))],
    walletClosed: id => owner(id)?.wallet.walletClosed(id) ?? false,
    matchesArchivedSettlement: p => owner(p.window)?.wallet.matchesArchivedSettlement(p) ?? false,
    withUnsettledRejection: (id, ...args) => owner(id)?.wallet.withUnsettledRejection(id, ...args),
    readGameRounds(start) {
      const counts = new Map();
      // 历史清零位置来自普通商户的账本，两本独立 SQLite 的 rowid 不能互用。
      for (const [mode, profile] of profiles) for (const [id, n] of profile.wallet.confirmedRoundsByGame(mode === 'normal' ? start : 0))
        counts.set(id, (counts.get(id) || 0) + n);
      return counts;
    },
    dispose() { relay?.dispose(); for (const profile of profiles.values()) profile.wallet.dispose(); },
  };
}
