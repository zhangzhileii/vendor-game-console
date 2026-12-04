import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { isDeepStrictEqual } from "node:util";
import { setTimeout as delay } from "node:timers/promises";

const digest = /^[a-f0-9]{64}$/;
const releaseName = /^[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}$/;
const frontendName = /^fe-\d{17}-[a-f0-9]{8}-[a-f0-9]{6}$/;

function requireValue(ok,message) {
  if (!ok) throw new Error(message);
}

function siteOrigin(value,admin=false) {
  let url;
  try { url=new URL(value); } catch { throw new Error("服务地址无效，请检查 GTT 发布环境配置"); }
  requireValue(["https:","http:"].includes(url.protocol) && url.pathname==="/" && !url.search && !url.hash &&
    !url.username && !url.password,"服务地址应只包含协议、主机和端口");
  if (admin && url.protocol==="http:") {
    requireValue(["localhost","[::1]"].includes(url.hostname) || /^127\.\d+\.\d+\.\d+$/.test(url.hostname),
      "远程 GTT 管理后台需要 HTTPS");
  }
  return url.origin;
}

async function credentials(environment) {
  const username=process.env[environment.adminUserEnv], password=process.env[environment.adminPasswordEnv];
  if (username && password) return {username,password};
  requireValue(environment.adminCredentialsFile,"请配置 GTT 管理员凭据文件或账号密码环境变量");
  const file=JSON.parse(await readFile(environment.adminCredentialsFile,"utf8"));
  requireValue(typeof file.username==="string" && file.username && typeof file.password==="string" && file.password,
    "管理员凭据文件缺少 username 或 password");
  return {username:file.username,password:file.password};
}

async function request(url,init,signal) {
  const deadline=AbortSignal.timeout(30000);
  const res=await fetch(url,{...init,redirect:"error",signal:signal?AbortSignal.any([signal,deadline]):deadline});
  let envelope;
  try { envelope=await res.json(); } catch { throw new Error("目标服务未返回 GTT JSON，HTTP "+res.status); }
  if (!res.ok || envelope.error) {
    const error=new Error(String(envelope.error?.message || "GTT 接口请求失败").slice(0,400));
    error.code=String(envelope.error?.code || "HTTP_"+res.status);
    throw error;
  }
  requireValue(envelope.data!=null,"目标服务的回复缺少 data");
  return {data:envelope.data,headers:res.headers};
}

async function login(environment,signal) {
  const origin=siteOrigin(environment.adminOrigin,true);
  const headers={"content-type":"application/json",origin};
  const send=(action,q,authToken={},s=signal) => request(origin+"/api/admin/"+action,
    {method:"POST",headers:{...headers,...authToken},body:JSON.stringify(q)},s);
  const response=await send("login",await credentials(environment));
  const token=response.data.csrf_token;
  const cookie=response.headers.getSetCookie().map(c=>c.split(";",1)[0]).join("; ");
  requireValue(token && cookie && !response.data.user?.merchant_id,"请使用具有游戏和服务管理权限的平台运营账号");
  const permissions=response.data.permissions;
  const required=["services.manage","services.read","games.manage","games.read"];
  if (environment.id==="local-gtt") required.push("merchants.read","merchants.write");
  requireValue(Array.isArray(permissions) && required.every(p=>permissions.includes(p)),
    "GTT 登录账号缺少游戏目录或版本管理权限");
  const auth={cookie,"x-gtt-csrf":token};
  return {post:async (action,q={})=>(await send(action,q,auth)).data,
    logout:()=>send("logout",{},auth,AbortSignal.timeout(4000))};
}

function gameRow(response,code) {
  return response.games?.find(g=>g.code===code);
}

async function routing(admin,code) {
  const [catalog,services,frontends]=await Promise.all([admin.post("games"),admin.post("services/list"),admin.post("frontends/list")]);
  requireValue(services.mode==="remote","目标 GTT 使用内嵌计算模式，需要部署为 remote 独立服务模式");
  const game=gameRow(catalog,code), svc=gameRow(services,code), fe=gameRow(frontends,code);
  requireValue(game && svc && fe,"目标 GTT 运行目录尚无游戏代码 "+code+"，请安装游戏目录并部署登记后的网关和后台构建");
  requireValue(Number.isSafeInteger(game.id) && game.id>0 && game.id===svc.game_id && game.id===fe.game_id &&
    Number.isSafeInteger(game.availability?.version),"后台游戏目录、计算目录和前端目录的编号不一致");
  return {game,svc,fe};
}

