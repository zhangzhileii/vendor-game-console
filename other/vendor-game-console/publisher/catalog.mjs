import {randomUUID} from 'node:crypto';
import {existsSync,readFileSync,realpathSync,renameSync,unlinkSync,writeFileSync} from 'node:fs';
import {dirname,join,resolve} from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import {pathToFileURL} from 'node:url';

const requireValue=(value,message)=>{if(!value)throw Error(message);};
export async function registerLocalGame({environment,productDir,manifest,signal,frontendBundle}) {
  signal?.throwIfAborted();
  const runtime=resolve(environment.runtimeRoot||join(environment.projectRoot,'other/runtime/server'));
  const index=resolve(environment.catalogFile||process.env.GTT_PUBLISHED_GAMES_FILE||
    join(environment.projectRoot,'gateway/instance/data/fp-published/catalog.json'));
  const code=manifest.game_code, digest=manifest.source_sha256, externalId=String(manifest.external_id);
  requireValue(manifest.kind==='gtt-game-source'&&manifest.brand==='PG'&&/^[1-9][0-9]{0,9}$/.test(externalId)&&
    manifest.capture_game_id==='tes-'+externalId&&typeof code==='string'&&/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(code)&&code.length<=80&&
    /^[a-f0-9]{64}$/.test(digest)&&typeof frontendBundle==='string'&&/^[a-zA-Z0-9._-]{1,160}$/.test(frontendBundle),
    '游戏的 FP 身份或发布版本无效。');
  const target=resolve(dirname(index),'products',code,digest);
  requireValue(resolve(productDir)===target && realpathSync(target)===target,'发布目录与已验证的成品版本不一致。');
  const load=file=>JSON.parse(readFileSync(file,'utf8'));
  const profile=load(join(target,'instance/service.json'));
  requireValue(profile.id===code && profile.capture?.code===code && profile.capture?.brand===manifest.brand &&
    profile.capture?.sourceSite==='fp'&&String(profile.capture?.externalId)===externalId,'成品服务描述与发布身份不一致。');
  const platform=await import(pathToFileURL(join(runtime,'dist/gateway/catalog.js')).href);
  requireValue(typeof platform.refreshGameCatalog==='function'&&Array.isArray(platform.builtInGameCodes),
    '请先为目标 GTT 安装支持热加载游戏目录的版本，再重试发布。');
  const base=platform.builtInGameCodes, captures=load(join(runtime,'config/captured-games.json'));
  const db=new DatabaseSync(resolve(dirname(index),'catalog-writer.sqlite3'));
  const temporary=index+'.'+randomUUID()+'.tmp';
  try {
    db.exec('PRAGMA busy_timeout=10000; BEGIN IMMEDIATE');
    const doc=existsSync(index)?load(index):{version:1,games:[]};
    requireValue(doc.version===1&&Array.isArray(doc.games),'已有热加载目录格式无效。');
    const codes=(doc.codes||[]).slice();
    requireValue(Array.isArray(codes)&&codes.every(c=>typeof c==='string')&&new Set(codes).size===codes.length,'已有平台游戏顺序无效。');
    for(const c of base)if(!codes.includes(c))codes.push(c);
    for(const row of doc.games){
      if(codes[row.id-1]===row.code)continue;
      requireValue(row.id===codes.length+1&&!codes.includes(row.code),'已有平台游戏的编号发生冲突。');
      codes.push(row.code);
    }
    const identity=g=>g.brand==='PG'&&g.sourceSite==='fp'&&String(g.externalId)===externalId;
    const existing=doc.games.find(g=>g.code===code), fixed=captures.find(g=>g.code===code);
    requireValue(![...captures,...doc.games].some(g=>identity(g)&&g.code!==code),'同一 FP 来源的厂商和外部 ID 已登记为其他游戏代码。');
    requireValue((!base.includes(code)||(fixed&&identity(fixed)))&&(!existing||identity(existing)),'游戏代码已归属于其他来源或游戏。');
    const row=existing||{id:codes.includes(code)?codes.indexOf(code)+1:codes.length+1,code,externalId,
      brand:'PG',sourceSite:'fp',minorUnit:100,title:manifest.name_zh||manifest.name_en||code,
      nameZh:manifest.name_zh||'',nameEn:manifest.name_en||'',versions:{}};
    if(!existing)doc.games.push(row);
    requireValue(!row.versions[frontendBundle]||row.versions[frontendBundle]===digest,'同一前端版本已绑定其他成品，无法替换。');
    if(row.versions[frontendBundle]!==digest || !doc.codes){
      row.versions[frontendBundle]=digest;
      if(!codes.includes(code))codes.push(code);
      doc.codes=codes;
      signal?.throwIfAborted();
      writeFileSync(temporary,JSON.stringify(doc,null,2)+'\n',{flag:'wx',mode:0o600});
      renameSync(temporary,index);
    }
    db.exec('COMMIT');
    return {gameId:row.id,gameCode:row.code,frontendBundle};
  } finally {
    if(existsSync(temporary))unlinkSync(temporary);
    db.close();
  }
}
