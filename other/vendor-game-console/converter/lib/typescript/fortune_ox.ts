import { requireRule, rngFor, runRound, toMinor, type BasicRules, type Bet, type PgStep } from "./symbol_common.js";
export { toMinor };
export type { Bet, PgStep };
type Counters = {wc:number; cwc:number};
type SpecifiedBoard = {
  name:string; board:number[]; bet:Bet;
  expected:{winning_lines:number[]; line_factor:number; payout_minor:number; full:boolean;
    stake_minor:number; state:number; next_state:number};
};
export interface Rules extends BasicRules {
  lines:number[][]; reels:number[][][]; feature_sides:number[]; feature_middle:number[][];
  paid_draws:number; feature_draws:number; tease_draws:number; initial_counters:Counters;
  wild_id?:number; specified_boards?:SpecifiedBoard[];
  full_screen_sampling?:{hits:number; steps:number};
}
export function boardSize(_rules:Rules) { return 12; }
function sameSides(b:number[]) {
  return [1,2,8,9,10].every(i => b[i] === b[0]);
}
export function carryContext(c:Rules, previous:PgStep|null):Counters {
  return previous ? {wc:previous.wc ?? 0, cwc:previous.cwc ?? 0} : c.initial_counters;
}
export function validateRules(c:Rules) {
  const symbol = (x:number) => Number.isInteger(x) && Object.hasOwn(c.paytable,x);
  requireRule(c.family === "fortune-ox-ten-lines" && c.implementation === "fortune_ox" && c.base_bet === 10,
    "十倍金牛的游戏规则不匹配");
  requireRule(c.lines.length === 10 && new Set(c.lines.map(v=>v.join())).size === 10
    && c.lines.every(v=>v.length === 3 && v.every((n,i)=>Number.isInteger(n) && n >= 4*i && n < 4*i + (i === 1 ? 4 : 3))),
    "未核齐十条交错支付线");
  requireRule(c.reels.length === 3 && c.reels.every((reel,i)=>reel.length && reel.every(col=>
    col.length === (i === 1 ? 4 : 3) && col.every(symbol))) && c.feature_sides.length && c.feature_sides.every(symbol)
    && c.feature_middle.length && c.feature_middle.every(col=>col.length === 4 && col.every(symbol)), "建模卷轴缺少原版符号");
  requireRule(c.paid_draws > c.feature_draws && c.feature_draws > 0 && c.tease_draws >= 0 && c.tease_draws <= c.paid_draws
    && c.win_thresholds.length === 4 && c.win_thresholds.every((v,i,a)=>v > 0 && (!i || v > a[i-1]))
    && Object.values(c.initial_counters).every(v=>Number.isSafeInteger(v) && v >= 0), "金牛触发或开局状态无效");
  // 历史交付使用 0 作为已核实的 Wild。新转换须附本款枚举及独立推导的指定盘面。
  if (c.wild_id !== undefined) {
    requireRule(symbol(c.wild_id) && Boolean(c.specified_boards?.length), "缺少本款 Wild 或指定盘面验算");
    const draws = c.full_screen_sampling;
    requireRule(draws && Number.isSafeInteger(draws.hits) && Number.isSafeInteger(draws.steps)
      && draws.steps > 0 && draws.hits >= 0 && draws.hits <= draws.steps, "缺少本款实际重转频数");
    for (const sample of c.specified_boards!) {
      const previous = {nst:4, rc:1, wc:0, cwc:0} as PgStep;
      const step = calculate(c,c.initial_counters,previous,sample.board,sample.bet,false);
      const expected = sample.expected;
      const lines = Object.keys(step.wp ?? {}).map(Number).sort((a,b)=>a-b);
      const unit = sample.bet.coin_minor * sample.bet.level;
      requireRule(lines.join() === expected.winning_lines.join() && lines.every(line =>
        step.rwsp[line] === expected.line_factor && toMinor(step.lw[line]) === expected.line_factor * unit)
        && toMinor(step.tw) === expected.payout_minor && toMinor(step.tb) === expected.stake_minor
        && (step.im === true) === expected.full && (step.itw === true) !== expected.full
        && step.st === expected.state && step.nst === expected.next_state,
        "指定盘面的计奖或状态与本款规则不符：" + sample.name);
    }
  }
}

