(function () {
  'use strict';
  function el(id) { return document.getElementById(id); }
  function node(tag, text, cls) {
    var n = document.createElement(tag);
    if (text !== undefined && text !== null) n.textContent = String(text);
    if (cls) n.className = cls;
    return n;
  }
  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); }
  var statuses = {queued:'待转换', running:'转换中', awaiting_decision:'等你处理', ended:'已结束转换', success:'已转换', failed:'转换失败', rejected:'已驳回返工'};
  var snapshot = null, selected = new Set(), visible = [], latest = new Map(), catalog = new Map();
  var gamePage = 0, jobPage = 0, pageSize = 10, gameKey = '', jobKey = '', brandKey = '';
  var reading = false, busy = false, seq = 0, timer = null, batchIds = new Set(), connected = false, initialized = false;
  var linkedJob = /^#job-([1-9]\d*)$/.exec(location.hash);

  if (el('archive-review')) {
    var archiveData, readingArchive=false;
    var states={queued:'等待复算',running:'复算中',recalculated:'已复算，待完整验收',check_capture:'核对缺口后决定是否补抓',review_sources:'继续核对已有原票',partial:'部分原票已复算，仍有待核对项',
      needs_adapter:'待适配',unscoped:'待核对原票',error:'执行异常',changed:'输入有变化',indexed:'已索引',
      replayed:'旧样本复算通过',no_samples:'无可复算旧样本'};
    var phases={waiting:'等待首轮扫描',indexing:'正在索引',checking:'正在复算',idle:'本轮已结束',
      paused:'已暂停',changed:'适配版本变化，等待重新扫描',unavailable:'复验报告暂不可读'};
    function renderArchives(){
      if(!archiveData)return;
      var data=archiveData, root=el('archive-results'), filter=el('archive-filter').value.trim().toLowerCase();
      var opened=new Set(), counts={}, old=0, reused=0;
      Array.prototype.forEach.call(root.querySelectorAll('details[open]'),function(n){opened.add(n.dataset.game);});
      clear(root);
      (data.groups || []).forEach(function(g){
        var text='共同待适配 · '+g.games.length+' 款 · '+(g.family || g.phase)+' · '+g.reason+' · '+g.games.join('、');
        if(!filter || text.toLowerCase().indexOf(filter)>=0)root.appendChild(node('p',text));
      });
      data.rows.forEach(function(r){
        var h=r.history, idx=r.index || {};
        var tables=(idx.panels || []).filter(function(p){return p.kind==='parsed';});
        var state=states[r.state] || r.state;
        counts[state]=(counts[state]||0)+1;
        if(h && h.state==='replayed')old++;
        if(r.results.length && r.results.every(function(v){return v.reused;}))reused++;
        var title=r.name+' · '+r.game+' · '+state;
        var lines=['归档 '+r.archive.slice(0,12)+'，'+(idx.sessions || 0)+' 次录制，'+r.scopes+' 个可核对原票。'];
        lines.push(tables.length ? tables.map(function(p){return '表文件 '+p.sha256.slice(0,10)+'，按数量 '+p.counts+' 项，单值 '+p.scalars+' 项，特殊倍率 '+(p.features||0)+' 项，支付线标签 '+p.lines+' 个。';}).join(' ') : '索引尚未识别结构化倍率，仍需核对原件。');
        if(idx.errors)lines.push('索引有 '+idx.errors+' 项读取异常。');
        if(r.message)lines.push(r.message);
        if(h)lines.push((states[h.state] || h.state)+' '+(h.steps ? h.steps+' 步，新增留出 0 步' : h.message || '')+(h.reused?'（沿用记录）':''));
        r.results.forEach(function(v,i){
          if(i && v.state==='queued')return;
          var w=v.wallet || {};
          lines.push('原票 '+v.scope+' · '+(states[v.state] || v.state)+(v.reused?'（沿用记录）':'')+
            (v.family?' · '+v.family:'')+(v.checked?' · '+new Date(v.checked).toLocaleString():'')+
            (v.decoded?' · 解码 '+v.decoded+' 步':'')+(v.compared?' · 复算 '+v.compared+' 步':'')+(w.expected?' · 钱包 '+w.matched+'/'+w.expected+(w.status==='failed'?' 有差异':w.status==='pending'?' 待核对':''):'')+
            ' '+[v.message].concat(v.gaps || []).filter(Boolean).join(' '));
        });
        if(filter && (title+' '+lines.join(' ')).toLowerCase().indexOf(filter)<0)return;
        var box=node('details');box.dataset.game=r.game;box.open=opened.has(r.game);
        box.appendChild(node('summary',title));lines.forEach(function(s){box.appendChild(node('p',s));});
        root.appendChild(box);
      });
      el('archive-totals').textContent=' · '+(phases[data.status] || data.status)+' · '+data.rows.length+' 款';
      el('archive-info').textContent=(data.scanned!==undefined?'新一轮已扫描 '+data.scanned+' 款，下方暂列上轮快照。':'')+(data.updated?'更新于 '+new Date(data.updated).toLocaleString()+'。':'')+
        (data.adapter?'适配版本 '+data.adapter.slice(0,12)+'。':'')+
        '按每款各原票的复验进度统计，'+Object.keys(counts).map(function(k){return k+' '+counts[k];}).join('，')+
        '。其中全部原票沿用记录 '+reused+' 款。独立旧样本复算通过 '+old+' 款。'+
        (data.errors || []).map(function(e){return e.message;}).join(' ');
    }
    function readArchives(){
      if(readingArchive)return;
      readingArchive=true;
      request('/api/archive-recheck').then(function(data){
        readingArchive=false;archiveData=data;renderArchives();
      }).catch(function(e){readingArchive=false;el('archive-info').textContent=e.message;});
    }
    el('archive-review').ontoggle=function(){if(this.open)readArchives();};
    el('archive-refresh').onclick=readArchives;
    el('archive-filter').oninput=renderArchives;
    setInterval(function(){if(!document.hidden && el('archive-review').open)readArchives();},15000);
  }

  if (el('history-scan')) {
    var inventory;
    var labels={menu:'菜单',summary:'汇总',list:'列表',dates:'日期',empty:'空记录',pagination:'分页',
      transactions:'流水',native_replay:'原版回放',subrounds:'子局',relogin:'重新登录',merchant_reconciliation:'商户对账',refunds:'退款',last_page:'接口末页',range_api:'接口日期边界',api:'接口综合核对'};
    var flags={passed:'已通过',pending:'待核实',failed:'未通过',skipped:'已跳过',missing:'缺失'};
    function renderHistory(){
      if (!inventory) return;
      var root=el('history-results'), query=el('history-filter').value.trim().toLowerCase();
      clear(root);
      function item(title,lines){
        if(title.toLowerCase().indexOf(query)<0)return;
        var box=node('details');box.appendChild(node('summary',title));
        lines.forEach(function(line){box.appendChild(node('p',line));});root.appendChild(box);
      }
      inventory.products.forEach(function(r){
        var lines=[r.status,'成品缺少的已知共享图片 '+r.missing.length].concat(r.missing);
        (r.added||[]).forEach(function(p){lines.push('转换时已补入 '+p);});
        (r.gaps||[]).forEach(function(p){lines.push('实测缺项 '+p);});
        (r.next||[]).forEach(function(p){lines.push('补抓建议 '+p);});
        Object.keys(labels).forEach(function(k){if(k==='api'&&!r.checks[k])return;lines.push(labels[k]+'　'+(flags[r.checks[k]]||'待核实'));});
        item('成品 #'+r.job+'　'+r.game+'　'+(r.gid||'')+'　'+(r.code||'')+'　'+r.status,lines);
      });
      inventory.archives.forEach(function(r){
        item('抓取　'+r.name+'　'+(r.external_id||''),['有效汇总 '+(r.summary||0)+'，列表 '+(r.list||0)+
          '，非空列表 '+(r.nonempty||0)+'，读取异常 '+(r.invalid||0)].concat(r.next));
      });
    }
    el('history-filter').oninput=renderHistory;
    el('history-scan').onclick=function(){
      var b=this,s=el('history-status');b.disabled=true;s.textContent='正在核对原包和交付摘要…';
      inventory=null;clear(el('history-results'));
      request('/api/conversion/history').then(function(data){
        inventory=data;s.textContent='已检查 '+data.archives.length+' 份抓取归档、'+data.products.length+' 条成品记录。展开查看待核实项。';
        renderHistory();b.disabled=false;
      }).catch(function(e){b.disabled=false;s.textContent=e.message;});
    };
  }
  function notify(message, error) {
    el('message').dataset.error = error ? 'true' : 'false';
    el('message').textContent = message;
  }
  function request(path, payload) {
    var options = {credentials:'same-origin', cache:'no-store'};
    if (payload) {
      options.method = 'POST';
      options.headers = {'Content-Type':'application/json'};
      options.body = JSON.stringify(payload);
    }
    return fetch(path, options).then(function (r) {
      return r.json().then(function (body) {
        if (!r.ok) {
          if (r.status === 403) initialized = false;
          throw new Error(body.message || ('工作台请求失败（HTTP ' + r.status + '）'));
        }
        return body;
      });
    });
  }
  function schedule() {
    clearTimeout(timer);
    if (document.hidden) return;
    var active = snapshot && (snapshot.running || snapshot.jobs.some(function (j) { return j.status === 'awaiting_decision'; }));
    timer = setTimeout(active ? refreshProgress : refresh, active ? 1000 : 15000);
  }
  function syncSelection() {
    var choices = visible.filter(function (g) { return g.canQueue; });
    var checked = choices.filter(function (g) { return selected.has(g.gameId); }).length;
    var all = el('select-page');
    all.checked = !!choices.length && checked === choices.length;
    all.indeterminate = checked > 0 && checked < choices.length;
    all.disabled = busy || !connected || !choices.length;
    el('selected-count').textContent = '已选 ' + selected.size + ' 款';
    el('enqueue-conversion').disabled = busy || !connected || !selected.size;
  }
  function renderBrands(games) {
    var brands = new Set();
    games.forEach(function (g) { if (g.brand) brands.add(g.brand); });
    var items = Array.from(brands).sort(), key = JSON.stringify(items), s = el('brand-filter');
    if (key === brandKey) return;
    brandKey = key;
    var before = s.value;
    s.options.length = 1;
    items.forEach(function (v) { s.add(new Option(v, v)); });
    s.value = brands.has(before) ? before : '';
  }
  function pager(prefix, page, total) {
    var pages = Math.max(1, Math.ceil(total / pageSize));
    page = Math.max(0, Math.min(page, pages - 1));
    el(prefix + '-pages').hidden = pages < 2;
    el(prefix + '-page').textContent = (page + 1) + ' / ' + pages;
    el(prefix + '-prev').disabled = page === 0;
    el(prefix + '-next').disabled = page >= pages - 1;
    return page;
  }
  function pill(phase, text) {
    var n = node('span', text, 'pill');
    n.dataset.phase = phase;
    return n;
  }
  var issueLabels={needs_capture:'需要补抓',needs_adapter:'转换器待适配',failed:'执行异常'};
  function issuesFor(job) {
    var issues=(job.issues || []).slice();
    var kind=job.decision && job.decision.kind || job.failureKind;
    if (issueLabels[kind] && ['awaiting_decision','failed'].indexOf(job.status)>=0) {
      var reason=job.decision ? job.decision.reason : job.message;
      if (!issues.some(function(item){return item.kind===kind && item.reason===reason;})) issues.push({kind:kind,reason:reason});
    }
    (job.skipped || []).forEach(function(item) {
      if (issueLabels[item.kind]) issues.push({kind:item.kind,reason:'已跳过 · '+item.reason});
    });
    return issues;
  }
  function issueBox(item) {
    var box=node('div',null,'conversion-issue');
    box.dataset.kind=item.kind;
    box.appendChild(node('strong',issueLabels[item.kind] || '待核实'));
    box.appendChild(node('span',item.reason));
    return box;
  }
  function jobStatus(job) {
    if (job.deliveryMode==='base_lines') return job.checks && job.checks.local_playable==='passed' ? '普通局可试玩' : '普通局已生成';
    if (job.status==='awaiting_decision' && issueLabels[job.failureKind]) return issueLabels[job.failureKind]+' · 等你处理';
    if (job.status === 'success' && job.skipped && job.skipped.length) return '转换成功 · 跳过 ' + job.skipped.length + ' 项';
    if (job.status==='running' && job.stage==='preflight') return '正在预检';
    if (job.status==='running' && job.stage==='conversion') return '正式转换中';
    if (job.status!=='failed' || !job.stage) return statuses[job.status] || job.status;
    if (job.stage==='preflight') {
      if (job.failureKind==='needs_capture') return '预检待补抓';
      if (job.failureKind==='needs_adapter') return '预检待适配';
      return '预检失败';
    }
    if (job.failureKind==='needs_capture') return '正式转换待补抓';
    if (job.failureKind==='needs_adapter') return '正式转换待适配';
    return '正式转换失败';
  }
  var stages = [['archive','抓取归档'],['client','原版资源'],['protocol','原版协议与回合'],['rules','计奖规则'],
    ['typescript','TypeScript 独立复算'],['service','本地服务'],['delivery','成品交付']];
  var stateLabels = {passed:'通过',running:'正在验证',failed:'未通过',pending:'待验证',skipped:'含跳过项'};
  var eventLabels = {passed:'已通过',failed:'未通过',skipped:'已跳过',ended:'已结束',running:'核验中'};
  function checksDetail(job, isOpen) {
    var box=node('details',null,'job-checks'), list=node('ol',null,'stage-list');
    box.open=isOpen;
    var checks=job.checks || {}, skipped=job.skipped || [], decision=job.decision;
    var passed=stages.filter(function(stage){
      return checks[stage[0]]==='passed' && !skipped.some(function(item){return item.stage===stage[0];});
    }).length;
    var summary=node('summary', (job.deliveryMode==='base_lines' ? '普通局验收明细 · ' : '验收明细 · ') + passed + '/' + stages.length + ' 个阶段通过' +
      (skipped.length ? ' · 已跳过 ' + skipped.length + ' 项' : ''));
    summary.dataset.jobId=String(job.id);
    box.appendChild(summary);
    stages.forEach(function(stage){
      var id=stage[0], skips=skipped.filter(function(item){return item.stage===id;});
      var waiting=job.status==='awaiting_decision' && decision && decision.stage===id;
      var state=waiting ? 'waiting' : skips.length ? 'skipped' : (checks[id] || 'pending');
      var item=node('li'), heading=node('div',null,'stage-heading');
      item.dataset.state=state;
      heading.appendChild(node('strong',stage[1]));
      heading.appendChild(node('span',waiting ? '等你处理' : stateLabels[state] || '待验证','stage-state'));
      item.appendChild(heading);
      var seen=new Set(), notes=node('ul',null,'stage-events');
      (job.events || []).forEach(function (event) {
        var key=event.state+'\n'+event.message;
        if (event.stage!==id || !event.message || seen.has(key)) return;
        seen.add(key);
        var line=node('li');
        if (eventLabels[event.state]) line.appendChild(node('span',eventLabels[event.state],'event-state'));
        line.appendChild(document.createTextNode(event.message));
        notes.appendChild(line);
      });
      if (notes.childNodes.length) item.appendChild(notes);
      skips.forEach(function (skip) {
        item.appendChild(node('p','已跳过 · '+skip.label+'：'+skip.reason,'skipped-check'));
      });
      list.appendChild(item);
    });
    box.appendChild(list);
    return box;
  }
  function gameTitle(g, compact) {
    var wrap = node('div',null,'game-title'), names = node('div');
    var item = catalog.get(g.gameId);
    if (window.gameCover) wrap.appendChild(window.gameCover.create({name:g.nameZh || g.nameEn || g.gameId,nameEn:g.nameEn,
      brand:g.brand,logoUrl:item && item.logoUrl,brandLogoUrl:item && item.brandLogoUrl,
      sourceSite:item && window.gameCover.isFp(item) ? 'fp' : undefined}));
    names.appendChild(node('strong',compact ? (g.nameZh || g.nameEn || g.gameId) : (g.nameEn || '—')));
    if (!compact) names.appendChild(node('small',g.nameZh || '—'));
    wrap.appendChild(names); return wrap;
  }
  function gamePhase(g) {
    var job = latest.get(g.gameId);
    if (job && (job.status === 'running' || job.status === 'queued')) return [job.status, jobStatus(job)];
    if (job && job.status==='failed' && job.stage) return [job.status,jobStatus(job)];
    if (g.status === 'rework' || (job && job.status === 'rejected')) return ['rejected',g.canQueue ? '返工后可转换' : '待返工'];
    if (job) return [job.status, jobStatus(job)];
    return ['', g.canQueue ? '可入队' : '暂不可入队'];
  }
  function renderGames() {
    if (!snapshot) return;
    var games = snapshot.games, brand = el('brand-filter').value, q = el('search').value.trim().toLowerCase();
    var matched = games.filter(function (g) {
      return (!brand || g.brand === brand) && (!q || [g.externalId,g.gameId,g.nameEn,g.nameZh].some(function (value) {
        return value != null && String(value).toLowerCase().indexOf(q) >= 0;
      }));
    });
    gamePage = pager('game', gamePage, matched.length);
    visible = matched.slice(gamePage * pageSize, (gamePage + 1) * pageSize);
    el('game-count').textContent = (brand || q ? '筛选出 ' + matched.length + ' 款 · ' : '') + '共 ' + games.length + ' 款';
    el('games-empty').hidden = !!visible.length;
    el('games-empty').textContent = games.length ? '没有符合条件的游戏。' : '暂无成功抓取的游戏记录。';
    var key = JSON.stringify(visible.map(function (g) {
      return [g.gameId,g.externalId,g.nameEn,g.nameZh,g.brand,g.sessionCount,g.spinResponseCount,g.spinCount,g.canQueue,gamePhase(g),selected.has(g.gameId),busy,connected];
    }));
    if (key !== gameKey) {
      gameKey = key;
      var focus = document.activeElement && document.activeElement.dataset.gameId;
      var body = el('games'), frag = document.createDocumentFragment(), refocus;
      visible.forEach(function (g) {
        var tr = node('tr'), cell = node('td', null, 'selection'), box = node('input');
        box.type = 'checkbox'; box.dataset.gameId = g.gameId; box.checked = selected.has(g.gameId);
        box.setAttribute('aria-label','选择 ' + (g.nameZh || g.nameEn || g.gameId));
        box.disabled = busy || !connected || !g.canQueue;
        if (focus === g.gameId && !box.disabled) refocus = box;
        cell.appendChild(box); tr.appendChild(cell);
        var id = node('td', null, 'game-id');
        id.appendChild(node('strong',g.externalId == null ? g.gameId : g.externalId));
        id.appendChild(node('small',g.brand)); tr.appendChild(id);
        var names = node('td');
        names.appendChild(gameTitle(g,false)); tr.appendChild(names);
        var evidence = node('td',null,'capture-count');
        evidence.appendChild(node('span',(g.sessionCount || 0) + ' 批 · 回合响应 ' + (g.spinResponseCount || 0)));
        evidence.appendChild(node('small','本轮钱包 Spin ' + (g.spinCount || 0))); tr.appendChild(evidence);
        var state = node('td'), phase = gamePhase(g);
        state.appendChild(pill(phase[0],phase[1])); tr.appendChild(state); frag.appendChild(tr);
      });
      clear(body); body.appendChild(frag);
      if (refocus) refocus.focus();
    }
    syncSelection();
  }
  function renderJobs() {
    if (!snapshot) return;
    var jobs = snapshot.jobs, queued = 0, done = 0, ordinary = 0, failed = 0, waiting, ended = 0;
    jobs.forEach(function (j) {
      if (j.status === 'queued') queued++;
      if (j.status === 'success' && j.deliveryMode==='base_lines') ordinary++;
      else if (j.status === 'success') done++;
      if (j.status === 'failed') failed++;
      if (j.status === 'awaiting_decision') waiting=j;
      if (j.status === 'ended') ended++;
    });
    el('queue-count').textContent = '待转换 ' + queued + (waiting ? ' · 等你处理 1' : '') + ' · 已转换 ' + done + (ordinary ? ' · 仅普通局 ' + ordinary : '') + ' · 失败 ' + failed + (ended ? ' · 已结束 ' + ended : '');
    var start = el('start-conversion');
    start.disabled = busy || !connected || !!waiting || snapshot.running || !queued;
    start.textContent = waiting ? '等待处理' : snapshot.running ? '正在转换…' : '开始转换';
    if (linkedJob) el('job-filter').value = '';
    var filter = el('job-filter').value;
    var order = {awaiting_decision:0, running:0, queued:1};
    var list = jobs.filter(function (j) { return !filter || (filter === j.status && j.deliveryMode!=='base_lines') || j.status==='failed' && filter===j.stage ||
        (filter==='base_lines' && j.deliveryMode==='base_lines') ||
        (issueLabels[filter] && issuesFor(j).some(function(issue){return issue.kind===filter;})); }).sort(function (a,b) {
      var av = order[a.status] === undefined ? 2 : order[a.status], bv = order[b.status] === undefined ? 2 : order[b.status];
      return av !== bv ? av-bv : av === 1 ? a.id-b.id : b.id-a.id;
    });
    var focusJob = '';
    if (linkedJob) {
      var index = list.findIndex(function (j) { return String(j.id) === linkedJob[1]; });
      if (index >= 0) { jobPage = Math.floor(index / pageSize); focusJob = 'job-' + linkedJob[1]; }
      else notify('该转换任务已不存在，请核对当前队列。',true);
      linkedJob = null;
    }
    jobPage = pager('job', jobPage, list.length);
    var view = list.slice(jobPage * pageSize,(jobPage + 1) * pageSize);
    var locate=el('locate-decision');
    locate.hidden=!waiting || view.some(function(j){return j.id===waiting.id;});
    if (waiting) {
      locate.dataset.jobId=String(waiting.id);
      locate.textContent='处理「'+(waiting.nameZh || waiting.nameEn || waiting.gameId)+'」的未通过项';
    }
    el('jobs-empty').hidden = !!view.length;
    el('jobs-empty').textContent = jobs.length ? '没有该状态的转换任务。' : '选择已抓取的游戏，加入转换队列。';
    var key = JSON.stringify([view,busy,connected]);
    if (key === jobKey && !focusJob) return;
    jobKey = key;
    var focused = document.activeElement && document.activeElement.dataset, refocus;
    var priorChecks = new Map();
    Array.prototype.forEach.call(el('jobs').querySelectorAll('.job-checks'), function(box){
      priorChecks.set(box.parentNode.id,{open:box.open,phase:box.parentNode.dataset.phase});
    });
    var frag = document.createDocumentFragment();
    view.forEach(function (j) {
      var li = node('li', null, 'job'), head = node('div', null, 'job-head');
      li.id = 'job-' + j.id;
      li.tabIndex = -1;
      li.dataset.phase = j.status;
      head.appendChild(gameTitle(j,true));
      head.appendChild(pill(j.status,jobStatus(j))); li.appendChild(head);
      var meta = [j.brand, j.externalId == null ? j.gameId : '#' + j.externalId];
      if (j.nameEn && j.nameEn !== j.nameZh) meta.push(j.nameEn);
      li.appendChild(node('p', meta.filter(Boolean).join(' · '), 'job-meta'));
      var active=j.status==='running' || j.status==='awaiting_decision';
      if (active || j.status==='ended' || (j.status==='success' && j.skipped && j.skipped.length)) {
        var wrap = node('div',null,'progress'), bar = node('progress');
        bar.max = 100;bar.setAttribute('aria-label', '转换阶段进度');
        wrap.appendChild(bar);
        if (typeof j.progress === 'number' && isFinite(j.progress)) {
          bar.value = Math.max(0,Math.min(100,Math.round(j.progress)));
          wrap.appendChild(node('span',bar.value+'%','percent'));
        }
        li.appendChild(wrap);
      }
      var pending=j.status==='awaiting_decision' && j.decision;
      var issues=issuesFor(j);
      if (j.message && !(j.status==='failed' && issueLabels[j.failureKind]) && (!pending || j.message!==pending.reason)) li.appendChild(node('p',j.message,'job-message'));
      if (pending) {
        var prompt=node('section',null,'decision-panel');
        var title=node('h3','未通过 · '+pending.label);
        title.id=li.id+'-condition';
        prompt.setAttribute('aria-labelledby',title.id);
        prompt.appendChild(title);
        if (issueLabels[pending.kind || j.failureKind]) prompt.appendChild(issueBox({kind:pending.kind || j.failureKind,reason:pending.reason}));
        else prompt.appendChild(node('p',pending.reason));
        var actions=node('div',null,'decision-actions');
        addAction('recheck','重新核对本款',actions,pending.id);
        addAction('end','结束转换',actions,pending.id);
        var diagnostic=node('details');
        diagnostic.appendChild(node('summary','诊断操作'));
        diagnostic.appendChild(node('p','跳过此项后生成的产物仅供诊断。'));
        addAction('skip','跳过此项并继续诊断',diagnostic,pending.id);
        prompt.appendChild(actions);
        prompt.appendChild(diagnostic);
        li.appendChild(prompt);
      }
      issues.forEach(function(issue) {
        if (!pending || issue.reason!==pending.reason) li.appendChild(issueBox(issue));
      });
      var prior=priorChecks.get(li.id);
      var detail=checksDetail(j,prior && prior.phase===j.status ? prior.open : active);
      li.appendChild(detail);
      if (focused && focused.jobId===String(j.id) && !focused.action) refocus=detail.querySelector('summary');
      if (!active && j.status!=='queued') window.gameAcceptance(j.checks).forEach(function(line){li.appendChild(node('p',line,'job-meta'));});
      var limited=j.deliveryMode==='base_lines';
      var manual=j.status==='success' && (j.deliveryMode==='manual' || limited);
      if (manual && j.components) {
        var parts=node('div',null,'export-parts');
        parts.appendChild(node('strong','本次导出内容'));
        var values=[['frontend','原版前端资源'],['calculation','计算服务'],['launch_script','启动脚本']];
        values.forEach(function (part) {
          var included=j.components[part[0]]===true;
          var tag=node('span',part[1]+' · '+(included?'已导出':'未导出'));
          tag.dataset.included=String(included);
          parts.appendChild(tag);
        });
        li.appendChild(parts);
      }
      if (limited) li.appendChild(node('p','本地试玩版。已核对范围和待补证据见逐步报告，暂不能发布到 GTT。可在成品目录双击 start.bat 启动。','job-meta'));
      if (j.status === 'success' && j.output) li.appendChild(node('p',j.historical ? '历史版本 · 下载对应本次转换。当前成品目录为 '+j.output : j.output,'job-output'));
      if (j.status === 'success' && j.manifestUrl) {
        var manifest = node('a','下载 GTT 交付清单','text-button');
        manifest.href = '/api/conversion/jobs/' + encodeURIComponent(j.id) + '/manifest'; manifest.download = '';
        li.appendChild(manifest);
      }
      if (j.status === 'success') {
        var reviewLink=node('a','查看验收与发布','text-button');
        reviewLink.href='#release-'+encodeURIComponent(j.gameId);
        li.appendChild(reviewLink);
      }
      if (j.reportUrl) {
        var reportLabel=limited ? '下载普通局逐步报告' : manual ? '下载转换报告（含跳过项）' : j.status==='success' ? '下载逐局验收报告' :
          (j.status==='awaiting_decision' || j.status==='ended') ? '查看本次验证报告' : '查看失败报告';
        var report = node('a',reportLabel,'text-button');
        report.href = '/api/conversion/jobs/' + encodeURIComponent(j.id) + '/report'; report.download = '';
        li.appendChild(report);
      }
      function addAction(action,label,parent,conditionId) {
        var button = node('button',label,'queue-count job-action');
        button.type = 'button'; button.disabled = busy || !connected; button.dataset.jobId = String(j.id);
        button.dataset.action = action;
        if (conditionId) {
          button.dataset.conditionId=conditionId;
          button.className=action==='recheck' ? 'primary' : 'secondary';
        }
        if (action === 'retry') button.title = '使用当前转换器重新验证已抓取的记录';
        if (focused && focused.jobId === button.dataset.jobId && focused.action === action && focused.conditionId===button.dataset.conditionId && !button.disabled) refocus = button;
        (parent || li).appendChild(button);
      }
      if (j.status === 'queued') addAction('remove','移出队列');
      if (latest.get(j.gameId).id === j.id) {
        if (j.status === 'failed') addAction('reject','驳回返工');
        if (j.canRetry) addAction('retry','重新验证');
        if (j.canReconvert) addAction('reconvert','重新转换');
      }
      frag.appendChild(li);
    });
    clear(el('jobs')); el('jobs').appendChild(frag);
    if (focusJob) { el(focusJob).focus(); el(focusJob).scrollIntoView(true); }
    else if (refocus) refocus.focus();
  }
  function accept(data) {
    if (!data || !Array.isArray(data.games) || !Array.isArray(data.jobs)) throw new Error('转换控制台返回的数据格式无效。');
    snapshot = data; connected = true; latest.clear();
    data.jobs.forEach(function (j) {
      var existing = latest.get(j.gameId);
      if (!existing || Number(existing.id) < Number(j.id)) latest.set(j.gameId,j);
      if ((data.running || j.status==='awaiting_decision') && (j.status === 'running' || j.status === 'queued' || j.status==='awaiting_decision')) batchIds.add(j.id);
    });
    var allowed = new Set(data.games.filter(function (g) { return g.canQueue; }).map(function (g) { return g.gameId; }));
    selected.forEach(function (id) { if (!allowed.has(id)) selected.delete(id); });
    if (!data.running && batchIds.size && !data.jobs.some(function(j){return j.status==='awaiting_decision';})) {
      var ok=0, ordinary=0, fail=0, preflight=0, ended=0;
      data.jobs.forEach(function (j) {
        if (!batchIds.has(j.id)) return;
        if (j.status === 'success' && j.deliveryMode==='base_lines') ordinary++;
        else if (j.status === 'success') ok++;
        if (j.status === 'ended') ended++;
        if (j.status === 'failed' || j.status === 'rejected') { if(j.stage==='preflight')preflight++; else fail++; }
      });
      if (ok || ordinary || fail || preflight || ended) notify('本次处理结束，转换成功 ' + ok + ' 款'+(ordinary ? '，仅普通局 '+ordinary+' 款' : '')+'，预检未通过 ' + preflight + ' 款，其他未通过 ' + fail + ' 款'+(ended ? '，手动结束 '+ended+' 款' : '')+'。',fail+preflight>0);
      batchIds.clear();
    }
    renderBrands(data.games); renderGames(); renderJobs();
  }
  function refreshProgress() {
    if (reading || busy) return;
    if (!snapshot || !connected) { refresh(); return; }
    reading=true;
    var ticket=++seq, reload=false;
    request('/api/conversion/progress').then(function(update) {
      if (ticket!==seq) return;
      if (!update || !Array.isArray(update.jobs)) throw Error('转换进度返回的数据格式无效。');
      var previous=new Map();
      snapshot.jobs.forEach(function(j){ previous.set(j.id,j); });
      update.jobs.forEach(function(j) {
        var old=previous.get(j.id);
        if (!old || (['ended','failed','success'].indexOf(j.status)>=0 && j.status!==old.status)) reload=true;
        if (old && j.canReconvert===undefined) j.canReconvert=old.canReconvert;
        if (old && j.canRetry===undefined) j.canRetry=old.canRetry;
      });
      accept({games:snapshot.games,jobs:update.jobs,running:update.running});
    }).catch(function() { if (ticket===seq) reload=true; }).then(function() {
      reading=false;
      if (reload && !busy) refresh(); else schedule();
    });
  }
  function refresh() {
    if (reading || busy) return;
    reading = true;
    var ticket = ++seq;
    var ready = initialized ? Promise.resolve() : request('/api/catalog').then(function (data) {
      (data.games || []).forEach(function (g) { catalog.set(g.id,g); });
      initialized=true;
    });
    ready.then(function () { publication.refresh(); return request('/api/conversion'); }).then(function (data) {
      if (ticket !== seq) return;
      if (!connected) notify('');
      accept(data);
      overview.refresh();
    }).catch(function (error) {
      if (ticket !== seq) return;
      connected = false; notify('无法读取转换记录。' + error.message,true);
      renderGames(); renderJobs();
      if (!snapshot) {
        el('game-count').textContent = '记录暂不可用';el('queue-count').textContent = '队列暂不可用';
        el('games-empty').textContent = '请刷新记录重试。';el('jobs-empty').textContent = '请刷新记录重试。';
      }
    }).then(function () { reading = false; schedule(); });
  }
  function mutate(payload, message) {
    if (busy || !connected) return;
    busy = true; ++seq; clearTimeout(timer);
    var ids = payload.action === 'enqueue' ? payload.gameIds : [];
    if (payload.action === 'start') {
      snapshot.jobs.forEach(function (j) { if (j.status === 'queued') batchIds.add(j.id); });
      jobPage = 0; el('job-filter').value = '';
    }
    renderGames();renderJobs();
    request('/api/conversion',payload).then(function (data) {
      ids.forEach(function (id) { selected.delete(id); });
      if (payload.action === 'retry' || payload.action === 'reconvert') { el('job-filter').value = ''; jobPage = 0; }
      if (payload.action === 'skip' || payload.action === 'end' || payload.action === 'recheck') linkedJob=[null,String(payload.id)];
      notify(message);accept(data);
    }).catch(function (error) {
      if (payload.action === 'start') batchIds.clear();
      notify(error.message,true);
    }).then(function () {
      busy = false;renderGames();renderJobs();refresh();
    });
  }
  el('games').addEventListener('change',function (event) {
    var box = event.target, id = box.dataset.gameId;
    if (!id) return;
    if (box.checked) selected.add(id); else selected.delete(id);
    gameKey = '';
    syncSelection();
  });
  el('select-page').addEventListener('change',function () {
    var check = this.checked;
    visible.forEach(function (g) { if (g.canQueue) { if (check) selected.add(g.gameId); else selected.delete(g.gameId); } });
    renderGames();
  });
  el('jobs').addEventListener('click',function (event) {
    var b = event.target;
    if (!b.dataset.action || b.disabled) return;
    var messages = {reconvert:'候选版已入队。通过验收后合入本款固定目录。',reject:'已驳回，抓取工作台中可筛选「返工」。',remove:'已移出转换队列。',retry:'已重新加入转换队列，将使用当前转换器验证此游戏。',
      recheck:'已安排用当前转换器重新核对本款。',skip:'已跳过这一项，继续转换。',end:'已结束这款游戏的转换。'};
    var input={action:b.dataset.action,id:Number(b.dataset.jobId)};
    if (b.dataset.conditionId) input.conditionId=b.dataset.conditionId;
    mutate(input,messages[input.action]);
  });
  el('locate-decision').onclick=function () { linkedJob=[null,this.dataset.jobId]; renderJobs(); };
  el('enqueue-conversion').onclick = function () { mutate({action:'enqueue',gameIds:Array.from(selected)},'所选游戏已加入转换队列。'); };
  el('start-conversion').onclick = function () { mutate({action:'start'},'已开始按队列顺序转换。'); };
  el('refresh').onclick = refresh;
  el('brand-filter').onchange = el('search').oninput = function () { gamePage=0; renderGames(); };
  el('game-prev').onclick = function () { --gamePage;renderGames(); };
  el('game-next').onclick = function () { ++gamePage;renderGames(); };
  el('job-prev').onclick = function () { --jobPage;renderJobs(); };
  el('job-next').onclick = function () { ++jobPage;renderJobs(); };
  el('job-filter').onchange = function () { jobPage=0;renderJobs(); };
  document.addEventListener('visibilitychange',function () { if (!document.hidden) refresh(); else clearTimeout(timer); });
  var publication = window.createGamePublication(request);
  var overview = window.createGameOverview(request,publication);
  window.addEventListener('hashchange',function () {
    linkedJob = /^#job-([1-9]\d*)$/.exec(location.hash);
    if (linkedJob && snapshot) renderJobs();
  });
  refresh();
}());
