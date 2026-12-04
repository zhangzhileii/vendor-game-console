import { requireRule, rngFor, toMinor, winTier, type BasicRules, type Bet, type PgStep } from "./symbol_common.js";
export { toMinor };
export type { Bet, PgStep };

export interface Rules extends BasicRules {
  width:number; height:number; wild:number; lion:number; ball:number;
  lines:number[][]; pools:number[][][]; prizes: Record<string,number[]>;
}

export function boardSize(config: Rules) { return config.width * config.height; }

export function validateRules(c: Rules) {
  requireRule(c.family==="fixed-lines-paired-reel-bonus" && c.implementation==="paired_reel_lines"
    && c.width===5 && c.height===3 && c.base_bet===9, "双轴奖励规则与盘面不符");
  requireRule(c.lines.length===c.base_bet && new Set(c.lines.map(a=>a.join(","))).size===c.base_bet
    && c.lines.every(line=>line.length===c.width && line.every((v,i)=>Number.isInteger(v) && Math.floor(v/c.height)===i)), "原版支付线无效");
  requireRule(new Set([c.wild,c.lion,c.ball]).size===3 && c.prizes.l.join(",")==="5,10"
    && c.prizes.b.join(",")==="2,5" && c.win_thresholds.length===4, "双轴奖励配置无效");
  requireRule(c.pools.length===c.width && c.pools.every(p=>p.length && p.every(col=>col.length===c.height
    && col.every(Number.isInteger))) && c.coins.every(x=>toMinor(x)>0) && c.levels.every(x=>Number.isInteger(x) && x>0),
    "卷轴窗口或下注档位不完整");
}

function score(c:Rules, board:number[], bet:Bet, choice:number, path:number[]|null):PgStep {
  const {height,wild,lion,ball}=c, unit=bet.coin_minor*bet.level, stake=unit*c.base_bet;
  requireRule(board.length===boardSize(c) && c.coins.includes(bet.coin_minor/100) && c.levels.includes(bet.level), "盘面或下注不匹配");
  const pair=board.flatMap((s,i)=>s===lion || s===ball ? [i] : []);
  requireRule(pair.every(i=>[1,3].includes(Math.floor(i/height))) &&
    new Set(pair.map(i=>Math.floor(i/height))).size===pair.length, "特殊符号不在对应轴上");
  const rl=board.slice();
  const bonuses:Record<string,unknown>={bf:null,lf:null,ldf:null};
  if (pair.length===2 && board[pair[0]]!==board[pair[1]]) {
    const lp=board.indexOf(lion), bp=board.indexOf(ball);
    requireRule(path && path[0]===lp && path.at(-1)===bp && path.every(i=>Number.isInteger(i) && i>=height && i<4*height),
      "原盘与舞狮位置不匹配");
    for (const i of path) rl[i]=wild;
    bonuses.ldf={lp,bp,lph:path};
  }
  const lw:Record<string,number>={}, wp:Record<string,number[]>={}, rwsp:Record<string,number>={};
  let total=0;
  for (const [index,line] of c.lines.entries()) {
    const symbol=rl[line[0]];
    let n=0;
    while (n<line.length && (rl[line[n]]===symbol || rl[line[n]]===wild)) n++;
    const factor=c.paytable[symbol]?.[n] ?? 0;
    if (!factor) continue;
    const k=String(index+1);
    wp[k]=line.slice(0,n); rwsp[k]=factor; lw[k]=unit*factor/100;
    total+=unit*factor;
  }
  const lineTotal=total;
  if (pair.length===2 && !bonuses.ldf) {
    requireRule(choice===0 || choice===1,"奖励选择超出范围");
    const p=board[pair[0]]===lion?"l":"b", factors=c.prizes[p], prize=stake*factors[choice];
    bonuses[p+"f"]={[p+"p"]:pair,[p+"s"]:choice,fml:factors[choice],lwa:lineTotal/100,
      [p+"sp"]:prize/100,[p+"pz"]:{"0":stake*factors[0]/100,"1":stake*factors[1]/100}};
    total+=prize;
  }
  requireRule(Number.isSafeInteger(total) && Number.isSafeInteger(stake),"派彩或投注无法表示为整数分");
  const amount=total/100;
  return {...c.flags,...bonuses,st:1,nst:1,cs:bet.coin_minor/100,ml:bet.level,tb:stake/100,tbb:stake/100,
    aw:amount,tw:amount,ctw:amount,ssaw:amount,np:(total-stake)/100,gwt:winTier(c,total,stake),
    orl:bonuses.ldf?board:null,rl,ge:[pair.length===2?3:1,11],wp:lineTotal?wp:null,
    rwsp:lineTotal?rwsp:null,lw:lineTotal?lw:null,cwc:total?1:0,pcwc:total?1:0};
}

export function calculateCaptured(c:Rules, previous:PgStep|null, captured:PgStep, bet:Bet) {
  requireRule(!previous && captured.st===1 && captured.nst===1, "双轴奖励出现未验证的续局");
  return score(c,captured.orl ?? captured.rl,bet,captured.lf?.ls ?? captured.bf?.bs ?? 0,captured.ldf?.lph ?? null);
}

export function generateRound(c:Rules, seed:string, bet:Bet) {
  const rng=rngFor(seed), board=c.pools.flatMap(pool=>rng.pick(pool));
  const start=board.indexOf(c.lion), end=board.indexOf(c.ball);
  let path:number[]|null=null;
  if (start>=0 && end>=0) {
    const middle=[6,7,8].filter(i=>Math.abs(i%3-start%3)<=1 && Math.abs(i%3-end%3)<=1);
    path=[start,rng.pick(middle),end];
  }
  return [score(c,board,bet,rng.pick([0,1]),path)];
}
