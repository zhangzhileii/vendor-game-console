import http from 'node:http';
import {archiveStatus, startArchiveChecks} from './archive-recheck.mjs';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import { createHash, randomBytes } from 'node:crypto';
import { createReadStream, existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { parseEnv } from 'node:util';
import { launchIssue } from './tes.mjs';
import { createMerchantProfiles } from './merchant-profiles.mjs';
import { createWorklist } from './worklist.mjs';
import { createGameLogos } from './game-logos.mjs';
import { createVendorConnection } from './vendor-connection.mjs';
import { captureCommand, captureReceipt, createCaptureWorker } from './capture-worker.mjs';

const root = path.dirname(fileURLToPath(import.meta.url));
const assets = new Map(Object.entries({
  '/': ['index.html', 'text/html'], '/style.css': ['style.css', 'text/css'],
  '/app.js': ['app.js', 'text/javascript'], '/planner.js': ['planner.js', 'text/javascript'],
  '/vendor-status.js': ['vendor-status.js','text/javascript'],
  '/capture-commands.js': ['capture-commands.js','text/javascript'], '/check.html': ['check.html', 'text/html'],
  '/check.css': ['check.css', 'text/css'], '/check.js': ['check.js', 'text/javascript'],
  '/conversion.html':['conversion.html','text/html'], '/conversion.css':['conversion.css','text/css'],
  '/conversion.js':['conversion.js','text/javascript'],
  '/acceptance.js':['acceptance.js','text/javascript'],
  '/publication.js':['publication.js','text/javascript'],
  '/game-cover.js':['game-cover.js','text/javascript'], '/game-cover.css':['game-cover.css','text/css'],
}));
const selfCheck = { id: 'connection-check', name: '窗口连接自检', provider: '本机',
  mode: 'check', recovery: 'resume', signals: true };
const idPattern = /^[0-9a-f]{32}$/;
const callbackPaths = new Set(['verifySession', 'cashGet', 'cashTransferInOut', 'preBetDecision']
  .map(name => '/api/v1/callbacks/fp/' + name));
const mint = () => randomBytes(16).toString('hex');
const problem = (statusCode, message, retryable = false) => Object.assign(new Error(message), {statusCode, retryable});

function json(response, status, body) {
  response.writeHead(status, {'Content-Type':'application/json; charset=utf-8', 'Cache-Control':'no-store', 'X-Content-Type-Options':'nosniff'});
  response.end(body === undefined ? undefined : JSON.stringify(body));
}

async function bodyOf(request, limit) {
  if (request.headers['content-type']?.split(';')[0].trim().toLowerCase() !== 'application/json')
    throw problem(415, '请求需要使用 JSON。');
  let length = 0;
  const chunks = [];
  for await (const chunk of request) {
    length += chunk.length;
    if (length > limit) throw problem(413, '请求体过大。');
    chunks.push(chunk);
  }
  try {
    const value = JSON.parse(Buffer.concat(chunks).toString('utf8'));
    if (value && typeof value === 'object' && !Array.isArray(value)) return value;
  } catch { /* 统一返回请求格式错误。 */ }
  throw problem(400, '请求格式无效。');
}

export function createConsole({catalog, tes, vendorConnection, merchants, stateDir, readCaptureGames, captureWorker, recorderOptions, conversionOptions={}, publicationOptions={}, readRounds=()=>null, readGameRounds, walletClosed=()=>false, withUnsettledRejection, logos = createGameLogos()}) {
  const games = catalog.map(row => ({...row, id:'tes-' + row.externalId, provider:'FP / ' + row.brand,
    mode:'vendor', recovery:'reopen', signals:false, renew:true, logoUrl:logos.urlFor('tes-'+row.externalId),
    brandLogoUrl:logos.urlForBrand?.(row.brand) || null}));
  const gamesById = new Map(games.map(game => [game.id, game]));
  let historyScan;
  const windows = new Map();
  const vendor = vendorConnection || createVendorConnection({link:{
    inspect:()=>({state:'down',kind:'fixed-relay',base:''}),
    connect:async()=>{throw Error('GTT 中继尚未接入');}
  }});
  const worker = captureWorker || createCaptureWorker({...recorderOptions,getOrigin:()=> 'http://127.0.0.1:'+server.address().port});
  let lastGames, preparing = false, prepared = false, unlockTimer;
  const awaitingLaunch = new Map();
  function rememberWindows(ids) {
    for (const id of ids) if (!windows.has(id)) awaitingLaunch.set(id,Date.now()+15000);
  }
  function justHandedOff() {
    for (const [id,until] of awaitingLaunch) if (Date.now() >= until) awaitingLaunch.delete(id);
    return awaitingLaunch.size !== 0;
  }
  let inFlight = 0;
  function admit() {
    if (preparing) throw problem(503,'工作台正在准备重启，请稍后重试。',true);
    inFlight++;
    return () => { inFlight--; };
  }
  async function captureGames() {
    if (prepared) return lastGames || [];
    const rows = readCaptureGames ? await readCaptureGames() : (await worker.request('list')).games;
    if (!Array.isArray(rows)) throw problem(503,'本地原件目录暂不可用。');
    for (const row of rows) {
      for (const mounted of row.open_windows || []) {
        const slot = windows.get(mounted.id);
        if (slot && slot.gameId === row.game_id) slot.mountUntil = 0;
      }
    }
    lastGames = rows;
    return lastGames;
  }
  const worklist = createWorklist(gamesById.keys(), {stateDir,captureReader:captureGames,readRounds,walletClosed,withUnsettledRejection,merchantMode:merchants?.modeFor,
    matchesArchivedSettlement:merchants?.matchesArchivedSettlement,
    setupRestored(id,since) {
      const state=vendor.read();
      return walletClosed(id) && state.state==='connected' && state.callback?.verifiedAt>since && state.signing?.at>since;
    },
    signingWindows:()=>[...windows].filter(([,slot])=>!slot.closed && gamesById.has(slot.gameId) &&
      (slot.pending || slot.mountUntil > Date.now()))
      .map(([id,slot])=>({id,gameId:slot.gameId}))});
  const archiveRoot=recorderOptions?.env?.FP_CAPTURE_ROOT || process.env.FP_CAPTURE_ROOT || path.join(root,'game','fp');
  const conversions=worklist.conversions({games:gamesById,readGameRounds,readRounds,
    archiveRoot,completedDir:path.join(root,'completed'),autoAllowed:()=>!preparing && !prepared,...conversionOptions});
  const publications=worklist.publications({root,manifestPath:conversions.manifestPath,...publicationOptions});
  function withArchives(data) {
    if (readGameRounds) {
      for (const [gameId,rounds] of readGameRounds(data.spinWalletStart || 0)) {
        const game = data.games['tes-'+gameId];
        if (game) game.spinCount = Math.max(game.spinCount,rounds);
      }
    }
    return {...data,archiveGameIds:(lastGames || []).filter(row => row.available && row.session_count > 0)
      .map(row => row.game_id)};
  }
  const handle = async (req, res) => {
    const port = req.socket.localPort;
    const host = req.headers.host;
    if (host !== '127.0.0.1:' + port && host !== 'localhost:' + port) throw problem(403, '工作台只接受本机访问。');
    const origin = 'http://' + host;
    if (await logos.serve(req,res)) return;
    if (req.method === 'GET' && assets.has(req.url)) {
      const [file, type] = assets.get(req.url);
      const framePolicy = file === 'check.html' ? "'self'" : "'none'";
      res.writeHead(200, {'Content-Type':type+'; charset=utf-8','Cache-Control':'no-store',
        'Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff',
        'Content-Security-Policy':"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; frame-src 'self' https:; frame-ancestors " + framePolicy + "; base-uri 'none'; form-action 'self'"});
      res.end(readFileSync(path.join(root, 'public', file)));
      return;
    }
    const cookie = (req.headers.cookie || '').split(';').map(part => part.trim())
      .find(part => /^fp_workspace=[a-f0-9]{32}$/.test(part))?.slice('fp_workspace='.length);
    if (req.method === 'GET' && req.url === '/api/catalog') {
      if (logos.refresh?.()) {
        for (const game of games) {
          game.logoUrl = logos.urlFor(game.id);
          game.brandLogoUrl = logos.urlForBrand?.(game.brand) || null;
        }
      }
      if (!cookie) res.setHeader('Set-Cookie', 'fp_workspace=' + mint() + '; Path=/; HttpOnly; SameSite=Strict');
      json(res, 200, {games:[...games, selfCheck], maxWindows:worklist.getLimit(), loadConcurrency:worklist.getLoadConcurrency(), conversionAvailable:true,
        warning: tes.ready || merchants?.fixed ? '' : '已载入 FP 官方目录。接入独立测试商户后可启动游戏，窗口连接自检可直接使用。'});
      return;
    }
    if (req.url === '/api/archive-recheck') {
      if (req.method !== 'GET') throw problem(405,'仅支持读取归档复验。');
      if (!cookie || (req.headers.origin && req.headers.origin !== origin)) throw problem(403,'请从本机工作台查看复验。');
      return json(res,200,archiveStatus(stateDir));
    }
    if (req.url === '/api/merchant-profile' && merchants) {
      if (req.method !== 'POST') throw problem(405,'请求方式无效。');
      if (!cookie || req.headers.origin !== origin) throw problem(403,'请从本机工作台切换商户。');
      const release = admit();
      try {
        const input=await bodyOf(req,16384);
        if (merchants.fixed && ((await captureGames()).some(g=>g.open_windows?.length) ||
          inFlight>1 || justHandedOff() || vendor.busy() || [...windows.values()].some(s=>!s.closed)))
          throw problem(409,'请先保存活动窗口并等待回执，再手动切换固定商户。');
        return json(res,200,await merchants.update(input));
      }
      finally { release(); }
    }
    if (req.url === '/api/vendor-connection') {
      if (!cookie || (req.method !== 'GET' || req.headers.origin) && req.headers.origin !== origin)
        throw problem(403,'请从本机工作台检查厂商连接。');
      if (req.method === 'GET') return json(res,200,vendor.read());
      if (req.method !== 'POST') throw problem(405,'请求方式无效。');
      const leave=admit();
      try {
        const input=await bodyOf(req,512);
        if (Object.keys(input).length !== 2 || typeof input.operationId !== 'string' ||
            !idPattern.test(input.operationId) || !gamesById.has(input.gameId))
          throw problem(400,'请选择游戏目录中的一款游戏再连接厂商。');
        merchants?.checkReady?.();
        if (!tes.ready) throw problem(503,'请先配置 TES 测试商户和本地测试钱包。');
        return json(res,202,vendor.start(input.operationId,tes,gamesById.get(input.gameId),req.socket.remoteAddress));
      } finally { leave(); }
    }
    if(req.url==='/api/conversion/history'){
      if (!cookie || req.method!=='GET' || (req.headers.origin && req.headers.origin!==origin))
        throw problem(403,'请从本机转换台核对。');
      // 只在操作员请求时读取原包，避免大清单占用录制服务事件循环。
      if(!historyScan){
        const python=path.join(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
        historyScan=promisify(execFile)(existsSync(python)?python:'python',
          ['-B','-X','utf8',path.join(root,'converter/history_inventory.py')],
          {cwd:root,windowsHide:true,timeout:240000,maxBuffer:16*1024*1024})
          .then(({stdout})=>JSON.parse(stdout)).finally(()=>{historyScan=undefined;});
      }
      try{return json(res,200,await historyScan);}
      catch{throw problem(503,'历史资料核查未完成，请核对归档目录后重试。');}
    }
    if(req.url==='/api/publication'){
      if(!cookie || (req.method!=='GET'||req.headers.origin) && req.headers.origin!==origin)throw problem(403,'请从本机工作台操作。');
      if(req.method==='GET')return json(res,200,publications.read());
      if(req.method!=='POST')throw problem(405,'请求方式无效。');
      const leave=admit();
      try{return json(res,200,publications.start(await bodyOf(req,512)));}finally{leave();}
    }
    if(req.url==='/api/conversion'||req.url==='/api/conversion/progress'||/^\/api\/conversion\/jobs\/[1-9]\d*\/(manifest|report)$/.test(req.url)){
      if(!cookie || (req.method!=='GET'||req.headers.origin) && req.headers.origin!==origin)throw problem(403,'请从本机工作台操作。');
      if(req.url==='/api/conversion/progress'){
        if(req.method!=='GET')throw problem(405,'请求方式无效。');
        return json(res,200,conversions.progress());
      }
      if(req.url!=='/api/conversion'){
        if(req.method!=='GET')throw problem(405,'请求方式无效。');
        const [, , , ,jobId,type]=req.url.split('/');
        const id=Number(jobId);
        if (!Number.isSafeInteger(id)) throw problem(400,'任务编号无效。');
        const file=type==='manifest'?conversions.manifestPath(id):conversions.reportPath(id);
        const stream=createReadStream(file);
        res.writeHead(200,{'Content-Type':'application/json; charset=utf-8','Content-Disposition':`attachment; filename="${type==='manifest'?'gtt':'report'}-${id}.json"`,'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'});
        res.once('close',()=>stream.destroy());
        stream.on('error',()=>res.destroy()).pipe(res);
        return;
      }
      if(req.method==='GET')return json(res,200,await conversions.read());
      if(req.method!=='POST')throw problem(405,'请求方式无效。');
      const leave=admit();
      try{return json(res,200,await conversions.change(await bodyOf(req,65536)));}finally{leave();}
    }
    if (req.url === '/api/capture/status') {
      if (req.method !== 'GET') throw problem(405,'请求方式无效。');
      if (!cookie || req.headers.origin && req.headers.origin !== origin) throw problem(403,'请从本机工作台操作。');
      try {
        const status = (await captureGames()).map(row => {
          if (!gamesById.has(row.game_id) || !Array.isArray(row.windows)) throw new Error();
          const game = gamesById.get(row.game_id);
          return {gameId:game.id,name:game.name,brand:game.brand,directory:row.directory || '',
            fileCount:row.file_count || 0,sessionCount:row.session_count || 0,
            windows:(row.open_windows || []).map(w=>({phase:w.phase,progress:w.progress})),
            activeWindows:row.windows.filter(w => ['starting','recording','stopping'].includes(w.state)).length};
        });
        return json(res,200,{activeWindows:status.reduce((sum,row)=>sum+row.activeWindows,0),games:status});
      } catch {
        throw problem(503,'无法确认本地录制器的活动窗口，请保留当前服务。',true);
      }
    }
    if (req.url === '/api/capture/refresh') {
      if (req.method!=='POST') throw problem(405,'请求方式无效。');
      if (!cookie || req.headers.origin!==origin) throw problem(403,'请从本机工作台操作。');
      const input=await bodyOf(req,65536);
      const ids=input?.windows;
      if (!['window','workspace','save-workspace'].includes(input?.scope) || Object.keys(input).length!==2 ||
          !Array.isArray(ids) || !ids.length || (input.scope==='window' && ids.length!==1) ||
          ids.some(x=>!x || Object.keys(x).length!==2 || typeof x.id!=='string' || !idPattern.test(x.id) ||
            typeof x.batch!=='string' || !idPattern.test(x.batch)) || new Set(ids.map(x=>x.id)).size!==ids.length)
        throw problem(400,'请指定当前窗号和对应录制批次。');
      const leave=admit();
      try {
        const acceptChecks=input.scope==='save-workspace' ? null : worklist.prepareRefreshChecks(ids);
        const result=await worker.request('refresh',input);
        if (!result?.ok) throw problem(409,'窗口已变化、正在保存或刚刷新，已保留现场。');
        acceptChecks?.();
        return json(res,202,{accepted:true,scope:input.scope,count:ids.length});
      } finally { leave(); }
    }
    if (req.url === '/api/capture/prepare-restart') {
      if (req.method !== 'POST') throw problem(405,'请求方式无效。');
      if (!cookie || req.headers.origin !== origin) throw problem(403,'请从本机工作台操作。');
      if (Object.keys(await bodyOf(req,4096)).length) throw problem(400,'准备重启请求须为空对象。');
      if (prepared) return json(res,200,{ok:true});
      if (vendor.busy()) throw problem(409,'正在连接厂商，请等待本次连接操作结束后再重启。');
      if(conversions.busy()||publications.busy())throw problem(409,'正在转换或发布游戏，请等待当前任务结束后再重启。');
      if (preparing || inFlight || justHandedOff()) throw problem(409,'已有开窗、签发或保存操作正在执行。');
      preparing = true;
      try {
        const state = await worker.request('list',{inspectWindows:true});
        if (!Array.isArray(state?.games) || !Array.isArray(state.openWindowIds)) throw problem(503,'无法核实录制窗格，请保留当前服务。',true);
        if (state.opening || state.openWindowIds.length || state.games.some(row=>!Array.isArray(row.windows) ||
            row.windows.some(w=>['starting','recording','stopping'].includes(w.state))))
          throw problem(409,'仍有活动窗口、正在录制或正在保存的批次。');
        lastGames = state.games;
        await worker.close();
        prepared = true;
        // 重启脚本若中断，当前进程在宽限期后重新允许开窗。原录制器已确认保存并退出。
        unlockTimer = setTimeout(()=>{ worker.resume?.(); prepared=false; preparing=false; },30000);
        unlockTimer.unref();
        return json(res,200,{ok:true});
      } catch (error) {
        preparing = false;
        throw error;
      }
    }
    if (['/api/capture/open','/api/capture/workspace','/api/capture/directory'].includes(req.url)) {
      if (req.method !== 'POST') throw problem(405, '请求方式无效。');
      if (!cookie || req.headers.origin !== origin) throw problem(403, '请从本机工作台操作。');
      const leave = req.url.endsWith('/directory') ? () => {} : admit();
      try {
        const input = await bodyOf(req, 4096);
        if (req.url.endsWith('/directory')) {
          if (Object.keys(input).length !== 1 || !gamesById.has(input.gameId)) throw problem(400,'请选择目录中的游戏。');
          const result = await worker.request('directory',{gameId:input.gameId});
          if (!result?.ok) throw problem(503,'暂时无法打开该游戏的原始文件夹。',true);
          return json(res,200,{ok:true});
        }
        const command = req.url.endsWith('/open') ? captureCommand(input,gamesById) : null;
        if (!command && Object.keys(input).length && !(Object.keys(input).length === 1 && gamesById.has(input.gameId)))
          throw problem(400,'请选择要定位的目录游戏。');
        if (command) {
          const receipt = captureReceipt(await worker.request('open',command),command);
          rememberWindows(receipt.windowIds);
          return json(res,200,receipt);
        }
        const result = await worker.request('workspace',input);
        if (!result?.ok) throw problem(503,'暂时无法打开录制工作台。',true);
        return json(res,200,{ok:true});
      } finally { leave(); }
    }
    if (req.url==='/api/game-messages' || req.url.startsWith('/api/game-messages?')) {
      if (!cookie || (req.method!=='GET' || req.headers.origin) && req.headers.origin!==origin) throw problem(403,'请从本机工作台操作。');
      if (req.method==='GET') {
        const p=new URL(req.url,origin).searchParams;
        return json(res,200,worklist.gameMessages({gameId:p.get('gameId'),status:p.get('status')||'outstanding',
          after:Number(p.get('after')||0),limit:Number(p.get('limit')||50)}));
      }
      if (req.method!=='POST') throw problem(405,'请求方式无效。');
      const leave=admit();
      try { return json(res,200,worklist.changeGameMessage(await bodyOf(req,12288))); } finally { leave(); }
    }
    if (req.url === '/api/worklist') {
      if (!cookie || (req.method !== 'GET' || req.headers.origin) && req.headers.origin !== origin)
        throw problem(403, '请从本机工作台操作。');
      const tab = req.headers['x-workspace-tab'] ?? cookie;
      if (!idPattern.test(tab)) throw problem(400, '标签页编号无效。');
      const owner = createHash('sha256').update(cookie + ':' + tab).digest('hex');
      if (req.method === 'GET') return json(res, 200, withArchives(await worklist.read(owner)));
      if (req.method !== 'POST') throw problem(405, '请求方式无效。');
      const input = await bodyOf(req,4096);
      if (input.action !== 'next') return json(res,200,withArchives(await worklist.change(input,owner)));
      merchants?.checkQueueReady?.();
      const leave = admit();
      try {
        const updated = await worklist.change(input,owner);
        if (updated.claimed?.ownedByTab)
          rememberWindows(updated.claimed.windowIds.filter(id=>!updated.claimed.closedWindowIds.includes(id)));
        return json(res,200,withArchives(updated));
      } finally { leave(); }
    }
    const match = /^\/api\/windows\/([0-9a-f]{32})(?:\/(launch|resume|renew|spin))?$/.exec(req.url);
    if (!match) throw problem(404, '入口不存在。');
    if (!cookie || req.headers.origin !== origin) throw problem(403, '请从本机工作台操作。');
    const [, id, action] = match;
    const tab = req.headers['x-workspace-tab'] ?? cookie;
    if (!idPattern.test(tab)) throw problem(400, '标签页编号无效。');
    let slot = windows.get(id);
    if (slot && slot.owner !== cookie) throw problem(404, '窗口不存在。');
    if (action === 'spin') {
      if (req.method !== 'POST' || !slot || slot.closed || slot.tab !== tab) throw problem(404,'窗口不存在。');
      const input = await bodyOf(req,65536);
      if(input.action==='report_issue')return json(res,200,worklist.recordWindowIssue(id,input.code,input.detail,input.batch,'spin',slot.gameId));
      const guard=input.action==='recovery_exhausted' || input.action==='reward_timeout' || input.action==='reward_recheck' ||
        input.action==='launch_timeout' || input.action==='recover_settled';
      if (guard || ['read','claim','save','limit','recover_evidence','archive_gap'].includes(input.action))
        await worklist.syncConditions(id,input.action!=='read',guard);
      if (slot.closed) throw problem(410,'窗口已关闭。');
      slot.touched = Date.now();
      return json(res,200,worklist.spinCommand(id,input,readRounds));
    }
    if (req.method === 'DELETE' && !action) {
      awaitingLaunch.delete(id);
      if (slot) {
        slot.closed = true;
        if (slot.gameId && slot.gameId !== selfCheck.id && !slot.walletClosed) {
          slot.closing ??= Promise.resolve().then(() => tes.close(id))
            .then(() => { slot.walletClosed = true; }).finally(() => { slot.closing = null; });
          await slot.closing;
        }
      } else if (!slot) {
        slot = {owner:cookie, closed:true};
        windows.set(id, slot);
      }
      slot.touched = Date.now();
      worklist.closeWindow(id);
      json(res, 204);
      return;
    }
    if (req.method !== 'POST' || !action) throw problem(405, '请求方式无效。');
    const endAdmission = admit();
    try {
      const {gameId, operationId} = await bodyOf(req, 4096);
      // 读取请求体期间，另一个请求可能已关闭或创建同一窗格。
      slot = windows.get(id);
      if (slot && slot.owner !== cookie) throw problem(404, '窗口不存在。');
      if (slot?.closed) throw problem(410, '窗口已关闭。');
      if (slot && slot.gameId !== gameId) throw problem(409, '窗口与游戏不匹配。');
      const check = gameId === selfCheck.id;
      if (!check) merchants?.checkReady?.();
      const game = gamesById.get(gameId);
      if (!check && !game) throw problem(404, '游戏未列入 FP 目录。');
      if (action !== 'launch' && !idPattern.test(operationId ?? '')) throw problem(400, '恢复请求编号无效。');
      if (!slot) {
        if (action !== 'launch') throw problem(410, '服务中已无原窗口，请重新开窗。');
        const active = [...windows.values()].filter(s => s.owner === cookie && s.tab === tab && !s.closed);
        const limit = worklist.getLimit();
        if (active.length >= limit || (!check && !worklist.canLaunch(id)))
          throw Object.assign(problem(409, '已达到 ' + limit + ' 个窗口，空出窗位后可继续。'),{code:'capacity'});
        slot = {owner:cookie, tab, gameId, touched:Date.now(), checkId:check ? mint() : null};
        const recorderGroup = createHash('sha256').update(cookie+':'+tab).digest('hex').slice(0,32);
        slot.spinTarget = check ? 0 : worklist.spinTarget(id,gameId,recorderGroup);
        windows.set(id, slot);
      }
      slot.touched = Date.now();
      awaitingLaunch.delete(id);
      if (action === 'renew') {
        if (check || !slot.result) throw problem(409, '此窗口尚无可续用的厂商入口。');
        try { await tes.renew(game.externalId, id, operationId, {ip:req.socket.remoteAddress}); }
        catch(error) { worklist.recordWindowIssue(id,'renew_failed',launchIssue(error),null,'launch',gameId); throw error; }
        if (slot.closed) throw problem(410, '窗口已关闭。');
        try {slot.result=await tes.open(game.externalId,id,slot.result,{ip:req.socket.remoteAddress});}
        catch(error) { worklist.recordWindowIssue(id,'renew_entry_failed',launchIssue(error),null,'launch',gameId); throw error; }
      } else if (!slot.pending) {
        if (check) {
          slot.result = {url:origin+'/check.html#'+slot.checkId, origins:[origin], signals:true, recovery:'resume'};
        } else if (!slot.result || action === 'resume') {
          slot.pending = Promise.resolve().then(() => tes.open(game.externalId, id, slot.result ?? null,
            {ip:req.socket.remoteAddress})).then(result => {
              slot.result = result;
              if (action === 'launch') slot.mountUntil = Date.now() + 15000;
              if (action === 'launch') worklist.markLaunch(gameId, false,id);
            }, error => {
              if (action === 'launch') worklist.markLaunch(gameId, true);
              if (action === 'launch') worklist.missedEntry(id,launchIssue(error));
              if (action === 'resume') worklist.recordWindowIssue(id,'resume_failed',launchIssue(error),null,'launch',gameId);
              throw error;
            }).finally(() => { slot.pending = null; });
        }
      }
      await slot.pending;
      if (slot.closed) throw problem(410, '窗口已关闭。');
      const {url, origins, signals, recovery} = slot.result;
      json(res, 200, {url, origins, signals, recovery, ...(slot.spinTarget ? {spinTarget:slot.spinTarget} : {})});
    } finally { endAdmission(); }
  };
  const server = http.createServer((req,res) => { handle(req,res).catch(error => {
    const known = Number.isInteger(error.statusCode);
    const body = {message:known ? error.message : '工作台处理失败。',retryable:known && !!error.retryable};
    if (error.code === 'TES_REJECTED') {
      Object.assign(body, {code:error.code, vendorCode:error.vendorCode, category:error.category});
    } else if (error.code === 'TES_LAUNCH_UNKNOWN') {
      body.code = error.code;
    } else if (['capacity','conflict','invalid','unavailable','not_found'].includes(error.code)) {
      body.code = error.code;
    }
    json(res, known ? error.statusCode : 500, body);
  }); });
  const timer = setInterval(() => {
    const now = Date.now();
    for (const [id, slot] of windows) {
      if (!slot.pending && now-slot.touched > (slot.closed ? 3600000 : 24*3600000)) {
        if (slot.gameId && slot.gameId !== selfCheck.id && !slot.walletClosed) {
          try { tes.close(id); }
          catch { continue; }
        }
        windows.delete(id);
      }
    }
  }, 60000);
  timer.unref();
  server.shutdownCapture = () => worker.close();
  server.once('close', () => {
    clearInterval(timer);
    clearTimeout(unlockTimer);
    Promise.allSettled([conversions.close(),publications.close()]).then(()=>worklist.dispose()).catch(()=>console.error('工作单未正常关闭。'));
    worker.close().catch(()=>console.error('本地录制器尚未确认保存并退出。'));
  });
  return server;
}

export function createCallbackServer(callbacks) {
  return http.createServer(async (req,res) => {
    if (req.method !== 'POST' || !callbackPaths.has(req.url)) return json(res,404,{message:'无此回调入口'});
    try {
      const payload = await bodyOf(req, 32768);
      json(res, 200, await callbacks.handle(req.url, payload));
    } catch (error) {
      json(res, error.statusCode || 500, {code: error.statusCode ? 3001 : 1200, data:null, msg:'callback failed'});
    }
  });
}

async function listen(server, port) {
  await new Promise((resolve,reject) => {
    server.once('error', reject);
    server.listen(port, '127.0.0.1', resolve);
  });
}

async function main() {
  const envFile = process.env.FP_TEST_ENV || path.join(root, 'instance', 'fp-test.env');
  // 只读取明确指定的测试配置，防止当前终端中的其他商户凭据被误用于联调。
  const env = existsSync(envFile) ? parseEnv(readFileSync(envFile,'utf8')) : {};
  const merchants = createMerchantProfiles(root,env);
  const catalog = JSON.parse(readFileSync(path.join(root,'tes-catalog.json'),'utf8')).games;
  const uiPort = Number(env.FP_CONSOLE_PORT || 18118);
  const callbackPort = Number(env.FP_CALLBACK_PORT || 18119);
  const ui = createConsole({catalog,merchants,tes:merchants.tes,vendorConnection:merchants.vendorConnection,
    readRounds:merchants.readRounds,readGameRounds:merchants.readGameRounds,walletClosed:merchants.walletClosed,
    withUnsettledRejection:merchants.withUnsettledRejection,stateDir:path.join(root,'instance','worklist')});
  const callback = createCallbackServer(merchants);
  await listen(callback, callbackPort);
  try { await listen(ui, uiPort); } catch (error) { callback.close(); throw error; }
  const stopArchiveChecks = startArchiveChecks(root);
  let stopping = false;
  async function stop() {
    if (stopping) return;
    stopping = true;
    try {
      await ui.shutdownCapture();
      await Promise.all([ui,callback].map(server => new Promise(resolve=>server.close(resolve))));
      stopArchiveChecks();
      merchants.dispose();
    } catch {
      stopping = false;
      console.error('本地录制器尚未确认归档，工作台继续运行。');
    }
  }
  process.on('SIGINT',stop);
  process.on('SIGTERM',stop);
  console.log('工作台 http://127.0.0.1:'+uiPort+'，回调 http://127.0.0.1:'+callbackPort+'；FP 游戏 '+catalog.length+' 款。');
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  main().catch(error => {console.error('启动失败：'+(error.code || '请检查本地配置和监听端口'));process.exitCode=1;});
}
