import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import test from 'node:test';
import { createCallbacks } from './callbacks.mjs';
import { createWorklist } from './worklist.mjs';
import { checkCallbackMigrations, migrateCallbackDatabase } from './callbacks-migrations.mjs';

function scenario(t, overrides = {}) {
  const folder = mkdtempSync(join(tmpdir(), 'tes-test-wallet-'));
  const config = { stateDir: folder, operatorToken: 'test-operator', secretKey: 'test-key', currency: 'USD', initialBalance: '20.1234', ...overrides };
  const auth = { operator_token: config.operatorToken, secret_key: config.secretKey };
  const clock = { ts: 1720000000000 };
  const instances = [];
  const open = (opts = {}) => {
    const instance = createCallbacks({ ...config, ...opts }, { now: () => clock.ts });
    instances.push(instance);
    return instance;
  };
  t.after(() => {
    for (const instance of instances) instance.dispose();
    rmSync(folder, { recursive: true, force: true });
  });
  const wallet = open();
  const call = (name, body) => wallet.handle('/api/v1/callbacks/fp/' + name, { ...auth, ...body });
  return { auth, clock, open, wallet, call, config };
}

function round(player, changes = {}) {
  return { player_name: player, game_id: 'G1', bet_id: 'r1', parent_bet_id: 'parent', bet_amount: '1.0004',
    win_amount: '0.1001', transfer_amount: '-0.9003', updated_time: 1720000000000, ...changes };
}

test('原版明确拒绝后只在同窗票据与恢复余额均对上时释放，已入账和迟到回执保持幂等',async t=>{
  const {wallet,call} = scenario(t,{initialBalance:100});
  const win='a'.repeat(32), attempt='b'.repeat(32), next='c'.repeat(32);
  const {playerName}=wallet.issue(win,'2');
  const book=createWorklist(['tes-2'],{captureReader:async()=>[],withUnsettledRejection:wallet.withUnsettledRejection});
  t.after(()=>book.dispose());
  await book.change({action:'spinTarget',target:3},'tab');
  book.spinTarget(win,'tes-2');
  const command=(action,data={})=>book.spinCommand(win,{action,...data},wallet.confirmedSpinRounds);
  const transfer=(bet,parent)=>call('cashTransferInOut',round(playerName,{game_id:'2',bet_id:bet,parent_bet_id:parent,
    bet_amount:2,win_amount:1,transfer_amount:-1}));
  command('ready');
  assert.equal(command('claim',{expected:0,attempt}).granted,true);
  assert.equal(transfer('1001','1000').code,0);
  assert.equal(command('read').confirmed,1);
  assert.equal(command('claim',{expected:1,attempt:next}).granted,true);
  const retry={expected:1,attempt:next,rejectedSid:'2000',recoveredBalance:99};
  for (const wrong of [{attempt},{expected:0},{rejectedSid:'1001'},{rejectedSid:'1000'},{recoveredBalance:100}])
    assert.equal(command('release_rejected',{...retry,...wrong}).phase,'awaiting');
  assert.throws(()=>command('release_rejected',{...retry,rejectedSid:'x'}));
  const {rejectedSid,...declined}=retry;
  for (const wrong of [{lastSettledSid:'1000'},{lastSettledSid:'1001',recoveredBalance:98}])
    assert.equal(command('release_rejected',{...declined,...wrong}).phase,'awaiting');
  assert.equal(command('release_rejected',{...declined,lastSettledSid:'1001'}).phase,'ready');
  assert.equal(command('claim',{expected:1,attempt:next}).granted,true);
  assert.equal(command('release_rejected',retry).phase,'ready');
  assert.equal(command('release_rejected',retry).confirmed,1);
  assert.equal(wallet.confirmedSpinRounds(win),1);
  assert.equal(command('claim',{expected:1,attempt}).granted,true);
  assert.equal(transfer('3000','3000').code,0);
  assert.equal(command('release_rejected',{...retry,attempt,rejectedSid:'3000'}).confirmed,2);
  assert.equal(command('claim',{expected:2,attempt:next}).granted,true);
  wallet.close(win);
  assert.equal(command('release_rejected',{...retry,expected:2,recoveredBalance:98}).phase,'awaiting');
});

