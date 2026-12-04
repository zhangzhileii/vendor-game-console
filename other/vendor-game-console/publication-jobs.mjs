import {createHash} from 'node:crypto';
import {createReadStream,existsSync,readFileSync} from 'node:fs';
import {lstat,realpath} from 'node:fs/promises';
import {dirname,isAbsolute,relative,resolve,sep} from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import {publicationEligibility,storedChecks} from './conversion-checks.mjs';

const problem=(statusCode,message)=>Object.assign(Error(message),{statusCode});
const digest=bytes=>createHash('sha256').update(bytes).digest('hex');
export function targetEnvironments(root) {
  const file=resolve(root,'instance/gtt-publish.json');
  const projectRoot=resolve(root,'../..');
  const defaults={id:'local-gtt',name:'本机 GTT 测试环境',projectRoot,
    adminOrigin:'http://127.0.0.1:8112',gatewayOrigin:'http://127.0.0.1:8110',merchantOrigin:'http://127.0.0.1:8111',
    adminCredentialsFile:resolve(projectRoot,'gateway/instance/data/admin-bootstrap.json')};
  if(!existsSync(file)) return [defaults];
  let rows;
  try{rows=JSON.parse(readFileSync(file,'utf8').replace(/^\uFEFF/,'')).environments;}catch{}
  if(!Array.isArray(rows))throw Error('发布环境配置格式有误，请检查 instance/gtt-publish.json。');
  const ids=new Set();
  return rows.map(row=>{
    if(!row || !/^[a-z0-9][a-z0-9-]{0,48}$/.test(row.id)||ids.has(row.id)||typeof row.name!=='string'||!row.name.trim())
      throw Error('发布环境须有唯一编号和名称。');
    ids.add(row.id);
    return row.id===defaults.id ? {...defaults,...row}:row;
  });
}

// 将转换结束时保存的清单指纹与磁盘文件逐一比对，然后才允许把产物交给目标环境。
export async function verifiedProduct(file, hash, gameId, revision, signal) {
  const directory=dirname(file), bytes=readFileSync(file);
  if(!hash||digest(bytes)!==hash)throw Error('交付清单与转换时的指纹不一致，请重新转换。');
  const manifest=JSON.parse(bytes);
  if(manifest.kind!=='gtt-game-source'||manifest.capture_game_id!==gameId||manifest.archive_revision!==revision||
    manifest.verification?.player_spin_http!=='passed'||!Array.isArray(manifest.files)||!manifest.files.length)
    throw Error('交付清单无法关联已验收的转换任务。');
  const seen=new Set();
  for(const item of manifest.files){
    signal.throwIfAborted();
    const name=item.path;
    if(typeof name!=='string'||name.includes('\\')||name.includes(':')||name.split('/').some(part=>!part||part==='.'||part==='..')||seen.has(name))
      throw Error('清单存在非法或重复的文件路径。');
    const path=resolve(directory,name), rel=relative(directory,path);
    if(!rel||isAbsolute(rel)||rel.startsWith('..'+sep)||await realpath(path)!==path)throw Error('成品文件位置异常。');
    const stat=await lstat(path);
    if(!stat.isFile()||stat.size!==item.bytes)throw Error('成品文件大小不匹配：'+name);
    const stream=createReadStream(path,{signal}), hash=createHash('sha256');
    for await(const chunk of stream) hash.update(chunk);
    if(hash.digest('hex')!==item.sha256)throw Error('成品文件校验不通过：'+name);
    seen.add(name);
  }
  for(const required of [manifest.service_profile,manifest.round_evidence,'start.mjs','package.json']){
    if(!seen.has(required))throw Error('交付清单缺少发布所需文件。');
  }
  const key='instance/history-profile.json';
  if(manifest.history_profile || seen.has(key)){
    if(manifest.history_profile!==key || !seen.has(key))throw Error('History 私有资料未纳入交付校验。');
    const h=JSON.parse(readFileSync(resolve(directory,key)));
    if(h.schema!==1 || h.protocol!=='pg-game-proxy-v2' || h.game!==manifest.game_code ||
       typeof h.provider_game_id!=='string' || !/^[1-9]\d{0,9}$/.test(h.provider_game_id) ||
       h.provider_game_id!==String(manifest.provider_game_id) || h.archive_revision!==revision ||
       h.local_unit!==100 || h.mapping?.round!=='round_id' || h.mapping?.step!=='sid' ||
       h.mapping?.parent_field!=='psid' || !/^[a-f0-9]{64}$/.test(h.format_sha256) ||
       !/^[a-f0-9]{64}$/.test(h.client_sha256) || !h.verification ||
       JSON.stringify(h.verification)!==JSON.stringify(manifest.verification.history))
      throw Error('History 游戏身份、原始版本、精度、协议或分项验收与交付清单不符。');
  }
  return {productDir:directory,manifest};
}

