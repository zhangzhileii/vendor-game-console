import { createHash } from "node:crypto";

export interface Bet { coin_minor: number; level: number }
type Mode = "normal" | "free";
type Pools = Record<Mode, number[][][]>;
type Counts = Record<string, number>;
type Positions = Record<string, number[]>;
interface FreeState { s: number; ts: number; as: number; aw: number }

export interface Rules {
  family: string;
  implementation: string;
  heights: number[];
  states: number[];
  constant_fields: Record<string, unknown>;
  paytable: Record<string, Counts>;
  multipliers: number[];
  wild: number;
  scatter: number;
  base_bet: number;
  trigger: number;
  free_spins: number;
  free_initial: number;
  free_increment: number;
  coins: number[];
  levels: number[];
  thresholds: number[];
  opening: Pools;
  refill: Pools;
}

export interface PgStep {
  st: number; nst: number; aw: number; ssaw: number; tw: number; tb: number;
  rl: number[]; rns: number[][] | null; wpl: number[] | null; fstc: Counts | null;
  lm: number; rm: number; cwc: number; fs: FreeState | null;
  [key: string]: unknown;
}

function requireRule(value: unknown, message: string): asserts value {
  if (!value) throw new Error(message);
}

function safeInteger(value: number, label: string): number {
  requireRule(Number.isSafeInteger(value) && value >= 0, label + "超过整分计算范围");
  return value;
}

export function toMinor(amount: number): number {
  const scaled = amount * 100;
  const rounded = Math.round(scaled);
  requireRule(Number.isFinite(scaled) && Math.abs(scaled - rounded) < 1e-6, "金额无法转换为整分");
  return safeInteger(rounded, "金额");
}

function same(a: number[], b: number[]) {
  return a.length === b.length && a.every((n, i) => n === b[i]);
}

export function validateRules(model: Rules) {
  const positive = (n: number) => Number.isSafeInteger(n) && n > 0;
  requireRule(model.family === "bidirectional-variable-ways" && model.implementation === "reel_ways", "双向路数规则不匹配");
  requireRule(Array.isArray(model.heights) && model.heights.length >= 3 && model.heights.length <= 16 &&
    model.heights.every(n => positive(n) && n <= 16), "原版逐轴高度无效");
  requireRule(model.states.length === 4 && model.states[0] === 1 && new Set(model.states).size === 4 &&
    model.states.every(positive), "免费与连续掉落状态无效");
  requireRule(model.multipliers.length === 2 && new Set([model.wild, model.scatter, ...model.multipliers]).size === 4,
    "特殊符号映射冲突");
  requireRule([model.trigger,model.free_spins,model.free_initial,model.free_increment,model.base_bet].every(positive),
    "下注或免费旋转参数无效");
  requireRule(model.levels.length > 0 && model.levels.every(positive) && model.coins.length > 0 &&
    model.coins.every(coin => positive(toMinor(coin))), "币值或投注等级无效");
  requireRule(model.thresholds.length === 4 && model.thresholds.every((n,i) =>
    Number.isFinite(n) && n > 0 && (!i || n >= model.thresholds[i-1])), "中奖分级阈值无效");
  const symbols = new Set<number>([model.wild,model.scatter,...model.multipliers]);
  const payouts = Object.entries(model.paytable);
  requireRule(payouts.length > 0, "缺少符号赔付表");
  for (const [symbol, row] of payouts) {
    requireRule(/^\d+$/.test(symbol) && Number(symbol) !== model.scatter && Number(symbol) !== model.wild &&
      Object.keys(row).length > 0 && Object.entries(row).every(([size, pay]) =>
        positive(Number(size)) && Number(size) <= model.heights.length && positive(pay)), "符号赔付表无效");
    symbols.add(Number(symbol));
  }
  for (const mode of ["normal","free"] as const) {
    for (const type of ["opening","refill"] as const) {
      const columns = model[type][mode];
      requireRule(columns.length === model.heights.length && columns.every((pool,i) =>
        pool.length > 0 && pool.every(strip => Array.isArray(strip) && strip.length > 0 &&
          (type === "opening" ? strip.length === model.heights[i] : strip.length <= model.heights[i]) &&
          strip.every(symbol => symbols.has(symbol)))), "轴窗或掉落样本无效");
    }
  }
}

