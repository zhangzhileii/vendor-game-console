import {createHash} from 'node:crypto';
import {readFileSync,realpathSync} from 'node:fs';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {resolve,sep} from 'node:path';

const root=fileURLToPath(new URL('../../../',import.meta.url));
const rules=JSON.parse(readFileSync(new URL('assets.json',import.meta.url),'utf8'));
const digest=b=>createHash('sha256').update(b).digest('hex');

// 仅允许同一目录内入口与主脚本两个摘要同时匹配。不猜测图形回放 JSON。
export function historyAssets(rows) {
  const index=new Map(rows.map(r=>[r.path,r]));
  if(index.size!==rows.length)throw Error('资源路径重复，不能确定 History 插件版本');
  const matched=[],missing=[];
  for(const rule of rules){
    const anchors=Object.entries(rule.anchors);
    if(anchors.length!==2 || !anchors.some(([p])=>p.endsWith('/index.js')))throw Error('History 原件索引缺少双重校验');
    if(!anchors.every(([path,hash])=>index.get(path)?.sha256===hash))continue;
    matched.push(anchors.map(([path])=>path));
    for(const item of rule.assets){
      if(index.has(item.path))continue;
      if(!/^shared\/[a-f0-9]{10}\/[a-f0-9]{10}\.[a-f0-9]{5}\.png$/.test(item.path)||
        !anchors.every(([p])=>p.startsWith(item.path.slice(0,18))))throw Error('History 素材目录不匹配');
      const file=realpathSync(resolve(root,item.file));
      if(!file.startsWith(realpathSync(resolve(root,'games'))+sep))throw Error('原件不在游戏目录');
      const bytes=readFileSync(file);
      if(digest(bytes)!==item.sha256 || bytes.toString('hex',0,8)!=='89504e470d0a1a0a' || bytes[28]!==1)
        throw Error('History 原件摘要或 Adam7 格式不符：'+item.path);
      missing.push({...item,file,bytes,anchor:anchors.find(([p])=>p.endsWith('/index.js'))[0]});
      index.set(item.path,item);
    }
  }
  return {matched,missing};
}
// 旧成品的地址表生成于补图之前。只扩展已校验脚本所在目录，保留其余映射。
export function historyRoutes(bytes,resources,missing){
  if(!missing.length)return bytes;
  let js=bytes.toString('utf8');
  function extend(name,entries){
    const re=new RegExp('^(  var '+name+' = )(\\{[^\\r\\n]*\\})(;\\r?)$','gm');
    if([...js.matchAll(re)].length!==1)throw Error('不能确认原版地址表，请重新转换。');
    js=js.replace(re,(_,prefix,json,end)=>{
      const map=JSON.parse(json);
      for(const [key,value] of entries){
        if(Object.hasOwn(map,key)&&map[key]!==value)throw Error('History 地址映射冲突。');
        map[key]=value;
      }
      return prefix+JSON.stringify(map)+end;
    });
  }
  extend('assetPaths',missing.map(a=>['/'+a.path,1]));
  if(js.includes('var sources =')||js.includes('__missing_capture__')){
    extend('sources',missing.map(a=>{
      const url=resources.find(r=>r.path===a.anchor)?.source;
      if(!url?.endsWith('/'+a.anchor))throw Error('缺少同版本原始脚本来源。');
      return [url.slice(0,-a.anchor.length)+a.path,'/'+a.path];
    }));
  }
  extend('apiPaths',['v2/BetHistory/Get','v2/BetSummary/Get','ServerManager/RefreshWallet',
    'v2/Resources/GetByResourcesTypeIds'].map(p=>['/web-api/game-proxy/'+p,1]));
  return Buffer.from(js);
}

if(process.argv[1] && pathToFileURL(resolve(process.argv[1])).href===import.meta.url){
  const result=historyAssets(JSON.parse(readFileSync(0,'utf8')));
  process.stdout.write(JSON.stringify({...result,missing:result.missing.map(({bytes,...r})=>r)}));
}
