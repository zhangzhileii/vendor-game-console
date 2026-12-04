import { existsSync, readFileSync, writeFileSync, renameSync, rmSync } from 'node:fs';
import { randomUUID } from 'node:crypto';
import path from 'node:path';
import { createCallbacks } from './callbacks.mjs';
import { createTes } from './tes.mjs';
import { connectRelay, walletKey } from './relay/client.mjs';
import { slots, paths } from './relay/catalog.mjs';
import { createTesTransport } from './tes-transport.mjs';
import { createCallbackLink, createVendorConnection, observeTesAddress } from './vendor-connection.mjs';

const invalid = message => Object.assign(new Error(message), { statusCode: 400 });
export function createMerchantProfiles(root, env, relayOptions) {
  const stateDir = path.join(root, 'instance');
  const file = path.join(stateDir, 'merchant-profiles.private.json');
  let settings = existsSync(file) ? JSON.parse(readFileSync(file, 'utf8')) : { active: 'normal' };
  const profiles = new Map();
  const fixedFile=path.join(stateDir,'gtt-relay.private.json');
  const config=existsSync(fixedFile)?JSON.parse(readFileSync(fixedFile,'utf8').replace(/^\uFEFF/,'')):null;
  let relay;
  const transport = createTesTransport(env.FP_TES_LOCAL_ADDRESS);
  const link = createCallbackLink(root, env.FP_CALLBACK_PUBLIC_URL);

  function build(id, operator, secret, fixed=false) {
    let vendor;
    const wallet = createCallbacks({ stateDir: path.join(stateDir, id === 'normal' ? 'wallet' : 'wallet-'+id),
      operatorToken: operator, secretKey: secret, currency: env.DEFAULT_WALLET_CURRENCY || 'USD',
      initialBalance: env.FP_TEST_INITIAL_BALANCE || undefined }, { onAuthenticatedCallback: key => vendor.verified(key) });
    let initialRejection;
    try { initialRejection = wallet.lastLaunchRejection(); } catch { /* 保留工作台的故障诊断入口。 */ }
    vendor = createVendorConnection({ link:fixed?relay.link:link, initialRejection,
      observeAddress: fixed?async()=>'':() => observeTesAddress(transport) });
    const tes = createTes({}, { env: { ...env, FP_OPERATOR_TOKEN: operator, FP_SECRET_KEY: secret },
      sessions: wallet, fetchImpl: fixed?relay.transport(id):transport, onSigning: vendor.signed });
    return { wallet, vendor, tes, operator, fixed };
  }
  profiles.set('normal', build('normal', env.FP_OPERATOR_TOKEN, env.FP_SECRET_KEY));
  if (settings.demo) profiles.set('demo', build('demo', settings.demo.operator, settings.demo.secret));
  if (!profiles.has(settings.active)) throw new Error('商户选择记录无效。');
  function numbered(id) {
    if (!slots.some(s=>s.id===id)) throw invalid('无效的编号商户。');
    if (!profiles.has(id)) profiles.set(id,build(id,id,walletKey(config.key,id),true));
    return profiles.get(id);
  }
  if (config) {
    relay=connectRelay(config,(id,route,payload)=>numbered(id).wallet.handle(route,{
      ...payload,operator_token:id,secret_key:walletKey(config.key,id)
    }),relayOptions);
    for (const {id} of slots) if (existsSync(path.join(stateDir,'wallet-'+id))) numbered(id);
  }
  const active=()=>relay?relay.read().slot:settings.active;
  const current=()=>relay && active()?numbered(active()):profiles.get(settings.active);
  const pending=!relay && existsSync(path.join(stateDir,'gtt-relay.pending.private.json'));
  const list=()=>({active:active(),demoReady:profiles.has('demo'),
    ...(relay?{relay:relay.read()}:pending?{pendingSlots:slots}:{})});
  const checkReady=()=>{
    if (relay && !relay.ready()) throw Object.assign(Error(relay.read().issue||'正在核对固定商户，请稍后重试。'),{statusCode:503,retryable:true});
  };
  function checkQueueReady() {
    checkReady();
    if (current().vendor.read().queueBlocked)
      throw Object.assign(Error('TES 拒绝了当前商户的出口 IP，待开任务已保留。请在商户接入恢复后点击「连接厂商」复验，签发成功后队列可继续。'),{statusCode:409});
  }
  function save(next) {
    const tmp = file + '.' + randomUUID();
    try {
      writeFileSync(tmp, JSON.stringify(next), { mode: 0o600, flag: 'wx' });
      renameSync(tmp, file);
      settings = next;
    } finally { rmSync(tmp, { force: true }); }
  }
  function update(input) {
    if (relay) return relay.select(input.active,input.rev).then(list);
    if (input.active !== 'normal' && input.active !== 'demo') throw invalid('请选择有效的商户模式。');
    if (input.operator !== undefined || input.secret !== undefined) {
      if (input.active !== 'demo' || profiles.has('demo')) throw invalid('该商户已配置。');
      const valid = value => typeof value === 'string' && /^[!-~]{1,4096}$/.test(value);
      if (!valid(input.operator) || !valid(input.secret) || input.operator === env.FP_OPERATOR_TOKEN)
        throw invalid('请输入新演示商户的独立凭据。');
      const demo = build('demo', input.operator, input.secret);
      try { save({ active: 'demo', demo: { operator: input.operator, secret: input.secret } }); }
      catch (error) { demo.wallet.dispose(); throw error; }
      profiles.set('demo', demo);
    } else {
      if (!profiles.has(input.active)) throw invalid('请先接入演示商户。');
      if (input.active !== settings.active) save({ ...settings, active: input.active });
    }
    return list();
  }
  // 同一窗口的签发、重连和关闭始终使用首次建钱包的商户，跨进程仍可追溯。
  function owner(id) {
    for (const profile of profiles.values()) if (profile.wallet.hasWindow(id)) return profile;
    return current();
  }
  return {
    list, update, checkReady, checkQueueReady, fixed:!!relay,
    modeFor(id) {
      if (id) {
        const profile=owner(id);
        for (const [mode,p] of profiles) if (p===profile) return mode;
      }
      return active() || 'relay-pending';
    },
    tes: {
      get ready() { return (!relay || relay.ready()) && current().tes.ready; },
      open(game,id,...args) { checkReady(); const p=owner(id); if(relay && p!==current()) throw invalid('原窗商户与本机绑定不同。'); return p.tes.open(game,id,...args); },
      renew(game,id,...args) { checkReady(); if(relay && owner(id)!==current()) throw invalid('原窗商户与本机绑定不同。'); return owner(id).tes.renew(game,id,...args); },
      close: id => owner(id).tes.close(id),
    },
    vendorConnection: {
      read() {
        const merchants=list();
        if (relay && !relay.ready()) {
          // 未绑定时只报告中继状态，不能显示旧直连商户的失败或回调结果。
          const {online,issue}=merchants.relay;
          return {state:'down',label:online?'固定中继在线 · 等待商户':'固定中继待连接',
            busy:false,queueBlocked:true,merchants,signing:{state:'unchecked'},callback:relay.link.inspect(),
            callbackUrls:paths.map(p=>config.origin+p),address:'',issue};
        }
        const data={...current().vendor.read(),merchants};
        if (relay) {
          data.callbackUrls=paths.map(p=>config.origin+p);
          data.issue=[relay.read().issue,data.issue].filter(Boolean).join(' ');
        }
        return data;
      },
      start(operation,unused,game,ip) { checkReady(); return current().vendor.start(operation,current().tes,game,ip); },
      busy: () => Array.from(profiles.values()).some(profile => profile.vendor.busy()),
    },
    handle(route, payload) {
      for (const profile of profiles.values())
        if (!profile.fixed && profile.operator && profile.operator === payload.operator_token) return profile.wallet.handle(route, payload);
      return { code: 1204, data: null, msg: 'Invalid FP credentials' };
    },
    readRounds: id => owner(id).wallet.confirmedSpinRounds(id),
    walletClosed: id => owner(id).wallet.walletClosed(id),
    matchesArchivedSettlement: p => owner(p.window).wallet.matchesArchivedSettlement(p),
    withUnsettledRejection: (id, ...args) => owner(id).wallet.withUnsettledRejection(id, ...args),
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
