import {counts, positions, requireRule, rngFor, runRound, toMinor, validateBasic, wayWins, winTier,
  type BasicRules, type Bet, type PgStep, type Random} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};

export interface Rules extends BasicRules {
  reels: number[][][][];
  left_reels: number[][][];
  wild_paytable: Record<string,number>;
}

export function boardSize(_c:Rules) {return 20;}
function validColumn(col:number[]) {
  return Array.isArray(col) && col.length===4 && col.every(v=>Number.isInteger(v) && v>=0 && v<=10);
}
export function validateRules(c:Rules) {
  validateBasic(c,"mask-shifting-ways","mask_carnival");
  requireRule(Object.keys(c.paytable).length===9 && [c.wild_paytable,...Array.from({length:9},(_,i)=>c.paytable[i+2])]
    .every(row=>[3,4,5].every(length=>Number.isSafeInteger(row?.[length]) && row[length]>0)), "假面嘉年华原版倍率表不完整");
  requireRule(c.reels.length===2 && c.reels.every(mode=>mode.length===5 &&
    mode.every(pool=>pool.length && pool.every(validColumn))) && c.left_reels.length===2 &&
    c.left_reels.every(pool=>pool.length && pool.every(validColumn)), "假面嘉年华开发段缺少开局卷轴或补入轴");
}

function moveRight(points:number[]) {return points.filter(i=>i<16).map(i=>i+4);}
function calculate(c:Rules,prev:PgStep|null,bet:Bet,capture?:PgStep,rng?:Random):PgStep {
  const st=prev?.nst??1, free=st>=21, shifted=st===4 || st===22, mode=Number(free);
  requireRule([1,4,21,22].includes(st),"假面嘉年华出现未知阶段");
  let board:number[];
  if (shifted) {
    const incoming=capture ? capture.orl.slice(0,4) : rng!.pick(c.left_reels[mode]);
    requireRule(validColumn(incoming),"假面嘉年华缺少左侧新卷轴");
    board=incoming.concat(prev!.rl.slice(0,16));
  } else {
    board=capture ? capture.orl.slice() : c.reels[mode].flatMap(pool=>rng!.pick(pool));
  }
  requireRule(board.length===20 && board.every(v=>Number.isInteger(v) && v>=0 && v<=10),"假面嘉年华盘面不符");
  const reels=Array.from({length:5},(_,i)=>board.slice(4*i,4*i+4).map((icon,j)=>({icon,cells:[4*i+j]})));
  requireRule(!reels.slice(0,3).every(reel=>reel.some(cell=>cell.icon===0)),"前三轴形成纯 Wild 路数，需核对原局并列计奖");
  const unit=bet.coin_minor*bet.level, stake=unit*c.base_bet;
  const {fields,win}=wayWins(reels,[],c,unit);
  const gm=st===1 ? 1 : st===4 ? prev!.gm+1 : st===22 ? prev!.gm+2 : prev!.st<21 ? 2 : prev!.gm;
  const payout=win*gm, debit=st===1 ? stake : 0;
  const nsp=positions(shifted ? board.slice(0,4) : board,1);
  const sc=(shifted ? prev!.sc : 0)+nsp.length;
  const osp=moveRight((shifted ? prev!.osp : []).concat(nsp));
  const extra=free ? nsp.length : 0;
  const award=!free && !win && sc>=3 ? 10+(sc-3)*2 : 0;
  const total=free ? prev!.fs.ts+extra : award;
  const left=free ? prev!.fs.s-Number(st===21)+extra : award;
  const nst=win ? (free ? 22 : 4) : left ? 21 : 1;
  const accrued=(prev ? toMinor(prev.aw) : 0)+payout;
  const subtotal=(shifted ? toMinor(prev!.ssaw) : 0)+payout;
  const step:PgStep={...c.flags,st,nst,rl:board,orl:board,rs:{sc:(shifted ? prev!.rs.sc+1 : 0)},
    cs:bet.coin_minor/100,ml:bet.level,tb:debit/100,tbb:debit/100,tw:payout/100,ctw:payout/100,
    np:(payout-debit)/100,twb:win/100,ssaw:subtotal/100,aw:accrued/100,wp:fields.wp,lw:fields.lw,rwsp:fields.rwsp,
    sc,gm,osp,nsp,it:false,imw:false,pcwc:Number(Boolean(win) && st!==4),cwc:win ? (shifted ? prev!.cwc+1 : 1) : 0,
    gwt:winTier(c,payout,stake),fstc:counts(prev,st),ge:[nst>=21 ? 2 : 1,11],
    fs:total ? {s:left,ts:total,nosa:extra,aw:free ? (toMinor(prev!.fs.aw)+payout)/100 : 0,
      cmbv:0,pmbv:0,lwa:0,twbm:0} : null};
  if (fields.snww) step.snw=fields.snww;
  if (shifted) {
    // 先移上一次已消隐的位置，再移上一步中奖位置；当前仍参与中奖的符号继续显示。
    const previousWins=Object.values(prev!.wp??{}).flat() as number[];
    const active=new Set(Object.values(fields.wp??{}).flat());
    step.cfwp=[...new Set(moveRight([...(prev!.cfwp??[]),...previousWins]))].filter(pos=>!active.has(pos));
  }
  return step;
}

export function calculateCaptured(c:Rules,prev:PgStep|null,s:PgStep,bet:Bet) {return calculate(c,prev,bet,s);}
export function generateRound(c:Rules,seed:string,bet:Bet) {
  const rng=rngFor(seed);
  return runRound(prev=>calculate(c,prev,bet,undefined,rng));
}
