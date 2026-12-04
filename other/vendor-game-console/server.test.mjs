import {events} from './browser-tests/panel-events.mjs';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdtempSync, rmSync } from 'node:fs';
import { request } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { createCallbacks } from './callbacks.mjs';
import { createTes } from './tes.mjs';
import { createCallbackServer, createConsole } from './server.mjs';

const gameId = 'tes-FP-001';
const row = { externalId: 'FP-001', name: '测试游戏', brand: '测试厂牌' };
const entry = 'https://test-game.example/play?ticket=test-only';
const credentials = { operator_token: 'fixture-test-merchant', secret_key: 'fixture-secret' };
const windowId = n => n.toString(16).padStart(32, '0');
const route = (n, action) => '/api/windows/' + windowId(n) + (action ? '/' + action : '');
const callback = action => '/api/v1/callbacks/fp/' + action;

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

function http(origin, path, { method = 'GET', headers = {}, body } = {}) {
  return new Promise((resolve, reject) => {
    const req = request(origin + path, { method, agent: false, headers: {
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}), ...headers,
    } }, async res => {
      try {
        const chunks = [];
        for await (const chunk of res) chunks.push(chunk);
        const text = Buffer.concat(chunks).toString('utf8');
        const json = text && res.headers['content-type']?.startsWith('application/json') ? JSON.parse(text) : null;
        resolve({ status: res.statusCode, headers: res.headers, json });
      } catch (error) { reject(error); }
    });
    req.once('error', reject);
    req.setTimeout(6000, () => req.destroy(new Error('本机测试请求超时')));
    req.end(body === undefined ? undefined : JSON.stringify(body));
  });
}

async function browser(origin) {
  const catalog = await http(origin, '/api/catalog');
  assert.equal(catalog.status, 200);
  const cookie = catalog.headers['set-cookie'][0];
  assert.match(cookie, /HttpOnly/);
  assert.match(cookie, /SameSite=Strict/);
  const headers = { Cookie: cookie.split(';')[0], Origin: origin };
  return {
    headers, catalog: catalog.json,
    action: (n, op, body = {}) => http(origin, route(n, op), { method: 'POST', headers,
      body: { gameId, operationId: windowId(999), ...body } }),
    close: n => http(origin, route(n), { method: 'DELETE', headers }),
  };
}

async function fixture(t, overrides = {}) {
  const stateDir = mkdtempSync(join(tmpdir(), 'fp-http-wallet-'));
  const wallets = createCallbacks({ stateDir, operatorToken: credentials.operator_token,
    secretKey: credentials.secret_key, currency: 'USD', initialBalance: '10.1234' });
  t.after(() => { wallets.dispose(); rmSync(stateDir, { recursive: true, force: true }); });
  const posts = [];
  const actual = createTes({}, { sessions: wallets, env: {
    FP_OPERATOR_TOKEN: credentials.operator_token, FP_SECRET_KEY: credentials.secret_key,
    FP_HOME_PAGE_URL: 'https://local-home.example/', FP_LANGUAGE: 'en',
  }, async fetchImpl(url, init) {
    posts.push({ url, body: JSON.parse(init.body) });
    await overrides.beforeReply?.();
    return Response.json({ code: 0, msg: null, data: entry });
  } });
  const server = createConsole({requireDeviceAccount:false, catalog: [row], tes: { ...actual, ...overrides.tes } });
  const ui = await listen(t, server);
  const callbacks = await listen(t, createCallbackServer(wallets));
  return { ui, callbacks, server, actual, posts };
}

test('厂商状态读取不发起签发，连接操作核对工作台来源、游戏和操作编号',async t=>{
  const {ui,posts}=await fixture(t);
  const client=await browser(ui);
  const link='/api/vendor-connection';
  assert.equal((await http(ui,link)).status,403);
  assert.equal((await http(ui,link,{headers:client.headers})).status,200);
  const valid={gameId,operationId:windowId(1)};
  for (const headers of [{Cookie:client.headers.Cookie},{...client.headers,Origin:'https://unrelated.example'}]) {
    assert.equal((await http(ui,link,{method:'POST',headers,body:valid})).status,403);
  }
  for (const body of [{...valid,gameId:'connection-check'},{...valid,operationId:[windowId(1)]},{...valid,host:'elsewhere'}]) {
    assert.equal((await http(ui,link,{method:'POST',headers:client.headers,body})).status,400);
  }
  assert.equal(posts.length,0);
});

