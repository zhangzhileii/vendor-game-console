import assert from 'node:assert/strict';
import { execFile, spawnSync } from 'node:child_process';
import { once } from 'node:events';
import { existsSync, mkdtempSync, readFileSync, rmdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import {createVendorConnection} from './vendor-connection.mjs';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { createCallbacks } from './callbacks.mjs';
import { createCallbackServer, createConsole } from './server.mjs';
import { createTes } from './tes.mjs';

const exec = promisify(execFile);
const capturePython = process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python';
const existingPython = fileURLToPath(new URL('./' + capturePython, import.meta.url));

async function listen(t, server) {
  const ready = once(server, 'listening');
  server.listen(0, '127.0.0.1');
  await ready;
  t.after(async () => {
    const closed = once(server, 'close');
    server.close();
    server.closeAllConnections();
    await closed;
  });
  return 'http://127.0.0.1:' + server.address().port;
}

async function browserFixture(t, automation=false, timeout=80000, rejectedGame=null,brand='测试厂牌',extraGame=null) {
  const python = process.env.FP_TEST_PYTHON || (existsSync(existingPython) ? existingPython : 'python');
  const check = spawnSync(python, ['-c', 'from playwright.async_api import async_playwright'], { windowsHide: true });
  if (check.status !== 0 && !process.env.FP_TEST_PYTHON) {
    t.skip('浏览器回归需要安装 Playwright 的 Python 环境和 Chromium，可用 FP_TEST_PYTHON 指定解释器。');
    return null;
  }
  assert.equal(check.status, 0, 'FP_TEST_PYTHON 需要能导入 playwright.async_api');

  const stateDir = mkdtempSync(join(tmpdir(), 'fp-spin-recovery-'));
  const archiveRoot = automation ? mkdtempSync(join(tmpdir(),'fp-spin-archives-')) : null;
  const auth = { operator_token: 'test-merchant', secret_key: 'test-only-secret' };
  const callbackLink={state:'unchecked',kind:'fixed',base:'https://callbacks.qa.invalid'};
  const vendorConnection=createVendorConnection({link:{inspect:()=>callbackLink,connect:async()=>({...callbackLink,state:'ready'})},
    observeAddress:async()=>''});
  const wallets = createCallbacks({ stateDir, operatorToken: auth.operator_token, secretKey: auth.secret_key,
    currency: 'USD', initialBalance: 100 },{onAuthenticatedCallback:vendorConnection.verified});
  t.after(() => {
    wallets.dispose();
    for (const suffix of ['', '-shm', '-wal']) rmSync(join(stateDir, 'tes-test-wallet.sqlite' + suffix), {force:true});
    rmdirSync(stateDir);
  });
  const launches = [];
  const transfers = [];
  const tes = createTes({}, { sessions: wallets,onSigning:vendorConnection.signed,
    env: { FP_OPERATOR_TOKEN: auth.operator_token, FP_SECRET_KEY: auth.secret_key },
    fetchImpl: async (url, init) => {
      assert.equal(url, 'https://api.mmga1.com/api/gameUrl');
      const body = JSON.parse(init.body);
      if (rejectedGame && body.game_id === rejectedGame) return Response.json({code:9000,msg:'API whitelist error'});
      assert.ok(body.game_id==='108' || extraGame && body.game_id===extraGame);
      const verified = wallets.handle('/api/VerifySession', body);
      assert.equal(verified.code, 0);
      const player = verified.data.player_name;
      launches.push({player, token:body.operator_player_session});
      const generation = launches.filter(row => row.player === player).length;
      const entry=brand==='PP' ? '/pp/v1/fixture/gs2c/html5Game.do' : '/play';
      return Response.json({ code:0, data:`https://game.qa.invalid${entry}?player=${player}&generation=${generation}` });
    },
  });
  const catalog = [{externalId:'108',name:'模拟游戏',brand}];
  if (extraGame) catalog.push({externalId:extraGame,name:'第二款模拟游戏',brand});
  if (rejectedGame) catalog.push({externalId:rejectedGame,name:'签发被拒的游戏',brand:'测试厂牌'});
  const ui = await listen(t, createConsole({ catalog,vendorConnection,
    tes, readRounds:wallets.confirmedSpinRounds, withUnsettledRejection:wallets.withUnsettledRejection, ...(automation ? {recorderOptions:{python,env:{FP_CAPTURE_ROOT:archiveRoot}},
      conversionOptions:{completedDir:join(archiveRoot,'.test-products'),workDir:join(archiveRoot,'.test-conversions')},
      readCaptureGames:async () => {
        const live = join(archiveRoot,'.fixture-games.json');
        return existsSync(live) ? JSON.parse(readFileSync(live,'utf8')) : [];
      }} : {readCaptureGames:async () => [],captureWorker:{
      request:async ()=>{throw Error('本测试应调用浏览器里的隔离录制绑定。');},close:async ()=>{},
    }})}));
  const callback = await listen(t, createCallbackServer({ handle(path, body) {
    if (path.endsWith('/cashTransferInOut')) transfers.push(body.player_name);
    return wallets.handle(path, body);
  } }));
  if (archiveRoot) t.after(()=>rmSync(archiveRoot,{recursive:true,force:true}));
  return { wallets, auth, launches, transfers, run(file,...args) {
    const script = fileURLToPath(new URL('./browser-tests/' + file, import.meta.url));
    return exec(python, [script, ui, callback,...args], { windowsHide:true, timeout, encoding:'utf8',
      env: {...process.env, ...(archiveRoot ? {FP_CAPTURE_ROOT:archiveRoot} : {}), PYTHONDONTWRITEBYTECODE:'1', PYTHONUTF8:'1'} });
  } };
}

test('商户管理面板筛选、保存、刷新、冲突和断线保护', {timeout:60000}, async t=>{
  const fixture=await browserFixture(t,false,45000,'123');
  if (!fixture) return;
  await fixture.run('merchant_panel.py');
  assert.equal(fixture.launches.length,0);
  assert.equal(fixture.transfers.length,0);
});

test('工作台连接按钮验证厂商签发和认证回调，拒绝后更新状态，不产生游戏窗口或投注', {timeout:60000}, async t=>{
  const fixture=await browserFixture(t,false,45000,'123');
  if (!fixture) return;
  await fixture.run('vendor_connection.py');
  assert.equal(fixture.launches.length,1);
  assert.equal(fixture.transfers.length,0);
});

test('Chromium 双窗单次 Spin 丢失响应、局内网络错误和会话过期均自动恢复，原钱包仅结算一次', { timeout: 90000 }, async t => {
  const fixture = await browserFixture(t);
  if (!fixture) return;
  const {wallets, auth, launches, transfers} = fixture;
  const result = await fixture.run('spin_recovery.py');
  const { affected, sibling } = JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1));
  assert.notEqual(affected, sibling);
  assert.deepEqual(transfers, [affected], '结算成功但响应丢失的 Spin 不得重发');
  const affectedLaunches = launches.filter(row => row.player === affected);
  assert.equal(affectedLaunches.length, 3, '首次签发和两次局内明确异常触发的换址');
  assert.equal(new Set(affectedLaunches.map(row => row.token)).size, 1);
  assert.equal(launches.filter(row => row.player === sibling).length, 1);
  assert.equal(launches.length, 4);
  for (const [player, expected] of [[affected, 99], [sibling, 100]]) {
    assert.equal(wallets.handle('/api/CashGet', {...auth,player_name:player}).data.balance_amount, expected);
  }
  assert.equal(wallets.handle('/api/VerifySession', {...auth,operator_player_session:affectedLaunches[0].token}).code, 1300);
  const siblingLaunch = launches.find(row => row.player === sibling);
  assert.equal(wallets.handle('/api/VerifySession', {...auth,operator_player_session:siblingLaunch.token}).code, 0);
});

