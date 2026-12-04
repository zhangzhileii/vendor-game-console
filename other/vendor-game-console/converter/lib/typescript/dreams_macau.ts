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
  validateBasic(model,"macau-sticky-ways","dreams_macau");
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
function drop(p:PgStep,add:(i:number,n:number)=>number[],upgrade:(k:string)=>number):Screen {
  const reels=unpack(p.orl,p.esb,p.ebb),gone=new Set(p.pr),hits=new Set(Object.values(p.wp??{}).flat());
  const esst:Slots<Change>={},espt:Slots<Move>={},bweb:Slots<Frame>={},rns:number[][]=[];
  let pos=0;
  for(const [i,col] of reels.entries()){
    const kept:Tile[]=[];
    for(let t of col){
      const j=pos;pos+=t.size;
      const k=t.key;
      if(gone.has(j)){
        if(k&&t.kind===1&&t.icon===0)bweb[k]={...p.ebb[k],ls:0};
        continue;
      }
      if(k&&hits.has(j)&&t.kind===1){
        const icon=t.level===2&&t.icon!==0?upgrade(k):0;
        requireRule(Number.isInteger(icon)&&(t.level===2&&t.icon!==0?icon>=2&&icon<=12:icon===0),"升框结果不符");
        esst[k]={os:t.icon,ns:icon};
        t={...t,icon,level:p.eb[k].ls};
      }
      kept.push(t);
    }
    const n=5-sum(kept.map(t=>t.size)),incoming=add(i,n);
    requireRule(incoming.length===n,"主轴补位数错误");
    rns.push(incoming);
    reels[i]=[...incoming.map(icon=>({icon,size:1,kind:0,level:0})),...kept];
  }
  const removed=new Set<number>(p.tpr),trns=add(6,removed.size);
  requireRule(trns.length===removed.size,"顶部补位数错误");
  const trl=p.trl.filter((_:number,i:number)=>!removed.has(i)).concat(trns);
  const {rl,esb,ebb}=flatten(reels);
  for(const [k,op] of Object.entries(p.es as Slots<number[]>))if(esb[k][0]!==op[0])espt[k]={op,np:esb[k]};
  return {rl,esb,ebb,trl,rs:{rns,trns,espt,esst,bweb}};
}
function finish(m:Rules,p:PgStep|null,bet:Bet,screen:Screen):PgStep {
  const {rl:orl,trl,esb,ebb,rs}=screen,rl=orl.slice();
  requireRule(trl.length===4&&[...orl,...trl].every(n=>Number.isInteger(n)&&n>=0&&n<=12),"符号非法");
  const st=p?.nst??1,free=st>=21,opening=st===1||st===21;
  const unit=bet.coin_minor*bet.level,stake=20*unit,tb=st===1?stake:0;
  const {columns}=flatten(unpack(orl,esb,ebb));
  const {fields,win:base}=wayWins(columns,trl,m,unit);
  const hit=new Set(Object.values(fields.wp??{}).flat()),top=new Set(Object.values(fields.twp??{}).flat());
  const es:Slots<number[]>={},eb:Slots<Frame>={},wbwp:number[]=[];
  for(const [k,cells] of Object.entries(esb)){
    const j=cells[0],f=ebb[k],won=hit.has(j),wild=orl[j]===0;
    requireRule(f.bt===2&&f.ls===1&&!wild||f.bt===1&&f.ls>=1&&f.ls<=(wild?cells.length:2),"框状态非法");
    if(won&&(f.bt!==1||wild&&f.ls===1))continue;
    es[k]=cells;eb[k]={...f};
    if(won){
      cells.forEach(i=>hit.delete(i));
      if(!wild&&f.ls===1){
        // 金框先按原符号计奖，转成 Wild 后按格数开始累计可用次数。
        cells.forEach(i=>rl[i]=0);eb[k].ls=cells.length;
      }else eb[k].ls--;
    }
    if(rl[j]===0)wbwp.push(Number(k));
  }
  // 先保留仍在盘上的旧百搭，再追加本步新转出的百搭。
  if(!opening){
    const retained:number[]=p!.wbwp.filter((k:number)=>wbwp.includes(k));
    const added=wbwp.filter(k=>!retained.includes(k));
    wbwp.splice(0,wbwp.length,...retained,...added);
  }
  const sc=columns.flat().filter(t=>t.icon===1).length+positions(trl,1).length;
  const mult=free?p!.fs.nm:1,tw=base*mult,extra=!tw&&sc>=4?15+2*(sc-4):0;
  const s=(p?.fs?.s??0)-Number(st===21)+extra,ts=(p?.fs?.ts??0)+extra;
  requireRule(s>=0,"免费次数不足");
  const fs=free||extra?{s,ts,nosa:extra,aw:(toMinor(p?.fs?.aw??0)+(free?tw:0))/100,lwa:free?base/100:0,m:mult,nm:mult+Number(free&&tw>0)}:null;
  const nst=tw?(free?22:4):s?21:1,aw=toMinor(p?.aw??0)+tw;
  const nowpr=columns.map((col,i)=>col.length+Number(i>0&&i<5));
  requireRule(Number.isSafeInteger(aw),"累计金额越界");
  return {...m.flags,...fields,st,nst,rl,orl,trl,torl:[-1,-1,-1,-1],esb,ebb,es,eb,rs,wbwp,sc,fs,
    pr:hit.size?[...hit]:null,tpr:top.size?[...top]:null,nowpr,now:nowpr.reduce((a,b)=>a*b,1),
    cs:bet.coin_minor/100,ml:bet.level,tb:tb/100,tbb:tb/100,tw:tw/100,ctw:tw/100,np:(tw-tb)/100,
    aw:aw/100,ssaw:((opening?0:toMinor(p!.ssaw))+tw)/100,fstc:counts(p,st),cwc:tw?(opening?0:p!.cwc)+1:0,
    pcwc:Number(!!tw&&st!==4),ge:[nst>=21?2:1,11],gwt:free?-1:winTier(m,tw,stake),mr:null,ocr:null,wid:0,imw:false,it:false};
}
export function calculateCaptured(model:Rules,previous:PgStep|null,capture:PgStep,bet:Bet) {
  const screen=previous && (previous.nst===4||previous.nst===22) ?
    drop(previous,i=>i===6?capture.rs.trns:capture.rs.rns[i],k=>capture.rs.esst[k].ns) :
    {rl:capture.orl,trl:capture.trl,esb:capture.esb,ebb:capture.ebb,rs:null};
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

