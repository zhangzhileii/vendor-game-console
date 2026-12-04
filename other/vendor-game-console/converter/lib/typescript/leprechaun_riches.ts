import {counts,requireRule as check,rngFor,runRound,toMinor,validateBasic,wayWins,winTier,
  type BasicRules,type Bet,type Cell,type PgStep,type Slots} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};

type Frame={fp:number;lp:number;bt:number;ls:number};
type Strip={icons:number[];frames:Frame[]};
export interface Rules extends BasicRules {
  width:number;height:number;paid:Strip[][];free:Strip[][];drops:number[][];changes:number[];
}
export function boardSize(){return 36;}
const cells=(f:Frame)=>Array.from({length:f.lp-f.fp+1},(_,i)=>f.fp+i);
const icon=(n:number)=>Number.isInteger(n)&&n>=0&&n<=12;
export function validateRules(m:Rules){
  validateBasic(m,"leprechaun-framed-ways","leprechaun_riches");
  check(m.width===6&&m.height===6&&Object.keys(m.paytable).length===11,"爱尔兰精灵盘面或赔付表不全");
  for(const pool of [m.paid,m.free,m.drops])check(pool.length===6&&pool.every(col=>col.length),"缺少分列样本");
  check(m.changes.length>0&&m.changes.every(n=>icon(n)&&n>=2),"银框换符号样本无效");
}
function reels(board:number[],frames:Slots<Frame>){
  check(board.length===36&&board.every(icon),"盘面符号无效");
  const first=new Map<number,string>(),esb:Slots<number[]>={};
  for(const [k,f] of Object.entries(frames)){
    check(Number.isInteger(f.fp)&&Number.isInteger(f.lp)&&f.fp>=6&&f.lp<30&&
      Math.floor(f.fp/6)===Math.floor(f.lp/6)&&f.lp>f.fp&&f.lp-f.fp<=3&&
      ((f.bt===1&&(f.ls===1||f.ls===2))||(f.bt===2&&f.ls===1)),"组合框边界或类型无效");
    first.set(f.fp,k);
  }
  const cols:Cell[][]=Array.from({length:6},()=>[]);
  for(let p=0;p<36;){
    const key=first.get(p),positions=key?cells(frames[key]):[p];
    if(key){check(positions.every(i=>board[i]===board[p])&&board[p]>=2,"组合框内符号不符");esb[key]=positions;}
    cols[Math.floor(p/6)].push({key,icon:board[p],cells:positions});p+=positions.length;
  }
  check(Object.keys(esb).length===Object.keys(frames).length,"组合框重叠");
  return {cols,esb};
}

