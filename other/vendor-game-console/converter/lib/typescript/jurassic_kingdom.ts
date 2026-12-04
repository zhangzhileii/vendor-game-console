import {counts, requireRule, rngFor, runRound, sum, toMinor, validateBasic, wayWins, winTier,
  type BasicRules, type Bet, type PgStep, type Random} from "./symbol_common.js";
export {toMinor};
export type {Bet,PgStep};
type Shape = [number,number,number,number];
type Tile = {icon:number; size:number; bt:number; ls:number; key?:string};
type Border = {fp?:number; lp:number; bt:number; ls:number};
type Groups = Record<string,number[]>;
type Frames = Record<string,Border>;
export interface Rules extends BasicRules {
  reels:Shape[][][][]; refills:Shape[][][]; silver_symbols:number[];
}
export function boardSize(_c:Rules) { return 36; }
export function validateRules(c:Rules) {
  validateBasic(c,"jurassic-grouped-ways","jurassic_kingdom");
  requireRule(c.reels.length===2 && c.reels.every(mode=>mode.length===6 && mode.every(pool=>
    pool.length && pool.every(col=>sum(col.map(b=>b[1]))===6))),"恐龙帝国缺普通或免费初盘");
  requireRule(c.refills.length===2 && c.refills.every(mode=>mode.length===6) &&
    c.silver_symbols.length && c.silver_symbols.every(n=>Number.isInteger(n)&&n>=2&&n<=12),"缺少掉落或银框替换资料");
}
function tile([icon,size,bt,ls]:Shape, key?:string):Tile {
  requireRule(Number.isInteger(icon) && icon>=0 && icon<=12 && Number.isInteger(size) && size>=1 && size<=4,
    "组合块尺寸或符号超出原版范围");
  if(size>1) requireRule(key && ((bt===2 && ls===1)||(bt===1 && (ls===1||ls===2))),"组合框类型未适配");
  return {icon,size,bt,ls,key};
}
function readCol(icons:number[],col:number,groups:Groups,frames:Frames):Tile[] {
  const tiles:Tile[]=[];
  for(let i=0;i<icons.length;) {
    const pos=col*6+i, entry=Object.entries(groups).find(([,v])=>v[0]===pos);
    if(!entry) {tiles.push(tile([icons[i++],1,0,0]));continue;}
    const [key,cells]=entry, f=frames[key];
    requireRule(f && (f.fp??0)===pos && f.lp===pos+cells.length-1 && cells.length>1 &&
      cells.every((v,j)=>v===pos+j && icons[i+j]===icons[i]),"组合格位置未能衔接");
    tiles.push(tile([icons[i],cells.length,f.bt,f.ls],key)); i+=cells.length;
  }
  return tiles;
}
function inspect(cols:Tile[][]) {
  const board:number[]=[], groups:Groups={}, frames:Frames={};
  const cells=cols.map(col=>{
    requireRule(sum(col.map(t=>t.size))===6,"每列必须六格");
    return col.map(t=>{
      const loc=Array.from({length:t.size},(_,i)=>board.length+i);
      board.push(...loc.map(()=>t.icon));
      if(t.key) {
        requireRule(!groups[t.key],"组合格编号重复");groups[t.key]=loc;
        frames[t.key]={...(loc[0]?{fp:loc[0]}:{}),lp:loc[loc.length-1],bt:t.bt,ls:t.ls};
      }
      return {icon:t.icon,cells:loc};
    });
  });
  return {board,groups,frames,cells};
}
function step(c:Rules,prev:PgStep|null,bet:Bet,capture?:PgStep,rng?:Random):PgStep {
  const st=prev?.nst??1, free=st===21||st===22, fall=st===4||st===22;
  let serial=fall ? Math.max(0,...Object.keys(prev!.esb??{}).map(Number)):0;
  const changes:Record<string,{os?:number;ns?:number}>={}, moved:Record<string,unknown>={};
  const incoming:number[][]=[], newKeys:number[][]=[];
  const gone=new Set<number>(fall?prev!.pr:[]);
  const cols=c.reels[Number(free)].map((pool,col)=>{
    if(!fall) return capture?readCol(capture.orl.slice(col*6,col*6+6),col,capture.esb??{},capture.ebb??{}):
      rng!.pick(pool).map(shape=>tile(shape,shape[1]>1?String(++serial):undefined));
    const last=prev!;
    const old=readCol(last.orl.slice(col*6,col*6+6),col,last.esb??{},last.ebb??{});
    const kept:Tile[]=[];
    let pos=col*6;
    for(const t of old) {
      if(!gone.has(pos)) {
        if(t.key && last.eb?.[t.key] && (last.eb[t.key].bt!==t.bt || last.eb[t.key].ls!==t.ls)) {
          const silver=t.ls===2;
          const next=silver?(capture?capture.rs?.esst?.[t.key]?.ns:rng!.pick(c.silver_symbols)):0;
          requireRule(!silver || Number.isInteger(next)&&next>=2&&next<=12,"银框缺少替换符号");
          changes[t.key]={os:t.icon,...(next?{ns:next}:{})};
          t.icon=next;t.ls=1;t.bt=silver?1:2;
        }
        kept.push(t);
      }
      pos+=t.size;
    }
    const holes=6-sum(kept.map(t=>t.size)), fresh:Tile[]=[];
    if(capture) {
      const symbols=capture.rs?.rns?.[col];requireRule(symbols?.length===holes,"补入格数与消除位置不符");
      fresh.push(...readCol(symbols,col,capture.esb??{},capture.ebb??{}));
    } else {
      let left=holes;
      while(left) {
        const options=c.refills[Number(free)][col].filter(shape=>shape[1]<=left);
        requireRule(options.length>0,"开发段没有能填充剩余格数的同列补位");
        const shape=rng!.pick(options);fresh.push(tile(shape,shape[1]>1?String(++serial):undefined));left-=shape[1];
      }
    }
    incoming.push(fresh.flatMap(t=>Array(t.size).fill(t.icon)));newKeys.push(fresh.flatMap(t=>t.key?[Number(t.key)]:[]));
    return fresh.concat(kept);
  });
  const before=inspect(cols);
  if(fall) for(const [key,op] of Object.entries((prev!.es??{}) as Groups)) {
    const np=before.groups[key];requireRule(np,"掉落后的保留块缺失");
    if(op[0]!==np[0])moved[key]={op,np};
  }
  const unit=bet.coin_minor*bet.level,stake=20*unit;
  const {fields,win:base}=wayWins(before.cells,[],c,unit);
  const {twp,...wins}=fields;
  const winCells=new Set<number>(Object.values(wins.wp??{}).flat()),protectedCells=new Set<number>();
  const lost:string[]=[];
  for(const col of cols) for(const t of col) {
    if(!t.key || !winCells.has(before.groups[t.key][0]))continue;
    if(t.bt===2) {lost.push(t.key);continue;}
    for(const j of before.groups[t.key])protectedCells.add(j);
    if(t.ls===2)t.ls=1;
    else {t.icon=0;t.bt=2;}
  }
  const after=inspect(cols);
  for(const key of lost){delete after.groups[key];delete after.frames[key];}
  const removed=[...winCells].filter(j=>!protectedCells.has(j));
  const mi=fall?Math.min(4,(prev!.mi??0)+1):0;
  const im=free?(prev!.fs.im??0)+Number(st===21 && (prev!.st===21||prev!.st===22)):0;
  const win=base*(1+mi+im),scatter=before.cells.flat().filter(t=>t.icon===1).length;
  const trigger=!win&&!free&&scatter>=4, extra=!win&&free?scatter:0;
  const total=free?prev!.fs.ts+extra:trigger?8+2*(scatter-4):0;
  const left=free?(prev!.fs.s??0)-Number(st===21)+extra:total;
  const nst=win?(free?22:4):left?21:1;
  const debit=st===1?stake:0,aw=(prev?toMinor(prev.aw):0)+win,subtotal=(fall?toMinor(prev!.ssaw??0):0)+win;
  const nowpr=cols.map(col=>col.length);
  const out:PgStep={...c.flags,st,nst,cs:bet.coin_minor/100,ml:bet.level,tb:debit/100,tbb:debit/100,tw:win/100,
    aw:aw/100,np:(win-debit)/100,ge:[st===21?2:1,11],gwt:winTier(c,win,stake),ma:[1,2,3,4,5],
    orl:before.board,rl:after.board,nowpr,now:nowpr.reduce((a,b)=>a*b,1)};
  if(Object.keys(before.groups).length)Object.assign(out,{esb:before.groups,ebb:before.frames});
  if(Object.keys(after.groups).length)Object.assign(out,{es:after.groups,eb:after.frames});
  if(win)Object.assign(out,wins,{lwa:base/100,ctw:win/100,cwc:(fall?prev!.cwc??0:0)+1});
  if(win && st!==4)out.pcwc=1;
  if(removed.length)out.pr=removed;
  if(scatter)out.sc=scatter;
  if(mi)out.mi=mi;
  if(subtotal)out.ssaw=subtotal/100;
  if(st!==1)out.fstc=counts(prev,st);
  if(fall)out.rs={rc:(prev!.rs?.rc??0)+1,rns:incoming,rnebk:newKeys,
    ...(Object.keys(changes).length?{esst:changes}:{}),...(Object.keys(moved).length?{espt:moved}:{})};
  if(trigger || free) {
    const won=free?toMinor(prev!.fs.aw??0)+win:0;
    out.fs={ts:total,...(left?{s:left}:{}),...(extra?{as:extra}:{}),...(im?{im}:{}),...(won?{aw:won/100}:{})};
  }
  return out;
}
export function calculateCaptured(c:Rules,prev:PgStep|null,input:PgStep,bet:Bet){return step(c,prev,bet,input);}
export function generateRound(c:Rules,seed:string,bet:Bet){
  const rng=rngFor(seed);return runRound(prev=>step(c,prev,bet,undefined,rng));
}