function authHeaders(secret) {return {authorization:"Bearer "+secret,"content-type":"application/json"};}

async function bindPrepared(productDir,manifest,prepared,signal) {
  const code=manifest.game_code;
  requireValue(prepared?.sourceSha256===manifest.source_sha256 && digest.test(manifest.source_sha256),
    "部署材料与当前成品的源文件摘要不匹配");
  const secret=prepared.serviceSecret || process.env[prepared.serviceSecretEnv];
  requireValue(typeof secret==="string" && secret.length>=32 && secret.length<=512,"未配置计算服务认证密钥");
  requireValue(releaseName.test(prepared.serviceRelease) && frontendName.test(prepared.frontendBundle) &&
    digest.test(prepared.frontendManifestSha256),"部署材料缺少计算版本、前端版本或前端清单摘要");
  const origin=siteOrigin(prepared.serviceOrigin);
  const actual=(await request(origin+"/v1/describe",{method:"POST",headers:authHeaders(secret),body:"{}"},signal)).data;
  const expected=JSON.parse(await readFile(resolve(productDir,"instance/config",code+".json"),"utf8"));
  requireValue(actual.game_id===code && actual.release===prepared.serviceRelease && actual.version===expected.version &&
    actual.title===expected.title && actual.protocol_version===1 && actual.minor_unit===100 &&
    actual.client_contract===code+":original-v1" && actual.state_contract===code+":state-v1" &&
    typeof actual.ruleset_id==="string" && isDeepStrictEqual(actual.config,expected),
    "目标计算实例的游戏身份、规则配置、版本或协议与成品不一致");
  return {origin,secret,actual};
}

async function registerService(admin,route,target,deployment,code) {
  let selected=route.releases.find(row=>row.release===deployment.serviceRelease);
  if (!selected) {
    try {
      await admin.post("services/register",{code,origin:target.origin,secret:target.secret,release:deployment.serviceRelease});
    } catch (error) {if (error.code!=="GAME_RELEASE_EXISTS") throw error;}
    const saved=gameRow(await admin.post("services/list"),code);
    selected=saved?.releases.find(row=>row.release===deployment.serviceRelease);
  }
  requireValue(selected?.status==="ready" && selected.origin===target.origin && selected.ruleset_id===target.actual.ruleset_id &&
    selected.client_contract===target.actual.client_contract,"同版本的已登记计算服务身份、地址、规则或状态不一致");
  await admin.post("services/probe",{id:selected.id});
  return selected.id;
}

async function registerFrontend(admin,route,deployment,code) {
  const release=deployment.frontendBundle;
  if (!route.releases.some(row=>row.id===release)) {
    const candidates=await admin.post("frontends/candidates");
    requireValue(candidates.builds?.some(row=>row.bundle===release && row.release===release && row.code===code),
      "后台未找到已安装的前端版本 "+release+"，请检查 frontend_releases_directory");
    try { await admin.post("frontends/register",{bundle:release}); }
    catch (error) {if (error.code!=="FRONTEND_VERSION_EXISTS") throw error;}
  }
  const saved=gameRow(await admin.post("frontends/list"),code)?.releases.find(row=>row.id===release);
  requireValue(saved && saved.status!=="retired" && saved.manifest_sha256===deployment.frontendManifestSha256,
    "后台前端版本已退役或清单摘要与本次部署不一致");
  await admin.post("frontends/probe",{id:release});
  const checked=gameRow(await admin.post("frontends/list"),code)?.releases.find(row=>row.id===release);
  requireValue(checked?.status==="verified","GTT 未确认前端资源校验通过");
  return release;
}

