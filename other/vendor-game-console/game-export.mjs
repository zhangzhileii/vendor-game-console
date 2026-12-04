import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import path from 'node:path';

const fail=(code,message)=>Object.assign(Error(message),{statusCode:code});

export function createGameExport(root,fpRoot,python) {
  let state={state:'idle'}, busy=false;
  // 自定义 FP 抓取目录只对应 game/fp，不能把它的整个父目录收入包中。
  const standard=path.resolve(fpRoot)===path.join(root,'game','fp');
  const source=standard ? path.join(root,'game') : path.resolve(fpRoot);
  const program=python || path.join(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
  return {read:()=>state,busy:()=>busy,start(destination,device) {
    if (busy) throw fail(409,'本机已有导出任务，请查看当前进度。');
    if (typeof destination!=='string' || destination.length>4096 || destination.includes('\0'))
      throw fail(400,'请输入有效的保存目录。');
    destination=destination.trim();
    const child=spawn(program,['-B','-X','utf8',path.join(root,'export_game.py')],{
      windowsHide:true,stdio:['pipe','pipe','ignore']});
    busy=true;
    state={state:destination?'scanning':'choosing'};
    let terminal;
    const lines=createInterface({input:child.stdout});
    lines.on('line',line=>{
      try {
        const next=JSON.parse(line);
        if (['done','failed','cancelled'].includes(next.state)) terminal=next;
        else if (['scanning','writing','checking'].includes(next.state)) state=next;
      } catch { /* 只有已识别的状态消息可更新任务。 */ }
    });
    child.stdin.on('error',()=>{});
    child.on('error',()=>{terminal={state:'failed',message:'无法启动压缩程序，请检查工作台 Python 环境。'};});
    child.once('close',code=>{
      state=terminal && (code===0 || terminal.state==='failed') ? terminal :
        {state:'failed',message:'压缩程序提前退出，请重试。'};
      busy=false;
    });
    child.stdin.end(JSON.stringify({source,prefix:standard?'game':'game/fp',destination,device}));
    return state;
  }};
}
