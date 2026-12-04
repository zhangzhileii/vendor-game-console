// 按参数中指定的游戏与清单修订依次转换，结果登记到本机工作台。
import {readFileSync} from 'node:fs';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {createWorklist} from '../worklist.mjs';

const root=fileURLToPath(new URL('../',import.meta.url));
const catalog=JSON.parse(readFileSync(join(root,'tes-catalog.json'),'utf8')).games;
const games=new Map(catalog.map(game=>{
  const id='tes-'+game.externalId;
  return [id,{...game,id}];
}));
const inputs=process.argv.slice(2);
if(!inputs.length || new Set(inputs).size!==inputs.length)throw Error('请按次序指定 游戏编号@清单SHA256，每款一次。');
const requests=inputs.map(input=>{
  const [id,revision]=input.split('@');
  if(input!==id+'@'+revision || !games.has(id) || !/^[0-9a-f]{64}$/.test(revision))
    throw Error('参数应为工作台游戏编号@64位清单摘要。');
  return {id,revision};
});
if(new Set(requests.map(r=>r.id)).size!==requests.length)throw Error('同款游戏有多个输入修订。');
const worklist=createWorklist(games.keys(),{stateDir:join(root,'instance/worklist')});
const queue=worklist.conversions({games,archiveRoot:join(root,'game/fp'),completedDir:join(root,'completed'),autoAllowed:()=>false});
try{
  for(const {id,revision} of requests){
    try{
      const job=await queue.convertArchive(id,revision);
      console.log(JSON.stringify({game:id,revision,job:job.id,status:job.status,output:job.output,
        mode:job.delivery_mode,digest:job.delivery_sha256,checks:JSON.parse(job.checks_json),message:job.message,
        report:job.failure_report||null}));
      if(job.status!=='success')process.exitCode=1;
    }catch(error){
      console.log(JSON.stringify({game:id,revision,status:'error',message:error.message}));
      process.exitCode=1;
    }
  }
}finally{
  await queue.close();
  worklist.dispose();
}