function received(server, path) {
  return new Promise(resolve => {
    function check(req) {
      if (req.url !== path) return;
      server.off('request', check);
      setImmediate(resolve);
    }
    server.on('request', check);
  });
}

test('游戏总览需要工作台会话，GET 汇总及详情不会启动厂商或采集', async t => {
  const {ui,posts}=await fixture(t);
  const route='/api/analysis/games';
  assert.equal((await http(ui,route)).status,403);
  const client=await browser(ui);
  const list=await http(ui,route,{headers:client.headers});
  assert.equal(list.status,200);
  assert.equal(list.json.summary.total,1);
  assert.equal(list.json.games[0].gameId,gameId);
  const item=await http(ui,route+'?gameId='+gameId,{headers:client.headers});
  assert.equal(item.status,200);
  assert.equal(item.json.archive,null);
  assert.equal((await http(ui,route+'?gameId=not-found',{headers:client.headers})).status,404);
  assert.equal((await http(ui,route,{method:'POST',body:{},headers:client.headers})).status,405);
  assert.equal(posts.length,0);
});

test('工作台校验 Host、Origin 与工作区 cookie，两个浏览器各自操作自己的窗口', async t => {
  const f = await fixture(t);
  const a = await browser(f.ui), b = await browser(f.ui);
  assert.notEqual(a.headers.Cookie, b.headers.Cookie);
  assert.equal((await http(f.ui, '/api/catalog', { headers: { Host: 'wrong-host.invalid' } })).status, 403);
  for (const headers of [{ Origin: f.ui }, { Cookie: a.headers.Cookie }, { ...a.headers, Origin: 'https://unrelated.example' }]) {
    assert.equal((await http(f.ui, route(1, 'launch'), { method: 'POST', headers, body: { gameId } })).status, 403);
  }
  assert.equal((await a.action(1, 'launch')).status, 200);
  assert.equal((await b.action(1, 'resume')).status, 404);
  assert.equal((await b.close(1)).status, 404);
  assert.equal((await a.action(1, 'resume')).status, 200);
  assert.equal(f.posts.length, 1);
});

test('并发启动复用同一签发，重连沿用原玩家、原入口和钱包，正式回调与工作台端口隔离', async t => {
  const entered = Promise.withResolvers(), release = Promise.withResolvers();
  const f = await fixture(t, { beforeReply() { entered.resolve(); return release.promise; } });
  const a = await browser(f.ui);
  const first = a.action(1, 'launch');
  await entered.promise;
  const secondRequestReceived = received(f.server, route(1, 'launch'));
  const second = a.action(1, 'launch');
  await secondRequestReceived;
  release.resolve();
  const [left, right] = await Promise.all([first, second]);
  assert.equal(left.status, 200);
  assert.deepEqual(left.json, right.json);
  assert.deepEqual(Object.keys(left.json).sort(), ['origins', 'recovery', 'signals', 'url']);
  assert.equal(left.json.url, entry);
  assert.equal(f.posts.length, 1);
  const token = f.posts[0].body.operator_player_session;
  const send = (name, body) => http(f.callbacks, callback(name), { method: 'POST', body: { ...credentials, ...body } });
  const verification = await send('verifySession', { operator_player_session: token });
  assert.equal(verification.status, 200);
  assert.equal(verification.json.code, 0);
  const player = verification.json.data.player_name;
  assert.equal((await send('preBetDecision', { player_name: player, timestamp: Date.now(), type: 'NORMAL', bet_amount: 1 })).json.code, 0);
  assert.equal((await send('cashTransferInOut', { player_name: player, game_id: row.externalId, parent_bet_id: 'p',
    bet_id: 'r', updated_time: Date.now(), bet_amount: 1, win_amount: 0, transfer_amount: -1 })).json.data.balance_amount, 9.1234);
  assert.deepEqual((await a.action(1, 'resume')).json, left.json);
  assert.equal(f.posts.length, 1);
  assert.equal((await send('verifySession', { operator_player_session: token })).json.data.player_name, player);
  assert.equal((await send('cashGet', { player_name: player })).json.data.balance_amount, 9.1234);
  for (const url of ['/', '/app.js', '/api/catalog', route(1, 'launch')]) {
    assert.equal((await http(f.callbacks, url)).status, 404);
    assert.equal((await http(f.callbacks, url, { method: 'POST', body: {} })).status, 404);
  }
  for (const path of ['verifySession', 'preBetDecision', 'cashGet', 'cashTransferInOut']) {
    assert.equal((await http(f.ui, callback(path), { method: 'POST', headers: a.headers, body: {} })).status, 404);
    assert.equal((await http(f.callbacks, callback(path))).status, 404);
  }
  assert.equal((await a.close(1)).status, 204);
  assert.equal((await send('verifySession', { operator_player_session: token })).json.code, 1300);
});

