(function () {
  'use strict';
  window.createVendorStatus = function (request, selectedGame, newId) {
    var button=document.getElementById('connect-vendor'), badge=document.getElementById('network');
    var details=document.getElementById('vendor-details'), urls=document.getElementById('vendor-urls');
    var timer, revision=0, sending=false;
    var picker=document.getElementById('merchant-picker'), mode=document.getElementById('merchant-mode');
    var feedback=document.getElementById('merchant-feedback');
    var merchantState=null, switching=false;
    var byId=function(id){return document.getElementById(id);};
    var manage=byId('manage-merchants'), panel=byId('merchants'), choices=byId('merchant-choices');
    var filter=byId('merchant-filter'), apply=byId('merchant-apply'), result=byId('merchant-result');
    var pick=null, lastDraw='', stale=false;
    function notice(message) { result.hidden=!message; result.textContent=message; }
    function toggle(open) {
      panel.hidden=!open; manage.setAttribute('aria-expanded',String(open));
      if (open) { draw(); byId('merchant-heading').focus(); } else manage.focus();
    }
    manage.onclick=function(){toggle(panel.hidden);};
    window.addEventListener('hashchange',function(){
      if (location.hash==='#merchants' && !manage.hidden) toggle(true);
    });
    byId('merchant-close').onclick=function(){toggle(false);};
    byId('merchant-refresh').onclick=function(){notice('正在核对中继…'); manualRefresh=true; refresh();};
    var manualRefresh=false;
    filter.onchange=function(){pick=null; draw();};
    choices.onchange=function(e){
      if (e.target.name!=='binding' || e.target.disabled) return;
      pick={active:e.target.value,rev:merchantState.relay.rev};
      notice(''); draw();
    };
    apply.onclick=function(){
      if (!pick || apply.disabled) return;
      notice('正在保存并核对绑定…'); switchMerchant(pick);
    };
    var nameInput=byId('device-name'), nameForm=byId('device-form'), editingRev=null, naming=false;
    nameInput.oninput=function(){if(editingRev===null && merchantState) editingRev=merchantState.relay.profile.rev;};
    nameForm.onsubmit=function(e){
      e.preventDefault();
      if(naming || !merchantState || !merchantState.relay.profile) return;
      naming=true; draw();
      request('/api/device-profile','POST',{name:nameInput.value,rev:editingRev===null?merchantState.relay.profile.rev:editingRev})
        .then(function(data){merchantState=data;editingRev=null;nameInput.value=data.relay.profile.name;try { localStorage.setItem('fp.deviceAccount',nameInput.value); } catch (e) {}
          notice('设备账号已保存。');},
          function(error){notice(error.message);editingRev=null;})
        .then(function(){naming=false;draw();refresh();});
    };
    function ownerText(r,s) {
      var device=(r.owners || []).find(function(o){return o.id===s.owner;});
      return device?' · '+device.name+' · '+(r.online && !stale?(device.online?'在线':'离线保留'):'待核对'):
        (r.protocol===2 && (s.status==='occupied' || s.status==='mine')?' · 待补设备名':'');
    }
    byId('issue-pair-code').onclick=function(){
      var btn=this; btn.disabled=true;
      request('/api/device-pair-code','POST',{}).then(function(result){
        byId('issued-code').textContent=result.code+'（10 分钟内有效，限一台电脑）';
      },function(error){byId('issued-code').textContent=error.message;}).then(function(){btn.disabled=false;});
    };
    function draw(){
      var r=merchantState && merchantState.relay;
      byId('pair-admin').hidden=!(r && r.online && !stale && r.profile && r.profile.name==='a-lei');
      manage.hidden=!r;
      if (!r) { panel.hidden=true; return; }
      var online=r.online && !stale, enabled=online && !switching && (!r.profile || !!r.profile.name);
      nameForm.hidden=!r.profile;
      byId('device-instructions').textContent=r.protocol===1?'当前 GTT 中继为 v1，使用本机队列。中继升级后可填写设备名称。':'首次连接先保存设备名称，再分配空闲普通商户。';
      if (r.profile) {
        if (!r.profile.name && !panel.dataset.namedPrompt) {
          panel.hidden=false;manage.setAttribute('aria-expanded','true');panel.dataset.namedPrompt='1';nameInput.focus();
        }
        if (editingRev===null && document.activeElement!==nameInput) nameInput.value=r.profile.name;
        nameInput.readOnly=r.profile.name==='a-lei';
        byId('device-save').disabled=!online || naming || nameInput.readOnly;
      }
      var labels={mine:'本机固定',occupied:'已占用',free:'可绑定',unconfigured:'待接入',unknown:'待核对'};
      if (pick && (!online || pick.rev!==r.rev || !r.slots.some(function(s){return s.id===pick.active && s.status==='free';}))) {
        pick=null;
        if (!switching) notice('商户可用情况已变化，请重新选择。');
      }
      byId('merchant-current').textContent=(online?'中继在线':'中继状态待核对')+' · '+r.origin+
        ' · 本机 '+(r.profile && r.profile.name?r.profile.name+' · ':'')+(r.slot||'尚未绑定')+' · 当前可选 '+(online?r.slots.filter(function(s){return s.status==='free';}).length:'—')+' / '+r.slots.length;
      byId('merchant-selection').textContent=pick?'将绑定 '+pick.active:'选择可用商户后保存';
      apply.disabled=!enabled || !pick;
      var key=JSON.stringify([r.slots,r.slots.map(function(s){return ownerText(r,s);}),enabled,online,filter.value,pick]);
      if (key===lastDraw) return;
      lastDraw=key;
      var focused=choices.contains(document.activeElement)?document.activeElement.value:'';
      choices.textContent='';
      var restore;
      r.slots.forEach(function(s){
        if (filter.value!=='all' && filter.value!==s.mode && !(filter.value==='free' && online && s.status==='free')) return;
        var row=document.createElement('label'), radio=document.createElement('input');
        var name=document.createElement('span'), tag=document.createElement('small');
        radio.type='radio'; radio.name='binding'; radio.value=s.id;
        radio.disabled=!enabled || s.status!=='free';
        radio.checked=pick?pick.active===s.id:s.id===r.slot;
        row.className=(online?s.status:'unknown')+(radio.checked?' selected':'');
        name.textContent=(s.mode==='demo'?'演示 ':'普通 ')+s.id;
        tag.textContent=(online?labels[s.status]||'待核对':'待核对')+ownerText(r,s);
        row.appendChild(radio); row.appendChild(name); row.appendChild(tag); choices.appendChild(row);
        if (focused===s.id && !radio.disabled) restore=radio;
      });
      if (!choices.children.length) choices.textContent='当前筛选下没有可选商户。';
      if (restore) restore.focus();
    }
    function showMerchants(data) {
      var relay=data.relay;
      draw();
      if (relay && location.hash==='#merchants' && !manage.dataset.opened) {
        manage.dataset.opened='1'; toggle(true);
      }
      if (!relay) return;
      var labels={mine:'本机固定',occupied:'其他电脑已绑定',free:'可选',unconfigured:'未配置',unknown:'待连接'};
      var signature=JSON.stringify(relay.slots.map(function(s){return [s,ownerText(relay,s)];}))+'/'+relay.slot;
      if (mode.dataset.options!==signature) {
        mode.options.length=0;
        if (!relay.slot) mode.add(new Option('等待首次分配普通商户',''));
        relay.slots.forEach(function (s) {
          var item=new Option((s.mode==='demo'?'演示':'普通')+' · '+s.id+' · '+labels[s.status]+ownerText(relay,s),s.id);
          item.disabled=s.status!=='free';
          mode.add(item);
        });
        mode.dataset.options=signature;
      }
      mode.disabled=!relay.online || !!(relay.profile && !relay.profile.name);
      mode.title='本机固定使用所选商户，离线仍保留。保存所有窗口后可手动切换。';
      mode.value=data.active;
    }
    function switchMerchant(input) {
      if (switching) return;
      switching=true; revision++; draw(); mode.disabled=true;
      request('/api/merchant-profile','POST',input).then(function (data) {
        pick=null; merchantState=data; stale=false; showMerchants(data); feedback.hidden=false;
        feedback.textContent=data.relay?'本机已固定使用 '+data.active+'，断线后自动重连。':'新开窗口将使用'+(data.active==='demo'?'演示':'普通')+'商户。';
        if (data.relay) notice(feedback.textContent);
      },function (error) {
        pick=null; notice(error.message);
        feedback.hidden=false; feedback.textContent=error.message;
        if (merchantState) mode.value=merchantState.active;
      }).then(function () {
        switching=false; draw(); mode.disabled=!!(merchantState && merchantState.relay && (!merchantState.relay.online || stale)); refresh();
      });
    }
    mode.addEventListener('change',function () {
      if (mode.value && merchantState) switchMerchant({active:mode.value,rev:merchantState.relay.rev});
    });
    function time(at) { return at ? '（'+new Date(at).toLocaleTimeString()+'）' : ''; }
    function paint(data) {
      stale=false;
      if (manualRefresh) { manualRefresh=false; notice('已核对工作台记录 '+time(Date.now())); }
      if (data.merchants && !switching) {
        merchantState=data.merchants; picker.hidden=false;
        showMerchants(merchantState);
        mode.value=merchantState.active;
      }
      var sign=data.signing, cb=data.callback;
      var fixed=data.merchants && data.merchants.relay;
      var waiting=fixed && cb.state!=='ready';
      button.disabled=data.busy || !selectedGame() || !!waiting;
      button.textContent=data.busy ? '连接中…' : '连接厂商';
      badge.textContent=data.label;
      badge.className='network '+(data.state==='connected' ? 'available' :
        ['rejected','down','unavailable'].indexOf(data.state)>=0 ? 'offline' : 'pending');
      var signing='厂商启动接口尚待验证。';
      if (sign.state==='signed') signing='TES 已为测试商户签发游戏入口。';
      else if (sign.state==='history') signing='历史启动记录中，TES 返回 '+sign.code+'。点击「连接厂商」可重新验证。';
      else if (sign.message) signing=sign.message;
      document.getElementById('vendor-signing').textContent=signing+time(sign.at);
      var text=cb.state==='ready' ? '公网回调入口可达'+time(cb.at)+'。实际结算需另行核对。' :
        cb.state==='down' ? '未确认回调隧道在线。' : cb.state==='invalid' ? '固定回调域名配置无效。' :
        cb.state==='failed' ? '公网回调检查失败。' : '公网回调待核验。';
      if (cb.kind==='fixed-relay') text='固定出口 · '+cb.base+'。不会自动切回本机直连。'+
        (cb.state==='ready'?'中继已连接，实际回调以 TES 回执为准。':
          fixed && fixed.online?'设备在线，等待可用商户。':'正在自动重连。');
      if (cb.changed) text+=' 本次取得了新的临时域名，请同步到 TES 商户后台。';
      else if (cb.kind==='quick' && cb.state==='ready') text+=' 请核对 TES 商户后台登记的临时域名。';
      if (cb.verifiedAt) text+=' 最近一次已认证的 TES 回调'+time(cb.verifiedAt)+'。';
      document.getElementById('vendor-callback').textContent=text;
      var route=merchantState && merchantState.pendingSlots ?
        '当前由本机直接向 TES 签发，仍使用原商户。固定中继尚未启用，点击「连接厂商」只会重试当前商户。' : '';
      document.getElementById('vendor-issue').textContent=[route,data.issue].filter(Boolean).join(' ');
      var denied=data.queueBlocked && !waiting;
      document.getElementById('vendor-address').textContent=denied ?
        (data.address ? '本次访问 TES 域名时，网络边缘看到的出口 IP 为 '+data.address+'。' : '')+
        'TES 白名单校验未通过，队列暂停领取新任务，已开窗口不受影响。请核对当前商户的接入配置，恢复后点击「连接厂商」复验。' : '';
      var addresses=(data.callbackUrls||[]).filter(function (url) {
        return /\/(verifySession|cashGet|cashTransferInOut)$/.test(url);
      }).join('\n');
      if (urls.querySelector('pre').textContent !== addresses) urls.querySelector('pre').textContent=addresses;
      urls.hidden=!addresses;
      details.hidden=false;
    }
    function unavailable(error) {
      stale=true; manualRefresh=false; draw(); notice(error.message);
      if (merchantState && merchantState.relay) mode.disabled=true;
      badge.textContent=navigator.onLine===false ? '本机离线 · 厂商连接未知' : '厂商连接状态无法读取';
      badge.className='network offline'; button.textContent='连接厂商'; button.disabled=!selectedGame();
      document.getElementById('vendor-issue').textContent=error.message;
      details.hidden=false;
    }
    function schedule(delay) {
      clearTimeout(timer);
      if (!document.hidden) timer=setTimeout(refresh,delay);
    }
    function refresh() {
      if (sending) return;
      var current=++revision;
      clearTimeout(timer);
      request('/api/vendor-connection','GET').then(function(data) {
        if (current!==revision) return;
        paint(data); schedule(data.busy ? 1000 : 10000);
      },function(error) { if (current===revision) { unavailable(error); schedule(10000); } });
    }
    button.addEventListener('click',function () {
      var game=selectedGame();
      if (!game || button.disabled || sending) return;
      sending=true; revision++; clearTimeout(timer); button.disabled=true;
      button.textContent='连接中…'; badge.textContent='正在连接厂商'; badge.className='network pending';
      details.hidden=false; details.open=true;
      request('/api/vendor-connection','POST',{gameId:game,operationId:newId()}).then(function(data) {
        sending=false; paint(data); schedule(data.busy ? 1000 : 10000);
      },function(error) { sending=false; unavailable(error); schedule(5000); });
    });
    document.addEventListener('visibilitychange',function () { if (document.hidden) clearTimeout(timer); else refresh(); });
    window.addEventListener('online',refresh);
    window.addEventListener('offline',function () { ++revision; clearTimeout(timer); unavailable(new Error('浏览器网络已断开。')); });
    return {refresh:refresh};
  };
}());
