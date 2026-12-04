import {createHash} from 'node:crypto';
import {copyFile,lstat,mkdir,mkdtemp,readFile,realpath,rename,rm,writeFile} from 'node:fs/promises';
import {dirname,isAbsolute,join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {installFrontend} from './frontend.mjs';
import {verifiedProduct} from '../publication-jobs.mjs';

const sha=bytes=>createHash('sha256').update(bytes).digest('hex');
const productName='GTT交付清单.json';
const logoDir=fileURLToPath(new URL('../instance/game-logos/',import.meta.url));

async function installProduct(productDir,manifest,home,signal) {
  const parent=join(home,'products',manifest.game_code), destination=join(parent,manifest.source_sha256);
  await mkdir(parent,{recursive:true});
  if(await realpath(parent)!==parent)throw Error('目标游戏目录指向其他位置，请检查发布环境。');
  const bytes=await readFile(join(productDir,productName)), fingerprint=sha(bytes);
  const validate=()=>verifiedProduct(join(destination,productName),fingerprint,manifest.capture_game_id,manifest.archive_revision,signal);
  try{await lstat(destination);await validate();return destination;}catch(e){if(e.code!=='ENOENT')throw e;}
  const stage=await mkdtemp(join(parent,'.install-'));
  try{
    for(const file of manifest.files){
      signal.throwIfAborted();
      const to=resolve(stage,file.path), from=resolve(productDir,file.path);
      if(await realpath(from)!==from)throw Error('待发布文件发生变化。');
      await mkdir(dirname(to),{recursive:true});
      await copyFile(from,to);
    }
    await writeFile(join(stage,productName),bytes);
    await verifiedProduct(join(stage,productName),fingerprint,manifest.capture_game_id,manifest.archive_revision,signal);
    try{await rename(stage,destination);}catch(e){
      if(!['EEXIST','ENOTEMPTY','EPERM','EACCES'].includes(e.code))throw e;
      await validate();
    }
    return destination;
  }finally{await rm(stage,{recursive:true,force:true});}
}

export async function installCover(home,manifest,source) {
  if(typeof manifest.game_code!=='string'||!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(manifest.game_code))
    throw Error('封面归属的游戏代码无效。');
  let index;
  try{index=JSON.parse(await readFile(join(source,'index.json')));}catch(e){if(e.code==='ENOENT')return;throw e;}
  const brand=manifest.brand, game=index.games?.[manifest.capture_game_id];
  const provider=typeof brand==='string' && /^[A-Z0-9][A-Z0-9_-]{0,31}$/.test(brand) ? index.brands?.[brand] : null;
  const item=game || (provider?.kind==='provider' && provider.brand===brand ? provider : null);
  if(!item)return;
  if(!/^[a-f0-9]{64}$/.test(item.sha256))throw Error('工作台封面索引无效。');
  const png=await readFile(join(source,item.sha256+'.png'));
  if(png.length!==item.bytes || png.length<=32 || png.length>12*1024*1024 || sha(png)!==item.sha256 ||
    !png.subarray(0,8).equals(Buffer.from('89504e470d0a1a0a','hex'))||png[28]!==1)
    throw Error('待发布的封面或厂牌标识校验失败。');
  const covers=game?join(home,'covers'):join(home,'covers','brands');
  const target=join(covers,(game?manifest.game_code:brand)+'.png');
  await mkdir(covers,{recursive:true});
  const stage=await mkdtemp(join(covers,'.cover-'));
  try{const file=join(stage,'logo.png');await writeFile(file,png);await rename(file,target);}
  finally{await rm(stage,{recursive:true,force:true});}
}

export async function prepareGtt({environment,productDir,manifest,onProgress,signal}) {
  if(!isAbsolute(environment.projectRoot)||!/^[a-f0-9]{64}$/.test(manifest.source_sha256)||!(/^[a-z0-9]+(?:-[a-z0-9]+)*$/).test(manifest.game_code))
    throw Error('GTT 工作区路径或成品身份无效。');
  const root=await realpath(environment.projectRoot);
  if(manifest.history_profile){
    const dist=join(environment.runtimeRoot||join(root,'other/runtime/server'),'dist');
    const [pool,worker,format]=await Promise.all(['gateway/protocol-pool.js','gateway/protocol-worker.js',
      'shared/history-format.js'].map(name=>readFile(join(dist,name),'utf8')));
    if(!pool.includes('history-profile.json')||!worker.includes('workerData.historyProfile')||!format.includes('pgHistory'))
      throw Error('目标 GTT 缺少 History 协议支持，请更新并构建测试网关后再发布。');
  }
  const home=join(root,'gateway/instance/data/fp-published');
  const version=environment.pairedComponentVersions ? 'v1.'+Number.parseInt(manifest.source_sha256.slice(0,12),16) : undefined;
  const stateDir=join(home,'versions',manifest.game_code,manifest.source_sha256,version||'');
  onProgress?.(12,'安装已核验的游戏文件');
  const permanent=await installProduct(productDir,manifest,home,signal);
  await mkdir(stateDir,{recursive:true});
  await installCover(home,manifest,environment.coverSourceDir||logoDir);
  onProgress?.(22,'安装原版前端和私有启动资料');
  const options={environment,productDir:permanent,manifest,stateDir,componentVersion:version,signal};
  const frontend=await installFrontend(options);
  onProgress?.(30,'登记本机 GTT 游戏目录');
  const {registerLocalGame}=await import('./catalog.mjs');
  await registerLocalGame({...options,frontendBundle:frontend.frontendBundle});
  onProgress?.(36,'启动并核对独立计算服务');
  const {provisionCompute}=await import('./compute.mjs');
  // Windows SQLite 还会创建带 -journal 后缀的文件。长游戏代码使用按完整成品摘要隔离的短目录。
  const longJournal=process.platform==='win32' && join(stateDir,'compute-lock.sqlite-journal').length>=260;
  const compute=await provisionCompute(longJournal?{...options,stateDir:join(home,'compute',version?'paired':'legacy',manifest.source_sha256)}:options);
  return {...frontend,...compute,sourceSha256:manifest.source_sha256};
}