test('并发开窗遵守工作台共享上限，关闭可补开，提高上限可开第十一窗', async t => {
  const f = await fixture(t);
  const a = await browser(f.ui), b = await browser(f.ui);
  assert.equal(a.catalog.maxWindows, 10);
  const responses = await Promise.all(Array.from({ length: 11 }, (_, i) => a.action(i + 1, 'launch')));
  assert.equal(responses.filter(r => r.status === 200).length, 10);
  assert.equal(responses.filter(r => r.status === 409).length, 1);
  assert.equal(f.posts.length, 10);
  assert.equal((await b.action(30, 'launch')).status, 409);
  const accepted = responses.findIndex(r => r.status === 200) + 1;
  assert.equal((await a.close(accepted)).status, 204);
  assert.equal((await a.action(20, 'launch')).status, 200);
  assert.equal((await http(f.ui,'/api/worklist',{method:'POST',headers:a.headers,body:{action:'maxWindows',value:11}})).status,200);
  assert.equal((await b.action(30, 'launch')).status,200);
  assert.equal((await browser(f.ui)).catalog.maxWindows,11);
});

test('采集接口校验本机来源与目录，公开回执仅含窗格编号，并允许受管页在开窗时读取队列', async t => {
  let calls = [], ui, user;
  const cmd = {action:'open',operationId:windowId(90),gameId,quantity:2};
  const ids = [windowId(1),windowId(2)];
  const captureWorker = {close:async()=>{}, async request(method, params) {
    calls.push(method);
    if (method === 'list') return {games:[{game_id:gameId,windows:[],errors:[],available:true,session_count:1,file_count:1}]};
    if (method === 'open') {
      assert.deepEqual(params,cmd);
      assert.equal((await http(ui,'/api/worklist',{headers:user.headers})).json.games[gameId].status,'success');
      return {ok:true,operationId:params.operationId,gameId,quantity:2,windowIds:ids,privateValue:'fixture-only'};
    }
    return {ok:true};
  }};
  ui = await listen(t,createConsole({requireDeviceAccount:false,catalog:[row],tes:{ready:true},captureWorker}));
  user = await browser(ui);
  const post = (route,body,headers=user.headers) => http(ui,'/api/capture/'+route,{method:'POST',headers,body});
  assert.equal((await post('open',cmd,{})).status,403);
  assert.equal((await post('open',cmd,{...user.headers,Origin:'https://other.example'})).status,403);
  assert.equal((await post('open',{...cmd,url:'https://different.example'})).status,400);
  assert.equal((await post('open',{...cmd,gameId:'connection-check'})).status,400);
  assert.equal((await post('open',{...cmd,quantity:1.5})).status,400);
  assert.equal((await post('workspace',{url:'https://invalid.example'})).status,400);
  assert.equal((await post('workspace',{gameId:'tes-unknown'})).status,400);
  assert.equal((await post('directory',{gameId:'tes-unknown'})).status,400);
  assert.deepEqual(calls,[]);
  assert.deepEqual((await http(ui,'/api/worklist',{headers:user.headers})).json.archiveGameIds,[gameId]);
  assert.deepEqual((await post('open',cmd)).json,{ok:true,operationId:cmd.operationId,gameId,quantity:2,windowIds:ids});
  assert.deepEqual((await post('workspace',{})).json,{ok:true});
  assert.deepEqual((await post('workspace',{gameId})).json,{ok:true});
  assert.deepEqual((await post('directory',{gameId})).json,{ok:true});
  assert.deepEqual(calls,['list','open','list','workspace','workspace','directory']);
  const refresh={scope:'window',windows:[{id:ids[0],batch:ids[1]}]};
  assert.equal((await post('refresh',refresh,{})).status,403);
  assert.equal((await post('refresh',refresh,{...user.headers,Origin:'https://other.example'})).status,403);
  assert.equal((await post('refresh',{...refresh,url:'https://invalid.example'})).status,400);
  assert.equal((await post('refresh',{...refresh,windows:[{id:ids[0]}]})).status,400);
  assert.equal((await post('refresh',{scope:'workspace',windows:refresh.windows.concat(refresh.windows)})).status,400);
  assert.deepEqual((await post('refresh',refresh)).json,{accepted:true,scope:'window',count:1});
  assert.equal(calls.filter(m=>m==='refresh').length,1);
  assert.equal((await http(ui,'/api/capture/status')).status,403);
  assert.deepEqual((await http(ui,'/api/capture/status',{headers:user.headers})).json,
    {activeWindows:0,games:[{gameId,name:row.name,brand:row.brand,directory:'',fileCount:1,sessionCount:1,activeWindows:0,windows:[]}]});
});

