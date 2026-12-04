// 只用于同时符合原版对战规则、符号映射和协议的固定线游戏。随机权重仅供本地试玩。
import {requireRule, rngFor, toMinor, winTier, type Bet, type PgStep, type Random} from "./symbol_common.js";
import type {Rules} from "./fixed_grid.js";

type Hand = {p:number;g:number;cp:number};
type Hands = Record<number,Hand>;
type LineAwards = (rules:Rules, board:number[], bet:Bet)=>{tw:number;tb:number;wp:unknown;lw:unknown;rwsp:unknown};
export interface DuelRules {
  gesture:number;
  offers:number[];
  columns:number[][][];
  featureColumns:number[][][];
}
const gestures=[101,102,103];
const positions=Array.from({length:15},(_,i)=>i);
const blankBattle=()=>({hwp:null,sc:0,src:null,tl:0,pwp:null,wp:null,ptl:0,ws:null});
const level=(score:number)=>Math.floor(Math.abs(score)/3)+(score<=-3?3:0);
const percent=(score:number)=>Math.floor(Math.abs(score)*10000/9)/100;
const counts=(s:PgStep,stage:number)=>({...s.fstc,[stage]:(s.fstc?.[stage]??0)+1});
const coins=(minor:number)=>{requireRule(Number.isSafeInteger(minor)&&minor>=0,"奖励金额超出范围");return minor/100;};
export function validateDuel(c:Rules) {
  const d=c.duel;
  requireRule(d && c.width===5 && c.height===3 && c.base_bet===30 && c.wild===0 && d.gesture===1 &&
    c.aliases[12]===2 && c.aliases[13]===3 && d.offers.length>0 &&
    d.offers.every(n=>Number.isSafeInteger(n)&&n>0&&n%10===0),"猜拳对战的规则或符号映射不匹配");
  for(const [j,pools] of [d.columns,d.featureColumns].entries())
    requireRule(pools.length===5 && pools.every((pool,i)=>pool.length && pool.every(col=>col.length===3 &&
      col.filter(v=>v===1).length<=1 && col.every(v=>Number.isInteger(v)&&v>=0&&v<14 &&
        (j===0 ? v!==1 || i===1 || i===3 : v!==1 && v<12)))),"对战轴样本与规则冲突");
}

