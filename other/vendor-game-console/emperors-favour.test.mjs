import assert from 'node:assert/strict';
import {registerHooks} from 'node:module';
import test from 'node:test';

registerHooks({resolve(spec,ctx,next) {
  if (spec==='./symbol_common.js' && ctx.parentURL?.endsWith('/emperors_favour.ts')) return next('./symbol_common.ts',ctx);
  return next(spec,ctx);
}});
const {calculateCaptured,generateRound}=await import('./converter/lib/typescript/emperors_favour.ts');
const bet={coin_minor:1,level:10};
// 这条合成测试线只用于隔离支付线择优和免费计数。完整三十条线由正式转换用原件验算。
const model={coins:[0.01],levels:[10],win_thresholds:[5,20,35,50],lines:[[1,4,7,10,13]],
  symbol_groups:['WILD','WILD','WILD','SCATTER','RED_QUEEN','RED_QUEEN','RED_QUEEN',
    'GREEN_LADY','GREEN_LADY','GREEN_LADY','PINK_LADY','PINK_LADY','PINK_LADY',
    'FAN_PAI_ZI','BOX','ACE','KING','QUEEN','JACK'],
  paytable:{WILD:{3:50,4:150,5:500},FAN_PAI_ZI:{3:15,4:30,5:80}},
  paid_blocks:[[]],free_center:[13],free_left:[[15,13,18]],free_right:[[17,13,16]]};

test('同线三枚 Wild 的派彩高于四枚牌子时，取三格及其较高赔率',()=>{
  const orl=[15,0,17,18,0,14,18,0,15,17,13,15,16,14,17];
  const s=calculateCaptured(model,null,{orl,rl:orl,sr:{2:[]}},bet);
  assert.deepEqual([s.wp,s.rwsp,s.tw,s.tb,s.cwc],[{1:[1,4,7]},{1:50},5,3,1]);
});

test('2×2 不能跨不相邻卷轴、重叠或漏标，免费局不能将中间九格拆开',()=>{
  const orl=[5,5,17,5,5,14,18,0,15,17,13,15,16,14,17];
  const sample=groups=>({orl,rl:orl,sr:{2:groups}});
  assert.doesNotThrow(()=>calculateCaptured(model,null,sample([[0,1,3,4]]),bet));
  for (const groups of [[[0,1,6,7]],[[0,1,3,4],[0,1,3,4]],[]])
    assert.throws(()=>calculateCaptured(model,null,sample(groups),bet),/图标/);
  assert.throws(()=>calculateCaptured(model,{nst:3,cs:0.01,ml:10,bns:{s:1,ts:10}},sample([]),bet),/3×3/);
});

test('按原文验证三至五个Scatter的次数、免费步无扣款、3×3布局及最终回到付费状态',()=>{
  for (const [sc,steps] of [[3,10],[4,15],[5,20]]) {
    const paid_reels=Array.from({length:5},(_,i)=>[[i<sc?3:17,13,18]]);
    const round=generateRound({...model,paid_reels},'皇上吉祥免费档测试',bet);
    assert.equal(round.length,steps+1);
    assert.deepEqual(round[0].bns,{s:0,ts:steps,sc,aw:0});
    assert.equal(round[0].tb,3);
    let total=round[0].tw;
    for (const [i,spin] of round.slice(1).entries()) {
      assert.deepEqual(spin.sr,{'3':[[3,4,5,6,7,8,9,10,11]]});
      assert.equal(spin.sc,0);
      assert.equal(spin.tb,0);
      assert.equal(spin.fs,null);
      assert.deepEqual(spin.bns,{s:i+1,ts:steps,sc,aw:8*(i+1)});
      total+=spin.tw;
      assert.deepEqual([spin.st,spin.nst,spin.aw],[3,i+1===steps?1:3,total]);
    }
    assert.throws(()=>calculateCaptured(model,round.at(-1),round[1],bet),/承接/);
  }
});