test('重启准备原子拒收新窗；签发中、待绑定窗和正在保存各自阻止退出，空闲才关闭录制器', async t => {
  const entered = Promise.withResolvers(), signed = Promise.withResolvers();
  let stopCount = 0, snapshot = {games:[],openWindowIds:[]}, onInspect;
  const ui = await listen(t,createConsole({requireDeviceAccount:false,catalog:[row],tes:{ready:true,async open() {
    entered.resolve();
    await signed.promise;
    return {url:entry,signals:false,origins:['https://test-game.example'],recovery:'reopen'};
  }},captureWorker:{
    async request(method,params) {
      if (method !== 'list') throw new Error('准备期间不得发起新的录制指令');
      assert.deepEqual(params,{inspectWindows:true});
      if (onInspect) await onInspect();
      return snapshot;
    },
    async close() { stopCount++; },
  }}));
  const a = await browser(ui);
  const post = (path,body) => http(ui,'/api/capture/'+path,{method:'POST',headers:a.headers,body});
  const prepare = () => post('prepare-restart',{});
  const launch = a.action(1,'launch');
  await entered.promise;
  assert.equal((await prepare()).status,409);
  signed.resolve();
  assert.equal((await launch).status,200);
  snapshot = {games:[],openWindowIds:[windowId(1)]};
  assert.equal((await prepare()).status,409);
  snapshot = {games:[{windows:[{state:'stopping'}]}],openWindowIds:[]};
  assert.equal((await prepare()).status,409);
  assert.equal(stopCount,0);
  snapshot = {games:[],openWindowIds:[]};
  const inspecting = Promise.withResolvers(), idle = Promise.withResolvers();
  onInspect = async () => { inspecting.resolve(); await idle.promise; };
  const check = prepare();
  await inspecting.promise;
  assert.equal((await a.action(2,'launch')).status,503);
  assert.equal((await post('open',{action:'open',operationId:windowId(222),gameId,quantity:1})).status,503);
  assert.equal((await post('workspace',{})).status,503);
  idle.resolve();
  assert.equal((await check).status,200);
  assert.equal((await prepare()).status,200);
  assert.equal(stopCount,1);
});

