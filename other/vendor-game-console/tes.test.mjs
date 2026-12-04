import assert from 'node:assert/strict';
import test from 'node:test';
import { mkdtempSync, rmdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { createCallbacks } from './callbacks.mjs';
import { createTes } from './tes.mjs';

const game = 'Epic-003';
const first = '1'.repeat(32);
const second = '2'.repeat(32);
const token = 'a'.repeat(32);
const env = {
  FP_OPERATOR_TOKEN: 'operator-fixture', FP_SECRET_KEY: 'secret-fixture',
  FP_API_URL: 'https://api.mmga1.com', FP_LANGUAGE: 'en', FP_HOME_PAGE_URL: 'https://operator.example/home',
};
const client = { ip: '127.0.0.1' };
const entryUrl = 'https://tes-demo.example/launch?ticket=test-fixture';
const success = () => Response.json({ code: 0, data: entryUrl, msg: null });
function temporaryWallet(t) {
  const stateDir = mkdtempSync(join(tmpdir(), 'vendor-tes-test-'));
  const config = { stateDir, operatorToken:env.FP_OPERATOR_TOKEN, secretKey:env.FP_SECRET_KEY, currency:'USD', initialBalance:25 };
  const instances = [];
  t.after(() => {
    for (const session of instances) session.dispose();
    for (const suffix of ['', '-wal', '-shm']) rmSync(join(stateDir, 'tes-test-wallet.sqlite' + suffix), { force: true });
    rmdirSync(stateDir);
  });
  return { stateDir, open() {
    const session = createCallbacks(config);
    instances.push(session);
    return session;
  } };
}

function fixture(options = {}) {
  const calls = [], issues = [], closed = [];
  const sessions = options.sessions ?? {
    issue(windowId, gameId) {
      const existing = issues.some(row => row.windowId === windowId && row.gameId === gameId);
      issues.push({ windowId, gameId });
      return { token, playerName: '本地联调玩家', existing };
    },
    close(windowId) { closed.push(windowId); },
  };
  const tes = createTes(options.config, { sessions, env: options.env ?? env, now: options.now,
    fetchImpl: async (url, init) => {
      calls.push({ url, init });
      return (options.reply ?? success)(calls.length);
    } });
  return { tes, calls, issues, closed };
}

test('凭据与回调均可用时按照 TES 契约发起一次开窗，仅在服务端使用密钥', async () => {
  const { tes, calls, issues } = fixture();
  assert.equal(tes.configured, true);
  assert.equal(tes.ready, true);
  const t0 = Date.now();
  const [firstResult, repeated] = await Promise.all([
    tes.open(game, first, null, client), tes.open(game, first, null, client),
  ]);
  assert.equal(calls.length, 1);
  assert.equal(issues.length, 1);
  assert.deepEqual(repeated, firstResult);
  const { url, init } = calls[0];
  assert.equal(url, 'https://api.mmga1.com/api/gameUrl');
  assert.equal(init.method, 'POST');
  assert.equal(init.redirect, 'manual');
  const body = JSON.parse(init.body);
  assert.ok(Number.isSafeInteger(body.ts) && body.ts >= t0 && body.ts <= Date.now());
  assert.deepEqual(body, { operator_token: env.FP_OPERATOR_TOKEN, secret_key: env.FP_SECRET_KEY,
    operator_player_session: token, game_id: game, lang: 'en', ip: client.ip,
    home_page: env.FP_HOME_PAGE_URL, ts: body.ts });
  assert.deepEqual(firstResult, { url:entryUrl, origins:['https://tes-demo.example'], signals:false,
    recovery:'reopen', handle:{windowId:first,gameId:game} });
  assert.deepEqual(await tes.open(game, first, firstResult), firstResult);
  await assert.rejects(tes.open(game, second, firstResult, client), { code:'TES_WINDOW_EXPIRED' });
  await assert.rejects(tes.open('Other', first, firstResult, client), { code:'TES_WINDOW_EXPIRED' });
  assert.equal(calls.length, 1);
});

test('缺少目标配置、回调、合法 IP 或玩家会话时在出站请求之前报错', async () => {
  const { tes: notReady, calls } = fixture({env:{}});
  assert.deepEqual([notReady.configured,notReady.ready],[false,false]);
  await assert.rejects(notReady.open(game, first,null,client), {code:'TES_NOT_READY'});
  assert.equal(calls.length,0);
  assert.equal(createTes({}, {env}).ready,false);
  const noIp = fixture();
  await assert.rejects(noIp.tes.open(game, first),{code:'TES_CLIENT_IP'});
  assert.equal(noIp.issues.length,0);
  const badToken = fixture({sessions:{issue:()=>({token:'fixture'}),close(){}}});
  await assert.rejects(badToken.tes.open(game,first,null,client),{code:'TES_NOT_READY'});
  assert.equal(badToken.calls.length,0);
  for (const apiUrl of ['http://api.mmga1.com', 'https://proxy.example', 'https://api.mmga1.com/other', 'https://bad@api.mmga1.com/api']) {
    assert.throws(()=>fixture({config:{apiUrl}}),{code:'TES_CONFIG'});
  }
});

test('重连原窗先核对钱包，过期后停止返回缓存的游戏入口', async t=>{
  const ledger=temporaryWallet(t);
  const sessions=ledger.open();
  const {tes,calls}=fixture({sessions});
  const opened=await tes.open(game,first,null,client);
  assert.deepEqual(await tes.open(game,first,opened,client),opened);
  const db=new DatabaseSync(join(ledger.stateDir,'tes-test-wallet.sqlite'));
  try {
    db.prepare('UPDATE wallets SET expires_at=0 WHERE window_id=?').run(first);
  } finally {db.close();}
  await assert.rejects(tes.open(game,first,opened,client),{code:'TES_WINDOW_EXPIRED'});
  assert.equal(calls.length,1);
});

test('一枚商户会话不跨窗，关闭后该通道内仍拒绝再次使用', async () => {
  const { tes,calls,closed } = fixture({config:{ip:'::1'}});
  const data=await tes.open(game,first);
  await assert.rejects(tes.open(game,second),{code:'TES_SESSION_IN_USE',retryable:false});
  tes.close(first,data);
  assert.deepEqual(closed,[first]);
  await assert.rejects(tes.open(game,first,data),{code:'TES_WINDOW_EXPIRED'});
  await assert.rejects(tes.open(game,second),{code:'TES_SESSION_IN_USE'});
  assert.equal(calls.length,1);
});

test('商户账本已存在而工作台失去内存启动地址时停止重发', async () => {
  const known = fixture({ sessions: { issue() { return { token, existing: true }; }, close() {} } });
  await assert.rejects(known.tes.open(game,first,null,client),{code:'TES_LAUNCH_UNKNOWN',retryable:false});
  assert.equal(known.calls.length,0);
});

test('模拟厂商接收的令牌可由实际本地回调验签；重启后仍保护原会话', async t => {
  const sessions = temporaryWallet(t).open();
  const sent = fixture({sessions});
  await sent.tes.open(game,first,null,client);
  const upstream = JSON.parse(sent.calls[0].init.body);
  const verified = sessions.handle('/api/VerifySession',upstream);
  assert.equal(verified.code,0);
  assert.equal(verified.data.balance_amount,25);
  assert.equal(verified.data.currency,'USD');
  const wallet = { operator_token: env.FP_OPERATOR_TOKEN, secret_key: env.FP_SECRET_KEY, player_name: verified.data.player_name };
  const settlement = sessions.handle('/api/CashTransferInOut', {...wallet, game_id:game,bet_id:'fixture-bet',
    parent_bet_id:'fixture-round',bet_amount:5,win_amount:0,transfer_amount:-5,updated_time:Date.now()});
  assert.equal(settlement.data.balance_amount,20);
  await sent.tes.renew(game,first,'3'.repeat(32),client);
  assert.equal(sent.calls.length,2);
  const renewedUpstream = JSON.parse(sent.calls[1].init.body);
  assert.equal(renewedUpstream.operator_player_session,upstream.operator_player_session);
  const after = sessions.handle('/api/VerifySession',renewedUpstream);
  assert.equal(after.data.player_name,verified.data.player_name);
  assert.equal(after.data.balance_amount,20);
  sessions.dispose();
  const reopened = fixture({sessions});
  await assert.rejects(reopened.tes.open(game,first,null,client),{code:'TES_LAUNCH_UNKNOWN'});
  assert.equal(reopened.calls.length,0);
  reopened.tes.close(first);
  assert.notEqual(sessions.handle('/api/VerifySession',upstream).code,0);
});

test('明确拒绝在刷新与进程重启后保留原码和安全原因，关闭后改开新窗可重新申请', async t => {
  const ledger = temporaryWallet(t);
  const sessions = ledger.open();
  const rejected = fixture({ sessions, reply:() => Response.json({code:9000, msg:'api whitelist error'}) });
  const expected = { code:'TES_REJECTED', category:'api_whitelist', vendorCode:9000, retryable:false,
    message:'TES 拒绝启动游戏，返回代码 9000。厂商报告 API 白名单校验失败。如需再次向厂商申请，请关闭本窗后重新打开。' };
  await assert.rejects(rejected.tes.open(game, first, null, client), expected);
  await assert.rejects(rejected.tes.open(game, first, null, client), expected);
  assert.equal(rejected.calls.length, 1);
  sessions.dispose();
  const restored = fixture({sessions:ledger.open()});
  await assert.rejects(restored.tes.open(game, first, null, client), expected);
  assert.equal(restored.calls.length, 0);
  restored.tes.close(first);
  assert.equal((await restored.tes.open(game, second, null, client)).url, entryUrl);
  assert.equal(restored.calls.length, 1);
  const db = new DatabaseSync(join(ledger.stateDir,'tes-test-wallet.sqlite'), { readOnly:true });
  try {
    const rows = db.prepare('SELECT * FROM launch_rejections').all();
    assert.deepEqual(rows.map(row => ({...row})), [{ window_id:first, vendor_code:9000, category:'api_whitelist' }]);
  } finally { db.close(); }
});

test('未知启动响应与成功后的换址拒绝均不留下初次拒绝记录，也不触发跨进程重发', async t => {
  const ledger = temporaryWallet(t);
  const firstServer = fixture({ sessions:ledger.open(), reply:count => {
    if (count === 1) throw new Error('响应丢失');
    return count === 2 ? success() : Response.json({code:9000, msg:'api whitelist error'});
  } });
  await assert.rejects(firstServer.tes.open(game, first, null, client), {code:'TES_LAUNCH_UNKNOWN'});
  const signed = await firstServer.tes.open(game, second, null, client);
  await assert.rejects(firstServer.tes.renew(game, second, '4'.repeat(32), client), {code:'TES_REJECTED'});
  assert.equal((await firstServer.tes.open(game, second, signed)).url, entryUrl);
  const nextServer = fixture({sessions:ledger.open()});
  for (const window of [first, second]) {
    await assert.rejects(nextServer.tes.open(game, window, null, client), {code:'TES_LAUNCH_UNKNOWN',retryable:false});
  }
  assert.equal(nextServer.calls.length, 0);
});

test('手动签发只在现有会话内执行，相同请求合并；并发和冷却中的其他请求被拒绝', async () => {
  let clock=10_000, release;
  const { tes,calls } = fixture({now:()=>clock,reply:count => count===2 ?
    new Promise(resolve=>{release=resolve;}) :
    Response.json({code:0,data:entryUrl+'&v='+count})});
  const op='3'.repeat(32), busyOp='4'.repeat(32), cooldownOp='5'.repeat(32);
  await assert.rejects(tes.renew(game,first,op,client),{code:'TES_WINDOW_EXPIRED'});
  const original=await tes.open(game,first,null,client);
  await assert.rejects(tes.renew('wrong',first,op,client),{code:'TES_WINDOW_EXPIRED'});
  await assert.rejects(tes.renew(game,first,'bogus',client),{code:'TES_INVALID_OPERATION'});
  const pending=tes.renew(game,first,op,client);
  const duplicate=tes.renew(game,first,op,client);
  await assert.rejects(tes.renew(game,first,busyOp,client),{code:'TES_RENEW_BUSY',retryable:false});
  assert.equal(calls.length,2);
  assert.equal((await tes.open(game,first,original)).url,original.url);
  release(Response.json({code:0,data:entryUrl+'&v=2'}));
  const signed=await pending;
  assert.equal((await duplicate).url,signed.url);
  assert.notEqual(signed.url,original.url);
  assert.equal((await tes.open(game,first,original)).url,signed.url);
  assert.equal((await tes.renew(game,first,op,client)).url,signed.url);
  await assert.rejects(tes.renew(game,first,cooldownOp,client),{code:'TES_RENEW_COOLDOWN',retryable:false});
  clock+=5000;
  await assert.rejects(tes.renew(game,first,busyOp,client),{code:'TES_RENEW_BUSY'});
  await assert.rejects(tes.renew(game,first,cooldownOp,client),{code:'TES_RENEW_COOLDOWN'});
  const newer=await tes.renew(game,first,'6'.repeat(32),client);
  assert.notEqual(newer.url,signed.url);
  assert.equal((await tes.renew(game,first,op,client)).url,signed.url);
  assert.equal((await tes.open(game,first,original)).url,newer.url);
  assert.equal(calls.length,3);
  assert.equal(new Set(calls.map(call=>JSON.parse(call.init.body).operator_player_session)).size,1);
});

test('重新签发响应丢失后仍可打开原地址，同一个动作不再发起厂商请求',async () => {
  let clock=10_000;
  const {tes,calls}=fixture({now:()=>clock,reply:count=>{
    if(count===2) throw new Error('synthetic network loss');
    return Response.json({code:0,data:entryUrl+'&v='+count});
  }});
  const original=await tes.open(game,first,null,client);
  const op='7'.repeat(32);
  await assert.rejects(tes.renew(game,first,op,client),{code:'TES_RENEW_UNKNOWN',retryable:false});
  clock+=5000;
  await assert.rejects(tes.renew(game,first,op,client),{code:'TES_RENEW_UNKNOWN',retryable:false});
  assert.equal((await tes.open(game,first,original)).url,original.url);
  assert.equal(calls.length,2);
  assert.notEqual((await tes.renew(game,first,'8'.repeat(32),client)).url,original.url);
});

test('已过期、重新分配或令牌指纹变化的本地会话不能重新签发；关闭期间不交付迟到的地址',async () => {
  for(const value of [new Error('expired'),{token,existing:false},{token:'b'.repeat(32),existing:true}]) {
    let issued=false;
    const {tes,calls}=fixture({sessions:{issue() {
      if (!issued) {issued=true;return {token,existing:false};}
      if(value instanceof Error) throw value;
      return value;
    },close(){}}});
    await tes.open(game,first,null,client);
    await assert.rejects(tes.renew(game,first,'9'.repeat(32),client),{code:'TES_WINDOW_EXPIRED'});
    assert.equal(calls.length,1);
  }
  let release;
  const {tes}=fixture({reply:count=>count===1?success():new Promise(resolve=>{release=resolve;})});
  await tes.open(game,first,null,client);
  const pending=tes.renew(game,first,'9'.repeat(32),client);
  tes.close(first);
  release(success());
  await assert.rejects(pending,{code:'TES_WINDOW_EXPIRED'});
});

test('响应丢失、超限、不安全地址和跳转均停在原窗口，手动重试也不重复发起', async () => {
  for (const reply of [
    () => { throw new Error('private failure'); },
    () => new Response('internal diagnostic',{status:502}),
    () => new Response('',{status:302,headers:{Location:'https://redirect.example/'}}),
    () => new Response('broken'),
    () => new Response('x'.repeat(70 * 1024)),
    () => Response.json({code:0,data:'http://wrong.example'}),
    () => Response.json({code:0,data:'https://secret@tes-demo.example/launch'}),
    () => Response.json({code:0,data:'https://unlisted.example'}),
  ]) {
    const { tes, calls } = fixture({config:{origins:['https://tes-demo.example']},reply});
    for (let i=0;i<2;i++) {
      await assert.rejects(tes.open(game,first,null,client),{code:'TES_LAUNCH_UNKNOWN',retryable:false});
    }
    await assert.rejects(tes.open(game,second,null,client),{code:'TES_SESSION_IN_USE'});
    assert.equal(calls.length,1);
  }
});

test('明确的业务拒绝只公开数值结果码；关闭排队中的窗口不再交付旧地址', async () => {
  const failed = fixture({reply:()=>Response.json({code:123, msg:'credential or server details'})});
  await assert.rejects(failed.tes.open(game,first,null,client),{
    code:'TES_REJECTED',retryable:false,message:'TES 拒绝启动游戏，返回代码 123。如需再次向厂商申请，请关闭本窗后重新打开。',
  });
  let release;
  const pending = fixture({reply:()=>new Promise(resolve=>{release=resolve;})});
  const started = pending.tes.open(game,first,null,client);
  pending.tes.close(first);
  release(success());
  await assert.rejects(started,{code:'TES_WINDOW_EXPIRED'});
  assert.equal(pending.calls.length,1);
});

test('业务码相同时仅依厂商文字分类并省略原文、密钥、地址和玩家标识', async () => {
  for (const [msg,category] of [
    ['Caller IP 192.0.2.9 is not whitelisted.', 'source_ip'],
    ['商户余额不足，账号 0123456789', 'merchant_balance'],
    ['api whitelist error', 'api_whitelist'],
    ['  Api WHITELIST Error\t', 'api_whitelist'],
    ['API maintenance error', 'unspecified'],
    ['VerifySession callback timed out at https://merchant.example/private', 'callback'],
    ['operator_token is invalid: privatevalue', 'credentials'],
    ['Invalid operator_player_session privatevalue', 'player_session'],
    ['Unknown error, contact support', 'unspecified'],
    [null, 'unspecified'],
  ]) {
    const {tes}=fixture({reply:()=>Response.json({code:9000,msg},{status:400})});
    await assert.rejects(tes.open(game,first,null,client), error => {
      assert.equal(error.category,category);
      assert.equal(error.vendorCode,9000);
      assert.equal(error.retryable,false);
      assert.doesNotMatch(error.message,/192\.0|0123456789|private|https?:|contact support/);
      return true;
    });
  }
});
