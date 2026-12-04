import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {mkdtemp, mkdir, writeFile, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {runInNewContext} from 'node:vm';
import {capturedRules} from './local-rules.mjs';

test('规则页读取本版本文件，其他游戏请求沿用原路径与方法', async t => {
  const root=await mkdtemp(join(tmpdir(),'gtt-rules-'));
  t.after(()=>rm(root,{recursive:true,force:true}));
  const dir=join(root,'PG-样本'), manifest={name_zh:'样本',capture_game_id:'tes-3',external_id:'3'};
  const bytes=Buffer.from(JSON.stringify({dt:{grtpi:[],rtp:{Default:{min:95,max:95}}},err:null}));
  const sha256=createHash('sha256').update(bytes).digest('hex');
  const api='https://source.example/web-api/game-proxy/v2/GameRule/Get';
  const row={url:api,method:'POST',status:200,sha256,body:'bodies/'+sha256+'.json'};
  await mkdir(join(dir,'bodies'),{recursive:true});
  await writeFile(join(dir,row.body),bytes);
  await writeFile(join(dir,'manifest.json'),JSON.stringify({target_game:{site:'tes-3',externalId:'3'},rows:[row]}));
  const rules=await capturedRules(root,manifest);
  assert.deepEqual(rules.bytes,bytes);
  class XHR {open(...args){return args;}}
  const window={fetch:(url,options)=>[url,options.method]};
  runInNewContext(rules.script,{URL,XMLHttpRequest:XHR,window,location:new URL('http://g3.localhost/')});
  assert.deepEqual(new XHR().open('POST',api+'?v=2',true),['GET','/'+rules.path,true]);
  assert.deepEqual(window.fetch(api,{method:'POST'}),['/'+rules.path,'GET']);
  const spin='https://source.example/game-api/other/v2/Spin';
  assert.deepEqual(new XHR().open('POST',spin,true),['POST',spin,true]);
  assert.deepEqual(window.fetch(spin,{method:'POST'}),[spin,'POST']);
  await assert.rejects(capturedRules(root,{...manifest,external_id:'4'}),/不匹配/);
  await writeFile(join(dir,row.body),'{}');
  await assert.rejects(capturedRules(root,manifest),/摘要不符/);
});
