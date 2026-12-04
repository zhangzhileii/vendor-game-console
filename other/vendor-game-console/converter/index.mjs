import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, writeFileSync, unlinkSync } from "node:fs";
import { randomUUID } from "node:crypto";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createInterface } from "node:readline";

const runner = fileURLToPath(new URL("./run.py",import.meta.url));
const environment = fileURLToPath(new URL(process.platform==="win32"
  ? "../.venv/Scripts/python.exe" : "../.venv/bin/python",import.meta.url));

export function updateProduct(action,root,payload){
  const executable=existsSync(environment)?environment:process.platform==="win32"?"python":"python3";
  const result=spawnSync(executable,["-B","-X","utf8",fileURLToPath(new URL("./product_store.py",import.meta.url)),action,root],
    {input:JSON.stringify(payload),encoding:"utf8",windowsHide:true});
  if(result.error || result.status!==0) throw result.error || Error(result.stderr.trim() || "成品合并未完成");
  return result.stdout.trim()?JSON.parse(result.stdout):null;
}

export function convertGame({deferMerge=false,game, archiveDir, completedDir, archiveRevision, onProgress, signal, workDir, jobId, interactive=false, skipped=[]}) {
  return new Promise((resolve,reject) => {
    const args = ["-B","-X","utf8",runner,"--source",archiveDir,"--output",completedDir,"--game",game.id];
    if (deferMerge) args.push('--stage-only');
    if (archiveRevision) args.push("--revision",archiveRevision);
    if (workDir) args.push("--work",workDir);
    if (jobId) args.push("--job",jobId);
    let skipFile;
    if(interactive){
      mkdirSync(workDir,{recursive:true});
      skipFile=join(workDir,'skip-'+randomUUID()+'.json');
      writeFileSync(skipFile,JSON.stringify(skipped.map(item=>item.id)),{flag:'wx'});
      args.push('--interactive','--skip-file',skipFile);
    }
    const executable = existsSync(environment)?environment:process.platform==="win32"?"python":"python3";
    const child = spawn(executable,args,{stdio:["ignore","pipe","pipe"],windowsHide:true,signal});
    let result, tail="";
    const lines = createInterface({input:child.stdout});
    lines.on("line", line => {
      let event;
      try {event=JSON.parse(line);} catch {return;}
      if (event.type==="progress") onProgress?.(event.progress,event.message,event.checks,event.verification_stage,event.phase,event.detail);
      if (event.type==="result") result=event;
    });
    child.stderr.setEncoding("utf8").on("data",chunk => {tail=(tail+chunk).slice(-1500);});
    child.once("error",reject);
    child.once("close",code => {
      if(skipFile) { try { unlinkSync(skipFile); } catch { /* 遗留文件不参与后续决策。 */ } }
      if (code===0 && result?.success && result.output) return resolve(result);
      const issue = new Error(result?.message || "转换子进程退出，请检查 Python 运行环境。"+tail);
      if (['needs_capture','needs_adapter','failed'].includes(result?.failure_kind)) issue.failureKind=result.failure_kind;
      if (result?.checks) issue.checks=result.checks;
      if(result?.verification_stage)issue.verification_stage=result.verification_stage;
      if(result?.decision)issue.decision=result.decision;
      if (result?.report) issue.report=result.report;
      reject(issue);
    });
  });
}
