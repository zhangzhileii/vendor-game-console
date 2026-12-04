import { counts, requireRule, rngFor, runRound, toMinor, wayWins, type BasicRules, type Bet, type PgStep, type Random } from "./symbol_common.js";
export { toMinor };
export type { Bet, PgStep };

export interface Rules extends BasicRules {
  initial_blocks:number[];
  paid_reels:number[][][];
  respin_reels:number[][][];
  bonus_reels:number[][][];
  max_win:number;
  default_gwt:number;
}
export function boardSize(_rules:Rules) {return 25;}
export function validateRules(c:Rules) {
  requireRule(c.family==="icescape-blocker-bonus-respins" && c.base_bet===25 && c.max_win===50000 &&
    c.initial_blocks.join()==="0,1,3,4,5,9,15,19,20,21,23,24" && c.default_gwt===-1, "冰雪大冲关的原版固定冰位或下注条件不完整");
  requireRule(c.coins.length && c.levels.length && c.coins.every(x=>toMinor(x)>0) &&
    c.levels.every(n=>Number.isInteger(n)&&n>0) && Object.keys(c.paytable).length===10 &&
    Array.from({length:10},(_,i)=>String(i+2)).every(key=>[3,4,5].every(n=>c.paytable[key]?.[n]>0)),
    "冰雪大冲关投注档或符号表不完整");
  for (const pools of [c.paid_reels,c.respin_reels,c.bonus_reels])
    requireRule(pools.length===5 && pools.every(pool=>pool.length && pool.every(reel=>reel.length===5 &&
      reel.every(v=>Number.isInteger(v)&&v>=2&&v<=11))),"冰雪大冲关开发段缺少某阶段的五轴数据");
}

type Counter = {v?:number,p?:number,csc?:number};
function collect(before:Counter, count:number, consumed:number):Counter {
  const points=(before.p??0)+count;
  const value=(before.v??0)+Math.floor(points/10)-consumed;
  const after:Counter={};
  if (value) after.v=value;
  if (points%10) after.p=points%10;
  if (count) after.csc=count;
  return after;
}
function step(c:Rules,prev:PgStep|null,bet:Bet,src?:PgStep,rng?:Random):PgStep {
  const st=prev?.nst??1, paid=st===1, bonus=st===2||st===21;
  requireRule((paid||st===4||bonus) && c.coins.includes(bet.coin_minor/100) && c.levels.includes(bet.level),"未知的回合阶段或下注档");
  const pools=bonus?c.bonus_reels:paid?c.paid_reels:c.respin_reels;
  const board:number[]=src?src.rl.slice():pools.map(col=>rng!.pick(col)).flat();
  requireRule(board.length===25 && board.every(v=>Number.isInteger(v)&&v>=2&&v<=11),"冰雪大冲关盘面或符号异常");
  const blocks:number[]=paid?c.initial_blocks:bonus?[]:prev!.b.nbp;
  const reels=Array.from({length:5},(_,col)=>board.slice(col*5,col*5+5).flatMap((icon,r)=>{
    const pos=col*5+r;return blocks.includes(pos)?[]:[{icon,cells:[pos]}];
  }));
  const unit=bet.coin_minor*bet.level, stake=unit*c.base_bet;
  const {fields,win:raw}=wayWins(reels,[],c,unit);
  const winners=Object.values(fields.wp??{}).flat().sort((a,b)=>a-b);
  const removeCount=Math.min(blocks.length,winners.length);
  const removed:number[]=src?(src.b?.up??[]):removeCount?rng!.shuffled(blocks).slice(0,removeCount):[];
  requireRule(removed.length===removeCount && new Set(removed).size===removeCount &&
    removed.every(cell=>blocks.includes(cell)),"破冰顺序包含不可用冰格或数量有误");
  const remaining=blocks.filter(cell=>!removed.includes(cell));
  const leftover=winners.slice(removeCount);
  const purple=leftover.filter(cell=>board[cell]%2===0), blue=leftover.filter(cell=>board[cell]%2===1);
  const multiplier=bonus?prev!.fs.m.v:1;
  const amount=raw*multiplier, total=toMinor(prev?.aw??0)+amount;
  requireRule(Number.isSafeInteger(total) && total<stake*c.max_win,"冰雪大冲关触及五万倍封顶，待核对原版封顶回执");
  const target:PgStep={...c.flags,st,nst:0,cs:bet.coin_minor/100,ml:bet.level,rl:board,tb:paid?stake/100:0,
    tbb:paid?stake/100:0,tw:amount/100,aw:total/100,np:(amount-(paid?stake:0))/100,gwt:c.default_gwt,
    ge:remaining.length?[1,11]:[2,11]};
  if (!paid) target.fstc=counts(prev,st);
  if (amount) {
    Object.assign(target,{ctw:amount/100,cwc:(prev?.cwc??0)+1,wp:fields.wp,rwsp:fields.rwsp,
      snww:fields.snww,lw:fields.lw});
    if (paid||st===21) target.pcwc=1;
  }
  if (!bonus) {
    target.b={bp:blocks};
    if (removeCount) {
      target.b.up=removed;
      if (remaining.length) target.b.nbp=remaining;
    }
  }
  if (removeCount||leftover.length) {
    target.wpa={};
    if (removeCount) target.wpa.wptubp=Object.fromEntries(removed.map((block,i)=>[winners[i],block]));
    if (purple.length) target.wpa.wptbl=purple;
    if (blue.length) target.wpa.wptbm=blue;
  }
  if (remaining.length) target.nst=raw?4:1;
  else {
    const life=collect(bonus?prev!.fs.l:{v:1},purple.length,Number(bonus&&!raw));
    const multi=collect(bonus?prev!.fs.m:{v:2},blue.length,0);
    target.fs={l:life,m:multi};
    if (bonus) {
      const bonusAmount=toMinor(prev!.fs.aw??0)+amount;
      if (raw) target.fs.twbm=raw/100;
      if (bonusAmount) target.fs.aw=bonusAmount/100;
    }
    target.nst=bonus?(raw?21:(life.v??0)>=0?2:1):2;
  }
  return target;
}
export function calculateCaptured(c:Rules,previous:PgStep|null,source:PgStep,bet:Bet) {
  return step(c,previous,bet,source);
}
export function generateRound(c:Rules,seed:string,bet:Bet) {
  const rng=rngFor(seed);
  return runRound(prev=>step(c,prev,bet,undefined,rng));
}
