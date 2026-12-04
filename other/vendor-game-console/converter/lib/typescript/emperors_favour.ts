import {nonempty, positions, requireRule, rngFor, runRound, toMinor, winTier,
  type BasicRules, type Bet, type PgStep, type Random} from "./symbol_common.js";

export {toMinor};
export type {Bet, PgStep};

type Block = {cells:number[]; icon:number};
type Board = {symbols:number[]; blocks:number[][]};
export interface Rules extends BasicRules {
  width:number;
  height:number;
  lines:number[][];
  symbol_groups:string[];
  paid_reels:number[][][];
  paid_blocks:Block[][];
  free_left:number[][];
  free_right:number[][];
  free_center:number[];
}

const singles=[0,3,4,7,10,13,14,15,16,17,18];
const doubles=[1,5,8,11];
const centers=[2,6,9,12,13,14,15,16,17,18];
const centerCells=[3,4,5,6,7,8,9,10,11];
const symbolGroups=["WILD","WILD","WILD","SCATTER","RED_QUEEN","RED_QUEEN","RED_QUEEN",
  "GREEN_LADY","GREEN_LADY","GREEN_LADY","PINK_LADY","PINK_LADY","PINK_LADY","FAN_PAI_ZI",
  "BOX","ACE","KING","QUEEN","JACK"];
const freeAwards:Record<number,number>={3:10,4:15,5:20};
export function boardSize(_model:Rules) { return 15; }

function blockCells(groups:number[][]) {
  const occupied=new Set<number>();
  for (const cells of groups) {
    requireRule(Array.isArray(cells) && [2,4].includes(cells.length) &&
      cells.every(p=>Number.isInteger(p) && p>=0 && p<15), "普通局的大图标格位无效");
    const sorted=cells.slice().sort((a,b)=>a-b);
    const first=sorted[0], row=first%3;
    const expected=cells.length===2 ? [first,first+3] : [first,first+1,first+3,first+4];
    requireRule((cells.length===2 ? row!==1 : row!==2) && sorted.every((p,i)=>p===expected[i] && !occupied.has(p)),
      "普通局的2×2图标几何错误或发生重叠");
    for (const p of cells) occupied.add(p);
  }
  return occupied;
}

function validColumn(column:number[], free:boolean) {
  return Array.isArray(column) && column.length===3 && column.every(s=>singles.includes(s)) &&
    column.filter(s=>s===3).length<=(free ? 0 : 1);
}

export function validateRules(model:Rules) {
  requireRule(model.family==="emperor-fixed-lines-large-symbols" && model.implementation==="emperors_favour" &&
    model.width===5 && model.height===3 && model.base_bet===30, "皇上吉祥规则身份、盘面或基础注数不符");
  requireRule(model.coins.length && model.coins.every(c=>toMinor(c)>0) && model.levels.length &&
    model.levels.every(n=>Number.isSafeInteger(n) && n>0) && model.win_thresholds.length===4 &&
    model.win_thresholds.every((n,i,a)=>n>0 && (!i || a[i-1]<=n)), "皇上吉祥缺少原版投注档位或大奖阈值");
  requireRule(model.lines.length===30 && new Set(model.lines.map(l=>l.join(","))).size===30 &&
    model.lines.every(l=>l.length===5 && l.every((p,i)=>Number.isInteger(p) && Math.floor(p/3)===i)),
    "皇上吉祥三十条原版线图不完整");
  requireRule(model.symbol_groups.length===19 && symbolGroups.every((g,i)=>model.symbol_groups[i]===g) &&
    Object.keys(model.paytable).length===10 && symbolGroups.filter(g=>g!=="SCATTER").every(g=>
      [3,4,5].every(n=>Number.isSafeInteger(model.paytable[g]?.[n]) && model.paytable[g][n]>0)),
    "皇上吉祥符号或原版赔率不完整");
  requireRule(model.paid_reels.length===5 && model.paid_reels.every(pool=>pool.length &&
    pool.every(col=>validColumn(col,false))) && model.paid_blocks.length, "缺少本款普通局逐轴样本或图标布局");
  for (const layout of model.paid_blocks) {
    requireRule(layout.every(b=>doubles.includes(b.icon)), "普通局大图标编号有误");
    blockCells(layout.map(b=>b.cells));
  }
  requireRule([model.free_left,model.free_right].every(pool=>pool.length && pool.every(c=>validColumn(c,true))) &&
    model.free_center.length && model.free_center.every(s=>centers.includes(s)), "缺少本款免费局的外轴或3×3图标样本");
}

function validateBoard(board:Board, free:boolean) {
  const {symbols,blocks}=board;
  requireRule(symbols.length===15 && symbols.every(s=>Number.isInteger(s) && s>=0 && s<19), "原盘面有未知符号");
  if (free) {
    requireRule(centers.includes(symbols[7]) && centerCells.every(p=>symbols[p]===symbols[7]) &&
      validColumn(symbols.slice(0,3),true) && validColumn(symbols.slice(12),true), "免费局3×3图标或外轴符号不符");
    return;
  }
  const occupied=blockCells(blocks);
  requireRule(blocks.every(group=>group.every(p=>symbols[p]===symbols[group[0]])) &&
    symbols.every((s,i)=>occupied.has(i) ? doubles.includes(s) : singles.includes(s)),
    "普通局2×2图标与盘面格位不符");
  const scatters=positions(symbols,3);
  requireRule(new Set(scatters.map(p=>Math.floor(p/3))).size===scatters.length,
    "同一轴出现多个 Scatter，仍需同版原包复核");
}

