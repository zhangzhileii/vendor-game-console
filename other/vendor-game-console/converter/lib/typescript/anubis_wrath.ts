import {counts,requireRule as check,rngFor,runRound,toMinor,validateBasic,wayWins,winTier,
  type BasicRules,type Bet,type PgStep,type Slots} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};
type Strip={reel:number[];mult:number};
export interface Rules extends BasicRules {
  width:number;height:number;paid:Strip[][];free:Strip[][];drops:number[][];
}
export function boardSize(){return 20;}
const icon=(n:number,i:number)=>Number.isInteger(n)&&n>=0&&n<=12&&(i>0||n!==0);
const mult=(n:number)=>Number.isInteger(n)&&n>=3&&n<=500;
export function validateRules(m:Rules){
  validateBasic(m,"anubis-multiplier-ways","anubis_wrath");
  check(m.width===5&&m.height===4&&Object.keys(m.paytable).length===11,"盘面或赔付表不符");
  for(const pools of [m.paid,m.free])check(pools.length===5&&pools.every((p,i)=>p.length&&
    p.every(s=>mult(s.mult)&&s.reel.length===4&&s.reel.every(n=>icon(n,i)))),"缺少起始列或倍率");
  check(m.drops.length===5&&m.drops.every((p,i)=>p.length&&p.every(n=>icon(n,i))),"补位池不符");
}
const columns=[0,1,2,3,4];
function fill(prev:PgStep,draw:(i:number,n:number)=>number[]){
  const rns:Slots<number[]>={},gone=new Set<number>(prev.ptbr);
  const board=columns.flatMap(i=>{
    const kept=prev.rl.slice(4*i,4*i+4).filter((_,j)=>!gone.has(4*i+j));
    if(kept.length===4)return kept;
    const fresh=draw(i,4-kept.length);
    check(fresh?.length===4-kept.length,"掉落列长度不符");
    rns[i]=fresh;
    // 原包按落下的先后列出新符号，盘面按从上到下排列。
    return [...fresh.slice().reverse(),...kept];
  });
  return {board,ttmrl:prev.ttmrl as number[],rns};
}
function score(m:Rules,prev:PgStep|null,bet:Bet,input:{board:number[],ttmrl:number[],rns:Slots<number[]>|null}):PgStep{
  const {board:rl,ttmrl,rns}=input,st=prev?.nst??1,free=st>=21,fall=st===4||st===22;
  check(rl.length===20&&rl.every((n,j)=>icon(n,Math.floor(j/4)))&&ttmrl.length===5&&ttmrl.every(mult),"盘面或倍率非法");
  const unit=bet.coin_minor*bet.level,stake=20*unit,tb=st===1?stake:0;
  const reels=columns.map(i=>rl.slice(4*i,4*i+4).map((icon,j)=>({icon,cells:[4*i+j]})));
  const {fields:{wp,snww,rwsp,lw},win}=wayWins(reels,[],m,unit);
  const ptbr=wp?[...new Set(Object.values(wp).flat())]:null;
  const sc=rl.filter(n=>n===1).length,added=!win&&sc>=3?15+3*(sc-3):0;
  const ts=(free?prev!.fs.ts:0)+added,s=(free?prev!.fs.s:0)+added-Number(st===21);
  check(s>=0,"免费次数不足");
  const nst=win?(free?22:4):s?21:1;
  const before=fall?toMinor(prev!.ssaw):0;
  const present=reels.map(r=>r.some(c=>c.icon===2));
  const ihttmrl=present.map((hit,i)=>!!(fall&&prev!.ihttmrl[i]||hit&&(before+win)));
  const inttmh=ihttmrl.some((hit,i)=>hit&&!(fall&&prev!.ihttmrl[i]));
  const activated=ihttmrl.reduce((n,hit,i)=>n+(hit?ttmrl[i]:0),0);
  const prior=free&&prev!.st>=21?prev!.gm:0;
  // 免费连消期间保留上一显示值，在本次结束时更新。
  const pgm=free&&win&&prev!.st>=21?prev!.pgm:prior;
  const gm=prior+(win?0:activated),tw=win?0:before*(activated?gm:1);
  const ssaw=win?before+win:tw,aw=toMinor(prev?.aw??0)+tw;
  check(Number.isSafeInteger(aw)&&aw<10000*stake,"封顶需单独核验");
  const fs=free||added?{s,ts,as:free?added:0,aw:free?(toMinor(prev!.fs.aw)+tw)/100:0}:null;
  return {...m.flags,st,nst,rl,orl:rl,ttmrl,rns,wp,snww,rwsp,lw,ptbr,sc,fs,gm,pgm,
    ich:present.map(hit=>!win&&hit),ihttmrl,inttmh,icc:!win,crtw:0,
    ge:[...(activated?[3]:[]),nst===21?2:1,11],fstc:counts(prev,st),
    cwc:Number(!!tw),pcwc:Number(free&&!!tw),gwt:winTier(m,tw,stake),
    cs:bet.coin_minor/100,ml:bet.level,tb:tb/100,tbb:tb/100,tw:tw/100,ctw:(ssaw-before)/100,
    np:(tw-tb)/100,aw:aw/100,ssaw:ssaw/100,twbm:before/100,wid:0,imw:false,it:false};
}
export function calculateCaptured(m:Rules,prev:PgStep|null,c:PgStep,bet:Bet){
  return score(m,prev,bet,!prev||prev.nst===21?{board:c.orl,ttmrl:c.ttmrl,rns:null}:fill(prev,i=>c.rns[i]));
}
export function generateRound(m:Rules,seed:string,bet:Bet){
  const rng=rngFor(seed);
  return runRound(prev=>{
    if(prev&&prev.nst!==21)return score(m,prev,bet,fill(prev,(i,n)=>Array.from({length:n},()=>rng.pick(m.drops[i]))));
    const strips=(prev?m.free:m.paid).map(pool=>rng.pick(pool));
    return score(m,prev,bet,{board:strips.flatMap(s=>s.reel),ttmrl:strips.map(s=>s.mult),rns:null});
  });
}
