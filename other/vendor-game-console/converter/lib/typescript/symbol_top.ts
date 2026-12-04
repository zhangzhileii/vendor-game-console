import {counts,positions,requireRule,rngFor,runRound,sum,toMinor,validateBasic,wayWins,winTier,
  type BasicRules,type Bet,type Cell,type PgStep,type Random,type Slots} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};

type Spec=[number,number,number,number];
type Tile={icon:number;size:number;kind:number;level:number;key?:string};
type Frame={fp:number;lp:number;bt:number;ls:number};
type Change={os:number;ns:number};
type Move={np:number[];op:number[]};
interface Drop {rns:number[][];trns:number[];esst:Slots<Change>;espt:Slots<Move>;bweb:Slots<unknown>}
interface Screen {rl:number[];trl:number[];esb:Slots<number[]>;ebb:Slots<Frame>;rs:Drop|null}
export interface Rules extends BasicRules {
  pools:Spec[][][]; free_pools:Spec[][][]; tops:number[][]; free_tops:number[][]; refills:number[][];
  top_refill:number[]; upgrades:number[];
}
export function boardSize(_model:Rules) {return 30;}
export function validateRules(model:Rules) {
  validateBasic(model,"top-reel-framed-ways","symbol_top");
  const symbol=(x:number)=>Number.isInteger(x)&&x>=0&&x<=12;
  for(const pools of [model.pools,model.free_pools]) requireRule(pools.length===6 && pools.every(
    pool=>pool.length && pool.every(col=>sum(col.map(x=>x[1]))===5 && col.every(([icon,size])=>symbol(icon)&&size>0))),
  "组合符号、主轴初盘样本不完整");
  for(const tops of [model.tops,model.free_tops]) requireRule(tops.length && tops.every(row=>
    row.length===4 && row.every(symbol)),"顶部横轴样本不完整");
  requireRule(model.refills.length===6 && [...model.refills,model.top_refill,model.upgrades].every(
    pool=>pool.length && pool.every(symbol)),"缺少掉落或升框池");
}

