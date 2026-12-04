import {counts, positions, requireRule, rngFor, runRound, toMinor, validateBasic, wayWins, winTier,
  type BasicRules, type Bet, type PgStep, type Random} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};

const heights = [3,4,4,4,4,3];
export interface Rules extends BasicRules {
  paid_reels:number[][][]; free_reels:number[][][];
  paid_refill:number[][]; free_refill:number[][];
}
export function boardSize(_c:Rules) { return 22; }
function validIcon(icon:number,reel:number) {
  return Number.isInteger(icon) && icon>=0 && icon<=13 && (icon!==0 || reel>0 && reel<5);
}
export function validateRules(c:Rules) {
  validateBasic(c,"raider-sticky-wild-ways","raider_jane");
  requireRule(Object.keys(c.paytable).length===12 && Array.from({length:12},(_,i)=>c.paytable[i+2]).every(Boolean),
    "丽影奇兵缺少原版符号表");
  for (const reels of [c.paid_reels,c.free_reels]) {
    requireRule(reels.length===6 && reels.every((pool,i)=>pool.length &&
      pool.every(col=>col.length===heights[i] && col.every(v=>validIcon(v,i)))), "丽影奇兵的卷轴结构不符");
  }
  for (const pool of [c.paid_refill,c.free_refill]) requireRule(pool.length===6 &&
    pool.every((icons,i)=>icons.every(v=>validIcon(v,i))), "丽影奇兵的补位符号不符");
}

function draw(c:Rules,prev:PgStep|null,st:number,capture?:PgStep,rng?:Random) {
  const free=st>=21, cascade=st===4 || st===22;
  const reels=free ? c.free_reels : c.paid_reels;
  const fills=free ? c.free_refill : c.paid_refill;
  const hit=new Set<number>((Object.values(prev?.wp??{}) as number[][]).flat());
  const board:number[]=[], refill:number[][]=[], lives:Record<number,number>={};
  for (const [i,h] of heights.entries()) {
    const offset=board.length;
    if (!cascade) {
      const col=capture ? capture.orl.slice(offset,offset+h) : [...rng!.pick(reels[i])];
      for (let j=0;j<h;j++) {
        const pos=offset+j, life=prev?.swp?.[pos];
        if (free && prev!.st>=21 && life) { col[j]=0; lives[pos]=life; }
      }
      board.push(...col);
      continue;
    }
    const kept:{icon:number;life:number}[]=[];
    for (let j=0;j<h;j++) {
      const pos=offset+j,life=prev!.swp?.[pos]??0;
      if (!hit.has(pos) || life) kept.push({icon:prev!.rl[pos],life});
    }
    const n=h-kept.length, pool=fills[i].length ? fills[i] : reels[i].flat();
    const add:number[]=capture ? capture.rns?.[i] : Array.from({length:n},()=>rng!.pick(pool));
    requireRule(Array.isArray(add) && add.length===n && add.every(v=>validIcon(v,i)), "补入的符号数与实际移除数不一致");
    refill.push(add); board.push(...add);
    for (const item of kept) {
      if (item.life) lives[board.length]=item.life;
      board.push(item.icon);
    }
  }
  return {board,lives,rns:cascade ? refill : null};
}

function calculate(c:Rules,prev:PgStep|null,bet:Bet,capture?:PgStep,rng?:Random):PgStep {
  const st=prev?.nst??1,free=st>=21,unit=bet.coin_minor*bet.level,stake=unit*c.base_bet;
  requireRule([1,4,21,22].includes(st),"丽影奇兵出现未知阶段");
  const {board,lives,rns}=draw(c,prev,st,capture,rng);
  let offset=0;
  const reels=heights.map(h=>{ const from=offset; offset+=h;
    return board.slice(from,offset).map((icon,i)=>({icon,cells:[from+i]})); });
  const {fields,win}=wayWins(reels,[],c,unit);
  const wilds=positions(board,0),newWilds=wilds.filter(pos=>!lives[pos]);
  const multiplier=(st===1 || st===21 && prev!.st<21 ? 1 : prev!.gm)+newWilds.length;
  const hit=new Set<number>(Object.values(fields.wp??{}).flat());
  const remainingWilds:Record<number,number>={};
  for (const pos of wilds) {
    const life=(lives[pos]??3)-Number(hit.has(pos));
    if (life) remainingWilds[pos]=life;
  }
  const payout=win*multiplier, sc=win ? 0 : positions(board,1).length;
  requireRule(!(free && sc>=3),"免费再触发的追加次数仍缺原版结算回包");
  const total=free ? prev!.fs.ts : sc>=3 ? 10+2*(sc-3) : 0;
  const left=free ? prev!.fs.s-Number(st===21) : total;
  const nst=win ? (free ? 22 : 4) : left ? 21 : 1;
  const debit=st===1 ? stake : 0;
  const amount=payout+(prev ? toMinor(prev.aw) : 0);
  const single=payout+((st===4 || st===22) ? toMinor(prev!.ssaw) : 0);
  const newPositions=newWilds.length ? newWilds : null;
  return {...c.flags,st,nst,orl:board,rl:board,rns,cs:bet.coin_minor/100,ml:bet.level,tb:debit/100,tbb:debit/100,
    tw:payout/100,ctw:payout/100,np:(payout-debit)/100,aw:amount/100,ssaw:single/100,
    wp:fields.wp,rwsp:fields.rwsp,snww:fields.snww,lw:fields.lw,gm:multiplier,sc,
    nswp:newPositions,mwp:win ? newPositions : null,swp:wilds.length ? remainingWilds : null,
    cwc:win ? (st===1 || st===21 ? 1 : prev!.cwc+1) : 0,pcwc:Number(Boolean(win) && st!==4),
    fs:total ? {as:0,s:left,ts:total,aw:free ? (toMinor(prev!.fs.aw)+payout)/100 : 0} : null,
    ge:[nst===21 ? 2 : 1,11],fstc:counts(prev,st),gwt:winTier(c,payout,stake),ocr:null,mr:null,it:false,imw:false};
}
export function calculateCaptured(c:Rules,prev:PgStep|null,s:PgStep,bet:Bet) {return calculate(c,prev,bet,s);}
export function generateRound(c:Rules,seed:string,bet:Bet) {
  const rng=rngFor(seed);
  return runRound(previous=>calculate(c,previous,bet,undefined,rng));
}
