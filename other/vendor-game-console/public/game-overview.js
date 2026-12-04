window.createGameOverview = function (request, publication) {
  'use strict';
  function el(id) { return document.getElementById(id); }
  function add(parent, tag, text) {
    var item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    parent.appendChild(item);
    return item;
  }
  function link(parent, label, url) {
    var item = add(parent, 'a', label);
    item.href = url;
    item.className = 'text-button';
  }
  var data, reading, current = '', releaseKey = '', rendered = '', detailId = '';
  var detailRequest = 0, page = 0, pageSize = 15;
  var views = Array.prototype.slice.call(document.querySelectorAll('[data-view]'));
  var search = el('overview-search'), filter = el('overview-filter');
  var labels = {queued:'等待复验',running:'复验中',needs_adapter:'待适配',check_capture:'核对材料',
    recalculated:'规则复算通过',changed:'输入已变化',error:'执行异常'};
  var jobLabels = {queued:'已排队',running:'转换中',awaiting_decision:'等待人工处理',success:'已生成',
    failed:'未通过',ended:'已结束',rejected:'已驳回'};
  var checkLabels = {local_playable:'本地原版试玩',all_features:'全部玩法',source_wallet:'原站钱包',
    history:'History',full_verification:'完整验收字段',delivery:'成品交付'};
  var checkStates = {passed:'通过',failed:'未通过',skipped:'已跳过',pending:'待核对',running:'检查中'};
  var manual = ['等待人工处理','等待手动启动','转换器待适配','核对材料','上次转换未通过','复验异常','原票待核对'];
  function displayName(game) { return game.nameZh || game.nameEn || game.gameId; }
  function short(hash) { return hash ? hash.slice(0,12) : '待核对'; }
  function gameLink(parent, game) { link(parent, displayName(game), '#game-'+encodeURIComponent(game.gameId)); }
  function renderList() {
    if (!data || current !== 'game-overview') return;
    var query = search.value.trim().toLowerCase();
    var rows = data.games.filter(function(game) {
      var exact = /^[0-9]+$/.test(query) || query.slice(0,4)==='tes-';
      var fields = [game.gameId, game.externalId, game.nameZh, game.nameEn, game.brand].join(' ').toLowerCase();
      if (query && (exact ? query!==game.externalId && query!==game.gameId : fields.indexOf(query)<0)) return false;
      switch (filter.value) {
        case 'needs_adapter': return game.archiveState==='needs_adapter';
        case 'needs_capture': return ['check_capture','review_sources'].indexOf(game.archiveState)>=0;
        case 'waiting': return ['queued','running'].indexOf(game.archiveState)>=0 || game.status==='等待自动转换';
        case 'conversion': return !!game.latest;
        case 'unlisted': return data.summary.unlisted!==null && !!game.archiveState && !game.listedInConversion;
        case 'review': return manual.indexOf(game.status)>=0;
        case 'full': return !!game.product && game.product.canPublish;
        default: return true;
      }
    });
    var pages = Math.max(1,Math.ceil(rows.length/pageSize));
    page = Math.min(page,pages-1);
    var visible = rows.slice(page*pageSize,(page+1)*pageSize);
    var key = JSON.stringify(visible);
    if (key !== rendered) {
      rendered = key;
      var body = el('overview-games');
      var focused = body.contains(document.activeElement) ? document.activeElement.getAttribute('href') : null;
      body.textContent = '';
      visible.forEach(function(game) {
        var row = add(body,'tr');
        var title = add(row,'td');
        if (game.nameEn && game.nameEn!==displayName(game)) add(title,'small',game.nameEn);
        gameLink(title,game);
        add(title,'small',game.brand+' · '+game.externalId);
        add(row,'td',game.archiveTickets ? game.completedTickets+' / '+game.archiveTickets+' 张' : '待核对');
        add(row,'td',game.status);
        add(row,'td',game.nextAction);
      });
      if (focused) Array.prototype.some.call(body.querySelectorAll('a'),function(item) {
        if (item.getAttribute('href')!==focused) return false;
        item.focus(); return true;
      });
    }
    el('overview-empty').hidden = visible.length!==0;
    el('overview-pages').hidden = rows.length<=pageSize;
    el('overview-page').textContent = rows.length+' 款 · '+(page+1)+' / '+pages;
    el('overview-prev').disabled = page===0;
    el('overview-next').disabled = page+1>=pages;
  }
  function renderGroups() {
    var parent = el('overview-groups');
    parent.textContent = '';
    if (!data.groups.length) {
      add(parent,'p','当前复验记录暂无涉及多款游戏的共同问题。');
      return;
    }
    data.groups.forEach(function(group) {
      var box = add(parent,'section');
      box.className = 'overview-evidence';
      add(box,'h2',group.games.length+' 款 · '+(group.family || group.phase));
      add(box,'p',group.reason);
      var list = add(box,'ul');
      group.games.forEach(function(id) {
        var game = data.games.find(function(item) { return item.gameId===id; });
        if (game) gameLink(add(list,'li'),game);
      });
    });
  }
  function evidence(parent, product) {
    var checks = add(parent,'ul');
    Object.keys(checkLabels).forEach(function(key) {
      var value = product.checks[key];
      add(checks,'li',checkLabels[key]+' · '+(checkStates[value] || '报告缺少此项'));
    });
    var actions = add(parent,'p');
    actions.className='overview-links';
    if (product.reportUrl) link(actions,'下载本版逐局报告',product.reportUrl);
    if (product.manifestUrl) link(actions,'下载本版交付清单',product.manifestUrl);
    link(actions,'查看转换任务 #'+product.id,'#job-'+product.id);
  }
  function capturePlan(parent, game) {
    var results = game.archive.results.filter(function(result){return result.state==='check_capture';});
    if (!results.length) return;
    var plan = add(parent,'details');
    add(plan,'summary','补抓前核对清单');
    add(plan,'p','归档修订 '+short(game.archiveRevision)+'。先核对同版原件和剩余原票，再对确认缺失的项目安排采集。');
    var list = add(plan,'ol');
    results.forEach(function(result){
      var item = add(list,'li','原票 '+result.scope);
      var gaps = Array.from(new Set([result.message].concat(result.gaps || []).filter(Boolean)));
      gaps.forEach(function(gap){add(item,'p',gap);});
    });
    add(plan,'p','缺面板或历史详情时，按原入口操作至内容完整加载并保存。缺玩法样本时，取得对应已结清回合和适用回执，再核对独立留出。');
    link(plan,'前往抓取工作台','/');
  }
  function showGame(id) {
    detailId = id;
    var ticket = ++detailRequest;
    var title = el('game-evidence-title'), body = el('game-evidence-body');
    el('game-evidence').hidden = false;
    title.textContent='正在读取本款证据';
    body.textContent='';
    request('/api/analysis/games?gameId='+encodeURIComponent(id)).then(function(game) {
      if (ticket!==detailRequest || !game) return;
      title.textContent = displayName(game)+' · '+game.brand+' '+game.externalId;
      add(body,'p','下一步 · '+game.nextAction);
      add(body,'p','转换入口 · '+game.conversionEntry);
      add(body,'p','归档修订 '+short(game.archiveRevision)+' · '+game.completedTickets+' / '+game.archiveTickets+' 张原票已有结论');
      if (game.latest) {
        var last=add(body,'p','最近一次任务 · '+(jobLabels[game.latest.status] || game.latest.status)+' · 修订 '+short(game.latest.revision)+' ');
        link(last,'查看 #'+game.latest.id,'#job-'+game.latest.id);
      }
      if (game.product) {
        add(body,'h3','当前成品 · 任务 #'+game.product.id+' · '+short(game.product.deliverySha256));
        evidence(body,game.product);
        link(body,'查看验收与发布','#release-'+encodeURIComponent(id));
      }
      if (game.archive) {
        add(body,'h3','原票结果');
        if (game.archive.message) add(body,'p',game.archive.message);
        var list=add(body,'ul');
        game.archive.results.forEach(function(result) {
          var item=add(list,'li','原票 '+result.scope+' · '+(labels[result.state] || result.state));
          if (result.message) add(item,'p',result.message);
          if (result.compared) add(item,'p','规则复算 '+result.compared+' 步');
          if (result.wallet && result.wallet.expected)
            add(item,'p','钱包 '+result.wallet.matched+' / '+result.wallet.expected+' 步');
          Array.from(new Set(result.gaps || [])).forEach(function(gap) { if (gap!==result.message) add(item,'p',gap); });
        });
        if (game.archive.history && game.archive.history.state==='replayed')
          add(body,'p','旧样本回归 '+game.archive.history.steps+' 步 · 新增独立留出 0 步');
        capturePlan(body,game);
      }
      title.focus();
    }).catch(function(error) { if (ticket===detailRequest) title.textContent=error.message; });
  }
  function renderRelease() {
    if (!data || current!=='release-review') return;
    var picker=el('release-game'), selected=picker.value;
    var products=data.games.filter(function(game) {return game.product;});
    var key=JSON.stringify(products.map(function(game){return [game.gameId,game.product,game.nameZh,game.nameEn];}));
    if (key===releaseKey && el('release-selection').dataset.game===selected) return;
    if (key!==releaseKey) {
      releaseKey=key;
      picker.options.length=0;
      picker.add(new Option('选择游戏成品',''));
      products.forEach(function(game) {picker.add(new Option(displayName(game)+' · '+game.externalId,game.gameId));});
      picker.value=selected;
    }
    if (location.hash.indexOf('#release-tes-')===0) picker.value=location.hash.slice(9);
    var body=el('release-selection'), game=products.find(function(item){return item.gameId===picker.value;});
    body.dataset.game=picker.value;
    body.textContent='';
    if (!game) return;
    var product=game.product;
    add(body,'h2',displayName(game)+' · 成品 #'+product.id);
    add(body,'p','归档 '+short(product.revision)+' · 清单 '+short(product.deliverySha256));
    evidence(body,product);
    if (!product.canPublish) {
      add(body,'h3','发布前待核对');
      var blockers=add(body,'ul');
      product.publicationBlockers.forEach(function(reason){add(blockers,'li',reason);});
    }
    publication.append(body,{id:product.id,nameZh:game.nameZh,nameEn:game.nameEn,
      gameId:game.gameId,deliverySha256:product.deliverySha256,canPublish:product.canPublish});
  }
  function accept(result) {
    data = result;
    var s=data.summary, t=data.tickets, phases=data.capture.phases;
    el('overview-totals').textContent = '目录 '+s.total+' 款 · 已索引归档 '+s.archiveGames+' 款 · 当前成品 '+s.products+
      ' 款 · 本地验收证据齐备 '+s.fullVerified+' 款'+(s.unlisted===null ? '' : ' · 未列入转换入口 '+s.unlisted+' 款');
    el('overview-info').textContent = data.updated ? '归档复验更新于 '+new Date(data.updated).toLocaleString()+' · 自动复验覆盖 PG' : '等待归档复验发布最新快照';
    el('running-summary').textContent='采集排队 '+(phases.pending||0)+' 项 · 执行中 '+(phases.current||0)+
      ' 项 · 待核对结算 '+data.capture.pendingSettlement+' 窗 · 原票等待 '+(t.queued||0)+' 张 · 正在复验 '+(t.running||0)+' 张';
    renderList();
    if (current==='common-issues') renderGroups();
    renderRelease();
  }
  function refresh() {
    if (reading) return reading;
    reading=request('/api/analysis/games').then(accept).catch(function(error){
      el('overview-info').textContent=error.message;
    }).then(function(){reading=null;});
    return reading;
  }
  function selectView(id) {
    if (id!=='game-overview' && current==='game-overview') {
      detailRequest++;
      detailId='';
    }
    current=id;
    views.forEach(function(button) {
      var view=button.dataset.view;
      el(view).hidden=view!==id;
      button.setAttribute('aria-pressed',String(view===id));
    });
    if (!data) return;
    renderList();
    if (id==='common-issues') renderGroups();
    if (id==='release-review') renderRelease();
  }
  function followHash() {
    var hash=location.hash;
    if (hash.indexOf('#job-')===0) {selectView('running-queues');return;}
    if (hash.indexOf('#release-tes-')===0) { releaseKey='';selectView('release-review');return; }
    if (hash.indexOf('#game-tes-')===0) {
      selectView('game-overview');
      if (detailId!==hash.slice(6)) showGame(hash.slice(6));
      return;
    }
    var id=hash.slice(1);
    selectView(views.some(function(button){return button.dataset.view===id;}) ? id : 'game-overview');
  }
  views.forEach(function(button) {
    button.onclick=function(){location.hash=button.dataset.view;};
  });
  search.oninput=filter.onchange=function(){page=0;renderList();};
  el('overview-prev').onclick=function(){page--;renderList();};
  el('overview-next').onclick=function(){page++;renderList();};
  el('release-game').onchange=function(){
    var game=this.value;
    if (location.hash.indexOf('#release-tes-')===0)
      window.history.replaceState(null,'',game ? '#release-'+encodeURIComponent(game) : '#release-review');
    renderRelease();
  };
  window.addEventListener('hashchange',followHash);
  if (location.hash.indexOf('#game-tes-')!==0) followHash();
  // 在目录接口建立工作台会话后才请求首份详情。
  return {refresh:function(){
    if (!current && location.hash.indexOf('#game-tes-')===0) {
      selectView('game-overview');
      return refresh().then(followHash);
    }
    if (!current) followHash();
    return refresh();
  }};
};
