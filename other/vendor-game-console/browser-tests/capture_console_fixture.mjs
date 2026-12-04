import { once } from 'node:events';
import { appendFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createConsole } from '../server.mjs';

const catalog = [
  {externalId:'108',brand:'PG',name:'美洲野牛',nameEn:'Buffalo Win'},
  {externalId:'90020006',brand:'PP',name:'古时代宝石 Megaways',nameEn:'Aztec Gems Megaways'},
];
const gameHost = 'https://lifecycle-game.invalid';
// 工作台与录制器应只用标准输入输出交互，整个测试也不需要 Node 发出任何 HTTP 请求。
globalThis.fetch = async input => {
  const target = new URL(typeof input === 'string' ? input : input.url || String(input));
  appendFileSync(join(dirname(process.argv[3]),'unexpected-requests'),target.host+'\n');
  throw Error('隔离工作台不允许向其他服务发起请求。');
};
const tes = {
  ready:true,
  async open(id,windowId,previous) {
    return previous || {url:gameHost+'/play/tes-'+id+'/'+windowId,origins:[gameHost],recovery:'reopen',signals:false};
  },
  async close() {},
};
const ui = createConsole({requireDeviceAccount:false,catalog,tes,recorderOptions:{
  python:process.argv[2],
  script:fileURLToPath(new URL('./capture_worker_fixture.py',import.meta.url)),
  env:{FP_CAPTURE_ROOT:process.argv[3],FP_CAPTURE_HEADLESS:'1',FP_FIXTURE_CDP_PORT:process.argv[4]},
}});
const ready = once(ui,'listening');
ui.listen(0,'127.0.0.1');
await ready;
process.stdout.write('http://127.0.0.1:'+ui.address().port+'\n');
// 父测试退出或结束输入时，仅关闭本进程创建的隔离工作台。
process.stdin.resume();
process.stdin.on('end',()=>{ui.close();ui.closeAllConnections();});
