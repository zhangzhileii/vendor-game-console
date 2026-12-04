// 支付线和符号赔付来自本游戏同版客户端，普通局从各轴窗口独立采样。
import { requireRule, rngFor, toMinor, type Bet, type PgStep } from "./symbol_common.js";
export { toMinor };
export type { Bet, PgStep };

export interface Rules {
  family: string; implementation: string; width: number; height: number; base_bet: number;
  coins: number[]; levels: number[]; win_thresholds: number[]; flags: Record<string, unknown>;
  symbols: {wild: number; regular_wild: number; summoning_wild: number; scatter: number};
  paytable: Record<string, Record<string,number>>;
  lines: number[][]; pools: number[][][];
}

export function boardSize(config: Rules) { return config.width * config.height; }

export function validateRules(config: Rules) {
  const {width, height, symbols, lines, pools, coins, levels, win_thresholds} = config;
  requireRule(config.family === "fixed-lines-summoning-wild" && config.implementation === "fixed_summoning_lines"
    && width === 5 && height === 5 && config.base_bet === 25, "固定线与召唤 Wild 规则不一致");
  requireRule(lines.length === config.base_bet && new Set(lines.map(line=>line.join(","))).size === lines.length
    && lines.every(line=>line.length===width && line.every((cell,col)=>Number.isInteger(cell) && Math.floor(cell/height)===col)),
    "原版支付线位置无效");
  requireRule(pools.length===width && pools.every(pool=>pool.length && pool.every(col=>col.length===height
    && col.every(Number.isSafeInteger))), "缺少用于抽取普通局的新盘面列");
  requireRule(new Set(Object.values(symbols)).size===4 && Object.hasOwn(config.paytable,symbols.wild)
    && Object.values(config.paytable).every(row=>[3,4,5].every(n=>Number.isSafeInteger(row[n]) && row[n]>0)),
    "符号及其单位赔付不完整");
  requireRule(coins.length>0 && coins.every(x=>toMinor(x)>0) && levels.length>0 && levels.every(x=>Number.isInteger(x)&&x>0)
    && win_thresholds.length===4 && win_thresholds.every((x,i,a)=>x>0 && (!i || x>=a[i-1])), "押注档位或大奖阈值无效");
}

function calculate(config: Rules, board: number[], bet: Bet): PgStep {
  const {wild, regular_wild: regular, scatter, summoning_wild: summon} = config.symbols;
  requireRule(board.length===boardSize(config) && config.coins.includes(bet.coin_minor/100)
    && config.levels.includes(bet.level), "盘面或下注与原版配置不一致");
  requireRule(!board.includes(summon) && !board.includes(scatter), "此分支缺少完整召唤或 Scatter 状态回包");
  requireRule(board.every(icon=>Number.isInteger(icon) && (icon===regular||Object.hasOwn(config.paytable,icon))), "未知的普通符号");
  const rl = board.map(s=>s===regular ? wild : s);
  const wildPositions = board.flatMap((symbol,i)=>symbol===regular ? [i] : []);
  const wp: Record<string,number[]> = {}, lw: Record<string,number> = {}, rwsp: Record<string,number> = {};
  const unit = bet.coin_minor * bet.level, stake = unit * config.base_bet;
  let total = 0;
  for (const [index,line] of config.lines.entries()) {
    let factor = 0, length = 0;
    for (const [id,pays] of Object.entries(config.paytable)) {
      let n = 0;
      while (n<line.length && (rl[line[n]]===wild || rl[line[n]]===Number(id))) n++;
      const value = pays[n] || 0;
      if (value>factor || (value===factor && n>length)) { factor=value; length=n; }
    }
    if (factor) {
      const lineId = String(index+1), paid=unit*factor;
      wp[lineId]=line.slice(0,length);
      rwsp[lineId]=factor;
      lw[lineId]=paid/100;
      total+=paid;
    }
  }
  requireRule(Number.isSafeInteger(stake) && Number.isSafeInteger(total), "本局金额无法精确计算");
  const win=total/100;
  return {...config.flags,st:1,nst:1,cs:bet.coin_minor/100,ml:bet.level,tb:stake/100,tbb:stake/100,tw:win,
    np:(total-stake)/100,ctw:win,aw:win,twbm:win,crtw:0,rl,orl:board,gm:1,sc:0,cwc:total?1:0,pcwc:total?1:0,
    gwt:config.win_thresholds.filter(t=>total>=t*stake).length||-1,
    ewf:{[wild]:wildPositions,[summon]:[],[regular]:wildPositions},lw:total?lw:null,wp:total?wp:null,rwsp:total?rwsp:null,fs:null};
}

export function calculateCaptured(config: Rules, previous: PgStep|null, captured: PgStep, bet: Bet) {
  requireRule(!previous && captured.st===1 && captured.nst===1, "出现尚未验证的续局状态");
  return calculate(config,captured.orl,bet);
}

export function generateRound(config: Rules, seed: string, bet: Bet) {
  const rng=rngFor(seed);
  const board=config.pools.flatMap(pool=>rng.pick(pool));
  return [calculate(config,board,bet)];
}
