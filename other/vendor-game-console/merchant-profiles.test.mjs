import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, rmSync } from 'node:fs';
import path from 'node:path';
import { tmpdir } from 'node:os';
import { createCallbacks } from './callbacks.mjs';
import { createMerchantProfiles } from './merchant-profiles.mjs';

test('商户选择持久化，切换后旧窗口仍由原商户结算，两个账本独立计数', t => {
  const root = mkdtempSync(path.join(tmpdir(), 'tes-profiles-'));
  mkdirSync(path.join(root, 'instance'));
  const env = { FP_OPERATOR_TOKEN: 'normal-test', FP_SECRET_KEY: 'normal-test-secret' };
  let merchant = createMerchantProfiles(root, env);
  t.after(() => { merchant.dispose(); rmSync(root, { recursive: true, force: true }); });
  assert.deepEqual(merchant.list(), {active:'normal', demoReady:false});
  const demo = {active:'demo', operator:'demo-test', secret:'demo-test-secret'};
  assert.throws(() => merchant.update({active:'demo'}));
  assert.throws(() => merchant.update({...demo,operator:env.FP_OPERATOR_TOKEN}));
  merchant.update(demo);
  assert.throws(() => merchant.update(demo));
  const fixtures = [['wallet','normal-test','normal-test-secret'], ['wallet-demo',demo.operator,demo.secret]].map(([dir,operator,secret], i) => {
    const wallet = createCallbacks({stateDir:path.join(root,'instance',dir),operatorToken:operator,secretKey:secret,currency:'USD'});
    const id = String(i+1).repeat(32);
    const { playerName, token } = wallet.issue(id,'42');
    wallet.dispose();
    return {id, playerName, token, auth:{operator_token:operator,secret_key:secret}};
  });
  const route='/api/v1/callbacks/fp/';
  const [ordinary, demonstration]=fixtures;
  assert.notEqual(merchant.handle(route+'verifySession',{...ordinary.auth,operator_player_session:demonstration.token}).code,0);
  for (const entry of fixtures) {
    assert.equal(merchant.handle(route+'verifySession',{...entry.auth,operator_player_session:entry.token}).code,0);
    const round={...entry.auth,player_name:entry.playerName,game_id:'42',bet_id:'17',parent_bet_id:'17',
      bet_amount:2,win_amount:1,transfer_amount:-1,updated_time:Date.now()};
    assert.equal(merchant.handle(route+'cashTransferInOut',round).code,0);
    assert.equal(merchant.handle(route+'cashTransferInOut',round).code,0);
  }
  assert.equal(merchant.readGameRounds(0).get('42'),2);
  assert.equal(merchant.readGameRounds(400).get('42'),1);
  merchant.update({active:'normal'});
  merchant.tes.close(demonstration.id);
  assert.equal(merchant.walletClosed(demonstration.id),true);
  assert.equal(merchant.walletClosed(ordinary.id),false);
  merchant.update({active:'demo'});
  merchant.dispose();
  merchant=createMerchantProfiles(root,env);
  assert.deepEqual(merchant.list(),{active:'demo',demoReady:true});
  assert.equal(merchant.readRounds(demonstration.id),1);
  merchant.update({active:'normal'});
  assert.deepEqual(merchant.list(),{active:'normal',demoReady:true});
});
