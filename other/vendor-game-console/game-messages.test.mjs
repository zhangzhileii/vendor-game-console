import assert from 'node:assert/strict';
import {test} from 'node:test';
import {mkdtempSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import {createWorklist} from './worklist.mjs';

test('原窗证据随队列持久化，领取隔离且过期可恢复，仅复验后解决',()=>{
  const dir=mkdtempSync(join(tmpdir(),'fp-msg-')); let time=100000,work;
  const ids=['tes-1','tes-2'],opts={stateDir:dir,now:()=>time,captureReader:()=>[]},window='a'.repeat(32),ticket='b'.repeat(32),batch='c'.repeat(32);
  try {
    work=createWorklist(ids,opts);
    const db=new DatabaseSync(join(dir,'worklist.sqlite'));
    try {
      db.prepare("INSERT INTO queue_items(batch_id,game_id,quantity,phase) VALUES(?,'tes-1',1,'current')").run(ticket);
      db.prepare('INSERT INTO queue_slots(window_id,batch_id,position,goal) VALUES(?,?,0,20)').run(window,ticket);
      db.prepare("INSERT INTO spin_runs(window_id,game_id,target,batch_id) VALUES(?,'tes-1',20,?)").run(window,batch);
      work.recordWindowIssue(window,'wallet_delay','本局钱包回执未到',batch);
      work.recordWindowIssue(window,'wallet_delay','本局钱包回执未到',batch);
      assert.throws(()=>work.recordWindowIssue(window,'wallet_delay','旧窗',ticket),/批次/);
      db.prepare("UPDATE spin_runs SET failure_reason='receipt_timeout' WHERE window_id=?").run(window);
      db.prepare("UPDATE queue_slots SET launch_issue='签发失败' WHERE window_id=?").run(window);
      db.prepare("INSERT INTO adaptation_tasks(game_id,version,kind,reason,window_id,batch_id,updated) VALUES('tes-1','v1','needs_adapter','缺少同版字段',?,?,1)").run(window,batch);
      db.exec("INSERT INTO conversion_jobs(game_id,revision,status,message,created_at) VALUES('tes-1','v1','failed','同款验算差异',1)");
      let page=work.gameMessages({gameId:'tes-1',limit:3});
      assert.equal(page.messages.length,3);
      assert.equal(page.messages[0].sources[0].ticketId,ticket);
      assert.equal(page.messages[0].occurrences,1);
      assert.deepEqual(work.gameMessages({gameId:'tes-1',after:page.nextAfter}).messages.map(m=>m.stage),['adapter','conversion']);
      assert.equal(work.gameMessages({gameId:'tes-2'}).messages.length,0);
      const a={action:'claim',gameId:'tes-1',worker:'巡检1',id:page.messages[0].id};
      const first=work.changeGameMessage(a); assert.ok(first.leaseToken);
      assert.deepEqual(work.changeGameMessage(a),{message:null});
      assert.throws(()=>work.changeGameMessage({...a,gameId:'tes-2',action:'resolve',leaseToken:first.leaseToken}),/归属/);
      work.changeGameMessage({...a,action:'release',leaseToken:first.leaseToken,evidence:'需用本窗钱包核对已扣未回的回合'});
      const resumed=work.changeGameMessage(a);
      assert.match(resumed.message.repairNote,/本窗钱包/);
      time+=600001; const second=work.changeGameMessage({...a,worker:'巡检2'});
      assert.notEqual(first.leaseToken,second.leaseToken);
      assert.throws(()=>work.changeGameMessage({...a,action:'resolve',leaseToken:first.leaseToken}),/归属/);
      assert.throws(()=>work.changeGameMessage({...a,action:'resolve',leaseToken:second.leaseToken,evidence:''}),/复验/);
      work.changeGameMessage({...a,action:'resolve',leaseToken:second.leaseToken,evidence:'本窗第17局的回执已经核对落盘'});
      assert.equal(work.gameMessages({gameId:a.gameId,status:'resolved'}).messages.length,1);
      work.recordWindowIssue(window,'wallet_delay','本局钱包回执未到',batch);
      assert.ok(work.gameMessages({gameId:a.gameId}).messages.some(m=>m.code==='wallet_delay'&&m.id!==a.id));
    } finally {db.close();}
    work.dispose();work=createWorklist(ids,opts);
    assert.equal(work.gameMessages({gameId:'tes-1',status:'all'}).messages.length,6);
  } finally {work?.dispose();rmSync(dir,{recursive:true,force:true});}
});
