import { registerHooks } from "node:module";
import { randomBytes } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { resolve } from "node:path";
import assert from "node:assert/strict";
import {execFile} from "node:child_process";
import {promisify} from "node:util";

const root = new URL("./", import.meta.url);
const local = path => fileURLToPath(new URL(path, root));
const read = path => JSON.parse(readFileSync(local(path), "utf8"));
const profile = read("instance/service.json");
const code = profile.id;
const moduleName = code.replaceAll("-", "_");
const configPath = local("instance/config/" + code + ".json");

// GTT 源码按平台目录引用公共模块；独立运行时解析到随成品交付的同版模块。
registerHooks({ resolve(spec, ctx, next) {
  if (ctx.parentURL?.startsWith(root.href)) {
    const shared = spec.match(/^(?:\.\.\/)+other\/shared\/(.+)\.js$/);
    if (shared) {
      const name = shared[1];
      const path = /^(compat|migrated)\//.test(name) ? name : "shared/" + name;
      return {shortCircuit:true,url:new URL("backend/runtime/" + path + ".js",root).href};
    }
    if (spec.startsWith(".") && spec.endsWith(".js") && ctx.parentURL.endsWith(".ts")) {
      const ts = new URL(spec.slice(0,-3) + ".ts",ctx.parentURL);
      if (existsSync(ts)) return {shortCircuit:true,url:ts.href};
    }
  }
  return next(spec,ctx);
}});

const { computeServer } = await import("./backend/runtime/services/compute.js");
const { server, body } = await import("./backend/runtime/shared/http.js");
const { dispatch } = await import("./backend/runtime/services/local.js");
const p = await import("./backend/runtime/compat/runtime.js");
const { clientProtocol } = await import("./backend/fixtures/client-protocol.ts");
const address = async (service, port) => {
  await new Promise((ok,fail) => { service.once("error",fail); service.listen(port,"127.0.0.1",ok); });
  return "http://127.0.0.1:" + service.address().port;
};
const stop = async service => {
  if (!service.listening) return;
  service.closeAllConnections();
  await new Promise(ok => service.close(ok));
};

async function demo(database) {
  const { build_server } = await import("./backend/services/" + moduleName + "_demo.ts");
  const app = p.call(build_server,[0,database,configPath]);
  return server(async (req,res) => dispatch(app,req,res,await body(req,1024*1024)));
}

