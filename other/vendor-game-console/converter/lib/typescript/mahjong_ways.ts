import {counts, nonempty, requireRule, rngFor, runRound, toMinor, validateBasic, wayWins, winTier,
  type BasicRules, type Bet, type PgStep, type Random} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};

type Reel={icons:number[];gold:number[]};
type Positions=Record<string,number>;
export interface Rules extends BasicRules {
  paid_reels:Reel[][];
  free_reels:Reel[][];
  refill:[number,number][][];
}
const columns=[0,1,2,3,4];
export function boardSize(_model:Rules){return 30;}
function validIcon(v:number){return Number.isInteger(v) && v>=0 && v<=9;}
function canBeGold(col:number,icon:number){return col>=1 && col<=3 && icon>=2;}

export function validateRules(model:Rules){
  validateBasic(model,"mahjong-ways-gold-cascade","mahjong_ways");
  requireRule(Object.keys(model.paytable).length===8 && [2,3,4,5,6,7,8,9].every(icon=>
    [3,4,5].every(n=>Number.isSafeInteger(model.paytable[icon]?.[n]) && model.paytable[icon][n]>0)),
    "麻将胡了八种符号的三至五轴赔率不完整");
  for(const pool of [model.paid_reels,model.free_reels]){
    requireRule(pool.length===5 && pool.every((reels,col)=>reels.length && reels.every(r=>
      r.icons.length===6 && r.icons.every(validIcon) && new Set(r.gold).size===r.gold.length &&
      r.gold.every(i=>Number.isInteger(i) && i>=0 && i<6 && canBeGold(col,r.icons[i])))),
      "起转列或金色位置与本款原盘不符");
  }
  requireRule(model.refill.length===5 && model.refill.every((pool,col)=>pool.length &&
    pool.every(([v,gold])=>validIcon(v) && (gold===0 || gold===1 && canBeGold(col,v)))),
    "逐轴补位池含无法识别的符号或金色位置");
}

function nextBoard(c:Rules, prev:PgStep|null, st:number, capture?:PgStep, rng?:Random){
  const gold:Positions={};
  let icons:number[]=[];
  if(st!==4 && st!==22){
    let marked:number[];
    if(capture){
      icons=capture.orl.slice();
      marked=Object.values<number>(capture.ssb??{}).sort((a,b)=>a-b);
    }else{
      const reels=(st===21?c.free_reels:c.paid_reels).map(pool=>rng!.pick(pool));
      icons=reels.flatMap(r=>r.icons);
      marked=reels.flatMap((r,col)=>r.gold.map(i=>col*6+i));
    }
    marked.forEach((pos,i)=>{gold[i+1]=pos;});
    return {icons,gold,rs:null};
  }
  requireRule(prev && prev.ptbr?.length,"掉落缺少上一盘的消除位置");
  const removed=new Set<number>(prev.ptbr);
  const moved:Record<string,{op:number;np:number}>={};
  for(const [key,from] of Object.entries<number>(prev.ss??{})){
    const to=from+[...removed].filter(p=>Math.floor(p/6)===Math.floor(from/6) && p>from).length;
    gold[key]=to;
    if(to!==from)moved[key]={op:from,np:to};
  }
  const rns:number[][]=[], rnss:number[][]=[];
  for(const col of columns){
    const start=col*6;
    const kept=prev.rl.slice(start,start+6).filter((_:number,i:number)=>!removed.has(start+i));
    const count=6-kept.length;
    let incoming:number[],marks:number[];
    if(capture){
      incoming=capture.rs?.rns?.[col];
      marks=capture.rs?.rnss?.[col];
      requireRule(Array.isArray(incoming) && incoming.length===count && Array.isArray(marks),"补位数量与实际移除格不符");
    }else{
      const draws=Array.from({length:count},()=>rng!.pick(c.refill[col]));
      incoming=draws.map(([icon])=>icon);
      marks=draws.flatMap(([,gold],i)=>gold?[i]:[]);
    }
    requireRule(new Set(marks).size===marks.length && marks.every(i=>Number.isInteger(i) && i>=0 && i<count &&
      canBeGold(col,incoming[i])),"补入的金色符号超出新格或位于错误卷轴");
    icons.push(...incoming,...kept);
    rns.push(incoming);
    rnss.push(marks);
  }
  const fresh=rnss.flatMap((marks,col)=>marks.map(i=>6*col+i));
  // 新标号按本次抽到金色格的次序分配。抓取能观测这个顺序，老格移动和新格集合由掉落独立确定。
  const order=capture ? Object.entries<number>(capture.ssb??{}).filter(([key])=>!(key in gold))
    .sort(([a],[b])=>Number(a)-Number(b)).map(([,pos])=>pos) : rng!.shuffled(fresh);
  requireRule(order.length===fresh.length && new Set(order).size===fresh.length && order.every(p=>fresh.includes(p)),
    "新金色编号与逐轴补入的格子不一致");
  const last=Math.max(0,...Object.keys(gold).map(Number));
  order.forEach((pos,i)=>{gold[last+i+1]=pos;});
  return {icons,gold,rs:{bsb:[],sspt:moved,rns,rnss}};
}