function calculate(c:Rules, prior:Counters, previous:PgStep|null, board:number[], bet:Bet, tease:boolean):PgStep {
  requireRule(board.length === 12 && board.every((icon,p)=>[3,11].includes(p) ? icon === 99 : Object.hasOwn(c.paytable,icon)),
    "原版交错盘面或符号不符");
  const feature=sameSides(board), unit=bet.coin_minor*bet.level, stake=previous ? 0 : unit*c.base_bet;
  requireRule(!previous || (previous.nst === 4 && feature), "特色未结束时外侧卷轴应同步");
  const wp:Record<string,number[]>={}, lw:Record<string,number>={}, rwsp:Record<string,number>={};
  let award=0;
  const wild = c.wild_id ?? 0;
  for(const [index,cells] of c.lines.entries()) {
    const regular=cells.map(p=>board[p]).filter(n=>n !== wild);
    if(regular.some(n=>n !== regular[0])) continue;
    const factor=c.paytable[regular[0] ?? wild][3], key=String(index+1);
    wp[key]=cells; rwsp[key]=factor; lw[key]=factor*unit/100; award+=factor*unit;
  }
  const full=new Set(board.filter(n=>n !== wild && n !== 99)).size <= 1;
  if(full) award*=10;
  requireRule(Number.isSafeInteger(award) && award >= 0, "派彩超出整分范围");
  const won=award > 0, next=feature && !won ? 4 : 1;
  const rc=feature ? (previous?.rc ?? 0)+1 : 0;
  const wc=feature && won ? 0 : (previous?.wc ?? (previous ? 0 : prior.wc)) + board.filter(n=>n === wild).length;
  const cwc=won ? (previous?.cwc ?? (previous ? 0 : prior.cwc))+1 : 0;
  return {...c.flags, st:previous ? 4 : 1, nst:next, rl:board, cs:bet.coin_minor/100, ml:bet.level,
    tb:stake/100, tbb:stake/100, tw:award/100, aw:award/100, np:(award-stake)/100,
    gwt:c.win_thresholds.filter(t=>award >= toMinor(t)).length || -1, ge:[feature ? (won ? 3 : 2) : 1,11],
    ...(won ? {ctw:award/100, wp, lw, rwsp, cwc, pcwc:cwc} : {}), ...(wc ? {wc} : {}),
    ...(previous ? {fstc:{"4":rc-1}} : {}), ...(feature ? {fs:true, rc} : {}),
    ...(next === 4 ? {rf:true} : {}), ...(full ? {im:true} : {itw:true}), ...(tease ? {rtf:true} : {})};
}

export function calculateCaptured(c:Rules, previous:PgStep|null, capture:PgStep, bet:Bet, prior=carryContext(c,null)) {
  // 开局提示由服务端随机给出。计奖、触发、后续状态均从原始盘面独立计算。
  requireRule(!capture.rtf || !previous, "重转中出现未识别的开局提示");
  return calculate(c,prior,previous,capture.rl,bet,capture.rtf === true);
}
export function generateRound(c:Rules, seed:string, bet:Bet, prior=carryContext(c,null)) {
  const rng=rngFor(seed), feature=rng.index(c.paid_draws) < c.feature_draws;
  return runRound(previous=>{
    const tease=!previous && rng.index(c.paid_draws) < c.tease_draws;
    const draws = c.full_screen_sampling;
    if (previous && draws && rng.index(draws.steps + 2) < draws.hits + 1) {
      const icon = rng.pick(Object.keys(c.paytable).map(Number));
      const board = Array<number>(12).fill(icon);
      board[3] = board[11] = 99;
      const replacement = rng.index(5);
      if (replacement < 4) board[4 + replacement] = c.wild_id!;
      return calculate(c,prior,previous,board,bet,false);
    }
    for(let i=0;i<256;i++) {
      const sides=feature ? Array<number>(3).fill(rng.pick(c.feature_sides)) : rng.pick(c.reels[0]);
      const middle=feature ? rng.pick(c.feature_middle) : rng.pick(c.reels[1]);
      const board=[...sides,99,...middle,...(feature ? sides : rng.pick(c.reels[2])),99];
      if(!feature && sameSides(board)) continue;
      const step=calculate(c,prior,previous,board,bet,tease);
      if(previous && draws && step.im) continue;
      if(feature && !previous && step.nst !== 4) continue;
      return step;
    }
    throw Error("原版卷轴样本不足以生成合法的金牛开局");
  });
}
