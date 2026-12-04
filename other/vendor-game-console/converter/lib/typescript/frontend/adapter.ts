import * as p from "../../../../other/shared/compat/runtime.js";
import { check, encode, ServiceError, sha } from "../../../../other/shared/core.js";
import { clientProtocol as source } from "../fixtures/client-protocol.js";

const method = (object: any, name: string, ...args: any[]) => p.call(p.attr(object, name), args);
const envelope = (dt: any) => ({ dt, err: null });

function transaction(event: any, wallet: any) {
  check(event?.si && wallet && event.bet, "OUTCOME_INVALID", "计算服务缺少原版结算字段。", 502);
  return { ...event.si, sid: String(event.sid), psid: String(event.round_id), ml: event.bet.level,
    cs: event.bet.coin_minor / 100, tb: event.debit_minor / 100, tw: event.win_minor / 100,
    np: (event.win_minor - event.debit_minor) / 100, blb: wallet.before_minor / 100,
    blab: (wallet.before_minor - wallet.debit_minor) / 100, bl: wallet.after_minor / 100 };
}

function parseForm(body: Buffer) {
  check(body.length <= 32768, "BAD_REQUEST");
  const text = body.toString("utf8");
  if (text.trimStart().startsWith("{")) {
    let value;
    try { value = JSON.parse(text); } catch { throw new ServiceError("BAD_REQUEST", "无效的请求正文。"); }
    check(value && typeof value === "object" && !Array.isArray(value), "BAD_REQUEST");
    return new URLSearchParams(Object.entries(value).map(([k, v]) => [k, String(v)]));
  }
  return new URLSearchParams(text);
}

// __HISTORY_IMPLEMENTATION__

function history(service: any, token: string, form: URLSearchParams, summary: boolean, currency: string) {
  const context = p.context(method(service, "connection"));
  try {
    const player = method(service.sessions, "_player", context.value, token);
    const query = method(context.value, "execute",
      "SELECT CAST(id AS TEXT) AS id, round_id, response_json, created_at FROM spins WHERE player_id=? AND game_id=? ORDER BY created_at,spins.id",
      p.tuple([p.item(player, "id"), source.code]));
    const records = Array.from(p.iter(method(query, "fetchall"))).map(row => ({
      id:p.item(row,"id"), round_id:p.item(row,"round_id"), created_at:p.item(row,"created_at"),
      response_json:p.item(row,"response_json")
    }));
    return envelope(localHistory(records,form,summary,currency,Number(source.gid),source.localUnit,transaction));
  } finally { context.exit(null); }
}

