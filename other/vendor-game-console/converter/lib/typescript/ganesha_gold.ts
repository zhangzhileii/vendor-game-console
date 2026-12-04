import { requireRule, rngFor, runRound, toMinor, wayWins, winTier, type BasicRules, type Bet, type PgStep } from "./symbol_common.js";
export { toMinor };
export type { Bet, PgStep };

export interface Rules extends BasicRules {
  paid_reels: number[][][];
  free_reels: number[][][];
}

export function boardSize(_rules: Rules) { return 15; }

export function validateRules(c: Rules) {
  requireRule(c.family === "ganesha-243-wild-meter" && c.implementation === "ganesha_gold" && c.base_bet === 30,
    "象财神的规则或基础投注不符");
  requireRule(c.coins.length && c.coins.every(v => toMinor(v) > 0) && c.levels.length &&
    c.levels.every(v => Number.isSafeInteger(v) && v > 0) && c.win_thresholds.length === 4 &&
    c.win_thresholds.every((v,i,a) => v > 0 && (!i || v > a[i-1])), "象财神投注和大奖设置不符");
  requireRule(Object.keys(c.paytable).length === 8 && Array.from({length:8}, (_,i) => i+2).every(icon =>
    [3,4,5].every(n => Number.isSafeInteger(c.paytable[icon]?.[n]) && c.paytable[icon][n] > 0)),
    "象财神缺少原版三至五连赔付表");
  for (const [phase,reels] of [c.paid_reels,c.free_reels].entries()) {
    requireRule(reels.length === 5 && reels.every((pool,i) => pool.length && pool.every(col =>
      col.length === 3 && col.filter(v => v === 1).length <= 1 && col.every(v => Number.isInteger(v) &&
        v >= 0 && v <= 9 && (v !== 0 || (i > 0 && i < 4)) && (v !== 1 || phase === 0)))), "象财神卷轴样本不符");
  }
}

function calculate(c: Rules, previous: PgStep|null, board: number[], bet: Bet): PgStep {
  const free = previous !== null;
  const unit = bet.coin_minor * bet.level;
  const stake = unit * c.base_bet;
  const debit = free ? 0 : stake;
  requireRule(board.length === 15 && (!previous || previous.nst === 2), "象财神盘面或免费状态断开");
  const reels = Array.from({length:5}, (_,i) => board.slice(i*3,i*3+3).map((icon,j) => ({icon,cells:[i*3+j]})));
  const scatter = board.filter(icon => icon === 1).length;
  const wilds = board.filter(icon => icon === 0).length;
  requireRule(!free || scatter === 0, "免费盘面出现 Scatter");
  const total = free ? previous!.fs.ts : ([0,0,0,12,15,20][scatter] ?? 0);
  const remaining = free ? previous!.fs.s - 1 : total;
  requireRule(remaining >= 0, "免费旋转次数无效");
  const collected = free ? (previous!.fs.wf.twc ?? 0) + wilds : 0;
  const multiplier = Math.min(20,2 + 2*Math.floor(collected/3));
  const {fields,win} = wayWins(reels,[],c,unit);
  const payout = win * (free ? multiplier : 1);
  const accrued = payout + (free ? toMinor(previous!.aw) : 0);
  const bonusPrize = payout + (free ? toMinor(previous!.fs.aw ?? 0) : 0);
  const next = remaining ? 2 : 1;
  const result: PgStep = {...c.flags, st:free ? 2 : 1, nst:next, rl:board, cs:bet.coin_minor/100, ml:bet.level,
    tb:debit/100,tbb:debit/100,tw:payout/100,np:(payout-debit)/100,aw:accrued/100,
    ge:[next,11],gwt:winTier(c,payout,stake)};
  if (scatter) result.sc = scatter;
  if (win) {
    Object.assign(result,{wp:fields.wp,lw:fields.lw,snww:fields.snww,rwsp:fields.rwsp,ltw:win/100,ctw:payout/100,
      cwc:free ? (previous!.cwc ?? 0)+1 : 1});
    if (!free) result.pcwc = 1;
  }
  if (total) {
    const meter = {wm:multiplier,nwm:Math.min(20,multiplier+2),
      ...(collected ? {twc:collected} : {}),...(free && wilds ? {wc:wilds} : {}),
      ...(free && win ? {wa:(payout-win)/(100*bet.level)} : {})};
    result.fs = {ts:total,...(remaining ? {s:remaining} : {}),wf:meter,...(free && bonusPrize ? {aw:bonusPrize/100} : {})};
  }
  if (free) result.fstc = {"2":total-remaining};
  return result;
}

export function calculateCaptured(c:Rules, previous:PgStep|null, capture:PgStep, bet:Bet) {
  return calculate(c,previous,capture.rl,bet);
}

export function generateRound(c:Rules, seed:string, bet:Bet) {
  const rng = rngFor(seed);
  return runRound(previous => calculate(c,previous,(previous ? c.free_reels : c.paid_reels)
    .flatMap(pool => rng.pick(pool)),bet));
}
