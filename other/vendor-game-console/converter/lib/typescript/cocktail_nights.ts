import {counts, nonempty, requireRule, rngFor, runRound, sum, toMinor, validateBasic, wayWins, winTier,
  type BasicRules, type Bet, type PgStep, type Random} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};
type Block={icon:number; size:number; kind:number; key?:string};
type Shape=[number,number,number];
type Groups=Record<string,number[]>;
type Borders=Record<string,{fp:number;lp:number;bt:number;ls:number}>;
export interface Rules extends BasicRules {reels:Shape[][][][]; refills:number[][];largest_multiplier:number}
export function boardSize(_m:Rules) {return 30;}
export function validateRules(m:Rules) {
  validateBasic(m,"cocktail-gold-multiplier-ways","cocktail_nights");
  requireRule(m.reels.length===2 && m.reels.every(mode=>mode.length===6 && mode.every(col=>col.length &&
    col.every(shape=>sum(shape.map(t=>t[1]))===5))) && m.refills.length===6 && m.refills.every(col=>col.length),
    "普通局、免费局或补位卷轴缺失");
}

function decodeCol(board:number[], column:number, groups:Groups, borders:Borders):Block[] {
  const result:Block[]=[];
  for(let offset=0;offset<board.length;) {
    const pos=5*column+offset;
    const pair=Object.entries(groups).find(([,cells])=>cells[0]===pos);
    const key=pair?.[0], cells=pair?.[1]??[pos], size=cells.length, kind=key?borders[key]?.bt:0;
    requireRule(size>=1 && size<=4 && cells.every((cell,i)=>cell===pos+i && board[offset+i]===board[offset])
      && (!key || size>1 && (kind===1 || kind===2) && borders[key].lp===pos+size-1 && borders[key].fp===pos
      && borders[key].ls===1),"组合格的范围、颜色或符号不符");
    result.push({icon:board[offset],size,kind,key});
    offset+=size;
  }
  return result;
}
function inspect(cols:Block[][]) {
  const board:number[]=[],groups:Groups={},borders:Borders={};
  const cells=cols.map(col=>col.map(t=>{
    const positions=Array.from({length:t.size},(_,i)=>board.length+i);
    board.push(...positions.map(()=>t.icon));
    if(t.key) {
      requireRule(!groups[t.key],"组合格编号重复");
      groups[t.key]=positions;
      borders[t.key]={fp:positions[0],lp:positions[t.size-1],bt:t.kind,ls:1};
    }
    return {icon:t.icon,cells:positions};
  }));
  return {board,groups,borders,cells};
}
function opening(c:Rules, free:boolean, capture?:PgStep, rng?:Random):Block[][] {
  let serial=0;
  return c.reels[Number(free)].map((choices,col)=>capture
    ? decodeCol(capture.orl.slice(col*5,col*5+5),col,capture.esb,capture.ebb)
    : rng!.pick(choices).map(([icon,size,kind])=>({icon,size,kind,key:size>1?String(++serial):undefined})));
}
function cascade(c:Rules, prev:PgStep, capture?:PgStep, rng?:Random) {
  const gone=new Set<number>(prev.ptbr??[]),freshKeys:string[]=[],rns:number[][]=[];
  let serial=Math.max(0,...Object.keys(prev.esb).map(Number));
  const cols=c.refills.map((pool,col)=>{
    const old=decodeCol(prev.rl.slice(col*5,col*5+5),col,prev.es,prev.eb);
    const kept:Block[]=[];
    let pos=col*5;
    for(const tile of old) {
      if(!gone.has(pos))kept.push(tile);
      pos+=tile.size;
    }
    const holes=5-sum(kept.map(t=>t.size));
    const added:Block[]=[];
    if(capture) {
      const symbols=capture.rs.rns[col];
      requireRule(symbols.length===holes,"补入符号与上一步消除格数不符");
      added.push(...decodeCol(symbols,col,capture.rs.nes??{},capture.rs.neb??{}));
    } else {
      if(col>0 && col<5 && !kept.some(t=>t.key)) {
        const shapes=c.reels[0][col].flat().filter(t=>t[1]>=2 && t[1]<=holes);
        requireRule(shapes.length,"本款缺少该尺寸的补入组合符号");
        const [icon,size,kind]=rng!.pick(shapes);
        added.push({icon,size,kind,key:String(++serial)});
      }
      for(let n=sum(added.map(t=>t.size));n<holes;n++)added.push({icon:rng!.pick(pool),size:1,kind:0});
    }
    for(const t of added)if(t.key)freshKeys.push(t.key);
    rns.push(added.flatMap(t=>Array(t.size).fill(t.icon)));
    return added.concat(kept);
  });
  const now=inspect(cols),espt:Record<string,unknown>={},esst:Record<string,unknown>={};
  const rs:Record<string,unknown>={rns};
  for(const [k,old] of Object.entries(prev.es as Groups)) {
    const moved=now.groups[k];
    requireRule(moved,"保留的组合符号在掉落后缺失");
    if(moved[0]!==old[0])espt[k]={op:old,np:moved};
    if(prev.ebb[k].bt===1 && prev.eb[k].bt===2)esst[k]={os:prev.orl[old[0]]};
  }
  if(nonempty(espt))rs.espt=espt;
  if(nonempty(esst))rs.esst=esst;
  if(freshKeys.length) {
    rs.nes=Object.fromEntries(freshKeys.map(k=>[k,now.groups[k]]));
    rs.neb=Object.fromEntries(freshKeys.map(k=>[k,now.borders[k]]));
  }
  return {cols,rs};
}