async function openTicket(admin,game,signal,onProgress) {
  const {id,availability}=game;
  const args={game_id:id,enabled:true,version:availability.version};
  let {check}=await admin.post("games/availability",args);
  const ticket=check?.id;
  requireValue(ticket,"GTT 未返回开放检查编号");
  const deadline=Date.now()+10*60*1000;
  while (check.status==="checking") {
    requireValue(Date.now()<deadline,"GTT 开放检查超时，请查看目标后台检查记录");
    onProgress?.(85,"GTT 正在核对开放条件"+(check.total?"（"+check.completed+"/"+check.total+"）":""));
    await delay(500,undefined,{signal});
    ({check}=await admin.post("games/availability-check",{check_id:ticket}));
  }
  requireValue(check.id===ticket && check.game_id===id && check.version===args.version && check.status==="ready",
    check.error?.message || "GTT 开放检查未通过，状态 "+check.status);
  if (!availability.enabled) {
    const result=await admin.post("games/availability",{...args,check_id:ticket});
    requireValue(result.availability?.enabled===true && result.availability.game_id===id,"GTT 未确认游戏已开放");
  }
  return ticket;
}

async function localMerchant(environment,signal) {
  const origin=siteOrigin(environment.merchantOrigin);
  const host=new URL(origin).hostname;
  requireValue(["localhost","[::1]"].includes(host) || /^127\.\d+\.\d+\.\d+$/.test(host),
    "本机发布只会向回环地址上的 GTT 模拟商户授权");
  let id=environment.sandboxMerchantId;
  if (!id) {
    requireValue(environment.projectRoot,"缺少本机 GTT 项目目录及既设模拟商户编号");
    const config=JSON.parse(await readFile(resolve(environment.projectRoot,"gateway/instance/data/node.json"),"utf8"));
    id=config.sandbox_merchant;
  }
  requireValue(typeof id==="string" && id.length>0,"目标 GTT 环境未配置 sandbox_merchant");
  const health=(await request(origin+"/health",{method:"GET"},signal)).data;
  requireValue(health.service_id==="gtt-mock-platform","目标商户地址并非 GTT 模拟商户");
  const status=(await request(origin+"/sandbox/status",{method:"GET"},signal)).data;
  requireValue(status.merchant_id===id,"当前模拟商户服务绑定的商户与目标环境配置不一致");
  return {id,origin};
}

async function grantLocalGame(admin,merchant,id) {
  for (let attempt=0;attempt<5;attempt++) {
    const row=(await admin.post("merchants/list")).merchants?.find(item=>item.id===merchant.id);
    requireValue(row?.enabled && Number.isSafeInteger(row.version) && Array.isArray(row.games) &&
      row.games.every(Number.isSafeInteger),"本机模拟商户未启用，或现有游戏授权列表无效");
    if (row.games.includes(id)) return;
    try {
      await admin.post("merchants/update",{id:row.id,name:row.name,enabled:row.enabled,version:row.version,
        wallet_url:row.wallet_url,wallet_endpoints:row.wallet_endpoints,games:[...row.games,id]});
      return;
    } catch (error) {if (error.code!=="VERSION_CONFLICT") throw error;}
  }
  throw new Error("商户授权被其他操作持续更新，请重新发布以保留最新配置");
}

