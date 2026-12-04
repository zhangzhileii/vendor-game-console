import {counts,requireRule,rngFor,runRound,toMinor,type Bet,type PgStep} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};
type Pair=[number,number];
type Choice=[number,boolean,number];
export interface Rules {
  family:string; implementation:string; width:number; height:number; base_bet:number;
  min_cluster:number; min_gold:number; wild:number; scatter:number;
  free_trigger:number; free_start:number; extra_scatter:number; retrigger:number;
  retrigger_spins:Record<string,number>; coins:number[]; levels:number[]; thresholds:number[];
  paytable:Record<string,Record<string,number>>; weights:Record<string,Choice[][]>;
}
export const boardSize=(m:Rules)=>m.width*m.height;
const asc=(a:number,b:number)=>a-b;
const sorted=(s:Iterable<number>)=>Array.from(s).sort(asc);
const positive=(n:number)=>Number.isSafeInteger(n)&&n>0;
const known=(m:Rules,n:number)=>Number.isSafeInteger(n)&&(n===m.wild||n===m.scatter||Object.hasOwn(m.paytable,n));
export function validateRules(m:Rules){
  requireRule(m.family==="gold-cluster-cascade"&&m.implementation==="symbol_touch","点石成金规则不匹配");
  requireRule([m.width,m.height,m.base_bet,m.min_cluster,m.min_gold,m.free_trigger,m.free_start,m.retrigger,m.extra_scatter].every(positive)
    &&m.width<=10&&m.height<=10&&m.scatter!==m.wild,"盘面或触发条件无效");
  requireRule(m.coins.length&&m.levels.length&&m.coins.every(x=>toMinor(x)>0)&&m.levels.every(positive)
    &&m.thresholds.length===4&&m.thresholds.every((n,i,a)=>n>0&&(!i||n>=a[i-1])),"投注或奖级无效");
  requireRule(Object.keys(m.paytable).length&&Object.values(m.paytable).every(row=>{
    for(let n=m.min_cluster;n<=boardSize(m);n++)if(!positive(row[n]))return false;
    return true;
  })&&positive(m.retrigger_spins[m.retrigger])&&Object.values(m.retrigger_spins).every(positive),"赔付或免费次数不完整");
  for(const key of ["ordinary","ordinary_drop","free","free_drop"]){
    const cols=m.weights[key];
    requireRule(cols?.length===m.width&&cols.every(col=>col.length&&col.every(([icon,gold,n])=>
      known(m,icon)&&typeof gold==="boolean"&&positive(n))),"缺少可核对的分列抽样资料");
  }
}
function groups(cells:Iterable<number>,h:number){
  const left=new Set(sorted(cells)),out:number[][]=[];
  for(const first of left){
    const todo=[first],part:number[]=[];
    while(todo.length){
      const p=todo.pop()!;
      if(!left.delete(p))continue;
      part.push(p);todo.push(p-h,p+h);
      if(p%h)todo.push(p-1);
      if((p+1)%h)todo.push(p+1);
    }
    out.push(part.sort(asc));
  }
  return out;
}
// 倍数可跨过没有 Wild 中奖的步骤。只随同局的计算对象传递，不写入原版回包。
const carry=new WeakMap<PgStep,number>();
function boardFor(m:Rules,prev:PgStep|null,c:Partial<PgStep>,fresh:boolean){
  const board:number[]=[],gold=new Set<number>(),origins=new Map<number,number>(),extra:Record<string,unknown>={};
  const added:number[]=fresh?c.gsp??[]:c.ngsp??[];
  requireRule(new Set(added).size===added.length&&added.every(p=>Number.isInteger(p)&&p>=0&&p<boardSize(m)),"金框位置错误");
  added.forEach(p=>gold.add(p));
  if(fresh)board.push(...c.orl);
  else {
    requireRule(prev&&Array.isArray(c.rns)&&c.rns.length===m.width,"缺少上一盘或补位列");
    const old=new Map<number,number>(prev.gpps??[]),moves:Pair[]=[];
    for(let col=0;col<m.width;col++){
      const drop:number[]=c.rns[col],start=col*m.height;
      requireRule(Array.isArray(drop)&&added.every(p=>p<start||p>=start+m.height||p<start+drop.length),"新增金框必须位于补位格");
      board.push(...drop);
      for(let p=start;p<start+m.height;p++){
        if(prev.ptbr?.includes(p))continue;
        const q=board.length;
        board.push(prev.rl[p]);
        if(old.has(p))origins.set(q,old.get(p)!);
        else if(prev.gsp?.includes(p)){gold.add(q);if(p!==q)moves.push([p,q]);}
      }
      requireRule(board.length===start+m.height,"补位数量与上一盘消除位置不符");
    }
    extra.rns=c.rns;
    if(moves.length)extra.cgsp=moves;
    if(added.length)extra.ngsp=sorted(added);
  }
  requireRule(board.length===boardSize(m)&&board.every(n=>known(m,n)),"盘面尺寸或符号无效");
  return {board,gold,origins,extra};
}
function compute(m:Rules,prev:PgStep|null,c:Partial<PgStep>,bet:Bet):PgStep{
  const st=prev?.nst??1,free=st===21||st===22,fresh=st===1||st===21;
  const cs=bet.coin_minor/100,ml=bet.level,unit=bet.coin_minor*ml,stake=unit*m.base_bet,paid=st===1?stake:0;
  requireRule(m.coins.includes(cs)&&m.levels.includes(ml)&&(!prev||(prev.cs===cs&&prev.ml===ml&&st!==1&&carry.has(prev))),"局内投注或前序状态不匹配");
  const {board,gold,origins,extra}=boardFor(m,prev,c,fresh);
  const cwsp=groups(gold,m.height).filter(g=>g.length>=m.min_gold),golden=new Set(cwsp.flat());
  const rl=board.map((n,p)=>golden.has(p)?m.wild:n);
  const wp:Record<string,number[][]>={},rwsp:Record<string,number[]>={},wins=new Set<number>();
  let base=0;
  for(const [s,table] of Object.entries(m.paytable)){
    const parts=groups(rl.flatMap((n,p)=>n===m.wild||n===Number(s)?[p]:[]),m.height)
      .filter(g=>g.length>=m.min_cluster&&g.some(p=>rl[p]===Number(s)));
    if(!parts.length)continue;
    wp[s]=parts;
    rwsp[s]=parts.map(g=>{
      g.forEach(p=>wins.add(p));
      requireRule(positive(table[g.length]),"原版未核实该连通块赔付");
      base+=unit*table[g.length];return table[g.length];
    });
  }
  const wpl=sorted(wins),wilds=wpl.filter(p=>rl[p]===m.wild).length;
  let multiplier=(prev?carry.get(prev)!:0)+wilds;
  const wsm=wilds?multiplier:1,win=base*wsm,wgsp=wpl.filter(p=>gold.has(p)&&!golden.has(p));
  for(const p of [...golden,...wgsp]){origins.set(p,board[p]);rl[p]=m.wild;}
  const sc=board.filter(n=>n===m.scatter).length;
  let left=(prev?.fs?.s??0)-(st===21?1:0),total=prev?.fs?.ts??0,added=0;
  requireRule(left>=0&&Number.isSafeInteger(win),"免费次数或派彩越界");
  if(!win&&!free&&sc>=m.free_trigger){
    left=total=m.free_start+(sc-m.free_trigger)*m.extra_scatter;multiplier=0;
  }else if(!win&&free&&sc>=m.retrigger){
    added=m.retrigger_spins[sc];
    requireRule(positive(added),"免费重触发的 Scatter 数量尚未核对，本局未扣款");
    left+=added;total+=added;
  }
  const nst=win?(free?22:4):(left?21:1),subtotal=(fresh?0:toMinor(prev?.ssaw??0))+win;
  const step:PgStep={...extra,st,nst,orl:board,rl,wsm,cs,ml,tb:paid/100,tbb:paid/100,tw:win/100,np:(win-paid)/100,
    aw:(toMinor(prev?.aw??0)+win)/100,wt:"C",wk:"0_C",pf:1,ge:[nst===21?2:wsm>1?3:1,11],
    gwt:m.thresholds.filter(q=>win>=stake*q).length||-1};
  if(gold.size)step.gsp=sorted(gold);
  if(cwsp.length)step.cwsp=cwsp;
  if(wgsp.length)step.wgsp=wgsp;
  if(origins.size)step.gpps=Array.from(origins).sort((a,b)=>a[0]-b[0]);
  if(sc)step.sc=sc;
  if(subtotal)step.ssaw=subtotal/100;
  if(win){
    Object.assign(step,{wp,rwsp,wpl,ptbr:wpl.filter(p=>!wgsp.includes(p)),twbm:base/100,ctw:win/100,
      cwc:fresh?1:prev!.cwc+1,wsc:{},sw:{},cp:{}});
    if(st!==4)step.pcwc=1;
    for(const [s,rates] of Object.entries(rwsp)){
      step.wsc[s]=wp[s].flat().length;
      step.sw[s]=[unit*rates[0]/100,unit*rates.reduce((a,b)=>a+b,0)/100];
      step.cp[s]=rates.map(q=>[unit*q/100,unit*q*wsm/100]);
    }
  }
  if(st!==1)step.fstc=counts(prev,st);
  if(total)step.fs=Object.fromEntries(Object.entries({s:left,ts:total,as:added,aw:(toMinor(prev?.fs?.aw??0)+(free?win:0))/100}).filter(([,v])=>v));
  carry.set(step,multiplier);
  return step;
}
export const calculateCaptured=(m:Rules,prev:PgStep|null,c:PgStep,bet:Bet)=>compute(m,prev,c,bet);
export function generateRound(m:Rules,seed:string,bet:Bet){
  const rng=rngFor(seed);
  return runRound(prev=>{
    const st=prev?.nst??1,fresh=st===1||st===21;
    const pools=m.weights[(st>=21?"free":"ordinary")+(fresh?"":"_drop")];
    const gold:number[]=[],columns=pools.map((choices,col)=>{
      const n=fresh?m.height:prev!.ptbr.filter((p:number)=>Math.floor(p/m.height)===col).length;
      return Array.from({length:n},(_,row)=>{
        let ticket=rng.index(choices.reduce((sum,x)=>sum+x[2],0));
        const [icon,marked]=choices.find(x=>(ticket-=x[2])<0)!;
        if(marked)gold.push(col*m.height+row);
        return icon;
      });
    });
    return compute(m,prev,fresh?{orl:columns.flat(),gsp:gold}:{rns:columns,ngsp:gold},bet);
  });
}