export function createPublications({db,transaction,lockFile,root,manifestPath,targets,runner,refreshSuccess=false}) {
  const environments=()=>targets?targets():targetEnvironments(root);
  const lease=new DatabaseSync(lockFile);
  const lock=()=>{try{lease.exec('BEGIN IMMEDIATE');return true;}catch(e){if(e.errcode===5)return false;throw e;}};
  const list=()=>db.prepare('SELECT p.*,c.game_id FROM gtt_publications p JOIN conversion_jobs c ON p.conversion_id=c.id ORDER BY p.id DESC').all();
  const update=db.prepare('UPDATE gtt_publications SET status=?,stage=?,message=?,result_json=?,finished_at=? WHERE id=?');
  const successfulJob=db.prepare("SELECT * FROM conversion_jobs WHERE id=? AND status='success'");
  const head=db.prepare("SELECT delivery_sha256 FROM conversion_jobs WHERE game_id=? AND status='success' ORDER BY id DESC LIMIT 1");
  function assertEligible(game) {
    if(!game)throw problem(409,'只有已成功转换的游戏可以发布。');
    const artifact=JSON.parse(game.artifact_json || 'null');
    const deliveryMode=game.delivery_mode==='manual' ? (artifact?.scope==='base_lines' ? 'base_lines' : 'manual') : game.delivery_mode;
    const eligibility=publicationEligibility({status:game.status, deliveryMode, checks:storedChecks(game),
      historical:head.get(game.game_id)?.delivery_sha256!==game.delivery_sha256,
      hasDigest:/^[0-9a-f]{64}$/.test(game.delivery_sha256)});
    if(!eligibility.allowed)throw problem(409,'当前成品的发布资格未通过。'+eligibility.blockers.join('、')+'。');
  }
  let task,controller;
  function recover(){
    if(task||!db.prepare("SELECT 1 FROM gtt_publications WHERE status='running'").get()||!lock())return;
    try{db.prepare("UPDATE gtt_publications SET status='failed',stage='发布中断',message='工作台在发布期间关闭，请重试以核对目标版本。',finished_at=? WHERE status='running'").run(Date.now());}
    finally{lease.exec('ROLLBACK');}
  }
  function read(){
    recover();
    return {environments:environments().map(({id,name})=>({id,name})),
      jobs:list().map(j=>({id:j.id,conversionId:j.conversion_id,gameId:j.game_id,environmentId:j.environment_id,
        status:j.status,stage:j.stage,message:j.message,result:JSON.parse(j.result_json),createdAt:j.created_at,finishedAt:j.finished_at}))};
  }
  async function run(id,game,environment){
    try{
      const product=await verifiedProduct(manifestPath(game.id),game.delivery_sha256,game.game_id,game.revision,controller.signal);
      const history=product.manifest.verification.history;
      if(history && Object.values(history).includes('failed')) throw Error('交付清单记录了未通过的 History 分项。');
      const current=successfulJob.get(game.id);
      if(current?.delivery_sha256!==game.delivery_sha256 || current.revision!==game.revision)
        throw Error('发布校验期间成品发生变化，请重新核对。');
      assertEligible(current);
      const publish=runner||(await import('./publisher/gtt.mjs')).publishGtt;
      const result=await publish({...product,environment,signal:controller.signal,onProgress:(progress,description='')=>{
        const stage=typeof progress==='number' ? description : String(progress);
        const message=typeof progress==='number' ? Math.max(0,Math.min(100,Math.round(progress)))+'%' : description;
        db.prepare('UPDATE gtt_publications SET stage=?,message=? WHERE id=?').run(stage.slice(0,160),String(message).slice(0,350),id);
      }});
      if(!Number.isSafeInteger(result?.gameId)||result.gameId<1||result.gameCode!==product.manifest.game_code||!result.serviceVersion||!result.frontendVersion)
        throw Error('目标端未返回匹配的游戏编号及前后端版本。');
      const proof={gameId:result.gameId,gameCode:result.gameCode,serviceVersion:result.serviceVersion,frontendVersion:result.frontendVersion};
      if(result.merchantCatalogVerified===true)proof.merchantCatalogVerified=true;
      if(result.checkId)proof.checkId=result.checkId;
      update.run('success','已发布',proof.merchantCatalogVerified?'目标 GTT 已开放，模拟商户目录已显示相同的游戏编号和代码。':'目标 GTT 已通过开放检查。',JSON.stringify(proof),Date.now(),id);
    }catch(e){
      const {stage}=db.prepare('SELECT stage FROM gtt_publications WHERE id=?').get(id);
      update.run('failed',stage,String(e.message||'发布失败').slice(0,800),'{}',Date.now(),id);
    }finally{lease.exec('ROLLBACK');}
  }
  return {read,busy:()=>!!task,
    start({conversionId,environmentId,deliverySha256}){
      if(!Number.isSafeInteger(conversionId)||conversionId<1)throw problem(400,'请选择成功的转换任务。');
      const target=environments().find(e=>e.id===environmentId);
      if(!target)throw problem(400,'请选择已配置的 GTT 环境。');
      const game=successfulJob.get(conversionId);
      assertEligible(game);
      if(deliverySha256!==undefined && deliverySha256!==game.delivery_sha256)
        throw problem(409,'所选成品已变化，请刷新验收与发布页面。');
      const prior=db.prepare('SELECT status FROM gtt_publications WHERE conversion_id=? AND environment_id=? ORDER BY id DESC LIMIT 1');
      recover();
      const previous=prior.get(conversionId,environmentId)?.status;
      if(previous==='running'||(previous==='success'&&!refreshSuccess))return read();
      if(task||!lock())throw problem(409,'已有游戏正在发布，请等待当前发布结束。');
      let id;
      try{
        if(!refreshSuccess && prior.get(conversionId,environmentId)?.status==='success'){lease.exec('ROLLBACK');return read();}
        id=transaction(()=>Number(db.prepare("INSERT INTO gtt_publications(conversion_id,environment_id,status,stage,created_at) VALUES(?,?,'running','核验成品',?)").run(conversionId,environmentId,Date.now()).lastInsertRowid));
      }catch(e){lease.exec('ROLLBACK');throw e;}
      controller=new AbortController();
      task=run(id,game,target).finally(()=>{task=null;controller=null;});
      return read();
    },
    async close(){controller?.abort();try{await task;}finally{lease.close();}},
  };
}
