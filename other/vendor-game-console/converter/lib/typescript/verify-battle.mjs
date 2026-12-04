// 真实回包与人工构造分别计数。单步一致不能证明前后两步的力量连续。
import assert from "node:assert/strict";
import {isDeepStrictEqual as same} from "node:util";

export async function verifyBattle(base,c,steps) {
  const {awards}=await import(new URL("fixed_grid.ts",base));
  const {power,opening,select,freeStep,replaceWild,winner}=await import(new URL("battle_gestures.ts",base));
  const {rngFor,toMinor}=await import(new URL("symbol_common.ts",base));
  const real={openings:0,consistent:0,linked:0,continuous:0,mini:0,draw:0,paid:0,actions:[],differences:[]};
  for(const [i,s] of steps.entries()){
    const b=s._battle,bet={coin_minor:toMinor(s.cs),level:s.ml},hands=s.sf?.ss??{};
    real.openings++;
    if(s.sf)real.mini++;
    if(s.sf?.ws===23)real.draw++;
    if(s.sf?.qa>0)real.paid++;
    // 原包提供前一格进度百分比和阶段，低分段可能有两个方向。只核对是否存在一致的解。
    const started=Number(b.bf.pwp!==null);
    const prior=Array.from({length:17},(_,i)=>i-8).find(n=>(started||!n)&&same(power(c,s.rl,n,started),b.bf));
    let prev=opening(c,bet,s.rl,hands,prior??0,started,awards);
    if(prior!==undefined && same(prev.bns,b.bns) && prev.nst===s.nst && same(prev.ge,b.ge))real.consistent++;
    else real.differences.push({step:i+1,field:"bf/bns/nst/ge"});
    if(b.previous!==null){
      real.linked++;
      if(same(power(c,s.rl,b.previous,1),b.bf))real.continuous++;
    }
    for(const a of b.actions){
      const e=a.expected;
      if(a.route==="gesture/select"){
        const other=e.bns.gr[5-prev.bns.cs];
        prev=select(c,bet,prev,a.choice??e.bns.gs,other);
      }else{
        prev=freeStep(c,bet,prev,e.orl,e.bns.sfp,rngFor("audit"),awards,e.bns.fs.wr);
      }
      const differences=Object.keys(e).filter(k=>!same(prev[k],e[k]));
      real.actions.push({step:i+1,row:a.row,request_choice_verified:a.choice!==null,stage:e.st,next:e.nst,free:e.bns?.fs?.s,differences});
      if(differences.length)real.differences.push({step:i+1,row:a.row,fields:differences});
    }
  }
  const bet={coin_minor:1,level:10},board=Array(15).fill(9);
  let pairs=0,chains=0,freeSpins=0;
  for(const h of [101,102,103])for(const w of [101,102,103]){
    const side=h===w?23:([[101,103],[102,101],[103,102]].some(([a,b])=>a===h&&b===w)?2:3);
    assert.equal(winner(h,w),side);
    const rl=board.slice();rl[3]=rl[9]=1;
    const s=opening(c,bet,rl,{2:{p:9,g:h,cp:1.5},3:{p:3,g:w,cp:0.6}},0,0,awards);
    assert.equal(s.sf.qa,side===23?0:side===2?1.5:0.6);
    assert.equal(toMinor(s.tw),toMinor(awards(c,rl,bet).tw)+toMinor(s.sf.qa));pairs++;
  }
  for(const side of [2,3])for(let code=0;code<8;code++){
    const rl=board.slice();rl[0]=side+10;
    let s=opening(c,bet,rl,{},side===2?8:-8,1,awards),wins=0,total=toMinor(s.tw);
    for(let i=0;i<3;i++){
      const win=(code>>i)&1;
      const before=s.bns.cbr.slice();
      s=select(c,bet,s,101,101);
      assert.deepEqual(s.bns.cbr,before);assert.equal(s.nst,29+side);assert.equal(s.bns.fs.ns,0);
      assert.equal(s.nst,29+side);
      s=select(c,bet,JSON.parse(JSON.stringify(s)),101,win?103:102);
      assert.equal(s.tb,0);assert.equal(s.tw,0);
      if(win)wins++;
      assert.equal(s.bns.fs.ts,wins*5);
    }
    for(let i=0;i<wins*5;i++){
      assert.equal(s.nst,31+side);
      const raw=[3,5,7,2,4,6,0,8,9,10,11,8,9,10,11],rng=rngFor(side+":"+code+":"+i);
      const frames=side===2?[0,1,2,3,4]:[i%2?3:0];
      s=freeStep(c,bet,JSON.parse(JSON.stringify(s)),raw,frames,rng,awards);
      if(side===2)assert.deepEqual(s.bns.fs.wr,[0,1,2]);
      else if(i%2)assert.ok(s.bns.fs.wr.includes(3)&&s.bns.fs.wr.length>=3&&s.bns.fs.wr.length<=8);
      else assert.equal(s.bns.fs.wr,null);
      assert.equal(s.tb,0);total+=toMinor(s.tw);assert.equal(toMinor(s.aw),total);
      assert.equal(s.bns.fs.s,wins*5-i-1);freeSpins++;
    }
    assert.equal(s.nst,1);assert.equal(s.bf.sc,0);chains++;
  }
  assert.throws(()=>replaceWild(3,Array(15).fill(2),[0],rngFor("bad"),[1,2,3]));
  return {real,synthetic:{pairs,chains,freeSpins}};
}