async function verify(database) {
  const secret = randomBytes(32).toString("hex");
  const compute = computeServer(code,configPath,secret);
  let player;
  try {
    const base = await address(compute,0);
    const rpc = async (path,data) => {
      const result = await fetch(base+path,{method:data?"POST":"GET",headers:{authorization:"Bearer "+secret,
        "Content-Type":"application/json"},body:data?JSON.stringify(data):undefined});
      assert.equal(result.status,200, "计算接口 " + path + " 返回 " + result.status);
      return (await result.json()).data;
    };
    assert.equal((await fetch(base+"/health")).status,401);
    await rpc("/health");
    const description = await rpc("/v1/describe",{});
    assert.equal(description.game_id,code);
    const initial = await rpc("/v1/initial",{});
    const evidence = read("docs/逐局验收.json").typescript;
    const seed = evidence.examples?.winning?.seed ?? "local-service-interface-test";
    const step = await rpc("/v1/step",{state:initial,bet:initial.bet,seed,operation_id:"1"});
    assert.ok(Number.isSafeInteger(step.debit_minor) && Number.isSafeInteger(step.credit_minor));
    player = await demo(database);
    const site = await address(player,0);
    const launch = await fetch(site,{redirect:"manual"});
    assert.equal(launch.status,302,"原版入口未返回玩家会话");
    const entry = new URL(launch.headers.get("location"), site);
    const token = entry.searchParams.get("ops");
    assert.ok(token && entry.pathname === clientProtocol.entry);
    const html = await fetch(entry);
    assert.equal(html.status,200);
    assert.ok((await html.text()).includes("local-bootstrap.js"),"玩家入口未加载本地协议桥接");
    const packed=clientProtocol.binaryTransport==="packed" ? await import("./backend/fixtures/pg-packed.ts") : null;
    const wire=packed ? await import("./backend/runtime/migrated/py/adapters/pg/protocol.js") : null;
    const post = async (path, fields, binary=false) => {
      let body=new URLSearchParams({atk:token,...fields}), seed;
      if(binary && packed){
        seed=randomBytes(1)[0];
        const raw=[p.call(wire.text_field,[1,token]),p.call(wire.field,[2,0,2]),p.call(wire.field,[3,0,1])];
        if(path===clientProtocol.spinPath) raw.push(p.call(wire.text_field,[5,fields.id]),p.call(wire.text_field,[12,"0_C"]),
          p.call(wire.double_field,[21,Number(fields.cs)]),p.call(wire.field,[22,0,Number(fields.ml)]));
        body=packed.packLocal(Buffer.concat(raw),seed,clientProtocol.gid);
      }
      const result = await fetch(site+path,{method:"POST",headers:{"X-Local-Game-Session":token},body});
      assert.equal(result.status,200, "原版接口 " +path+" 返回 "+result.status);
      if (binary && clientProtocol.binarySchema) {
        const {decodeV4Reply} = await import("./backend/fixtures/pg-v4.ts");
        const bytes=Buffer.from(await result.arrayBuffer());
        const reply=packed ? packed.unpackLocal(bytes,clientProtocol.gid) : {payload:bytes};
        if(packed) assert.equal(reply.seed,seed);
        return decodeV4Reply(reply.payload,clientProtocol.binarySchema,path===clientProtocol.infoPath);
      }
      const response = await result.json();
      assert.equal(response.err,null);
      return response.dt;
    };
    await post(clientProtocol.authPaths[0],{});
    const info = await post(clientProtocol.infoPath,{},true);
    const opening = info.ls.si;
    const spin = await post(clientProtocol.spinPath,{id:String(opening.sid),cs:String(opening.cs),ml:String(opening.ml)},true);
    const si = spin.si;
    assert.equal(Math.round(100*si.bl), Math.round(100*opening.bl)-Math.round(100*si.tb)+Math.round(100*si.tw));
    if (process.argv.includes("--report-progress")) process.stderr.write("FP_CHECK:service-api\n");
    let clientBrowser={status:"pending",reason:"尚未执行原版界面试玩。"};
    // 只读核对现有验收流程已经产生的记录，不发起额外 Spin。
    const prefix="/web-api/game-proxy/v2/";
    const history={checks:{},missing:[]};
    try {
      const summary=(await post(prefix+"BetSummary/Get",{})).bs;
      const list=(await post(prefix+"BetHistory/Get",{bn:"1",rc:"1"})).bh;
      // 本次独立玩家的首个步骤可能正在连消，必须仍能读到。
      assert.equal(summary.bc,1);
      assert.equal(summary.btba,si.tb);
      assert.equal(summary.btwa,si.tw);
      assert.equal(Math.round(summary.btwla*100),Math.round(si.tw*100)-Math.round(si.tb*100));
      history.checks.summary="passed";
      assert.equal(list.length,1);
      assert.equal(list[0].tid,String(si.psid));
      assert.equal(list[0].bd[0].tid,String(si.sid));
      assert.equal(list[0].gtwa,si.tw);
      assert.equal(list[0].gtba,si.tb);
      history.checks.list="passed";
      assert.deepEqual((await post(prefix+"BetHistory/Get",{bn:"2",rc:"1"})).bh,[]);
      history.checks.last_page="passed";
      const at=String(list[0].bt);
      assert.equal((await post(prefix+"BetSummary/Get",{dtf:at,dtt:at})).bs.bc,1);
      assert.equal((await post(prefix+"BetSummary/Get",{dtf:"0",dtt:"0"})).bs.bc,0);
      assert.deepEqual((await post(prefix+"BetHistory/Get",{dtf:"0",dtt:"0"})).bh,[]);
      history.checks.range_api="passed";
    } catch {
      history.checks.api="failed";
      history.missing.push("历史接口、首局金额、日期边界或末页检查未通过，请检查逐局报告。");
    }
    let menuAssets={};
    if (process.argv[4]==="--check-browser") {
      try {
        const {stdout}=await promisify(execFile)(process.argv[5],["-B","-X","utf8",process.argv[6],site,clientProtocol.spinPath],
          {timeout:260000,windowsHide:true,maxBuffer:512*1024});
        const witness=JSON.parse(stdout);
        menuAssets=witness.menus || {};
        Object.assign(history.checks,witness.history?.checks||{});
        history.missing.push(...(witness.history?.missing||[]));
        if (witness.status==="observed") {
          const bytes=Buffer.from(witness.body,"base64");
            let round;
            if (clientProtocol.binarySchema) {
              const payload=packed ? packed.unpackLocal(bytes,clientProtocol.gid).payload : bytes;
              round=(await import("./backend/fixtures/pg-v4.ts")).decodeV4Reply(payload,clientProtocol.binarySchema,false).si;
            } else {
              const reply=JSON.parse(bytes);
              assert.equal(reply.err,null);
              round=reply.dt?.si;
            }
          assert.ok(round && round.st===1 && round.tb>0 && round.sid && round.tw>=0 &&
            [round.blb,round.tb,round.tw,round.blab,round.bl].every(Number.isFinite));
          assert.equal(Math.round(round.blb*100)-Math.round(round.tb*100),Math.round(round.blab*100));
          assert.equal(Math.round(round.blab*100)+Math.round(round.tw*100),Math.round(round.bl*100));
          clientBrowser={status:"passed",entry:entry.pathname,spinPath:clientProtocol.spinPath,
            before:round.blb,stake:round.tb,payout:round.tw,after:round.bl};
        } else if (witness.reason) clientBrowser.reason=witness.reason;
      } catch { clientBrowser.reason="浏览器试玩未取得可核对的原版 Spin 回包。"; }
    }
    return {compute:"passed",auth:"passed",entry:entry.pathname,spinPath:clientProtocol.spinPath,
      playerSpin:{before:opening.bl,stake:si.tb,payout:si.tw,after:si.bl},clientBrowser,menuAssets,history};
  } finally {
    if (player) await stop(player);
    await stop(compute);
  }
}

if (process.argv[2] === "--verify") {
  console.log(JSON.stringify(await verify(resolve(process.argv[3]))));
} else {
  const kind=process.argv[2] || "game";
  const isDemo=kind==="demo";
  const port=Number(process.env.PORT || profile.port);
  assert.ok(Number.isInteger(port) && port>0 && port<=65535,"端口号无效");
  let app;
  if (isDemo) app=await demo(local("instance/data/demo.sqlite3"));
  else {
    const keyFile=process.env.GTT_GAME_KEY_FILE;
    const key=keyFile?readFileSync(keyFile,"utf8").trim():process.env.GTT_GAME_KEY;
    assert.ok(key && key.length>=32,"请配置 GTT_GAME_KEY_FILE 或至少 32 字符的 GTT_GAME_KEY");
    const release=process.env.GTT_GAME_RELEASE;
    if (release) assert.ok(/^[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}$/.test(release),"计算服务发布版本号无效");
    app=computeServer(code,configPath,key,{release});
  }
  console.log((isDemo ? "原版试玩 " : "游戏计算服务 ") + await address(app,port));
}
