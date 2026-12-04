import {counts, requireRule, rngFor, runRound, toMinor, winTier, type BasicRules, type Bet, type PgStep, type Random} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};
export interface Rules extends BasicRules {
  lines:number[][]; trophies:Record<string,number>; paid_reels:number[][][]; free_reels:number[][][];
  refills:number[]; multiplier_reels:number[][]; paid_draws:number; free_triggers:number; trophy_display_unit:number;
}
export function boardSize(_c:Rules) {return 9;}
function validSymbol(v:number) {return Number.isInteger(v) && v>=2 && v<=9;}
export function validateRules(c:Rules) {
  requireRule(c.family==="bowling-trophy-lines" && c.implementation==="perfect_strike" && c.base_bet===5 &&
    c.lines.length===5 && new Set(c.lines.map(v=>v.join())).size===5 &&
    c.lines.every(v=>v.length===3 && v.every((p,i)=>Number.isInteger(p) && p>=i*3 && p<i*3+3)), "保龄球之王的五条原版支付线不完整");
  requireRule([3,4,5,6,7,8,9].every(k=>c.paytable[k]?.[3]>0) && [4,5,6,7,8,9].every(k=>c.trophies[k]>0) &&
    [c.paid_reels,c.free_reels].every(pool=>pool.length===3 && pool.every(r=>r.length && r.every(col=>col.length===3 && col.every(validSymbol)))) &&
    c.multiplier_reels.length>0 && c.multiplier_reels.every(col=>col.length===5 && col.every(n=>[2,5,10].includes(n))) &&
    c.refills.includes(2) && c.refills.includes(10) && c.paid_draws>c.free_triggers && c.free_triggers>0,"原版卷轴、奖杯表或免费倍数条不完整");
}

function step(c:Rules, prev:PgStep|null, bet:Bet, capture?:PgStep, rng?:Random):PgStep {
  const st=prev?.nst ?? 1, respin=st===4 || st===22;
  const trigger=st===1 && (capture ? capture.itfs===true : rng!.index(c.paid_draws)<c.free_triggers);
  const free=trigger || st===21 || st===22;
  const mr=free ? (respin ? prev!.fs.mrl : capture ? capture.fs?.mrl : rng!.pick(c.multiplier_reels)) : null;
  requireRule(!free || Array.isArray(mr) && mr.length===5 && mr.every((v:number)=>[2,5,10].includes(v)), "免费倍数条无效");
  const gm=mr?.[2] ?? 1;
  const board:number[]=[], refill:number[][]=[];
  for(let i=0;i<3;i++) {
    if(!respin) {
      const col=capture ? capture.orl.slice(i*3,i*3+3) : rng!.pick((free?c.free_reels:c.paid_reels)[i]);
      requireRule(col.length===3 && col.every(validSymbol),"原版普通卷轴符号变化");
      board.push(...col);
      continue;
    }
    const old=prev!.rl.slice(i*3,i*3+3), n=old.filter(v=>v!==2).length;
    const add=capture ? capture.rns?.[i] : Array.from({length:n},()=>rng!.pick(c.refills));
    requireRule(Array.isArray(add) && add.length===n && add.every(v=>v===2 || v===10),"奖杯锁格后补入的位置或符号不符");
    let j=0;
    board.push(...old.map(v=>v===2 ? 2 : add[j++]));
    refill.push(add);
  }
  const trophies=board.filter(v=>v===2).length, before=respin ? prev!.ipc : 0;
  const repeat=respin ? trophies>before : trophies>=3;
  const remaining=free ? (trigger ? 9 : (prev!.fs.s??0)-(respin?0:1)) : 0;
  const next=repeat ? (free?22:4) : remaining ? 21:1;
  const unit=bet.coin_minor*bet.level, stake=unit*5;
  const wp:Record<string,number[]>={}, lw:Record<string,number>={}, rwsp:Record<string,number>={};
  let amount=0;
  for(const [i,line] of c.lines.entries()) {
    const v=board[line[0]], rate=c.paytable[v]?.[3];
    if(!rate || !line.every(p=>board[p]===v)) continue;
    const key=String(i+1);
    wp[key]=line; lw[key]=unit*rate/100; rwsp[key]=rate; amount+=unit*rate;
  }
  const lineWin=amount>0, trophyRate=respin && !repeat ? c.trophies[trophies]??0 : 0;
  amount+=stake*trophyRate;
  const subtotal=amount+(respin?toMinor(prev!.ssaw??0):0);
  const win=repeat?0:subtotal*gm, total=(prev?toMinor(prev.aw):0)+win;
  requireRule(total<4000*stake,"达到原版最高派彩边界，需要封顶回包核对");
  const paid=st===1?stake:0, counter=counts(prev,st);
  // 触发局也会中奖，但这笔钱只进整局累计。免费累计从后续免费步及重转开始。
  const freeAward=free&&!trigger ? toMinor(prev?.fs?.aw??0)+win : 0;
  const consecutive=win?(prev?.cwc??0)+1:0;
  return {...c.flags,st,nst:next,rl:board,orl:board,cs:bet.coin_minor/100,ml:bet.level,tb:paid/100,tbb:paid/100,
    tw:win/100,np:(win-paid)/100,aw:total/100,gm,gwt:winTier(c,win,stake),
    ge:[next===4 || next===21?2:!prev && !free && !repeat?1:3,11],
    ...(counter?{fstc:counter}:{}),...(respin?{pipc:before,rns:refill}:{}),...(trophies?{ipc:trophies}:{}),
    ...(repeat?{itr:true}:{}),...(trigger?{itfs:true}:{}),
    ...(lineWin?{wp,lw,rwsp}:{}),...(amount?{ctw:amount/100}:{}),...(subtotal?{ssaw:subtotal/100}:{}),
    ...(win?{cwc:consecutive}:{}),...(win && (!respin || free)?{pcwc:1}:{}),...(free && win?{twbm:subtotal/100}:{}),
    ...(trophyRate?{ipp:trophyRate*c.trophy_display_unit/100}:{}),
    ...(free?{fs:{ts:10,...(remaining?{s:remaining}:{}),...(freeAward?{aw:freeAward/100}:{}),mrl:mr}}:{})};
}
export function calculateCaptured(c:Rules, prev:PgStep|null, capture:PgStep, bet:Bet) {
  return step(c,prev,bet,capture);
}
export function generateRound(c:Rules, seed:string, bet:Bet) {
  const rng=rngFor(seed);
  return runRound(prev=>step(c,prev,bet,undefined,rng));
}
