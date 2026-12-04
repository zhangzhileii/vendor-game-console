import {counts, requireRule, rngFor, runRound, toMinor, validateBasic, wayWins, winTier,
  type BasicRules, type Bet, type PgStep, type Random} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};

export interface Rules extends BasicRules {
  heights:number[];
  paid_reels:number[][][];
  free_reels:number[][][];
  refill:number[][];
}

const heights=[3,4,5,4,3], offsets=[0,3,7,12,16];
export function boardSize(_model:Rules) { return 19; }

function allowed(icon:number,col:number) {
  return Number.isInteger(icon) && icon>=0 && icon<=10 && (icon!==0 || (col>=1 && col<=3));
}

export function validateRules(c:Rules) {
  validateBasic(c,"heist-expanding-wild-ways","heist_stakes");
  requireRule(c.heights.join(",")===heights.join(",") && Object.keys(c.paytable).length===9 &&
    [2,3,4,5,6,7,8,9,10].every(i=>[3,4,5].every(n=>Number.isSafeInteger(c.paytable[i]?.[n]) && c.paytable[i][n]>0)),
    "霹雳神偷的原版720路盘面或符号赔率缺失");
  for (const pools of [c.paid_reels,c.free_reels]) {
    requireRule(pools.length===5 && pools.every((pool,col)=>pool.length && pool.every(r=>
      r.length===heights[col] && r.every(v=>allowed(v,col)))), "缺少本款开发段的付费或免费起转列");
  }
  requireRule(c.refill.length===5 && c.refill.every((pool,col)=>pool.length && pool.every(v=>allowed(v,col))),
    "缺少从本款原始盘面读出的补位符号");
}

function settle(c:Rules, previous:PgStep|null, bet:Bet, captured?:PgStep, rng?:Random):PgStep {
  const st=previous?.nst??1, drop=st===4 || st===22, free=st===21 || st===22;
  const cs=bet.coin_minor/100, unit=bet.coin_minor*bet.level, stake=unit*c.base_bet;
  requireRule([1,4,21,22].includes(st) && (!previous || st!==1 && previous.ml===bet.level && previous.cs===cs) &&
    c.coins.includes(cs) && c.levels.includes(bet.level) && Number.isSafeInteger(stake), "霹雳神偷的局间状态或下注档位不符");
  if (captured) requireRule(Array.isArray(captured.orl) && captured.orl.length===19, "缺少变换前的十九格盘面");
  let original:number[], incoming:number[][]|null=null;
  if (!drop) {
    original=captured ? captured.orl.slice() : (free ? c.free_reels : c.paid_reels).flatMap(pool=>rng!.pick(pool));
  } else {
    const removed=new Set<number>(previous!.wpl);
    requireRule(removed.size>0,"上一步没有中奖格，无法执行续落");
    incoming=[];
    original=[];
    for (const [i,start] of offsets.entries()) {
      const kept=previous!.rl.slice(start,start+heights[i]).filter((_:number,j:number)=>!removed.has(start+j));
      const count=heights[i]-kept.length;
      // 原版中轴展开时，rns 返回的是已变成 Wild 的新格。隐藏原符号要从 orl 对应顶部读。
      const added=captured ? captured.orl.slice(start,start+count) :
        Array.from({length:count},()=>rng!.pick(c.refill[i]));
      incoming.push(added);
      original.push(...added,...kept);
    }
  }
  requireRule(offsets.every((start,c)=>original.slice(start,start+heights[c]).every(v=>allowed(v,c))),
    "霹雳神偷盘面出现未知符号或外侧轴 Wild");
  const wild=(drop && previous!.iwf===true) || original.slice(7,12).includes(0);
  const rl=original.slice();
  if (wild) {
    rl.fill(0,7,12);
    if (incoming) incoming[2]=incoming[2].map(()=>0);
  }
  const reels=offsets.map((start,col)=>rl.slice(start,start+heights[col]).map((icon,j)=>({icon,cells:[start+j]})));
  const {fields,win:base}=wayWins(reels,[],c,unit);
  const wpl=fields.wp ? [...new Set(Object.values(fields.wp).flat())] : null;
  const fsPrev=previous?.fs;
  requireRule(!free || fsPrev && (st===21 ? fsPrev.s>0 : fsPrev.s>=0), "免费次数没有衔接上一盘");
  const multiplier=free ? fsPrev.gml+Number(previous!.st>=21 && previous!.tw>0) : 1;
  const win=base*multiplier, sc=rl.filter(x=>x===1).length;
  const extra=!win && sc>=3 ? 10+(sc-3)*2 : 0;
  // 原文说明可再触发。实际归档只出现 as=0，仍缺该步授予及下一盘次数的对应响应。
  requireRule(!(free && sc>=3), "霹雳神偷免费局再次触发的同版次数与过账步骤尚待核对");
  const remaining=free ? fsPrev.s-Number(st===21) : extra;
  const nst=win ? (free ? 22 : 4) : remaining ? 21 : 1;
  const total=(previous ? toMinor(previous.aw) : 0)+win;
  const spinTotal=(drop ? toMinor(previous!.ssaw) : 0)+win, debit=st===1 ? stake : 0;
  requireRule([win,total,spinTotal].every(Number.isSafeInteger),"霹雳神偷累计派彩超出整分范围");
  const fs=free ? {s:remaining,ts:fsPrev.ts,as:0,gml:multiplier,aw:(toMinor(fsPrev.aw)+win)/100} :
    extra ? {s:extra,ts:extra,as:0,gml:1,aw:0} : null;
  return {...c.flags,st,nst,iwf:wild,rl,orl:original,rns:incoming,wpl,wp:fields.wp,rwsp:fields.rwsp,
    snww:fields.snww,lw:fields.lw,fs,cs,ml:bet.level,tb:debit/100,tbb:debit/100,sc,osc:drop ? previous!.sc : 0,
    otw:base/100,ctw:win/100,tw:win/100,ssaw:spinTotal/100,aw:total/100,np:(win-debit)/100,
    cwc:win ? (drop ? previous!.cwc : 0)+1 : 0,pcwc:win && st!==4 ? 1 : 0,gwt:winTier(c,win,stake),
    fstc:counts(previous,st),ge:[...(wild ? [3] : []),nst===21 ? 2 : 1,11]};
}

export function calculateCaptured(c:Rules, previous:PgStep|null, captured:PgStep, bet:Bet) {
  return settle(c,previous,bet,captured);
}
export function generateRound(c:Rules, seed:string, bet:Bet) {
  const rng=rngFor(seed);
  return runRound(previous=>settle(c,previous,bet,undefined,rng));
}
