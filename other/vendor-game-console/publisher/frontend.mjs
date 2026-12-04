import {createHash} from 'node:crypto';
import {mkdir,mkdtemp,readFile,realpath,rename,rm,writeFile} from 'node:fs/promises';
import {dirname,extname,join,resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {historyAssets,historyRoutes} from '../../tooling/history/assets.mjs';
import {capturedRules} from './local-rules.mjs';

const sha=data=>createHash('sha256').update(data).digest('hex');
const types={'.js':'application/javascript; charset=utf-8','.json':'application/json; charset=utf-8',
  '.css':'text/css; charset=utf-8','.html':'text/html; charset=utf-8','.png':'image/png','.mp3':'audio/mpeg',
  '.ogg':'audio/ogg','.wav':'audio/wav','.woff':'font/woff','.woff2':'font/woff2','.ttf':'font/ttf',
  '.wasm':'application/wasm','.bin':'application/octet-stream','.plist':'application/xml'};

// 成品的资源索引是公开资源的允许清单。原版 HTML、运行配置和规则证据只能在后端读取。
export async function installFrontend({environment,productDir,manifest,stateDir,componentVersion,signal}) {
  const runtime=environment.runtimeRoot||resolve(environment.projectRoot,'other/runtime/server');
  const {encode}=await import(pathToFileURL(join(runtime,'dist/shared/core.js')));
  const {repairModule}=await import(pathToFileURL(join(runtime,'dist/gateway/assets.js')));
  const index=JSON.parse(await readFile(join(productDir,'frontend/fixtures/resource-index.json'),'utf8'));
  const code=manifest.game_code;
  if(index.game!==code||index.entry!==manifest.provider_game_id+'/index.html')throw Error('原版资源索引的游戏或入口不匹配。');
  const publicPaths=new Map(index.resources.map(r=>[r.path,r]));
  const root=environment.frontendReleasesDir||resolve(environment.projectRoot,'gateway/instance/data/frontend-releases');
  await mkdir(root,{recursive:true});
  const stage=await mkdtemp(join(root,'.preparing-')), files=[],bootstrap=[];
  async function add(group,name,bytes,type,extra){
    const file=join(stage,group,name);
    await mkdir(dirname(file),{recursive:true});
    await writeFile(file,bytes,{flag:'wx'});
    (group==='objects'?files:bootstrap).push({path:name,size:bytes.length,sha256:sha(bytes),type,...extra});
  }
  try{
    let launch;
    const shellHashes=new Map();
    const rules=await capturedRules(environment.ruleArchiveRoot,manifest);
    if(rules)await add('objects',rules.path,rules.bytes,'application/json');
    for(const entry of manifest.files){
      signal.throwIfAborted();
      if(entry.path.startsWith('instance/config/') || entry.path==='instance/service.json'||entry.path==='instance/history-profile.json'){
        const bytes=await readFile(join(productDir,entry.path));
        await add('bootstrap','resources/services/'+code+'/'+entry.path.slice(9),bytes,'application/json');
        continue;
      }
      if(!entry.path.startsWith('frontend/'))continue;
      const name=entry.path.slice(9),ext=extname(name).toLowerCase();
      const captured=publicPaths.get(name);
      const bridge=['local-bootstrap.js','local-frame-clock.js'].includes(name);
      if(!captured&&!bridge&&!name.startsWith('fixtures/'))continue;
      let bytes=await readFile(join(productDir,entry.path));
      const inputSha=sha(bytes);
      if(captured){
        if(captured.sha256!==inputSha||captured.size!==bytes.length)throw Error('原版资源哈希不匹配：'+name);
        publicPaths.delete(name);
      }
      // 旧成品可能在发行阶段才补齐第二份插件脚本。等所有脚本校验完再生成地址表。
      if(name==='local-bootstrap.js'){
        if(launch)throw Error('成品启动脚本重复。');
        launch=bytes;
        continue;
      }
      if(captured||bridge){
        if(!types[ext])throw Error('当前发布器尚未支持此原版资源类型：'+name);
        if(ext!=='.html'){
          if(name.startsWith('shared/')&&name.endsWith('/index.js'))bytes=Buffer.from(repairModule(bytes.toString('utf8')));
          await add('objects',name,bytes,types[ext],{source_sha256:inputSha,processed:sha(bytes)!==inputSha});
        }
      }
      if(ext==='.html'||bridge||name.startsWith('fixtures/'))
        await add('bootstrap','resources/clients/'+code+'/'+name,bytes,types[ext]||'application/octet-stream');
    }
    if(publicPaths.size||!files.length||!bootstrap.some(f=>f.path.endsWith('/'+index.entry)))throw Error('前端版本缺少原版入口或索引指定的资源。');
    // 部分旧版 PG 成品只带启动脚本。按原版请求路径和已核对的内容摘要补齐共享英文资源。
    let supplemented=false;
    const shell='shared/984721902a/';
    if(environment.pgShellAssets && files.some(f=>f.path===shell+'996b5422dd.d7b3e.js')){
      const donorRoot=resolve(environment.pgShellAssets,'../..');
      const indexBytes=await readFile(join(donorRoot,'fixtures/resource-index.json'));
      if(sha(indexBytes)!==environment.pgShellIndexSha256)throw Error('PG 共享素材索引校验不符');
      const directories=new Set(files.map(f=>f.path.slice(0,f.path.lastIndexOf('/'))));
      for(const item of JSON.parse(indexBytes).resources){
        const path=item.path;
        const sharedFile=/^shared\/[0-9a-f]{10}\/([0-9a-f]{10}|builtins\/internal\/(config|index|(?:import|native)\/[0-9a-f]{2}\/[0-9a-f-]+))\.[0-9a-f]{5}\.(js|css|png|json|mp3|ogg)$/;
        if(!sharedFile.test(path) || !directories.has(path.split('/').slice(0,2).join('/')) || files.some(f=>f.path===path))continue;
        const bytes=await readFile(join(donorRoot,path));
        if(sha(bytes)!==item.sha256||bytes.length!==item.size)throw Error('PG 共享资源校验不符：'+path);
        if(path.endsWith('.png')&&bytes[28]!==1)throw Error('PG 共享图片须为交错 PNG：'+path);
        await add('objects',path,bytes,types[extname(path)],{source_sha256:item.source_sha256,processed:item.source_sha256!==item.sha256});
        shellHashes.set(path,item.sha256);
        supplemented=true;
      }
    }
    // 使用已校验的成品原始摘要匹配。发行中 index.js 可能已由 repairModule 改写。
    const original=files.map(f=>({path:f.path,sha256:shellHashes.get(f.path)||f.source_sha256||f.sha256}));
    const confirmed=historyAssets(original).missing;
    if(launch){
      const name='local-bootstrap.js',inputSha=sha(launch);
      let bytes=historyRoutes(launch,index.resources,confirmed);
      if(rules)bytes=Buffer.concat([Buffer.from(rules.script),bytes]);
      await add('objects',name,bytes,types['.js'],{source_sha256:inputSha,processed:sha(bytes)!==inputSha});
      await add('bootstrap','resources/clients/'+code+'/'+name,bytes,types['.js']);
    }
    for(const item of confirmed){
      await add('objects',item.path,item.bytes,'image/png',{source_sha256:item.sha256,processed:false});
      supplemented=true;
    }
    const panelAssets=environment.pgPanelAssets?.[code]||[];
    for(const item of panelAssets){
      const name=item.path;
      if(!/^(shared\/[0-9a-f]{10}|[0-9]+)\/[0-9a-f]{10}\.[0-9a-f]{5}\.(png|json|css)$/.test(name)||
         (!name.startsWith('shared/') && name.split('/')[0]!==String(manifest.provider_game_id)))
        throw Error('规则面板素材路径与游戏不匹配：'+name);
      if(files.some(f=>f.path===name))continue;
      const bytes=await readFile(item.file);
      if(sha(bytes)!==item.sha256)throw Error('本地规则面板素材摘要不符：'+name);
      if(name.endsWith('.png')&&(bytes.length<33||bytes.readUInt32BE(0)!==0x89504e47||bytes[28]!==1))
        throw Error('规则面板图片须为交错 PNG：'+name);
      await add('objects',name,bytes,types[extname(name)],{source_sha256:item.source_sha256,processed:item.sha256!==item.source_sha256});
      supplemented=true;
    }
    for(const group of [files,bootstrap])group.sort((a,b)=>a.path.localeCompare(b.path));
    const data={game:code,client_contract:code+':original-v1',files,bootstrap};
    const content=sha(encode(data));
    const amended=supplemented||!!rules;
    const frontendVersion=amended&&componentVersion?'v1.'+Number.parseInt(content.slice(0,12),16):componentVersion;
    const plan=join(stateDir,amended?'frontend-plan-'+content+'.json':'frontend-plan.json');
    const date=new Date().toISOString(),newPlan={created:date,release:'fe-'+date.replace(/\D/g,'')+'-'+content.slice(0,8)+'-'+manifest.source_sha256.slice(0,6),content};
    try{await writeFile(plan,JSON.stringify(newPlan),{flag:'wx'});}catch(e){if(e.code!=='EEXIST')throw e;}
    const saved=JSON.parse(await readFile(plan));
    if(saved.content!==content||!/^fe-\d{17}-[a-f0-9]{8}-[a-f0-9]{6}$/.test(saved.release))throw Error('同一交付版本的前端安装计划发生变化。');
    const bundle={format:3,kind:'game-client',...data,...(frontendVersion?{component_version:frontendVersion}:{}),created_at:saved.created,release:saved.release,
      prefix:'releases/'+code+'/'+saved.release,content_hash:content};
    const bytes=JSON.stringify(bundle,null,2)+'\n',target=join(root,saved.release);
    await writeFile(join(stage,'manifest.json'),bytes);
    try{await rename(stage,target);}catch(e){
      if(!['EEXIST','ENOTEMPTY','EPERM','EACCES'].includes(e.code))throw e;
      if(await realpath(target)!==target||sha(await readFile(join(target,'manifest.json')))!==sha(bytes))
        throw Error('已安装的前端版本与当前清单不一致。');
      for(const [name,items] of [['objects',files],['bootstrap',bootstrap]])for(const f of items){
        const file=join(target,name,f.path);
        if(await realpath(file)!==file||sha(await readFile(file))!==f.sha256)throw Error('已安装前端文件校验失败：'+f.path);
      }
    }
    return {frontendBundle:saved.release,frontendManifestSha256:sha(bytes)};
  }finally{await rm(stage,{recursive:true,force:true});}
}