export function boardSize(model: Rules) { return model.heights.reduce((a,b)=>a+b,0); }

export function calculateCaptured(model:Rules, previous:PgStep|null, capture:PgStep, bet:Bet) {
  return calculateBoard(model, previous, capture.rl, capture.rns, bet);
}

function columns(heights: number[]) {
  let offset = 0;
  return heights.map(height => Array.from({ length:height }, () => offset++));
}

function payouts(model: Rules, reels: number[][], board: number[], unit: number) {
  const positions: Positions = {}, minorWins: Counts = {}, factors: Counts = {}, counts: Counts = {};
  const left: number[] = [], right: number[] = [];
  let base = 0;
  for (const [key, table] of Object.entries(model.paytable)) {
    const symbol = Number(key);
    for (const side of [left, right]) {
      const run: number[][] = [];
      for (let n = 0; n < reels.length; n++) {
        const reel = reels[side === left ? n : reels.length - 1 - n];
        const hits = reel.filter(i => board[i] === symbol || board[i] === model.wild);
        if (!hits.length) break;
        run.push(hits);
      }
      const factor = table[run.length];
      if (factor === undefined) continue;
      const cells = run.flat().sort((a,b) => a-b);
      const ways = run.reduce((size, hits) => size * hits.length, 1);
      const amount = safeInteger(unit * ways * factor, "符号奖");
      requireRule(!positions[key] || (same(positions[key],cells) && minorWins[key] === amount),
        "同符号双向分开计奖时的回包表示尚未验证");
      positions[key] = cells;
      minorWins[key] = amount;
      factors[key] = factor;
      counts[key] = ways;
      side.push(symbol);
      base = safeInteger(base + amount, "基础奖");
    }
  }
  const won = Boolean(left.length || right.length);
  const cleared = [...new Set(Object.values(positions).flat())].sort((a,b) => a-b);
  return { base, wp:won ? positions : null, lw:won ? Object.fromEntries(Object.entries(minorWins).map(([k,v]) => [k,v/100])) : null,
    snww:won ? counts : null, rwsp:won ? factors : null, lwpk:left.length ? left : null,
    rwpk:right.length ? right : null, wpl:won ? cleared : null };
}

function drop(previous: PgStep, reels: number[][], refill: number[][]) {
  requireRule(refill.length === reels.length, "掉落缺少逐轴补位");
  const removed = new Set(previous.wpl ?? []);
  const board: number[] = [], fresh: number[] = [], survivors: number[][] = [];
  for (const [i, reel] of reels.entries()) {
    const added = refill[i];
    const kept = reel.filter(k => !removed.has(k)).map(k => previous.rl[k]);
    requireRule(Array.isArray(added) && added.length + kept.length === reel.length, "补位数量与消除不符");
    board.push(...added,...kept);
    fresh.push(...reel.slice(0,added.length));
    survivors.push(reel.slice(added.length));
  }
  return { board, fresh, old:survivors.reverse().flat() };
}