function settle(c:Rules, prev:PgStep|null, bet:Bet, capture?:PgStep, rng?:Random):PgStep{
  const st=prev?.nst??1, free=st===21 || st===22, drop=st===4 || st===22;
  const cs=bet.coin_minor/100, unit=bet.coin_minor*bet.level, stake=unit*c.base_bet;
  requireRule([1,4,21,22].includes(st) && c.coins.includes(cs) && c.levels.includes(bet.level) &&
    Number.isSafeInteger(stake) && (!prev || prev.cs===cs && prev.ml===bet.level),"麻将胡了状态或投注档无效");
  const {icons,gold,rs}=nextBoard(c,prev,st,capture,rng);
  const marks=Object.values(gold);
  requireRule(icons.length===30 && icons.every(validIcon) && marks.length===new Set(marks).size &&
    marks.every(p=>Number.isInteger(p) && canBeGold(Math.floor(p/6),icons[p])),"原盘或金色位置无效");
  // 每轴头尾各一格在屏外。四个可见位置参与 1024 路计奖。
  const reels=columns.map(col=>[1,2,3,4].map(i=>({icon:icons[col*6+i],cells:[col*6+i]})));
  const {fields,win:base}=wayWins(reels,[],c,unit);
  const winning=new Set<number>(Object.values(fields.wp??{}).flat());
  const replaced=new Set(marks.filter(pos=>winning.has(pos)));
  const rl=icons.map((v,i)=>replaced.has(i)?0:v);
  const remainingGold=Object.fromEntries(Object.entries(gold).filter(([,pos])=>!replaced.has(pos)));
  const ptbr=[...winning].filter(pos=>!replaced.has(pos)).sort((a,b)=>a-b);
  const mi=drop?Math.min(3,prev!.mi+1):0, wm=(free?[2,4,6,10]:[1,2,3,5])[mi], win=base*wm;
  const sc=reels.flat().filter(x=>x.icon===1).length;
  const added=!win && sc>=3 ? 12+2*(sc-3) : 0;
  const old=prev?.fs;
  requireRule(!free || old && old.s>=Number(st===21),"免费次数和上一局不衔接");
  const fs=free?{s:old.s-Number(st===21)+added,ts:old.ts+added,aw:(toMinor(old.aw)+win)/100,nosa:added}:
    added?{s:added,ts:added,aw:0,nosa:added}:null;
  const nst=win?(free?22:4):fs?.s?21:1, debit=st===1?stake:0;
  const total=win+(prev?toMinor(prev.aw):0), spinTotal=win+(drop?toMinor(prev!.ssaw):0);
  requireRule([win,total,spinTotal].every(Number.isSafeInteger),"派彩超过整分范围");
  return {...c.flags, st,nst,cs,ml:bet.level,orl:icons,rl,ssb:nonempty(gold),ss:nonempty(remainingGold),
    rs,wp:fields.wp,snww:fields.snww,rwsp:fields.rwsp,lw:fields.lw,ptbr:ptbr.length?ptbr:null,
    fs,sc,mi,wm,lwa:base/100,tw:win/100,ctw:win/100,aw:total/100,ssaw:spinTotal/100,
    tb:debit/100,tbb:debit/100,np:(win-debit)/100,cwc:win?(drop?prev!.cwc:0)+1:0,pcwc:win && st!==4?1:0,
    fstc:counts(prev,st),ge:[free || added?2:1,11],gwt:winTier(c,win,stake)};
}

export function calculateCaptured(c:Rules,previous:PgStep|null,captured:PgStep,bet:Bet){
  return {...settle(c,previous,bet,captured),_parent_link:previous?"same":"root"};
}
export function generateRound(c:Rules,seed:string,bet:Bet){
  const rng=rngFor(seed);
  return runRound(previous=>settle(c,previous,bet,undefined,rng));
}
