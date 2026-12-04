import {nonempty, positions, requireRule, rngFor, runRound, toMinor, validateBasic,
  type BasicRules, type Bet, type PgStep, type Random} from "./symbol_common.js";

export {toMinor};
export type {Bet, PgStep};

export interface Rules extends BasicRules {
  width:number;
  height:number;
  max_win_multiple:number;
  lines:number[][];
  paid_reels:number[][][];
  free_reels:number[][][];
}

const fruits = [3, 4, 5, 6, 7, 8, 9];
const cells = Array.from({length:15}, (_, i)=>i);
const freeAwards:Record<number, number> = {3:8, 4:10, 5:15};
const localBoxDrawsPerHit = 32;
export function boardSize(_model:Rules) { return 15; }

function validSymbol(icon:number, position:number, free:boolean) {
  return Number.isInteger(icon) && icon>=0 && icon<=9 &&
    (icon!==0 || (position>=3 && position<12)) && (!free || (icon!==1 && icon!==2));
}

export function validateRules(model:Rules) {
  validateBasic(model, "jungle-fixed-lines-sticky-fruit", "jungle_delight");
  requireRule(model.width===5 && model.height===3 && model.max_win_multiple===15000,
    "水果丛林的盘面或最高派彩与本款原版规则不符");
  requireRule(model.lines.length===20 && new Set(model.lines.map(line=>line.join(","))).size===20 &&
    model.lines.every(line=>line.length===5 && line.every((p, i)=>Number.isInteger(p) && Math.floor(p/3)===i)),
    "水果丛林缺少完整的原版二十条支付线");
  requireRule(Object.keys(model.paytable).length===fruits.length && fruits.every(icon=>
    [3,4,5].every(n=>Number.isSafeInteger(model.paytable[icon]?.[n]) && model.paytable[icon][n]>0)),
    "水果倍率表不完整");
  for (const [free, reels] of [[false, model.paid_reels], [true, model.free_reels]] as const) {
    requireRule(reels.length===5 && reels.every((pool,col)=>pool.length && pool.every(column=>
      column.length===3 && column.every((icon,row)=>icon!==2 && validSymbol(icon, col*3+row, free)))),
      "水果丛林开发段的卷轴与对应模式不符");
  }
}

function scoreLines(model:Rules, board:number[], unit:number) {
  const wp:Record<string,number[]>={}, lw:Record<string,number>={};
  let win=0;
  for (const [i, line] of model.lines.entries()) {
    // 首轴不会出现 Wild。Scatter 不能替代水果，也不单独计线奖。
    const icon=board[line[0]];
    if (!model.paytable[icon]) continue;
    let length=1;
    while (length<line.length && (board[line[length]]===icon || board[line[length]]===0)) length++;
    const factor=model.paytable[icon][length];
    if (!factor) continue;
    const award=unit*factor;
    requireRule(Number.isSafeInteger(award), "水果丛林单线派彩超出整分范围");
    const key=String(i+1);
    wp[key]=line.slice(0,length);
    lw[key]=award/100;
    win+=award;
  }
  return {wp:nonempty(wp), lw:nonempty(lw), win};
}

function startBoard(model:Rules, free:boolean, capture?:PgStep, rng?:Random) {
  const original:number[]=capture ? (capture.orl??capture.rl).slice() :
    (free ? model.free_reels : model.paid_reels).flatMap(pool=>rng!.pick(pool));
  requireRule(original.length===15 && original.every((icon,i)=>validSymbol(icon,i,free)),
    "水果丛林原始盘面的尺寸、外轴 Wild 或免费局符号不符");
  // 这是本地试玩的抽样参数。原版文案只公布箱子数量范围，未公布触发概率。
  if (!capture && !free && rng!.index(localBoxDrawsPerHit)===0) {
    const boxCount=5+rng!.index(6);
    for (const cell of rng!.shuffled(cells).slice(0,boxCount)) original[cell]=2;
  }
  return original;
}

