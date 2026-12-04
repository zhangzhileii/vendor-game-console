import {counts,requireRule as check,rngFor,runRound,toMinor,validateBasic,wayWins,winTier,
  type BasicRules,type Bet,type PgStep,type Slots} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};
type Strip={reel:number[];length:number};
export interface Rules extends BasicRules {
  width:number;height:number;paid:Strip[][];free:Strip[][];drops:number[][][];lengths:number[];
}
export function boardSize(){return 20;}
const cols=[0,1,2,3,4],visible=[1,2,3];
const icon=(n:number,i:number)=>Number.isInteger(n)&&n>=0&&n<=10&&(i>=2||n!==0);
export function validateRules(m:Rules){
  validateBasic(m,"fireworks-stacked-ways","wild_fireworks");
  check(m.width===5&&m.height===4&&Object.keys(m.paytable).length===9,"盘面或赔付表不符");
  for(const pool of [m.paid,m.free])check(pool.length===5&&pool.every((p,i)=>p.length&&
    p.every(s=>s.reel.length===4&&s.reel.every(n=>icon(n,i))&&Number.isInteger(s.length)&&s.length>=0)),"卷轴不符");
  check(m.lengths.length&&m.lengths.every(n=>Number.isSafeInteger(n)&&n>0),"缺少新增堆叠长度");
  check(m.drops.length===5&&m.drops.every((p,i)=>p.length&&p.every(r=>r.length&&r.every(n=>n!==0&&icon(n,i)))),"补位池不符");
}
function sticky(p:PgStep|null,i:number){
  return p?.nst===21&&p.fs.swp?.some((j:number)=>Math.floor(j/4)===i);
}
function fill(p:PgStep,draw:(i:number,n:number)=>number[]){
  const gone=new Set(Object.values(p.wp as Slots<number[]>).flat()),rns:number[][]=[];
  const board=cols.flatMap(i=>{
    const kept=p.rl.slice(4*i,4*i+4).filter((_,j)=>!gone.has(4*i+j));
    const fresh=draw(i,4-kept.length);
    check(fresh?.length===4-kept.length,"掉落列长度不符");
    rns.push(fresh);
    return [...fresh,...kept];
  });
  return {board,rns};
}
function score(m:Rules,p:PgStep|null,bet:Bet,input:{board:number[],rns:number[][]|null},length:(i:number)=>number,compact=false){
  const {board:orl,rns}=input,st=p?.nst??1,free=st>=21,fall=st===4||st===22;
  check(orl.length===20&&orl.every((n,j)=>icon(n,Math.floor(j/4))),"原盘不符");
  const rl=orl.slice(),iwp:number[]=[],ewc=cols.map(()=>0);
  const wa=cols.map(i=>{
    const start=i*4,zero=visible.filter(j=>orl[start+j]===0);
    if(sticky(p,i)){
      check(visible.every(j=>!p!.fs.swp.includes(start+j)||orl[start+j]===0),"上一免费局黏格丢失");
      return p!.baf.wa[i];
    }
    if(fall&&p!.baf.wa[i]){
      const old=p!.baf.wa[i],fresh=rns![i];
      const stacked=Math.min(fresh.length,Math.max(0,old-1));
      check(fresh.every((n,j)=>(n===0)===(j>=fresh.length-stacked)),"堆叠补位与剩余长度不符");
      return Math.max(0,old-fresh.length);
    }
    if(!zero.length)return 0;
    check(orl[start]===0&&zero.every((j,k)=>j===k+1),"新增 Wild 必须从列顶连续落下");
    const n=length(i);
    check(Number.isSafeInteger(n)&&n>0,"新增堆叠缺少长度");
    ewc[i]=1;
    for(let j=0;j<4;j++)if(orl[start+j]===0)iwp.push(start+j);
    if(st===21)rl.fill(0,start,start+4);
    return n;
  });
  const unit=bet.coin_minor*bet.level,stake=unit*20,tb=st===1?stake:0;
  const reels=cols.map(i=>visible.map(j=>({icon:rl[4*i+j],cells:[4*i+j]})));
  const {fields:{wp,snww,lw,rwsp},win}=wayWins(reels,[],m,unit);
  let tw=win;const doubled:Slots<number>={};
  for(const [k,pos] of Object.entries(wp??{}))if(pos.some(j=>rl[j]===0)){
    const amount=toMinor(lw![k]);tw+=amount;doubled[k]=2*amount/100;
  }
  const visibleCells=cols.flatMap(i=>visible.map(j=>4*i+j));
  const sc=win?0:visibleCells.filter(j=>rl[j]===1).length,added=sc>=3?10+2*(sc-3):0;
  check(!(free&&added),"免费再触发尚需原局验证");
  const ts=(free?p!.fs.ts:0)+added,s=(free?p!.fs.s:0)+added-Number(st===21);
  check(s>=0,"免费次数不足");
  const nst=win?(free?22:4):s?21:1;
  const swp=!free?null:win?p!.fs.swp:visibleCells.filter(j=>rl[j]===0);
  const fs=free||added?{s,ts,swp,lwa:0,aw:((free?toMinor(p!.fs.aw):0)+tw)/100}:null;
  const aw=toMinor(p?.aw??0)+tw,ssaw=(fall?toMinor(p!.ssaw):0)+tw;
  check(Number.isSafeInteger(aw),"累计派彩超出整分范围");
  return {...m.flags,st,nst,orl,rl,rns,baf:{ewc,iwp,wa},wp,snww,lw,rwsp,lwm:win?(compact?0:doubled):null,
    fs,sc,ge:[nst===21?2:1,11],fstc:counts(p,st),cwc:win?(fall?p!.cwc:0)+1:0,pcwc:Number(!!win&&st!==4),
    cs:bet.coin_minor/100,ml:bet.level,tb:tb/100,tbb:tb/100,tw:tw/100,ctw:tw/100,np:(tw-tb)/100,
    aw:aw/100,ssaw:ssaw/100,gwt:winTier(m,tw,stake),ocr:null,mr:null,wid:0,imw:false,it:false};
}
export function calculateCaptured(m:Rules,p:PgStep|null,c:PgStep,bet:Bet){
  // 原包有省略明细的数字零形式。实际派彩始终按盘面独立翻倍。
  const result=score(m,p,bet,p&&p.nst!==21?fill(p,i=>c.rns[i]):{board:c.orl,rns:null},i=>c.baf.wa[i],c.lwm===0);
  // 两种原包分别省略或显式提供零值 lwa。同一免费局内保持触发时的格式。
  if(result.fs){
    const has=(fs:object)=>Object.prototype.hasOwnProperty.call(fs,"lwa");
    if(!(p?.fs?has(p.fs):has(c.fs??{})))Reflect.deleteProperty(result.fs,"lwa");
  }
  return result;
}
export function generateRound(m:Rules,seed:string,bet:Bet){
  const rng=rngFor(seed);
  return runRound(p=>{
    if(p&&p.nst!==21){
      const input=fill(p,(i,n)=>{
        const pool=m.drops[i].flat(),stack=Math.min(n,Math.max(0,p.baf.wa[i]-1));
        if(n&&i>=2&&!p.baf.wa[i]&&p.rl[4*i]===0)return Array<number>(n).fill(0);
        return [...Array.from({length:n-stack},()=>rng.pick(pool)),...Array<number>(stack).fill(0)];
      });
      return score(m,p,bet,input,()=>rng.pick(m.lengths));
    }
    const strips=(p?m.free:m.paid).map(pool=>rng.pick(pool));
    const board=strips.flatMap((s,i)=>sticky(p,i)?p!.rl.slice(4*i,4*i+4):s.reel);
    return score(m,p,bet,{board,rns:null},i=>strips[i].length);
  });
}
