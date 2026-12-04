// 独立读取归档，不借用录制窗口或正式转换队列。每轮只处理有限数量的原票。
import {spawn} from 'node:child_process';
import {readFileSync} from 'node:fs';
import path from 'node:path';

export function archiveStatus(stateDir) {
  const empty = {status:'waiting', rows:[], errors:[], publication_ready:false};
  try {
    const file = path.join(stateDir,'..','archive-recheck','status.json');
    const data = JSON.parse(readFileSync(file,'utf8'));
    if (data.schema !== 1 || !Array.isArray(data.rows) || data.publication_ready !== false) throw Error();
    if (data.status === 'paused') return data;
    const stamp = readFileSync(path.join(stateDir,'verified-adapter-revision.txt'),'utf8').trim();
    if (data.verified_adapter !== true || data.adapter !== stamp) return {...empty,status:'changed'};
    return data;
  } catch (e) {
    return e.code === 'ENOENT' ? empty : {...empty,status:'unavailable'};
  }
}

export function startArchiveChecks(root) {
  let timer, stopped = false;
  const python = path.join(root,'.venv',process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
  function tick() {
    if (stopped) return;
    const child = spawn(python,['-B','-X','utf8','recorder/run_archive_recheck.py','--limit','6'],
      {cwd:root,windowsHide:true,stdio:'ignore'});
    child.on('error',()=>console.warn('归档复验进程未能启动，将自动重试。'));
    child.once('close',code=>{
      if (stopped) return;
      if (code) console.warn('本轮归档复验有未处理项，详见转换台。');
      const pending = archiveStatus(path.join(root,'instance','worklist')).remaining;
      timer = setTimeout(tick,code ? 120000 : pending ? 10000 : 180000);
      timer.unref();
    });
  }
  tick();
  // 允许本轮私有临时目录正常收尾。文件锁防止重启时两个进程重复执行。
  return () => { stopped=true; clearTimeout(timer); };
}
