import {requireRule, rngFor, sum, toMinor, validateBasic, wayWins, winTier,
  type BasicRules, type Bet, type PgStep, type Slots} from "./symbol_common.js";
export {toMinor};
export type {Bet, PgStep};

type Shape = [number, number];
type Frame = {fp:number; lp:number; bt:number; ls:number};
type Tile = {icon:number; size:number; kind:number; key?:string};
type Groups = Slots<number[]>;
type Frames = Slots<Frame>;
export interface Rules extends BasicRules {
  width:number; height:number; wild:number; locked:number; scatter:number; pinned:number[];
  activation:number; increment:number; free_trigger:number; maximum_win:number; cascade_state:number;
  layouts:Shape[][][]; refill:Shape[][]; symbol_pools:Slots<number[]>[]; constant_fields:Record<string,unknown>;
}

export function boardSize(m:Rules) {return m.width*m.height;}
export function validateRules(m:Rules) {
  validateBasic(m,"grouped-ways-cascade","grouped_ways");
  requireRule(m.wild===0 && Number.isInteger(m.height) && m.height>0 && Number.isInteger(m.width) && m.width>0 &&
    m.layouts.length===m.width && m.refill.length===m.width && m.symbol_pools.length===m.width,"组合符号列配置无效");
  requireRule(m.activation>0 && m.increment>0 && m.free_trigger>0 && m.maximum_win>0 && m.cascade_state!==1,"缺少连续掉落的状态和倍数规则");
  for (const [col, choices] of m.layouts.entries()) {
    requireRule(choices.length>0 && choices.every(shape=>sum(shape.map(x=>x[0]))===m.height),"组合符号布局尺寸不符");
    for(const [size,kind] of [...choices.flat(),...m.refill[col]]) {
      requireRule(Number.isInteger(size) && size>0 && [0,2,3].includes(kind) && (size===1 || kind!==0),"未验证的符号尺寸或边框");
    }
  }
}

function fromWire(m:Rules, board:number[], groups:Groups, frames:Frames):Tile[][] {
  requireRule(board.length===boardSize(m),"组合盘面尺寸不符");
  const first=new Map<number,string>();
  for(const [key,cells] of Object.entries(groups)) {
    const start=cells[0], end=cells[cells.length-1], f=frames[key];
    requireRule(f && f.fp===start && f.lp===end && f.ls===1 && !first.has(start) &&
      Math.floor(start/m.height)===Math.floor(end/m.height) && cells.every((x,i)=>x===start+i && board[x]===board[start]),"组合符号边框与占格不符");
    first.set(start,key);
  }
  const used=new Set<string>(),cols:Tile[][]=[];
  for(let col=0;col<m.width;col++){
    const tiles:Tile[]=[]; cols.push(tiles);
    for(let i=col*m.height;i<(col+1)*m.height;){
      const key=first.get(i),size=key ? groups[key].length : 1;
      tiles.push({icon:board[i],size,kind:key?frames[key].bt:0,key});
      if(key)used.add(key);
      i+=size;
    }
  }
  requireRule(used.size===Object.keys(groups).length,"组合符号重叠");
  return cols;
}

function inspect(reels:Tile[][]) {
  const board:number[]=[], groups:Groups={}, frames:Frames={};
  const cells=reels.map(col=>col.map(tile=>{
    const start=board.length, pos=Array.from({length:tile.size},(_,i)=>start+i);
    board.push(...pos.map(()=>tile.icon));
    if(tile.key){
      requireRule(!groups[tile.key],"组合符号编号重复");
      groups[tile.key]=pos;frames[tile.key]={fp:start,lp:start+tile.size-1,bt:tile.kind,ls:1};
    }
    return {icon:tile.icon,cells:pos,key:tile.key};
  }));
  return {board,groups,frames,cells};
}

function evaluate(m:Rules,previous:PgStep|null,reels:Tile[][],bet:Bet,rs:any):PgStep {
  const original=inspect(reels),depth=previous ? previous.rsc+1 : 0;
  const {fields,win:base}=wayWins(original.cells,[],m,bet.coin_minor*bet.level);
  const {twp,...wins}=fields;
  const stake=bet.coin_minor*bet.level*m.base_bet,gm=depth<m.activation ? 1 : (depth-m.activation+1)*m.increment;
  const win=base*gm,award=(previous?toMinor(previous.aw):0)+win;
  const visible=original.cells.map(col=>col.filter(cell=>cell.icon!==m.locked).length);
  const scatter=reels.flat().filter(t=>t.icon===m.scatter).length;
  requireRule(scatter<m.free_trigger,"免费旋转尚缺完整触发和结算回包，本局未扣款");
  requireRule(award<stake*m.maximum_win,"最高派彩截断缺少边界回包，本局未扣款");
  const winning=new Set<number>(Object.values(wins.wp??{}).flat());
  const remove=new Set<number>();let pos=0;
  for(const tile of reels.flat()){
    if(winning.has(pos) && !m.pinned.includes(pos)){
      if(tile.kind===3 && tile.icon!==m.wild){tile.kind=2;tile.icon=m.wild;}
      else for(let n=pos;n<pos+tile.size;n++)remove.add(n);
    }
    pos+=tile.size;
  }
  const shown=inspect(reels);
  for(const [key,cells] of Object.entries(shown.groups))if(remove.has(cells[0])){delete shown.groups[key];delete shown.frames[key];}
  const debit=previous?0:stake;
  const step:PgStep={...m.constant_fields,...wins, st:previous?m.cascade_state:1,nst:win?m.cascade_state:1,
    cs:bet.coin_minor/100,ml:bet.level,tb:debit/100,tbb:debit/100,tw:win/100,ctw:win/100,np:(win-debit)/100,aw:award/100,ssaw:award/100,twbm:base/100,gm,
    orl:original.board,rl:shown.board,esb:original.groups,ebb:original.frames,es:shown.groups,eb:shown.frames,sc:scatter,gwt:winTier(m,win,stake),
    rsc:depth,cwc:win?depth+1:0,pcwc:Number(Boolean(win)&&!depth),mwbs:depth>=m.activation,
    nowpr:visible,now:visible.reduce((a,b)=>a*b,1),fstc:depth?{[m.cascade_state]:depth}:null};
  if(remove.size)step.ptbr=Array.from(winning).filter(n=>remove.has(n));
  if(rs)step.rs=rs;
  return step;
}

