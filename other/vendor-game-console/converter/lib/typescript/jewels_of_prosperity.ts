import {counts, positions, requireRule, rngFor, runRound, toMinor, validateBasic, wayWins, winTier,
  type BasicRules, type Bet, type PgStep} from "./symbol_common.js";

export {toMinor};
export type {Bet, PgStep};

export interface Rules extends BasicRules {
  width:number;
  height:number;
  paid_reels:number[][][];
  free_reels:number[][][];
  special_symbols:number[];
  witnessed_special_symbols:number[];
  sticky_codes:Record<string, number>;
  sticky_bet:Bet;
  trigger_values:Record<string,number>;
}

const ordinary=(n:number)=>Number.isInteger(n) && n>=2 && n<=11;
const inner=(p:number)=>p>=4 && p<20;
export function boardSize(_model:Rules) {return 24;}

function validAxis(reel:number[],col:number,free:boolean) {
  if (!Array.isArray(reel) || reel.length!==4 || reel.filter(v=>v===1).length>1) return false;
  const middle=col>0 && col<5;
  return reel.every(v=>ordinary(v) || v===1 && (!free || !middle) || v===0 && middle && !free);
}

export function validateRules(model:Rules) {
  validateBasic(model,"jewels-4096-ways-sticky-wilds","jewels_of_prosperity");
  requireRule(model.width===6 && model.height===4 && model.base_bet===20,"金玉满堂轴高或投注线数无效");
  requireRule(Object.keys(model.paytable).length===11 && Array.from({length:11},(_,i)=>i+1).every(s=>{
    const row=model.paytable[s], lengths=s===2 ? [2,3,4,5,6] : [3,4,5,6];
    return row && Object.keys(row).length===lengths.length && lengths.every(n=>Number.isSafeInteger(row[n]) && row[n]>0);
  }),"金玉满堂原版赔率不完整");
  for (const [i,pool] of [model.paid_reels,model.free_reels].entries()) {
    requireRule(pool.length===6 && pool.every((axis,col)=>axis.length>0 && axis.every(r=>validAxis(r,col,i===1))),
      "金玉满堂缺少本款各轴开发样本或原盘包含越界图标");
  }
  requireRule(model.special_symbols.length===10 && new Set(model.special_symbols).size===10 &&
    model.special_symbols.every(ordinary) && model.witnessed_special_symbols.length>0 &&
    model.witnessed_special_symbols.every(ordinary),"金玉满堂选符域或原局实见图标不符");
  requireRule(model.trigger_values && Object.entries(model.trigger_values).length>0 &&
    Object.entries(model.trigger_values).every(([k,v])=>/^[3-6]\/(?:[2-9]|1[01])$/.test(k) &&
      Number.isFinite(v) && v>=0), "缺少本版同档的 Scatter 触发值");
  requireRule(Number.isSafeInteger(model.sticky_bet.coin_minor) && model.sticky_bet.coin_minor>0 &&
    Number.isSafeInteger(model.sticky_bet.level) && model.sticky_bet.level>0 &&
    Object.entries(model.sticky_codes).length>0 &&
    Object.entries(model.sticky_codes).every(([k,v])=>String(Number(k))===k && Number.isInteger(Number(k)) &&
      inner(Number(k)) && Number.isFinite(v) && v>=0), "缺少黏性格显示值及其来源投注档");
}

