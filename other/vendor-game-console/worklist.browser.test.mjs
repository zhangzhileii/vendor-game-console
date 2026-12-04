import assert from 'node:assert/strict';
import { execFile, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { existsSync, mkdtempSync, readFileSync, rmdirSync, unlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { createConsole } from './server.mjs';
import { createGameLogos } from './game-logos.mjs';

const exec = promisify(execFile);
const packagedPython = process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python';
const localPython = fileURLToPath(new URL('./' + packagedPython, import.meta.url));
const catalog = JSON.parse(readFileSync(new URL('./tes-catalog.json', import.meta.url), 'utf8')).games;

function browserPython(t) {
  const python = process.env.FP_TEST_PYTHON || (existsSync(localPython) ? localPython : 'python');
  const check = spawnSync(python, ['-c', 'from playwright.async_api import async_playwright'], {windowsHide:true});
  if (check.status !== 0 && !process.env.FP_TEST_PYTHON) {
    t.skip('需要安装 Playwright 和 Chromium，可用 FP_TEST_PYTHON 指定解释器。');
    return null;
  }
  assert.equal(check.status, 0);
  return python;
}

test('转换页实时更新，逐项跳过或结束，并在刷新后恢复待处理条件', {timeout:45000}, async t => {
  const python=browserPython(t);
  if (!python) return;
  const script=fileURLToPath(new URL('./browser-tests/conversion_decisions.py',import.meta.url));
  await exec(python,[script],{windowsHide:true,timeout:40000,env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});
});

test('Chromium 验证厂牌目录、逐游戏状态、十窗队列、封面与移动布局', {timeout: 120000}, async t => {
  const python=browserPython(t);
  if (!python) return;
  // 1×1 Adam7 测试封面。临时索引里其余游戏均缺图，用于验证占位与交互。
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAAHncGNIAAAADElEQVR4nGNgaPgPAAIDAYAkYfWXAAAAAElFTkSuQmCC','base64');
  const hash = createHash('sha256').update(png).digest('hex');
  const logoDir = mkdtempSync(join(tmpdir(),'fp-worklist-logo-'));
  const pngPath = join(logoDir, hash+'.png');
  const indexPath = join(logoDir,'index.json');
  writeFileSync(pngPath,png);
  writeFileSync(indexPath,JSON.stringify({version:1,games:{'tes-108':{sha256:hash,bytes:png.length}}}));
  t.after(()=>{unlinkSync(indexPath);unlinkSync(pngPath);rmdirSync(logoDir);});
  const launches = [];
  const origin = 'https://worklist-fixture.invalid';
  const tes = {
    ready: true,
    async open(gameId, windowId, previous) {
      if (previous) return previous;
      launches.push({gameId, windowId});
      return {url:origin+'/play/'+gameId+'/'+windowId, origins:[origin], recovery:'reopen', signals:false};
    },
    async close() {},
  };
  const server = createConsole({requireDeviceAccount:false,catalog, tes, logos:createGameLogos(logoDir),
    captureWorker:{request:async ()=>{throw Error('本测试应调用浏览器里的隔离录制绑定。');},close:async ()=>{}},
    readCaptureGames:async () => [
    {game_id:'tes-108', file_count:9, session_count:2, available:true, downloadable:true, windows:[], errors:[]},
  ]});
  const listening = once(server, 'listening');
  server.listen(0, '127.0.0.1');
  await listening;
  t.after(async () => {
    const closed = once(server, 'close');
    server.close();
    server.closeAllConnections();
    await closed;
  });

  const script = fileURLToPath(new URL('./browser-tests/worklist.py', import.meta.url));
  const ui = 'http://127.0.0.1:'+server.address().port;
  const result = await exec(python, [script,ui], {windowsHide:true, timeout:105000,
    env:{...process.env, PYTHONDONTWRITEBYTECODE:'1', PYTHONUTF8:'1'}});
  const observed = JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1));
  assert.equal(observed.brands, new Set(catalog.map(row=>row.brand)).size);
  assert.equal(observed.pg, catalog.filter(row=>row.brand==='PG').length);
  assert.equal(observed.peakWindows, 10);
  assert.equal(new Set(launches.map(row=>row.windowId)).size, launches.length);
  t.diagnostic(JSON.stringify(observed));
});

test('普通工作台通过本项目 worker 录制同款与不同款，逐窗和整页关闭后正确归集', {timeout:90000}, async t => {
  const python=browserPython(t);
  if (!python) return;
  const script=fileURLToPath(new URL('./browser-tests/capture_lifecycle.py',import.meta.url));
  await exec(python,[script,process.execPath],{windowsHide:true,timeout:80000,
    env:{...process.env,PYTHONDONTWRITEBYTECODE:'1',PYTHONUTF8:'1'}});
});

test('旧工作台窗口刷新后由用户接续，丢失回执后重试仍只录制一个新窗', {timeout:90000}, async t => {
  const python=browserPython(t);
  if (!python) return;
  const script=fileURLToPath(new URL('./browser-tests/capture_lifecycle.py',import.meta.url));
  await exec(python,[script,process.execPath,'--legacy-window'],{windowsHide:true,timeout:80000,
    env:{...process.env,PYTHONDONTWRITEBYTECODE:'1',PYTHONUTF8:'1'}});
});

test('录制器允许浏览器复用静态资源，同一素材一次下载可归入两个窗口', {timeout:30000}, async t=>{
  const python=browserPython(t);
  if (!python) return;
  const script=fileURLToPath(new URL('./browser-tests/warm_capture.py',import.meta.url));
  await exec(python,[script],{windowsHide:true,timeout:25000,env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});
});

test('上下两排 PG 画布按下时主动聚焦，自动 Spin 保留工作台滚动位置和人工焦点', {timeout:30000}, async t=>{
  const python=browserPython(t);
  if (!python) return;
  const script=fileURLToPath(new URL('./browser-tests/canvas_focus.py',import.meta.url));
  await exec(python,[script],{windowsHide:true,timeout:25000,env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});
});

test('PG 未识别 Spin 时，仅同窗当前文档的成功 GameInfo 与已加载的可见转轴能确认就绪', {timeout:30000}, async t => {
  const python=browserPython(t);
  if (!python) return;
  const script=fileURLToPath(new URL('./browser-tests/gameinfo_ready.py',import.meta.url));
  await exec(python,[script],{windowsHide:true,timeout:25000,
    env:{...process.env,PYTHONDONTWRITEBYTECODE:'1',PYTHONUTF8:'1'}});
});

test('五个游戏窗和 iframe 统一沿用首窗高度，按游戏比例调宽并兼容刷新和旧会话', {timeout:45000}, async t=>{
  const python=browserPython(t);
  if (!python) return;
  const server=createConsole({requireDeviceAccount:false,catalog:[],tes:{ready:false},readCaptureGames:async()=>[],
    captureWorker:{request:async()=>{throw Error('窗格尺寸测试只使用本机自检。');},close:async()=>{}}});
  const listening=once(server,'listening');
  server.listen(0,'127.0.0.1');
  await listening;
  t.after(async()=>{
    const done=once(server,'close');
    server.close();
    server.closeAllConnections();
    await done;
  });
  const script=fileURLToPath(new URL('./browser-tests/window_sizes.py',import.meta.url));
  const {stdout}=await exec(python,[script,'http://127.0.0.1:'+server.address().port],{
    windowsHide:true,timeout:40000,env:{...process.env,PYTHONDONTWRITEBYTECODE:'1',PYTHONUTF8:'1'}});
  t.diagnostic(stdout.trim());
});
