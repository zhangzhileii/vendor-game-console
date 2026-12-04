/* 工作台共用同一份目录状态和批次，游戏窗口仍由各标签页独立管理。 */
window.createGamePlanner = function (workspace) {
  'use strict';
  function byId(id) { return document.getElementById(id); }
  var brand = byId('brand'), game = byId('game'), query = byId('game-search');
  var filter = byId('status-filter'), editor = byId('edit-status'), auto = byId('auto-enqueue');
  var browse = byId('browse-results'), results = byId('catalog-results'), list = byId('result-list');
  var preview = byId('logo-preview'), note = byId('planner-notice');
  var spinTarget = byId('spin-target'), entryInput = byId('entry-seconds'), timeoutInput = byId('no-spin-seconds'), retriesInput = byId('spin-retries');
  var spinMode = byId('spin-mode');
  var loadInput = byId('load-concurrency');
  var loadStorageKey = 'vendor-game-workspace.load-concurrency';
  try { loadInput.value = localStorage.getItem(loadStorageKey) || ''; }
  catch (_) { /* 工作台仍从服务端读取共享设置。 */ }
  var resumeGroup=byId('resume-group'), resumeOptionsKey='';
  var numericInputs = [spinTarget,loadInput,entryInput,timeoutInput,retriesInput], settingWrites = new Map();
  var labels = {unseen:'未抓', recording:'进行中', not_entered:'未进入游戏', unmet:'未达标', failed:'失败', needs_adapter:'待适配',rework:'返工', success:'成功', completed:'已完成'};
  var statusMarks = {unseen:'⚪', recording:'🔵', not_entered:'🔶', unmet:'🟠', failed:'❌',needs_adapter:'🔧', rework:'↩', success:'✅', completed:'🏁'};
  var order = ['unseen', 'recording', 'unmet', 'not_entered', 'failed', 'needs_adapter','rework', 'success', 'completed'];
  var book = null, matches = [], firstCatalog = true, visibleCount = 24, updating = 0;
  var revision = 0, reading = false, refreshQueued = false, polling = false, launching = false;
  var mutations = Promise.resolve(), statusesKey = '', queueKey = '', windowsKey = '', occupiedCount = 0;
  var queuePhases = new Map(), pendingGameIds = new Set(), queueLabels = {pending:'已入队', active:'已启动', blocked:'待重试'};
  var verificationEntries = new Map();
  var queuePage = 0, pageSize = 12, visibleQueueKey = '', dispatchTimer = 0, dispatchAfter = 0, progressChanges = new Set();
  var windowResultsKey = '', blockedReasons = new Map();
  var optionsPending = false;
  var catalog = workspace.catalog;
  var pickerOpen = false;

  function renderCover(host, item) {
    if (!window.gameCover) return;
    var key = item ? item.id + '/' + (item.logoUrl || item.brandLogoUrl || '') : '';
    if (host.dataset.coverKey === key) return;
    host.dataset.coverKey = key;
    host.textContent = '';
    if (item && !workspace.isCheck(item)) host.appendChild(window.gameCover.create(item));
  }

  function statusOf(item) {
    var info = book && book.games[item.id];
    return info ? info.status : (book ? 'unseen' : '');
  }
  // 系统选择器可能接管选项配色，文字和标记也要能独立区分状态。
  function formatStatusOption(option, status, label) {
    var text = statusMarks[status] ? statusMarks[status] + ' ' + label : label;
    if (option.text !== text) option.text = text;
    option.dataset.status = status;
    option.setAttribute('aria-label', label);
    return option;
  }
  [filter, editor].forEach(function (select) {
    select.add(new Option(labels.unmet, 'unmet'), select.querySelector('option[value="failed"]'));
    Array.prototype.forEach.call(select.options, function (option) {
      if (labels[option.value]) formatStatusOption(option, option.value, labels[option.value]);
    });
  });
  filter.add(new Option('从未实际抓取','never_captured'),filter.querySelector('option[value="unseen"]'));
  function node(tag, className, text) {
    var n = document.createElement(tag);
    if (className) n.className = className;
    if (text) n.textContent = text;
    return n;
  }
  function titleOf(item) {
    var provider = item.provider || '';
    if (item.brand && item.brand !== provider && provider.slice(-(item.brand.length + 3)) !== ' / ' + item.brand) provider += ' / ' + item.brand;
    return item.name + (item.externalId == null ? '' : ' · #' + item.externalId) + ' · ' + provider;
  }
  function formatGameOption(option, item) {
    var check = workspace.isCheck(item), status = check ? '' : statusOf(item);
    var label = '【' + (check ? '自检' : labels[status] || '读取中') + '】';
    var mark = queueLabels[queuePhases.get(item.id)];
    var info = book && book.games[item.id] || {};
    var spins = check ? '' : ' · 本轮累计 Spin ' + (info.spinCount || 0);
    if (info.spinTarget > 0) spins += ' · 本批 ' + (info.spinConfirmed || 0) + '/' + info.spinTarget;
    return formatStatusOption(option, status, label + (mark ? '【' + mark + '】' : '') + titleOf(item) + spins);
  }
  function choosingCatalogOption() {
    var active = document.activeElement;
    if (!results.hidden && (pickerOpen || list.contains(active))) return true;
    if (active !== game && active !== brand) return false;
    try { return active.matches(':open'); }
    catch (_) { return true; } // 旧版浏览器在选择器失去焦点后更新选项。
  }
  function flushOptions() {
    if (!optionsPending || choosingCatalogOption()) return;
    optionsPending = false;
    updateBrands();
    filterGames(false);
  }
  function updateQueueMarks(queue) {
    var previous = queuePhases;
    queuePhases = new Map();
    verificationEntries.clear();
    (queue.verification || []).forEach(function (entry) { verificationEntries.set(entry.gameId,entry); });
    blockedReasons.clear();
    (queue.blocked || []).forEach(function (batch) {
      queuePhases.set(batch.gameId, 'blocked');
      if (batch.failureDetail) blockedReasons.set(batch.gameId, batch.failureDetail);
    });
    pendingGameIds.clear();
    queue.pending.forEach(function (batch) {
      pendingGameIds.add(batch.gameId);
      queuePhases.set(batch.gameId, 'pending');
    });
    activeBatches(queue).forEach(function (batch) { queuePhases.set(batch.gameId, 'active'); });
    if (choosingCatalogOption()) { optionsPending = true; return; }
    // 只改标记有变化的可见选项，保留原生列表的位置和用户选择。
    Array.prototype.forEach.call(game.children, function (option) {
      var id = option.value;
      if ((progressChanges.has(id) || queuePhases.get(id) !== previous.get(id)) && catalog.has(id)) formatGameOption(option, catalog.get(id));
    });
  }
  function updateBrands() {
    var selected = brand.value, counts = new Map(), all = {total:0,seen:0};
    catalog.forEach(function (item) {
      if (workspace.isCheck(item)) return;
      var key = workspace.brandOf(item);
      var count = counts.get(key) || {total:0,seen:0};
      var seen = book && book.games[item.id] && book.games[item.id].hasCaptureHistory ? 1 : 0;
      count.total++; count.seen += seen; all.total++; all.seen += seen;
      counts.set(key,count);
    });
    function coverage(c) { return c.seen === 0 ? '从未抓取' : c.seen < c.total ? '部分抓取' : '全部抓过'; }
    function badge(c) { return book ? ' · ' + coverage(c) + ' ' + c.seen + '/' + c.total : ''; }
    brand.textContent = '';
    brand.add(new Option('全部厂牌' + (book ? ' · 已抓 ' + all.seen + '/' + all.total : ''), ''));
    var groups = {};
    Array.from(counts.keys()).sort().forEach(function (key) {
      var c = counts.get(key), option = new Option(key + badge(c), key);
      if (!book) { brand.add(option); return; }
      var label = coverage(c);
      if (!groups[label]) { groups[label] = document.createElement('optgroup'); groups[label].label = label; }
      groups[label].appendChild(option);
    });
    ['从未抓取','部分抓取','全部抓过'].forEach(function (k) { if (groups[k]) brand.appendChild(groups[k]); });
    brand.value = firstCatalog && counts.has('PG') ? 'PG' : (counts.has(selected) ? selected : '');
    if (catalog.size) firstCatalog = false;
  }
  function filterGames(resetPage) {
    var previous = game.value, search = query.value.trim().toLowerCase(), total = 0;
    var groups = order.concat('check').map(function () { return []; }), hidden = [], managed = document.documentElement.dataset.fpCapture === 'active';
    catalog.forEach(function (item) {
      var check = workspace.isCheck(item), status = statusOf(item);
      if (!check) total++;
      var included = (!brand.value || brand.value === workspace.brandOf(item)) &&
        (!filter.value || (!check && (filter.value === 'never_captured' ?
          book && book.games[item.id] && book.games[item.id].hasCaptureHistory === false : filter.value === status))) &&
        (!search || [item.name, item.nameEn, item.externalId, item.id].some(function (v) {
          return v != null && String(v).toLowerCase().indexOf(search) !== -1;
        }));
      if (included) groups[check ? order.length : Math.max(0, order.indexOf(status))].push(item);
      // 受管 Chromium 可通过原生选择器选择跨厂牌入口。
      else if (managed && /^tes-/.test(item.id)) hidden.push(item);
    });
    matches = [].concat.apply([], groups);
    var fragment = document.createDocumentFragment();
    matches.forEach(function (item) {
      fragment.appendChild(formatGameOption(new Option('', item.id), item));
    });
    if (!matches.length) fragment.appendChild(new Option('未找到符合条件的游戏', ''));
    if (hidden.length) {
      var external = document.createElement('optgroup');
      external.hidden = true;
      external.label = '采集服务指定的游戏';
      hidden.forEach(function (item) { external.appendChild(new Option(item.name, item.id)); });
      fragment.appendChild(external);
    }
    game.textContent = '';
    game.appendChild(fragment);
    if (matches.some(function (item) { return item.id === previous; })) game.value = previous;
    byId('match-count').textContent = '（' + groups.slice(0, order.length).reduce(function (n, g) { return n + g.length; }, 0) + ' / ' + total + ' 款）';
    if (resetPage) visibleCount = 24;
    if (!results.hidden) renderResults();
    workspace.refreshControls();
  }
  function batchTitle(batch) {
    if (!batch) return '—';
    var item = catalog.get(batch.gameId);
    return (item ? item.name : batch.gameId) + ' × ' + batch.quantity;
  }
  var menuNames = {rules:'规则页', paytable:'赔付表'};
  var captureActions={wait:'等候本窗回包',collect_samples:'继续采集回合',open_panels:'打开规则或赔付表',reload_entry:'补录干净入场',needs_adapter:'保留原包，待适配',review:'保留原包，待核对',ready:'归档并转换'};
  var checks = {startup:'原版入口和启动脚本', gameInfo:'游戏身份和初始化', paidRounds:'至少 8 个完整付费回合',
    winning:'留出样本有派彩',losing:'留出样本有零派彩',wallet:'逐步余额核对'};
  var verdicts = {waiting:'等待自动验算', queued:'验算已排队',running:'转换器验算中', passed:'转换器已通过',
    needs_capture:'需要补抓',needs_adapter:'需要开发适配',failed:'转换器执行失败',
    awaiting_decision:'转换台等待人工选择',ended:'已结束转换',manual_success:'已生成，含手动跳过项',base_lines:'普通局已生成，特殊玩法待核实'};
  var stages = {archive:'抓取归档完整性',client:'原版客户端资源',protocol:'启动与回合协议',
    rules:'规则和派彩复算',typescript:'TypeScript 逐局复算',service:'计算与玩家接口',delivery:'交付清单'};
  var stageStates = {passed:'已通过',running:'进行中',failed:'未通过',pending:'待核实',skipped:'含手动跳过项'};
  var panel = byId('condition-panel'), panelBody = byId('condition-body'), closeConditions = byId('condition-close');
  var owner = null, pinned = false, suppressFocus = false, leaveTimer = 0, touchTime = 0, panelKey = '';

  function countText(value, unit) {
    return Number.isSafeInteger(value) && value >= 0 ? String(value) + (unit || '') : '待核实';
  }
  function verdictText(result) {
    if (!result) return '尚无验算记录';
    var title = verdicts[result.status] || '验算状态待核实';
    if (result.stage === 'preflight' && ['needs_capture','needs_adapter','failed'].indexOf(result.status) >= 0)
      title = '归档预检' + (result.status === 'needs_capture' ? '待补抓' : result.status === 'needs_adapter' ? '待适配' : '失败');
    if (result.stage === 'conversion' && ['needs_capture','needs_adapter','failed'].indexOf(result.status) >= 0)
      title = '正式转换' + (result.status === 'needs_capture' ? '需补抓' : result.status === 'needs_adapter' ? '需适配' : '执行失败');
    if (result.status === 'running' && Number.isFinite(result.progress)) title += ' ' + result.progress + '%';
    return title;
  }
  function supplementTarget() { return Math.max(8, Math.min(9999, book.spinTarget || 0)); }
  function explainTask(batch, result, protocol, reason) {
    var adaptation = batch && batch.adaptation;
    var rule = protocol.ruleReadiness || {};
    var action = !result && (adaptation && adaptation.kind || rule.action);
    var evidence = result ? result.message : reason || (adaptation && adaptation.reason) || rule.reason || (rule.gaps || [])[0] || protocol.issue;
    var text = evidence || '';
    var label, gap, pass;
    if (result && ['manual_success','base_lines','awaiting_decision','ended'].indexOf(result.status)>=0) {
      label = verdictText(result);
      gap = result.message || label;
      pass = result.status==='awaiting_decision' ? '打开转换台，查看未通过的条件并选择下一步。' : '本次验收及人工选择记录可在转换台查看。';
    } else if (result && ['running','queued','waiting','passed'].indexOf(result.status)>=0) {
      label = verdictText(result);
      gap = result.status==='passed' ? '本次验算已有通过记录。' :
        result.status==='running' ? '转换器正在用这批归档核对游戏。' : '这批归档正在等转换器验算。';
      pass = '正式转换任务给出通过结果。试玩、特殊玩法和原站钱包可分别查看下方报告。';
    } else if (batch && batch.phase==='pending') {
      label = '等待开窗';
      gap = '轮到这款游戏且有空位时，工作台会打开窗口。';
      pass = '开窗后完成这条任务的采集要求，保存归档并通过正式转换。';
    } else if (/新局生成和原版试玩仍须验证|仍需独立生成新局/.test(text)) {
      label = '待验证本地玩法';
      var mechanics = text.match(/新局生成和原版试玩仍须验证([^。]+?)(?:与新局生成|和新局生成|。|$)/);
      gap = mechanics ? '还要在本地新开一局，验证' + mechanics[1] + '。' :
        '还要在本地开一局新游戏，验证它能自己出盘面、处理奖励并结算。';
      pass = '用原版页面开新局，以上玩法跑通，奖金和余额也能对上。';
    } else if (/原版声明未覆盖|未识别的字段|待适配的钱包扩展字段/.test(text)) {
      label = '待认清游戏数据';
      gap = '已经收到游戏回包，其中有些数据还不知道代表什么。';
      pass = '用同一局的原始记录核对这些数据的用途，转换器能读懂并算对这一局。';
    } else if (/未识别为组合符号|计奖方向|计奖规则尚未适配|盘面与派彩.*差异/.test(text)) {
      label = '待修计奖规则';
      gap = '转换器还不能按这款游戏自己的规则算出奖金。';
      pass = '用本款赔付表和原始盘面独立算出中奖结果，与游戏当时的派彩一致。';
    } else if (action==='needs_adapter' || (result && result.status==='needs_adapter') || (batch && batch.issueKind==='needs_adapter')) {
      label = '待开发适配';
      gap = '现有转换器还不能处理这批游戏数据，具体原因见原始记录。';
      pass = '修正后用这款游戏的归档重验，并通过正式转换。';
    } else if ((result && result.status==='needs_capture') || ['collect_samples','open_panels','reload_entry'].indexOf(action)>=0) {
      label = '待补采集材料';
      if (/赔付表|规则页|玩法说明/.test(text) || action==='open_panels') {
        gap = '还缺能与本次游戏版本对上的规则或赔付表正文。';
        pass = '对应页面的正文保存成功，转换器能读到里面的规则或倍率。';
      } else if (/缺少有派彩|缺有派彩|还缺有派彩/.test(text)) {
        gap = '用来验算的样本里还缺一次完整的中奖结算。';
        pass = '记录同一次启动中的中奖过程，直到奖金结清，并用这段记录通过核对。';
      } else {
        gap = text || '还需要本次启动或回合的原始记录。';
        pass = '补齐上面列出的记录，保存后重新验算。';
      }
    } else if (reason || adaptation || (result && result.status==='failed')) {
      label = '待核对原因';
      gap = text || '本次任务尚无具体原因记录。';
      pass = '根据本次记录找出中断的位置，修复后从该处重新验证。';
    } else {
      return null;
    }
    return {label:label,gap:gap,pass:pass};
  }
  function conditionModel(id, batch, verification) {
    var info = book.games[id] || {}, result = verification || (!batch && info.conversion) || null;
    var conditions = batch && batch.conditions || info.conditions || {};
    var protocol = conditions.protocol || {}, seen = conditions.observed || [], archived = conditions.archived || [];
    var target, confirmed, spin, mode = batch ? batch.spinMode : result ? result.spinMode : info.spinMode;
    if (batch) { target = batch.target; confirmed = batch.confirmed; }
    else if (result || info.captureComplete) { target = result && result.spinTarget; confirmed = result && result.spinConfirmed; }
    else if (queuePhases.has(id)) { target = info.spinTarget; confirmed = info.spinConfirmed; }
    else if (info.openCount > 0) { target = info.spinTarget || null; confirmed = info.spinConfirmed; }
    else { target = null; confirmed = null; }
    if (!batch && !verification && info.manualRecording) spin = '本窗手动采集';
    else if (Number.isSafeInteger(target) && target > 0) spin = 'Spin ' + countText(confirmed) + ' / ' + (mode === 'dynamic' ? '上限 ' : '') + target;
    else if (target === 0) spin = 'Spin ' + countText(confirmed) + ' · 手动';
    else if (!result && !batch && !info.captureComplete && !info.openCount && !queuePhases.has(id))
      spin = book.spinTarget > 0 ? (book.spinMode === 'dynamic' ? '新窗上限 ' : '新窗目标 ') + book.spinTarget + ' 次 Spin' : '新窗手动 Spin';
    else spin = '本任务 Spin 记录待核实';
    var menus = Object.keys(menuNames).map(function (key) {
      if ((conditions.reused || []).indexOf(key)>=0) return '已复用同版原件';
      if (archived.indexOf(key)>=0) return '已归档';
      if (seen.indexOf(key)>=0) return '已采集，待归档';
      if ((conditions.previous || []).indexOf(key)>=0) return '此前已采集，本次待复核';
      return (conditions.historical || []).indexOf(key)>=0 ? '已有归档，本次待复核' : '待打开';
    });
    var missing = Object.keys(checks).filter(function (key) { return !protocol.checks || protocol.checks[key] !== true; });
    var reason = batch && batch.failureDetail || (!batch && (info.reworkReason ||
      (queuePhases.get(id)==='blocked' && !info.openCount && blockedReasons.get(id)))) || '';
    var captured = !batch && info.captureComplete === true;
    var summary = spin;
    if (result) {
      summary = verdictText(result);
      var states = result.checks || {}, keys = Object.keys(stages);
      var failed = keys.find(function (k) { return states[k] === 'failed'; });
      var passed = keys.filter(function (k) { return states[k] === 'passed'; }).length;
      if (failed) summary += ' · ' + stages[failed] + '未通过';
      else if (passed) summary += ' · 已通过 ' + passed + '/7 项';
      else if (result.message && ['needs_capture','needs_adapter','failed'].indexOf(result.status) >= 0) summary += ' · ' + result.message;
      if (Number.isSafeInteger(target)) summary += ' · ' + spin;
    }
    else if (reason) summary += ' · ' + reason;
    else if (mode==='dynamic' && protocol.ruleReadiness && captureActions[protocol.ruleReadiness.action]) summary += ' · '+captureActions[protocol.ruleReadiness.action];
    else if (menus.indexOf('待打开') >= 0) summary += ' · 待打开' + Object.keys(menuNames).filter(function (_, i) {
      return menus[i] === '待打开';
    }).map(function (key) { return menuNames[key]; }).join('、');
    else if (menus.some(function (m) { return m.indexOf('本次待复核')>=0; })) summary += ' · 等待复核已采集的菜单正文';
    else if (captured) summary += ' · 已归档，待验算';
    else if (missing.length) summary += ' · 预检 ' + (6 - missing.length) + '/6，待核实' + checks[missing[0]];
    else summary += ' · ' + (protocol.archived ? '已归档' : '待归档');
    var guide = explainTask(batch,result,protocol,reason);
    if (guide && summary.indexOf(guide.label)!==0 && !(reason && guide.label==='待核对原因'))
      summary = guide.label + ' · ' + (result || reason ? summary : spin);
    return {id:id,name:(catalog.get(id) || {name:id}).name,spin:spin,menus:menus,protocol:protocol,
      mode:mode || (target == null ? book.spinMode : 'fixed'),history:info.hasCaptureHistory,
      result:result,captured:captured,archivedWindows:batch && batch.archivedWindows || 0,reason:reason,summary:summary,
      guide:guide,adaptation:batch && batch.adaptation || null};
  }
  function detailGroup(title) {
    var area = node('section','condition-group'), heading = node('h3','',title);
    area.appendChild(heading); panelBody.appendChild(area);
    return area;
  }
  function detail(area, label, value, state) {
    var row = node('div','condition-fact'), term = node('span','condition-term',label);
    row.appendChild(term); row.appendChild(node('strong','condition-value',value));
    if (state) row.dataset.state = state;
    area.appendChild(row);
  }
  function renderPanel() {
    var m = owner.conditionModel, key = JSON.stringify(m);
    if (key === panelKey) return;
    var focused = panelBody.contains(document.activeElement) && document.activeElement.getAttribute('href');
    var scroll = panelBody.scrollTop;
    panelKey = key;
    panelBody.textContent = '';
    byId('condition-title').textContent = m.name + ' · 需满足条件';
    if (m.guide) {
      var guide = detailGroup('任务进度');
      detail(guide,'当前处理',m.guide.label);
      detail(guide,'当前情况',m.guide.gap);
      detail(guide,'通过标准',m.guide.pass);
    }
    var capture = detailGroup('页面正文采集');
    detail(capture,'历次采集',m.history === true ? '有抓取记录' : m.history === false ? '从未实际抓取' : '待核实');
    detail(capture,'Spin 次数',m.spin);
    detail(capture,'采集方式',m.spin.indexOf('手动') >= 0 ? '手动' : m.mode === 'dynamic' ? '按游戏条件' : '固定局数测试');
    Object.keys(menuNames).forEach(function (key,i) {
      detail(capture,menuNames[key],m.menus[i],m.menus[i].indexOf('待')===0 || m.menus[i].indexOf('等待版本')>=0 ? 'pending' : 'passed');
    });
    if (m.reason && (!m.result || m.reason !== m.result.message)) capture.appendChild(node('p','condition-issue',m.reason));
    if (m.adaptation) capture.appendChild(node('p','condition-issue','适配记录 #'+m.adaptation.id+' · '+m.adaptation.reason));
    var p = m.protocol, checksGroup = detailGroup('本次启动的协议预检');
    Object.keys(checks).forEach(function (key) {
      var done = p.checks && p.checks[key] === true;
      detail(checksGroup,checks[key],done ? '已核实' : '待核实',done ? 'passed' : 'pending');
    });
    var stats = detailGroup('派彩样本');
    if (p.savedSample) {
      detail(stats,'同版已留存的单批样本',countText(p.savedSample.rounds,' 局')+' / '+countText(p.savedSample.steps,' 步'));
      detail(stats,'该批留出有彩 / 零彩',countText(p.savedSample.paid,' 步')+' / '+countText(p.savedSample.zero,' 步'));
    }
    detail(stats,'本次启动已闭合付费回合',countText(p.paidRounds,' 局'));
    detail(stats,'已解码步骤',countText(p.observedSteps,' 步'));
    detail(stats,'闭合有派彩 / 零派彩',countText(p.winningRounds,' 局') + ' / ' + countText(p.losingRounds,' 局'));
    detail(stats,'留出有派彩 / 零派彩',countText(p.holdoutPaidSteps,' 步') + ' / ' + countText(p.holdoutZeroSteps,' 步'));
    if (p.issue) checksGroup.appendChild(node('p','condition-issue',p.issue));
    if (m.mode === 'dynamic' || p.ruleReadiness) {
      var rule = p.ruleReadiness || {}, current = rule.current && rule.status === 'ready';
      if (Array.isArray(p.materialKinds) || rule.current && Array.isArray(rule.ruleSources)) {
        [['玩法说明文件','rules'],['符号赔付表文件','paytable']].forEach(function (item) {
          var found = Array.isArray(p.materialKinds) ? p.materialKinds.indexOf(item[1])>=0 :
            rule.ruleSources.some(function (source) { return source[item[1]] === true; });
          detail(checksGroup,item[0],found ? '已核实原件' : '待核实原件',found ? 'passed' : 'pending');
        });
      }
      detail(checksGroup,'本款游戏的计奖规则',current ? '已核实' : ({checking:'正在复核',needs_capture:'缺少样本或规则原件',needs_adapter:'需要适配',failed:'复核失败'})[rule.status] || '待核实',current ? 'passed' : 'pending');
      if (m.mode==='dynamic' && captureActions[rule.action]) detail(checksGroup,'采集动作',captureActions[rule.action]);
      (rule.gaps && rule.gaps.length ? rule.gaps : rule.reason ? [rule.reason] : []).forEach(function (gap) {
        if (gap === p.issue) return;
        if (gap === '同次启动缺少可核对的原版结构化符号赔付表，请打开赔付表并等待加载。') gap = '本次启动尚未核实包含符号倍率的原版赔付表文件。';
        if (gap === '同次启动缺少可核对的原版玩法说明，请打开规则页并等待加载。') gap = '本次启动尚未核实原版玩法说明文件。';
        checksGroup.appendChild(node('p','condition-issue',gap));
      });
    }
    var archive = detailGroup('归档');
    detail(archive,'本次采集',m.captured ? '采集条件已达标，已归档' : m.archivedWindows ?
      '已有 ' + m.archivedWindows + ' 窗原件归档' : '待完成归档',m.captured || m.archivedWindows ? 'passed' : 'pending');
    detail(archive,'协议预检证据',p.archived ? '已归档' : p.observed ? '已核实，待归档' : '待核实');
    var r = m.result || {}, conversion = detailGroup('转换器验算');
    detail(conversion,'验算结论',verdictText(m.result),r.status === 'passed' ? 'passed' : '');
    window.gameAcceptance(r.checks).forEach(function(line){conversion.appendChild(node('p','condition-issue',line));});
    if (r.message) conversion.appendChild(node('p','condition-issue',r.message));
    Object.keys(stages).forEach(function (key) {
      var phase = r.checks && r.checks[key] || 'pending';
      detail(conversion,stages[key],stageStates[phase] || '待核实',phase);
    });
    var job = String(r.jobId || '');
    if (/^[1-9]\d*$/.test(job)) {
      var links = node('div','condition-links');
      function link(label,path) {
        var a = node('a','text-button',label);
        a.href = path; a.target = '_blank'; a.rel = 'noopener'; links.appendChild(a);
      }
      if (r.reportUrl) link('查看验算报告','/api/conversion/jobs/'+job+'/report');
      if (r.manifestUrl) link('交付清单','/api/conversion/jobs/'+job+'/manifest');
      link('打开转换任务','/conversion.html#job-'+job);
      conversion.appendChild(links);
    }
    if (focused) {
      var replacement = Array.prototype.find.call(panelBody.querySelectorAll('a'),function (a) { return a.getAttribute('href') === focused; });
      (replacement || closeConditions).focus({preventScroll:true});
    }
    panelBody.scrollTop = scroll;
  }
  function placePanel() {
    if (!owner) return;
    if (!document.documentElement.contains(owner) || !owner.offsetWidth) { hideConditions(false); return; }
    var rect = owner.getBoundingClientRect(), gap = 8, viewport = window.visualViewport;
    var x = viewport ? viewport.offsetLeft : 0, y = viewport ? viewport.offsetTop : 0;
    var width = viewport ? viewport.width : document.documentElement.clientWidth;
    var height = viewport ? viewport.height : window.innerHeight;
    var right = x + width, bottom = y + height;
    if (rect.bottom < y || rect.top > bottom || rect.right < x || rect.left > right) { hideConditions(false); return; }
    var boxWidth = Math.min(430,width - gap * 2);
    var left = Math.max(x+gap,Math.min(rect.left,right - boxWidth - gap));
    var below = bottom - rect.bottom - 2*gap, above = rect.top - y - 2*gap, top, space;
    if (width >= 800 && (rect.right + boxWidth + 2*gap <= right || rect.left >= x + boxWidth + 2*gap)) {
      left = rect.right + boxWidth + 2*gap <= right ? rect.right + gap : rect.left - gap - boxWidth;
      space = height - gap*2;
      top = Math.max(y+gap,Math.min(rect.top,bottom - Math.min(570,space) - gap));
    } else if (Math.max(above,below) >= 150) {
      space = Math.max(above,below);
      top = below >= above ? rect.bottom + gap : rect.top - gap - Math.min(570,space);
    } else {
      // 横屏或键盘压缩视口时，让正文和关闭按钮共用剩余的可见高度。
      space = height - gap*2; top = y + gap;
    }
    panel.style.left = Math.round(left) + 'px'; panel.style.top = Math.round(top) + 'px';
    panel.style.width = Math.floor(boxWidth) + 'px'; panel.style.maxHeight = Math.floor(Math.min(570,space)) + 'px';
  }
  function hideConditions(restore) {
    if (!owner) return;
    var original = owner;
    owner = null; pinned = false; panelKey = ''; clearTimeout(leaveTimer); panel.hidden = true;
    original.setAttribute('aria-expanded','false');
    if (restore && document.documentElement.contains(original)) {
      suppressFocus = true; original.focus(); suppressFocus = false;
    }
  }
  function openConditions(button) {
    clearTimeout(leaveTimer);
    if (owner !== button) { hideConditions(false); panelBody.scrollTop = 0; owner = button; }
    owner.setAttribute('aria-expanded','true'); panel.hidden = false; renderPanel(); placePanel();
  }
  function scheduleHide() {
    clearTimeout(leaveTimer);
    if (!pinned) leaveTimer = setTimeout(function () {
      if (owner && document.activeElement !== owner && !panel.contains(document.activeElement)) hideConditions(false);
    },180);
  }
  function bindTrigger(button) {
    button.type = 'button'; button.setAttribute('aria-haspopup','dialog');
    button.setAttribute('aria-controls',panel.id); button.setAttribute('aria-expanded','false');
    button.addEventListener('mouseenter',function () { if (Date.now()-touchTime>700) openConditions(button); });
    button.addEventListener('mouseleave',scheduleHide);
    button.addEventListener('focus',function () { if (!suppressFocus && Date.now()-touchTime>700) openConditions(button); });
    button.addEventListener('click',function () {
      if (owner === button && pinned) { hideConditions(false); return; }
      openConditions(button); pinned = true;
    });
  }
  function updateEntry(host, model) {
    host.hidden = !model;
    if (!model) { if (host.contains(owner)) hideConditions(false); return; }
    var button = host.querySelector('.condition-trigger');
    if (!button) {
      button = node('button','condition-trigger','需满足条件'); bindTrigger(button);
      host.appendChild(button);
      var text = node('span','condition-summary');
      text.addEventListener('mouseenter',function () { if (Date.now()-touchTime>700) openConditions(button); });
      text.addEventListener('mouseleave',scheduleHide);
      host.appendChild(text);
    }
    if (button.conditionModel && button.conditionModel.id !== model.id && owner === button) hideConditions(false);
    button.conditionModel = model;
    var summary = host.querySelector('.condition-summary');
    if (summary.textContent !== model.summary) summary.textContent = model.summary;
    var supplement = host.querySelector('.supplement-button');
    if (model.result && model.result.status === 'needs_capture' && model.captured && !queuePhases.has(model.id)) {
      if (!supplement) {
        supplement = node('button','queue-action supplement-button'); supplement.type = 'button';
        supplement.addEventListener('click',function () {
          var id = button.conditionModel.id, target = supplementTarget();
          supplement.disabled = true;
          mutate({action:'supplement',gameId:id,target:target},function () {
            note.textContent = (catalog.get(id) || {name:id}).name + ' 已加入补抓队列，本窗上限 ' + target + ' 次 Spin。';
          }).then(function () { supplement.disabled = false; });
        });
        host.appendChild(supplement);
      }
      supplement.textContent = '补抓并重验（最多 ' + supplementTarget() + ' 次 Spin）';
    } else if (supplement) host.removeChild(supplement);
    if (owner === button) { renderPanel(); placePanel(); }
  }
  closeConditions.addEventListener('click',function () { hideConditions(true); });
  panel.addEventListener('mouseenter',function () { clearTimeout(leaveTimer); });
  panel.addEventListener('mouseleave',scheduleHide);
  document.addEventListener('touchstart',function () { touchTime = Date.now(); },{passive:true});
  document.addEventListener('click',function (event) {
    if (owner && !owner.contains(event.target) && !panel.contains(event.target)) hideConditions(false);
  });
  document.addEventListener('focusin',function (event) {
    if (owner && event.target !== owner && !panel.contains(event.target)) hideConditions(false);
  });
  document.addEventListener('keydown',function (event) {
    if (!owner) return;
    if (event.key === 'Escape') { event.preventDefault(); hideConditions(panel.contains(document.activeElement)); return; }
    if (event.key !== 'Tab') return;
    var active = document.activeElement, controls = panel.querySelectorAll('button,a');
    if (active === owner && !event.shiftKey) { event.preventDefault(); controls[0].focus(); }
    else if (active === controls[0] && event.shiftKey) { event.preventDefault(); hideConditions(true); }
    else if (active === controls[controls.length-1] && !event.shiftKey) hideConditions(true);
  });
  window.addEventListener('resize',placePanel);
  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize',placePanel);
    window.visualViewport.addEventListener('scroll',placePanel);
  }
  document.addEventListener('scroll',function (event) {
    if (owner && event.target !== panelBody && !panel.contains(event.target)) placePanel();
  },true);
  function counts(id) {
    var info = book && book.games[id] || {};
    var mounted = Math.max(0, info.mountedCount || 0), ready = Math.min(mounted, Math.max(0, info.readyCount || 0));
    return {mounted:mounted, ready:ready, reserved:Math.max(0, (info.openCount || 0) - mounted)};
  }
  function liveBadges(row, id) {
    var n = counts(id);
    row.dataset.openCount = String(n.mounted); row.dataset.readyCount = String(n.ready);
    var box = node('span', 'window-badges');
    if (row.classList.contains('game-result') && queuePhases.has(id))
      box.appendChild(node('span', 'queue-badge', queueLabels[queuePhases.get(id)]));
    function progress(stage, label, count) {
      if (!count) return;
      var tag = node('span', 'mount-progress', label + ' ×' + count);
      tag.dataset.stage = stage;
      box.appendChild(tag);
    }
    if (n.mounted) box.appendChild(node('span', 'mount-badge', '已开窗 ×' + n.mounted));
    progress('loading', '加载中', n.mounted - n.ready);
    progress('ready', '进行中', n.ready);
    progress('reserved', '开窗中', n.reserved);
    return box;
  }
  function updateResultCounts() {
    Array.prototype.forEach.call(list.querySelectorAll('.game-result'), function (row) {
      var old = row.querySelector('.window-badges');
      if (old) old.parentNode.replaceChild(liveBadges(row, row.dataset.gameId), old);
      updateGameRemoval(row.parentNode.querySelector('.queue-remove'),row.dataset.gameId);
    });
  }
  function gameRemoval(id) {
    var info = book && book.games[id], check = verificationEntries.get(id);
    if (info && info.queueThrough) return {action:'removeGame', gameId:id, through:info.queueThrough};
    if (check && check.scope) return {action:'removeVerification', gameId:id, scope:check.scope, jobId:check.jobId || null};
    return null;
  }
  function updateGameRemoval(button,id) {
    var action = gameRemoval(id), item = catalog.get(id) || {name:id};
    button.hidden = !action;
    if (!action) return;
    button.setAttribute('aria-label','移出队列 '+item.name);
    button.title = action.action==='removeVerification' ? '移出工作台队列，验算记录保存在转换台。' : '移出这款游戏的开窗任务，已打开的窗口继续录制。';
  }
  function removeFromQueue(button,id,action) {
    if (!action || button.disabled) return;
    button.disabled = true;
    var name = (catalog.get(id) || {name:id}).name;
    mutate(action,function (data) {
      var label = action.action === 'remove' ? name+'的这条任务' : name;
      note.textContent = label+'已移出队列。'+(data.games[id] && data.games[id].openCount ? '已打开的窗口继续录制。' : '');
    }).then(function () { button.disabled = false; });
  }
  function batchRemovalButton(batch) {
    var button = node('button','queue-remove','移出队列');
    button.type = 'button';
    button.setAttribute('aria-label','移出队列 '+batchTitle(batch));
    button.title = '移出本批次，已打开的窗口继续录制。';
    var action = {action:'remove',id:batch.id};
    if (batch.opening) action.through = book.games[batch.gameId].queueThrough;
    button.addEventListener('click',function () { removeFromQueue(button,batch.gameId,action); });
    return button;
  }
  function activeBatches(q) {
    return q.active || (q.current ? [q.current] : []);
  }
  function nextBatch(q) {
    if (!q) return null;
    if (Object.prototype.hasOwnProperty.call(q, 'next')) return q.next;
    var active = activeBatches(q);
    return q.pending.find(function (b) {
      var c = counts(b.gameId);
      return !(c.mounted + c.reserved) && !active.some(function (a) { return a.gameId === b.gameId; });
    });
  }
  function openCount() {
    return Math.max(occupiedCount, workspace.localCount());
  }
  function available() {
    return Math.max(0, Math.min(workspace.remaining(), book.maxWindows - openCount()));
  }
  function controls() {
    var item = catalog.get(game.value), valid = item && !workspace.isCheck(item);
    renderCover(byId('selected-game-cover'), item);
    var ready = !!book && navigator.onLine !== false, writable = ready && !updating;
    editor.disabled = !valid || !writable;
    var info = valid && book && book.games[game.value];
    updateGameRemoval(byId('remove-selected'),game.value);
    var currentBatch = valid && book && activeBatches(book.queue).find(function (b) { return b.gameId===game.value; });
    updateEntry(byId('selected-conditions'), valid && book ? conditionModel(game.value,currentBatch,null) : null);
    byId('short-spin-help').hidden = !(book && book.spinTarget > 0 && book.spinTarget < 8);
    if (byId('short-spin-help').hidden) spinTarget.removeAttribute('aria-describedby');
    else spinTarget.setAttribute('aria-describedby','short-spin-help');
    byId('set-eight-spins').disabled = !writable;
    editor.value = info && info.manualStatus ? info.manualStatus : (ready && valid ? 'auto' : '');
    var complete = editor.querySelector('option[value="completed"]');
    complete.disabled = !valid || !info || !(info.canComplete || (info.status === 'completed'));
    var limit = book && book.maxWindows;
    byId('max-windows').textContent = limit || '—';
    byId('max-minus').disabled = !writable || limit <= Math.max(1, openCount());
    byId('max-plus').disabled = !writable;
    var automatic = editor.options[editor.options.length - 1];
    var autoStatus = valid && book ? (info ? info.autoStatus : 'unseen') : '';
    formatStatusOption(automatic, autoStatus, autoStatus ? '跟随记录（' + labels[autoStatus] + '）' : '跟随抓取记录');
    [game, filter, editor].forEach(function (select) {
      var selected = select.options[select.selectedIndex];
      select.dataset.status = selected ? selected.dataset.status || '' : '';
    });
    auto.disabled = !writable;
    spinMode.disabled = !ready;
    byId('spin-target-label').textContent = spinMode.value === 'fixed' ? '每窗 Spin 次数' : '每窗 Spin 上限';
    byId('queue-guide').textContent = book && !book.spinTarget ? '手动采集时，请打开规则页和赔付表，再关窗保存。' :
      spinMode.value === 'fixed' ? '固定局数测试会执行设定次数，归档后由转换器验算。' :
      '正常采集至本窗 Spin 上限。遇到玩法或结算问题时保留窗口，可在游戏问题队列查看原因。';
    numericInputs.forEach(function (input) { input.disabled = !ready; });
    loadInput.disabled = !ready || !Number.isSafeInteger(book.loadConcurrency);
    byId('enqueue').disabled = !valid || !writable;
    var next = book && nextBatch(book.queue);
    var free = book ? available() : 0, canFit = next && free > 0;
    var awaitingRecorder = book && book.captureAvailable === false;
    var groups=book && book.resumeGroups || (book && book.resume ? [book.resume] : []);
    var key=JSON.stringify(groups), resumeButton=byId('resume-interrupted');
    if (key!==resumeOptionsKey) {
      var selected=resumeGroup.value;
      resumeGroup.textContent='';
      groups.forEach(function (group,index) {
        var names=group.windows.map(function (w) {return (catalog.get(w.gameId) || {name:w.gameId}).name;});
        var option=new Option((index ? '较早批次' : '最近批次')+' · '+names.length+' 窗 · '+names.slice(0,2).join('、'),group.group);
        option.title=names.join('、');
        resumeGroup.add(option);
      });
      if (groups.some(function (g) { return g.group===selected; })) resumeGroup.value=selected;
      resumeOptionsKey=key;
    }
    resumeGroup.hidden=groups.length<2;
    var resume=groups.find(function (g) {return g.group===resumeGroup.value;});
    resumeButton.hidden = !resume;
    if (resume) {
      var rows = resume.windows;
      resumeButton.textContent = (groups.length>1 ? '续抓所选批次' : '续抓上次中断的窗口')+'（'+rows.length+'）';
      resumeButton.disabled = !writable || awaitingRecorder || launching || workspace.commandBusy();
      resumeButton.title = '按剩余次数加入队列。' + rows.map(function (row) {
        return (catalog.get(row.gameId) || {name:row.gameId}).name+' 剩余 '+row.remaining+' 次';
      }).join('、');
    }
    var title = !book ? '正在读取队列' : awaitingRecorder ? '正在等待录制器确认窗口状态' : !next ? '没有可启动的待处理游戏' : !canFit ?
      '窗口已满，空位释放后自动启动' : '将打开 ' + batchTitle(next);
    var start = byId('start-next');
    start.disabled = !writable || awaitingRecorder || !!launching || !next || !catalog.has(next.gameId) || !canFit || workspace.commandBusy();
    start.title = title;
  }
  function renderQueue() {
    var q = book.queue, active = activeBatches(q), blocked = q.blocked || [], next = nextBatch(q);
    var pending = q.pending, details = byId('queue-details'), list = byId('queue-list');
    auto.checked = q.autoEnqueue;
    renderCover(byId('next-game-cover'), next && catalog.get(next.gameId));
    byId('next-batch').textContent = next ? batchTitle(next) + (next.priority ? '（优先重试）' : '') : '暂无待开游戏';
    var verifications = q.verification || [];
    byId('current-batch').textContent = '排队 ' + pending.length + '　执行 ' + active.length + '　待重试 ' + blocked.length +
      (verifications.length ? '　转换验算 ' + verifications.length : '');
    if (details.hidden) {
      if (owner && details.contains(owner)) hideConditions(false);
      return;
    }
    var view = byId('queue-filter').value;
    if ((view === 'all' || view === 'blocked') && q.retryPositions && q.retryPositions.length) {
      var pinned = new Set();
      blocked = blocked.slice();
      q.retryPositions.forEach(function (row) {
        row.retries.forEach(function (id) { pinned.add(id); });
        blocked.splice(row.position,0,row.batch);
      });
      active = active.filter(function (b) { return !pinned.has(b.id); });
      pending = pending.filter(function (b) { return !pinned.has(b.id); });
    }
    var groups = [{id:'pending', rows:pending}, {id:'active', rows:active}, {id:'blocked', rows:blocked},
      {id:'verification',rows:verifications}].filter(function (group) {
      return view === 'all' || group.id === view;
    });
    var total = groups.reduce(function (sum, group) { return sum + group.rows.length; }, 0);
    var pageCount = Math.max(1, Math.ceil(total / pageSize));
    queuePage = Math.max(0, Math.min(queuePage, pageCount - 1));
    var offset = queuePage * pageSize, visible = [];
    groups.forEach(function (group) {
      var begin = Math.min(group.rows.length, offset);
      offset -= begin;
      var end = Math.min(group.rows.length, begin + pageSize - visible.length);
      for (var i = begin; i < end; i++) visible.push({batch:group.rows[i], group:group.id});
    });
    byId('queue-page').textContent = (queuePage + 1) + ' / ' + pageCount;
    byId('queue-page').parentNode.hidden = pageCount === 1;
    byId('queue-prev').disabled = !queuePage;
    byId('queue-next').disabled = queuePage >= pageCount - 1;
    function waitingForMenus(batch) {
      var conditions = batch.conditions;
      return batch.target > 0 && batch.confirmed >= batch.target && conditions && conditions.missing.length > 0;
    }
    function canLocate(batch) {
      return counts(batch.gameId).mounted > 0 || batch.ownedByTab && batch.windowIds.some(function (id) {
        return batch.closedWindowIds.indexOf(id) < 0;
      });
    }
    var key = JSON.stringify([view, next && next.id, visible.map(function (entry) {
      var b = entry.batch;
      if (entry.group === 'verification') return [entry.group,b.gameId,b.scope,b.jobId];
      return [b.id,b.phase,b.issueKind,entry.group,b.priority,batchTitle(b),b.target,b.lastAttempt,b.opening,
        waitingForMenus(b),canLocate(b),b.needsNewBudget,b.needsNewBudget && book.spinTarget,b.windowIds,
        b.opening && book.games[b.gameId].queueThrough];
    })]);
    function rowModel(entry) {
      var verification = entry.group === 'verification';
      return conditionModel(entry.batch.gameId,verification ? null : entry.batch,verification ? entry.batch : null);
    }
    if (key === visibleQueueKey) {
      visible.forEach(function (entry, i) { updateEntry(list.children[i].querySelector('.condition-entry'),rowModel(entry)); });
      return;
    }
    var oldRow = owner && owner.closest('#queue-list .batch-row'), focusedTrigger = oldRow && document.activeElement === owner;
    visibleQueueKey = key;
    var fragment = document.createDocumentFragment();
    visible.forEach(function (entry) {
      var batch = entry.batch, group = entry.group, row = node('li', 'batch-row');
      row.dataset.gameId = batch.gameId; row.dataset.phase = group;
      if (group === 'verification') {
        row.appendChild(node('span','queue-state','转换验算'));
        row.appendChild(node('strong','batch-name',(catalog.get(batch.gameId) || {name:batch.gameId}).name));
        var verdict = node('div','condition-entry');
        updateEntry(verdict,rowModel(entry));
        row.appendChild(verdict);
        if (batch.scope) {
          var dismiss = node('button','queue-remove','移出队列');
          dismiss.type = 'button';
          updateGameRemoval(dismiss,batch.gameId);
          dismiss.addEventListener('click',function () {
            removeFromQueue(dismiss,batch.gameId,{action:'removeVerification',gameId:batch.gameId,scope:batch.scope,jobId:batch.jobId || null});
          });
          row.appendChild(dismiss);
        }
        fragment.appendChild(row);
        return;
      }
      row.dataset.batchId = batch.id;
      var phase = group === 'blocked' ? batch.phase : group;
      var state = {active:'执行中', pending:'排队中', unmet:'未达标', failed:'失败'}[phase];
      if (group==='blocked' && batch.issueKind==='needs_adapter') state='待适配';
      if (group==='blocked' && ['awaiting_reconciliation','reward_unsettled','settlement_mismatch'].includes(batch.issueKind)) state='待对账';
      if (group==='blocked' && batch.issueKind==='review') state='待核对';
      if (group === 'active' && waitingForMenus(batch)) { phase = 'menus'; state = '待打开菜单'; }
      if (batch.priority && group === 'pending') state = '优先重试';
      var badge = node('span', 'queue-state', state);
      badge.dataset.phase = phase;
      row.appendChild(badge);
      var identity = node('span', 'batch-game');
      if (window.gameCover) identity.appendChild(window.gameCover.create(catalog.get(batch.gameId) || {name:batch.gameId}));
      var name = node('strong', 'batch-name', batchTitle(batch));
      if (next && batch.id === next.id) name.appendChild(node('span', 'queue-next-mark', '下一款'));
      identity.appendChild(name);
      row.appendChild(identity);
      var progress = node('div', 'condition-entry');
      updateEntry(progress,rowModel(entry));
      row.appendChild(progress);
      var actions = node('div','batch-actions');
      if (group === 'active' && canLocate(batch)) {
        var locate = node('button','queue-action','定位窗口');
        locate.type = 'button';
        locate.setAttribute('aria-label','定位窗口 ' + batchTitle(batch));
        locate.addEventListener('click',function () {
          locate.disabled = true;
          workspace.focusGame(batch.gameId, batch.windowIds).catch(function (error) {
            note.textContent = error.message;
          }).then(function () { locate.disabled = false; });
        });
        actions.appendChild(locate);
      }
      if (group === 'blocked') {
        var button = node('button','queue-action',batch.opening ? '开窗中' : '优先重试');
        var newBudget = batch.needsNewBudget === true;
        var manual = newBudget && book.spinTarget === 0 && batch.quantity === 1 && batch.issueKind === 'capture_limit';
        if (newBudget && !batch.opening) button.textContent = book.spinTarget > 0 ? '重新采集（最多 ' + book.spinTarget + ' 次）' : manual ? '手动补录（0 次自动 Spin）' : '请先设置新窗上限';
        button.type = 'button';
        button.disabled = ['awaiting_reconciliation','reward_unsettled','settlement_mismatch'].includes(batch.issueKind) || !!batch.opening || newBudget && !book.spinTarget && !manual;
        if (['awaiting_reconciliation','reward_unsettled','settlement_mismatch'].includes(batch.issueKind)) {
          button.textContent = batch.issueKind === 'reward_unsettled' ? '待奖励结清' : '待对账后重试';
          button.title = batch.failureDetail || '上一窗尚未核实结算，暂不开新窗，避免重复扣注。';
        }
        button.setAttribute('aria-label', button.textContent + ' ' + batchTitle(batch));
        button.addEventListener('click', function () {
          button.disabled = true;
          var action = {action:'retry',id:batch.id,afterAttempt:batch.lastAttempt || null};
          if (newBudget) action.target = book.spinTarget;
          if (manual) action.manual = true;
          mutate(action).then(function () { button.disabled = false; });
        });
        actions.appendChild(button);
      }
      if (book.games[batch.gameId].queueThrough || group==='pending' && !batch.target)
        actions.appendChild(batchRemovalButton(batch));
      row.appendChild(actions);
      fragment.appendChild(row);
    });
    if (!total) fragment.appendChild(node('li', 'queue-empty', view === 'all' ? '暂无任务，选择游戏后点击“加入队列”。' : '当前没有此状态的任务。'));
    list.textContent = ''; list.appendChild(fragment);
    if (oldRow) {
      var same = Array.prototype.find.call(list.children,function (row) {
        return row.dataset.gameId === oldRow.dataset.gameId && row.dataset.batchId === oldRow.dataset.batchId;
      });
      if (!same) hideConditions(false);
      else {
        owner = same.querySelector('.condition-trigger');
        if (focusedTrigger) owner.focus({preventScroll:true});
        openConditions(owner);
      }
    }

  }
  var previewAnchor=null;
  function hidePreview() { previewAnchor=null; preview.hidden=true; }
  function placePreview() {
    if (!previewAnchor) return;
    var rect=previewAnchor.getBoundingClientRect(), clip=list.getBoundingClientRect();
    if (!list.contains(previewAnchor) || rect.bottom<=Math.max(0,clip.top) || rect.top>=Math.min(innerHeight,clip.bottom)) {
      hidePreview(); return;
    }
    var width = preview.offsetWidth, height = preview.offsetHeight;
    var left = rect.right + 8 + width <= document.documentElement.clientWidth ? rect.right + 8 : rect.left - width - 8;
    preview.style.left = Math.max(6, Math.min(left, document.documentElement.clientWidth - width - 6)) + 'px';
    preview.style.top = Math.max(6, Math.min(rect.top, window.innerHeight - height - 6)) + 'px';
  }
  function showPreview(img, item) {
    if (!img || img.hidden || !img.naturalWidth) return;
    previewAnchor=img;
    var pic = preview.querySelector('img');
    pic.src = img.src;
    preview.querySelector('span').textContent = item.logoUrl ? item.name : item.brand + ' · 厂牌标识（' + item.name + '暂无专属封面）';
    preview.hidden = false;
    placePreview();
  }
  function resultButton(item) {
    var row = node('button', 'game-result');
    row.type = 'button';
    row.dataset.gameId = item.id;
    row.setAttribute('aria-pressed', String(game.value === item.id));
    var cover = node('span', 'result-cover'), img;
    cover.appendChild(node('span', '', workspace.brandOf(item)));
    if (item.logoUrl || item.brandLogoUrl) {
      img = node('img');
      img.alt = item.logoUrl ? item.name + '封面' : item.brand + '厂牌标识';
      img.addEventListener('error', function () { img.hidden = true; cover.title = '暂无封面'; });
      img.src = item.logoUrl || item.brandLogoUrl;
      cover.appendChild(img);
      if(!item.logoUrl)cover.appendChild(node('small','game-cover-brand','厂牌'));
      cover.title = '点击放大，点击游戏名称选择';
      cover.addEventListener('click', function (event) {
        if (!pickerOpen) return;
        event.stopPropagation();
        showPreview(img, item);
      });
      row.addEventListener('mouseenter', function () { showPreview(img, item); });
      row.addEventListener('focus', function () { showPreview(img, item); });
      row.addEventListener('mouseleave', hidePreview);
      row.addEventListener('blur', hidePreview);
    } else if (window.gameCover && window.gameCover.platformMark(item)) {
      cover=window.gameCover.create(item,row);
      cover.classList.add('result-cover');
    } else cover.title = '暂无封面';
    row.appendChild(cover);
    var desc = node('span', 'result-info');
    desc.appendChild(node('strong', '', item.name));
    desc.appendChild(node('small', '', workspace.brandOf(item) + (item.externalId == null ? '' : ' · #' + item.externalId)));
    desc.appendChild(liveBadges(row, item.id));
    row.appendChild(desc);
    var status = statusOf(item);
    var pill = node('span', 'status-pill', labels[status] || '读取中');
    pill.dataset.status = status;
    row.appendChild(pill);
    row.addEventListener('click', function () {
      game.value = item.id;
      if (pickerOpen) {
        toggleResults(false);
        game.focus();
      }
      selected();
      if (img && !results.hidden) showPreview(img, item);
    });
    var card = node('div','result-card');
    card.appendChild(row);
    var remove = node('button','queue-remove','移出队列');
    remove.type = 'button';
    updateGameRemoval(remove,item.id);
    remove.addEventListener('click',function () { removeFromQueue(remove,item.id,gameRemoval(item.id)); });
    card.appendChild(remove);
    return card;
  }
  function renderResults() {
    hidePreview();
    var rows = matches.filter(function (item) { return pickerOpen || !workspace.isCheck(item); });
    list.textContent = '';
    rows.slice(0, visibleCount).forEach(function (item) { list.appendChild(resultButton(item)); });
    byId('results-count').textContent = (brand.value || '全部厂牌') + ' · ' + (labels[filter.value] || '全部状态') + '　' + rows.length + ' 款';
    if (!rows.length) list.appendChild(node('p', 'queue-empty', '没有符合条件的游戏'));
    byId('more-results').hidden = rows.length <= visibleCount;
  }
  function toggleResults(open) {
    results.hidden = !open;
    if (!open) pickerOpen = false;
    browse.setAttribute('aria-expanded', String(open));
    game.setAttribute('aria-expanded', String(!results.hidden && pickerOpen));
    if (open) renderResults();
    else {
      hidePreview();
      if (optionsPending) setTimeout(flushOptions,0);
    }
  }
  function openPicker(event) {
    if (!window.gameCover || game.disabled) return;
    event.preventDefault();
    if (pickerOpen && !results.hidden) { toggleResults(false); game.focus(); return; }
    pickerOpen = true;
    toggleResults(true);
    var first = list.querySelector('[aria-pressed="true"]') || list.querySelector('button');
    if (first) first.focus();
  }
  game.addEventListener('mousedown', function (event) { if (event.button === 0) openPicker(event); });
  var touchStart;
  game.addEventListener('touchstart', function (event) { touchStart = event.touches[0]; }, {passive:true});
  game.addEventListener('touchend', function (event) {
    var point = event.changedTouches[0];
    if (touchStart && point && Math.abs(point.clientX-touchStart.clientX)<10 && Math.abs(point.clientY-touchStart.clientY)<10) openPicker(event);
    touchStart=null;
  }, {passive:false});
  game.addEventListener('keydown', function (event) {
    if (event.key===' ' || event.key==='Enter' || event.key==='F4' || event.key==='ArrowDown' && event.altKey) openPicker(event);
  });
  results.addEventListener('keydown', function (event) {
    if (event.key==='Escape' && pickerOpen) { toggleResults(false); game.focus(); }
  });
  function renderWindowResults(rows) {
    var key = JSON.stringify(rows);
    if (windowResultsKey === key) return;
    windowResultsKey = key;
    var latest = byId('latest-closed-windows'), older = byId('older-closed-windows'), more = older.querySelector('ol');
    var titles = {reconciliation:'待对账',needs_adapter:'待适配',review:'待核对',failed:'采集失败',success:'本窗达标',
      interrupted:'录制中断',not_entered:'未进入游戏',closed:'已关闭'};
    latest.textContent = '';
    more.textContent = '';
    rows.forEach(function (result, index) {
      var item = node('li','window-result'), line = node('div','window-result-heading');
      var game = catalog.get(result.gameId);
      item.dataset.gameId = result.gameId;
      var state = node('span','window-result-state',titles[result.status] || '已关闭');
      state.dataset.state = result.status;
      line.appendChild(node('strong','',game ? game.name : result.gameId));
      line.appendChild(state);
      var counts = ['本窗新增 ' + result.confirmed + ' 次 Spin'];
      if (result.carried) counts.push('续抓前 ' + result.carried + ' 次');
      counts.push((result.spinMode==='dynamic' ? '上限 ' : '目标 ') + result.target + ' 次');
      counts.push(result.archived ? '原件已归档' : '归档待确认');
      if (result.sequence != null) counts.push('批次 #' + result.sequence);
      line.appendChild(node('span','window-result-progress',counts.join(' · ')));
      item.appendChild(line);
      item.appendChild(node('p','window-result-reason',result.reason));
      (index < 3 ? latest : more).appendChild(item);
    });
    older.hidden = rows.length <= 3;
    if (!older.hidden) older.querySelector('summary').textContent = '查看更早的 ' + (rows.length - 3) + ' 条关窗记录';
    byId('recent-window-results').hidden = !rows.length;
  }
  function accept(data, force) {
    if (!data || !data.games || !data.queue || !Array.isArray(data.queue.pending)) throw new Error('游戏处理清单格式无效');
    var states = JSON.stringify(Object.keys(data.games).map(function (id) { return [id, data.games[id].status, data.games[id].hasCaptureHistory]; }));
    var mounts = JSON.stringify(Object.keys(data.games).filter(function (id) {
      var game = data.games[id]; return game.openCount || game.mountedCount;
    }).map(function (id) { var game = data.games[id]; return [id, game.openCount, game.mountedCount, game.readyCount]; }));
    var batches = JSON.stringify(data.queue), queueChanged = batches !== queueKey, changed = mounts !== windowsKey;
    progressChanges.clear();
    occupiedCount = 0;
    Object.keys(data.games).forEach(function (id) {
      var old = book && book.games[id], now = data.games[id];
      occupiedCount += Math.max(now.openCount || 0, now.mountedCount || 0);
      if (!old || old.spinCount !== now.spinCount || old.spinConfirmed !== now.spinConfirmed || old.spinTarget !== now.spinTarget) progressChanges.add(id);
    });
    if (Number.isSafeInteger(data.loadConcurrency) && (!book || data.loadConcurrency !== book.loadConcurrency)) {
      try { localStorage.setItem(loadStorageKey,String(data.loadConcurrency)); } catch (_) { /* 仍使用服务端设置。 */ }
    }
    book = data;
    if (workspace.recoverFailedEntries) workspace.recoverFailedEntries(data);
    if (!settingWrites.has(spinTarget)) spinMode.value = data.spinMode || 'fixed';
    loadInput.max = String(data.maxWindows);
    workspace.setWindowLimits(data.maxWindows, data.loadConcurrency);
    if (queueChanged || progressChanges.size) updateQueueMarks(data.queue);
    numericInputs.forEach(function (input) {
      if (!settingWrites.has(input) && document.activeElement !== input) input.value = savedValue(input);
    });
    if (states !== statusesKey || force) { statusesKey = states; optionsPending = true; }
    if (optionsPending) flushOptions();
    if ((queueChanged || changed) && !results.hidden) updateResultCounts();
    windowsKey = mounts;
    queueKey = batches; renderQueue();
    renderWindowResults(data.recentWindowResults || []);
    byId('capture-status').textContent = data.captureAvailable === false ? '录制器暂未连接，正在等待窗口状态同步。' : '';
    workspace.refreshControls();
    scheduleDispatch();
  }
  function refresh() {
    if (!catalog.size) return;
    if (reading || updating) { refreshQueued = true; return; }
    var version = revision;
    reading = true; refreshQueued = false;
    workspace.request('/api/worklist', 'GET').then(function (data) {
      if (version === revision) accept(data, false);
    }).catch(function (error) {
      if (version === revision) byId('capture-status').textContent = '状态与队列暂未同步：' + error.message;
    }).then(function () {
      reading = false;
      if (refreshQueued && !updating) refresh();
    });
  }
  function mutate(body, done) {
    revision++;
    updating++;
    controls();
    mutations = mutations.then(function () {
      return workspace.request('/api/worklist', 'POST', body).then(function (data) {
        accept(data, false);
        note.textContent = '';
        if (done) done(data);
      }).catch(function (error) {
        note.textContent = error.message;
        if (book) auto.checked = book.queue.autoEnqueue;
      }).then(function () {
        updating--;
        controls();
        if (!updating) refresh();
      });
    });
    return mutations;
  }
  function reflectSelection() {
    workspace.refreshControls();
    Array.prototype.forEach.call(list.querySelectorAll('[data-game-id]'), function (row) {
      row.setAttribute('aria-pressed', String(row.dataset.gameId === game.value));
    });
  }
  function advanceAfterEnqueue(id, trigger) {
    var focus = document.activeElement;
    if (game.value !== id || (focus !== trigger && focus !== document.body && focus !== game)) return;
    var start = matches.findIndex(function (item) { return item.id === id; });
    if (start < 0) return;
    for (var offset = 1; offset < matches.length; offset++) {
      var next = matches[(start + offset) % matches.length];
      if (workspace.isCheck(next) || queuePhases.has(next.id) || (book.games[next.id] && book.games[next.id].openCount)) continue;
      game.value = next.id;
      reflectSelection();
      break;
    }
    if (game.value === id) note.textContent += '。当前列表没有其他可加入的游戏。';
  }
  function enqueue(automatic) {
    var item = catalog.get(game.value);
    if (!book || !item || workspace.isCheck(item)) return;
    var trigger = document.activeElement;
    if (pendingGameIds.has(item.id) || queuePhases.get(item.id) === 'blocked') {
      note.textContent = item.name + ' 已在队列中，可在队列明细查看进度或重试。';
      if (!automatic) advanceAfterEnqueue(item.id, trigger);
      return;
    }
    return Promise.all(numericInputs.map(saveSetting)).then(function (saved) {
      if (saved.indexOf(false)!==-1) return;
      return mutate({action:'enqueue', gameId:item.id, quantity:1, automatic:automatic}, function (data) {
        var batch = data.queue.pending.find(function (entry) { return entry.gameId === item.id; });
        if (batch) {
          note.textContent = '已入队：' + batchTitle(batch);
          advanceAfterEnqueue(item.id, trigger);
        }
      });
    });
  }
  function selected() {
    var item = catalog.get(game.value);
    if (item && game.selectedOptions[0] && game.selectedOptions[0].parentNode.hidden) {
      brand.value = workspace.brandOf(item); filter.value = ''; query.value = ''; filterGames(true);
    }
    reflectSelection();
    if (book && auto.checked) enqueue(true);
  }
  function claim(id) {
    revision++;
    return workspace.request('/api/worklist','GET').then(function (data) {
      accept(data,false);
      var claimed = activeBatches(data.queue).find(function (batch) { return batch.id === id; });
      if (claimed && claimed.ownedByTab) return claimed;
      var recovery = data.queue.pending.find(function (batch) { return batch.id===id && batch.resumeGroup; });
      var next = recovery || nextBatch(data.queue);
      if (claimed || !next || next.id !== id) {
        var conflict = new Error('队首已变化，请查看下一款游戏。'); conflict.code='conflict'; throw conflict;
      }
      if (available() < 1) {
        var full = new Error('录制工作台的空余窗位不足。'); full.code='capacity'; throw full;
      }
      return workspace.request('/api/worklist','POST',{action:'next',id:id}).then(function (updated) {
        revision++;
        accept(updated,false);
        return updated.claimed || activeBatches(updated.queue).find(function (batch) { return batch.id === id; });
      });
    }).then(function (batch) {
      if (!batch || !batch.ownedByTab || batch.id !== id || !Array.isArray(batch.windowIds) ||
          batch.windowIds.length !== batch.quantity) throw new Error('无法确认已领取的队列批次。');
      var closed = batch.closedWindowIds || [];
      var ids = batch.windowIds.filter(function (windowId) { return closed.indexOf(windowId) === -1; });
      if (!ids.length) { var done = new Error('本批窗口已全部关闭。'); done.code='conflict'; throw done; }
      workspace.launch(batch.gameId, ids, batch.target > 0);
      return batch;
    });
  }
  function openNext() {
    if (!book || launching || updating || byId('start-next').disabled) return;
    var next = nextBatch(book.queue);
    if (!next) return;
    launching = true;
    workspace.refreshControls();
    workspace.command({action:'next',batchId:next.id}, next.id).then(function (success) {
      dispatchAfter = success ? 0 : Date.now() + 6000;
    }).catch(function (error) {
      dispatchAfter = Date.now() + 6000;
      note.textContent = error.message;
    }).then(function () {
      launching = false; workspace.refreshControls(); refresh();
    });
  }
  function scheduleDispatch() {
    if (dispatchTimer || launching || !book || !nextBatch(book.queue) || !available() || book.captureAvailable === false) return;
    // 两个入口复用队首编号作为指令编号。优先在已有录制页执行，普通页也能在录制页关闭后接手。
    var delay = workspace.managed() ? 0 : (openCount() ? 800 : 100);
    dispatchTimer = setTimeout(function () {
      dispatchTimer = 0;
      openNext();
    }, Math.max(delay, dispatchAfter - Date.now()));
  }
  byId('start-next').addEventListener('click', openNext);
  resumeGroup.addEventListener('change',function () {workspace.refreshControls();});
  byId('resume-interrupted').addEventListener('click', function () {
    if (this.disabled || !book || !book.resume) return;
    var group = resumeGroup.value;
    launching = true;
    revision++;
    workspace.refreshControls();
    workspace.request('/api/worklist','POST',{action:'resumeInterrupted',group:group}).then(function (data) {
      accept(data,false);
      note.textContent = '已将 ' + data.resumeBatches.length + ' 项续抓任务加入队列。';
    }).catch(function (error) { note.textContent=error.message; }).then(function () {
      launching = false;
      workspace.refreshControls(); refresh();
    });
  });
  byId('enqueue').addEventListener('click', function () { enqueue(false); });
  byId('remove-selected').addEventListener('click',function () { removeFromQueue(this,game.value,gameRemoval(game.value)); });
  byId('set-eight-spins').addEventListener('click',function () {
    spinTarget.value = '8'; saveSetting(spinTarget);
  });
  byId('max-minus').addEventListener('click', function () { if (!this.disabled) mutate({action:'maxWindows', value:book.maxWindows - 1}); });
  byId('max-plus').addEventListener('click', function () { if (!this.disabled) mutate({action:'maxWindows', value:book.maxWindows + 1}); });
  auto.addEventListener('change', function () { mutate({action:'auto', enabled:auto.checked}); });
  function savedValue(input) {
    if (input === spinTarget) return String(book.spinTarget || 0);
    if (input === loadInput) return String(book.loadConcurrency || Math.min(2,book.maxWindows));
    var policy = book.watchdog || {timeoutSeconds:null,maxRetries:2};
    if (input === entryInput) return String(policy.entrySeconds || 90);
    if (input === retriesInput) return String(policy.maxRetries);
    return policy.timeoutSeconds === null ? '' : String(policy.timeoutSeconds);
  }
  function saveSetting(input) {
    if (!book) return Promise.resolve(false);
    var blank = input.value === '' && input === timeoutInput && !input.validity.badInput;
    var value = blank ? null : Number(input.value);
    if (!blank && (!/^\d+$/.test(input.value) || !Number.isSafeInteger(value) || value < Number(input.min) || (input.max && value > Number(input.max)))) {
      input.value = savedValue(input);
      note.textContent = input === spinTarget ? '每窗 Spin 次数须为 0 至 9999 的整数。' :
        input === loadInput ? '同时加载窗口数须为 1 至 ' + book.maxWindows + ' 的整数。' :
        input === entryInput ? '首次入场等待须为正整数。' : input === timeoutInput ? '无 Spin 刷新秒数须为正整数，或留空使用默认时间。' : '最大刷新重试次数须为非负整数。';
      return Promise.resolve(false);
    }
    var previous = settingWrites.get(input);
    var mode = input === spinTarget ? spinMode.value : null;
    if (previous && previous.value === value && previous.mode === mode) return previous.done;
    if (!previous && input.value === savedValue(input) && (!mode || mode === (book.spinMode || 'fixed'))) return Promise.resolve(true);
    var body = input === spinTarget ? {action:'spinTarget',target:value,mode:mode} : {action:'watchdog'};
    if (input === loadInput) body = {action:'loadConcurrency',value:value};
    if (input === entryInput) body.entrySeconds = value;
    if (input === timeoutInput) body.timeoutSeconds = value;
    if (input === retriesInput) body.maxRetries = value;
    var entry = {value:value,mode:mode};
    settingWrites.set(input,entry);
    revision++;
    entry.done = mutations = mutations.then(function () {
      return workspace.request('/api/worklist','POST',body);
    }).then(function (data) {
      if (settingWrites.get(input) === entry) settingWrites.delete(input);
      accept(data,false);
      note.textContent = '';
      return true;
    },function (error) {
      if (settingWrites.get(input) === entry) {
        settingWrites.delete(input);
        input.value = savedValue(input);
        if (input === spinTarget) spinMode.value = book.spinMode || 'fixed';
      }
      note.textContent = error.message;
      return false;
    });
    return entry.done;
  }
  spinMode.addEventListener('change',function () { saveSetting(spinTarget); });
  numericInputs.forEach(function (input) {
    input.addEventListener('change',function () { saveSetting(input); });
    input.addEventListener('keydown',function (e) { if (e.key==='Enter') { e.preventDefault(); input.blur(); } });
  });
  editor.addEventListener('change', function () {
    mutate({action:'status', gameId:game.value, status:editor.value === 'auto' ? null : editor.value});
  });
  byId('toggle-queue').addEventListener('click', function () {
    if (!book) return;
    var details = byId('queue-details');
    details.hidden = !details.hidden; this.setAttribute('aria-expanded', String(!details.hidden));
    this.textContent = details.hidden ? '展开明细 ▾' : '收起明细 ▴';
    renderQueue();
  });
  byId('queue-filter').addEventListener('change', function () { queuePage = 0; if (book) renderQueue(); });
  byId('queue-prev').addEventListener('click', function () { queuePage--; renderQueue(); });
  byId('queue-next').addEventListener('click', function () { queuePage++; renderQueue(); });
  game.addEventListener('change', selected);
  query.addEventListener('input', function () { filterGames(true); });
  brand.addEventListener('change', function () { filterGames(true); });
  [brand,game].forEach(function (select) {
    ['change','blur','keyup'].forEach(function (type) {
      select.addEventListener(type,function () { if (optionsPending) setTimeout(flushOptions,0); });
    });
  });
  filter.addEventListener('change', function () { filterGames(true); toggleResults(true); });
  browse.addEventListener('click', function () { toggleResults(results.hidden); });
  byId('close-results').addEventListener('click', function () { toggleResults(false); browse.focus(); });
  byId('more-results').addEventListener('click', function () { visibleCount += 24; renderResults(); });
  document.addEventListener('keydown', function (event) { if (event.key === 'Escape') hidePreview(); });
  document.addEventListener('scroll', placePreview, true);
  window.addEventListener('resize', placePreview);
  document.addEventListener('visibilitychange', refresh);
  window.addEventListener('storage', function (event) { if (event.key === loadStorageKey) refresh(); });
  document.addEventListener('fp-panel-evidence', refresh);
  return {
    controls: controls,
    canReload:function () { return !!(book && book.watchdog && book.watchdog.maxRetries>0); },
    spinTarget:function () { return book ? book.spinTarget || 0 : 0; },
    claim:claim, openNext:openNext, refresh:refresh,
    hasArchive:function (id) { return !!(book && Array.isArray(book.archiveGameIds) && book.archiveGameIds.indexOf(id) >= 0); },
    launchPending: function () { return launching; },
    catalogChanged: function () {
      updateBrands(); filterGames(true);
      if (book) renderQueue();
      refresh();
      if (!polling) { polling = true; window.setInterval(refresh, 6000); }
    }
  };
};