export function calculateBoard(model: Rules, previous: PgStep | null, board: number[], refill: number[][] | null, bet: Bet): PgStep {
  const [normal,tumble,free,freeTumble] = model.states;
  const state = previous?.nst ?? normal;
  const inFree = state === free || state === freeTumble;
  const continues = state === tumble || state === freeTumble;
  const reels = columns(model.heights);
  requireRule(board.length === reels.flat().length, "盘面与原版轴窗大小不符");
  let fresh = board.map((_,i) => i), old: number[] = [];
  if (continues) {
    requireRule(previous && refill, "连续回合缺少补位资料");
    const dropped = drop(previous,reels,refill);
    requireRule(same(board,dropped.board), "连续回合补位与实际盘面不一致");
    fresh = dropped.fresh;
    old = dropped.old;
  } else requireRule(refill === null, "新旋转不应携带补位资料");
  const [sun,moon] = model.multipliers;
  const mark = (i: number) => board[i] === sun || board[i] === moon;
  const added = fresh.filter(mark), marks = old.filter(mark).concat(added);
  const enterFree = inFree && previous?.st !== free && previous?.st !== freeTumble;
  const prevL = enterFree ? model.free_initial : previous?.lm ?? 1;
  const prevR = enterFree ? model.free_initial : previous?.rm ?? 1;
  const inc = inFree ? model.free_increment : 1;
  const lm = prevL + inc * added.filter(i => board[i] === sun).length;
  const rm = prevR + inc * added.filter(i => board[i] === moon).length;
  const unit = safeInteger(bet.coin_minor * bet.level, "下注单位");
  const stake = safeInteger(unit * model.base_bet, "下注");
  const paid = state === normal ? stake : 0;
  const {base,...award} = payouts(model,reels,board,unit);
  const win = safeInteger(base * ((award.lwpk ? lm : 0) + (award.rwpk ? rm : 0)), "本步派彩");
  const running = safeInteger(toMinor(previous?.aw ?? 0) + win, "整局派彩");
  const subWin = safeInteger((continues ? toMinor(previous!.ssaw) : 0) + win, "旋转累计奖");
  const sc = board.filter(x => x === model.scatter).length;
  let fs: FreeState | null = null;
  if (inFree) {
    requireRule(previous?.fs, "免费回合缺少上一步的计数");
    fs = { ...previous.fs, s:previous.fs.s - Number(state === free),
      aw:safeInteger(toMinor(previous.fs.aw) + win,"免费累计奖")/100 };
  }
  let next = normal;
  if (win) next = inFree ? freeTumble : tumble;
  else if (sc >= model.trigger) {
    requireRule(!inFree && sc === model.trigger, "需补抓免费重触发或额外 Scatter 的计数与完整结束回包");
    fs = { s:model.free_spins, ts:model.free_spins, as:0, aw:0 };
    next = free;
  } else if (fs && fs.s > 0) next = free;
  const counters = {...previous?.fstc};
  if (state !== normal) counters[state] = (counters[state] ?? 0) + 1;
  const tier = model.thresholds.filter(t => win >= stake * t).length;
  return {...model.constant_fields, ...award, twbm:base/100, st:state, nst:next, rl:board, orl:board,
    cs:bet.coin_minor/100, ml:bet.level, tb:paid/100, tbb:paid/100, tw:win/100, ctw:win/100,
    np:(win-paid)/100, gwt:tier || -1, aw:running/100, ssaw:subWin/100, sc, lm, rm,
    plm:inFree ? 0 : prevL, prm:inFree ? 0 : prevR, rns:refill,
    mp:marks.length ? marks : null, nmp:added.length ? added : null, fs,
    cwc:win ? (continues ? previous!.cwc : 0) + 1 : 0, pcwc:Number(Boolean(win) && state !== tumble),
    fstc:Object.keys(counters).length ? counters : null, ge:[next === free ? 2 : 1,11]};
}

export function generateRound(model: Rules, seed: string, bet: Bet): PgStep[] {
  const [normal,tumble,free,freeTumble] = model.states;
  const reels = columns(model.heights);
  let counter = 0;
  // 与项目现金风暴相同，独立哈希加拒绝采样，整局仅由本地种子与规则决定。
  function pick<T>(pool: T[]): T {
    const limit = Math.floor(0x100000000 / pool.length) * pool.length;
    let value: number;
    do { value = createHash("sha256").update(seed + ":" + counter++).digest().readUInt32BE(0); } while(value >= limit);
    return pool[value % pool.length];
  }
  const steps: PgStep[] = [];
  while (steps.length < 256) {
    const previous = steps.at(-1) ?? null;
    const state: number = previous?.nst ?? normal;
    const mode = state === free || state === freeTumble ? "free" : "normal";
    let board: number[], refill: number[][] | null = null;
    if (previous && (state === tumble || state === freeTumble)) {
      const removed = new Set(previous.wpl);
      refill = reels.map((col,i) => {
        const count = col.filter(k => removed.has(k)).length;
        if (!count) return [];
        const observed = model.refill[mode][i].filter(strip => strip.length === count);
        return pick(observed.length ? observed : model.opening[mode][i]).slice(0,count);
      });
      board = drop(previous,reels,refill).board;
    } else board = model.opening[mode].flatMap(pool => pick(pool));
    const step = calculateBoard(model,previous,board,refill,bet);
    steps.push(step);
    if (step.nst === normal) return steps;
  }
  throw new Error("本局长度超过已验证边界，结算前中止");
}