test('FP 工作单以原件库和活动窗口推断状态，人工覆盖和队列可跨重启', async t => {
  const stateDir = mkdtempSync(join(tmpdir(), 'fp-worklist-'));
  const ids = ['tes-1','tes-2','tes-3','tes-4'];
  const catalog = ids.map((id,i) => ({externalId:String(i+1),brand:'PG',name:id}));
  let captureRows = [
    {game_id:ids[0],open_windows:[{id:windowId(98),ready:true}],windows:[{state:'recording'}],errors:[],available:true,session_count:1,file_count:1},
    {game_id:ids[1],open_windows:[],windows:[],errors:['测试归集失败'],available:false},
    {game_id:ids[2],open_windows:[],windows:[],errors:[],available:true,session_count:1,file_count:9},
  ];
  const options = {catalog,tes:{ready:true},stateDir,async readCaptureGames() {
    if (!captureRows) throw new Error('测试抓取来源离线');
    return captureRows;
  }};
  const ui = await listen(t, createConsole({...options,requireDeviceAccount:false}));
  const cookie = (await browser(ui)).headers.Cookie;
  const tab = windowId(11), other = windowId(12);
  const call = (origin, tabId, body) => http(origin, '/api/worklist', {method:body?'POST':'GET',
    headers:{Origin:origin,Cookie:cookie,'X-Workspace-Tab':tabId}, body});
  assert.equal((await http(ui, '/api/worklist')).status,403);
  assert.equal((await http(ui, '/api/worklist',{method:'POST', headers:{Cookie:cookie,Origin:'https://wrong.example'},
    body:{action:'auto',enabled:true}})).status,403);
  let snapshot = (await call(ui, tab)).json;
  assert.deepEqual(ids.map(id=>snapshot.games[id].status), ['recording','failed','success','unseen']);
  assert.equal(snapshot.captureAvailable,true);
  assert.equal(snapshot.queue.autoEnqueue,false);
  for (const status of ['failed','unseen','success','recording',null]) {
    snapshot = (await call(ui,tab,{action:'status',gameId:ids[2],status})).json;
    const {protocol,...menus}=snapshot.games[ids[2]].conditions;
    assert.equal(protocol.observed,false);
    assert.deepEqual({...snapshot.games[ids[2]],conditions:menus},{captureComplete:false,hasCaptureHistory:true,conditions:{required:['rules','paytable'],observed:[],archived:[],historical:[],reused:[],missing:['rules','paytable']},status:status || 'success',autoStatus:'success',manualStatus:status,
      openCount:0,mountedCount:0,readyCount:0,recordingCount:0,spinCount:0,spinConfirmed:0,spinTarget:0,canComplete:false});
  }
  await call(ui,tab,{action:'status',gameId:ids[3],status:'failed'});
  captureRows[0].open_windows=[];
  captureRows[0].windows=[];
  const enqueue = {action:'enqueue',gameId:ids[0],quantity:10};
  assert.equal((await call(ui,tab,{action:'auto',enabled:true})).status,409);
  assert.equal((await call(ui,tab,{...enqueue,automatic:true})).json.queue.pending.length,0);
  await Promise.all([call(ui,tab,enqueue),call(ui,other,enqueue)]);
  snapshot = (await call(ui,tab,{action:'enqueue',gameId:ids[1],quantity:1})).json;
  assert.equal(snapshot.queue.pending.length,2);
  const [first,second]=snapshot.queue.pending;
  const removable = (await call(ui,tab,{action:'enqueue',gameId:ids[3],quantity:3})).json.queue.pending[2];
  assert.deepEqual((await call(ui,other,{action:'remove',id:removable.id})).json.queue.pending,[first,second]);
  assert.equal((await call(ui,tab,{action:'remove',id:removable.id})).status,200);
  assert.equal((await call(ui,tab,{action:'next',id:second.id})).status,409);
  for (const quantity of [0,-1,1.5]) assert.equal((await call(ui,tab,{...enqueue,quantity})).status,400);
  const next = {action:'next',id:first.id};
  const results = await Promise.all([call(ui,tab,next),call(ui,other,next)]);
  const owner = results[0].status === 200 ? tab : other;
  const outsider = owner === tab ? other : tab;
  assert.deepEqual(results.map(r=>r.status).sort(),[200,409]);
  const active = (await call(ui,owner,next)).json.queue.current;
  assert.equal(active.quantity,10);
  assert.equal(active.ownedByTab,true);
  assert.equal(new Set(active.windowIds).size,10);
  assert.ok(active.windowIds.every(id=>/^[a-f0-9]{32}$/.test(id)));
  assert.deepEqual((await call(ui,outsider)).json.queue.current.windowIds,[]);
  assert.equal((await call(ui,outsider,{action:'next',id:second.id})).status,409);
  captureRows[0].open_windows=active.windowIds.map(id=>({id,ready:true}));
  await call(ui,owner);
  captureRows = null;
  // 第二个独立 HTTP 控制台读取同一数据库，模拟重启时本地录制器还未就绪的情况。
  const nextUi = await listen(t, createConsole({...options,requireDeviceAccount:false}));
  t.after(() => rmSync(stateDir, {recursive:true, force:true}));
  snapshot = (await call(nextUi,owner)).json;
  assert.equal(snapshot.captureAvailable,false);
  assert.equal(snapshot.games[ids[2]].autoStatus,'success');
  assert.equal(snapshot.games[ids[3]].manualStatus,'failed');
  assert.deepEqual(snapshot.queue.current,active);
  assert.deepEqual(snapshot.queue.pending,[second]);
  assert.deepEqual((await call(nextUi,owner,next)).json.claimed,active);
  assert.equal((await call(nextUi,outsider,next)).status,409);
  assert.equal((await call(nextUi,owner,{action:'status',gameId:ids[3],status:'success'})).json.games[ids[3]].status,'success');
  assert.equal((await call(nextUi,owner,{action:'finish',id:first.id})).status,409);
  const offlineClaim = await call(nextUi,outsider,{action:'next',id:second.id});
  assert.equal(offlineClaim.status,503);
  assert.equal(offlineClaim.json.retryable,true);
  assert.equal(offlineClaim.json.code,'unavailable');
  snapshot = (await call(nextUi,outsider)).json;
  assert.deepEqual(snapshot.queue.pending,[second]);
  assert.deepEqual(snapshot.queue.active.map(b=>b.id),[first.id]);
  const archived=active.windowIds.map((window_id,i)=>({window_id,batch_id:windowId(90+i)}));
  captureRows = [{game_id:ids[0],available:true,errors:[],open_windows:[],windows:[],session_count:archived.length,file_count:1,
    archived_windows:archived,archived_batch_ids:archived.map(a=>a.batch_id),
    panel_evidence:events(ids[0],archived[0].window_id,archived[0].batch_id)}, {game_id:ids[1],open_windows:[],windows:[],errors:['测试归集失败'],available:false}];
  assert.equal((await call(nextUi,outsider,{action:'next',id:second.id})).json.claimed.id,second.id);
  snapshot = (await call(nextUi,owner,{action:'finish',id:first.id})).json;
  assert.equal(snapshot.queue.current.id,second.id);
  assert.equal((await call(nextUi,outsider,{action:'finish',id:second.id})).status,409);
  assert.equal(snapshot.games[ids[1]].status,'failed');
});