export async function publishGtt({environment,productDir,manifest,onProgress,signal=new AbortController().signal}) {
  const code=manifest.game_code;
  requireValue(/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(code),"成品游戏代码无效");
  let stage="校验发布环境", admin, opened=false, initial, merchant;
  const changed=[];
  function progress(percent,text) {stage=text;onProgress?.(percent,text);}
  try {
    progress(5,"登录 GTT 管理后台并检查服务模式");
    admin=await login(environment,signal);
    requireValue((await admin.post("services/list")).mode==="remote","目标 GTT 尚未启用独立计算服务模式");
    if (environment.id==="local-gtt") {
      progress(7,"核对本机模拟商户服务及商户身份");
      merchant=await localMerchant(environment,signal);
    }
    progress(11,"准备部署材料");
    let deployment=environment.games?.[code];
    if (!deployment) {
      const {prepareGtt}=await import("./provision.mjs");
      deployment=await prepareGtt({environment,productDir,manifest,onProgress,signal});
    }
    progress(42,"核对目标计算服务和本次成品");
    const target=await bindPrepared(productDir,manifest,deployment,signal);
    progress(46,"核对 GTT 平台游戏编号");
    initial=await routing(admin,code);
    progress(52,"登记并验证计算服务版本");
    const serviceId=await registerService(admin,initial.svc,target,deployment,code);
    progress(62,"登记并校验前端版本");
    const frontendId=await registerFrontend(admin,initial.fe,deployment,code);
    progress(76,"激活已验证的计算和前端版本");
    if (environment.pairedComponentVersions) {
      if (initial.svc.active_id!==serviceId || initial.fe.active_id!==frontendId) {
        await admin.post("services/activate-pair",{game_id:initial.game.id,frontend_id:frontendId,service_id:serviceId,
          frontend_revision:initial.fe.revision,service_revision:initial.svc.revision});
        changed.push({kind:'pair',frontendId,serviceId});
      }
    } else for (const [kind,route,id] of [["services",initial.svc,serviceId],["frontends",initial.fe,frontendId]]) {
      if (route.active_id===id) continue;
      await admin.post(kind+"/activate",{id,revision:route.revision});
      changed.push({kind,prior:route.active_id,id,revision:route.revision+1});
    }
    const active=await routing(admin,code);
    requireValue(active.svc.active_id===serviceId && active.fe.active_id===frontendId &&
      active.game.availability.version===initial.game.availability.version,"发布时其他操作改变了激活版本或开放状态，请刷新重试");
    progress(84,"执行 GTT 游戏开放检查");
    const checkId=await openTicket(admin,active.game,signal,onProgress);
    opened=true;
    progress(96,"复查开放目录与激活版本");
    const final=await routing(admin,code);
    requireValue(final.game.availability.enabled===true && final.game.integration_available===true &&
      final.svc.active_id===serviceId && final.fe.active_id===frontendId,"最终目录尚未同时确认游戏开放和本次两个激活版本");
    if (merchant) {
      progress(97,"为本机模拟商户追加游戏授权");
      merchant=await localMerchant(environment,signal);
      await grantLocalGame(admin,merchant,final.game.id);
      progress(99,"从模拟商户实际游戏列表核对游戏编号");
      const catalog=(await request(merchant.origin+"/sandbox/games",{method:"GET"},signal)).data;
      requireValue(catalog.games?.some(row=>row.id===final.game.id && row.code===code),
        "GTT 已开放该游戏，模拟商户页面的实际游戏列表尚未显示相同的编号与代码");
    }
    return {gameId:final.game.id,gameCode:code,serviceVersion:deployment.serviceRelease,serviceId,
      frontendVersion:frontendId,checkId,sourceSha256:manifest.source_sha256,
      ...(merchant?{merchantCatalogVerified:true,merchantCatalogUrl:merchant.origin+"/sandbox/games"}:{})};
  } catch(error) {
    const restored=[];
    let canRestore=false;
    if (admin && changed.length && !opened) {
      try {
        const before=gameRow(await admin.post("games"),code);
        canRestore=before?.availability.version===initial.game.availability.version;
      } catch {}
      if (!canRestore) restored.push("开放状态已变化或无法确认，已保留现场供核实");
    }
    if (canRestore) {
      for (const cut of changed.reverse()) {
        if (cut.kind==='pair') {
          try {
            const current=await routing(admin,code);
            if (initial.fe.active_id && initial.svc.active_id && current.fe.active_id===cut.frontendId &&
                current.svc.active_id===cut.serviceId && current.fe.revision===initial.fe.revision+1 && current.svc.revision===initial.svc.revision+1) {
              await admin.post("services/activate-pair",{game_id:initial.game.id,frontend_id:initial.fe.active_id,
                service_id:initial.svc.active_id,frontend_revision:current.fe.revision,service_revision:current.svc.revision});
              restored.push("已恢复此前配对版本");
            } else restored.push("已保留当前配对版本");
          } catch {restored.push("配对版本恢复情况需核实");}
          continue;
        }
        if (!cut.prior) {restored.push(cut.kind+" 此前无激活版本，新版本保留在后台");continue;}
        try {
          const route=gameRow(await admin.post(cut.kind+"/list"),code);
          if (route?.active_id===cut.id && route.revision===cut.revision) {
            await admin.post(cut.kind+"/activate",{id:cut.prior,revision:cut.revision});
            restored.push(cut.kind+" 已恢复原版本");
          } else restored.push(cut.kind+" 已被其他操作修改");
        } catch {restored.push(cut.kind+" 恢复结果需在后台核实");}
      }
    }
    throw new Error(stage+"失败。"+(error.code?"["+error.code+"] ":"")+error.message+
      (restored.length?"。"+restored.join("，"):""),{cause:error});
  } finally {
    if (admin) await admin.logout().catch(()=>{});
  }
}