function draw(model:Rules, free:boolean, rng:Random):Board {
  if (free) {
    const center=rng.pick(model.free_center);
    return {symbols:[...rng.pick(model.free_left),...centerCells.map(()=>center),...rng.pick(model.free_right)],blocks:[]};
  }
  // 按轴与图标布局分别抽样，仅使用开发段的本款素材。
  const symbols=model.paid_reels.flatMap(pool=>rng.pick(pool));
  const layout=rng.pick(model.paid_blocks);
  for (const {cells,icon} of layout) for (const p of cells) symbols[p]=icon;
  return {symbols,blocks:layout.map(b=>b.cells)};
}

function score(model:Rules, board:number[], unit:number) {
  const wp:Record<string,number[]>={}, rwsp:Record<string,number>={}, lw:Record<string,number>={};
  let total=0;
  for (const [index,line] of model.lines.entries()) {
    const symbols=line.map(p=>model.symbol_groups[board[p]]);
    let best=0, count=0;
    for (const [group,values] of Object.entries(model.paytable)) {
      let length=0;
      while (length<5 && (symbols[length]===group || symbols[length]==="WILD")) length++;
      const factor=values[length];
      if (factor>best || (factor===best && length>count)) {
        best=factor;
        count=length;
      }
    }
    if (best) {
      const key=String(index+1);
      wp[key]=line.slice(0,count);
      rwsp[key]=best;
      lw[key]=unit*best/100;
      total+=unit*best;
    }
  }
  requireRule(Number.isSafeInteger(total), "皇上吉祥派彩超过整分范围");
  return {win:total,wp:nonempty(wp),rwsp:nonempty(rwsp),lw:nonempty(lw)};
}

function settle(model:Rules, previous:PgStep|null, bet:Bet, board:Board):PgStep {
  const free=previous!==null, cs=bet.coin_minor/100, unit=bet.coin_minor*bet.level, stake=30*unit;
  requireRule(model.coins.includes(cs) && model.levels.includes(bet.level) && Number.isSafeInteger(stake),
    "皇上吉祥投注档位不符");
  requireRule(!previous || previous.nst===3 && previous.cs===cs && previous.ml===bet.level &&
    previous.bns?.s<previous.bns?.ts, "免费步必须承接同一付费局的剩余次数及原投注");
  validateBoard(board,free);
  const {symbols,blocks}=board;
  const sp=positions(symbols,3), sc=sp.length, ts=free ? previous.bns.ts : (freeAwards[sc]??0);
  const s=free ? previous.bns.s+1 : 0, nst=s<ts ? 3 : 1;
  const {win,wp,rwsp,lw}=score(model,symbols,unit);
  const bonusWin=free ? toMinor(previous.bns.aw)+win : 0;
  const award=(previous ? toMinor(previous.aw) : 0)+win, debit=free ? 0 : stake;
  requireRule(Number.isSafeInteger(award), "皇上吉祥累计派彩超过整分范围");
  return {...model.flags,st:free ? 3 : 1,nst,cs,ml:bet.level,orl:symbols,rl:symbols,wp,rwsp,lw,
    sr:free ? {"3":[centerCells]} : {"2":blocks}, sp:free ? null : sp, sc, fs:null,
    fstc:free ? {"3":s} : null, bns:ts ? {s,ts,sc:free ? previous.bns.sc : sc,aw:bonusWin/100} : null,
    tb:debit/100,tbb:debit/100,tw:win/100,ctw:win/100,ssaw:win/100,aw:award/100,np:(win-debit)/100,
    cwc:win ? (previous?.cwc??0)+1 : 0,pcwc:win ? 1 : 0,gwt:winTier(model,win,stake),ge:[nst===3 ? 2 : 1,11]};
}

export function calculateCaptured(model:Rules, previous:PgStep|null, captured:PgStep, bet:Bet) {
  requireRule(Array.isArray(captured.orl) && Array.isArray(captured.rl), "皇上吉祥缺少原始或结算盘面");
  const blocks=previous ? [] : captured.sr?.["2"];
  requireRule(Array.isArray(blocks), "普通局缺少原版2×2图标布局");
  return settle(model,previous,bet,{symbols:captured.orl,blocks});
}

// 仅在验算一组声明已经结束的原局时调用。录制中的免费局可以只到中间一步。
export function validateCapturedRounds(steps:PgStep[], split:number) {
  const hasParentLinks=steps.some(step=>step._same_parent!==undefined);
  let expectedStage=1;
  for (const [i,step] of steps.entries()) {
    requireRule(step.st===expectedStage, `皇上吉祥第 ${i+1} 步未承接上一原局的状态`);
    // 旧版脱敏文件没有父局关联，可复核状态。新提取的原包同时核对父局。
    if (hasParentLinks) {
      requireRule(step._same_parent===(step.st===3), `皇上吉祥第 ${i+1} 步的父局关联不符`);
    }
    requireRule(i!==split || step.st===1, "皇上吉祥独立留出段须从新付费局开始");
    expectedStage=step.nst;
  }
  requireRule(expectedStage===1, "皇上吉祥原局的免费步尚未结清");
}

export function generateRound(model:Rules, seed:string, bet:Bet) {
  const rng=rngFor(seed);
  return runRound(previous=>settle(model,previous,bet,draw(model,previous!==null,rng)));
}
