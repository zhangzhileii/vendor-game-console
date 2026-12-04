import assert from 'node:assert/strict';
import {mkdtempSync, mkdirSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {setImmediate} from 'node:timers/promises';
import test from 'node:test';
import {createCallbackLink,createVendorConnection} from './vendor-connection.mjs';

const localLink={state:'unchecked',base:'https://callbacks.example.org',kind:'fixed'};
const game={externalId:'108'};

test('历史拒绝不锁队列，本次白名单拒绝后网络超时不能解除暂停，签发成功才放行',()=>{
  const c=createVendorConnection({link:{inspect:()=>localLink},initialRejection:{category:'api_whitelist',code:9000,at:1}});
  assert.equal(c.read().queueBlocked,false);
  c.signed(Object.assign(Error(),{code:'TES_REJECTED',vendorCode:9000,category:'api_whitelist'}),'first');
  assert.equal(c.read().queueBlocked,true);
  c.signed(Error('timeout'),'second');
  assert.equal(c.read().queueBlocked,true);
  c.signed(null,'third');
  assert.equal(c.read().queueBlocked,false);
});

test('临时隧道恢复后重新检查三项回调，保留签发拒绝，不能误报已连接',async t=>{
  const root=mkdtempSync(path.join(tmpdir(),'fp-recheck-'));
  t.after(()=>rmSync(root,{recursive:true,force:true}));
  mkdirSync(path.join(root,'instance'));
  const file=path.join(root,'instance','callback-tunnel.json');
  const save=url=>writeFileSync(file,JSON.stringify({status:'unreachable',pid:process.pid,
    origin:'http://127.0.0.1:18119',workingDirectory:root,url}));
  save('https://old-test.trycloudflare.com');
  let at=1800000000000,ok=false;
  const calls=[];
  const link=createCallbackLink(root,'',{now:()=>at,probe:async(base,names)=>{
    calls.push({base,names});return ok;
  }});
  const c=createVendorConnection({link,now:()=>at});
  c.signed(Object.assign(Error(),{code:'TES_REJECTED',vendorCode:9000,category:'api_whitelist'}),'window');
  c.read();c.read();await setImmediate();
  assert.equal(c.read().callback.state,'failed');
  assert.equal(calls.length,1);
  assert.deepEqual(calls[0].names,['verifySession','cashGet','cashTransferInOut']);
  ok=true;at+=30001;
  c.read();await setImmediate();
  assert.equal(c.read().callback.state,'ready');
  assert.equal(c.read().callback.verifiedAt,null);
  assert.equal(c.read().state,'rejected');
  assert.equal(c.read().signing.code,9000);
  assert.equal((await link.connect()).state,'ready');
  save('https://next-test.trycloudflare.com');
  assert.equal(c.read().callback.state,'unchecked');
  await setImmediate();
  assert.equal(calls.length,3);
  assert.equal(c.read().callback.base,'https://next-test.trycloudflare.com');
});
async function finished(connection) {
  for (let i=0;i<100 && connection.busy();i++) await setImmediate();
  assert.equal(connection.busy(),false);
  return connection.read();
}

test('公网回调可达、其他窗回调或旧成功都不能单独显示厂商已连接',async()=>{
  let now=1_800_000_000_000;
  const link={inspect:()=>localLink,connect:async()=>({...localLink,state:'ready'})};
  const c=createVendorConnection({link,now:()=>now,observeAddress:async()=>''});
  const tes={async open(){},close(){}};
  c.start('first',tes,game,'127.0.0.1');
  assert.equal((await finished(c)).state,'partial');
  c.verified('other');
  assert.equal(c.read().state,'partial');
  c.signed(null,'real-window');
  c.verified('real-window');
  assert.equal(c.read().state,'connected');
  now+=301000;
  assert.equal(c.read().state,'unchecked');
  c.verified('new-window');
  c.signed(null,'new-window');
  assert.equal(c.read().state,'connected');
  c.signed(Object.assign(new Error(),{code:'TES_REJECTED',vendorCode:9000,category:'api_whitelist'}),'another');
  assert.equal(c.read().state,'rejected');
  c.signed(null,'next');
  assert.equal(c.read().state,'partial');
});

test('连接中合并跨标签点击，回调断线也独立核实签发，关闭无 Spin 测试会话',async()=>{
  let release, starts=0, probes=0, closes=0;
  const link={inspect:()=>({...localLink,state:'down'}),connect:()=>{starts++;return new Promise((resolve,reject)=>{
    release=()=>reject(Error('测试回调未通'));
  });}};
  const c=createVendorConnection({link,observeAddress:async()=>'2001:db8::1'});
  const rejection=Object.assign(new Error(),{code:'TES_REJECTED',vendorCode:9000,category:'api_whitelist'});
  const tes={async open(g,id,previous,context){probes++;assert.equal(g,'108');assert.match(id,/^[0-9a-f]{32}$/);
    assert.equal(previous,null);assert.equal(context.ip,'127.0.0.1');throw rejection;},close(){closes++;}};
  assert.equal(c.start('a',tes,game,'127.0.0.1').busy,true);
  c.start('b',tes,game,'127.0.0.1');
  await setImmediate(); release();
  const done=await finished(c);
  assert.equal(done.label,'厂商白名单拒绝（9000）');assert.equal(done.issue,'测试回调未通');
  assert.equal(done.address,'2001:db8::1');assert.deepEqual(done.callbackUrls,[]);
  assert.equal(c.start('b',tes,game,'127.0.0.1').busy,false);
  assert.deepEqual([starts,probes,closes],[1,1,1]);
});

test('过期隧道记录按实际进程显示断开，固定域名与不同工作台的进程独立',async t=>{
  const root=mkdtempSync(path.join(tmpdir(),'fp-vendor-link-'));
  t.after(()=>rmSync(root,{recursive:true,force:true}));
  mkdirSync(path.join(root,'instance'));
  writeFileSync(path.join(root,'instance','callback-tunnel.json'),JSON.stringify({status:'ready',pid:2147483647,
    origin:'http://127.0.0.1:18119',workingDirectory:root,url:'https://last-test.trycloudflare.com'}));
  const link=createCallbackLink(root);
  assert.equal(link.inspect().state,'down');
  await assert.rejects(link.connect(),/启动记录/);
  assert.deepEqual(createCallbackLink(root,'https://merchant.example.org').inspect(),
    {state:'unchecked',kind:'fixed',base:'https://merchant.example.org'});
  await assert.rejects(createCallbackLink(root,'http://127.0.0.1').connect(),/格式无效/);
});

test('同一工作台单独修复隧道后显示新地址，保留真实签发拒绝和原队列',async()=>{
  let now=1_800_000_000_000,probes=0;
  let seen={state:'down',kind:'quick',base:'',generation:'old'};
  const link={inspect:()=>seen,connect:async()=>{throw Error('上次连接失败');}};
  const c=createVendorConnection({link,now:()=>now,observeAddress:async()=>''});
  const error=Object.assign(new Error(),{code:'TES_REJECTED',vendorCode:9000,category:'api_whitelist'});
  c.start('before', {async open(){probes++;throw error;},close(){}},game,'127.0.0.1');
  assert.equal((await finished(c)).issue,'上次连接失败');
  seen={state:'unchecked',kind:'quick',base:'https://new-test.trycloudflare.com',generation:'new',checkedAt:++now};
  for (const current of [c,createVendorConnection({link,now:()=>now,initialRejection:{at:now-1,code:9000,category:'api_whitelist'}})]) {
    const result=current.read();
    assert.equal(result.state,'rejected');
    assert.equal(result.issue,'');
    assert.equal(result.callback.state,'ready');
    assert.equal(result.callbackUrls.length,4);
    assert.equal(result.callback.verifiedAt,null);
  }
  assert.equal(probes,1);
  seen={...seen,state:'down'};
  assert.deepEqual(c.read().callbackUrls,[]);
});
