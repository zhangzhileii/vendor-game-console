import { spawn, execFile } from "node:child_process";
import { promisify, isDeepStrictEqual } from "node:util";
import { readFile, writeFile, mkdir, rename, open, realpath } from "node:fs/promises";
import { randomBytes, randomUUID } from "node:crypto";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { setTimeout as delay } from "node:timers/promises";
import { DatabaseSync } from "node:sqlite";

const execute=promisify(execFile);
const worker=fileURLToPath(new URL("./compute-worker.mjs",import.meta.url));
const timeout=45000;

async function readJSON(path) {
  try {return JSON.parse(await readFile(path,"utf8"));}
  catch (error) {if (error.code==="ENOENT") return null;throw error;}
}

async function save(path,value) {
  const temporary=path+"."+randomUUID()+".tmp";
  await writeFile(temporary,JSON.stringify(value,null,2)+"\n",{flag:"wx",mode:0o600});
  await rename(temporary,path);
}

async function identity(pid,expectedWorker,attempt) {
  if (!Number.isSafeInteger(pid) || pid<=0) return null;
  if (process.platform==="win32") {
    const command="$p=Get-CimInstance Win32_Process -Filter 'ProcessId="+pid+
      "'; if($p){[Console]::OutputEncoding=[Text.Encoding]::UTF8; @{created=$p.CreationDate.ToUniversalTime().ToString('o'); command=$p.CommandLine} | ConvertTo-Json -Compress}";
    const {stdout}=await execute("powershell.exe",["-NoProfile","-NonInteractive","-Command",command],{windowsHide:true,timeout:12000});
    if (!stdout.trim()) return null;
    const info=JSON.parse(stdout.replace(/^\uFEFF/,""));
    return info.command?.toLowerCase().includes(expectedWorker.toLowerCase()) && info.command.includes(attempt) ? info.created : null;
  }
  if (process.platform==="linux") {
    try {
      const [cmd,stats]=await Promise.all([readFile("/proc/"+pid+"/cmdline","utf8"),readFile("/proc/"+pid+"/stat","utf8")]);
      return cmd.split("\0").includes(expectedWorker) && cmd.split("\0").includes(attempt) ? "linux:"+stats.slice(stats.lastIndexOf(")")+2).split(" ")[19] : null;
    } catch (error) {if (error.code==="ENOENT") return null;throw error;}
  }
  throw new Error("当前自动管理计算服务支持 Windows 和 Linux");
}

async function lock(db,signal) {
  const end=Date.now()+timeout;
  for (;;) {
    signal?.throwIfAborted();
    try {db.exec("BEGIN IMMEDIATE");return;}
    catch (error) {
      if (error.errcode!==5 && !String(error.message).includes("locked")) throw error;
      if (Date.now()>=end) throw new Error("另一项发布仍在处理相同的计算版本");
      await delay(250,undefined,{signal});
    }
  }
}

async function describe(record,key,rules,signal) {
  const deadline=AbortSignal.timeout(5000);
  const url="http://127.0.0.1:"+record.port;
  const health=await fetch(url+"/health",{redirect:"error",signal:signal?AbortSignal.any([signal,deadline]):deadline});
  if (health.status!==401) throw new Error("原计算服务端口没有执行 GTT 认证");
  const response=await fetch(url+"/v1/describe",{method:"POST",redirect:"error",headers:{
    "content-type":"application/json",authorization:"Bearer "+key},body:"{}",signal:signal?AbortSignal.any([signal,deadline]):deadline});
  if (!response.ok) throw new Error("已有计算实例的身份认证失败");
  const {data}=await response.json();
  if (data?.game_id!==record.code || data.release!==record.release || data.version!==rules.version ||
      data.client_contract!==record.code+":original-v1" || data.state_contract!==record.code+":state-v1" ||
      !isDeepStrictEqual(data.config,rules)) throw new Error("已有计算实例的身份、版本或规则与本次成品不一致");
  return {serviceOrigin:url,serviceSecret:key,serviceRelease:record.release};
}

function minimalEnvironment() {
  const out={};
  for (const k of ["SystemRoot","WINDIR","PATH","Path","TMP","TEMP","TMPDIR","LANG","LC_ALL"]) {
    if (process.env[k]) out[k]=process.env[k];
  }
  return out;
}

async function waitReady(state,launch,signal,child) {
  const end=new Date(launch.startedAt).getTime()+timeout;
  const path=join(state,"compute-ready-"+launch.attempt+".json");
  for (;;) {
    signal?.throwIfAborted();
    const ready=await readJSON(path);
    if (ready) {
      if (ready.attempt!==launch.attempt || ready.cwd!==launch.cwd || !Number.isSafeInteger(ready.port) ||
          ready.port<1 || ready.port>65535 || launch.pid && ready.pid!==launch.pid)
        throw new Error("计算服务就绪记录与本次发布不匹配");
      return ready;
    }
    if (child && child.exitCode!==null || Date.now()>=end) return null;
    await delay(150,undefined,{signal});
  }
}

