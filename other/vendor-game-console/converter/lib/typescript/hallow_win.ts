import {counts,nonempty,positions,requireRule as check,rngFor,runRound,toMinor,winTier,
  type BasicRules,type Bet,type PgStep,type Slots} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};
export interface Rules extends BasicRules {
  lines:number[][];paid:number[][][];free:number[][][];eligible:number;mini:number;
}
export function boardSize(){return 20;}
export function validateRules(m:Rules){
  check(m.family==="halloween-moving-wild"&&m.implementation==="hallow_win"&&m.base_bet===30,"万胜狂欢夜版本不符");
  check(m.lines.length===30&&new Set(m.lines.map(x=>x.join())).size===30&&
    m.lines.every(line=>line.length===5&&line.every((n,i)=>Number.isInteger(n)&&Math.floor(n/4)===i)),"缺少完整支付线图");
  check([0,2,3,4,5,6,7,8,9].every(k=>[3,4,5].every(n=>Number.isInteger(m.paytable[k]?.[n])&&m.paytable[k][n]>0)),"缺少原版赔付表");
  check([m.paid,m.free].every(cols=>cols.length===5&&cols.every(pool=>pool.length))&&m.eligible>=m.mini&&m.mini>0,"缺少普通、免费或小幽灵样本");
}
function lines(m:Rules,board:number[],unit:number){
  const wp:Slots<number[]>={},lw:Slots<number>={},rwsp:Slots<number>={};let win=0;
  m.lines.forEach((line,i)=>{
    let best=0,len=0;
    for(const [k,table] of Object.entries(m.paytable)){
      let n=0;while(n<5&&(board[line[n]]===0||board[line[n]]===Number(k)))n++;
      // 三个前导 Wild 与延长的普通符号同赔时，原盘标出更长的中奖线。
      if(table[n]>best||(table[n]===best&&n>len)){best=table[n];len=n;}
    }
    if(!best)return;
    wp[i+1]=line.slice(0,len);rwsp[i+1]=best;lw[i+1]=best*unit/100;win+=best*unit;
  });
  return {wp:nonempty(wp),lw:nonempty(lw),rwsp:nonempty(rwsp),win};
}
function step(m:Rules,prev:PgStep|null,bet:Bet,orl:number[],wm:Slots<number>|undefined,sr:Slots<number>|undefined):PgStep{
  check(orl.length===20&&orl.every(n=>Number.isInteger(n)&&n>=0&&n<=9),"原盘面无效");
  const free=prev!==null,st=free?3:1,unit=bet.coin_minor*bet.level,stake=30*unit,tb=free?0:stake;
  const rl=orl.slice(),sc=positions(orl,1).length;
  check(sc<=5&&(!free||sc===0),"免费局不应出现 Scatter");
  if(free){
    // 免费第一步不继承付费触发盘面的 Wild。
    const wild=prev.st===3?positions(prev.rl,0):[];
    check(wm&&Object.keys(wm).length===wild.length&&new Set(Object.values(wm)).size===wild.length,"移动 Wild 数量不一致");
    for(const old of wild){
      const p=wm[old];check(Number.isInteger(p)&&p>=0&&p<20,"移动 Wild 缺少对应位置");rl[p]=0;
    }
  }
  if(sr){
    const keys=Object.keys(sr),symbol=sr[keys[0]];
    check(!free&&!sc&&!lines(m,orl,unit).win&&keys.length>=5&&keys.length<=8&&[2,3,4,5].includes(symbol),"小幽灵触发或替换数量不符");
    for(const k of keys){check(String(Number(k))===k&&Number.isInteger(+k)&&+k>=0&&+k<20&&sr[k]===symbol,"小幽灵替换位置无效");rl[+k]=symbol;}
  }
  const {win,...wins}=lines(m,rl,unit);
  check(!sr||win>0,"小幽灵替换后应中奖");
  const ts=free?prev.bns.ts:([0,0,0,8,12,20][sc]),s=free?prev.bns.s-1:ts;
  check(s>=0&&Number.isSafeInteger(win),"免费次数或金额无效");
  const bns=ts?{s,ts,cmbv:0,pmbv:0,lwa:0,twbm:0,aw:free?(toMinor(prev.bns.aw)+win)/100:0,...(free?{wm}:{})}:null;
  return {...m.flags,...wins,orl,rl,sc,bns,mhf:sr?{sr}:null,st,nst:s?3:1,ge:[s?2:sr?3:1,11],
    fs:null,imw:false,it:false,wid:0,fstc:counts(prev,st),pcwc:Number(win>0),cwc:win?(prev?.cwc??0)+1:0,
    cs:bet.coin_minor/100,ml:bet.level,tb:tb/100,tbb:tb/100,tw:win/100,ssaw:win/100,ctw:win/100,
    aw:(toMinor(prev?.aw??0)+win)/100,np:(win-tb)/100,gwt:winTier(m,win,stake)};
}
export function calculateCaptured(m:Rules,prev:PgStep|null,c:PgStep,bet:Bet){
  return step(m,prev,bet,c.orl,c.bns?.wm,c.mhf?.sr);
}
export function generateRound(m:Rules,seed:string,bet:Bet){
  const rng=rngFor(seed),all=Array.from({length:20},(_,i)=>i);
  return runRound(prev=>{
    const board=(prev?m.free:m.paid).flatMap(pool=>rng.pick(pool));
    if(prev){
      const targets=rng.shuffled(all),wm:Slots<number>={};
      if(prev.st===3)positions(prev.rl,0).forEach((p,i)=>wm[p]=targets[i]);
      return step(m,prev,bet,board,wm,undefined);
    }
    let sr:Slots<number>|undefined;
    if(!board.includes(1)&&!lines(m,board,1).win&&rng.index(m.eligible)<m.mini){
      const symbol=2+rng.index(4),line=rng.pick(m.lines).slice(0,3);
      const cells=line.concat(rng.shuffled(all.filter(i=>!line.includes(i))).slice(0,2+rng.index(4)));
      sr=Object.fromEntries(cells.map(i=>[i,symbol]));
    }
    return step(m,null,bet,board,undefined,sr);
  });
}
