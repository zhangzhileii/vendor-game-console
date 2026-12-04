import { positions, requireRule, rngFor, toMinor, type Bet, type PgStep } from "./symbol_common.js";
export { toMinor, type Bet, type PgStep };

export interface Rules {
  family:string; implementation:string; base_bet:number; coins:number[]; levels:number[];
  width:number; height:number; max_win:number; free_trigger:number; scatter:number;
  flags:Record<string,unknown>; events:{ordinary:number[]; prize:number[]};
  paytable:Record<string,Record<string,number>>; pools:number[][][]; single_prizes:number[];
}
export const boardSize = (m:Rules) => m.width*m.height;
export function validateRules(m:Rules) {
  requireRule(m.family==="anywhere-count-activated-prizes" && m.implementation==="count_prize" &&
    m.base_bet===20 && m.width===6 && m.height===5 && m.free_trigger===3 && m.max_win===5000,
    "本款铺满盘面计奖、合并及下注规则不一致");
  requireRule(m.coins.length && m.coins.every(x=>toMinor(x)>0) && m.levels.length &&
    m.levels.every(x=>Number.isSafeInteger(x) && x>0), "缺少同版下注档位");
  requireRule(m.events.ordinary.length && m.events.prize.length && m.single_prizes.length &&
    m.single_prizes.every(x=>Number.isFinite(x) && x>=0.25 && x<=1), "缺少已核对的单格奖品");
  requireRule(Object.keys(m.paytable).length===9 && Object.values(m.paytable).every(row=>
    Object.values(row).every(f=>Number.isSafeInteger(f) && f>0)), "缺少同版普通符号赔付表");
  requireRule(m.pools.length===m.width && m.pools.every(col=>col.length && col.every(reel=>
    reel.length===m.height && reel.every(icon=>icon===m.scatter||Object.hasOwn(m.paytable,icon)))),
    "建模盘面中的符号不符合本版赔付表");
}

function dropped(m:Rules, prev:PgStep, incoming:number[][]) {
  requireRule(incoming?.length===m.width,"新增符号列数与原盘不符");
  const removed=new Set<number>(prev.wpl);
  return incoming.flatMap((added,col)=>{
    const remaining=prev.rl.slice(m.height*col,m.height*(col+1)).filter((_,i)=>!removed.has(col*m.height+i));
    requireRule(remaining.length+added.length===m.height,"消除位置与新增符号数量不符");
    return [...added,...remaining];
  });
}

function calculate(m:Rules, previous:PgStep|null, board:number[], incoming:number[][]|null,
                   bet:Bet, choosePrize:(key:string)=>number):PgStep {
  const unit=bet.coin_minor*bet.level, stake=unit*m.base_bet;
  const scatter=positions(board,m.scatter).length;
  requireRule(scatter<m.free_trigger,"补抓三个 Scatter 的免费旋转完整回包");
  let symbolWin=0;
  const wp:Record<string,number[]>={};
  for (const [symbol,table] of Object.entries(m.paytable)) {
    const cells=positions(board,Number(symbol)), factor=table[cells.length];
    if (factor) {
      wp[symbol]=cells;
      symbolWin+=factor*unit;
    }
  }
  const won=Object.values(wp).flat().sort((a,b)=>a-b);
  const prior=new Set<number>(previous?.mp ?? []);
  const fully=new Set<number>((Object.values(previous?.cp ?? {}) as number[][]).flat());
  for (const i of won) if (prior.has(i)) fully.add(i);
  for (const i of fully) {
    const merge=i%m.height<m.height-1 && [i+1,i+m.height,i+m.height+1].every(x=>fully.has(x));
    requireRule(!merge,"补抓相邻完全激活位置合并成方块后的中间及终局回包");
  }
  const mp=[...new Set([...prior,...won])].sort((a,b)=>a-b);
  const cp=Object.fromEntries([...fully].sort((a,b)=>b-a).map((position,i)=>[String(i),[position]]));
  let prizeWin=0;
  const cm:Record<string,number>={}, cv:Record<string,number>={};
  if (!won.length) {
    for (const key of Object.keys(cp)) {
      const multiplier=choosePrize(key);
      requireRule(m.single_prizes.includes(multiplier),"单格奖品倍率缺少核验");
      const credit=stake*multiplier;
      requireRule(Number.isSafeInteger(credit),"单格奖品需要比平台金额更小的单位");
      prizeWin+=credit;
      cm[key]=multiplier;
      cv[key]=credit/100;
    }
  }
  const win=symbolWin+prizeWin, total=toMinor(previous?.aw ?? 0)+win, debit=previous ? 0 : stake;
  requireRule(total<stake*m.max_win,"封顶状态尚缺完整回包");
  return {...m.flags, st:previous?4:1,nst:won.length?4:1,cs:bet.coin_minor/100,ml:bet.level,rl:board,orl:board,
    sc:scatter,ssaw:total/100,cip:prizeWin/100,wbcp:(total-prizeWin)/100,aw:total/100,
    tb:debit/100,tbb:stake/100,tw:win/100,np:(win-debit)/100,fs:null,ge:prizeWin?m.events.prize:m.events.ordinary,
    ...(won.length ? {wp,wpl:won} : {}), ...(mp.length?{mp}:{}), ...(fully.size?{cp}:{}),
    ...(prizeWin?{pcp:cp,cm,cv}:{}), ...(incoming?{rns:incoming}:{})};
}

export function calculateCaptured(m:Rules,previous:PgStep|null, observed:PgStep, bet:Bet) {
  const incoming=observed.rns ?? null;
  const board=previous ? dropped(m,previous,incoming) : observed.rl;
  return calculate(m,previous,board,incoming,bet,key=>observed.cm[key]);
}

export function generateRound(m:Rules,seed:string,bet:Bet) {
  requireRule(m.coins.includes(bet.coin_minor/100) && m.levels.includes(bet.level),"未知下注");
  const rng=rngFor(seed), steps:PgStep[]=[];
  let prior:PgStep|null=null;
  for (let step=0;step<128;step++) {
    const reels=m.pools.map(pool=>rng.pick(pool));
    let added:number[][]|null=null, board:number[];
    if (prior) {
      const removed:number[]=Array(m.width).fill(0);
      for (const i of prior.wpl) removed[Math.floor(i/m.height)]++;
      added=reels.map((col,i)=>col.slice(0,removed[i]));
      board=dropped(m,prior,added);
    } else board=reels.flat();
    const result=calculate(m,prior,board,added,bet,()=>rng.pick(m.single_prizes));
    steps.push(result);
    if (result.nst===1) return steps;
    prior=result;
  }
  throw Error("连消步数超限");
}