test('清零后的游戏计数只认新窗，旧窗迟到回执仍可逐局核对', t => {
  const {wallet,call,open} = scenario(t);
  const old = wallet.issue('old-window','G1');
  assert.equal(call('cashTransferInOut',round(old.playerName)).code,0);
  const cut = 1;
  assert.equal(wallet.confirmedRoundsByGame(cut).get('G1') || 0,0);
  const fresh = wallet.issue('new-window','G1');
  const transfer = (player,bet,parent) => call('cashTransferInOut',round(player,{bet_id:bet,parent_bet_id:parent}));
  assert.equal(transfer(old.playerName,'old-late','old-parent').code,0);
  assert.equal(transfer(fresh.playerName,'new-bet','new-parent').code,0);
  assert.equal(transfer(fresh.playerName,'new-bet','new-parent').code,0);
  assert.equal(wallet.confirmedRoundsByGame(cut).get('G1'),1);
  assert.equal(wallet.confirmedRoundsByGame().get('G1'),3);
  assert.equal(wallet.confirmedSpinRounds('old-window'),2);
  assert.equal(open().confirmedRoundsByGame(cut).get('G1'),1);
});

test('超时后按同窗原包核对全部漏记父局，余额、顺序或收益不一致时保持暂停', async t=>{
  const {wallet,call}=scenario(t,{initialBalance:100});
  const win='e'.repeat(32), batch='a'.repeat(32);
  const {playerName}=wallet.issue(win,'2');
  const source={game_id:'tes-2',windows:[{id:batch,fp_window_id:win,state:'recording'}],
    open_windows:[{id:win,ready:true}],protocol_evidence:[{game_id:'tes-2',window_id:win,batch_id:batch,
      entry_row:8,last_spin_row:12,reward_activity:0,source_sha256:'a'.repeat(64),observed_at:new Date().toISOString()}]};
  const book=createWorklist(['tes-2'],{captureReader:async()=>[source],withUnsettledRejection:wallet.withUnsettledRejection});
  t.after(()=>book.dispose());
  const cmd=(action,data={})=>book.spinCommand(win,{action,batch,...data},wallet.confirmedSpinRounds);
  await book.change({action:'spinTarget',target:4,mode:'fixed'},'tab');
  book.spinTarget(win,'tes-2');
  cmd('read');
  cmd('ready');
  const park=expected=>cmd('recovery_exhausted',{
    expected,phase:'ready',seconds:20,retries:2,lastRow:12,activity:0,
  });
  await book.read('tab');
  assert.equal(park(0).reason,'game_stalled');
  for(const id of ['1000','2000']) {
    assert.equal(call('cashTransferInOut',round(playerName,{game_id:'2',bet_id:id,parent_bet_id:id,
      bet_amount:2,win_amount:0,transfer_amount:-2})).code,0);
  }
  const stamp='b'.repeat(64);
  const first={parent:'1000',ledger:[['1000',20000,0,980000]]};
  const last={parent:'2000',ledger:[['2000',20000,0,960000]]};
  const proof={entry:8,row:12,stamp,terminalSid:'2000',balance:96,hashes:[stamp],settlements:[first,last]};
  const verify=(observed,expected=0)=>cmd('recover_settled',{expected,proof:observed});
  for(const wrong of [{entry:7},{row:11},{balance:95},{settlements:[last]},
    {settlements:[last,first]},{settlements:[{...first,ledger:[['1000',20000,1,980000]]},last]}])
    assert.equal(verify({...proof,...wrong}).phase,'failed');
  const accepted=verify(proof);
  assert.equal(accepted.walletMatched,true);
  assert.equal(accepted.confirmed,2);
  assert.equal(accepted.phase,'ready');
  assert.equal(park(2).reason,'game_stalled');
  assert.equal(verify({...proof,settlements:[last]},2).phase,'failed','同一回包不能反复唤醒停滞窗口');
  const accept=book.prepareRefreshChecks([{id:win,batch}]);
  const fresh={...proof,entry:18,settlements:[last]};
  Object.assign(source.protocol_evidence[0],{entry_row:18,last_spin_row:0,round_open:null,
    checks:{startup:true,gameInfo:true},observed_at:new Date(Date.now()+1000).toISOString()});
  await book.read('tab');
  assert.equal(verify(fresh,2).phase,'failed','未获受理的刷新不能复用旧末局');
  accept();
  assert.equal(verify({...fresh,balance:95},2).phase,'failed','重新入场仍须核对钱包');
  const resumed=verify(fresh,2);
  assert.equal(resumed.phase,'ready');
  assert.equal(resumed.confirmed,2,'新入场只恢复操作，不重复计数');
  assert.equal(cmd('recovery_exhausted',{expected:2,phase:'ready',seconds:20,retries:2,lastRow:0,activity:0}).phase,'failed');
  assert.equal(verify(fresh,2).phase,'failed','一次受理只能恢复一次');
  assert.equal(wallet.confirmedSpinRounds(win),2);
});