type Incoming=(col:number, spaces:number[])=>Tile[];
function nextLayout(m:Rules,prev:PgStep,incoming:Incoming) {
  const old=fromWire(m,prev.rl,prev.es,prev.eb),removed=new Set<number>(prev.ptbr??[]);
  const newKeys:string[]=[],rns:number[][]=[];
  const next=old.map((col,column)=>{
    const fixed=new Map<number,Tile>(), moving:Tile[]=[];
    let pos=column*m.height;
    for(const tile of col){
      if(m.pinned.includes(pos))fixed.set(pos,{...tile,icon:prev.rsc+1>=m.activation?m.wild:m.locked});
      else if(!removed.has(pos))moving.push(tile);
      pos+=tile.size;
    }
    const available=Array.from({length:m.height},(_,i)=>column*m.height+i).filter(n=>!m.pinned.includes(n));
    const spaces=available.slice(0,available.length-sum(moving.map(t=>t.size)));
    const fresh=incoming(column,spaces);
    requireRule(sum(fresh.map(t=>t.size))===spaces.length,"补位符号占格不符");
    newKeys.push(...fresh.flatMap(t=>t.key?[t.key]:[]));rns.push(fresh.flatMap(t=>Array(t.size).fill(t.icon)));
    const shuffled=fresh.concat(moving), result:Tile[]=[];let at=0;
    for(let cell=column*m.height;cell<(column+1)*m.height;){
      const tile=fixed.get(cell)??shuffled[at++];
      requireRule(tile && (fixed.has(cell)||Array.from({length:tile.size},(_,i)=>cell+i).every(n=>!m.pinned.includes(n))),"掉落符号与固定格重叠");
      result.push(tile);cell+=tile.size;
    }
    requireRule(at===shuffled.length,"掉落列有剩余符号");
    return result;
  });
  const {groups,frames}=inspect(next), es:Groups={}, eb:Frames={}, espt:Slots<{op:number[];np:number[]}>={},bweb:Frames={};
  for(const k of newKeys){es[k]=groups[k];eb[k]=frames[k];}
  for(const [key,oldPos] of Object.entries(prev.es as Groups)){
    if(groups[key] && groups[key][0]!==oldPos[0])espt[key]={op:oldPos,np:groups[key]};
    if(prev.ebb[key].bt!==prev.eb[key].bt)bweb[key]={...prev.ebb[key],ls:0};
  }
  return {next,rs:{rns,espt,esst:{},bweb,...(newKeys.length ? {es,eb} : {})}};
}

export function calculateCaptured(m:Rules,previous:PgStep|null,capture:PgStep,bet:Bet) {
  if(!previous)return evaluate(m,null,fromWire(m,capture.orl,capture.esb,capture.ebb),bet,null);
  // 补入符号来自抓取；用上一步保留格和原版边框重建位置，自行计算中奖、派彩及余额变化。
  const {next,rs}=nextLayout(m,previous,(col,spaces)=>{
    const symbols=capture.rs.rns[col];requireRule(symbols.length===spaces.length,"抓取补位与消除数不符");
    const starts=new Map(Object.entries((capture.rs.es ?? {}) as Groups).map(([k,positions])=>[positions[0],k]));
    const tiles:Tile[]=[];
    for(let i=0;i<spaces.length;){
      const key=starts.get(spaces[i]), g=key?capture.rs.es[key]:[spaces[i]];
      requireRule(g.every((n:number,j:number)=>n===spaces[i+j]&&symbols[i+j]===symbols[i]),"补入组合符号不连续");
      tiles.push({icon:symbols[i],size:g.length,kind:key?capture.rs.eb[key].bt:0,key});i+=g.length;
    }
    return tiles;
  });
  return evaluate(m,previous,next,bet,rs);
}

export function generateRound(m:Rules,seed:string,bet:Bet) {
  const rng=rngFor(seed);let serial=0;
  function draw(col:number,shape:Shape,pinned=false):Tile {
    const [size,kind]=shape;
    const icon=pinned?m.locked:rng.pick(m.symbol_pools[col][size+"/"+kind]);
    return {icon,size,kind,key:kind?String(++serial):undefined};
  }
  const opening=m.layouts.map((choices,col)=>{
    let pos=col*m.height;
    return rng.pick(choices).map(shape=>{const tile=draw(col,shape,m.pinned.includes(pos));pos+=tile.size;return tile;});
  });
  const chain=[evaluate(m,null,opening,bet,null)];
  while(chain[chain.length-1].nst!==1){
    requireRule(chain.length<100,"连续掉落超过已验证的整局范围");
    const previous=chain[chain.length-1];
    const {next,rs}=nextLayout(m,previous,(col,spaces)=>{
      const tiles:Tile[]=[];
      for(let i=0;i<spaces.length;){
        const shapes=m.refill[col].filter(([size])=>size<=spaces.length-i&&spaces[i+size-1]===spaces[i]+size-1);
        const tile=draw(col,rng.pick(shapes));tiles.push(tile);i+=tile.size;
      }
      return tiles;
    });
    chain.push(evaluate(m,previous,next,bet,rs));
  }
  return chain;
}
