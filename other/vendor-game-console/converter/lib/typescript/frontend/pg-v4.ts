/** PG v4 客户端通信。游戏专属字段由同一版本客户端的消息声明提供。 */
type Scalar = { id: number; type: string; keyType?: string; rule?: string };
type Schema = Record<string, { fields: Record<string, Scalar> }>;
const intTypes = new Set(["int32", "uint32", "uint64", "int64", "bool"]);
const check = (ok: unknown, reason: string) => { if (!ok) throw Error(reason); };
const wireOf = (type: string) => intTypes.has(type) ? 0 : type === "double" ? 1 : 2;
function varint(number: number | bigint) {
  let value = BigInt.asUintN(64,BigInt(number));
  const bytes: number[] = [];
  while (value >= BigInt(128)) { bytes.push(Number(value & BigInt(127)) | 128); value >>= BigInt(7); }
  return Buffer.from([...bytes, Number(value)]);
}
function field(tag: number, wire: number, data: Buffer) {
  return Buffer.concat([varint(tag*8+wire), ...(wire === 2 ? [varint(data.length)] : []), data]);
}
function encodeMessage(value: Record<string,any>, schema: Schema, name: string, depth = 0): Buffer {
  check(depth <= 12 && schema[name] && value && typeof value === "object", "v4 消息结构不明");
  function scalar(kind: string, v: any): Buffer {
    if (kind === "string") return Buffer.from(v, "utf8");
    if (kind === "bytes") return Buffer.isBuffer(v) ? v : Buffer.from(v instanceof Uint8Array ? v : JSON.stringify(v));
    if (kind === "double") { check(Number.isFinite(v), "v4 金额无效"); const b=Buffer.alloc(8); b.writeDoubleLE(v); return b; }
    if (intTypes.has(kind)) { check(typeof v === "boolean" || Number.isSafeInteger(v), "v4 数值超出精确整数范围"); return varint(Number(v)); }
    return encodeMessage(Object.hasOwn(schema[kind]?.fields ?? {}, "__value") ? {__value:v} : v, schema, kind, depth+1);
  }
  const out: Buffer[] = [];
  for (const [key,spec] of Object.entries(schema[name].fields)) {
    let v = value[key]; if (v == null) continue;
    const w = wireOf(spec.type);
    if (key === "rwsp" && spec.type === "string" && typeof v !== "string") v = JSON.stringify(v);
    if (spec.keyType) {
      for (const [k,item] of Object.entries(v)) {
        const mapKey = spec.keyType === "string" ? k : Number(k);
        const entry = Buffer.concat([field(1,wireOf(spec.keyType),scalar(spec.keyType,mapKey)), field(2,w,scalar(spec.type,item))]);
        out.push(field(spec.id,2,entry));
      }
    } else if (spec.rule === "repeated") {
      check(Array.isArray(v), "v4 重复字段无效");
      if (w <= 1) { if (v.length) out.push(field(spec.id,2,Buffer.concat(v.map((item:any)=>scalar(spec.type,item))))); }
      else for (const item of v) out.push(field(spec.id,w,scalar(spec.type,item)));
    } else out.push(field(spec.id,w,scalar(spec.type,v)));
  }
  return Buffer.concat(out);
}
export function encodeV4Reply(dt: Record<string,any>, schema: Schema, info: boolean): Buffer {
  const tx = encodeMessage(info ? dt.ls.si : dt.si, schema, "Spin");
  return info ? Buffer.concat([tx,field(900,2,encodeMessage(dt,schema,"GameInfo"))]) : tx;
}