// 101 石头、102 布、103 剪刀。原客户端用 23 表示平局。
export function winner(hood:number,wolf:number) {
  requireRule(gestures.includes(hood)&&gestures.includes(wolf),"手势编号无效");
  return hood===wolf ? 23 : (hood-wolf+3)%3===1 ? 2 : 3;
}
export function mini(board:number[],ss:Hands) {
  const keys=Object.keys(ss).map(Number);
  requireRule(keys.length===board.filter(v=>v===1).length && keys.every(side=>{
    const h=ss[side];
    return [2,3].includes(side)&&board[h.p]===1&&Math.floor(h.p/3)===(side===2?3:1)
      &&gestures.includes(h.g)&&toMinor(h.cp)>0;
  }),"小游戏图标、位置或金额不匹配");
  if(!keys.length)return null;
  const ws=ss[2]&&ss[3] ? winner(ss[2].g,ss[3].g) : 0;
  return {ss,ws,qa:ss[ws]?.cp??0};
}
export function power(c:Rules,board:number[],previous:number,started:number) {
  requireRule(Number.isInteger(previous)&&Math.abs(previous)<9,"力量进度超出范围");
  const hwp:Record<number,number[]>={2:[],3:[]};
  board.forEach((icon,i)=>{if(c.aliases[icon])hwp[c.aliases[icon]].push(i);});
  const score=Math.max(-9,Math.min(9,previous+hwp[2].length-hwp[3].length));
  return {hwp,sc:Math.abs(score)===9?0:score,src:{2:9+score,3:9-score},tl:level(score),
    ptl:level(previous),pwp:started?percent(previous):null,wp:percent(score),ws:score===0?null:score>0?2:3};
}
function bonus(side:number) {
  return {cs:side,cbr:[-1,-1,-1],aw:0,gr:null,gs:null,ws:null,sfp:null,fs:{s:0,ns:0,aw:0,wr:null,ts:0}};
}
function step(c:Rules,bet:Bet,previous:PgStep|null,rl:number[],st:number,nst:number,tb:number,tw:number):PgStep {
  const paid=toMinor(tw),stake=toMinor(tb),won=Number(paid>0);
  return {...c.flags,st,nst,rl,orl:rl.slice(),cs:bet.coin_minor/100,ml:bet.level,tb,tbb:tb,tw,
    aw:coins(toMinor(previous?.aw??0)+paid),ctw:tw,ssaw:tw,np:(paid-stake)/100,cwc:won,pcwc:won,
    wp:null,lw:null,rwsp:null,gwt:winTier(c,paid,bet.coin_minor*bet.level*c.base_bet),
    ge:[nst===1?1:2,11],fs:null,fstc:previous?counts(previous,st):null,bf:blankBattle(),sf:null,bns:null};
}
export function opening(c:Rules,bet:Bet,rl:number[],hands:Hands,prior:number,started:number,lines:LineAwards):PgStep {
  const bf=power(c,rl,prior,started),sf=mini(rl,hands);
  const side=bf.wp===100?bf.ws:null;
  const result=lines(c,rl,bet);
  const tw=coins(toMinor(result.tw)+toMinor(sf?.qa??0));
  return {...step(c,bet,null,rl,1,side?29+side:1,result.tb,tw),...result,tw,bf,sf,bns:side?bonus(side):null};
}
export function startDuel(c:Rules,bet:Bet,r:Random,prior:number,started:number,lines:LineAwards) {
  const d=c.duel!,rl=d.columns.flatMap(pool=>r.pick(pool)),hands:Hands={};
  rl.forEach((v,p)=>{
    if(v===d.gesture)hands[p<6?3:2]={p,g:r.pick(gestures),cp:coins(bet.coin_minor*bet.level*c.base_bet*r.pick(d.offers)/100)};
  });
  return opening(c,bet,rl,hands,prior,started,lines);
}
export function select(c:Rules,bet:Bet,prev:PgStep,player:number,opponent:number):PgStep {
  const b=prev.bns,side=b?.cs,st=prev.nst,index=b?.cbr.indexOf(-1);
  requireRule((side===2||side===3)&&st===29+side&&index>=0&&index<3,"当前不在出拳阶段");
  const gr:Record<number,number>={[side]:player,[5-side]:opponent};
  const ws=winner(gr[2],gr[3]),cbr=b.cbr.slice();
  // 原版计分板平局不结算本颗心，仍需在同一轮重新出拳。
  if(ws!==23)cbr[index]=side*10+Number(ws===side);
  const ns=ws===side?5:0,ts=b.fs.ts+ns;
  const nst=cbr.includes(-1)?st:ts?st+2:1;
  return {...step(c,bet,prev,prev.rl,st,nst,0,0),orl:Array(15).fill(-1),sf:prev.sf,
    bns:{...b,cbr,gr,gs:player,ws,fs:{s:ts,ns,aw:0,wr:null,ts}}};
}
// 先在原盘确定命中，再同时替换。狼的随机替换必须包括命中的框。
export function replaceWild(side:number,board:number[],frames:number[],r:Random,observed?:number[]|null) {
  requireRule([2,3].includes(side)&&board.length===15&&frames.length===(side===2?5:1)&&
    new Set(frames).size===frames.length&&frames.every(p=>positions.includes(p)),"奖励框位置无效");
  const hits=frames.filter(p=>(side===2?[3,5,7]:[0,2,4,6]).includes(board[p]));
  let cells=hits;
  if(side===3&&hits.length){
    cells=observed??[hits[0],...r.shuffled(positions.filter(p=>p!==hits[0])).slice(0,2+r.index(6))];
    requireRule(cells.length>=3&&cells.length<=8&&cells.includes(hits[0])&&
      new Set(cells).size===cells.length&&cells.every(p=>positions.includes(p)),"狼奖励的百搭位置不符合规则");
  }
  return {rl:board.map((v,i)=>cells.includes(i)?0:v),wr:cells.length?cells:null};
}
export function freeStep(c:Rules,bet:Bet,prev:PgStep,orl:number[],sfp:number[],r:Random,lines:LineAwards,observed?:number[]|null):PgStep {
  const b=prev.bns,st=prev.nst,side=b?.cs;
  requireRule((side===2||side===3)&&st===31+side&&b.fs.s>0,"当前不在免费旋转阶段");
  const {rl,wr}=replaceWild(side,orl,sfp,r,observed);
  const {tw,wp,rwsp,lw}=lines(c,rl,bet),s=b.fs.s-1;
  const aw=coins(toMinor(b.fs.aw)+toMinor(tw));
  return {...step(c,bet,prev,rl,st,s?st:1,0,tw),orl,wp,rwsp,lw,
    bns:{...b,aw,sfp,fs:{...b.fs,s,ns:0,aw,wr}}};
}
export function advance(c:Rules,seed:string,bet:Bet,index:number,prev:PgStep,choice:number|undefined,lines:LineAwards) {
  const r=rngFor(seed+":battle:"+index);
  if(prev.nst===31||prev.nst===32){
    requireRule(choice!==undefined,"请先在原版面板出拳");
    return select(c,bet,prev,choice,r.pick(gestures));
  }
  requireRule(choice===undefined,"免费旋转中不能重复出拳");
  return freeStep(c,bet,prev,c.duel!.featureColumns.flatMap(pool=>r.pick(pool)),
    r.shuffled(positions).slice(0,prev.bns.cs===2?5:1),r,lines);
}