test('归档续抓复核旧钱包的末笔回执、付费局数和余额，拒绝局或迟到账会撤销准入',t=>{
  const {wallet,call}=scenario(t,{initialBalance:100});
  const win='f'.repeat(32), player=wallet.issue(win,'53').playerName;
  const transfer=(bet,parent)=>call('cashTransferInOut',round(player,{game_id:'53',bet_id:bet,parent_bet_id:parent,
    bet_amount:2,win_amount:0,transfer_amount:-2}));
  assert.equal(transfer('103','100').code,0);
  const p={window:win,game:'tes-53',proofType:'vendor_rejected',expected:1,rejectedSid:'111',
    recoveredBalance:98,lastSettledSid:'103'};
  assert.equal(wallet.matchesArchivedSettlement(p),false);
  wallet.close(win);
  assert.equal(wallet.matchesArchivedSettlement(p),true);
  for (const different of [{game:'tes-4'},{expected:0},{recoveredBalance:97},{lastSettledSid:'101'},{rejectedSid:'100'}])
    assert.equal(wallet.matchesArchivedSettlement({...p,...different}),false);
  assert.equal(wallet.matchesArchivedSettlement({...p,proofType:'reward_settled',rejectedSid:null}),true);
  assert.equal(transfer('111','111').code,0);
  assert.equal(wallet.matchesArchivedSettlement(p),false);
});

test('新测试钱包默认 999999，连续千局扣款、重连和历史钱包按实际余额核算', t => {
  const {wallet, open, auth} = scenario(t,{initialBalance:'1000.00'});
  const old = wallet.issue('old-window','G1');
  const stake = {bet_amount:'2.50',win_amount:'0',transfer_amount:'-2.50'};
  const oldReceipt = wallet.handle('/api/CashTransferInOut',{...auth,...round(old.playerName,stake)});
  assert.equal(oldReceipt.data.balance_amount,997.5);

  const upgraded = open({initialBalance:undefined});
  const player = upgraded.issue('new-window','G1');
  const balance = name => upgraded.handle('/api/CashGet',{...auth,player_name:name}).data.balance_amount;
  assert.equal(upgraded.handle('/api/VerifySession',{...auth,operator_player_session:player.token}).data.balance_amount,999999);
  for (let i=1;i<=1000;i++) {
    const receipt = round(player.playerName,{...stake,bet_id:'bet-'+i,parent_bet_id:'round-'+i});
    assert.equal(upgraded.handle('/api/CashTransferInOut',{...auth,...receipt}).data.balance_amount,999999-i*2.5);
  }
  assert.equal(upgraded.issue('new-window','G1').existing,true);
  assert.equal(balance(player.playerName),997499);
  assert.equal(balance(old.playerName),997.5);
});