// 切换投注档只改变选中的展示进度。保留最后一步编号，不创建交易或重放扣款。
function switchBet(service:any,token:string,form:URLSearchParams) {
  const cs=Number(form.get("cs")),ml=Number(form.get("ml"));
  check(source.info.cs.includes(cs)&&source.info.ml.includes(ml),"BET_INVALID");
  const context=p.context(method(service,"connection",true)),db=context.value;
  try {
    const player=method(service.sessions,"_player",db,token),id=p.item(player,"id");
    const game=method(service.registry,"get",source.code);
    const state=p.plain(method(service.queries,"_state",db,id,game));
    check(state.phase==="ready","BET_INVALID","请先完成当前奖励回合。");
    state.view_bet={coin_minor:Math.round(cs*100),level:ml};
    method(db,"execute","UPDATE game_states SET state_json=? WHERE player_id=? AND game_id=?",
      p.tuple([encode(state),id,source.code]));
  } finally {context.exit(null);}
}
export function createAdapter(service: any) {
  const invoke = (name: string, ...args: any[]) => p.plain(method(service, name, ...args));
  return {
    handle(path: string, body: Buffer, header: string | null) {
      const form = parseForm(body);
      const token = header || form.get("atk") || form.get("tk") || form.get("ops");
      check(token && ["atk", "tk", "ops"].every(k => !form.get(k) || form.get(k) === token), "SESSION_INVALID", "会话无效。", 401);
      check(["gi", "gid"].every(k => !form.get(k) || form.get(k) === source.gid), "GAME_NOT_FOUND", "未知游戏。", 404);
      const currency = service.merchant_currency || source.info.cc || "DEMO";
      if (path === source.infoPath || path === source.updatePath) {
        if(path===source.updatePath)switchBet(service,token!,form);
        const snap = invoke("state", token, source.code), state = snap.state, balance = snap.balance_minor;
        const bet=state.view_bet??state.bet;
        const amount=String(bet.coin_minor*bet.level*source.info.mxl);
        const event=source.updatePath ? state.stake_events?.[amount] : state.last_event,opening=source.info.ls.si;
        const si = event ? transaction(event, { before_minor: balance + event.debit_minor - event.win_minor, debit_minor: event.debit_minor, after_minor: balance }) :
          { ...opening, cs: state.bet.coin_minor / 100, ml: state.bet.level, sid: String(state.sid), psid: "0",
            bl: balance / 100, blab: balance / 100 - opening.tw, blb: balance / 100 - opening.tw + opening.tb };
        if(source.updatePath)Object.assign(si,{sid:String(state.sid),cs:bet.coin_minor/100,ml:bet.level});
        return envelope({ ...source.info, cc: currency, bl: balance / 100, ls: { ...source.info.ls, si } });
      }
      if (path === source.spinPath || path === source.selectionPath) {
        const id = form.get("id"), cs = Number(form.get("cs")), ml = Number(form.get("ml"));
        check(id !== null && /^[0-9]{1,24}$/.test(id) && cs > 0 && Number.isSafeInteger(ml) && ml > 0, "SPIN_INVALID");
        check((form.get("wk") || "0_C") === "0_C" && ["fb","ab","buy","ante","featureBuy"].every(key => ["","0","false"].includes(form.get(key) || "")), "FEATURE_UNSUPPORTED", "此特殊下注的规则尚未验证。");
        const choosing=path === source.selectionPath;
        let input:Record<string,number>={cs,ml};
        if(choosing){
          const choice=form.get(source.updatePath?"gs":"ps");
          check(choice!==null && (source.updatePath?/^10[123]$/.test(choice):source.gid==="67" && /^[2-6]$/.test(choice)),"CHOICE_INVALID");
          input={cs,ml,player_choice:Number(choice)};
        } else if(source.selectionPath) check(!form.has("ps")&&!form.has("gs"),"CHOICE_INVALID");
        const key=choosing ? {id,cs,ml,path,choice:input.player_choice} : {id,cs,ml};
        const result=invoke("spin",token,source.code,"pg:"+sha(encode(key)),id,p.from(input));
        return envelope({ si: transaction(result.outcome, result.wallet) });
      }
      if (path === "/web-api/game-proxy/v2/BetHistory/Get" || path === "/web-api/game-proxy/v2/BetSummary/Get") return history(service, token!, form, path.includes("/BetSummary/"), currency);
      const wallet = invoke("wallet", token), balance = wallet.balance_minor / 100;
      if (source.authPaths.includes(path)) return envelope({ ...source.auth, tk: token, pid: wallet.player_id, pcd: wallet.player_id, nkn: "Local", cc: currency, bl: balance });
      if (path === "/web-api/game-proxy/v2/GameWallet/Get") return envelope({ cc: currency, tb: balance, pb: 0, cb: balance, tbb: 0, tfgb: 0, rfgc: 0, inbe: false, infge: false, iebe: false, iefge: false, ch: { k: "0_C", cid: 0, cb: balance }, p: null, ocr: null, bwc: 0, fgwc: 0 });
      if (path === "/web-api/game-proxy/ServerManager/RefreshWallet") {
        check(Number.isSafeInteger(wallet.balance_minor), "WALLET_UNAVAILABLE");
        return envelope(true);
      }
      if (path === "/web-api/game-proxy/v2/Resources/GetByResourcesTypeIds" && !Object.hasOwn(source.fixed,path)) {
        const types = form.getAll("rtids").flatMap(v => v.split(","));
        // 已核实的可选资源类型。未知类型继续返回明确的未支持错误。
        if (types.length && types.every(k => k === "7")) return envelope([]);
      }
      if (Object.hasOwn(source.fixed, path)) return envelope(source.fixed[path]);
      throw new ServiceError("NOT_IMPLEMENTED", "当前版本没有此接口的协议样本。", 501);
    },
  };
}
