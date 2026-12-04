import { counts, positions, requireRule, rngFor, runRound, toMinor, validateBasic, winTier,
  type BasicRules, type Bet, type PgStep, type Random } from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};

export interface Rules extends BasicRules {
  routes:number[][]; reels:number[][][]; max_win:number;
}
const heights=[3,4,5,4,3];
const circles=[[0,3,7,12,16,17,18,15,11,6,2,1],[4,8,13,14,10,5],[9]];
const clockwise=Array<number>(19);
for(const cycle of circles) cycle.forEach((cell,i)=>{clockwise[cell]=cycle[(i+1)%cycle.length];});
export function boardSize(_c:Rules) {return 19;}
export function validateRules(c:Rules) {
  validateBasic(c,"travelling-gold-wild-36","tornado_rampage");
  const offsets=[0,3,7,12,16];
  requireRule(c.max_win===5000 && c.routes.length===36 && new Set(c.routes.map(route=>route.join())).size===36 &&
    c.routes.every(route=>route.length===5 && route.every((p,i)=>Number.isInteger(p) &&
      p>=offsets[i] && p<offsets[i]+heights[i])),"原版相邻获奖路线不符");
  requireRule(c.reels.length===5 && c.reels.every((reel,i)=>reel.length>0 && reel.every(col=>
    col.length===heights[i] && col.every(n=>Number.isInteger(n) && n>=0 && n<=12))),"建模段卷轴不完整");
}

function score(c:Rules, board:number[], before:number[], unit:number) {
  const wp:Record<string,number[][]>={},rwsp:Record<string,number[]>={},lw:Record<string,number>={};
  const winningCells=new Set<number>();
  let sum=0;
  for(const [key,chart] of Object.entries(c.paytable)) {
    const symbol=Number(key), unique=new Map<string,number[]>();
    for(const route of c.routes) {
      let length=0;
      for(const p of route) {
        if(board[p]!==symbol && (symbol===1 || (board[p]!==0 && board[p]!==1))) break;
        length++;
      }
      const prefix=route.slice(0,length);
      if(chart[length] && prefix.some(p=>board[p]===symbol)) unique.set(prefix.join(),prefix);
    }
    const candidates=[...unique.values()];
    const extended=(short:number[],long:number[],shared:number)=>long.length>short.length && short.slice(0,shared).every((p,i)=>p===long[i]);
    const maximal=candidates.filter(a=>!candidates.some(b=>extended(a,b,a.length)));
    const ways=maximal.filter(a=>!(a.slice(-2).every(p=>board[p]===0 || board[p]===1) && maximal.some(b=>extended(a,b,a.length-1))));
    if(!ways.length) continue;
    const cells=[...new Set(ways.flat())].sort((a,b)=>a-b);
    const payouts=ways.map(w=>chart[w.length]);
    const amount=payouts.reduce((v,n)=>v+n*unit,0);
    sum+=amount;
    wp[key]=[cells];rwsp[key]=[...new Set(payouts)];lw[key]=amount/100;
    cells.forEach(p=>winningCells.add(p));
  }
  const gm=Math.max(1,[...winningCells].reduce((n,p)=>n+before[p],0));
  const after=before.map((n,p)=>board[p]===0 && winningCells.has(p) ? Math.max(2,n+1) : n);
  return {fields:sum?{wp,rwsp,lw}:{},gm,after,win:sum*gm};
}

function step(c:Rules, prev:PgStep|null, bet:Bet, source?:PgStep, rng?:Random):PgStep {
  const st=prev?.nst??1;
  const board:number[]=source ? source.orl.slice() : c.reels.flatMap(reel=>rng!.pick(reel));
  requireRule(board.length===19 && board.every(n=>Number.isInteger(n) && n>=0 && n<=12),"原盘面出现未知符号");
  const before=Array<number>(19).fill(0),locked=new Set<number>();
  if(prev) {
    for(const cell of positions(prev.rl,0)) {
      const dest=clockwise[cell];
      if(source) requireRule(board[dest]===0,"上一回合金 Wild 与本步顺时针位置不符");
      board[dest]=0; locked.add(dest); before[dest]=prev.mraw[cell];
    }
  }
  const unit=bet.coin_minor*bet.level,stake=unit*20, paid=st===1 ? stake:0;
  const {gm,after,fields,win}=score(c,board,before,unit);
  const previousWin=prev?toMinor(prev.aw):0, aw=previousWin+win;
  requireRule(aw<stake*c.max_win,"需要核实 5000 倍封顶时的末步回包");
  const scatters=positions(board,2).length;
  const gain=st===2 ? scatters : st===1 && scatters>=3 ? 8+2*(scatters-3):0;
  const newGold=positions(board,0).some(p=>!locked.has(p)), repeat=st!==2 && newGold;
  requireRule(!(repeat && gain),"同盘触发免费局与金 Wild 重转的先后关系待核对");
  const free=st===2 || gain>0;
  const left=st===2 ? prev!.fs.s-1+gain:gain;
  const total=st===2 ? prev!.fs.ts+gain:gain;
  const fwin=st===2 ? toMinor(prev!.fs.aw??0)+win:0;
  const next=left>0?2:repeat?4:1;
  const ssaw=st===4 ? aw:win;
  const extra=gm>1 || prev?.ge.includes(3);
  const chain=counts(prev,st);
  return {...c.flags,st,nst:next,cs:bet.coin_minor/100,ml:bet.level,rl:board,orl:board,
    mrl:before,mraw:after,now:720,nowpr:heights,gm,ge:[next===1?1:2,...(extra?[3]:[]),11],
    aw:aw/100,tb:paid/100,tbb:paid/100,tw:win/100,np:(win-paid)/100,gwt:winTier(c,win,stake),
    ...fields,...(win?{ctw:win/100,cwc:(prev?.cwc??0)+1}:{}),...(win && st===1?{pcwc:1}:{}),
    ...(chain?{fstc:chain}:{}),...(repeat?{irs:true}:{}),...(ssaw?{ssaw:ssaw/100}:{}),...(scatters?{sc:scatters}:{}),
    ...(free?{fs:{ts:total,...(left?{s:left}:{}),...(st===2 && gain?{as:gain}:{}),...(fwin?{aw:fwin/100}:{})}}:{})};
}
export function calculateCaptured(c:Rules, prev:PgStep|null, source:PgStep, bet:Bet) {
  return step(c,prev,bet,source);
}
export function generateRound(c:Rules, seed:string, bet:Bet) {
  const rng=rngFor(seed);
  return runRound(prev=>step(c,prev,bet,undefined,rng));
}