test('每窗口独立签发，支持商户实际路径，币种和四位余额正确，错用凭据不返回信息', t => {
  const { wallet, call, open } = scenario(t);
  const a = wallet.issue('w1', 'G1'), b = wallet.issue('w2', 'G1');
  assert.match(a.token, /^[a-f0-9]{32}$/);
  assert.notEqual(a.playerName, b.playerName);
  assert.notEqual(a.token, b.token);
  assert.deepEqual(wallet.issue('w1', 'G1'), { ...a, existing: true });
  assert.throws(() => wallet.issue('w1', 'G2'));
  const verify = call('verifySession', { operator_player_session: a.token });
  assert.deepEqual(verify, { code: 0, msg: null, data: { currency: 'USD', player_name: a.playerName, balance_amount: 20.1234 } });
  assert.equal(call('cashGet', { player_name: b.playerName }).data.currency_code, 'USD');
  assert.equal(call('verifySession', { operator_player_session: '0'.repeat(32) }).code, 1300);
  assert.equal(call('verifySession', { operator_player_session: '**' }).code, 1300);
  assert.equal(call('cashGet', { player_name: 'absent' }).code, 3004);
  assert.equal(call('cashTransferInOut', round('absent')).code, 3004);
  assert.equal(call('cashGet', { player_name: a.playerName, secret_key: 'wrong' }).code, 1204);
  const disabled = open({ operatorToken: '', secretKey: '' });
  assert.equal(disabled.handle('/api/VerifySession', { operator_token: '', secret_key: '', operator_player_session: a.token }).code, 1204);
  assert.throws(() => disabled.issue('w1', 'G1'));
});

test('四位金额原子结算、重复恢复同一回执，冲突、超额及错误精度不修改余额', t => {
  const { wallet, call, clock } = scenario(t);
  const a = wallet.issue('w1', 'G1'), b = wallet.issue('w2', 'G1');
  const first = call('cashTransferInOut', round(a.playerName));
  assert.equal(first.code, 0);
  assert.equal(wallet.confirmedRoundsByGame().get('G1'),1);
  assert.equal(first.data.balance_amount, 19.2231);
  clock.ts += 500;
  const next = call('cashTransferInOut', round(a.playerName, { bet_id: 'r2' }));
  assert.equal(next.data.balance_amount, 18.3228);
  assert.equal(wallet.confirmedRoundsByGame().get('G1'),1);
  assert.deepEqual(call('cashTransferInOut', round(a.playerName)), first);
  assert.equal(call('cashTransferInOut', round(a.playerName, { parent_bet_id: 'changed' })).code, 3001);
  assert.equal(call('cashTransferInOut', round(b.playerName)).code, 3001);
  assert.equal(call('cashTransferInOut', round(b.playerName, { bet_id: 'r3' })).code, 3001);
  for (const [changes, code] of [
    [{ bet_amount: '2000', win_amount: 0, transfer_amount: -2000 }, 3202],
    [{ bet_amount: '0.00001' }, 3001], [{ win_amount: '-1' }, 3001], [{ transfer_amount: '0' }, 3001],
    [{ game_id: 'G2' }, 1402], [{ bet_id: {} }, 3001],
    [{ updated_time: undefined }, 3001], [{ updated_time: null }, 3001], [{ updated_time: 0 }, 3001],
  ]) assert.equal(call('cashTransferInOut', round(a.playerName, { bet_id: 'new', ...changes })).code, code);
  assert.equal(call('cashGet', { player_name: a.playerName }).data.balance_amount, 18.3228);
  assert.equal(call('cashGet', { player_name: b.playerName }).data.balance_amount, 20.1234);
});

