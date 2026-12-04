import {counts,positions,requireRule,rngFor,runRound,toMinor,validateBasic,winTier,
 type BasicRules,type Bet,type PgStep,type Slots} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};
export interface Rules extends BasicRules {
 paid:number[][][]; free:number[][][]; drops:number[][];
 wheel:number[]; scatter:Slots<number>;
}
export function boardSize(_m:Rules){return 30;}
export function validateRules(m:Rules){
 validateBasic(m,"alarm-wheel-count","zombie_blasters");
 requireRule(m.wheel.length===24&&m.wheel.every(v=>Number.isInteger(v)&&v>=5&&v<=50),"缺转盘倍率");
 for(const pools of [m.paid,m.free])requireRule(pools.length===6&&pools.every(c=>c.length&&c.every(v=>v.length===5)),"缺初盘");
 requireRule(m.drops.length===6&&m.drops.every(c=>c.length),"缺补位");
}
function build(m:Rules,p:PgStep|null,bet:Bet,open:()=>number[],fill:(i:number,n:number)=>number[],wheel:()=>number):PgStep{
 const st=p?.nst??1,free=st>=21,drop=st===4||st===22;
 const rns:number[][]=[];
 const rl=drop?Array.from({length:6},(_,i)=>{
   const keep=p!.rl.slice(5*i,5*i+5).filter((_,j)=>!p!.ptbr.includes(i*5+j));
   const add=fill(i,5-keep.length);
   requireRule(add.length+keep.length===5,"补位数与消除位置不符");
   rns.push(add);return [...add,...keep];
 }).flat():open();
 requireRule(rl.length===30&&rl.every(i=>Number.isInteger(i)&&i>=1&&i<=12),"盘面非法");
 const unit=bet.coin_minor*bet.level,stake=20*unit,tb=st===1?stake:0;
 const sc=positions(rl,1).length,ttc=positions(rl,11).length,tmc=positions(rl,12).length;
 requireRule(ttc<=1,"警报超过已验证数量");
 const wp:Slots<number[]>={},rwsp:Slots<number>={},sw:Slots<number>={};
 let ctw=0;
 for(let n=2;n<=10;n++){
   const hits=positions(rl,n);
   if(hits.length<8)continue;
   const rate=m.paytable[n][hits.length];requireRule(rate>0,"缺赔付倍率");
   wp[n]=hits;rwsp[n]=rate;sw[n]=unit*rate/100;ctw+=unit*rate;
 }
 const wpl=Object.values(wp).flat().sort((a,b)=>a-b),more=wpl.length>0;
 const extra=more?0:free?(sc>=3?5:0):sc>=4?Math.min(20,10+5*(sc-4)):0;
 const scatter=!more&&sc>=4?m.scatter[Math.min(sc,6)]:0;
 if(scatter){rwsp[1]=scatter/20;ctw+=unit*scatter;}
 const subtotal=(drop?toMinor(p!.ssaw):0)+ctw,base=more?0:subtotal;
 const alarm=!!(base&&ttc),swi=alarm?wheel():-1;
 requireRule(!alarm||Number.isInteger(swi)&&swi>=0&&swi<m.wheel.length,"转盘格号无效");
 const ctgm=!base?0:alarm?m.wheel[swi]*(tmc+1):tmc*2;
 const atgm=(p?.fs?.atgm??0)+ctgm,gm=base?atgm:0;
 // 本步出现新倍率才使用累计倍率。没有新倍率的免费局按基础奖结算。
 const tw=base*(ctgm?gm:1),aw=toMinor(p?.aw??0)+tw;
 requireRule(Number.isSafeInteger(aw)&&aw<10000*stake,"达到封顶，需核对截断和结束回包");
 const left=(p?.fs?.s??0)-Number(st===21)+extra,ts=(p?.fs?.ts??0)+extra;
 requireRule(left>=0,"免费局次数不足");
 const fa=toMinor(p?.fs?.aw??0)+(free?tw:0);
 const nst=more?(free?22:4):left?21:1;
 const out:PgStep={...m.flags,st,nst,rl,orl:rl.slice(),cs:bet.coin_minor/100,ml:bet.level,
   tb:tb/100,tbb:tb/100,tw:tw/100,np:(tw-tb)/100,aw:aw/100,
   ge:[nst===21?2:1,...(gm?[3]:[]),11],gwt:winTier(m,tw,stake)};
 if(st!==1)out.fstc=counts(p,st);
 if(drop)out.rns=rns;
 if(more)Object.assign(out,{wp,wpl,ptbr:wpl,sw});
 if(ctw)Object.assign(out,{ctw:ctw/100,rwsp});
 if(subtotal)out.ssaw=subtotal/100;
 if(base)Object.assign(out,{twbm:base/100,cwc:1});
 if(base&&st!==4)out.pcwc=1;
 if(sc)out.sc=sc;
 if(scatter){
   // 当前只有四枚散布、此投注档的展示字段原证，不外推其他档位。
   requireRule(sc===4&&bet.coin_minor===1&&bet.level===10,"散布展示字段缺同档原证");
   out.sp=1.2;
 }
 if(tmc)out.tmc=tmc;
 if(ttc)out.ttc=ttc;
 if(gm)out.gm=gm;
 if(ctgm)out.ctgm=ctgm;
 if(!free||alarm)out.swi=swi;
 if(alarm)out.swv=m.wheel[swi];
 if(free||extra)out.fs={ts,...(left?{s:left}:{}),...(fa?{aw:fa/100}:{}),...(free&&atgm?{atgm}:{}),...(free&&extra?{as:extra}:{})};
 return out;
}
export function calculateCaptured(m:Rules,p:PgStep|null,c:PgStep,bet:Bet){
 return build(m,p,bet,()=>c.orl,(i,n)=>c.rns[i]??[],()=>c.swi??-1);
}
export function generateRound(m:Rules,seed:string,bet:Bet){
 const rng=rngFor(seed);
 return runRound(p=>{
   let alarms=0;
   if(p&&(p.nst===4||p.nst===22))alarms=positions(p.rl,11).length;
   return build(m,p,bet,()=>(p?.nst===21?m.free:m.paid).flatMap(pool=>{
     const col=rng.pick(alarms?pool.filter(c=>!c.includes(11)):pool);
     alarms+=positions(col,11).length;return col;
   }),(i,n)=>Array.from({length:n},()=>{
     const icon=rng.pick(alarms?m.drops[i].filter(v=>v!==11):m.drops[i]);
     if(icon===11)alarms++;return icon;
   }),()=>rng.index(m.wheel.length));
 });
}