test('奖励恢复与会话过期先后颠倒时均复用原会话，结清后允许重新签发', {timeout:90000}, async t=>{
  const fixture=await browserFixture(t);
  if (!fixture) return;
  await fixture.run('spin_recovery.py','--reward-session');
  assert.equal(fixture.launches.length,2);
  assert.deepEqual(fixture.launches[0],fixture.launches[1]);
  assert.equal(fixture.transfers.length,0);
});

test('Chromium 同款一窗和十窗分别累积到唯一 ZIP，并保留原单窗静态、HTTP 和 WebSocket 证据', { timeout:90000 }, async t => {
  const fixture = await browserFixture(t);
  if (!fixture) return;
  const run = await fixture.run('archive_parity.py');
  const evidence = JSON.parse(run.stdout.trim().split(/\r?\n/).at(-1));
  assert.equal(evidence.managedArchives, 2);
  assert.equal(evidence.sourceWindows, 11);
  assert.equal(evidence.simultaneousWindows, 10);
  t.diagnostic(`旧单窗基线 ${evidence.legacyRows} 条 HTTP 记录，两组共 ${evidence.sourceWindows} 个来源窗口，各自归并到一个游戏 ZIP。`);
  assert.equal(fixture.launches.length, 11);
  assert.equal(new Set(fixture.launches.map(row => row.player)).size, 11);
  assert.equal(fixture.transfers.length, 0);
});

