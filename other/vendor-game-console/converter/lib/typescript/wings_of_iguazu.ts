import {counts,requireRule,rngFor,runRound,toMinor,winTier,type BasicRules,type Bet,type PgStep,type Random} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};

export interface Rules extends BasicRules {
  lines:number[][];
  reel_sets:number[][][][];
  max_win:number;
}
export function boardSize(_c:Rules) { return 12; }
function validColumn(col:number, symbols:number[]) {
  return symbols.length===4 && symbols.filter(v=>v===1).length<=1 && symbols.every((v,i) =>
    col!==1 && i===3 ? v===99 : Number.isInteger(v) && v>=(col===1?0:1) && v<=8);
}
export function validateRules(c:Rules) {
  requireRule(c.family==="iguazu-macaw-lines" && c.base_bet===10 && c.max_win===2000 &&
    c.lines.length===10 && new Set(c.lines.map(line=>line.join())).size===10 &&
    c.lines.every(line=>line.length===3 && line.every((p,col)=>Number.isInteger(p) && Math.floor(p/4)===col &&
      (col===1 || p%4!==3))),"本版三轴十条线与原图不符");
  requireRule(c.coins.length && c.coins.every(v=>toMinor(v)>0) && c.levels.length &&
    c.levels.every(n=>Number.isSafeInteger(n)&&n>0) && c.win_thresholds.length===4 &&
    [50,40,30,20,10,5,2].every((pay,i)=>c.paytable[i+2]?.[3]===pay),"原版投注档、赔付或奖级不完整");
  requireRule(c.reel_sets.length===2 && c.reel_sets.every((cols,index)=>cols.length===3-index &&
    cols.every((reel,col)=>reel.length>0 && reel.every(s=>validColumn(col,s)))),"卷轴样本不完整");
}

function drawn(c:Rules,free:boolean,rng:Random) {
  const columns=c.reel_sets[free?1:0].map(pool=>rng.pick(pool));
  if (free) columns.push(columns[0]);
  return columns.flat();
}
function step(c:Rules,previous:PgStep|null,bet:Bet,source?:PgStep,rng?:Random):PgStep {
  const free=previous?.nst===2, st=free?2:1;
  const board:number[]=source ? source.orl.slice() : drawn(c,free,rng!);
  requireRule(board.length===12 && [0,1,2].every(col=>validColumn(col,board.slice(4*col,4*col+4))) &&
    (!free || board.slice(0,4).every((s,i)=>board[8+i]===s)),"原版盘面、免费首尾轴或 Scatter 位置不符");
  requireRule(c.coins.includes(bet.coin_minor/100) && c.levels.includes(bet.level),"原版未声明该下注档");
  const unit=bet.coin_minor*bet.level, stake=unit*c.base_bet, debit=free?0:stake;
  const birds=board.filter(s=>s===2).length, scatter=board.filter(s=>s===1).length;
  const multiplier=free ? (previous!.st===1?2:previous!.gm)+2*birds : Math.max(1,2*birds);
  const wp:Record<string,number[]>={},lw:Record<string,number>={},rwsp:Record<string,number>={};
  let sum=0;
  for (const [i,line] of c.lines.entries()) {
    const [first,middle,last]=line.map(pos=>board[pos]);
    if (first<=1 || first!==last || middle!==first && middle!==0) continue;
    const key=String(i+1),factor=c.paytable[first][3];
    wp[key]=line.slice(); lw[key]=factor*unit/100; rwsp[key]=factor;
    sum+=factor*unit;
  }
  const win=sum*multiplier, accumulated=win+(previous?toMinor(previous.aw):0);
  requireRule(accumulated<stake*c.max_win,"达到二千倍封顶，待核对原版末步拆账");
  const awarded=scatter===3?(free?5:10):0, left=free?previous!.fs.s-1+awarded:awarded;
  const nst=left?2:1;
  const out:PgStep={...c.flags,st,nst,cs:bet.coin_minor/100,ml:bet.level,rl:board.slice(),orl:board,
    gm:multiplier,tb:debit/100,tbb:debit/100,tw:win/100,np:(win-debit)/100,aw:accumulated/100,
    gwt:winTier(c,win,stake),ge:[free?2:nst,...(free||birds?[3]:[]),11]};
  if (scatter) out.sc=scatter;
  if (sum) {
    Object.assign(out,{wp,lw,rwsp,ctw:win/100,ssaw:win/100,cwc:(previous?.cwc??0)+1});
    if (!free) out.pcwc=1;
  }
  if (free) {
    out.fstc=counts(previous,2);
    const total=previous!.fs.ts+awarded,bonus=toMinor(previous!.fs.aw??0)+win;
    out.fs={ts:total};
    if (left) out.fs.s=left;
    if (awarded) out.fs.as=awarded;
    if (bonus) out.fs.aw=bonus/100;
  } else if (awarded) out.fs={s:awarded,ts:awarded};
  return out;
}
export function calculateCaptured(c:Rules,previous:PgStep|null,source:PgStep,bet:Bet) {
  return step(c,previous,bet,source);
}
export function generateRound(c:Rules,seed:string,bet:Bet) {
  const rng=rngFor(seed);
  return runRound(prev=>step(c,prev,bet,undefined,rng));
}
