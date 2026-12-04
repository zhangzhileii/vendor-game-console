// 只读取页面当前可见的控件和 Cocos 场景，实际点击统一交给 Playwright。
({labels, want, gesture, ownedPlan, ownedKind, includePanelElement=false, classicMenu=false, expectedAutoMax, requirePlayable=false, localAcceptance=false, notices={}, networkTitles=[], networkDetails=[]},classicProbe) => {
  const norm = value => String(value || '').trim().toLowerCase().replace(/[\s._:\-!！]/g, '');
  const aliases = Object.fromEntries(Object.entries(labels).map(([k, values]) => [k, values.map(norm)]));
  const matches = (key, text) => aliases[key].includes(norm(text));
  // 这些完整提示来自 PG 已抓取的中英文语言包。仅凭“重试”按钮无法判断原因。
  const messageKey = s => String(s || '').trim().toLowerCase().replace(/[\s.。,…，!！]+/g, '');
  const noticeKeys = new Set([...Object.keys(notices), ...networkTitles, ...networkDetails]);
  const noticesShown = new Set();
  const visible = e => {
    const b=e.getBoundingClientRect(), s=getComputedStyle(e);
    return b.width>1 && b.height>1 && b.bottom>0 && b.top<innerHeight && b.right>0 && b.left<innerWidth &&
      s.visibility!=='hidden' && s.display!=='none' && Number(s.opacity)>0.02 && !e.closest('[hidden],[aria-hidden=true]');
  };
  function layerVisible(e) {
    if (!visible(e)) return false;
    for (let n=e.parentElement; n; n=n.parentElement) {
      const s=getComputedStyle(n);
      if (s.display==='none' || s.visibility==='hidden' || Number(s.opacity)<=.02) return false;
    }
    return true;
  }
  // 原版 HistoryVrfPopup 是可选的交易单号查询。只在同一张可见卡片上确认原文、域名和两种选项。
  const pgCopy = [
    ['Official and Genuine PG Games','skip the verification','Ignore','Accept'],
    ['PG官方正版游戏','跳过验证','忽略','接受']
  ];
  const compact = v => String(v || '').replace(/\s+/g,'').toLowerCase();
  const visibleText = document.body?.innerText || '';
  // PG 的首屏可能直接把百分比画在 Cocos 标签中，场景和 GameInfo 都会比转轴先就绪。
  const loadText = /(?:^|[\r\n])\s*(loading(?:\s+(?:resources?|scenes?|game))?|reading info|(?:正在)?(?:加载|載入)(?:资源|資源|场景|場景|游戏|遊戲)?(?:中)?)\s*[.…:：\s]*[\[（(]?\s*(\d{1,3})\s*%\s*[\]）)]?\s*(?=$|[\r\n])/i;
  function percent(text) {
    const match=loadText.exec(text || '');
    return match && Number(match[2])<=100 ? {value:Number(match[2])/100,phase:norm(match[1])} : null;
  }
  function loadingSnapshot(value,phase='loading') {
    return want ? null : {busy:true,loadProgress:value,loadPhase:phase,controls:{},panels:{},interruption:null,renderedScene:false};
  }
  let loadProgress=percent(visibleText);
  if (loadProgress!==null && want!=='panelContent') return loadingSnapshot(loadProgress.value,loadProgress.phase);
  for (const el of document.querySelectorAll('progress,[role=progressbar]')) {
    if (!visible(el)) continue;
    const native=el.tagName==='PROGRESS' && el.hasAttribute('value');
    const value=native ? el.value : el.getAttribute('aria-valuenow');
    const max=native ? el.max : Number(el.getAttribute('aria-valuemax') || 100);
    if(want!=='panelContent')return loadingSnapshot(value!==null && max>0 && Number(value)>=0 ? Number(value)/max : null);
  }
  const pageWords=compact(visibleText);
  const pgLanguage=pgCopy.find(([title])=>pageWords.includes(compact(title)));
  const officialAddress=text=>/https:\/\/verify\.pgsoft\.com\/?(?=\s|$)/i.test(text);
  let pgNotice = null, pgIgnore = null;
  if(pgLanguage){
    const [title,skip,ignore,accept]=pgLanguage;
    const choices=Array.from(document.querySelectorAll('button,[role=button],input[type=button],div,span,a,label')).filter(e=>{
      if(e.children.length && !e.matches('button,[role=button],input[type=button]'))return false;
      return [ignore,accept].includes((e.value||e.textContent||'').trim())&&visible(e);
    });
    const buttons=new Map();
    for(const label of choices){
      const action=label.closest('button,[role=button],input[type=button],a[href]')||label;
      buttons.set(action,(label.value||label.textContent).trim());
    }
    for(const [button,label] of buttons){
      if(label!==ignore)continue;
      for(let box=button.parentElement;box&&box!==document.body;box=box.parentElement){
        if(box.matches('article,[role=document]') || box.querySelector('canvas'))break;
        const contents=box.innerText||'';
        if(!compact(contents).includes(compact(title))||!compact(contents).includes(compact(skip))||!officialAddress(contents))continue;
        const local=[...buttons].filter(([e])=>box.contains(e));
        if(!local.some(([,value])=>value===accept))continue;
        const r=button.getBoundingClientRect(), hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
        const ready=visible(box)&&!button.disabled&&!button.closest('[aria-disabled=true],[inert]')&&button.contains(hit);
        if(pgNotice && pgNotice!==box){pgIgnore=null;break;}
        pgNotice=box;
        pgIgnore=ready&&local.filter(([,value])=>value===ignore).length===1&&
          local.filter(([,value])=>value===accept).length===1 ? button : null;
        break;
      }
    }
  }
  const tokens = e => [e.id, ...e.classList, e.getAttribute('data-action'), e.getAttribute('data-testid')].filter(Boolean);
  const exactText = e => [e.getAttribute('aria-label'),e.title,e.getAttribute('alt'),e.getAttribute('value'),
    e.children.length < 4 ? e.textContent : ''].filter(s=>s && s.length<65);
  const stateOf = e => {
    for (const a of ['aria-pressed','aria-checked','data-enabled','data-active','data-state']) {
      const val = e.getAttribute(a);
      if (['true','on','checked','active','enabled'].includes(val)) return true;
      if (['false','off','unchecked','inactive','disabled'].includes(val)) return false;
    }
    if (e.matches('input[type=checkbox]')) return e.checked;
    const words=[...e.classList,...(e.firstElementChild?.classList||[])];
    if(words.some(v=>/^(?:is-)?(?:active|on|checked)$/.test(v)))return true;
    if(words.some(v=>/^(?:is-)?(?:off|unchecked|inactive)$/.test(v)))return false;
    return null;
  };
  const out={}, register=(key, target, priority)=>{
    if(!out[key]||out[key].priority<priority)out[key]={...target,priority};
    else if(out[key].priority===priority && (out[key].element!==target.element || out[key].node!==target.node))out[key].ambiguous=true;
  };
  const all=Array.from(document.querySelectorAll('button,a,[role],input,output,[aria-label],[title],[alt],[id],[class],[data-action],[data-testid],span,label,h1,h2,h3,h4,dialog'));
  const domKeys=['welcome','device','menu','sound','paytable','rules','history','close','turbo','speedOptions','spin','autoOpen','autoStop'];
  const nodeNames={
    welcome:['__startedButton','getStartedButton','splash-start-button'],
    menu:['more_menu_button','MoreMenuButton','menu_button','wallet_button_sensor','wallet_button','openUserProfileMenu','user-profile-button','hamburger','menu-toggle','open-menu','settings-button'],
    sound:['sound_button','SoundButton','muteButton','sound-toggle','user-profile-sound-on-button','user-profile-sound-off-button'],
    paytable:['PayoutButton','paytable_button','paytable-button','user-profile-paytable-button'],
    rules:['RulesButton','game-rules-button','user-profile-rules-button'],
    history:['HistoryButton','game-history-button','user-profile-history-button'],
    close:['CloseMoreMenuButton','paytable-rules-dismiss-button','game-list-nav-image-container','dismiss-button','close-button','back-button'],
    turbo:['turbo_spin_button','TurboButton','TurboSpinButton','QuickSpinButton','turbo-toggle'],
    speedOptions:['SpinOptionsButton','spin-options-button'],
    spin:['SpinButton','spin_button_controller','clickSpinButton','spin-button'], device:['npve_continue_button_port','npve_continue_button_land'],
    autoOpen:['auto-spin-button','autoplay-button'], autoStop:['stop-auto-spin','stop-autoplay']
  };
  const known = Object.fromEntries(Object.entries(nodeNames).map(([k,v])=>[k,v.map(norm)]));
  const controlNames = new Set(domKeys.flatMap(k=>known[k]));
  const controlWords = new Set(domKeys.flatMap(k=>aliases[k]));
  const clickableSelector='button,[role=button],[role=switch],[role=menuitem],a[href],input[type=button],input[type=checkbox],input[type=submit]';
  const domCandidates=[];
  for (const e of all) {
    const texts=exactText(e), keys=tokens(e).map(norm);
    if(!texts.length&&!keys.length)continue;
    const words=texts.map(norm);
    if (!keys.some(s=>controlNames.has(s)) && !words.some(s=>controlWords.has(s))) continue;
    for(const k of domKeys) {
      const named=keys.some(s=>known[k].includes(s)), text=words.some(s=>aliases[k].includes(s));
      if(!named&&!text)continue;
      const target=e.closest(clickableSelector)||e;
      const real=named || target.matches(clickableSelector) || typeof target.onclick==='function' || getComputedStyle(target).cursor==='pointer';
      if(!real || !visible(target))continue;
      const r=target.getBoundingClientRect();
      if(!target.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)))continue;
      const enabled=!target.disabled&&target.getAttribute('aria-disabled')!=='true'&&getComputedStyle(target).pointerEvents!=='none';
      const soundStatus=k==='sound' ? /^user-profile-sound-(on|off)-button$/.exec(target.id) : null;
      const c={element:target, enabled, state:soundStatus ? soundStatus[1]==='on' : stateOf(target), label:texts.join(' ').slice(0,75)};
      register(k,c,named?110:100);
      domCandidates.push([k,target]);
    }
  }
  let cc=window.cc, scene=cc?.director?.getScene?.() || cc?.director?._scene;
  const canvas=cc?.game?.canvas || document.querySelector('canvas#GameCanvas');
  const ancestor=(n,name)=>{for(let a=n;a;a=a.parent)if(a.name===name)return a;return null};
  const canvasLabels=[], remaining=[];
  let autoRunning=false, reelsVisible=false;
  if(scene&&canvas&&visible(canvas)) {
    const r=canvas.getBoundingClientRect(), view=cc.view, vp=view?.getViewportRect?.();
    function project(node,offset) {
      const camera=vp && cc.Camera?.findCamera?.(node);
      if(!camera || !node.convertToWorldSpaceAR)return null;
      const p=camera.getWorldToScreenPoint(node.convertToWorldSpaceAR(offset));
      const u=(vp.x+p.x*view.getScaleX())/canvas.width, v=(vp.y+p.y*view.getScaleY())/canvas.height;
      return {x:(view._isRotated?v:u)*r.width,y:(view._isRotated?u:1-v)*r.height};
    }
    function insideCircle(collider) {
      if(!gesture || gesture.target!==canvas || !collider || collider.enabled===false || collider.enabledInHierarchy===false)return false;
      const n=collider.node || collider;
      if(!n.activeInHierarchy)return false;
      const off=collider.offset || cc.v2((.5-n.anchorX)*n.width,(.5-n.anchorY)*n.height);
      const radius=collider.radius || Math.min(n.width,n.height)/2;
      if(!(radius>0))return false;
      const p=project(n,off),px=project(n,cc.v2(off.x+radius,off.y)),py=project(n,cc.v2(off.x,off.y+radius));
      if(!p || !px || !py)return false;
      const a=px.x-p.x,b=py.x-p.x,c=px.y-p.y,d=py.y-p.y,det=a*d-b*c;
      if(!Number.isFinite(det) || Math.abs(det)<.001)return false;
      const x=gesture.x-r.left-p.x,y=gesture.y-r.top-p.y;
      return ((d*x-b*y)/det)**2+((a*y-c*x)/det)**2<=1;
    }
    // Cocos Creator 2.x 的相机输出设计空间坐标，按当前 viewport 和像素比例映射到画布。
    const point=(node, preferCollider=false, preferIcon=true)=>{
      let n=node, offset;
      if(!vp||!cc.Camera?.findCamera)return null;
      // PG 旧版的三横线按钮有一部分在画布外。图标仍位于按钮的命中区内。
      if(preferCollider && preferIcon){
        const control=(n._components||[]).find(c=>c.enabled!==false&&c.enabledInHierarchy!==false&&
          (c.collider||c.circleCollider)&&c.iconSprite&&c.iconSprite.enabled!==false);
        const icon=control?.iconSprite.node||control?.iconSprite;
        if(icon&&icon!==n&&icon.activeInHierarchy&&icon.opacity!==0){const visibleIcon=point(icon);if(visibleIcon)return visibleIcon;}
      }
      if(preferCollider||!(n.width>0&&n.height>0)){
        const hit=(n._components||[]).filter(c=>c.enabled!==false&&c.enabledInHierarchy!==false).map(c=>c.circleCollider).find(c=>c?.node&&c.radius>0&&c.enabled!==false&&
          c.enabledInHierarchy!==false&&c.node.activeInHierarchy!==false);
        if(hit){n=hit.node; offset=hit.offset||cc.v2(0,0);}
      }
      if(!offset && n.width>0 && n.height>0)offset=cc.v2((0.5-n.anchorX)*n.width,(0.5-n.anchorY)*n.height);
      if(!offset)return null;
      if(!n.convertToWorldSpaceAR)return null;
      const center=project(n,offset);
      if(!center)return null;
      const {x,y}=center;
      if(!Number.isFinite(x)||!Number.isFinite(y)||x<1||y<1||x>=r.width-1||y>=r.height-1||document.elementFromPoint(r.left+x,r.top+y)!==canvas)return null;
      return {x,y};
    };
    // 部分原版次数显示用数字精灵拼字。只取明确属于次数容器、横向依次排列的数字。
    const readAutoNumber=node=>{
      const components=(node?._components||[]).filter(c=>c.enabled!==false&&c.enabledInHierarchy!==false);
      const label=components.find(c=>typeof c.string==='string'&&/^\s*\d{1,9}\s*$/.test(c.string));
      if(label)return Number(label.string);
      const container=components.find(c=>c.numberContainer)?.numberContainer;
      if(!container?.activeInHierarchy)return null;
      const digits=[];
      const drawn=n=>n.activeInHierarchy&&n.opacity!==0&&n.scaleX!==0&&n.scaleY!==0;
      for(const child of container.children||[]){
        if(!drawn(child))continue;
        // Lucky Mischief 的每位数字为 container > numberSprite，位置在外层容器。
        const glyphs=[child,...(child.children||[]).filter(n=>n.name==='numberSprite'&&drawn(n))];
        const sprites=glyphs.flatMap(n=>(n._components||[]).filter(c=>c.enabled!==false&&c.spriteFrame));
        const name=sprites.length===1?sprites[0].spriteFrame.name:'';
        const match=/^(?:[a-z_]*num_|sm_gold_|blue_)?(\d)$/i.exec(name);
        if(!match||!Number.isFinite(child.x))return null;
        digits.push({x:child.x,digit:match[1]});
      }
      if(!digits.length||digits.length>9||new Set(digits.map(item=>item.x)).size!==digits.length)return null;
      return Number(digits.sort((a,b)=>a.x-b.x).map(item=>item.digit).join(''));
    };
    const stack=[scene], spinChildren=new WeakSet();
    while(stack.length){
      const n=stack.pop();
      if(!n || n.activeInHierarchy===false || n.opacity===0 || n.scaleX===0 || n.scaleY===0)continue;
      const children=n.children||[];
      stack.push(...children);
      const comps=n._components||[], text=comps.find(c=>c.enabled!==false&&typeof c.string==='string')?.string || '';
      const fortuneSpin = c=>c.__classname__==='FGSpinButtonController' && n.name==='spin_button' && n.parent?.name==='SpinButtonHolder'
        && (localAcceptance || /\/3\/index\.html$/.test(location.pathname));
      const operaSpin = c=>c.__classname__==='ODSpinButtonController' && /\/93\/index\.html$/.test(location.pathname);
      const spinInput=comps.find(c=>['GSpinButtonController','SpinButtonViewController','DSMSpinButtonController','DOMSpinButtonController','MHWSpinButtonController'].includes(c.__classname__) ||
        fortuneSpin(c) || operaSpin(c));
      const insideSpin=spinChildren.has(n);
      if(spinInput||insideSpin)for(const child of children)if(child)spinChildren.add(child);
      if(text.trim()&&text.length<600){
        loadProgress=percent(text);
        if (loadProgress!==null && want!=='panelContent') return loadingSnapshot(loadProgress.value,loadProgress.phase);
        canvasLabels.push(text);
        const key=messageKey(text);
        if(noticeKeys.has(key)&&point(n))noticesShown.add(key);
      }
      const name=norm(n.name), handlers=[];
      if (/^(?:reels|reelset|reelcontainer|reelscontainer)$/.test(name)) reelsVisible=true;
      for(const c of comps)for(const evt of c.clickEvents||[])if(evt.handler)handlers.push(evt.handler);
      const handlerNames=handlers.map(norm);
      const settingTurbo=comps.some(c=>c.__classname__==='SettingTurboSpinButton'&&c.enabled!==false&&c.enabledInHierarchy!==false);
      // 大多数精灵只负责绘制。其可见标签和子节点已处理，无需再逐项匹配所有操作。
      if (!controlNames.has(name) && !handlerNames.some(s=>controlNames.has(s)) &&
          !spinInput && !settingTurbo && name!=='turboeffectsprite') continue;
      for(const k of domKeys) {
        const byHandler=handlerNames.some(h=>known[k].includes(h)), byName=known[k].includes(name);
        // Anubis 等 PG 游戏在正式控制器内还有名为 spin_button 的纯精灵。
        // 以实际处理单转交互的组件作为目标，两个独立控制器仍须判为不明确。
        const spinController=k==='spin'&&!!spinInput&&(name==='spinbuttoncontroller'||operaSpin(spinInput));
        const directSpin=spinController && ['DSMSpinButtonController','DOMSpinButtonController','MHWSpinButtonController'].includes(spinInput.__classname__);
        if(k==='autoOpen'&&byName&&!byHandler&&!comps.some(c=>c.__classname__==='SpinOptionsButton'||
            typeof c.interactable==='boolean'||(c.iconSprite&&c.circleCollider)))continue;
        // PG 钱包版在标题、按钮根节点之外还公开了可见闪电图标及其当前状态。
        const turboButton=k==='turbo'&&settingTurbo;
        const turboIcon=k==='turbo' && name==='turboeffectsprite' && comps.some(c=>['turboon','turbooff'].includes(norm(c.spriteFrame?.name)));
        if(!byHandler&&!byName&&!turboIcon&&!turboButton&&!spinController)continue;
        const button=comps.find(c=>typeof c.interactable==='boolean');
        let inputReady=true;
        let manualHit;
        if(k==='spin'){
          const circle=spinInput?.circleCollider;
          // GSpin 的停止动画和自动旋转也接受点击，手动单转只认 ENABLED(0) 和 IDLE(1)。
          const manualIdle=spinInput?.__classname__!=='GSpinButtonController'||(
            (!('animationState' in spinInput)||spinInput.animationState===1)&&(!('mode' in spinInput)||spinInput.mode===0));
          inputReady=manualIdle&&spinInput?.enabled!==false&&spinInput?.enabledInHierarchy!==false&&
            circle?.enabled!==false&&circle?.enabledInHierarchy!==false&&circle?.node?.activeInHierarchy!==false;
          if(spinInput && (fortuneSpin(spinInput)||operaSpin(spinInput))){
            // 开门动画期间控件已显示，原版仍在禁用单转；以控制器进入手动空闲态为准。
            inputReady=inputReady && spinInput.mode===0 && spinInput.animationState===1;
            if(operaSpin(spinInput)){
              const listeners=n._bubblingListeners?._callbackTable?.touchend?.callbackInfos;
              inputReady=inputReady && spinInput.ds===true && !!listeners?.some(h=>h.target===spinInput&&typeof h.callback==='function');
            }
          }
          if(directSpin){
            // 这几款由控制器监听触摸。万胜狂欢夜用独立单转/自动图层，另两款切换箭头贴图。
            const owned=n._bubblingListeners?._callbackTable?.touchend?.callbackInfos;
            const manualLook=spinInput.__classname__==='MHWSpinButtonController'
              ? spinInput.uiSpinNode?.activeInHierarchy===true && spinInput.autoSpinNode?.activeInHierarchy===false &&
                spinInput._isTouching===false
              : spinInput.spinButtonHolder?.activeInHierarchy===true && spinInput.autoSpinHolder?.activeInHierarchy===false &&
                !!spinInput.arrowSF && spinInput.arrowSprite?.spriteFrame===spinInput.arrowSF;
            inputReady=inputReady && spinInput._mode===0 && spinInput._animationState===1 && spinInput._isInteractable===true &&
              manualLook && !!owned?.some(h=>h.target===spinInput && typeof h.callback==='function');
          }
          if(spinController && spinInput.__classname__==='SpinButtonViewController' && !(n.width>0 && n.height>0)
              && !circle && spinInput.normalSpinCollider){
            // 唐伯虎的控制器自身无尺寸；单转和自动旋转分别绑定在两个独立的 Cocos 输入节点上。
            const hit=spinInput.normalSpinCollider, auto=spinInput.autoSpinCollider;
            let ancestor=hit;
            while(ancestor && ancestor!==n && ancestor.activeInHierarchy && ancestor.opacity!==0)ancestor=ancestor.parent;
            const listens=type=>typeof hit.hasEventListener==='function' ? hit.hasEventListener(type) :
              hit._bubblingListeners?._callbackTable?.[type]?.callbackInfos?.some(c=>typeof c?.callback==='function');
            if(ancestor!==n || hit===auto || !auto || auto.activeInHierarchy || norm(hit.name)!=='spinbuttoncollider' ||
               !(hit.width>0 && hit.height>0) || !listens('touchstart') || !listens('touchend') ||
               spinInput.spinArrowSprite?.spriteFrame!==spinInput.normalArrowSF || !spinInput.normalArrowSF)continue;
            manualHit=hit;
          }
          if(insideSpin&&!spinInput&&!button&&!byHandler&&norm(n.name)==='spinbutton'&&
            comps.some(c=>c.__classname__==='cc.Sprite'))continue;
        }
        const menuButton=k==='menu'&&norm(n.name)==='moremenubutton'&&comps.some(c=>
          c.enabled!==false&&c.enabledInHierarchy!==false&&((c.iconSprite&&c.circleCollider)||
            c.__classname__==='MoreMenuButton'||(c===button&&c.interactable)));
        const root=ancestor(n,'setting_menu'), menuLayer=ancestor(n,'MoreMenuLayer');
        const menuAction=root && menuLayer && ({rules:'RulesButton',paytable:'PayoutButton',close:'CloseMoreMenuButton'})[k]===n.name;
        if(k==='paytable' && n.name==='payout_button' && !menuLayer && !byHandler)continue;
        const spinCollider=k==='spin' && !!spinInput?.circleCollider;
        const p=manualHit ? point(manualHit) : point(n,spinCollider||menuButton||['sound','paytable','rules','history','close','autoOpen','turbo'].includes(k),!spinCollider); if(!p)continue;
        // Anubis 的同名大面积 sensor 是 cc.Widget/HitPassThrough，真正的钱包按钮
        // 使用 cc.Button.openUserProfileMenu。无点击组件的 sensor 不能代替它。
        if(k==='menu' && norm(n.name)==='walletbuttonsensor' && !byHandler && !button)continue;
        const walletAction=k==='menu'&&handlers.some(h=>h==='openUserProfileMenu')&&!!button&&button.enabled!==false;
        let state=null;
        if(k==='sound'||k==='turbo') {
          const active=[n], icons=[];
          while(active.length){
            const a=active.pop();
            if(!a||a.activeInHierarchy===false||a.opacity===0)continue;
            for(const c of a._components||[]){if(c.spriteFrame?.name)icons.push(norm(c.spriteFrame.name));}
            active.push(...(a.children||[]));
          }
          const on=icons.some(s=>s.includes(k+'on')||s.includes(k+'spinon'));
          const off=icons.some(s=>s.includes(k+'off')||s.includes(k+'spinoff'));
          // 旧版 SettingTurboSpinButton 在关闭时也会预绘 on 图标，以点击后的游戏提示判定实际状态。
          if(on!==off&&!turboButton)state=on;
        }
        const hitCircle=want==='panelGesture' && comps.some(c=>c.enabled!==false && c.enabledInHierarchy!==false && insideCircle(c.circleCollider));
        register(k,{element:canvas,node:n,point:p,hitCircle,state,label:n.name,walletAction,menuRoot:(menuButton || menuAction)?root:null,
          enabled:inputReady&&(directSpin||!button||(button.interactable&&button.enabled!==false))},menuAction?95:menuButton?90:byHandler?83:spinController?82:turboIcon?80:byName&&button?76:70);
      }
      // PG 的剩余次数按钮用于停止自动旋转。主单转图案和自动次数按钮在同一控制器内。
      if(spinInput && spinInput.enabled!==false && spinInput.enabledInHierarchy!==false){
        const isGSpin=spinInput.__classname__==='GSpinButtonController'&&'mode' in spinInput;
        const holder=spinInput.autoSpinHolder||spinInput.autoSpinNode;
        const count=spinInput.autoSpinNumberDisplayNode||spinInput.autoSpinNumNode;
        const display=count?.node||count, value=readAutoNumber(display);
        // Alibaba 的旧版 GSpin 用同一个 cc.Button。只在原版 mode=2 且次数已绘出时使用。
        const shared=isGSpin && spinInput.mode===2 && value!==null &&
          spinInput.spinButton?.__classname__==='cc.Button' && spinInput.spinButton.interactable;
        const collider=spinInput.autoSpinCollider||(shared?spinInput.spinButton:null);
        const target=collider?.node||collider;
        const active=holder?.activeInHierarchy && holder.opacity!==0 && display?.activeInHierarchy && display.opacity!==0 &&
          point(display) && (isGSpin?spinInput.mode===2:value!==null||target?.activeInHierarchy&&
            ['autospincollider','autospinbuttoncollider'].includes(norm(target.name)));
        if(active){
          autoRunning=true;
          if(value!==null)remaining.push(value);
        }
        if(active && target?.activeInHierarchy && collider.enabled!==false && collider.enabledInHierarchy!==false){
          const pos=point(target);
          if(pos){
            register('autoStop',{element:canvas,node:target,point:pos,state:true,label:target.name,enabled:true},92);
          }
        }
      }
    }
  }
  // 只把面板本身及其内容作为打开证据，菜单里可点击的同名标签不计入。
  const visually = s=>Array.from(document.querySelectorAll(s)).filter(visible);
  const loading=e=>Array.from(e.querySelectorAll('[aria-busy=true],[role=progressbar],progress,.spinner,.loading-spinner,[class$="-loading"],[class*="loading-indicator"]')).some(visible)
    || /^(?:loading|加载中|載入中|carregando|cargando)[\s.…]*$/i.test((e.innerText||'').trim());
  const panels={}, body=document.body;
  const headingSelector='h1,h2,h3,h4,[role=heading],[class*="title"],[class*="heading"],[class*="header"]';
  const modalSelector='dialog,[role=dialog],[aria-modal=true],[class*="dialog"],[class$="-overlay"],[class*="modal"],[class*="paytable-rules-container"],[class*="game-list-container"]';
  const modals=visually(modalSelector).filter(e=>e.getBoundingClientRect().height>40 && layerVisible(e));
  // 仅收集已绘制且未被遮挡的正文。菜单、标题、错误提示与隐藏预加载节点不能作为完成证据。
  function evidenceText(kind, region) {
    if (!region || !['rules','paytable'].includes(kind) || !visible(region) || loading(region)) return '';
    const walker=document.createTreeWalker(region,NodeFilter.SHOW_TEXT), parts=[];
    const ignored='button,a,[role=button],[role=menuitem],input,script,style,template,[aria-hidden=true],[hidden],[inert]';
    for(let node; (node=walker.nextNode());) {
      const parent=node.parentElement, value=node.textContent.trim();
      if(!parent || !value || parent.closest(ignored) || domKeys.some(key=>matches(key,value)))continue;
      let concealed=false;
      for(let e=parent;e;e=e.parentElement){
        const style=getComputedStyle(e);
        if(style.display==='none'||style.visibility!=='visible'||Number(style.opacity)<=0.02){concealed=true;break;}
      }
      if(concealed)continue;
      const range=document.createRange();range.selectNodeContents(node);
      const drawn=Array.from(range.getClientRects()).some(r=>{
        const x=(Math.max(0,r.left)+Math.min(innerWidth,r.right))/2, y=(Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2;
        return r.width>0 && r.height>0 && r.bottom>0 && r.top<innerHeight && r.right>0 && r.left<innerWidth &&
          parent.contains(document.elementFromPoint(x,y));
      });
      if(drawn)parts.push(value);
    }
    const text=parts.join(' ').replace(/\s+/g,' ').trim();
    if (!text || /(?:failed to load|unable to load|loading[. …]|加载失败|載入失敗|正在加载|載入中)/i.test(text) ||
       Array.from(region.querySelectorAll('img')).some(img=>visible(img)&&(!img.complete||!img.naturalWidth)))return '';
    if(kind==='rules') {
      const mechanic=/(?:reels?|wild|scatter|spin|payline|symbols?|awarded|winning|投注|获奖|獲獎|中奖|中獎|赔付|賠付|支付线|支付線|符号|符號|旋转|旋轉|转轴|轉軸|giros?|símbolos?|รางวัล|สัญลักษณ์|당첨|릴|biểu tượng)/i;
      return text.length>=16 && mechanic.test(text) ? text : '';
    }
    // 符号赔付明细应有数量/倍率关系或分列的数值，单个余额、条数或任意配图都不能通过。
    const numbers=text.match(/\d+(?:[.,]\d+)?/g)||[];
    const awards=/(?:symbol|pays?\b|payout|award|multiplier|wild|scatter|符号|符號|赔率|賠率|赔付|賠付|倍率|派彩|símbolo|prêmio|รางวัล|지급|trả thưởng)/i;
    return numbers.length>=2 && (awards.test(text)||/\d\s*(?:[×x=:：→]|of a kind)\s*\d/i.test(text)) ? text : '';
  }
  function observedContent(kind, region, panel) {
    if(!region || (panel.nativeShell && !panel.ready) || !['rules','paytable'].includes(kind) ||
       !['panelContent','panelGesture'].includes(want))return;
    if(panel.ready)panel.evidenceText=evidenceText(kind,region);
    if(kind!=='paytable' || loading(region))return;
    // 旧版和新版线图使用不同的类名，原件尺寸、像素和摘要仍由录制器核对。
    let atlas;
    for(const tile of region.querySelectorAll('.paytable_payline,.paytable_paylines,.payline_packed')){
      const name=Array.from(tile.classList).map(c=>/^(?:pl|paytable_|pay_line_|payline_)0*([1-9]\d*)$/.exec(c)).find(Boolean);
      if(!name || !visible(tile))continue;
      let hidden=false;
      for(let e=tile;e;e=e.parentElement)if(Number(getComputedStyle(e).opacity)<=.02){hidden=true;break;}
      const r=tile.getBoundingClientRect(), x=(Math.max(0,r.left)+Math.min(innerWidth,r.right))/2, y=(Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2;
      if(hidden || !tile.contains(document.elementFromPoint(x,y)))continue;
      panel.atlasRequired=true;
      const style=getComputedStyle(tile), url=/^url\("?(https?:\/\/[^"\s)]+)"?\)$/.exec(style.backgroundImage);
      const size=/^(\d+)px (\d+)px$/.exec(style.backgroundSize), pos=/^(-?\d+)px (-?\d+)px$/.exec(style.backgroundPosition);
      if(!url||!size||!pos)return;
      const rect=[+name[1],-Number(pos[1]),-Number(pos[2]),parseFloat(style.width),parseFloat(style.height)];
      if(!atlas)atlas={url:url[1],size:[+size[1],+size[2]],tiles:[]};
      if(atlas.url!==url[1] || atlas.size[0]!==+size[1] || atlas.size[1]!==+size[2])return;
      if(!atlas.tiles.some(old=>old[0]===rect[0]))atlas.tiles.push(rect);
      if(atlas.tiles.length===8)break;
    }
    if(atlas && (atlas.tiles.length>=2||panel.evidenceText))panel.evidenceAtlas=atlas;
  }
  // PG 钱包主页的叉号是由两个子元素绘制的独立按钮；底部 Quit 会离开游戏。
  const profileHome=document.querySelector('#user-profile #user-profile-content-container');
  const compactHome=profileHome && profileHome.querySelector('.c1egbkgl') &&
    ['rules','paytable'].every(k=>profileHome.querySelector('#user-profile-'+k+'-button')) ? profileHome : null;
  const wallet=document.querySelector('#user-profile-content-container #wallet-list-view') || compactHome;
  if(wallet&&layerVisible(wallet)){
    const candidates=wallet.closest('#user-profile-content-container').querySelectorAll('.c1egbkgl');
    if(candidates.length===1){
      const x=candidates[0], b=x.getBoundingClientRect();
      if(visible(x)&&x.children.length===2&&!x.textContent.trim()&&x.contains(document.elementFromPoint(b.left+b.width/2,b.top+b.height/2)))
        register('close',{element:x,enabled:true,state:null},145);
    }
  }
  for(const k of ['paytable','rules','history','sound']) {
    // PG 旧版从 Cocos 菜单独立挂载覆盖层，游戏名称作为页头，正文并不在钱包内页。
    const shell=['paytable','rules'].includes(k) && document.querySelector('#game-shell #game-overlay .'+k+' > #'+k+'-container');
    if(shell && layerVisible(shell) && !shell.closest('#user-profile')){
      const dismiss=out.close;
      const content=shell.querySelector(k==='rules'?'.rulesContent .rules-segment, [id^="rules-segment_game_"]':
        '#symbol_payout #symbol_payout_table, #payout_symbol table.column_table[id^="payout_table_"]');
      const resourceError=/(?:\bC1009\b|loading resources failed|资源加载失败|資源載入失敗)/i.test(shell.innerText || '');
      panels[k]={ready:!!content && visible(content) && !loading(shell) && !resourceError,nativeShell:true};
      if(includePanelElement)panels[k].element=shell;
      observedContent(k,shell,panels[k]);
      if(dismiss && !dismiss.point && !dismiss.ambiguous && dismiss.enabled && shell.contains(dismiss.element) &&
         dismiss.element.matches('.paytable-rules-dismiss-button') )
        register('closePanel',dismiss,155);
      continue;
    }
    const internalPage=document.getElementById('user-profile-'+k+'-internal-page');
    if(internalPage&&layerVisible(internalPage)){
      const content=internalPage.querySelector('#'+k+'-container, #game-list-container, .game-list-item-container');
      const pictures=content?Array.from(content.querySelectorAll('img')).filter(visible):[];
      const total=/(?:total\s*(?:de\s*)?[:：]?\s*[\d.,]+\s*(?:record|registro)|(?:共|合计|總計|共计)\s*\d+\s*(?:筆|笔|条|條)|(?:총|tổng(?: cộng)?)\s*\d+|ทั้งหมด\s*\d+)/i;
      const profile=internalPage.closest('#user-profile');
      const header=profile?.querySelector('#user-profile-header');
      // 内页 ID 标明实际打开的面板。PG 的汇总条可能挂在同一钱包的独立容器，
      // 多语言共用汇总元素，页头和按钮的翻译则可能不同。
      const totalRow=k==='history'&&profile&&Array.from(profile.querySelectorAll('.t1ox31fe')).some(e=>visible(e)&&/\d/.test(e.innerText));
      const historyLoaded=k==='history' && profile && (totalRow||total.test(profile.innerText)||!!internalPage.querySelector('.game-list-item-container'));
      panels[k]={walletPage:!!profile,ready:!loading(internalPage)&&(historyLoaded||!!content&&visible(content)&&
        (content.innerText||'').trim().length>=8&&pictures.every(e=>e.complete&&e.naturalWidth))};
      if(includePanelElement)panels[k].element=internalPage;
      observedContent(k, content, panels[k]);
      const back=header?.firstElementChild;
      if(back&&visible(back)&&!back.innerText.trim()&&header.innerText.trim()) {
        const box=back.getBoundingClientRect();
        if(back.contains(document.elementFromPoint(box.left+box.width/2,box.top+box.height/2)))
          register('closePanel',{element:back,enabled:true,state:null},150);
      }
      continue;
    }
    const headings=visually(headingSelector).filter(e=>exactText(e).some(s=>matches(k,s))&&!e.closest(clickableSelector)&&layerVisible(e));
    let containers=modals.filter(m=>headings.some(h=>m.contains(h))||matches(k,m.getAttribute('aria-label')));
    // 部分原版将面板放在独立文档，或以自身标题和返回按钮组成覆盖层。
    for (const h of headings) {
      let parent=h.parentElement;
      while(parent && !containers.some(m=>m.contains(h))){
        if(domCandidates.some(([action,e])=>action==='close'&&parent.contains(e))) {
          if(!domCandidates.some(([action,e])=>action==='spin'&&parent.contains(e)))containers.push(parent);
          break;
        }
        parent=parent.parentElement;
      }
    }
    if(!containers.length)continue;
    const region=containers.sort((a,b)=>a.contains(b)?1:b.contains(a)?-1:0)[0];
    const lines=(region.innerText||'').trim().split(/[\n\r]+/).map(v=>v.trim()).filter(Boolean);
    const rest=lines.filter(s=>!domKeys.some(key=>matches(key,s))&&!/^(?:loading|加载中|載入中)[\s.…]*$/i.test(s));
    const pictures=Array.from(region.querySelectorAll('img')).filter(visible);
    const unresolved=pictures.some(e=>!e.complete || !e.naturalWidth);
    const content=rest.some(s=>s.length>=3)||pictures.some(e=>e.complete&&e.naturalWidth>20);
    panels[k]={ready:content&&!unresolved&&!loading(region)};
    if(includePanelElement)panels[k].element=region;
    observedContent(k, region, panels[k]);
    const closer=domCandidates.filter(([key,e])=>key==='close'&&region.contains(e)).map(([,e])=>e);
    if(new Set(closer).size===1)register('closePanel',{element:closer[0],enabled:true,state:null},150);
  }
  const busy=body?loading(body):true;
  const text=visibleText;
  // 通告可能只是无 id/class 的浮层文字。先检查可见正文，再定位确切原文，
  // 排除帮助正文、未打开钱包面板和透明祖先中的预加载消息。
  const pageText = messageKey(text);
  if([...noticeKeys].some(key=>pageText.includes(key))) {
    const candidates=document.querySelectorAll('body,body *');
    const helpText='article,[role=document],[id$="-internal-page"],#paytable-container,#rules-container';
    for(const element of candidates) {
      if(element.closest(helpText))continue;
      const value=element.textContent;
      if(!value || value.length>230)continue;
      const key=messageKey(element.innerText);
      if(!noticeKeys.has(key)||!visible(element)||element.querySelector(helpText))continue;
      // 不从祖先重复收集同一条消息；若原文字段的祖先透明，不能借外壳误报。
      if(Array.from(element.children).some(child=>messageKey(child.innerText)===key))continue;
      let parent=element.parentElement;
      while(parent&&Number(getComputedStyle(parent).opacity)>.02)parent=parent.parentElement;
      if(!parent)noticesShown.add(key);
    }
  }
  let interruption=null;
  for(const key of noticesShown){
    const kind=notices[key];
    if(kind && (!interruption || interruption==='network_busy'))interruption=kind;
  }
  if(!interruption && networkTitles.some(key=>noticesShown.has(key)) && networkDetails.some(key=>noticesShown.has(key)))interruption='disconnected';
  const demoStatus=/^(?:demo mode|demo balance|play money|fun mode|试玩模式|試玩模式|演示模式|体验余额|虛擬餘額|虚拟余额)(?:\s*[:：]\s*[$€£¥]?[\d., ]+)?$/i;
  const demo=all.some(e=>e.children.length===0&&demoStatus.test((e.textContent||'').trim())&&visible(e)&&
    !e.closest('button,a,[role=button],[role=dialog],dialog,article')) || canvasLabels.some(s=>demoStatus.test(s.trim()));
  let autoPanel=null;
  if(labels.autoCount.some(s=>pageWords.includes(compact(s)))){
    const elements=Array.from(document.querySelectorAll('body *')).filter(visible);
    const leaves=elements.filter(e=>!e.children.length);
    const directText=e=>Array.from(e.childNodes).filter(n=>n.nodeType===Node.TEXT_NODE).map(n=>n.textContent).join(' ');
    const caption=(e,key)=>labels[key].some(s=>compact(s)===compact(directText(e)||e.value||''));
    const titles=elements.filter(e=>caption(e,'autoTitle'));
    const counts=elements.filter(e=>caption(e,'autoCount'));
    const starts=elements.filter(e=>caption(e,'autoStart'));
    const ready=e=>{
      const b=e.getBoundingClientRect(), hit=document.elementFromPoint(b.left+b.width/2,b.top+b.height/2);
      return visible(e)&&!e.closest(':disabled,[aria-disabled=true],[inert],.disabled,.is-disabled')&&
        getComputedStyle(e).pointerEvents!=='none'&&e.contains(hit);
    };
    const action=e=>e.closest('button,[role=button],[role=radio],[role=option],label,.spin-amount-button')||e;
    if(counts.length===1){
      let box=counts[0];
      while(box&&box!==body&&!(titles.some(e=>box.contains(e))&&starts.some(e=>box.contains(e))))box=box.parentElement;
      if(box && titles.filter(e=>box.contains(e)).length===1 && starts.filter(e=>box.contains(e)).length===1){
        autoPanel={maximum:null,selected:null,visualSelected:false};
        // 只在“自动旋转次数”栏目取值，避免取到更多选项内的金额。
        let row=counts[0], options=[];
        while(row && box.contains(row)){
          options=leaves.filter(e=>row.contains(e)&&/^\d{1,9}$/.test(e.innerText.trim())&&ready(action(e)));
          if(options.length||row===box)break;
          row=row.parentElement;
        }
        // 部分 PG 游戏需先选次数，Start Auto Spin 才启用。
        const localStarts=starts.filter(e=>box.contains(e));
        if(options.length && localStarts.length===1){
          const values=options.map(e=>Number(e.innerText.trim()));
          const optionControls=options.map(action);
          // 多组数字在同一区域而不能唯一归到次数栏目时，保留面板供手动核查。
          let group=options[0].closest('[role=radiogroup],[role=listbox]')||optionControls[0].parentElement;
          while(group && row.contains(group) && !options.every(e=>group.contains(e)))group=group.parentElement;
          if(group && row.contains(group) && options.every(e=>group.contains(e)) &&
             !counts.some(e=>group.contains(e)) && !localStarts.some(e=>group.contains(e)) &&
             values.every(v=>v>0) && new Set(values).size===values.length){
            const highest=Math.max(...values);
            const wrappers=optionControls.map(el=>{
              while(el.parentElement && el.parentElement!==group)el=el.parentElement;
              return el;
            });
            const selected='[aria-checked=true],[aria-selected=true],.selected,.active,.is-selected,.checked,input:checked';
            const marked=wrappers.map(el=>el.matches(selected)||!!el.querySelector(selected));
            const chosen=marked.map((yes,i)=>yes?i:-1).filter(i=>i>=0);
            if(chosen.length===1)autoPanel.selected=values[chosen[0]];
            else if(!chosen.length && values.length>=3){
              // PG 的自绘 HTML 面板可能仅改变文字和背景色。要求一个选项与其余所有项的样式不同。
              const signatures=optionControls.map((el,i)=>{
                const css=getComputedStyle(el), text=getComputedStyle(options[i]);
                return [css.backgroundColor,css.backgroundImage,text.color,text.backgroundColor,
                  getComputedStyle(wrappers[i]).backgroundColor].join('|');
              });
              if(new Set(signatures).size===2){
                const i=signatures.findIndex(v=>signatures.filter(s=>s===v).length===1);
                if(i>=0){autoPanel.selected=values[i];autoPanel.visualSelected=true;}
              }
            }
            autoPanel.maximum=highest;
            register('autoMax',{element:optionControls[values.indexOf(highest)],enabled:true,label:String(highest)},150);
            if(autoPanel.selected===highest&&ready(action(localStarts[0])))register('autoStart',{element:action(localStarts[0]),enabled:true,label:String(highest)},150);
          }
        }
      }
    }
  }
  let classic=null;
  const ppMobile=window.UHT_DEVICE_TYPE?.MOBILE && /\/gs2c\/html5Game\.do$/i.test(location.pathname);
  if(classicProbe && (ppMobile || classicMenu || ['panelGesture','panelContent','classicOpen','classicNext'].includes(want)) &&
      !busy && !interruption && !pgNotice && !modals.some(el=>el.matches('dialog,[role=dialog],[aria-modal=true]'))){
    // 有些版本只初始化了同名全局对象；布局尚不能核验时沿用已识别的通用控件。
    try{classic=classicProbe({want,gesture,visible});}catch(_){}
  }
  if(classic?.welcome)register('welcome',{...classic.welcome,enabled:true,label:'PlayButtonIntro'},5);
  if(classic?.spin)register('spin',{...classic.spin,enabled:true,label:'StartSpin_Button'},5);
  if(classic?.element && want){
    if(want==='classicOpen')return classic.open || null;
    if(want==='classicNext')return classic.next || null;
    if(want==='panelGesture')return classic.gestureHit ? {classicFrom:classic.page} : null;
    if(want==='panelContent')return {classic:{kind:classic.kind,page:classic.page,element:classic.element,evidenceText:classic.text}};
  }
  if(want) {
    if(want==='visibleWallet'){
      const profile=wallet?.closest('#user-profile'), cross=out.close;
      if(!profile || document.querySelectorAll('#user-profile').length!==1 || !layerVisible(wallet) ||
         busy || interruption || pgNotice || autoRunning || autoPanel || Object.keys(panels).length ||
         !cross?.enabled || cross.ambiguous || !profileHome?.contains(cross.element) || !cross.element.matches('.c1egbkgl') ||
         !['rules','paytable'].every(k=>profileHome.querySelector('#user-profile-'+k+'-button')) ||
         modals.some(e=>e.matches('dialog,[role=dialog],[aria-modal=true]') && e!==profile && !e.contains(profile)))return null;
      return {pg:true,layer:profile,profile,exit:cross.element};
    }
    if(want==='ownedVisible' && ownedPlan.pgTab){
      const panel=panels[ownedKind];
      if(!panel?.walletPage || !panel.element || panel.element.closest('#user-profile')!==ownedPlan.profile ||
         (ownedPlan.panelNode && ownedPlan.panelNode!==panel.element))return false;
      ownedPlan.panelNode=panel.element;
      return true;
    }
    if(want==='ownedVisible' && ownedKind==='menu' && (ownedPlan.pgMount || ownedPlan.pg)){
      const profile=wallet?.closest('#user-profile'), previous=ownedPlan.profile || (ownedPlan.pg && ownedPlan.layer);
      if(!profile || !layerVisible(wallet) || (previous?.isConnected && profile!==previous) ||
         document.querySelectorAll('#user-profile').length!==1 ||
         !profile.querySelector('#user-profile-rules-button,#user-profile-paytable-button'))return false;
      ownedPlan.profile=profile;
      return true;
    }
    if(want==='ownedVisible' && ownedPlan.cocos){
      if(ownedKind==='menu')return out.close?.menuRoot===ownedPlan.menuRoot &&
        (out.rules?.menuRoot===ownedPlan.menuRoot || out.paytable?.menuRoot===ownedPlan.menuRoot);
      const p=panels[ownedKind];
      if(!p?.nativeShell || !p.element || (ownedPlan.panelNode && ownedPlan.panelNode!==p.element))return false;
      ownedPlan.panelNode=p.element;
      return true;
    }
    if(want==='ownedExit'){
      const kind=ownedKind, layer=kind==='menu' && ownedPlan.profile ? ownedPlan.profile : ownedPlan.layer;
      if(!layer)return null;
      if(busy || pgNotice || interruption || !layer.isConnected || (!ownedPlan.cocos && !visible(layer)) ||
         modals.some(e=>e.matches('dialog,[role=dialog],[aria-modal=true]') && e!==layer && !e.contains(layer)))return null;
      if(ownedPlan.pgTab){
        const back=out.closePanel,header=layer.querySelector('#user-profile-header');
        return panels[kind]?.element===ownedPlan.panelNode && back?.enabled && !back.ambiguous &&
          header?.firstElementChild===back.element ? {element:back.element,point:null} : null;
      }
      if(ownedPlan.cocos){
        const c=out[kind==='menu'?'close':'closePanel'];
        if(!c?.enabled || c.ambiguous)return null;
        if(kind==='menu')return !Object.keys(panels).length && c.menuRoot===ownedPlan.menuRoot && c.node?.name==='CloseMoreMenuButton' ?
          {element:c.element,point:c.point} : null;
        const sheet=ownedPlan.panelNode;
        if(!sheet || panels[kind]?.element!==sheet || !sheet.contains(c.element))return null;
        // 原版滑层移入途中叉号已可见。等内页对齐自己的容器，再按返回，避免按下和松开落在不同位置。
        if(/^translateY\(/.test(sheet.style.transform) &&
           Math.abs(sheet.getBoundingClientRect().top-sheet.parentElement.getBoundingClientRect().top)>1)return null;
        return {element:c.element,point:null};
      }
      if(kind==='menu'){
        if(!wallet || !layerVisible(wallet) || !layer.contains(wallet) || Object.keys(panels).length)return null;
        if(ownedPlan.pg || ownedPlan.pgMount){
          const cross=out.close;
          return cross?.enabled && !cross.ambiguous && !cross.point && cross.element.matches('.c1egbkgl') &&
            profileHome?.contains(cross.element) && layer.contains(profileHome) ? {element:cross.element} : null;
        }
      }else if(panels[kind]?.element!==layer)return null;
      const exit=out[kind==='menu'?'close':'closePanel'];
      if(!exit?.enabled || exit.ambiguous || exit.point)return null;
      if(exit.element===ownedPlan.exit)return {element:exit.element};
      if(ownedPlan.exit?.isConnected || kind==='menu' || exit.element.closest('form,a[href]'))return null;
      // 只重新定位该内页唯一的原生返回键，或该对话框内语义明确的关闭按钮。
      if(ownedPlan.pg && layer.closest('#user-profile')?.querySelector('#user-profile-header')?.firstElementChild===exit.element ||
         layer.contains(exit.element) && exactText(exit.element).some(s=>matches('close',s)))return {element:exit.element};
      return null;
    }
    if(want.startsWith('early:')){
      const kind=want.slice(6), c=out[kind];
      if(!c || c.ambiguous || !c.enabled || busy || pgNotice || interruption || autoRunning || autoPanel || out.autoStop)return null;
      const profile=document.getElementById('user-profile'), header=profile?.querySelector('#user-profile-header');
      const cross=wallet?.closest('#user-profile-content-container')?.querySelectorAll('.c1egbkgl');
      const dialog='dialog,[role=dialog],[aria-modal=true]';
      const otherDialog=modals.some(e=>e.matches(dialog) && !profile?.contains(e));
      if(otherDialog || Object.keys(panels).length)return null;
      if(c.menuRoot && c.point && (kind==='menu' && c.node.name==='MoreMenuButton' ||
          ['rules','paytable'].includes(kind) && out.close?.menuRoot===c.menuRoot)){
        return {element:c.element,point:c.point,layer:canvas,exit:canvas,menuRoot:c.menuRoot,cocos:true};
      }
      // 已挂载的 PG 钱包具有已知的独立叉号。首次进入前即可核对返回路径。
      if(kind==='menu'){
        // 新版 PG 在首次点击原生钱包按钮时才挂载个人菜单。挂载后核对本页独立关闭键和帮助入口。
        if(!wallet && c.walletAction && c.point && c.element===canvas && c.node?.name==='wallet_button' &&
           (!profile || !layerVisible(profile)))return {element:canvas,point:c.point,layer:canvas,exit:null,pgMount:true};
        if(!profile || layerVisible(profile) || !wallet || cross?.length!==1 || cross[0].children.length!==2 ||
           cross[0].textContent.trim() || !(c.walletAction || c.element.id==='user-profile-button' ||
           c.element.getAttribute('aria-controls')==='user-profile') ||
           !profile.querySelector('#user-profile-rules-button,#user-profile-paytable-button'))return null;
        return {element:c.element,point:c.point||null,layer:profile,exit:cross[0],pg:true};
      }
      if(!['paytable','rules'].includes(kind) || c.point || c.element.closest('form,a[href]'))return null;
      const pgPage=document.getElementById('user-profile-'+kind+'-internal-page');
      if(compactHome && layerVisible(compactHome) && profile?.contains(c.element) && c.element.id==='user-profile-'+kind+'-button' &&
         (!pgPage || !layerVisible(pgPage)) && !header && out.close?.element===cross?.[0]){
        // 紧凑版在进入内页才创建标题栏、返回键和正文。实际出现的内页始终归属同一个个人菜单。
        return {element:c.element,point:null,layer:profile,exit:null,profile,pg:true,pgTab:true};
      }
      if(wallet && layerVisible(wallet) && profile?.contains(c.element) && c.element.id==='user-profile-'+kind+'-button' &&
         pgPage && profile.contains(pgPage) && !layerVisible(pgPage) && header?.firstElementChild &&
         !header.firstElementChild.textContent.trim()){
        return {element:c.element,point:null,layer:pgPage,exit:header.firstElementChild,pg:true};
      }
      // 通用 DOM 只接受控件明确指向的隐藏面板，且其标题与唯一退出按钮都已存在。
      const id=c.element.getAttribute('aria-controls');
      if(!id || /\s/.test(id))return null;
      const layer=document.getElementById(id);
      if(!layer || !layer.matches(dialog) || visible(layer) ||
         !Array.from(layer.querySelectorAll(headingSelector)).some(h=>exactText(h).some(s=>matches(kind,s))) &&
         !matches(kind,layer.getAttribute('aria-label')))return null;
      const exits=Array.from(layer.querySelectorAll('button,[role=button],input[type=button]')).filter(e=>
        !e.closest('form,a[href]') && !e.disabled && exactText(e).some(s=>matches('close',s)));
      return exits.length===1 ? {element:c.element,point:null,layer,exit:exits[0]} : null;
    }
    if(want==='panelContent'){
      if(!busy && !interruption && !pgNotice && loadProgress===null)return panels;
      return includePanelElement ? Object.fromEntries(Object.entries(panels).map(([k,p])=>[k,{element:p.element,ready:false}])) : {};
    }
    if(want==='panelGesture'){
      if(busy || interruption || pgNotice)return null;
      const hits=['rules','paytable'].filter(k=>{
        const c=out[k];
        if(!c || !c.enabled || c.ambiguous || panels[k]?.evidenceText || panels[k]?.evidenceAtlas || !c.element.contains(gesture.target))return false;
        if(!c.point || c.hitCircle)return true;
        const r=c.element.getBoundingClientRect();
        return Math.hypot(gesture.x-r.left-c.point.x,gesture.y-r.top-c.point.y)<=12;
      });
      return hits.length===1 ? hits[0] : null;
    }
    if(want==='pgIgnore')return !interruption&&pgIgnore?{element:pgIgnore,box:pgNotice}:null;
    const c=out[want];
    if(requirePlayable && (busy || autoPanel || autoRunning || out.autoStop || (wallet && layerVisible(wallet)) || Object.keys(panels).length ||
       modals.some(e=>e.matches('dialog,[role=dialog],[aria-modal=true]'))))return null;
    if(expectedAutoMax!==undefined && autoPanel?.maximum!==expectedAutoMax)return null;
    if(pgNotice||interruption||!c||c.ambiguous||!c.enabled)return null;
    return {element:c.element,point:c.point||null};
  }
  const controls={};
  for(const [k,c] of Object.entries(out))if(!c.ambiguous) {
    controls[k]={enabled:c.enabled,state:c.state,label:c.label};
    if(k==='menu'&&c.walletAction) controls[k].walletAction=true;
  }
  const dialogs=modals.filter(e=>e.matches('dialog,[role=dialog],[aria-modal=true]'));
  const menuBlocked=dialogs.some(e=>!['paytable','rules'].every(k=>out[k]&&e.contains(out[k].element)));
  if(controls.autoStop){
    autoRunning=true;
    const counters=Array.from(document.querySelectorAll('[data-auto-spins-remaining],[aria-label]')).filter(e=>visible(e));
    for(const e of counters){
      const declared=e.getAttribute('data-auto-spins-remaining');
      const text=(e.innerText||'').trim();
      const match=/^(?:auto spins remaining|remaining auto spins|剩余自动旋转次数|剩餘自動旋轉次數)\s*[:：]?\s*(\d{1,9})?$/i.exec(e.getAttribute('aria-label')||'');
      const value=declared!==null?(declared||text):match&&(match[1]||text);
      if(value && /^\d{1,9}$/.test(value))remaining.push(Number(value));
    }
  }
  const autoRemaining=remaining.length && new Set(remaining).size===1?remaining[0]:null;
  const renderedScene = document.readyState === 'complete' && !!scene && !!canvas && visible(canvas);
  // 澳门壕梦等老版主盘的单转按钮没有统一名字；可操作的原版设置入口与转动选项可独立证实已到主盘。
  const menuControl=out.menu;
  const nativeGameMenu=!!(renderedScene && menuControl?.enabled && !menuControl.ambiguous && menuControl.point &&
    (menuControl.walletAction || menuControl.menuRoot && menuControl.node?.name==='MoreMenuButton') &&
    (reelsVisible || controls.autoOpen?.enabled));
  let gameAspect = null;
  const gameCanvas = canvas || (document.querySelectorAll('canvas').length===1 && document.querySelector('canvas'));
  if (gameCanvas && visible(gameCanvas) && document.readyState==='complete') {
    const rect=gameCanvas.getBoundingClientRect(), design=cc?.view?.getDesignResolutionSize?.();
    // 有留边时画布的实际显示范围优先。铺满 iframe 时读取引擎设计尺寸或画布内部分辨率。
    if (rect.width>=96 && rect.height>=96 && (rect.width<innerWidth-2 || rect.height<innerHeight-2))
      gameAspect=rect.width/rect.height;
    else if (design?.width>0 && design?.height>0) gameAspect=design.width/design.height;
    else if (gameCanvas.width>=96 && gameCanvas.height>=96) gameAspect=gameCanvas.width/gameCanvas.height;
  }
  return {controls,panels,classic:classic ? {page:classic.page,kind:classic.kind,opened:classic.opened,
    canOpen:!!classic.open,canTurn:!!classic.next} : null,autoPanel,autoRunning,autoRemaining,busy,interruption,renderedScene,reelsVisible,nativeGameMenu,gameAspect,pgNotice:!!pgNotice,documentTime:performance.timeOrigin,
    visibility:document.visibilityState,focused:document.hasFocus(),wallet:!!wallet&&layerVisible(wallet),
    blocking:dialogs.length>0,menuBlocked,demo,
    turboOn:/(?:turbo spin enabled|极速模式已开启|加速模式已开启|turbo ativado)/i.test(text+' '+canvasLabels.join(' ')),
    turboOff:/(?:turbo spin disabled|极速模式已关闭|加速模式已关闭|turbo desativado)/i.test(text+' '+canvasLabels.join(' '))};
}
