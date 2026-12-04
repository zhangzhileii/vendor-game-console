import { counts, requireRule, rngFor, runRound, toMinor, winTier,
  type BasicRules, type Bet, type PgStep, type Random } from "./symbol_common.js";
export { toMinor };
export type { Bet, PgStep };

export interface Rules extends BasicRules {
  lines: number[][];
  reel_sets: number[][][][];
  preview: number[];
  max_win: number;
}
export function boardSize(_config: Rules) { return 15; }
function validBoard(board: number[]) {
  return Array.isArray(board) && board.length === 15 && board.every((id, pos) => Number.isInteger(id) &&
    id >= 0 && id <= 18 && (id !== 2 || (pos >= 3 && pos < 12)));
}
export function validateRules(c: Rules) {
  requireRule(c.family === "double-fortune-twin-lines" && c.implementation === "double_fortune" &&
    c.base_bet === 30 && c.max_win === 100000 && validBoard(c.preview), "双囍临门的版本、注线数或免费入场盘不符");
  requireRule(c.coins.length && c.coins.every(coin => toMinor(coin) > 0) &&
    c.levels.length && c.levels.every(level => Number.isSafeInteger(level) && level > 0) &&
    c.win_thresholds.length === 4 && c.win_thresholds.every((v,i,a) => v > 0 && (!i || v >= a[i-1])),
    "原版投注档或大奖门槛不符合要求");
  requireRule(c.lines.length === 30 && new Set(c.lines.map(l => l.join())).size === 30 &&
    c.lines.every(l => l.length === 5 && l.every((p, col) => Number.isInteger(p) && Math.floor(p/3) === col)),
    "同版固定线的形状不完整");
  requireRule([0,3,5,7,9,11,13,15,17].every(id => Object.keys(c.paytable[id] ?? {}).length === 8 &&
    Array.from({length:8},(_,i)=>c.paytable[id][i+3]).every(n=>Number.isSafeInteger(n) && n>0)),
    "缺少普通、双符号及 Wild 的原版赔率");
  requireRule(c.reel_sets.length === 3 && c.reel_sets.every(set => set.length === 5 &&
    set.every((reel,col) => reel.length > 0 && reel.every(cells => cells.length === 3 && cells.every(id =>
      Number.isInteger(id) && id >= 0 && id <= 18 && (id !== 2 || (col > 0 && col < 4)))))),
    "普通盘或免费双盘的本地卷轴不完整");
}

function boardWins(c: Rules, board: number[], unit: number) {
  requireRule(validBoard(board), "原版盘面形状或 Scatter 位置无效");
  const wp:Record<string,number[]> = {}, nk:Record<string,number> = {};
  const ratios:Record<string,number> = {}, lw:Record<string,number> = {};
  let win = 0;
  for (const [index,line] of c.lines.entries()) {
    let best = 0, bestCount = 0, bestLength = 0;
    for (const [name,chart] of Object.entries(c.paytable)) {
      const symbol = Number(name);
      let count = 0, length = 0;
      for (const cell of line) {
        const id = board[cell];
        if (id !== 0 && id !== 1 && id !== symbol && id !== symbol+1) break;
        length++;
        count += id === 0 || id % 2 === 1 && id !== 1 ? 1 : 2;
      }
      const award = chart[count] ?? 0;
      if (award > best || award && award === best && length > bestLength) {
        best = award; bestCount = count; bestLength = length;
      }
    }
    if (best) {
      const key = String(index+1);
      wp[key] = line.slice(0,bestLength); nk[key] = bestCount; ratios[key] = best;
      lw[key] = best*unit/100; win += best*unit;
    }
  }
  return { win, wp, nk, ratios, lw };
}
function draw(c:Rules, index:number, rng:Random) { return c.reel_sets[index].flatMap(reel=>rng.pick(reel)); }
function step(c:Rules, prev:PgStep|null, bet:Bet, source?:PgStep, rng?:Random):PgStep {
  const free = prev?.nst === 2, st = free ? 2 : 1;
  const coin = bet.coin_minor, unit = coin*bet.level, stake = 30*unit, paid = free ? 0 : stake;
  const board:number[] = source ? source.rl.slice() : draw(c, free ? 1 : 0, rng!);
  const main = boardWins(c,board,unit);
  const lower:number[]|undefined = free ? (source ? source.fs.rl.slice() : draw(c,2,rng!)) : undefined;
  const secondary = lower ? boardWins(c,lower,coin) : undefined;
  const double = Boolean(main.win && secondary?.win);
  const win = (main.win + (secondary?.win ?? 0)*bet.level)*(double ? 8 : 1);
  const total = (prev ? toMinor(prev.aw) : 0)+win;
  requireRule(total < stake*c.max_win, "达到十万倍封顶，需用原始末步核对封顶拆账");
  const scatters = board.filter(id=>id===2).length + (lower?.filter(id=>id===2).length ?? 0);
  const gain = free ? scatters : scatters === 3 ? 8 : 0;
  const left = free ? prev!.fs.s-1+gain : gain;
  const nst = left ? 2 : 1;
  const rwsp:Record<string,Record<string,number>> = {};
  if (main.win) rwsp[free?"1":"0"] = main.ratios;
  if (secondary?.win) rwsp["0"] = secondary.ratios;
  const slw = [main.win/100];
  if (double) slw.push(main.win/bet.level*8/100);
  const out:PgStep = {...c.flags, st, nst, cs:coin/100, ml:bet.level, rl:board,
    tb:paid/100,tbb:paid/100,tw:win/100,np:(win-paid)/100,aw:total/100,
    gwt:winTier(c,win,stake), ge:[nst,11], rwsp, slw};
  if (main.win) Object.assign(out,{wp:main.wp,nk:main.nk,lw:main.lw});
  if (win) {
    out.ctw = win/100; out.cwc = (prev?.cwc ?? 0)+1;
    if (!free) out.pcwc = 1;
  }
  if (free && secondary) {
    out.fstc = counts(prev,2);
    const bonus = toMinor(prev!.fs.aw ?? 0)+win;
    const fs:Record<string,unknown> = {rl:lower,slw:double?[secondary.win/100,secondary.win*8/100]:[secondary.win/100],
      ts:prev!.fs.ts+gain};
    if (left) fs.s = left;
    if (gain) fs.as = gain;
    if (bonus) fs.aw = bonus/100;
    if (secondary.win) Object.assign(fs,{wp:secondary.wp,lw:secondary.lw});
    if (double) fs.fsm = 8;
    out.fs = fs;
  } else if (gain) out.fs = {rl:c.preview.slice(),s:gain,ts:gain};
  return out;
}
export function calculateCaptured(c:Rules, prev:PgStep|null, source:PgStep, bet:Bet) {
  return step(c,prev,bet,source);
}
export function generateRound(c:Rules, seed:string, bet:Bet) {
  const rng = rngFor(seed);
  return runRound(prev => step(c,prev,bet,undefined,rng));
}