function settle(model:Rules,previous:PgStep|null,raw:number[],special:number,bet:Bet):PgStep {
  const free=previous!==null;
  const cs=bet.coin_minor/100, ml=bet.level, unit=bet.coin_minor*ml, stake=unit*20;
  requireRule(model.coins.includes(cs) && model.levels.includes(ml) && Number.isSafeInteger(stake) &&
    (!previous || previous.nst===2 && previous.fs.s>0 && previous.ml===ml && previous.cs===cs),
    "免费局必须接续原始投注与未消耗次数");
  requireRule(raw.length===24,"金玉满堂盘面不是六列四行");
  const held=new Set(previous && previous.st===2 ? positions(previous.rl,0) : []);
  for (let c=0;c<6;c++) {
    const reel=raw.slice(c*4,c*4+4);
    // 原包的 orl 已带上一次保留的 Wild；其余格按本款规则检验。
    const mask=reel.map((v,j)=>{
      const p=c*4+j;
      if (!held.has(p))return v;
      requireRule(v===0,"上一免费步的黏性 Wild 没有保留");
      return 2;
    });
    requireRule(validAxis(mask,c,free),"免费局出现未承接的 Wild、内轴 Scatter 或未知图案");
  }
  const scatter=positions(raw,1), trigger=!free && scatter.length>=3;
  requireRule(free ? special===previous!.fs.bs && ordinary(special) :
    trigger ? model.special_symbols.includes(special) : special===0,"免费局选符或普通局启动值不符");
  const triggerKey=scatter.length+"/"+special;
  if (trigger) requireRule(bet.coin_minor===model.sticky_bet.coin_minor && bet.level===model.sticky_bet.level &&
    Object.hasOwn(model.trigger_values,triggerKey),
    "金玉满堂缺少本投注档 "+scatter.length+" 枚 Scatter、所选符号 "+special+" 的触发字段 sp 原包");
  const newWild=free ? positions(raw,special).filter(inner) : [];
  const board=raw.slice();
  const display:number[]=previous ? previous.fs.sw.slice() : [];
  for (const p of newWild) {
    requireRule(bet.coin_minor===model.sticky_bet.coin_minor && bet.level===model.sticky_bet.level &&
      Object.hasOwn(model.sticky_codes,String(p)), "金玉满堂缺少本投注档在第 "+p+" 格新增黏性 Wild 的 fs.sw 原包");
    board[p]=0;
    display.push(model.sticky_codes[p]);
  }
  const reels=Array.from({length:6},(_,col)=>board.slice(4*col,4*col+4).map((icon,i)=>({icon,cells:[4*col+i]})));
  const {["1"]:scatterPays,...normal}=model.paytable;
  const evaluated=wayWins(reels,[],{...model,paytable:normal},unit);
  const {snww}=evaluated.fields;
  let {wp,rwsp,lw}=evaluated.fields, win=evaluated.win;
  if (!free && scatterPays[scatter.length]) {
    const factor=scatterPays[scatter.length];
    wp={...wp,"1":scatter};rwsp={...rwsp,"1":factor};
    lw={...lw,"1":factor*unit/100}; win+=factor*unit;
  }
  const add=free ? scatter.length : 0, total=free ? previous!.fs.ts+add : trigger ? 7 : 0;
  const remaining=free ? previous!.fs.s-1+add : total;
  const freeWin=free ? toMinor(previous!.fs.aw)+win : 0;
  const accumulated=(free ? toMinor(previous!.aw) : 0)+win;
  const debit=free ? 0 : stake;
  requireRule(Number.isSafeInteger(accumulated) && Number.isSafeInteger(freeWin),"金玉满堂累计奖超过整分表示范围");
  return {...model.flags,st:free ? 2 : 1,nst:remaining ? 2 : 1,rl:board,orl:free ? raw : null,cs,ml,
    ge:[remaining ? 2 : 1,11],fs:free || trigger ? {as:add,s:remaining,ts:total,bs:special,sw:display,csw:newWild,aw:freeWin/100} : null,
    sp:trigger ? model.trigger_values[triggerKey] : 0,sc:scatter.length,wp,rwsp,lw,snww,aw:accumulated/100,tw:win/100,ssaw:win/100,
    tb:debit/100,tbb:debit/100,ctw:win/100,np:(win-debit)/100,fstc:counts(previous,free ? 2 : 1),
    cwc:win>0 ? (previous?.cwc??0)+1 : 0,pcwc:!free && win>0 ? 1 : 0,gwt:winTier(model,win,stake)};
}

export function calculateCaptured(model:Rules,previous:PgStep|null,capture:PgStep,bet:Bet) {
  return settle(model,previous,capture.st===2 ? capture.orl : capture.rl,previous ? previous.fs.bs : capture.fs?.bs??0,bet);
}

export function generateRound(model:Rules,seed:string,bet:Bet) {
  const rng=rngFor(seed);
  return runRound(previous=>{
    const board=(previous ? model.free_reels : model.paid_reels).flatMap(reel=>rng.pick(reel));
    if (previous?.st===2) for (const p of positions(previous.rl,0)) board[p]=0;
    const special=previous ? previous.fs.bs : positions(board,1).length>=3 ? rng.pick(model.special_symbols) : 0;
    return settle(model,previous,board,special,bet);
  });
}
