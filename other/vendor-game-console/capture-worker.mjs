import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { createInterface } from 'node:readline';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('.', import.meta.url));
const idPattern = /^[a-f0-9]{32}$/;
const problem = (statusCode, message, code) => Object.assign(new Error(message), {statusCode,code,retryable:statusCode === 503});
const unavailable = () => problem(503,'本地录制器尚未确认操作，请检查录制器后重试。','unavailable');
const timeouts = {open:55000,workspace:55000,refresh:20000,directory:8000,list:4500,shutdown:120000};

export function captureCommand(body, catalog) {
  const open = body.action === 'open';
  const fields = open ? ['action','operationId','gameId','quantity'] : ['action','operationId','batchId'];
  if ((!open && body.action !== 'next') || Object.keys(body).length !== fields.length ||
      !fields.every(k => Object.hasOwn(body,k)) || typeof body.operationId !== 'string' || !idPattern.test(body.operationId))
    throw problem(400,'采集工作台指令无效。','invalid');
  if (open && (!catalog.has(body.gameId) || !Number.isSafeInteger(body.quantity) || body.quantity < 1))
    throw problem(400,'请选择目录中的游戏并填写正整数窗数。','invalid');
  if (!open && (typeof body.batchId !== 'string' || !idPattern.test(body.batchId))) throw problem(400,'批次编号无效。','invalid');
  return body;
}

export function captureReceipt(result, command) {
  if (!result?.ok || result.operationId !== command.operationId || typeof result.gameId !== 'string' ||
      !Number.isSafeInteger(result.quantity) || result.quantity < 1 ||
      !Array.isArray(result.windowIds) || result.windowIds.length !== result.quantity ||
      new Set(result.windowIds).size !== result.quantity || !result.windowIds.every(v => typeof v === 'string' && idPattern.test(v)) ||
      command.action === 'open' && (command.quantity !== result.quantity || command.gameId !== result.gameId)) throw unavailable();
  return {ok:true,operationId:result.operationId,gameId:result.gameId,quantity:result.quantity,windowIds:result.windowIds};
}

export function createCaptureWorker({cwd=root, python, script, env={}, getOrigin=()=> 'http://127.0.0.1:18118'} = {}) {
  const program = python || join(cwd,'.venv',process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
  const entry = script || join(cwd,'recorder','worker.py');
  let live = null, closing = null;

  function start() {
    if (live) {
      if (live.unavailable) throw unavailable();
      return live;
    }
    const origin = getOrigin(), parsed = new URL(origin);
    if (parsed.protocol !== 'http:' || !['127.0.0.1','localhost','[::1]'].includes(parsed.hostname) || parsed.origin !== origin)
      throw unavailable();
    const child = spawn(program, ['-u',entry], {cwd,windowsHide:true,stdio:['pipe','pipe','ignore'],
      env:{...process.env,...env,FP_WORKSPACE_ORIGIN:origin,PYTHONIOENCODING:'utf-8',PYTHONUTF8:'1'}});
    const pending = new Map();
    const state = {child,pending,ended:null,unavailable:false};
    live = state;
    const lines = createInterface({input:child.stdout,crlfDelay:Infinity});
    lines.on('line', line => {
      let msg;
      try { msg = JSON.parse(line); } catch { return; }
      const call = pending.get(msg?.id);
      if (!call) return;
      // 刷新被页面拒绝时由接口返回 409，不能误报录制器断线。
      if (call.method === 'refresh' && !msg.error && msg.result?.ok === false) {
        call.done(null,msg.result);
        return;
      }
      if (msg.error || msg.result?.ok === false) {
        const code = (msg.error || msg.result).code;
        if (code === 'restoring') {
          call.done(problem(503,'录制总页正在恢复窗口，暂时无法核对本批进度。',code));
          return;
        }
        const errors = {capacity:'采集工作台的空余窗位不足。',conflict:'采集批次已变化，请检查当前队列。',invalid:'采集游戏或指令无效。',
          window_closed:'该游戏的采集窗口已关闭。'};
        call.done(Object.hasOwn(errors,code) ? problem(code === 'invalid' ? 400 : 409,errors[code],code) : unavailable());
      } else call.done(null,msg.result);
    });
    function lost() {
      state.unavailable = true;
      for (const call of [...pending.values()]) call.done(unavailable());
    }
    child.on('error',lost);
    child.stdin.on('error',lost);
    state.ended = new Promise(resolve => child.once('close',()=>{
      lost(); if (live === state) live = null; lines.close(); resolve();
    }));
    return state;
  }

  function send(state,method,params) {
    return new Promise((resolve,reject) => {
      const id = randomBytes(16).toString('hex');
      function done(error,result) {
        if (!state.pending.delete(id)) return;
        clearTimeout(timer);
        if (error) reject(error); else resolve(result);
      }
      const timer = setTimeout(()=>done(unavailable()),timeouts[method]);
      state.pending.set(id,{done,method});
      state.child.stdin.write(JSON.stringify({id,method,params})+'\n','utf8',error=>{ if (error) done(unavailable()); });
    });
  }
  return {
    async request(method,params={}) {
      if (closing || !['list','open','workspace','refresh','directory'].includes(method)) return Promise.reject(unavailable());
      return send(start(),method,params);
    },
    close() {
      if (closing) return closing;
      const state = live;
      if (!state) { closing = Promise.resolve(); return closing; }
      closing = send(state,'shutdown',{}).then(async () => {
        state.child.stdin.end();
        await state.ended;
      }).catch(error => { closing = null; throw error; });
      return closing;
    },
    resume() { if (!live) closing = null; },
  };
}