// 只接收新掉落的符号和银框抽样。其余位置、金框变 Wild 和移动记录均由上一步计算。
function drop(prev:PgStep,rns:number[][],change:(key:string)=>number){
  const removed=new Set<number>(prev.ptbr??[]),board:number[]=[],frames:Slots<Frame>={};
  const esst:Slots<{os:number;ns:number}>={},espt:Slots<{op:number[];np:number[]}>={},bweb:Slots<Frame>={};
  const old=prev.rl.slice(),next=new Map<number,number>();
  check(rns.length===6,"掉落列数错误");
  for(const [k,f] of Object.entries(prev.ebb as Slots<Frame>)){
    if(f.bt!==1||prev.eb[k]?.ls===f.ls)continue;
    const ns=f.ls===1?0:change(k);
    check(f.ls===1||(icon(ns)&&ns>=2),"银框变换缺少普通符号");
    esst[k]={os:prev.orl[f.fp],ns};
    for(const p of cells(f))old[p]=ns;
  }
  for(let col=0;col<6;col++){
    board.push(...rns[col]);
    for(let p=6*col;p<6*col+6;p++)if(!removed.has(p)){next.set(p,board.length);board.push(old[p]);}
    check(board.length===6*(col+1),"补位数量与本列消除数量不符");
  }
  for(const [k,f] of Object.entries(prev.ebb as Slots<Frame>)){
    if(!prev.eb[k]&&!esst[k])continue;
    const fp=next.get(f.fp),lp=next.get(f.lp);
    check(fp!==undefined&&lp!==undefined&&lp-fp===f.lp-f.fp,"保留框发生断裂");
    // 散开的金框记录变化前的位置，后续各个 Wild 按重力独立下移。
    if(!prev.eb[k])bweb[k]={...f,ls:0};
    else {frames[k]={...prev.eb[k],fp,lp};if(fp!==f.fp)espt[k]={op:cells(f),np:cells(frames[k])};}
  }
  return {board,frames,rs:{rns,esst,espt,bweb}};
}
type Draw={board:number[];frames:Slots<Frame>;rs:unknown};
function score(m:Rules,prev:PgStep|null,bet:Bet,{board:orl,frames:ebb,rs}:Draw):PgStep{
  const st=prev?.nst??1,free=st===21||st===22,unit=bet.coin_minor*bet.level,stake=20*unit;
  const {cols,esb}=reels(orl,ebb),nowpr=cols.map(c=>c.length),now=nowpr.reduce((a,b)=>a*b,1);
  const {fields:{twp,...fields},win}=wayWins(cols,[],m,unit);
  const removed=new Set<number>(Object.values(fields.wp??{}).flat()),rl=orl.slice();
  const eb:Slots<Frame>={},es:Slots<number[]>={};
  for(const [k,f] of Object.entries(ebb)){
    const hit=removed.has(f.fp);
    if(hit&&f.bt===2)continue;
    if(hit)for(const p of esb[k]){removed.delete(p);if(f.ls===1)rl[p]=0;}
    if(hit&&f.ls===1)continue;
    eb[k]={...f,ls:hit?1:f.ls};es[k]=esb[k];
  }
  const scatter=orl.filter(n=>n===1).length,added=!win&&scatter>=4?15+2*(scatter-4):0;
  const multiplier=free?prev!.fs.nm:1,pay=win*multiplier,total=toMinor(prev?.aw??0)+pay;
  check(Number.isSafeInteger(total)&&total<100000*stake,"十万倍封顶需原版末步验证");
  const ts=(free?prev!.fs.ts:0)+added,s=(free?prev!.fs.s:0)+added-Number(st===21);
  check(s>=0,"免费局余额不足");
  const fs=free||added?{s,ts,nosa:added,m:multiplier,nm:multiplier+Number(free&&!!win),
    lwa:free?win/100:0,aw:((free?toMinor(prev!.fs.aw):0)+pay)/100}:null;
  const nst=win?(free?22:4):s?21:1,tb=st===1?stake:0;
  return {...m.flags,...fields,st,nst,orl,rl,ebb,eb,esb,es,rs,now,nowpr,fs,
    ptbr:removed.size?[...removed].sort((a,b)=>a-b):null,ge:[fs?2:1,11],
    fstc:counts(prev,st),cwc:win?(prev?.cwc??0)+1:0,pcwc:Number(!!win&&st!==4),
    cs:bet.coin_minor/100,ml:bet.level,tb:tb/100,tbb:tb/100,tw:pay/100,ctw:pay/100,
    np:(pay-tb)/100,aw:total/100,ssaw:((st===4||st===22?toMinor(prev!.ssaw):0)+pay)/100,
    gwt:winTier(m,pay,stake),ocr:null,mr:null,wid:0,imw:false,it:false};
}
export function calculateCaptured(m:Rules,prev:PgStep|null,c:PgStep,bet:Bet){
  return score(m,prev,bet,!prev||prev.nst===21?{board:c.orl,frames:c.ebb,rs:null}:
    drop(prev,c.rs.rns,k=>c.rs.esst[k].ns));
}
export function generateRound(m:Rules,seed:string,bet:Bet){
  const rng=rngFor(seed);
  return runRound(prev=>{
    if(prev&&prev.nst!==21){
      const rns=m.drops.map((pool,i)=>Array.from({length:prev.ptbr?.filter((p:number)=>Math.floor(p/6)===i).length??0},()=>rng.pick(pool)));
      return score(m,prev,bet,drop(prev,rns,()=>rng.pick(m.changes)));
    }
    const board:number[]=[],frames:Slots<Frame>={};let id=0;
    for(const pool of prev?m.free:m.paid){
      const strip=rng.pick(pool),start=board.length;
      for(const f of strip.frames)frames[String(++id)]={...f,fp:f.fp+start,lp:f.lp+start};
      board.push(...strip.icons);
    }
    return score(m,prev,bet,{board,frames,rs:null});
  });
}
