import assert from 'node:assert/strict';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { createCaptureWorker } from './capture-worker.mjs';

test('私有录制进程按需启动，乱序和超时回执各自归属，关闭确认只结束此进程', async t => {
  const python = fileURLToPath(new URL(process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python',import.meta.url));
  if (!existsSync(python)) return t.skip('需要项目私有 Python 环境');
  const cwd = mkdtempSync(join(tmpdir(),'fp-worker-test-'));
  const script = join(cwd,'fixture.py'), marker = join(cwd,'started');
  writeFileSync(script,[
    'import json, os, sys',
    'from pathlib import Path',
    'Path("started").write_text(os.environ["FP_WORKSPACE_ORIGIN"])',
    'held = None',
    'def reply(cmd): print(json.dumps({"id":cmd["id"], "result":{"ok":True,"source":cmd["method"]}}), flush=True)',
    'for raw in sys.stdin:',
    '    cmd = json.loads(raw)',
    '    if cmd["method"] == "shutdown": reply(cmd); break',
    '    if cmd["method"] == "refresh": print(json.dumps({"id":cmd["id"],"result":{"ok":False}}),flush=True); continue',
    '    if cmd["method"] == "list" and cmd["params"].get("restoring"): print(json.dumps({"id":cmd["id"],"error":{"code":"restoring"}}),flush=True); continue',
    '    if cmd["method"] == "list" and cmd["params"].get("timeout"): continue',
    '    if cmd["method"] == "open": held = cmd; continue',
    '    reply(cmd)',
    '    if held: reply(held); held = None',
    'Path("closed").write_text("saved")',
  ].join('\n'));
  const worker = createCaptureWorker({cwd,python,script,getOrigin:()=> 'http://127.0.0.1:38991'});
  try {
    assert.equal(existsSync(marker),false);
    const held = worker.request('open');
    assert.equal((await worker.request('workspace')).source,'workspace');
    assert.deepEqual(await worker.request('refresh',{}),{ok:false});
    await assert.rejects(worker.request('list',{restoring:true}),{statusCode:503,code:'restoring',retryable:true});
    assert.equal((await held).source,'open');
    assert.equal(readFileSync(marker,'utf8'),'http://127.0.0.1:38991');
    const expires = assert.rejects(worker.request('list',{timeout:true}),{statusCode:503});
    assert.equal((await worker.request('directory')).source,'directory');
    await expires;
    await worker.close();
    assert.equal(readFileSync(join(cwd,'closed'),'utf8'),'saved');
    await assert.rejects(worker.request('open'),{statusCode:503});
  } finally {
    await worker.close();
    rmSync(cwd,{recursive:true,force:true});
  }
});
