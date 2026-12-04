import {createHash} from 'node:crypto';
import {readFile} from 'node:fs/promises';
import {join} from 'node:path';

const api='/web-api/game-proxy/v2/GameRule/Get';
export async function capturedRules(root,manifest) {
  if (!root) return null;
  if (!manifest.name_zh || /[\\/:]/.test(manifest.name_zh)) throw Error('游戏档案名称无效');
  const dir=join(root,'PG-'+manifest.name_zh);
  const archive=JSON.parse(await readFile(join(dir,'manifest.json'),'utf8'));
  if (archive.target_game?.site!==manifest.capture_game_id || String(archive.target_game.externalId)!==String(manifest.external_id))
    throw Error('规则档案与发布游戏不匹配');
  for(const row of archive.rows.slice().reverse()){
    if(row.method!=='POST'||row.status!==200||new URL(row.url).pathname!==api||
        !/^[a-f0-9]{64}$/.test(row.sha256)||row.body!=='bodies/'+row.sha256+'.json')continue;
    const bytes=await readFile(join(dir,row.body));
    if(createHash('sha256').update(bytes).digest('hex')!==row.sha256)throw Error('规则响应摘要不符');
    const data=JSON.parse(bytes);
    if(data.err!==null||!data.dt?.rtp||!Array.isArray(data.dt.grtpi))continue;
    const path='local-rules/'+row.sha256+'.json';
    const script='('+useLocalRuleFile.toString()+')('+[new URL(row.url).hostname,api,'/'+path].map(x=>JSON.stringify(x)).join(',')+');\n';
    return {bytes,path,script};
  }
  throw Error('此游戏的抓取档案缺少完整规则响应');
}

// 只读本版本的静态规则文件，保留原版页面、排版和按钮。
function useLocalRuleFile(host, api, file) {
  function isRule(input) {
    var u=new URL(input,location.href);
    return (u.origin===location.origin||u.hostname===host) && u.pathname===api;
  }
  var open=XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open=function(method,url){
    if(!isRule(url))return open.apply(this,arguments);
    return open.apply(this,['GET',file].concat(Array.prototype.slice.call(arguments,2,3)));
  };
  var fetch=window.fetch;
  if(fetch)window.fetch=function(input,options){
    if(!isRule(input && input.url || input))return fetch.apply(this,arguments);
    return fetch.call(this,file,{method:'GET',credentials:'same-origin',signal:options && options.signal || input && input.signal});
  };
}
