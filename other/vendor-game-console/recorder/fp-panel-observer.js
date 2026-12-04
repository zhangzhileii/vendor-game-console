// 同一可见面板允许持续加载；关页、换面板或更换文档会取消本次观察。
(probe, options, report) => {
  if (window.top===window) return;
  let generation=0;
  let openPanel=null;
  let visibilityObserver=null;
  const recorded=new Set();
  function cancel(){
    generation++;
    openPanel=null;
    if(visibilityObserver)visibilityObserver.disconnect();
    visibilityObserver=null;
  }
  function watchPanel(element) {
    openPanel=element;
    visibilityObserver=new MutationObserver(()=>{
      if(!element.isConnected || !element.getClientRects().length || element.closest('[hidden],[aria-hidden=true]')){cancel();return}
      for(let e=element;e;e=e.parentElement){
        const style=getComputedStyle(e);
        if(style.visibility!=='visible' || style.display==='none' || Number(style.opacity)<=.02){cancel();return}
      }
    });
    for(let e=element;e;e=e.parentElement)visibilityObserver.observe(e,{attributes:true,childList:true,
      attributeFilter:['hidden','aria-hidden','class','style']});
  }
  function pressed(event) {
    if (recorded.size===2 || !event.isTrusted || (event.type==='keydown' && (!['Enter',' '].includes(event.key)||event.repeat)) ||
        (event.type==='pointerdown' && event.button!==0))return;
    const action=probe({...options,want:'panelGesture',gesture:{target:event.target,x:event.clientX,y:event.clientY}});
    const classic=action && typeof action==='object' && typeof action.classicFrom==='string';
    if(!action && openPanel?.contains(event.target) && openPanel.tagName!=='CANVAS')return;
    cancel();
    if (!action || (!classic && recorded.has(action)))return;
    const current=generation, started=performance.now();
    let last='', openedPage='';
    async function sample() {
      if(current!==generation)return;
      const age=performance.now()-started;
      const contents=probe({...options,want:'panelContent',includePanelElement:true});
      const panel=classic ? contents?.classic : contents?.[action];
      const kind=classic ? panel?.kind : action;
      if(classic && panel?.page && panel.page!==action.classicFrom){
        if(openedPage && openedPage!==panel.page){cancel();return}
        openedPage=panel.page;
      }
      if(classic && openedPage && panel?.page!==openedPage){cancel();return}
      if((openPanel && openPanel!==panel?.element) || (!panel && age>45000)){cancel();return}
      if(!openPanel && panel?.element)watchPanel(panel.element);
      const text=classic && (!kind || panel.page===action.classicFrom || recorded.has(kind)) ? '' : panel?.evidenceText || '';
      const atlas=panel?.evidenceAtlas, signature=panel?.atlasRequired && !atlas ? '' :
        atlas ? JSON.stringify([text,atlas]) : text;
      if(signature && signature===last && await report(kind,text.slice(0,32768),atlas||null,performance.timeOrigin)){
        recorded.add(kind);
        if(current===generation)cancel();
        return;
      }
      const delay=signature && signature!==last || age<4000 ? 250 : age<12000 ? 750 : 2000;
      last=signature;
      setTimeout(sample,delay);
    }
    setTimeout(sample,150);
  }
  window.addEventListener('pointerdown',pressed,true);
  window.addEventListener('keydown',pressed,true);
  // 老版 PG 从 Cocos 菜单动态挂载独立 DOM。原生触摸、键盘或辅助输入均可能让正文出现。
  // 只核对已展示的专属内页，连续两次读到同一份正文后再归给录制该文档的窗口。
  const nativeSelector='#game-shell #game-overlay .rules > #rules-container,#game-shell #game-overlay .paytable > #paytable-container,#user-profile #user-profile-rules-internal-page,#user-profile #user-profile-paytable-internal-page';
  const panelKind=n=>n.id==='rules-container' || n.id==='user-profile-rules-internal-page' ? 'rules' : 'paytable';
  let nativeTimer=0,nativeObserver=null,priorElement=null,priorSignature='';
  // 有的客户端先挂载隐藏面板，再只改祖先的 class。仅在这些节点上监听可见性，
  // 避免把主游戏动画的每次样式变动都送入面板探测。
  const nativeVisibility=new MutationObserver(()=>scheduleNative(150));
  function watchNativeVisibility(nodes){
    nativeVisibility.disconnect();
    for(const node of nodes)for(let e=node;e;e=e.parentElement){
      nativeVisibility.observe(e,{attributes:true,attributeFilter:['hidden','aria-hidden','class','style']});
    }
  }
  function scheduleNative(delay){
    if(!nativeTimer && recorded.size<2)nativeTimer=setTimeout(checkNative,delay);
  }
  async function checkNative(){
    nativeTimer=0;
    const candidates=Array.from(document.querySelectorAll(nativeSelector)).filter(n=>!recorded.has(panelKind(n)));
    watchNativeVisibility(candidates);
    const nodes=candidates.filter(n=>n.getClientRects().length && !n.closest('[hidden],[aria-hidden=true]'));
    if(!nodes.length){priorElement=null;priorSignature='';return}
    const contents=probe({...options,want:'panelContent',includePanelElement:true});
    for(const node of nodes){
      const kind=panelKind(node), panel=contents?.[kind];
      if((!panel?.nativeShell && !panel?.walletPage) || !panel.ready || panel.element!==node)continue;
      const text=panel.evidenceText || '', atlas=panel.evidenceAtlas;
      const signature=panel.atlasRequired && !atlas ? '' : atlas ? JSON.stringify([text,atlas]) : text;
      if(signature && priorElement===node && priorSignature===signature && await report(kind,text.slice(0,32768),atlas || null,performance.timeOrigin)){
        recorded.add(kind);priorElement=null;priorSignature='';
        if(recorded.size===2){nativeVisibility.disconnect();nativeObserver?.disconnect()}
        break;
      }
      priorElement=node;priorSignature=signature;
    }
    scheduleNative(450);
  }
  function listen(){
    if(!document.body)return;
    nativeObserver=new MutationObserver(records=>{
      if(nativeTimer || recorded.size===2)return;
      if(records.some(r=>Array.from(r.addedNodes).some(n=>n.nodeType===1 &&
          (n.matches(nativeSelector) || n.querySelector(nativeSelector)))))scheduleNative(150);
    });
    nativeObserver.observe(document.body,{childList:true,subtree:true});
    scheduleNative(150);
  }
  if(document.body)listen();else document.addEventListener('DOMContentLoaded',listen,{once:true});
  window.addEventListener('pagehide',()=>{cancel();clearTimeout(nativeTimer);nativeObserver?.disconnect();nativeVisibility.disconnect()},true);
}
