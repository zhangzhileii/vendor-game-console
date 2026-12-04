import {test} from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync,mkdirSync,readFileSync,rmSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join,dirname} from 'node:path';
import {registerLocalGame} from './catalog.mjs';

test('发布登记保留编号、来源及每个前端版本的协议绑定',async t=>{
  const projectRoot=mkdtempSync(join(tmpdir(),'fp-publication-catalog-'));
  t.after(()=>{
    assert.equal(dirname(projectRoot),tmpdir());
    rmSync(projectRoot,{recursive:true,force:true});
  });
  const runtimeRoot=join(projectRoot,'runtime'), state=join(projectRoot,'private');
  const catalogFile=join(state,'catalog.json'), environment={projectRoot,runtimeRoot,catalogFile};
  const save=(file,value)=>{mkdirSync(dirname(file),{recursive:true});writeFileSync(file,value);};
  save(join(runtimeRoot,'package.json'),'{"type":"module"}');
  save(join(runtimeRoot,'dist/gateway/catalog.js'),'export const builtInGameCodes=["original"]; export function refreshGameCatalog() {}');
  save(join(runtimeRoot,'config/captured-games.json'),JSON.stringify([{code:'original',brand:'PG',sourceSite:'other.example',externalId:'83'}]));
  const input=(code,digest)=>{
    const dir=join(state,'products',code,digest);
    save(join(dir,'instance/service.json'),JSON.stringify({id:code,capture:{code,brand:'PG',sourceSite:'fp',externalId:'83'}}));
    return {environment,productDir:dir,manifest:{kind:'gtt-game-source',brand:'PG',external_id:'83',capture_game_id:'tes-83',
      game_code:code,name_zh:'样本',name_en:'Sample',source_sha256:digest}};
  };
  const one=input('fp-sample','a'.repeat(64)), two=input('fp-sample','b'.repeat(64));
  const first=await registerLocalGame({...one,frontendBundle:'release-a'});
  assert.equal(first.gameId,2);
  assert.deepEqual(await registerLocalGame({...one,frontendBundle:'release-a'}),first);
  await assert.rejects(registerLocalGame({...two,frontendBundle:'release-a'}),/其他成品/);
  assert.equal((await registerLocalGame({...two,frontendBundle:'release-b'})).gameId,first.gameId);
  await assert.rejects(registerLocalGame({...input('different','c'.repeat(64)),frontendBundle:'release-c'}),/其他游戏代码/);
  const doc=JSON.parse(readFileSync(catalogFile));
  assert.deepEqual(doc.codes,['original','fp-sample']);
  assert.deepEqual(doc.games[0].versions,{'release-a':'a'.repeat(64),'release-b':'b'.repeat(64)});
});