function calculate(model:Rules, previous:PgStep|null, bet:Bet, capture?:PgStep, rng?:Random):PgStep {
  requireRule(model.coins.includes(bet.coin_minor/100) && model.levels.includes(bet.level),
    "水果丛林下注档位不在本款清单");
  const st=previous?.nst??1, free=st===2;
  requireRule(!previous || free && previous.cs===bet.coin_minor/100 && previous.ml===bet.level &&
    previous.fs?.s>0, "免费局必须承接上一步、沿用入场时的投注档");
  const original=startBoard(model,free,capture,rng), board=original.slice();
  const boxes=positions(original,2);
  let box:{cs:number;cp:number[]}|undefined;
  let freeState:Record<string,unknown>|undefined;
  let includeOriginal=false;
  if (boxes.length) {
    requireRule(!free && boxes.length>=5 && boxes.length<=10, "原版神秘箱应有五至十格，且只出现在普通局");
    const fruit=capture ? capture.rl[boxes[0]] : rng!.pick(fruits);
    requireRule(fruits.includes(fruit),"同一批神秘箱必须揭示同一种普通水果");
    for (const cell of boxes) board[cell]=fruit;
    box={cs:fruit,cp:boxes};
    includeOriginal=true;
  }
  if (free) {
    const former=previous!.fs.ss.ssa as number|undefined;
    const held:number[]=previous!.fs.ssp.sspa??[];
    const fruit=capture ? capture.rl[7] : rng!.pick(fruits);
    requireRule(fruits.includes(fruit), "第三轴中央未揭示有效的黏性水果");
    if (former!==undefined) {
      requireRule(held.includes(7),"免费局旧黏格未包含中央位置");
      for (const cell of held) {
        if (capture) requireRule(original[cell]===former,"上一转的黏格水果和原盘面不符");
        original[cell]=former;
        board[cell]=fruit;
      }
      includeOriginal=true;
    } else {
      board[7]=fruit;
    }
    const next=positions(board,fruit);
    freeState={ss:former===undefined ? {ssa:fruit} : {ssa:fruit,ssb:former},
      ssp:former===undefined ? {sspa:next} : {sspa:next,sspb:held}};
  }
  const sc=positions(board,1).length;
  requireRule(sc<=5,"本款免费局次数未定义超过五个 Scatter 的情况");
  const award=freeAwards[sc]??0;
  requireRule(!box || !award, "同一步触发神秘箱和免费局的事件顺序仍需同款原包");
  const total=free ? previous!.fs.ts : award;
  const left=free ? previous!.fs.s-1 : award;
  const nst=left>0 ? 2 : 1;
  const unit=bet.coin_minor*bet.level, base=unit*model.base_bet, debit=free ? 0 : base;
  const {wp,lw,win}=scoreLines(model,board,unit);
  const accrued=(previous ? toMinor(previous.aw) : 0)+win;
  // 封顶时的逐线分摊、标记及免费局截断编码仍缺同版回包；避免发布未经证实的结算结果。
  requireRule(Number.isSafeInteger(accrued) && accrued<base*model.max_win_multiple,
    "达到原版 15000 倍上限，需核实同版封顶回包的分摊与终局字段");
  const step:PgStep={...model.flags,st,nst,rl:board,ml:bet.level,cs:bet.coin_minor/100,
    tb:debit/100,tbb:debit/100,tw:win/100,aw:accrued/100,np:(win-debit)/100,
    ge:[box ? 3 : nst,11]};
  if (includeOriginal) step.orl=original;
  if (box) step.c=box;
  if (wp) Object.assign(step,{wp,lw});
  if (total) {
    const sum=free ? toMinor(previous!.fs.aw??0)+win : 0;
    step.fs={...(freeState??{ss:{},ssp:{}}),ts:total,...(left ? {s:left} : {}),...(sum ? {aw:sum/100} : {})};
  }
  return step;
}

export function calculateCaptured(model:Rules, previous:PgStep|null, capture:PgStep, bet:Bet) {
  return calculate(model,previous,bet,capture);
}

export function generateRound(model:Rules, seed:string, bet:Bet) {
  const rng=rngFor(seed);
  return runRound(previous=>calculate(model,previous,bet,undefined,rng));
}
