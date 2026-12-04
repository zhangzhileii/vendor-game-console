import { createHash } from "node:crypto";

export interface Bet {coin_minor: number; level: number}
export interface BasicRules {
  family: string; implementation: string; base_bet: number; coins: number[]; levels: number[];
  flags: Record<string,unknown>; win_thresholds: number[]; paytable: Record<string,Record<string,number>>;
}
export type Cell = {icon:number; cells:number[]; key?:string};
export type Slots<T> = Record<string,T>;
export interface PgStep {
  st:number; nst:number; rl:number[]; tb:number; tw:number; aw:number; cs:number; ml:number;
  [key:string]:any;
}

export function requireRule(ok: unknown, message: string): asserts ok {
  if (!ok) throw new Error(message);
}

export function toMinor(amount:number) {
  const scaled = amount*100, rounded = Math.round(scaled);
  requireRule(rounded >= 0 && Number.isSafeInteger(rounded) && Math.abs(scaled-rounded)<1e-6,"金额无法转换为整分");
  return rounded;
}

export function validateBasic(model:BasicRules, family:string, implementation:string) {
  requireRule(model.family === family && model.implementation === implementation,"玩法与规则模块不一致");
  requireRule(model.base_bet === 20 && model.coins.length && model.levels.length &&
    model.coins.every(x=>toMinor(x)>0) && model.levels.every(x=>Number.isSafeInteger(x) && x>0),"原版可用投注档无效");
  requireRule(model.win_thresholds.length===4 && model.win_thresholds.every((n,i,a)=>n>0 && (!i || a[i-1]<=n)),
    "大奖阈值无效");
  requireRule(Object.entries(model.paytable).length>0 && Object.values(model.paytable).every(row=>
    Object.keys(row).length && Object.entries(row).every(([length,pay])=>Number(length)>0 && pay>0)), "符号赔付表无效");
}

export function winTier(model:BasicRules, win:number, stake:number) {
  return model.win_thresholds.filter(x=>win>=x*stake).length || -1;
}

export function rngFor(seed:string) {
  let counter = 0;
  function index(count:number) {
    requireRule(Number.isSafeInteger(count) && count>0 && count<=0xffffffff,"缺少可抽取的建模符号");
    const limit = Math.floor(0x100000000/count)*count;
    let value:number;
    do {value=createHash("sha256").update(seed+":"+counter++).digest().readUInt32BE(0);} while(value>=limit);
    return value%count;
  }
  return {index, pick<T>(pool:readonly T[]):T {return pool[index(pool.length)];},
    shuffled<T>(pool:T[]):T[] {
      const items=pool.slice();
      for (let i=items.length-1;i>0;i--) {const j=index(i+1);[items[i],items[j]]=[items[j],items[i]];}
      return items;
    }};
}
export type Random = ReturnType<typeof rngFor>;

export function runRound(next:(previous:PgStep|null)=>PgStep):PgStep[] {
  const chain:PgStep[]=[];
  while (chain.length<512) {
    const step=next(chain.at(-1)??null);
    chain.push(step);
    if (step.nst===1) return chain;
  }
  throw new Error("本局超过已核实的状态链长度，整局未扣款");
}

export function counts(previous:PgStep|null,stage:number) {
  if(stage===1) return null;
  const copy={...previous?.fstc};
  copy[stage]=(copy[stage]??0)+1;
  return copy;
}
export function sum(items:number[]) {return items.reduce((a,b)=>a+b,0);}
export function nonempty<T>(items:Slots<T>) {return Object.keys(items).length ? items : null;}
export function positions(board:number[],symbol:number) {
  return board.flatMap((x,i)=>x===symbol ? [i] : []);
}
export function wayWins(reels:Cell[][],top:number[],model:BasicRules,unit:number) {
  const wp:Slots<number[]>={},bwp:Slots<number[][]>={},twp:Slots<number[]>={},snww:Slots<number>={},
    rwsp:Slots<number>={},lw:Slots<number>={};
  let win=0;
  for (const [key,row] of Object.entries(model.paytable)) {
    const icon=Number(key),blocks:number[][]=[],upper:number[]=[];
    let ways=1,length=0;
    for (const [i,reel] of reels.entries()) {
      const hits=reel.filter(x=>x.icon===icon||x.icon===0);
      const hasTop=i>0 && i<=top.length && (top[i-1]===icon||top[i-1]===0);
      const count=hits.length+Number(hasTop);
      if(!count) break;
      blocks.push(...hits.map(x=>x.cells));
      if(hasTop) upper.push(i-1);
      ways*=count;
      length++;
    }
    const pay=row[length];
    if(pay===undefined) continue;
    if(blocks.length) {wp[key]=blocks.flat(); bwp[key]=blocks;}
    if(upper.length) twp[key]=upper;
    snww[key]=ways; rwsp[key]=pay;
    const award=unit*pay*ways;
    requireRule(Number.isSafeInteger(award),"赔付超过整分范围");
    lw[key]=award/100; win+=award;
  }
  return {fields:{wp:nonempty(wp),twp:nonempty(twp),bwp:nonempty(bwp),snww:nonempty(snww),
    rwsp:nonempty(rwsp),lw:nonempty(lw)},win};
}