for (const quantity of [1,2,10]) {
  test(`原生自动 Spin 在 ${quantity} 窗独立处理弹窗、等待钱包回执、达到目标并保存原件`, {timeout:90000}, async t=>{
    const fixture = await browserFixture(t,true);
    if (!fixture) return;
    const result = await fixture.run('automatic_spin.py',String(quantity));
    const evidence = JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1));
    assert.deepEqual(evidence.confirmed,Array(quantity).fill(2));
    assert.equal(evidence.archived,quantity);
    assert.equal(fixture.launches.length,quantity);
    assert.equal(fixture.transfers.length,quantity*4,'每局的重复回执应各自幂等');
  });
}

test('20 秒无进展后，第 21 秒的钱包回执只确认一次', {timeout:90000},async t=>{
  const fixture=await browserFixture(t,true);
  if (!fixture) return;
  const result=await fixture.run('spin_watchdog.py','--late21');
  assert.deepEqual(JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1)),{requests:1,confirmed:1});
  assert.equal(fixture.transfers.length,1);
});

test('界面设置 6 秒和 1 次刷新时核对迟到回执，运行中改为 2 秒和 0 次后原窗留存', {timeout:90000}, async t=>{
  const fixture = await browserFixture(t,true,80000,null,'测试厂牌','123');
  if (!fixture) return;
  const result = await fixture.run('spin_watchdog.py');
  const evidence = JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1));
  assert.deepEqual(evidence,{spins:{rejected:1,late:1},refreshes:3,zeroRetryVisits:1,saved:1});
  assert.equal(fixture.launches.length,4);
  assert.equal(new Set(fixture.launches.map(row=>row.player)).size,4);
  assert.equal(fixture.transfers.length,1);
});

test('原版明确拒绝的 Spin 仅在重连确认上局、核对本窗钱包后继续', {timeout:90000},async t=>{
  const fixture=await browserFixture(t,true);
  if (!fixture) return;
  const result=await fixture.run('spin_watchdog.py','--rejected-round');
  assert.deepEqual(JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1)),{visits:2,requests:3,paid:2});
  assert.equal(fixture.transfers.length,2);
});

test('3033 无局号拒注后，用同窗最后一笔已结算回执与恢复余额核对后继续', {timeout:90000},async t=>{
  const fixture=await browserFixture(t,true);
  if (!fixture) return;
  const result=await fixture.run('spin_watchdog.py','--declined');
  assert.deepEqual(JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1)),{visits:2,requests:3,paid:2});
  assert.equal(fixture.transfers.length,2);
});

test('并发一窗时，首次厂商签发明确拒绝自动关窗，下一款达标自动保存', {timeout:60000}, async t=>{
  const fixture = await browserFixture(t,true,50000,'123');
  if (!fixture) return;
  const result = await fixture.run('spin_watchdog.py','--setup-failure');
  assert.deepEqual(JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1)),{failed:1,archived:1,confirmed:1});
  assert.equal(fixture.launches.length,1);
  assert.equal(fixture.transfers.length,1);
});

test('按游戏条件收集的窗口到上限仍缺菜单，保存原件、释放窗口且仅结算一次', {timeout:60000}, async t=>{
  const fixture = await browserFixture(t,true,50000);
  if (!fixture) return;
  const result = await fixture.run('spin_watchdog.py','--dynamic-limit');
  assert.deepEqual(JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1)),{spins:1,archived:1,failed:1});
  assert.equal(fixture.transfers.length,1);
});

