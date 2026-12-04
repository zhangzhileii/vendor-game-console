import { createHash } from 'node:crypto';
import { isIP } from 'node:net';

const GAME_URL = 'https://api.mmga1.com/api/gameUrl';
const ENV_KEY = /^[A-Za-z_][A-Za-z0-9_]*$/;
const WINDOW = /^[a-f0-9]{32}$/;
const BODY_LIMIT = 64 * 1024;
const RENEW_COOLDOWN_MS = 5000;

class TesError extends Error {
  constructor(code, message, statusCode = 502, retryable = false) {
    super(message);
    Object.assign(this, { code, statusCode, retryable });
  }
}

const configError = () => new TesError('TES_CONFIG', 'TES 测试商户配置无效，请核对文档规定的地址和参数。', 500);
const missing = () => new TesError('TES_NOT_READY', '请先配置 TES 测试商户凭据和模拟回调。', 503);
const unknown = () => new TesError('TES_LAUNCH_UNKNOWN', 'TES 启动结果待核实，已停止自动重发。', 409);
const closed = () => new TesError('TES_WINDOW_EXPIRED', '原 TES 窗口已失效，请重新开窗。', 410);

function setting(config, env, name, defaultEnv, fallback = '') {
  const envName = config[name + 'Env'] ?? defaultEnv;
  if (typeof envName !== 'string' || !ENV_KEY.test(envName)) throw configError();
  const value = config[name] ?? env[envName] ?? fallback;
  if (typeof value !== 'string' || value !== value.trim() || value.length > 4096 || /[\x00-\x1f\x7f]/.test(value)) throw configError();
  return value;
}

function httpsUrl(value) {
  if (typeof value !== 'string' || value.length > 16384 || !/^https:\/\//i.test(value) ||
      /[\s\\\x00-\x1f\x7f]/.test(value)) return null;
  try {
    const u = new URL(value);
    if (u.username || u.password || u.hostname.includes('*')) return null;
    return u;
  } catch { return null; }
}

const rejectionReasons = new Map([
  ['unspecified', ''], ['source_ip', '厂商报告来源 IP 受访问名单限制。'],
  ['api_whitelist', '厂商报告 API 白名单校验失败。'], ['callback', '厂商报告商户回调请求失败。'],
  ['balance', '厂商报告余额或可用额度不足。'], ['merchant_balance', '厂商报告商户余额或可用额度不足。'],
  ['player_session', '厂商报告玩家会话校验失败。'], ['credentials', '厂商报告商户认证失败。'],
]);

function rejection(code, category, initial = false) {
  if (!Number.isSafeInteger(code) || code === 0 || !rejectionReasons.has(category)) return unknown();
  const nextStep = initial ? '如需再次向厂商申请，请关闭本窗后重新打开。' : '';
  return Object.assign(new TesError('TES_REJECTED',
    'TES 拒绝启动游戏，返回代码 ' + code + '。' + rejectionReasons.get(category) + nextStep, 422),
    { vendorCode: code, category });
}

// 工作单只保存已归类的厂商原因，不保存原始响应、入口 URL 或会话信息。
export function launchIssue(error) {
  if (error.code === 'TES_REJECTED') return rejection(error.vendorCode, error.category).message;
  if (error instanceof TesError) return error.message;
  return '工作台未能取得游戏启动地址。';
}

function businessRejection(code, msg) {
  // 厂商文字可能夹带地址、商户密钥、玩家令牌。只公开命中的预定义类别。
  const note = typeof msg === 'string' ? msg.slice(0, 2048).toLowerCase()
    .replace(/https?:\/\/\S+/g, ' ').replace(/[_\s-]+/g, ' ') : '';
  let category = 'unspecified';
  const invalid = /invalid|incorrect|mismatch|wrong|not (?:valid|found)|expired|missing|unknown|无效|無效|错误|錯誤|不匹配|[过過]期/;
  if (note.trim() === 'api whitelist error') {
    category = 'api_whitelist';
  } else if (/(?:\bip\b|\b(?:\d{1,3}\.){3}\d{1,3}\b|来源地址|來源地址)/.test(note) &&
      /white ?list|allow ?list|black ?list|not allowed|forbidden|not authorized|unauthorized|denied|restricted|白名[单單]|未授[权權]|不允[许許]/.test(note)) {
    category = 'source_ip';
  } else if (/call ?back|verify ?session|回[调調]/.test(note) &&
      /time ?out|timed out|unreachable|refused|unavailable|could not|failed|error|失[败敗]|超[时時]|不可[达達用]|无法|無法/.test(note)) {
    category = 'callback';
  } else if (/balance|credit|funds|quota|[余餘][额額]|[额額]度|[资資]金/.test(note) &&
      /insufficient|not enough|\blow\b|exceeded|不足|不[够夠]|用[尽盡]|已[满滿]/.test(note)) {
    category = /merchant|operator|商[户戶]/.test(note) ? 'merchant_balance' : 'balance';
  } else if (/player ?session|玩家[会會][话話]/.test(note) && invalid.test(note)) {
    category = 'player_session';
  } else if (/authentication failed/.test(note) ||
      (/operator ?token|merchant ?token|secret ?key|credential|api ?key|商[户戶]令牌|密[钥鑰]|[凭憑][据據]/.test(note) && invalid.test(note))) {
    category = 'credentials';
  }
  return rejection(code, category);
}

