import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {DatabaseSync} from 'node:sqlite';
import {mkdtempSync,mkdirSync,readFileSync,rmSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {dirname,join} from 'node:path';
import test from 'node:test';
import {createPublications} from './publication-jobs.mjs';

test('只向指定环境发布已核验成品，阻止篡改与重复发布',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'fp-publication-'));
  const db=new DatabaseSync(':memory:');
  for(const v of ['0006','0007','0008'])db.exec(readFileSync(new URL('./worklist-'+v+'.sql',import.meta.url),'utf8'));
  db.exec("ALTER TABLE conversion_jobs ADD COLUMN delivery_mode TEXT NOT NULL DEFAULT 'verified'");
  db.exec("ALTER TABLE conversion_jobs ADD COLUMN checks_json TEXT NOT NULL DEFAULT '{}'");
  db.exec("ALTER TABLE conversion_jobs ADD COLUMN artifact_json TEXT");
  const sha=b=>createHash('sha256').update(b).digest('hex');
  const game='tes-42', revision=sha('原始记录');
  const manifest={kind:'gtt-game-source',game_code:'sample',capture_game_id:game,archive_revision:revision,
    verification:{player_spin_http:'passed'},service_profile:'instance/service.json',round_evidence:'docs/逐局验收.json',files:[]};
  for(const file of [manifest.service_profile,manifest.round_evidence,'start.mjs','package.json']){
    const path=join(dir,file);mkdirSync(dirname(path),{recursive:true});writeFileSync(path,'{}');
    manifest.files.push({path:file,bytes:2,sha256:sha('{}')});
  }
  const bytes=JSON.stringify(manifest),file=join(dir,'GTT交付清单.json');writeFileSync(file,bytes);
  db.prepare("INSERT INTO conversion_jobs(id,game_id,status,revision,created_at,delivery_sha256) VALUES(1,?,'success',?,0,?)").run(game,revision,sha(bytes));
  let calls=0;
  const service=createPublications({db,transaction:fn=>fn(),lockFile:join(dir,'lock.sqlite'),root:dir,manifestPath:()=>file,
    targets:()=>[{id:'test',name:'隔离验收'}],runner:async({onProgress})=>{
      calls++;onProgress(80,'核对目标版本');
      return {gameId:42,gameCode:'sample',serviceVersion:'s1',frontendVersion:'f1'};
    }});
  t.after(async()=>{await service.close();db.close();rmSync(dir,{recursive:true,force:true});});
  async function finish(){
    for(let i=0;i<200&&service.busy();i++)await new Promise(done=>setTimeout(done,5));
    assert(!service.busy());return service.read().jobs[0];
  }
  assert.throws(()=>service.start({conversionId:1,environmentId:'unknown'}),/请选择/);
  const request={conversionId:1,environmentId:'test'};
  const evidence={local_playable:'passed',all_features:'passed',source_wallet:'passed',history:'passed',
    full_verification:'passed',delivery:'passed'};
  const checks=value=>db.prepare('UPDATE conversion_jobs SET checks_json=? WHERE id=1').run(JSON.stringify(value));
  assert.throws(()=>service.start(request),/History · 待核对/);
  checks({...evidence, history:'failed'});
  assert.throws(()=>service.start(request),/History · 未通过/);
  checks({...evidence, source_wallet:'pending'});
  assert.throws(()=>service.start(request),/原站钱包 · 待核对/);
  assert.equal(service.read().jobs.length,0);
  checks(evidence);
  assert.throws(()=>service.start({...request,deliverySha256:'f'.repeat(64)}),/所选成品已变化/);
  writeFileSync(join(dir,'start.mjs'),'[]');
  service.start(request);assert.equal((await finish()).status,'failed');assert.equal(calls,0);
  writeFileSync(join(dir,'start.mjs'),'{}');
  db.prepare("UPDATE conversion_jobs SET delivery_mode='manual' WHERE id=1").run();
  assert.throws(()=>service.start(request),/人工跳过/);
  assert.equal(calls,0);
  db.prepare("UPDATE conversion_jobs SET delivery_mode='verified' WHERE id=1").run();
  db.prepare("INSERT INTO conversion_jobs(id,game_id,status,revision,created_at,delivery_sha256) VALUES(2,?,'success',?,0,?)")
    .run(game,revision,sha('新一版'));
  assert.throws(()=>service.start(request),/当前成品/);
  db.exec('DELETE FROM conversion_jobs WHERE id=2');
  service.start(request);service.start(request);
  assert.equal((await finish()).status,'success');
  service.start(request);assert.equal(calls,1);assert.equal(service.read().jobs.length,2);
});