test('缺初始化只补录一次，补录后出现 nmk 则保存原包并显示待适配，全程零投注', {timeout:85000},async t=>{
  const fixture=await browserFixture(t,true,75000,null,'PG');
  if (!fixture) return;
  await fixture.run('spin_watchdog.py','--evidence-routing');
  assert.equal(fixture.transfers.length,0);
});

test('PP 桌面启动资源缺失切到原版移动端，两端缺失则留窗，手动重试沿用同一钱包', {timeout:65000}, async t=>{
  const fixture=await browserFixture(t,true,55000,null,'PP');
  if (!fixture) return;
  await fixture.run('spin_watchdog.py','--pp-mobile');
  assert.equal(fixture.launches.length,1);
  assert.equal(fixture.transfers.length,1);
});

test('十窗前两窗导航一直未返回，后八窗先完成，原两窗返回后各自结算一次', {timeout:115000}, async t=>{
  const fixture=await browserFixture(t,true,105000);
  if (!fixture) return;
  const result=await fixture.run('spin_watchdog.py','--load-queue');
  assert.deepEqual(JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1)),{early:8,finished:10});
  assert.equal(fixture.launches.length,10);
  assert.equal(fixture.transfers.length,10);
});

test('厂商中转页始终没有打开原游戏时，按配置恢复一次后保留原窗', {timeout:65000},async t=>{
  const fixture=await browserFixture(t,true,60000);
  if(!fixture)return;
  const result=await fixture.run('spin_watchdog.py','--gateway-only');
  assert.deepEqual(JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1)),{visits:2,spins:0,retained:1});
  assert.equal(fixture.transfers.length,0);
});

test('动态窗连续加载停滞和迟到回执跨过刷新上限，保留原窗等候迟到回执', {timeout:100000}, async t=>{
  const fixture=await browserFixture(t,true,90000);
  if (!fixture) return;
  const result=await fixture.run('spin_watchdog.py','--retained');
  assert.deepEqual(JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1)),{retained:1,lateConfirmed:1});
  assert.equal(fixture.transfers.length,1);
});

test('维护保存核对全组窗号，原票重试只补剩余次数', {timeout:90000}, async t=>{
  const fixture = await browserFixture(t,true);
  if (!fixture) return;
  const result = await fixture.run('resume_interrupted.py','maintenance');
  assert.deepEqual(JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1)),{paid:10,sessions:4});
  assert.equal(fixture.launches.length,4);
  assert.equal(fixture.transfers.length,10);
});

test('关闭整个录制页后在新会话一键续抓，只补各窗剩余次数并归集到四份批次', {timeout:90000}, async t=>{
  const fixture = await browserFixture(t,true);
  if (!fixture) return;
  const result = await fixture.run('resume_interrupted.py');
  assert.deepEqual(JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1)),{paid:10,sessions:4});
  assert.equal(fixture.launches.length,4);
  assert.equal(fixture.transfers.length,10);
});

test('工作台一次开窗跑满 1000 次原生 Spin，中途漏点恢复并核对钱包和抓取归档', {
  timeout:630000, skip:process.env.FP_TEST_LONG_SPIN !== '1' && '设置 FP_TEST_LONG_SPIN=1 运行千局浏览器验收',
}, async t => {
  const fixture = await browserFixture(t,true,605000);
  if (!fixture) return;
  const result = await fixture.run('automatic_spin.py','1','1000');
  const evidence = JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1));
  assert.deepEqual(evidence.confirmed,[1000]);
  assert.equal(evidence.archived,1);
  assert.equal(evidence.archivedSpins,1000);
  assert.equal(fixture.launches.length,1);
  assert.equal(fixture.transfers.length,2000);
  assert.equal(fixture.wallets.confirmedSpinRounds(evidence.windowIds[0]),1000);
  t.diagnostic('同一窗口 1000 个原生 Spin 请求、1000 个去重后的钱包回合、1000 条归档 Spin；第 501 次输入漏发后恢复。');
});
