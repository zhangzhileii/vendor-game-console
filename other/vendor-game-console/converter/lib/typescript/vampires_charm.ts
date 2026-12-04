import {requireRule, rngFor, runRound, toMinor, winTier, type BasicRules, type Bet, type PgStep} from "./symbol_common.js";

export {toMinor};
export type {Bet, PgStep};
export interface Rules extends BasicRules {
  width:number;
  height:number;
  lines:number[][];
  paid_reels:number[][][];
  free_reels:number[][][];
  paid_expansions:number[];
  free_symbols:number[];
}

const awards:Record<number,number>={3:10,4:15,5:20};
const isPaySymbol=(s:number)=>Number.isInteger(s) && s>=2 && s<=10;
const validColumn=(column:number[])=>Array.isArray(column) && column.length===3 &&
  column.every(s=>s===0 || isPaySymbol(s)) && column.filter(s=>s===0).length<=1;
export function boardSize(_model:Rules) {return 15;}

export function validateRules(model:Rules) {
  requireRule(model.family==="vampire-fixed-lines-expansion" && model.implementation==="vampires_charm" &&
    model.width===5 && model.height===3 && model.base_bet===10, "德古拉女爵规则身份或固定线下注数无效");
  requireRule(model.coins.length && model.coins.every(n=>toMinor(n)>0) &&
    model.levels.length && model.levels.every(n=>Number.isSafeInteger(n) && n>0) &&
    model.win_thresholds.length===4 && model.win_thresholds.every((n,i,a)=>n>0 && (!i || a[i-1]<=n)),
    "缺少原版投注档位或大奖档位");
  requireRule(model.lines.length===10 && new Set(model.lines.map(line=>line.join(","))).size===10 &&
    model.lines.every(line=>line.length===5 && line.every((p,i)=>Number.isInteger(p) && Math.floor(p/3)===i)),
    "德古拉女爵十条线图不全或轴位错误");
  requireRule(Object.keys(model.paytable).length===9 && Object.entries(model.paytable).every(([key,row])=>
    isPaySymbol(Number(key)) && Object.keys(row).length===(Number(key)<=5 ? 4 : 3) &&
    (Number(key)<=5 ? [2,3,4,5] : [3,4,5]).every(n=>Number.isSafeInteger(row[n]) && row[n]>0)),
    "德古拉女爵原版符号赔率不全");
  requireRule([model.paid_reels,model.free_reels].every(pool=>pool.length===5 && pool.every(axis=>
    Array.isArray(axis) && axis.length>0 && axis.every(validColumn))), "本款普通或免费局的开发轴样本不足");
  requireRule(model.free_symbols.length && model.free_symbols.every(isPaySymbol) &&
    model.paid_expansions.includes(-1) && model.paid_expansions.some(isPaySymbol) &&
    model.paid_expansions.every(s=>s===-1 || isPaySymbol(s)), "本款随机扩符或免费触发的开发样本不足");
}

function payLines(model:Rules,board:number[],unit:number) {
  const wp:Record<string,number[]>={}, rwsp:Record<string,number>={}, lw:Record<string,number>={};
  let rates=0;
  for (const [i,line] of model.lines.entries()) {
    let highest=0, length=0;
    for (const [key,table] of Object.entries(model.paytable)) {
      const symbol=Number(key);
      let count=0;
      while (count<5 && (board[line[count]]===symbol || board[line[count]]===0)) count++;
      const rate=table[count]??0;
      if (rate>highest || (rate===highest && count>length)) {highest=rate;length=count;}
    }
    if (highest) {
      const key=String(i+1);
      rwsp[key]=highest;wp[key]=line.slice(0,length);lw[key]=highest*unit/100;
      rates+=highest;
    }
  }
  return {fields:rates ? {wp,rwsp,lw} : {},rates};
}

function settle(model:Rules,previous:PgStep|null,board:number[],icon:number,bet:Bet):PgStep {
  requireRule(Array.isArray(board) && board.length===15 && [0,3,6,9,12].every(pos=>validColumn(board.slice(pos,pos+3))),
    "德古拉女爵盘面、图标或 Scatter 轴位不符");
  const free=previous!==null, cs=bet.coin_minor/100, ml=bet.level, unit=bet.coin_minor*ml, stake=10*unit;
  requireRule(model.coins.includes(cs) && model.levels.includes(ml) && Number.isSafeInteger(stake) &&
    (!previous || previous.nst===2 && previous.cs===cs && previous.ml===ml && previous.fs.fss>0), "免费局需承接原投注与剩余次数");
  const sc=board.filter(s=>s===0).length, triggered=sc>=3;
  requireRule(!free || !triggered,"德古拉女爵出现免费局再次触发，须核实同版原包的加局时机与特殊符号是否重选");
  const ct=free || triggered ? 2 : icon===-1 ? 0 : 1;
  requireRule(ct===0 ? icon===-1 : isPaySymbol(icon), "扩符须为本款普通图标");
  requireRule(!free || icon===previous.fs.fsesi, "免费局扩符未沿用触发时的图标");
  const lines=payLines(model,board,unit);
  const expanding=ct===1 || free;
  const count=expanding ? [0,3,6,9,12].filter(p=>board.slice(p,p+3).includes(icon)).length : 0;
  const expand=expanding ? model.paytable[String(icon)][count]??0 : 0;
  const win=(lines.rates+expand*10)*unit, total=previous ? previous.fs.fsts : awards[sc]??0;
  const remaining=previous ? previous.fs.fss-1 : total;
  const freeAward=previous ? toMinor(previous.fs.fsaw??0)+win : 0;
  const accumulated=(previous ? toMinor(previous.aw) : 0)+win, debit=free ? 0 : stake;
  requireRule(Number.isSafeInteger(accumulated) && Number.isSafeInteger(freeAward), "本局累计奖金超出整分表示范围");
  // 原版 protobuf 对零值省略字段；tw、aw、tb、tbb、np 由通用解码器补齐。
  const sw=expanding ? expand : lines.rates;
  return {...model.flags,st:free ? 2 : 1,nst:remaining ? 2 : 1,cs,ml,rl:board,esi:icon,...lines.fields,
    ...(ct ? {ct} : {}),...(sc ? {sc} : {}),...(expand ? {esw:expand/2} : {}),...(sw ? {sw:sw/20} : {}),
    ...(ct===2 ? {fs:{fsts:total,fsesi:icon,...(remaining ? {fss:remaining} : {}),...(freeAward ? {fsaw:freeAward/100} : {})}} : {}),
    ...(free ? {fstc:{"2":total-remaining}} : {}),
    ...(win ? {ctw:win/100,cwc:(previous?.cwc??0)+1,...(!free ? {pcwc:1} : {})} : {}),
    tb:debit/100,tbb:debit/100,tw:win/100,np:(win-debit)/100,aw:accumulated/100,
    ge:[remaining ? 2 : ct===1 ? 3 : 1,11],gwt:winTier(model,win,stake)};
}

export function calculateCaptured(model:Rules,previous:PgStep|null,capture:PgStep,bet:Bet) {
  return settle(model,previous,capture.rl,capture.esi,bet);
}

export function generateRound(model:Rules,seed:string,bet:Bet) {
  const rng=rngFor(seed);
  return runRound(previous=>{
    const pool=previous ? model.free_reels : model.paid_reels;
    const board=pool.flatMap(axis=>rng.pick(axis));
    const icon=previous ? previous.fs.fsesi : board.filter(s=>s===0).length>=3 ? rng.pick(model.free_symbols) : rng.pick(model.paid_expansions);
    return settle(model,previous,board,icon,bet);
  });
}
