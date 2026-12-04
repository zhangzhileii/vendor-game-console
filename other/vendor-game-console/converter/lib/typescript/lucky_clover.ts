import {counts,requireRule as check,rngFor,runRound,toMinor,validateBasic,winTier,
  type BasicRules,type Bet,type PgStep,type Slots} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};
export interface Rules extends BasicRules {
  width:number;height:number;paid:number[][][];free:number[][][];drops:number[][];
  multipliers:number[];
}
const cols=[0,1,2,3,4,5],positions=Array.from({length:30},(_,i)=>i);
const icon=(n:number)=>Number.isInteger(n)&&((n>=1&&n<=11)||n===33);
export function boardSize(){return 30;}
export function validateRules(m:Rules){
  validateBasic(m,"clover-sticky-count","lucky_clover");
  check(m.width===6&&m.height===5&&m.multipliers.length&&m.multipliers.every(n=>Number.isInteger(n)&&n>=2&&n<=20),"四叶草倍率池错误");
  for(const pool of [m.paid,m.free])check(pool.length===6&&pool.every(col=>col.length&&col.every(r=>r.length===5&&r.every(icon))),"起转卷轴错误");
  check(m.drops.length===6&&m.drops.every(r=>r.length&&r.every(icon)),"补位池错误");
}
function refill(prev:PgStep,rns:number[][]){
  check(Array.isArray(rns)&&rns.length===6,"补位列数错误");
  return cols.flatMap(c=>{
    const kept=positions.filter(i=>Math.floor(i/5)===c&&!prev.ptbr.includes(i)).map(i=>prev.rl[i]);
    check(Array.isArray(rns[c])&&rns[c].length===5-kept.length,"补位数量错误");
    return [...rns[c],...kept];
  });
}
type Reveal=(slots:number[],symbol:number)=>Slots<number>;
function score(m:Rules,prev:PgStep|null,bet:Bet,orl:number[],rns:number[][]|null,reveal:Reveal):PgStep{
  check(orl.length===30&&orl.every(icon),"盘面非法");
  const st=prev?.nst??1,free=st>=21,fall=st===4||st===22;
  const unit=bet.coin_minor*bet.level,stake=20*unit,tb=st===1?stake:0;
  const all=(n:number)=>positions.filter(i=>orl[i]===n),sc=all(1).length;
  const winners=Object.keys(m.paytable).map(Number).filter(n=>all(n).length>=8).sort((a,b)=>a-b);
  const win=!!winners.length,wpl=win?positions.filter(i=>winners.includes(orl[i])):null;
  const ptbr=win?positions.filter(i=>!wpl!.includes(i)&&orl[i]!==1&&orl[i]!==33):null;
  const nwpl=fall?wpl?.filter(i=>i%5<rns![Math.floor(i/5)].length)??[]:null;
  const more=win&&(!fall||!!nwpl?.length),finish=win&&!more;
  const slots=[...all(33),...(free?[30,31,32]:[])],ifa=finish&&slots.length>0;
  const added=!more&&sc>=3?15+2*(sc-3):0;
  // 原规则允许再触发，追加次数按同一散布表推算，另记原局验收。
  const ts=(free?prev!.fs.ts:0)+added,s=(free?prev!.fs.s-Number(st===21):0)+added;
  check(s>=0,"免费次数不足");
  const nst=more?(free?22:4):s?21:1;
  const rl=orl.slice(),ptu=more?wpl!.filter(i=>orl[i]!==winners[0]):ifa?[]:null;
  const nus=ptu?.length?winners[0]:finish&&!ifa?0:-1;
  for(const i of ptu??[])rl[i]=nus;
  let gm=1,top=winners[0];const upgrades:Slots<number[]>={};
  const mf=ifa?reveal(slots,top):null;
  if(ifa){
    check(mf&&typeof mf==='object'&&!Array.isArray(mf)&&Object.keys(mf).every(k=>slots.some(i=>String(i)===k)),"倍率格位置非法");
    let sum=0;
    for(const k of slots){
      if(Object.hasOwn(mf,k)){
        const value=mf[k];
        check(Number.isInteger(value)&&value>=2&&value<=20,"倍率格越界");
        sum+=value;
      }else{
        check(top>2,"已到最高符号");upgrades[k]=[top,top-1];top--;
      }
    }
    gm=sum||1;
    for(const i of wpl!)rl[i]=top;
  }
  const wp:Slots<number[]>={},rwsp:Slots<number>={},wsc:Slots<number>={};
  for(const n of winners){
    const key=ifa?top:n,cells=all(n);
    wp[key]=cells;wsc[key]=cells.length;rwsp[key]=m.paytable[key][cells.length];
    check(Number.isFinite(rwsp[key]),"缺少该符号数量的赔付");
  }
  const before=finish?Object.values(rwsp).reduce((a,b)=>a+b,0)*unit:0,tw=before*gm,aw=toMinor(prev?.aw??0)+tw;
  check(Number.isSafeInteger(aw)&&aw<7500*stake,"封顶分支待核验");
  const fs=free||added?{s,ts,as:free?added:0,aw:free?(toMinor(prev!.fs.aw)+tw)/100:0,cmbv:0,pmbv:0,lwa:0}:null;
  return {...m.flags,st,nst,rl,orl,rns,sc,fs,ptbr,wpl,nwpl,ptu,nus,ifa,gm,...(mf?{mf}:{}),usf:ifa?upgrades:null,
    wp:win?wp:null,wsc:win?wsc:null,rwsp,lw:null,ocr:null,mr:null,sw:win?0:null,inwsf:more,
    ge:[nst===21?2:ifa||nus>0?3:1,11],fstc:counts(prev,st),cwc:Number(!!tw),pcwc:Number(free&&!!tw),
    gwt:winTier(m,tw,stake),cs:bet.coin_minor/100,ml:bet.level,tb:tb/100,tbb:tb/100,tw:tw/100,
    ctw:tw/100,ssaw:tw/100,twbm:ifa?before/100:0,aw:aw/100,np:(tw-tb)/100,crtw:0,wid:0,it:false,imw:false};
}
export function calculateCaptured(m:Rules,prev:PgStep|null,c:PgStep,bet:Bet){
  const fall=prev?.nst===4||prev?.nst===22;
  // 只取原版揭示的单格结果，重新推导升级顺序、合计倍率和派彩。
  return score(m,prev,bet,fall?refill(prev!,c.rns):c.orl,fall?c.rns:null,()=>c.mf);
}
export function generateRound(m:Rules,seed:string,bet:Bet){
  const rng=rngFor(seed);
  return runRound(prev=>{
    const fall=prev?.nst===4||prev?.nst===22;
    const rns=fall?cols.map(c=>prev!.ptbr.filter((i:number)=>Math.floor(i/5)===c).map(()=>rng.pick(m.drops[c]))):null;
    const board=rns?refill(prev!,rns):(prev?m.free:m.paid).flatMap(pool=>rng.pick(pool));
    return score(m,prev,bet,board,rns,(slots,top)=>{
      const mf:Slots<number>={};
      for(const k of slots){
        if(top>2&&rng.index(2))top--;
        else mf[k]=rng.pick(m.multipliers);
      }
      return mf;
    });
  });
}
