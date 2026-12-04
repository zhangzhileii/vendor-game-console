import { requireRule, rngFor, toMinor, winTier, type BasicRules, type Bet, type PgStep } from "./symbol_common.js";
export { toMinor };
export type { Bet, PgStep };
type Expansion = {icon:number;type:number};
export interface Rules extends BasicRules {
  width:number; height:number; wild:number; lines:number[][]; pools:number[][][];
  expansions:{row:Expansion;column:Expansion};
}
export function boardSize(c:Rules) {return c.width*c.height;}

export function validateRules(c:Rules) {
  requireRule(c.family==="bidirectional-lines-held-wild" && c.implementation==="held_wild_lines"
    && c.width===5 && c.height===3 && c.base_bet===15,"财神双向固定线配置错误");
  requireRule(c.lines.length===15 && new Set(c.lines.map(l=>l.join(","))).size===15 &&
    c.lines.every(l=>l.length===5 && l.every((v,i)=>Number.isInteger(v) && Math.floor(v/3)===i)),"支付线不完整");
  requireRule(c.pools.length===5 && c.pools.every(pool=>pool.length && pool.every(col=>col.length===3 && col.every(Number.isInteger)))
    && new Set([c.wild,c.expansions.row.icon,c.expansions.column.icon]).size===3,"缺少卷轴窗口或扩展符号");
}

function calculate(c:Rules, prev:PgStep|null, original:number[], bet:Bet):PgStep {
  const unit=bet.coin_minor*bet.level, base=unit*c.base_bet, stake=prev?0:base;
  requireRule(original.length===15 && c.coins.includes(bet.coin_minor/100) && c.levels.includes(bet.level),"盘面或下注档位不匹配");
  const prior:number[]=prev?.rs?.cwp ?? [];
  const board=original.slice();
  for(const cell of prior) board[cell]=c.wild;
  const held=new Set(prior);
  const events:{gp:number;wp:number[];gt:number}[]=[];
  for(let i=3;i<12;i++){
    const row=c.expansions.row, col=c.expansions.column;
    if(board[i]!==row.icon && board[i]!==col.icon) continue;
    const across=board[i]===row.icon;
    const start=across?3+i%3:3*Math.floor(i/3), increment=across?3:1;
    const cells=[start,start+increment,start+2*increment];
    events.push({gp:i,gt:across?row.type:col.type,wp:cells});
    for(const cell of cells) held.add(cell);
  }
  const final=board.slice();
  for(const cell of held) final[cell]=c.wild;
  const lw:Record<string,number>={},wp:Record<string,number[]>={},rwsp:Record<string,number>={};
  let total=0;
  for(const [index,line] of c.lines.entries()){
    for(const reverse of [false,true]){
      const cells=reverse?line.slice().reverse():line, icon=final[cells[0]];
      let n=0;
      while(n<cells.length && (final[cells[n]]===icon || final[cells[n]]===c.wild)) n++;
      const factor=c.paytable[icon]?.[n] ?? 0;
      if(!factor) continue;
      const k=String(index+1+(reverse?c.base_bet:0));
      lw[k]=unit*factor/100;wp[k]=cells.slice(0,n);rwsp[k]=factor;total+=unit*factor;
    }
  }
  const triggered=events.length>0, rn=(prev?.rn ?? 0)+1;
  const feature:Record<string,unknown>={ir:triggered,cwp:[...held]};
  if(triggered) Object.assign(feature,{or:board,wi:events});
  if(prev) feature.pcgt=[...new Set([...(prev.rs?.pcgt ?? []),...(prev.rs?.wi ?? []).map((w:{gt:number})=>w.gt)])];
  const won=total>0, sum=total+(prev?toMinor(prev.aw):0);
  return {...c.flags,rs:prev || triggered?feature:null,rn,st:prev?4:1,nst:triggered?4:1,rl:final,orl:final,
    cs:bet.coin_minor/100,ml:bet.level,tb:stake/100,tbb:stake/100,np:(total-stake)/100,tw:total/100,
    ctw:total/100,ssaw:total/100,aw:sum/100,pcwc:!prev && won?1:0,cwc:won?(prev?.cwc??0)+1:0,
    fstc:prev?{"4":rn-1}:null,gwt:winTier(c,total,base),ge:[triggered?4:1,11],
    wp:won?wp:null,lw:won?lw:null,rwsp:won?rwsp:null};
}

export function calculateCaptured(c:Rules, previous:PgStep|null, captured:PgStep, bet:Bet){
  return calculate(c,previous,captured.rs?.or ?? captured.orl,bet);
}

export function generateRound(c:Rules, seed:string, bet:Bet){
  const rng=rngFor(seed), result:PgStep[]=[];
  let previous:PgStep|null=null;
  do {
    const board=c.pools.flatMap(pool=>rng.pick(pool));
    previous=calculate(c,previous,board,bet);
    result.push(previous);
  } while(previous.nst!==1 && result.length<16);
  requireRule(previous.nst===1,"重转未闭合");
  return result;
}
