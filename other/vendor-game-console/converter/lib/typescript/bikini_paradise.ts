import {requireRule, rngFor, runRound, toMinor, winTier, type BasicRules, type Bet, type PgStep} from "./symbol_common.js";

export {toMinor};
export type {Bet,PgStep};
export interface Rules extends BasicRules {
  width:number; height:number;
  lines:number[][];
  paid_reels:number[][][]; free_reels:number[][][];
}
const width=5, height=4;
export function boardSize(_model:Rules) {return width*height;}

function validColumn(column:number[]) {
  return Array.isArray(column) && column.length===height &&
    column.every(id=>Number.isInteger(id) && (id===0 || id===1 || id>=3 && id<=12)) &&
    column.filter(id=>id===1).length<=1 && !(column.includes(0) && column.includes(1));
}
export function validateRules(model:Rules) {
  requireRule(model.family==="bikini-stacked-wild-lines" && model.implementation==="bikini_paradise" &&
    model.width===width && model.height===height && model.base_bet===25, "比基尼天堂规则身份或基础注数不符");
  requireRule(model.lines.length===25 && new Set(model.lines.map(line=>line.join(","))).size===25 &&
    model.lines.every(line=>line.length===width && line.every((p,c)=>Number.isInteger(p) && Math.floor(p/height)===c)),
    "缺少比基尼天堂原版25线图或坐标错误");
  requireRule(Object.keys(model.paytable).length===10 && Object.entries(model.paytable).every(([id,odds])=>
    /^(?:[3-9]|1[0-2])$/.test(id) && Object.keys(odds).length===3 &&
    [3,4,5].every(count=>Number.isSafeInteger(odds[count]) && odds[count]>0)),
    "比基尼天堂原版三到五连赔付不全");
  requireRule(model.coins.length>0 && model.coins.every(n=>toMinor(n)>0) &&
    model.levels.length>0 && model.levels.every(n=>Number.isSafeInteger(n) && n>0) &&
    model.win_thresholds.length===4 && model.win_thresholds.every((n,i,a)=>n>0 && (!i || a[i-1]<n)),
    "缺少比基尼天堂原投注档或大奖阈值");
  requireRule([model.paid_reels,model.free_reels].every(pool=>Array.isArray(pool) && pool.length===width &&
    pool.every(column=>Array.isArray(column) && column.length>0 && column.every(validColumn))),
    "普通或免费局逐轴开发样本缺失");
}

function payLines(model:Rules, board:number[], unit:number) {
  const wp:Record<string,number[]>={}, rwsp:Record<string,number>={}, lw:Record<string,number>={};
  let base=0;
  for (const [idx,line] of model.lines.entries()) {
    const icon=line.map(p=>board[p]).find(s=>s!==0);
    requireRule(icon!==undefined,"五轴同线全 Wild 的替代赔付尚缺原局");
    if (icon===1) continue;
    let count=0;
    while (count<width && (board[line[count]]===icon || board[line[count]]===0)) count++;
    const rate=model.paytable[icon][count];
    if (!rate) continue;
    const id=String(idx+1), cash=rate*unit;
    wp[id]=line.slice(0,count); rwsp[id]=rate; lw[id]=cash/100;
    base+=cash;
  }
  return {base, fields:base ? {wp,rwsp,lw,wabm:base/100} : {}};
}

function settle(model:Rules,previous:PgStep|null,raw:number[],bet:Bet):PgStep {
  const free=previous!==null,coin=bet.coin_minor, ml=bet.level, cs=coin/100, unit=coin*ml, stake=unit*25;
  requireRule(model.coins.includes(cs) && model.levels.includes(ml) && Number.isSafeInteger(stake) &&
    (!previous || previous.nst===2 && previous.fs.s>0 && previous.cs===cs && previous.ml===ml),
    "免费局必须沿用触发时的投注档和剩余次数");
  requireRule(Array.isArray(raw) && raw.length===20,"比基尼天堂盘面长度错误");
  const rl=raw.slice(), wppr:number[][]=[], before:number[][]=[], rwm:number[]=[];
  const sc=raw.filter(id=>id===1).length;
  requireRule(!free || sc<3,"免费重触发需要同版剩余次数、追加次数和最终结算原件");
  requireRule(sc<=3,"四或五个 Scatter 的12或20次免费已写入原规则，触发及结算回包尚缺");
  for (let c=0;c<width;c++) {
    const axis=raw.slice(c*height,(c+1)*height);
    requireRule(validColumn(axis),"出现未经核实的符号、Scatter 或 Wild 轴形");
    const wild=axis.flatMap((id,i)=>id===0 ? [i] : []);
    before.push(wild);
    if (free && wild.length) rl.fill(0,c*height,(c+1)*height);
    const visible=free && wild.length ? [0,1,2,3] : wild;
    wppr.push(visible);
    if (visible.length===height) rwm.push(c+1);
  }
  requireRule(rwm.length!==width,"全盘叠 Wild 的5000倍原版金额已知，分线与总账字段仍需原件");
  const lines=payLines(model,rl,unit);
  const wm=rwm.reduce((n,col)=>n*col,1), win=lines.base*wm, triggered=!free && sc===3;
  requireRule(!triggered || !win,"三个 Scatter 与线奖同一步的免费首局累计字段尚待原包核实");
  const left=free ? previous.fs.s-1 : triggered ? 8 : 0;
  const total=free ? previous.fs.ts : left;
  const accumulated=(free ? toMinor(previous.aw) : 0)+win;
  const freeWin=(free ? toMinor(previous.fs.aw??0) : 0)+(free ? win : 0);
  const debit=free ? 0 : stake;
  requireRule([win,accumulated,freeWin].every(Number.isSafeInteger),"原版派彩超出整分精度");
  const fs=free ? {ts:total,...(left ? {s:left} : {}),...(freeWin ? {aw:freeWin/100} : {}),wpbn:before} :
    triggered ? {ts:total,s:left,nosa:left} : null;
  return {...model.flags,st:free ? 2 : 1,nst:left ? 2 : 1,cs,ml,rl,orl:raw.slice(),wppr,wm,...lines.fields,
    ...(rwm.length ? {rwm} : {}), ...(sc ? {sc} : {}), ...(fs ? {fs} : {}),
    ...(free ? {fstc:{"2":total-left}} : {}),
    ...(win ? {ctw:win/100,cwc:(previous?.cwc??0)+1,...(!free ? {pcwc:1} : {})} : {}),
    tb:debit/100,tbb:debit/100,tw:win/100,np:(win-debit)/100,aw:accumulated/100,
    gwt:winTier(model,win,stake),ge:[...(left ? [2] : []),rwm.length ? 3 : 1,11]};
}
export function calculateCaptured(model:Rules,previous:PgStep|null,capture:PgStep,bet:Bet) {
  return settle(model,previous,capture.orl,bet);
}
export function generateRound(model:Rules,seed:string,bet:Bet) {
  const rng=rngFor(seed);
  return runRound(previous=>{
    const reels=previous ? model.free_reels : model.paid_reels;
    return settle(model,previous,reels.flatMap(column=>rng.pick(column)),bet);
  });
}
