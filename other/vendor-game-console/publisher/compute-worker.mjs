// 每个游戏和发布版本独占一个进程。认证密钥只从私有文件读取。
import { registerHooks } from "node:module";
import { pathToFileURL } from "node:url";
import { existsSync, readFileSync, writeFileSync, renameSync } from "node:fs";
import { resolve, join, sep } from "node:path";
import { randomUUID } from "node:crypto";

const [product, state, attempt] = process.argv.slice(2);
const config = JSON.parse(readFileSync(join(state,"compute-launch.json"),"utf8"));
if (config.attempt!==attempt || config.cwd!==product || process.env.GTT_GAME_RELEASE!==config.release) {
  throw new Error("计算服务启动记录、实例发布版本或目录已经发生变化");
}
const root=pathToFileURL(product+sep);
registerHooks({resolve(spec,context,next){
  if (context.parentURL?.startsWith(root.href)) {
    const shared=spec.match(/^(?:\.\.\/)+other\/shared\/(.+)\.js$/);
    if (shared) {
      const name=shared[1];
      const file=/^(compat|migrated)\//.test(name)?name:"shared/"+name;
      return {shortCircuit:true,url:new URL("backend/runtime/"+file+".js",root).href};
    }
    if (spec.startsWith(".") && spec.endsWith(".js") && context.parentURL.endsWith(".ts")) {
      const ts=new URL(spec.slice(0,-3)+".ts",context.parentURL);
      if (existsSync(ts)) return {shortCircuit:true,url:ts.href};
    }
  }
  return next(spec,context);
}});

const key=readFileSync(join(state,"compute.key"),"utf8").trim();
const {computeServer}=await import(new URL("backend/runtime/services/compute.js",root));
const server=computeServer(config.code,resolve(product,"instance/config",config.code+".json"),key,{release:config.release});
await new Promise((ok,fail)=>{server.once("error",fail);server.listen(config.port,"127.0.0.1",ok);});
try {
  const record={attempt,pid:process.pid,cwd:process.cwd(),port:server.address().port,readyAt:new Date().toISOString()};
  const pending=join(state,".compute-ready-"+randomUUID());
  writeFileSync(pending,JSON.stringify(record),{mode:0o600,flag:"wx"});
  renameSync(pending,join(state,"compute-ready-"+attempt+".json"));
} catch (error) {
  server.close();
  throw error;
}