test('商户四条路径兼容，预下注只检查测试余额并返回缺少充值和流水输入的回退值', t => {
  const { wallet, auth, call, clock } = scenario(t);
  const a = wallet.issue('w1', 'G1');
  const pre = { player_name: a.playerName, bet_amount: '1.0001', type: 'NORMAL', timestamp: clock.ts };
  for (const route of ['/api/PreBetDecision', '/api/v1/callbacks/fp/preBetDecision']) {
    assert.deepEqual(wallet.handle(route, { ...auth, ...pre }), { code: 0, msg: null, data: { maxWinMulti: [-1, 0] } });
  }
  assert.equal(call('preBetDecision', { ...pre, bet_amount: '20.1235' }).code, 3202);
  assert.equal(call('preBetDecision', { ...pre, type: 'OTHER' }).code, 3001);
  assert.equal(call('preBetDecision', { ...pre, timestamp: undefined }).code, 3001);
  assert.equal(wallet.handle('/api/VerifySession', { ...auth, operator_player_session: a.token }).code, 0);
  assert.equal(wallet.handle('/api/CashGet', { ...auth, player_name: a.playerName }).data.balance_amount, 20.1234);
  assert.equal(wallet.handle('/api/CashTransferInOut', { ...auth, ...round(a.playerName) }).code, 0);
});

test('关闭与超时终止会话验证，延迟回调限期结算，已处理单据可跨重启重放', t => {
  const { wallet, open, call, clock, auth } = scenario(t, { sessionTtlSeconds: 60, settlementGraceSeconds: 5 });
  const a = wallet.issue('w1', 'G1'), b = wallet.issue('w2', 'G1');
  wallet.close('w1');
  assert.equal(call('verifySession', { operator_player_session: a.token }).code, 1300);
  assert.equal(call('preBetDecision', { player_name: a.playerName, timestamp: clock.ts, type: 'NORMAL', bet_amount: 1 }).code, 1300);
  const r = call('cashTransferInOut', round(a.playerName));
  assert.equal(r.code, 0);
  clock.ts += 6_000;
  assert.equal(call('cashTransferInOut', round(a.playerName, { bet_id: 'too-late' })).code, 1300);
  wallet.dispose();
  const restarted = open();
  assert.deepEqual(restarted.handle('/api/CashTransferInOut', { ...auth, ...round(a.playerName) }), r);
  assert.deepEqual(restarted.issue('w2', 'G1'), { ...b, existing: true });
  clock.ts += 61_000;
  assert.equal(restarted.handle('/api/VerifySession', { ...auth, operator_player_session: b.token }).code, 1300);
});

test('预下注校验全额可用余额，合并结算只在净转账后余额为负时返回 3202', t => {
  const { wallet, call, clock } = scenario(t, { initialBalance: '2.0000' });
  const { playerName } = wallet.issue('w1', 'G1');
  const pre = { player_name: playerName, timestamp: clock.ts, type: 'NORMAL' };
  assert.equal(call('preBetDecision', { ...pre, bet_amount: '2.0001' }).code, 3202);
  assert.equal(call('preBetDecision', { ...pre, bet_amount: '2.0000' }).code, 0);
  const r = round(playerName, { bet_amount: 5, win_amount: 3, transfer_amount: -2 });
  assert.equal(call('cashTransferInOut', r).data.balance_amount, 0);
  assert.equal(call('cashTransferInOut', { ...r, bet_id: 'r2', win_amount: '4.9999', transfer_amount: '-0.0001' }).code, 3202);
  assert.equal(call('cashGet', { player_name: playerName }).data.balance_amount, 0);
});

