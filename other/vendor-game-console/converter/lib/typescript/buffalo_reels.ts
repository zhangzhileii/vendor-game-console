import {counts, requireRule, rngFor, runRound, toMinor, winTier, type BasicRules, type Bet, type PgStep} from "./symbol_common.js";
export {toMinor};
export type {Bet, PgStep};
type Blocks = Record<string,number[]>;
type Sizes = Record<string,number>;
interface Column {icons:number[]; groups:number[][]}
export interface Rules extends BasicRules { columns: Record<string,Column[][]>; display_factor:number }
interface Draw {original:number[]; blocks:Blocks; sizes:Sizes; special:number; reveal?:number[]; revealSymbol?:number}
export function boardSize(_c:Rules) {return 12;}
export function validateRules(c:Rules) {
  requireRule(c.family==="buffalo-infinity-reels" && c.base_bet===10 && c.display_factor>0,"美洲野牛规则不符");
  requireRule(Object.keys(c.paytable).length===10 && Array.from({length:10},(_,i)=>c.paytable[i+3]?.["3"]).every(n=>n>0),"十个原版符号倍率不完整");
  for (const st of [1,4,21,22]) {
    requireRule(c.columns[st]?.length===([1,21].includes(st)?3:1) && c.columns[st].every(pool=>pool.length &&
      pool.every(col=>col.icons.length===4 && col.icons.every(n=>Number.isInteger(n)&&n>=0&&n<=12))),
      "美洲野牛缺少原版阶段卷轴");
  }
}
function present<T>(values:Record<string,T>) {return Object.keys(values).length?values:null;}
function calculate(c:Rules, prev:PgStep|null, draw:Draw, bet:Bet):PgStep {
  const st=prev?.nst??1, free=st===21||st===22, expand=st===4||st===22;
  const offset=expand?prev!.rl.length:0;
  const original=expand?prev!.rl:draw.original;
  const board=expand?prev!.rl.concat(draw.original):draw.original.slice();
  requireRule(draw.original.length===(expand?4:12),"原始卷轴长度不符");
  const used=new Set<number>();
  for (const [k,cells] of Object.entries(draw.blocks)) {
    requireRule(cells.length>=2 && cells.length<=4 && Number.isInteger(draw.sizes[k]) && draw.sizes[k]>=cells.length &&
      cells.every((p,i)=>Number.isInteger(p)&&p===cells[0]+i&&p>=0&&p<board.length&&!used.has(p)&&Math.floor(p/4)===Math.floor(cells[0]/4)),
      "叠符范围或计数无效");
    for(const p of cells){used.add(p);board[p]=free?0:draw.special;}
  }
  const unit=bet.coin_minor*bet.level, stake=unit*c.base_bet, debit=st===1?stake:0;
  const gm=st===1 || st===21 && [1,4].includes(prev?.st??0)?1:(prev?.gm??1)+Number(expand);
  const wp:Blocks={}, scs:Sizes={}, sw:Record<string,number[]>={};
  const winners=new Set<number>(); let base=0;
  for (let id=3;id<=12;id++) {
    const hits:number[]=[];
    for (let i=0;i<board.length;i+=4) {
      const start=hits.length;
      for(let j=i;j<i+4;j++) if(board[j]===0||board[j]===id) hits.push(j);
      if(start===hits.length)break;
    }
    if(!hits.length || hits[hits.length-1]<8)continue;
    wp[id]=hits;
    hits.forEach(p=>winners.add(p));
    const extra=Object.entries(draw.blocks).reduce((n,[k,cells])=>
      n+(cells.every(p=>hits.includes(p))?draw.sizes[k]-cells.length:0),0);
    scs[id]=hits.length+extra;
    const rate=c.paytable[id]["3"], win=scs[id]*unit*rate;
    sw[id]=[rate*c.display_factor,win/100];base+=win;
  }
  const cells=[...winners].sort((a,b)=>a-b);
  const ix=board.slice(-4).includes(1)||cells.some(p=>p>=board.length-4);
  const win=ix?0:base*gm, sc=board.filter(s=>s===1).length;
  const award=!ix&&sc>=3?10+2*(sc-3):0;
  const remain=(prev?.fs?.s??0)-Number(st===21)+award;
  const nst=ix?(free?22:4):remain>0?21:1;
  const fs=free||award?{s:remain,ts:(prev?.fs?.ts??0)+award,as:free?award:0,
    aw:free?(toMinor(prev!.fs.aw)+win)/100:0,rc:st===22?prev!.fs.rc+1:0}:null;
  const bwp:Blocks={},bwsc:Sizes={},lrs:Blocks={};
  for(const [k,positions] of Object.entries(draw.blocks)) if(positions.every(p=>winners.has(p))) {
    bwp[k]=positions;bwsc[k]=draw.sizes[k];
  }
  for(const col of new Set(Object.values(bwp).map(a=>Math.floor(a[0]/4)))) {
    const symbols:number[]=[];
    for(let j=col*4;j<col*4+4;) {
      const block=Object.entries(bwp).find(([,v])=>v[0]===j);
      symbols.push(...Array(block?bwsc[block[0]]:1).fill(board[j]));j+=block?block[1].length:1;
    }
    lrs[col]=symbols;
  }
  const priorBase=prev?toMinor(prev.acw):0;
  const result:PgStep={...c.flags,st,nst,cs:bet.coin_minor/100,ml:bet.level,rl:board,orl:original,
    s:draw.special,sc,gm,ix,imw:false,it:false,es:present(draw.blocks),bsc:present(draw.sizes),
    wp:present(wp),lw:null,rwsp:null,fs,fstc:counts(prev,st),
    tb:debit/100,tbb:debit/100,np:(win-debit)/100,tw:win/100,twbm:ix?0:base/100,
    ctw:(ix||!base?base-priorBase:base*(gm-1))/100,acw:(base||!free?base:priorBase)/100,
    aw:(toMinor(prev?.aw??0)+win)/100,ssaw:win/100,cwc:Number(win>0),pcwc:Number(free&&win>0),
    gwt:winTier(c,win,stake),ge:[nst===21?2:present(bwp)?3:1,11]};
  if(cells.length)Object.assign(result,{wpl:cells,scs,...(!ix?{sw}:{})});
  if(present(bwp))Object.assign(result,{bwp,bwsc,lrs});
  if(expand) {
    const ewp:Blocks={},nb:Blocks={},ebwp:Blocks={},ebwsc:Sizes={};
    for(const [key,a] of Object.entries(wp)){const tail=a.filter(n=>n>=offset);if(tail.length)ewp[key]=tail;}
    for(const [k,a] of Object.entries(draw.blocks))if(a[0]>=offset){nb[k]=a;if(bwp[k]){ebwp[k]=a;ebwsc[k]=bwsc[k];}}
    const last=board.slice(-4);
    result.rs={ecrl:last,oecrl:draw.original,sr:draw.revealSymbol??Number(Object.keys(prev!.wp??{})[0]??3),
      ...(draw.reveal?.length?{pr:draw.reveal}:{}),...(present(ewp)?{ewp}:{}),
      ...(present(nb)?{nes:nb}:{}),...(present(ebwp)?{ebwp,ebwsc}:{})};
  }
  return result;
}
export function calculateCaptured(c:Rules,prev:PgStep|null,step:PgStep,bet:Bet) {
  return calculate(c,prev,{original:step.rs?.oecrl??step.orl,blocks:step.es??{},sizes:step.bsc??{},
    special:prev?.s??step.s,reveal:step.rs?.pr,revealSymbol:step.rs?.sr},bet);
}
export function generateRound(c:Rules,seed:string,bet:Bet) {
  const rng=rngFor(seed);
  return runRound(prev=>{
    const st=prev?.nst??1, expand=st===4||st===22;
    const blocks:Blocks={...(expand?prev?.es:{})},sizes:Sizes={...(expand?prev?.bsc:{})};
    const original:number[]=[], offset=expand?prev!.rl.length:0;
    for(const pool of c.columns[st]) {
      const col=rng.pick(pool), start=offset+original.length;
      original.push(...col.icons);
      for(const [p,n,count] of col.groups) {
        const k=String(Math.max(0,...Object.keys(blocks).map(Number))+1);
        blocks[k]=Array.from({length:n},(_,i)=>start+p+i);sizes[k]=count;
      }
    }
    return calculate(c,prev,{original,blocks,sizes,special:prev?.s??(3+rng.index(10))},bet);
  });
}
