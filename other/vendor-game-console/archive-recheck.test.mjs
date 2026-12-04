import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync,mkdirSync,writeFileSync,rmSync} from 'node:fs';
import {join} from 'node:path';
import {tmpdir} from 'node:os';
import {archiveStatus} from './archive-recheck.mjs';

test('归档复验只展示与已测试版本一致、无发布资格的全库记录',t=>{
  const base=mkdtempSync(join(tmpdir(),'fp-archive-check-'));
  t.after(()=>rmSync(base,{recursive:true,force:true}));
  const state=join(base,'worklist'),out=join(base,'archive-recheck');
  mkdirSync(state);
  mkdirSync(out);
  assert.equal(archiveStatus(state).status,'waiting');
  const stamp='a'.repeat(64),marker=join(state,'verified-adapter-revision.txt');
  const record={schema:1,adapter:stamp,verified_adapter:true,publication_ready:false,rows:[{game:'tes-1'}]};
  const save=data=>writeFileSync(join(out,'status.json'),JSON.stringify(data));
  writeFileSync(marker,stamp);
  save(record);
  assert.deepEqual(archiveStatus(state),record);
  save({...record,publication_ready:true});
  assert.deepEqual(archiveStatus(state).rows,[]);
  save({...record,verified_adapter:false});
  assert.deepEqual(archiveStatus(state).rows,[]);
  save(record);
  writeFileSync(marker,'b'.repeat(64));
  assert.equal(archiveStatus(state).status,'changed');
  assert.deepEqual(archiveStatus(state).rows,[]);
});