export async function provisionCompute({environment,productDir,manifest,stateDir,componentVersion,signal}) {
  const state=resolve(stateDir),product=await realpath(productDir);
  await mkdir(state,{recursive:true,mode:0o700});
  if (await realpath(state)!==state) throw new Error("计算服务状态目录不能经过目录链接");
  const code=manifest.game_code;
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(code) || !/^[a-f0-9]{64}$/.test(manifest.source_sha256))
    throw new Error("计算服务缺少有效的游戏代码或成品摘要");
  const release=componentVersion||"fp-"+manifest.source_sha256;
  const service=await readJSON(join(product,"instance/service.json"));
  const rules=await readJSON(join(product,"instance/config",code+".json"));
  if (service?.id!==code || rules?.game_id!==code) throw new Error("成品配置中的计算服务身份不一致");
  const receiptFile=join(state,"compute.json"),launchFile=join(state,"compute-launch.json"),keyFile=join(state,"compute.key");
  const db=new DatabaseSync(join(state,"compute-lock.sqlite"),{timeout:0});
  try {
    await lock(db,signal);
    const old=await readJSON(receiptFile), pending=await readJSON(launchFile);
    for (const entry of [old,pending].filter(Boolean)) {
      if (entry.code!==code || entry.sourceSha256!==manifest.source_sha256 || entry.release!==release ||
          entry.cwd!==product || !/^[a-f0-9-]{36}$/.test(entry.attempt) || entry.worker!==worker)
        throw new Error("此私有状态目录已绑定其他游戏、版本或工作目录");
    }
    let key;
    try {key=(await readFile(keyFile,"utf8")).trim();}
    catch(error) {
      if (error.code!=="ENOENT" || old || pending) throw new Error("发布版本的私有密钥不可读，已保留已有实例");
      key=randomBytes(48).toString("hex");
      await writeFile(keyFile,key+"\n",{flag:"wx",mode:0o600});
    }
    if (key.length<32 || key.length>512) throw new Error("当前发布版本的认证密钥无效");
    if (old) {
      const created=await identity(old.pid,worker,old.attempt);
      if (created && created===old.processCreated) return await describe(old,key,rules,signal);
    }
    async function adopt(launch,ready) {
      const created=await identity(ready.pid,worker,ready.attempt);
      if (!created) throw new Error("无法核实计算进程的工作路径、启动参数和创建时间");
      const receipt={...launch,pid:ready.pid,port:ready.port,readyAt:ready.readyAt,processCreated:created};
      const bound=await describe(receipt,key,rules,signal);
      await save(receiptFile,receipt);
      return bound;
    }
    if (pending && pending.attempt!==old?.attempt) {
      const alive=pending.pid && await identity(pending.pid,worker,pending.attempt);
      const ready=(!pending.pid || alive) && await waitReady(state,pending,signal);
      if (ready && await identity(ready.pid,worker,ready.attempt)) return await adopt(pending,ready);
      if (alive && await identity(pending.pid,worker,pending.attempt)) throw new Error("已启动的现有实例尚未就绪，已保留进程");
    }
    const attempt=randomUUID(),args=[worker,product,state,attempt];
    const launch={code,release,sourceSha256:manifest.source_sha256,attempt,cwd:product,worker,executable:process.execPath,
      args,startedAt:new Date().toISOString(),port:old?.port||0,owner:"GTT 发布："+(environment?.label||environment?.name||"本机"),
      ...(process.env.CODEX_THREAD_ID?{chat:process.env.CODEX_THREAD_ID}:{})};
    await save(launchFile,launch);
    const log=await open(join(state,"compute.log"),"a",0o600);
    let child;
    try {
      child=spawn(process.execPath,args,{cwd:product,env:{...minimalEnvironment(),GTT_GAME_RELEASE:release},windowsHide:true,detached:true,stdio:["ignore",log.fd,log.fd]});
      await new Promise((ok,fail)=>{child.once("spawn",ok);child.once("error",fail);});
      child.unref();
    } finally {await log.close();}
    launch.pid=child.pid;
    await save(launchFile,launch);
    const ready=await waitReady(state,launch,signal,child);
    if (!ready) throw new Error("计算实例启动未就绪，请检查此版本的 compute.log；已登记的端口将保留");
    return await adopt(launch,ready);
  } finally {
    if (db.isTransaction) db.exec("COMMIT");
    db.close();
  }
}