async function readResult(response) {
  if (response.redirected || (response.status >= 300 && response.status < 400) || !response.body ||
      Number(response.headers.get('content-length')) > BODY_LIMIT) {
    await response.body?.cancel();
    throw unknown();
  }
  const chunks = [];
  let size = 0;
  for await (const chunk of response.body) {
    size += chunk.length;
    if (size > BODY_LIMIT) throw unknown();
    chunks.push(chunk);
  }
  const body = JSON.parse(Buffer.concat(chunks, size).toString('utf8'));
  if (!body || !Number.isSafeInteger(body.code)) throw unknown();
  if (body.code !== 0) throw businessRejection(body.code, body.msg);
  if (!response.ok) throw unknown();
  return body.data;
}

export function createTes(config = {}, { fetchImpl = fetch, sessions, env = process.env, now = Date.now, onSigning } = {}) {
  config = config ?? {};
  if (typeof config !== 'object' || Array.isArray(config)) throw configError();
  const operator = setting(config, env, 'operatorToken', 'FP_OPERATOR_TOKEN');
  const secret = setting(config, env, 'secretKey', 'FP_SECRET_KEY');
  const endpoint = httpsUrl(setting(config, env, 'apiUrl', 'FP_API_URL', GAME_URL));
  if (!endpoint || endpoint.origin !== new URL(GAME_URL).origin ||
      !['/', '/api', '/api/', '/api/gameUrl'].includes(endpoint.pathname) || endpoint.search || endpoint.hash) throw configError();
  const lang = setting(config, env, 'lang', 'FP_LANGUAGE', 'en');
  const homePage = setting(config, env, 'homePage', 'FP_HOME_PAGE_URL');
  const presetIp = setting(config, env, 'ip', 'FP_PLAYER_IP');
  if (!/^[A-Za-z][A-Za-z0-9_-]{0,19}$/.test(lang) || (homePage && !httpsUrl(homePage)) ||
      (presetIp && !isIP(presetIp))) throw configError();
  const origins = config.origins;
  if (origins !== undefined && (!Array.isArray(origins) || !origins.length ||
      origins.some(origin => httpsUrl(origin)?.origin !== origin))) throw configError();
  const configured = Boolean(operator && secret);
  const ready = configured && typeof sessions?.issue === 'function' && typeof sessions?.close === 'function' &&
    sessions.ready !== false;
  const windows = new Map();
  const claimed = new Set();
  function reportSigning(error,windowId) {
    try { onSigning?.(error,windowId); } catch { /* 状态显示异常不影响厂商签发结果。 */ }
  }

  function effectiveIp(clientIp) {
    const ip = presetIp || clientIp;
    if (!isIP(typeof ip === 'string' ? ip : '')) throw new TesError('TES_CLIENT_IP', '缺少有效的测试客户端 IP 地址。', 400);
    return ip;
  }

  function originalToken(item) {
    let session;
    try { session = sessions.issue(item.windowId, item.gameId); } catch { throw closed(); }
    if (session?.existing !== true || typeof session.token !== 'string' || !WINDOW.test(session.token) ||
        createHash('sha256').update(session.token).digest('hex') !== item.tokenDigest) throw closed();
    return session.token;
  }

  async function dispatch(item, token, ip) {
    const body = { operator_token: operator, secret_key: secret, operator_player_session: token,
      game_id: item.gameId, lang, ip, ts: Date.now() };
    if (homePage) body.home_page = homePage;
    try {
      const response = await fetchImpl(GAME_URL, {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        body: JSON.stringify(body), redirect: 'manual', signal: AbortSignal.timeout(12000),
      });
      const url = httpsUrl(await readResult(response));
      if (!url || (origins && !origins.includes(url.origin))) throw unknown();
      reportSigning(null,item.windowId);
      if (windows.get(item.windowId) !== item) throw closed();
      item.result = { url: url.href, origins: [url.origin], signals: false, recovery: 'reopen',
        handle: { windowId: item.windowId, gameId: item.gameId } };
      return item.result;
    } catch (error) {
      const result = error instanceof TesError ? error : unknown();
      if (result.code !== 'TES_WINDOW_EXPIRED') reportSigning(result,item.windowId);
      throw result;
    }
  }

  async function renewEntry(item, token, clientIp) {
    if (item.renewing) throw new TesError('TES_RENEW_BUSY', '该窗口正在向 TES 申请新入口。', 409);
    if (now() < item.nextRenewAt) throw new TesError('TES_RENEW_COOLDOWN', '请在上次申请完成 5 秒后重新申请入口。', 429);
    const ip = effectiveIp(clientIp);
    item.renewing = true;
    try {
      return await dispatch(item, token, ip);
    } catch (error) {
      if (error.code === 'TES_LAUNCH_UNKNOWN') {
        throw new TesError('TES_RENEW_UNKNOWN', 'TES 重新签发结果待核实，已保留原入口并停止自动重发。', 409);
      }
      throw error;
    } finally {
      item.renewing = false;
      item.nextRenewAt = now() + RENEW_COOLDOWN_MS;
    }
  }

  return {
    configured, ready,
    async open(gameId, windowId, previous = null, { ip: clientIp } = {}) {
      if (!ready) throw missing();
      if (typeof gameId !== 'string' || !gameId || gameId.length > 128 || gameId !== gameId.trim() ||
          /[\x00-\x1f\x7f]/.test(gameId) || typeof windowId !== 'string' || !WINDOW.test(windowId)) {
        throw new TesError('TES_INVALID_WINDOW', 'TES 游戏或窗口标识无效。', 400);
      }
      const item = windows.get(windowId);
      if ((item && item.gameId !== gameId) || (previous !== null &&
          (!item?.result || previous.handle?.gameId !== gameId || previous.handle?.windowId !== windowId))) throw closed();
      if (item) {
        if (item.error) throw item.error;
        if (previous && sessions.walletActive && !sessions.walletActive(windowId,gameId)) throw closed();
        return item.result ?? item.pending;
      }
      const ip = effectiveIp(clientIp);
      let session;
      try { session = sessions.issue(windowId, gameId); }
      catch { throw new TesError('TES_SESSION_UNAVAILABLE', '无法签发本地玩家会话，请检查测试钱包状态。', 409); }
      if (session?.existing && session.rejection) {
        throw rejection(session.rejection.vendorCode, session.rejection.category, true);
      }
      if (!session || typeof session.token !== 'string' || !WINDOW.test(session.token)) throw missing();
      const digest = createHash('sha256').update(session.token).digest('hex');
      if (claimed.has(digest)) throw new TesError('TES_SESSION_IN_USE', '本地玩家会话已被使用，请重新签发。', 409);
      // 进程重启后地址只在旧进程内存在，无法证明厂商尚未受理先前的启动。
      if (session.existing === true) throw unknown();
      // 请求发出后无法从网络错误判断厂商是否已经受理。保留占用，避免重复签发。
      claimed.add(digest);
      const next = { windowId, gameId, tokenDigest: digest, renewals: new Map(), nextRenewAt: 0, renewing: false };
      windows.set(windowId, next);
      next.pending = dispatch(next, session.token, ip).catch(error => {
        if (error.code === 'TES_REJECTED') {
          next.error = rejection(error.vendorCode, error.category, true);
          try { sessions.recordLaunchRejection?.(windowId, gameId, error.vendorCode, error.category); }
          catch { next.error.message += '本地钱包未能保存本次拒绝原因。'; }
        } else next.error = error;
        throw next.error;
      });
      return next.pending;
    },
    async renew(gameId, windowId, operationId, { ip } = {}) {
      if (!ready) throw missing();
      if (typeof operationId !== 'string' || !WINDOW.test(operationId)) {
        throw new TesError('TES_INVALID_OPERATION', '重新签发请求编号无效。', 400);
      }
      const item = windows.get(windowId);
      if (!item?.result || item.gameId !== gameId) throw closed();
      const token = originalToken(item);
      // 缓存每次明确申请的结果，包括错误。重放操作编号不能再调用 gameUrl。
      if (!item.renewals.has(operationId)) item.renewals.set(operationId, renewEntry(item, token, ip));
      return item.renewals.get(operationId);
    },
    close(windowId) {
      if (typeof windowId !== 'string' || !WINDOW.test(windowId)) return;
      try { sessions?.close(windowId); }
      catch { throw new TesError('TES_SESSION_CLOSE_FAILED', '本地测试钱包关闭失败，可重试关闭。', 503, true); }
      windows.delete(windowId);
    },
  };
}