test('启动未返回时关窗，晚到的启动结果不能复活窗口', async t => {
  const entered = Promise.withResolvers(), release = Promise.withResolvers();
  const f = await fixture(t, { beforeReply() { entered.resolve(); return release.promise; } });
  const a = await browser(f.ui);
  const launch = a.action(1, 'launch');
  await entered.promise;
  const closeReceived = received(f.server, route(1));
  const closing = a.close(1);
  await closeReceived;
  release.resolve();
  assert.equal((await closing).status, 204);
  assert.equal((await launch).status, 410);
  assert.equal((await a.action(1, 'resume')).status, 410);
  assert.equal(f.posts.length, 1);
});

test('并发关闭只执行一次，关闭失败后可重试并保持窗口关闭', async t => {
  const entered = Promise.withResolvers(), release = Promise.withResolvers();
  let attempts = 0;
  let allowSuccess = false;
  const f = await fixture(t, { tes: { async close(id) {
    attempts++;
    if (attempts <= 2) {
      entered.resolve();
      await release.promise;
      if (!allowSuccess) throw Object.assign(new Error('模拟关闭失败'), { statusCode: 503, retryable: true });
    }
    f.actual.close(id);
  } } });
  const a = await browser(f.ui);
  assert.equal((await a.action(1, 'launch')).status, 200);
  const first = a.close(1);
  await entered.promise;
  const secondRequestReceived = received(f.server, route(1));
  const second = a.close(1);
  await secondRequestReceived;
  release.resolve();
  const replies = await Promise.all([first, second]);
  assert.deepEqual(replies.map(r => [r.status, r.json.retryable]), [[503, true], [503, true]]);
  assert.equal(attempts, 1);
  assert.equal((await a.action(1, 'resume')).status, 410);
  allowSuccess = true;
  assert.equal((await a.close(1)).status, 204);
  assert.equal((await a.close(1)).status, 204);
  assert.equal(attempts, 2);
});

test('每款游戏的问题经同源窗口上报、按游戏轮询并领取复验',async t=>{
  const {ui}=await fixture(t);
  const b=await browser(ui);
  const api='/api/game-messages';
  const read=()=>http(ui,api+'?gameId='+gameId,{headers:b.headers});
  const send=body=>http(ui,api,{method:'POST',headers:b.headers,body});
  assert.equal((await http(ui,api+'?gameId='+gameId)).status,403);
  assert.equal((await b.action(71,'launch')).status,200);
  const report={action:'report_issue',code:'recorder_stalled',detail:'首次进入后没有取得 GameInfo'};
  assert.equal((await b.action(71,'spin',report)).status,200);
  assert.equal((await b.action(71,'spin',report)).status,200);
  const m=(await read()).json.messages;
  assert.equal(m.length,1);assert.equal(m[0].occurrences,1);assert.equal(m[0].sources[0].windowId,windowId(71));
  const claim={gameId,action:'claim',worker:'巡检A',id:m[0].id};
  assert.equal((await http(ui,api,{method:'POST',headers:{...b.headers,Origin:'https://other.invalid'},body:claim})).status,403);
  const result=await send(claim);assert.equal(result.status,200);
  assert.equal((await send({...claim,action:'resolve',leaseToken:result.json.leaseToken,evidence:'复测窗口已取得 GameInfo，并核对了首局回执'})).status,200);
  assert.deepEqual((await read()).json.messages,[]);
});
