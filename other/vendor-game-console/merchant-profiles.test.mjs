import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createMerchantProfiles} from './merchant-profiles.mjs';
import {deviceConfig} from './relay/device.mjs';

test('首次启动产生独立设备身份，未登记时保留队列并拒绝直连',async t=>{
  const root=mkdtempSync(join(tmpdir(),'gtt-first-'));
  const merchant=createMerchantProfiles(root,{FP_OPERATOR_TOKEN:'old',FP_SECRET_KEY:'old'},{
    transport:async url=>{
      assert.equal(url,'https://capture.gttgames.com/device/poll');
      return Response.json({msg:'设备未登记'},{status:403});
    }
  });
  t.after(()=>{merchant.dispose();rmSync(root,{recursive:true,force:true});});
  await new Promise(resolve=>setImmediate(resolve));
  const device=deviceConfig(join(root,'instance'));
  assert.match(merchant.vendorConnection.read().issue,new RegExp(device.digest));
  assert.equal(deviceConfig(join(root,'instance')).key,device.key);
  assert.equal(merchant.tes.ready,false);
  assert.throws(()=>merchant.checkQueueReady(),/未登记/);
  assert.throws(()=>merchant.update({active:'demo'}),/GTT/);
});