function unpack(board:number[],groups:Slots<number[]>,frames:Slots<Frame>):Tile[][] {
  requireRule(board.length===30 && Object.keys(frames).length===Object.keys(groups).length,"组合格盘面尺寸错误");
  const starts:Slots<Tile>={};
  const occupied=new Set<number>();
  for(const [key,cells] of Object.entries(groups)) {
    const first=cells[0],last=cells.at(-1)!,f=frames[key];
    requireRule(cells.length>1 && f && first>=0 && last<30 && f.fp===first && f.lp===last &&
      Math.floor(first/5)===Math.floor(last/5) && cells.every((j,i)=>
        j===first+i && !occupied.has(j) && board[j]===board[first]),"组合符号跨列、重叠或边框无效");
    cells.forEach(j=>occupied.add(j));
    starts[first]={icon:board[first],size:cells.length,kind:f.bt,level:f.ls,key};
  }
  const reels:Tile[][]=Array.from({length:6},()=>[]);
  for(const [j,icon] of board.entries()) {
    const t=starts[j];
    if(t || !occupied.has(j)) reels[Math.floor(j/5)].push(t??{icon,size:1,kind:0,level:0});
  }
  return reels;
}
function flatten(reels:Tile[][]) {
  const rl:number[]=[],esb:Slots<number[]>={},ebb:Slots<Frame>={};
  const columns:Cell[][]=reels.map(col=>col.map(tile=>{
    const fp=rl.length,cells=Array.from({length:tile.size},(_,i)=>fp+i);
    rl.push(...cells.map(()=>tile.icon));
    if(tile.key!==undefined) {
      esb[tile.key]=cells;
      ebb[tile.key]={fp,lp:rl.length-1,bt:tile.kind,ls:tile.level};
    }
    return {icon:tile.icon,cells,key:tile.key};
  }));
  return {rl,esb,ebb,columns};
}
function opening(model:Rules,rng:Random,free:boolean):Screen {
  let index=0;
  const reels=(free?model.free_pools:model.pools).map(pool=>rng.pick(pool).map(([icon,size,kind,level])=>
    ({icon,size,kind,level,key:size>1 ? String(++index) : undefined})));
  const {rl,esb,ebb}=flatten(reels);
  return {rl,esb,ebb,trl:rng.pick(free?model.free_tops:model.tops),rs:null};
}
function drop(previous:PgStep, add:(reel:number,count:number)=>number[], upgrade:(key:string)=>number):Screen {
  const reels=unpack(previous.rl,previous.esb,previous.ebb);
  const gone=new Set<number>(previous.ptbr),winners=new Set(Object.values(previous.wp??{}).flat());
  const esst:Slots<Change>={},rns:number[][]=[];
  let pos=0;
  for(const [i,col] of reels.entries()) {
    const kept:Tile[]=[];
    for(let t of col) {
      const start=pos;
      pos+=t.size;
      if(gone.has(start)) continue;
      if(winners.has(start) && t.kind===1 && t.key!==undefined) {
        const icon=t.level===2 ? upgrade(t.key) : 0;
        requireRule(t.level!==2 || Number.isInteger(icon)&&icon>=2&&icon<=12,"升框目标符号无效");
        esst[t.key]={os:t.icon,ns:icon};
        t={...t,icon,kind:t.level===2 ? 1:2,level:1};
      }
      kept.push(t);
    }
    const missing=5-sum(kept.map(x=>x.size)),incoming=add(i,missing);
    requireRule(incoming.length===missing,"主轴补位数量不符");
    rns[i]=incoming;
    reels[i]=[...incoming.map(icon=>({icon,size:1,kind:0,level:0})),...kept];
  }
  const removed=new Set<number>(previous.tptbr),trns=add(6,removed.size);
  requireRule(trns.length===removed.size,"顶部横轴补位数量不符");
  const trl=previous.trl.filter((_:number,i:number)=>!removed.has(i)).concat(trns);
  const {rl,esb,ebb}=flatten(reels);
  const espt:Slots<Move>={};
  for(const [k,old] of Object.entries(previous.es as Slots<number[]>)) {
    if(esb[k][0]!==old[0]) espt[k]={op:old,np:esb[k]};
  }
  return {rl,esb,ebb,trl,rs:{rns,trns,espt,esst,bweb:{}}};
}
function finish(model:Rules,previous:PgStep|null,bet:Bet,screen:Screen):PgStep {
  const {rl,trl,rs,esb,ebb}=screen;
  const st=previous?.nst??1,free=st===21||st===22,opening=st===1||st===21;
  const unit=bet.coin_minor*bet.level,stake=unit*model.base_bet,debit=st===1?stake:0;
  const {columns}=flatten(unpack(rl,esb,ebb));
  const {fields,win:base}=wayWins(columns,trl,model,unit);
  const catCells=rs ? rs.rns.flatMap((col,i)=>positions(col,2).map(j=>i*5+j)) : positions(rl,2);
  if(rs) for(const [k,change] of Object.entries(rs.esst)) if(change.ns===2) catCells.push(...esb[k]);
  const topCats=rs ? positions(rs.trns,2).map(j=>4-rs.trns.length+j) : positions(trl,2);
  const carryCats=st===1 || (st===21 && (previous?.st===1||previous?.st===4)) ? 0 : previous?.lcc??0;
  const cats=carryCats+columns.flat().filter(x=>catCells.includes(x.cells[0])).length+topCats.length;
  const factor=free ? 2+2*cats : Math.max(1,2*cats),win=base*factor;
  const scatters=columns.flat().filter(x=>x.icon===1).length+positions(trl,1).length;
  const extra=!win && scatters>=4 ? 10+2*(scatters-4) : 0;
  const left=(previous?.fs?.s??0)-Number(st===21)+extra,totalFree=(previous?.fs?.ts??0)+extra;
  const freeWon=toMinor(previous?.fs?.aw??0)+(free?win:0);
  const fs=extra||free ? {s:left,ts:totalFree,nosa:extra,aw:freeWon/100,lwa:base/100} : null;
  const nst=win ? (free?22:4) : left ? 21 : 1;
  const hit=new Set(Object.values(fields.wp??{}).flat()),topHit=new Set(Object.values(fields.twp??{}).flat());
  const es:Slots<number[]>={},eb:Slots<Frame>={};
  for(const [key,cells] of Object.entries(esb)) {
    const won=hit.has(cells[0]);
    if(won && ebb[key].bt!==1) continue;
    es[key]=cells;
    eb[key]={...ebb[key]};
    if(won) {eb[key].ls=1; cells.forEach(p=>hit.delete(p));}
  }
  const nowpr=columns.map((col,i)=>col.length+Number(i>0&&i<5));
  const ordered=(values:Iterable<number>)=>{const a=[...values].sort((a,b)=>a-b);return a.length?a:null;};
  const features=[st===21?2:1,11];
  if(win && (catCells.length || topCats.length)) features.unshift(3);
  const accumulated=toMinor(previous?.aw??0)+win,spinWin=(opening?0:toMinor(previous!.ssaw))+win;
  requireRule(Number.isSafeInteger(accumulated),"累计奖金超过整分范围");
  return {...model.flags,...screen,...fields,st,nst,cs:bet.coin_minor/100,ml:bet.level,orl:rl,torl:null,es,eb,
    lcc:cats,lcm:factor,lcrp:ordered(catCells),lctp:ordered(topCats),nowpr,now:nowpr.reduce((a,b)=>a*b,1),
    ptbr:hit.size ? [...hit] : null,tptbr:topHit.size ? [...topHit] : null,
    tb:debit/100,tbb:debit/100,tw:win/100,ctw:win/100,np:(win-debit)/100,
    aw:accumulated/100,ssaw:spinWin/100,fstc:counts(previous,st),fs,cwc:win?(opening?0:previous!.cwc)+1:0,
    pcwc:Number(Boolean(win)&&st!==4),ge:features,gwt:free ? -1 : winTier(model,win,stake)};
}
export function calculateCaptured(model:Rules,previous:PgStep|null,capture:PgStep,bet:Bet) {
  const screen=previous && (previous.nst===4||previous.nst===22) ?
    drop(previous,i=>i===6?capture.rs.trns:capture.rs.rns[i],k=>capture.rs.esst[k].ns) :
    {rl:capture.rl,trl:capture.trl,esb:capture.esb,ebb:capture.ebb,rs:null};
  return finish(model,previous,bet,screen);
}
export function generateRound(model:Rules,seed:string,bet:Bet) {
  const rng=rngFor(seed);
  return runRound(previous=>{
    const stage=previous?.nst??1;
    const screen=previous && (stage===4||stage===22) ? drop(previous,(i,n)=>
      Array.from({length:n},()=>rng.pick(i===6?model.top_refill:model.refills[i])),()=>rng.pick(model.upgrades)) :
      opening(model,rng,stage===21);
    return finish(model,previous,bet,screen);
  });
}

