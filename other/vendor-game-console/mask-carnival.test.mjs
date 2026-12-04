import test from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';

registerHooks({resolve(spec, ctx, next) {
  if (spec==='./symbol_common.js' && ctx.parentURL?.endsWith('/mask_carnival.ts')) return next('./symbol_common.ts',ctx);
  return next(spec,ctx);
}});
const {calculateCaptured} = await import('./converter/lib/typescript/mask_carnival.ts');
const table = [[5,30,60],[5,25,50],[4,20,40],[4,15,30],[3,10,20],[3,10,20],[2,5,10],[2,5,10],[2,5,10]];
const rules = {base_bet:20,paytable:Object.fromEntries(table.map(([a,b,c],i)=>[i+2,{3:a,4:b,5:c}])),
  flags:{wid:0,pf:1,wt:'C',wk:'0_C'},win_thresholds:[5,20,35,50]};
const bet={coin_minor:1,level:10};
const opening=[5,0,10,3,4,8,6,9,2,1,6,9,7,5,3,9,6,2,4,8];

test('假面嘉年华只取新轴的四个输入，后四轴、消隐位置和步数由前一盘推出',()=>{
  let s=calculateCaptured(rules,null,{orl:opening},bet);
  assert.deepEqual([s.tw,s.gm,s.nsp,s.osp],[0.8,1,[9],[13]]);
  const left=[[6,0,10,4],[5,9,3,10],[6,8,4,10],[3,2,5,7]];
  const wins=[8,10.8,8,0];
  const hidden=[[],[7,12,4,14,18,13],[11,16,8,18,17,6,15,4,12,5,19],[15,12,10,19,8,16,9,7,11,13,14,17,18]];
  for (const [i,col] of left.entries()) {
    const previous=s;
    s=calculateCaptured(rules,previous,{orl:col.concat(Array(16).fill(1))},bet);
    assert.deepEqual(s.rl,col.concat(previous.rl.slice(0,16)));
    assert.deepEqual([s.tw,s.tb,s.gm,s.rs.sc,s.cfwp,s.sc],[wins[i],0,i+2,i+1,hidden[i],1]);
  }
  assert.equal(s.nst,1);
});

test('假面嘉年华免费局新增一次时，当步的剩余次数保持、总额度加一',()=>{
  const prev={st:22,nst:21,fs:{s:9,ts:10,aw:12.2},gm:6,aw:12.2,fstc:{22:2,21:1}};
  const orl=[8,4,7,9,10,3,6,10,6,10,8,2,5,2,4,3,4,1,2,7];
  const s=calculateCaptured(rules,prev,{orl},bet);
  assert.deepEqual([s.st,s.nst,s.tb,s.fs.s,s.fs.ts,s.fs.nosa,s.fs.aw,s.gm],[21,21,0,9,11,1,12.2,6]);
});

test('前三轴全有Wild且缺少并列中奖原包时，不发放推测出的奖金',()=>{
  const orl=[...opening];
  orl[4]=orl[8]=0;
  assert.throws(()=>calculateCaptured(rules,null,{orl},bet),/纯 Wild/);
});