function step(c:Rules,prev:PgStep|null,bet:Bet,capture?:PgStep,rng?:Random):PgStep {
  const st=prev?.nst??1,fall=st===4||st===22,free=st===21||st===22;
  const {cols,rs}=fall?cascade(c,prev!,capture,rng):{cols:opening(c,free,capture,rng),rs:null};
  const before=inspect(cols), unit=bet.coin_minor*bet.level, stake=20*unit;
  const {fields,win:base}=wayWins(before.cells,[],c,unit);
  const {twp,...wins}=fields;
  const winCells=new Set<number>(Object.values(wins.wp??{}).flat());
  const used=[...new Set([...winCells].filter(i=>before.board[i]===0).map(i=>Math.floor(i/5)-1))].sort();
  requireRule(used.every(i=>i>=0&&i<4),"Wild 出现在底部倍数覆盖范围以外");
  const initial:number[]=st===1 || prev?.st===1 && st===21 ? [2,2,2,2] : prev!.mrl;
  const usedBefore:number[]=fall ? prev!.mwp??[] : [];
  const incoming=usedBefore.map((_,i)=>Math.max(...initial)+2*(i+1));
  requireRule(incoming.every(n=>n<=c.largest_multiplier),"底部补位倍数超过本款已核实范围");
  const mrl=initial.filter((_,i)=>!usedBefore.includes(i)).concat(incoming);
  if(rs && incoming.length)rs.rnm=incoming;
  const gm=used.length?sum(used.map(i=>mrl[i])):1,win=base*gm;
  const keep=new Set<number>(),removed:Groups={};
  for(const [i,col] of cols.entries()) {
    let pos=i*5;
    for(const tile of col) {
      if(tile.key && winCells.has(pos)) {
        if(tile.kind===1) {
          tile.icon=0;tile.kind=2;
          for(const cell of before.groups[tile.key])keep.add(cell);
        } else removed[tile.key]=before.groups[tile.key];
      }
      pos+=tile.size;
    }
  }
  const after=inspect(cols);
  for(const k of Object.keys(removed)){delete after.groups[k];delete after.borders[k];}
  const remove=[...winCells].filter(i=>!keep.has(i));
  const scatter=before.cells.flat().filter(t=>t.icon===1).length;
  const triggered=!win&&scatter>=4, award=triggered?10+2*(scatter-4):0;
  requireRule(!free || !triggered,"尚缺免费再触发的次数与结算回包");
  const freeData=prev?.fs,remaining=free?(freeData.s??0)-Number(st===21):award;
  const nst=win?(free?22:4):remaining?21:1;
  const total=(prev?toMinor(prev.aw):0)+win, subtotal=(fall?toMinor(prev!.ssaw??0):0)+win;
  const debit=st===1?stake:0, nowpr=cols.map(col=>col.length);
  const out:PgStep={...c.flags,st,nst,cs:bet.coin_minor/100,ml:bet.level,tb:debit/100,tbb:debit/100,
    tw:win/100,np:(win-debit)/100,aw:total/100,ge:[nst===21?2:1,11],gwt:winTier(c,win,stake),
    nowpr,now:nowpr.reduce((a,b)=>a*b,1),orl:before.board,rl:after.board,esb:before.groups,ebb:before.borders,
    es:after.groups,eb:after.borders,morl:initial,mrl};
  if(win)Object.assign(out,wins,{ctw:win/100,twbm:base/100,gm,cwc:(fall?prev!.cwc??0:0)+1});
  if(win && st!==4)out.pcwc=1;
  if(subtotal)out.ssaw=subtotal/100;
  if(scatter)out.sc=scatter;
  if(used.length)out.mwp=used;
  if(remove.length)out.ptbr=remove;
  const discarded=nonempty(removed)??(!win && fall?prev!.estbr:undefined);
  if(discarded)out.estbr=discarded;
  if(st!==1)out.fstc=counts(prev,st);
  if(rs)out.rs=rs;
  if(free || triggered) {
    const paid=free?(toMinor(freeData.aw??0)+win)/100:0;
    out.fs={ts:free?freeData.ts:award,...(remaining?{s:remaining}:{}),...(paid?{aw:paid}:{})};
  }
  return out;
}
export function calculateCaptured(c:Rules,prev:PgStep|null,input:PgStep,bet:Bet){return step(c,prev,bet,input);}
export function generateRound(c:Rules,seed:string,bet:Bet){
  const rng=rngFor(seed);
  return runRound(prev=>step(c,prev,bet,undefined,rng));
}
