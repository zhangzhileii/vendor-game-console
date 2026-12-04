import {counts, nonempty, positions, requireRule, rngFor, runRound, sum, toMinor, validateBasic, wayWins, winTier,
  type BasicRules, type Bet, type Cell, type PgStep, type Random, type Slots} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};

type MoonTile = [number,number,number];
type Tiles = Slots<MoonTile>;
export interface Rules extends BasicRules {
  pools:number[][][]; multipliers:number[]; incoming:MoonTile[][]; bonus_units:Slots<number>;
}
const heights=[4,5,5,5,5,4];
const [prize,double,absorb,add]=[21,22,23,24];
export function boardSize(_model:Rules) {return sum(heights);}
export function validateRules(model:Rules) {
  validateBasic(model,"ways-cascade-moon-bonus","symbol_moon");
  requireRule(model.pools.length===6 && model.pools.every((pool,i)=>pool.length && pool.every(col=>
    col.length===heights[i] && col.every(x=>Number.isInteger(x)&&x>=0 && x<=11))),"月亮主轴样本不完整");
  requireRule(model.multipliers.length && model.multipliers.every(x=>Number.isInteger(x)&&x>0)
    && model.incoming.length && model.incoming.every(row=>row.every(validTile)),"缺少奖励或倍乘符号定义");
}
function validTile(tile:MoonTile) {
  return tile.length===3 && [prize,double,absorb,add].includes(tile[0]) && Number.isInteger(tile[2]) && tile[2]>=0 &&
    (tile[0]===prize ? tile[1]===-1 : Number.isInteger(tile[1]) && tile[1]>=0 && tile[1]<=5);
}
function reels(board:number[]) {
  requireRule(board.length===28,"月亮盘面尺寸无效");
  let pos=0;
  return heights.map(height=>Array.from({length:height},():Cell=>({icon:board[pos],cells:[pos++]})));
}
function buildBoard(previous:PgStep,refill:number[][]) {
  const removed=new Set<number>(previous.wpl);
  requireRule(refill.length===6,"缺少连续掉落补位");
  return reels(previous.rl).flatMap((col,i)=>{
    const kept=col.filter(x=>!removed.has(x.cells[0]));
    requireRule(refill[i].length+kept.length===col.length,"每列补位数量与已消除格数不一致");
    return [...refill[i],...kept.map(x=>x.icon)];
  });
}
function moonTurn(model:Rules,previous:PgStep,bet:Bet,arrivals:Tiles,choose:(key:string,tiles:Tiles)=>number[]) {
  const start:Tiles=nonempty(previous.fs.ams)??previous.fs.ss;
  const tiles:Tiles=structuredClone(start);
  for(const value of Object.values(tiles)) if(value[0]!==prize) value[1]=(value[1]+4)%5;
  for(const [key,tile] of Object.entries(arrivals)) {
    requireRule(!(key in tiles) && Number.isInteger(Number(key)) && Number(key)>=0 && Number(key)<28 && validTile(tile),
      "月亮到达位置、奖励类型或计数无效");
    tiles[key]=[...tile];
  }
  const order=[absorb,double,add];
  const active=Object.keys(tiles).filter(k=>tiles[k][1]===0).map(Number)
    .sort((a,b)=>order.indexOf(tiles[a][0])-order.indexOf(tiles[b][0])||a-b);
  const changed:Tiles={},targets:Slots<number[]>={};
  for(const i of active) {
    const tile=tiles[i];
    if(tile[0]===absorb) {tile[2]=sum(Object.values(tiles).map(x=>x[2])); changed[i]=tile;}
    else if(tile[0]===double) {
      const hits=choose(String(i),tiles);
      requireRule(hits?.length===3 && hits.every(k=>Number.isInteger(k) && k!==i && k in tiles),"三次黄月翻倍位置不足");
      targets[i]=hits;
      for(const k of hits) {tiles[k][2]*=2;changed[k]=tiles[k];}
    } else for(const [k,v] of Object.entries(tiles)) {if(Number(k)!==i) v[2]++; changed[k]=v;}
  }
  const amount=sum(Object.values(tiles).map(x=>x[2]));
  const left=Object.keys(arrivals).length ? 3 : previous.fs.s-1;
  const unit=bet.coin_minor*bet.level,stake=unit*model.base_bet;
  const quote=model.bonus_units[String(unit/100)];
  requireRule(quote!==undefined,"该下注档奖励过程的金额单位缺少原版样本，整局未扣款");
  const win=left ? 0 : stake*amount;
  const board=Array.from({length:28},(_,i)=>tiles[i]?.[0]??-1);
  const fs={ams:tiles,ss:nonempty(previous.fs.ams)?{}:previous.fs.ss,ms:arrivals,tfp:active,msmc:changed,
    dtp:targets,ts:3,s:left,am:amount,aw:win/100};
  return {rl:board,orl:board,fs,nst:left ? 2:1,ctw:toMinor(quote)*amount/100,tw:win/100,ssaw:win/100,
    wp:null,lw:null,rwsp:null,snww:null,gm:0,sc:0,mp:null,wdp:null,wpl:null,rns:null};
}
function normalTurn(model:Rules,previous:PgStep|null,bet:Bet,board:number[],mp:Slots<number>,refill:number[][]|null,
  initial:(cells:number[])=>Tiles) {
  const scatter=positions(board,1),money=positions(board,2);
  requireRule(money.length===Object.keys(mp).length && money.every(k=>model.multipliers.includes(mp[k])),
    "倍数符号与盘面位置不符");
  const {fields,win:base}=wayWins(reels(board),[],model,bet.coin_minor*bet.level);
  const total=(previous ? toMinor(previous.ssaw):0)+base;
  const factor=previous ? Math.max(1,sum(Object.values(mp))) : 0;
  const win=base ? 0 : total*factor;
  const next=base ? 4 : scatter.length>=4 ? 2 : 1;
  let fs:Record<string,unknown>|null=null;
  if(next===2) {
    const ss=initial(scatter);
    requireRule(scatter.length===Object.keys(ss).length && scatter.every(k=>ss[k]?.[0]===prize && validTile(ss[k])),
      "初始月亮必须来自触发位置");
    fs={ss,dtp:null,s:3,ams:{},aw:0,ms:{},am:0,msmc:{},tfp:[],ts:3};
  }
  const {wp,lw,snww,rwsp}=fields;
  return {rl:board,orl:board,fs,nst:next,ctw:base/100,tw:win/100,ssaw:(base ? total : win)/100,
    wp,lw,snww,rwsp,gm:factor,sc:scatter.length,mp,wdp:positions(board,0),wpl:Object.values(wp??{}).flat(),rns:refill};
}
type Outcome = ReturnType<typeof normalTurn>|ReturnType<typeof moonTurn>;
function finish(model:Rules,previous:PgStep|null,bet:Bet,out:Outcome):PgStep {
  const st=previous?.nst??1,stake=bet.coin_minor*bet.level*model.base_bet;
  const debit=st===1 ? stake : 0,win=toMinor(out.tw),paid=toMinor(previous?.aw??0)+win;
  requireRule(Number.isSafeInteger(paid) && paid<stake*10000,"达到封顶边界，整局未扣款");
  return {...model.flags,...out,st,cs:bet.coin_minor/100,ml:bet.level,tb:debit/100,tbb:debit/100,
    np:(win-debit)/100,aw:paid/100,fstc:counts(previous,st),cwc:Number(win>0),pcwc:0,
    gwt:winTier(model,win,stake),ge:[out.nst===2?2:1,11]};
}
export function calculateCaptured(model:Rules,previous:PgStep|null,capture:PgStep,bet:Bet) {
  if(previous?.nst===2) return finish(model,previous,bet,moonTurn(model,previous,bet,capture.fs.ms,k=>capture.fs.dtp[k]));
  const board=previous ? buildBoard(previous,capture.rns) : capture.rl;
  return finish(model,previous,bet,normalTurn(model,previous,bet,board,capture.mp,capture.rns,()=>capture.fs.ss));
}
function nextMultipliers(model:Rules,previous:PgStep|null,board:number[],refill:number[][]|null,rng:Random) {
  if(!previous || !refill) return Object.fromEntries(positions(board,2).map(k=>[k,rng.pick(model.multipliers)]));
  const removed=new Set<number>(previous.wpl),mp:Slots<number>={};
  let offset=0;
  for(const [i,col] of reels(previous.rl).entries()) {
    const kept=col.filter(x=>!removed.has(x.cells[0]));
    const values=[...refill[i].map(icon=>icon===2?rng.pick(model.multipliers):0),
      ...kept.map(x=>previous.mp[x.cells[0]]??0)];
    for(const [k,m] of values.entries()) if(m) mp[offset+k]=m;
    offset+=col.length;
  }
  return mp;
}
export function generateRound(model:Rules,seed:string,bet:Bet):PgStep[] {
  const rng=rngFor(seed);
  return runRound(previous=>{
    if(previous?.nst===2) {
      const start=nonempty(previous.fs.ams)??previous.fs.ss;
      const vacant=rng.shuffled(Array.from({length:28},(_,i)=>i).filter(k=>!(k in start)));
      const arrivals:Tiles={};
      rng.pick(model.incoming).slice(0,vacant.length).forEach((v,i)=>arrivals[vacant[i]]=v);
      return finish(model,previous,bet,moonTurn(model,previous,bet,arrivals,(key,tiles)=>{
        const options=Object.keys(tiles).filter(k=>k!==key).map(Number);
        return Array.from({length:3},()=>rng.pick(options));
      }));
    }
    const removed=new Set<number>(previous?.wpl);
    const refill=previous ? reels(previous.rl).map((col,i)=>
      rng.pick(model.pools[i]).slice(0,col.filter(x=>removed.has(x.cells[0])).length)) : null;
    const board=previous && refill ? buildBoard(previous,refill) : model.pools.flatMap(pool=>rng.pick(pool));
    const mp=nextMultipliers(model,previous,board,refill,rng);
    return finish(model,previous,bet,normalTurn(model,previous,bet,board,mp,refill,
      cells=>Object.fromEntries(cells.map(k=>[k,[prize,-1,1+rng.index(3)]]))));
  });
}

