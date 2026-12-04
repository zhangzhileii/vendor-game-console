import {requireRule, rngFor, toMinor, winTier, type BasicRules, type Bet, type PgStep, type Random} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};
export interface Rules extends BasicRules {lines:number[][]; reel_sets:number[][][][]}
export type Selection = {player_choice:number; auto_selection:boolean};
export function boardSize(_rules:Rules) {return 20;}
export function validateRules(c:Rules) {
  requireRule(c.family==="shaolin-player-lines" && c.base_bet===25 && c.lines.length===25 &&
    new Set(c.lines.map(l=>l.join())).size===25 && c.lines.every(l=>l.length===5 && l.every((p,i)=>Number.isInteger(p) && Math.floor(p/4)===i))
    && c.coins.length && c.coins.every(v=>toMinor(v)>0) && c.levels.every(v=>Number.isSafeInteger(v)&&v>0)
    && c.win_thresholds.length===4 && c.reel_sets.length===2 &&
    c.reel_sets.every((mode,i)=>mode.length===5 && mode.every((pool,col)=>pool.length && pool.every(tile=>tile.length===4 &&
      tile.every(v=>Number.isInteger(v) && (i===0 ? v>=0 && v<=11 : (v===-1 || v===0 || (v>=7 && v<=11))) &&
      ((v!==0 && v!==1) || (col>0 && col<4)))))), "少林足球原版模型缺失或不匹配");
  for(let n=2;n<=11;n++)requireRule([3,4,5].every(l=>Number.isSafeInteger(c.paytable[n]?.[l]) && c.paytable[n][l]>0),"本款原符号表不完整");
}
function decide(c:Rules,previous:PgStep,bet:Bet,decision:Selection) {
  requireRule(previous.nst===31 && previous.st===1 && previous.rl.filter((s:number)=>s===1).length===3 &&
    Number.isInteger(decision.player_choice) && decision.player_choice>=2 && decision.player_choice<=6 &&
    typeof decision.auto_selection==="boolean", "只可在当前付费局触发之后选取一名有效球员");
  const ss=decision.player_choice;
  return {...c.flags,st:31,nst:32,rl:previous.rl.slice(),ss,fs:{s:ss*2,ts:ss*2},fstc:{"31":1},ge:[1,11],
    gwt:-1,aw:previous.aw,cs:bet.coin_minor/100,ml:bet.level,tb:0,tbb:0,tw:0,np:0,...(decision.auto_selection?{ias:true}:{})};
}
function calculate(c:Rules,prev:PgStep|null,bet:Bet,input:number[]):PgStep {
  const free=prev?.nst===32;
  requireRule(c.coins.includes(bet.coin_minor/100) && c.levels.includes(bet.level) && input.length===20 &&
    input.every((v,i)=>Number.isInteger(v)&&v>=0&&v<=11 && ((v>1)||(i>=4 && i<16))) &&
    (!free || input.every(v=>v!==1&&(v<2||v>6||v===prev!.ss))),"盘面球员、Scatter 区域或下注档无效");
  const board=input.slice(), middle=input[8], transform=!free && middle>=2 && middle<=6 && input.slice(8,12).every(v=>v===middle);
  const positions:number[]=[];
  if(transform) input.forEach((v,i)=>{if(v>=2&&v<=6){positions.push(i);board[i]=middle;}});
  const unit=bet.coin_minor*bet.level,stake=unit*25,debit=free?0:stake;
  const wp:Record<string,number[]>={},lw:Record<string,number>={},rwsp:Record<string,number>={};
  let win=0;
  c.lines.forEach((line,j)=>{
    const first=board[line[0]],missing=line.findIndex(pos=>board[pos]!==first && board[pos]!==0);
    const count=missing===-1?line.length:missing, factor=c.paytable[first]?.[count];
    if (!factor)return;
    const key=String(j+1),amount=unit*factor;
    wp[key]=line.slice(0,count);lw[key]=amount/100;rwsp[key]=factor;win+=amount;
  });
  const scatter=board.filter(v=>v===1).length;
  requireRule(scatter<=3 && [1,2,3].every(col=>board.slice(col*4,col*4+4).filter(v=>v===1).length<=1),"Scatter 位置超出已证实的三轴");
  const out:PgStep={...c.flags,st:free?32:1,nst:scatter===3?31:1,rl:board,cs:bet.coin_minor/100,ml:bet.level,
    tb:debit/100,tbb:debit/100,tw:win/100,aw:win/100,np:(win-debit)/100,gwt:winTier(c,win,stake),
    ge:transform?[3,1,11]:scatter===3?[2,11]:[1,11]};
  if(transform)Object.assign(out,{ss:middle,orl:input,stp:positions});
  if(win)Object.assign(out,{wp,lw,rwsp,ctw:win/100,cwc:(free?prev?.cwc??0:0)+1,pcwc:1});
  if(free) {
    const left=prev!.fs.s-1,total=prev!.fs.ts,bonus=toMinor(prev!.fs.aw??0)+win;
    requireRule(left>=0 && prev!.ss>=2 && prev!.ss<=6 && total===prev!.ss*2,"免费次数与父局选手不符");
    Object.assign(out,{nst:left?32:1,ss:prev!.ss,aw:(toMinor(prev!.aw)+win)/100,
      fs:{ts:total,...(left?{s:left}:{}),...(bonus?{aw:bonus/100}:{})},fstc:{"31":1,"32":total-left},
      ...(prev!.ias?{ias:true}:{})});
  }
  return out;
}
export function calculateCaptured(c:Rules,prev:PgStep|null,source:PgStep,bet:Bet) {
  if(prev?.nst===31)return decide(c,prev,bet,{player_choice:source.ss,auto_selection:source.ias??false});
  return calculate(c,prev,bet,source.orl??source.rl);
}
export function generateSelectedRound(c:Rules,seed:string,bet:Bet,decision?:Selection):PgStep[] {
  const rng=rngFor(seed);
  const draw=(mode:number,ss:number)=>c.reel_sets[mode].flatMap(col=>rng.pick(col)).map(v=>v===-1?ss:v);
  const paid=calculate(c,null,bet,draw(0,0)),result=[paid];
  if (paid.nst===31) {
    const choice=decision??{player_choice:2+rng.index(5),auto_selection:true};
    let current:PgStep=decide(c,paid,bet,choice);
    result.push(current);
    while (current.nst===32) {current=calculate(c,current,bet,draw(1,choice.player_choice));result.push(current);}
  } else requireRule(!decision,"普通局未触发选人");
  return result;
}
export function generateRound(c:Rules,seed:string,bet:Bet) {return generateSelectedRound(c,seed,bet);}