function readVar(raw:Buffer, cursor:{pos:number}):bigint {
  let n=BigInt(0);
  for(let i=0;i<10 && cursor.pos<raw.length;i++){
    const b=raw[cursor.pos++];
    check(i!==9||b<2,"v4 整数越界");
    n|=BigInt(b&127)<<BigInt(i*7);
    if(b<128)return n;
  }
  throw Error("v4 整数截断");
}
type Item={tag:number; wire:number; bytes:Buffer};
function items(raw:Buffer):Item[] {
  const cursor={pos:0}, out:Item[]=[];
  while(cursor.pos<raw.length){
    const header=Number(readVar(raw,cursor)),tag=Math.floor(header/8),wire=header%8;
    check(tag>0 && [0,1,2,5].includes(wire),"v4 字段标记无效");
    const size=wire===2?Number(readVar(raw,cursor)):wire===1?8:wire===5?4:0;
    const start=cursor.pos;
    if(wire===0) readVar(raw,cursor); else cursor.pos+=size;
    check(cursor.pos<=raw.length,"v4 字段截断");
    out.push({tag,wire,bytes:raw.subarray(start,cursor.pos)});
  }
  return out;
}
function decodeMessage(parts:Item[], schema:Schema, name:string, depth=0):Record<string,any>{
  check(depth<=12 && schema[name],"v4 类型未登记");
  const specs=new Map(Object.entries(schema[name].fields).map(([name,spec])=>[spec.id,{name,spec}]));
  const out:Record<string,any>={};
  function scalar(type:string,bytes:Buffer):any {
    if(intTypes.has(type)){
      const n=readVar(bytes,{pos:0});
      if(type==="bool")return n!==BigInt(0);
      const value=Number(type.startsWith("int")?BigInt.asIntN(type.endsWith("32")?32:64,n):n);
      check(Number.isSafeInteger(value),"v4 整数超出可核对范围");return value;
    }
    if(type==="double")return bytes.readDoubleLE();
    if(type==="string")return bytes.toString("utf8");
    if(type==="bytes")return bytes.length ? JSON.parse(bytes.toString("utf8")) : null;
    const child=decodeMessage(items(bytes),schema,type,depth+1);
    const wrap=schema[type].fields.__value;
    return wrap ? (child.__value ?? (wrap.rule==="repeated"?[]:0)) : child;
  }
  for(const {tag,wire,bytes} of parts){
    const descriptor=specs.get(tag);if(!descriptor)throw Error("v4 消息缺少字段声明 "+name+"."+tag);
    const {name:key,spec}=descriptor;
    if(spec.keyType){
      check(wire===2,"v4 映射格式错误");
      const fields=items(bytes),k=fields.find(f=>f.tag===1),v=fields.find(f=>f.tag===2);
      const map=out[key]??(out[key]={});
      const index=String(k?scalar(spec.keyType,k.bytes):0);
      check(!Object.hasOwn(map,index) && index!=="__proto__","v4 映射键重复或无效");
      map[index]=v?scalar(spec.type,v.bytes):0;
    }else if(spec.rule==="repeated"){
      const a=out[key]??(out[key]=[]);
      if(wire===2 && wireOf(spec.type)<=1){
        const c={pos:0};
        while(c.pos<bytes.length){const start=c.pos;if(spec.type==="double")c.pos+=8;else readVar(bytes,c);
          check(c.pos<=bytes.length,"v4 重复字段截断");a.push(scalar(spec.type,bytes.subarray(start,c.pos)));}
      }else{check(wire===wireOf(spec.type),"v4 重复字段类型不匹配");a.push(scalar(spec.type,bytes));}
    }else{check(wire===wireOf(spec.type),"v4 字段类型不匹配");out[key]=scalar(spec.type,bytes);}
  }
  return out;
}
export function decodeV4Reply(raw:Buffer,schema:Schema,info:boolean):Record<string,any>{
  check(raw.length>0 && raw.length<=16384,"v4 正文大小无效");
  const fields=items(raw), configs=fields.filter(f=>f.tag===900);
  check(configs.length===(info?1:0),"v4 响应与接口不匹配");
  const si=decodeMessage(fields.filter(f=>f.tag!==900),schema,"Spin");
  for(const key of ["tb","tbb","tw","aw","np","bl","blab","blb"])if(si[key]==null)si[key]=0;
  if(typeof si.rwsp==="string")si.rwsp=si.rwsp ? JSON.parse(si.rwsp) : null;
  return info?{...decodeMessage(items(configs[0].bytes),schema,"GameInfo"),ls:{si}}:{si};
}
