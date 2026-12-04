import {nonempty, requireRule, rngFor, toMinor, winTier, type BasicRules, type Bet, type PgStep} from "./symbol_common.js";
export {toMinor, type Bet, type PgStep} from "./symbol_common.js";

import {advance, startDuel, validateDuel, mini, type DuelRules} from "./battle_gestures.js";

export interface Rules extends BasicRules {
  duel?:DuelRules;
  width:number; height:number; lines:number[][]; reels:number[][][];
  aliases:Record<number,number>; wild:number; battle:boolean; ge:number[] | null;
}
export const boardSize=(c:Rules)=>c.width*c.height;

// 逐局验算仅比较由盘面独立算出的字段。触发后的选择、奖励及恢复另列证据。
export const checkedFields=["tb","wp","rwsp","lw","tw"];

export function validateRules(c:Rules) {
  if(c.duel) validateDuel(c);
  requireRule(c.family==="standard-fixed-lines" && c.lines.length===c.base_bet &&
    new Set(c.lines.map(line=>line.join(","))).size===c.base_bet,"固定线数或编号重复");
  requireRule(c.lines.every(line=>line.length===c.width && line.every((cell,i)=>
    Number.isInteger(cell) && Math.floor(cell/c.height)===i)),"线图位置越界");
  requireRule(c.reels.length===c.width && c.reels.every(pool=>pool.length && pool.every(col=>col.length===c.height)),
    "缺少各轴的普通局样本");
  requireRule(c.paytable[c.wild] && Object.values(c.paytable).every(row=>Object.entries(row).every(
    ([length,pay])=>Number(length)>0 && Number(length)<=c.width && Number.isSafeInteger(pay) && pay>0)),
    "无效的符号赔付表");
}

export function awards(c:Rules,board:number[],bet:Bet) {
  requireRule(board.length===boardSize(c) && board.every(Number.isInteger),"盘面尺寸错误");
  const unit=bet.coin_minor*bet.level;
  const wp:Record<string,number[]>={},lw:Record<string,number>={},rwsp:Record<string,number>={};
  let total=0;
  c.lines.forEach((line,i)=>{
    let best=0, length=0;
    for (const [id,chart] of Object.entries(c.paytable)) {
      let count=0;
      for (const cell of line) {
        const icon=c.aliases[board[cell]] ?? board[cell];
        if (icon!==c.wild && icon!==Number(id)) break;
        count++;
        const value=chart[count] ?? 0;
        if (value>best || (value===best && count>length)) {best=value;length=count;}
      }
    }
    if (!best) return;
    wp[i+1]=line.slice(0,length);
    rwsp[i+1]=best;
    lw[i+1]=best*unit/100;
    total+=best*unit;
  });
  requireRule(Number.isSafeInteger(total) && Number.isSafeInteger(unit*c.base_bet),"计奖金额超出范围");
  return {tb:unit*c.base_bet/100,tw:total/100,wp:nonempty(wp),lw:nonempty(lw),rwsp:nonempty(rwsp)};
}

// 独立构造已知答案的普通盘面，覆盖没有自然命中的线。人工盘面不计入原站样本。
export function verifyLineBoards(c:Rules,bet:Bet) {
  const icons=Object.keys(c.paytable).map(Number).filter(id=>id!==c.wild);
  const unit=bet.coin_minor*bet.level;
  const cases:{line:number;symbol:number;count:number;multiplier:number}[]=[];
  let fullScreens=0;
  for (const id of icons) {
    const chart=c.paytable[id];
    for (const [key,pay] of Object.entries(chart)) {
      const count=Number(key);
      if (count===c.width) {
        const full=awards(c,Array(boardSize(c)).fill(id),bet);
        requireRule(toMinor(full.tw)===unit*pay*c.lines.length,"同图案满屏总奖与原表不符");
        fullScreens++;
      }
      c.lines.forEach((path,index)=>{
        const cells=path.slice(0,count);
        const board=Array(boardSize(c)).fill(icons.find(v=>v!==id));
        cells.forEach(cell=>{board[cell]=id;});
        const result=awards(c,board,bet);
        const line=index+1;
        requireRule(result.rwsp?.[line]===pay && JSON.stringify(result.wp?.[line])===JSON.stringify(cells) &&
          toMinor(result.lw![line])===unit*pay,"构造的中奖线与原表位置或金额不符");
        cases.push({line,symbol:id,count,multiplier:pay});
      });
    }
  }
  return {source:"synthetic",lines:c.lines.length,cases,full_screens:fullScreens};
}

export function calculateCaptured(c:Rules,_previous:unknown,source:PgStep,bet:Bet) {
  const result=awards(c,source.rl,bet);
  if(c.duel){
    const sf=mini(source.rl,source.sf?.ss??{});
    return {...result,sf,tw:(toMinor(result.tw)+toMinor(sf?.qa??0))/100};
  }
  return result;
}

function level(score:number) {
  return Math.floor(Math.abs(score)/3)+(score<=-3 ? 3 : 0);
}
function percent(score:number) {return Math.floor(Math.abs(score)*10000/9)/100;}
export function carryContext(c:Rules,previous:PgStep|null) {
  // 平台跨局计数只接受非负整数。存双方力量中的一方，计奖时还原有正负的分差。
  const last=c.battle ? previous?.bf : null;
  return {power:9+(last?.sc ?? 0),started:last?.wp==null ? 0 : 1};
}

function battleState(c:Rules,board:number[],previous:number,started:number) {
  const hwp:Record<string,number[]>={2:[],3:[]};
  board.forEach((icon,i)=>{if (c.aliases[icon]) hwp[c.aliases[icon]].push(i);});
  const sc=previous+hwp[2].length-hwp[3].length;
  requireRule(Math.abs(sc)<9,"本盘触发对战奖励，尚缺完整选择与结算规则。");
  return {hwp,sc,src:{2:9+sc,3:9-sc},tl:level(sc),ptl:level(previous),
    pwp:started ? percent(previous) : null,wp:percent(sc),ws:sc===0 ? null : sc>0 ? 2 : 3};
}

export function nextDuel(c:Rules,seed:string,bet:Bet,index:number,previous:PgStep,choice?:number) {
  requireRule(c.duel,"未启用对战规则");
  return advance(c,seed,bet,index,previous,choice,awards);
}

export function generateRound(c:Rules,seed:string,bet:Bet,context={power:9,started:0}):PgStep[] {
  const random=rngFor(seed);
  if(c.duel) return [startDuel(c,bet,random,context.power-9,context.started,awards)];
  const rl=c.reels.flatMap(pool=>random.pick(pool));
  const result=awards(c,rl,bet);
  const won=Number(result.tw>0);
  const si:PgStep={...c.flags,...result,rl,orl:rl.slice(),st:1,nst:1,cs:bet.coin_minor/100,ml:bet.level,
    aw:result.tw,ctw:result.tw,ssaw:result.tw,tbb:result.tb,
    np:(toMinor(result.tw)-toMinor(result.tb))/100,cwc:won,pcwc:won,
    gwt:winTier(c,toMinor(result.tw),toMinor(result.tb)),ge:c.ge,fs:null,fstc:null};
  if (c.battle) Object.assign(si,{bf:battleState(c,rl,context.power-9,context.started),sf:null,bns:null});
  return [si];
}
