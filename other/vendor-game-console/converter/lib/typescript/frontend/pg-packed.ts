/** 本地试玩服务复用项目已有的 PG 消息封装。表单仍由原有会话、下注与幂等校验处理。 */
import * as p from "../../../../other/shared/compat/runtime.js";
import * as wire from "../../../../other/shared/migrated/py/adapters/pg/protocol.js";

function gameSalt(gid:string) {
  if(!/^[1-9]\d{0,8}$/.test(gid)) throw Error("游戏编号无效");
  return [...gid].reduce((sum,digit)=>sum+Number(digit),0);
}
export function unpackLocal(bytes:Buffer,gid:string):{payload:Buffer;seed:number} {
  if(bytes.length<2 || bytes.length>16384) throw Error("本地二进制消息长度无效");
  const [raw,seed]=p.call(wire.unpack,[bytes,null,gameSalt(gid)]);
  return {payload:Buffer.from(raw),seed};
}
export function packLocal(payload:Buffer, seed:number,gid:string):Buffer {
  if(!payload.length || payload.length>=16384 || !Number.isInteger(seed) || seed<0 || seed>255)
    throw Error("本地二进制消息参数无效");
  return Buffer.from(p.call(wire.pack,[payload,seed,gameSalt(gid)]));
}
export function localGameInput(body:Buffer,gid:string,info:boolean,selection=false) {
  const {payload,seed}=unpackLocal(body,gid);
  let choice:number|null=null;
  const used=new Set<number>(), parts:Buffer[]=[];
  for(const [n,type,value] of p.call(wire.fields,[payload])) {
    if(used.has(n) || used.size>=12) throw Error("本地请求包含重复或多余字段");
    used.add(n);
    if(selection && n===41 && type===0 && Number.isInteger(value) && value>=2 && value<=6 && gid==="67") {choice=value; continue;}
    if (n===41) throw Error("该动作不接受此球员或选项");
    if(info && n===4 && type===2 && value.length<=4096) continue;
    if(info && ![1,2,3,12].includes(n)) throw Error("本地入场字段未适配");
    parts.push(Buffer.from(p.call(wire.field,[n,type,value])));
  }
  const decoded=p.plain(p.call(wire.decode_request,[Buffer.concat(parts)]));
  const form=new URLSearchParams();
  for(const [k,v] of Object.entries(decoded)) {
    if(!(typeof v==="string" || (typeof v==="number" && Number.isFinite(v)))) throw Error("本地下注字段无效");
    form.set(k,String(v));
  }
  if(selection) {if(choice===null)throw Error("选人请求缺少原选项"); form.set("ps",String(choice));}
  return {seed,body:Buffer.from(form.toString())};
}