test('首次登记、只读校验、无损接管旧账本，并拒绝错误校验和或结构', t => {
  const { wallet, config, open, call, auth } = scenario(t);
  const { playerName } = wallet.issue('w1', 'G1');
  const r = round(playerName);
  const oldReceipt = call('cashTransferInOut', r);
  wallet.dispose();
  const db = new DatabaseSync(join(config.stateDir, 'tes-test-wallet.sqlite'));
  try {
    const initial = checkCallbackMigrations(db);
    assert.equal(initial[0].source, 'applied');
    assert.match(initial[0].sha256, /^[a-f0-9]{64}$/);
    assert.deepEqual(initial.map(row => row.version), [1, 2, 3]);
    db.exec('DROP INDEX receipt_spin_round; DROP TABLE launch_rejections; DELETE FROM callback_schema_migrations WHERE version>=2');
    assert.throws(() => checkCallbackMigrations(db), /待执行/);
    const upgraded = migrateCallbackDatabase(db);
    assert.equal(upgraded[0].sha256, initial[0].sha256);
    assert.equal(upgraded[1].source, 'applied');
    assert.equal(db.prepare('SELECT COUNT(*) AS n FROM launch_rejections').get().n, 0);
    db.exec('DROP INDEX receipt_spin_round; DROP TABLE launch_rejections; DROP TABLE callback_schema_migrations');
    assert.throws(() => checkCallbackMigrations(db), /尚未登记/);
    const adopted = migrateCallbackDatabase(db);
    assert.equal(adopted[0].source, 'adopted');
    assert.equal(adopted[0].sha256, initial[0].sha256);
    assert.deepEqual(migrateCallbackDatabase(db), adopted);
    const reopened = open();
    assert.deepEqual(reopened.handle('/api/CashTransferInOut', { ...auth, ...r }), oldReceipt);
    reopened.dispose();
    db.exec("UPDATE callback_schema_migrations SET sha256='changed' WHERE version=1");
    assert.throws(() => migrateCallbackDatabase(db), /SHA-256/);
    db.prepare('UPDATE callback_schema_migrations SET sha256=? WHERE version=1').run(initial[0].sha256);
    db.exec('DROP INDEX receipt_parent');
    assert.throws(() => checkCallbackMigrations(db), /实际结构/);
    db.exec('DROP TABLE callback_schema_migrations');
    assert.throws(() => migrateCallbackDatabase(db), /历史 TES 测试账本结构不匹配/);
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM sqlite_schema WHERE name='callback_schema_migrations'").get().n, 0);
  } finally { db.close(); }
});

test('两连接共享同一账本，落单失败回滚余额，商户或币种不匹配拒绝复用账本', t => {
  const { wallet, open, call, auth, config } = scenario(t);
  const a = wallet.issue('w1', 'G1');
  const second = open();
  const transfer = round(a.playerName);
  assert.deepEqual(call('cashTransferInOut', transfer), second.handle('/api/CashTransferInOut', { ...auth, ...transfer }));
  const db = new DatabaseSync(join(config.stateDir, 'tes-test-wallet.sqlite'));
  try {
    db.exec("CREATE TRIGGER simulated_disk_failure BEFORE INSERT ON receipts BEGIN SELECT RAISE(ABORT, 'test failure'); END");
    assert.equal(call('cashTransferInOut', { ...transfer, bet_id: 'interrupted' }).code, 1200);
    assert.equal(call('cashGet', { player_name: a.playerName }).data.balance_amount, 19.2231);
    db.exec('DROP TRIGGER simulated_disk_failure');
    assert.equal(call('cashTransferInOut', { ...transfer, bet_id: 'interrupted' }).data.balance_amount, 18.3228);
  } finally { db.close(); }
  assert.throws(() => open({ currency: 'EUR' }).issue('w3', 'G1'));
  assert.throws(() => open({ operatorToken: 'different-merchant' }).issue('w3', 'G1'));
});

test('未标关闭的历史钱包在结算宽限结束后不再占用队列', t=>{
  const {wallet,clock}=scenario(t,{sessionTtlSeconds:1,settlementGraceSeconds:2});
  const id='b'.repeat(32);
  wallet.issue(id,'1');
  clock.ts+=3000;
  assert.deepEqual(wallet.unclosedGames(),['tes-1']);
  assert.deepEqual(wallet.settlingWindows(),[id]);
  clock.ts++;
  assert.deepEqual(wallet.unclosedGames(),[]);
  assert.deepEqual(wallet.settlingWindows(),[]);
  assert.equal(wallet.hasWindow(id),true);
});
