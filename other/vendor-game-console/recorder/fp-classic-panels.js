// 沿用 Response Capture 的 PP 经典布局路径、相机投影和原生碰撞体命中判定。
({want, gesture, visible}) => {
  const render=window.globalRenderer, input=window.globalColliderInputManager, runtime=window.globalRuntime;
  const renderer=render?.renderer, canvas=renderer?.view;
  if(!canvas || canvas.tagName!=='CANVAS' || !visible(canvas) || !Array.isArray(render.orderedCameras) ||
      !Array.isArray(input?.colliders) || typeof input.getHoveredCollider!=='function' || !Array.isArray(runtime?.sceneRoots))return null;
  const patterns={
    welcome:/\/IntroScreen\/content\/(?:ContentII\/IntroButtons|IntroButtonsNewer)\/PlayButtonIntro$/,
    mobileSpin:/\/GUI_mobile\/Interface_(?:Portrait|Landscape)\/ContentInterface\/DynamicContent\/ContentScale\/Normal\/SpinButtons\/StartSpin_Button$/,
    pay:/\/GUI\/Interface\/TopBar\/Paytable\/Paytable_Button_Open$/,
    spin:/\/GUI\/Interface\/TopBar\/RightGroup\/SpinButtons\/StartSpin_Button$/,
    settings:/\/LeftContent\/Settings\/ButtonOpen\/ButtonOpenExpanded$/,
    busy:/\/TopBar\/RightGroup\/SpinButtons\/StopSpin_Button$|\/AutoplayStop\/AutoplayStopButton$|\/(FS_confirmStart|FS_confirmExtra|WinContinueButton)$|\/Windows\/MenuWindow\/Content\/XButton\/CloseButton$/,
    next:/\/Root\/Paytable\/Buttons\/Next$/,close:/\/Root\/Paytable\/Buttons\/Close$/
  };
  const hits={};
  for(const collider of input.colliders){
    if(!collider?.enabled || !collider.gameObject?.activeInHierarchy)continue;
    const names=[];
    for(let t=collider.transform;t;t=t.parent)names.unshift(t.gameObject.name);
    const path=names.join('/');
    for(const key of Object.keys(patterns))if(patterns[key].test(path))(hits[key]||(hits[key]=[])).push(collider);
  }
  const unique=k=>hits[k]?.length===1 && hits[k][0];
  const opened=!!unique('close');
  const rect=canvas.getBoundingClientRect();
  const cameras=render.orderedCameras.filter(c=>c.enabled && c.gameObject.activeInHierarchy && c.cullingMask);
  function colliderAt(x,y){
    if(document.elementFromPoint(x,y)!==canvas)return null;
    const pixel={x:(x-rect.left)*renderer.width/rect.width,y:(y-rect.top)*renderer.height/rect.height,z:0};
    for(let i=cameras.length-1;i>=0;i--){
      const cam=cameras[i], hit=input.getHoveredCollider(cam.ScreenToWorldPoint(pixel),{mask:cam.cullingMask});
      if(hit)return hit;
    }
    return null;
  }
  function target(key){
    const c=unique(key);
    if(!c)return null;
    const own=cameras.filter(cam=>cam.cullingMask & (1<<c.gameObject.layer));
    if(own.length!==1 || typeof c.GetTransformedCenterAndSize!=='function')return null;
    const pos=own[0].WorldToScreenPoint(c.GetTransformedCenterAndSize().center);
    const point={x:pos.x*rect.width/renderer.width,y:pos.y*rect.height/renderer.height};
    return colliderAt(rect.left+point.x,rect.top+point.y)===c ? {element:canvas,point} : null;
  }
  if(window.UHT_DEVICE_TYPE?.MOBILE && /\/gs2c\/html5Game\.do$/i.test(location.pathname)){
    const welcome=target('welcome');
    if(welcome)return {welcome};
    const spin=!opened && !hits.busy && target('mobileSpin');
    if(spin)return {spin};
  }
  if(!opened && !(unique('pay') && unique('spin') && unique('settings')))return null;
  const open=!opened && !hits.busy && target('pay'), next=opened && !hits.busy && target('next');
  const pages=new Set(), amounts=[], rules=[], symbolIds=new Set(), ruleIds=new Set();
  let valuesPage=false, rulesPage=false;
  function walk(node,path){
    if(!node.activeInHierarchy)return;
    path+='/'+node.name;
    const page=path.match(/\/Root\/Paytable\/Pages\/(Page\d+)(?:\/|$)/);
    if(page){
      const lines=node.components.filter(c=>c.enabled!==false && typeof c._text==='string' && c._text.trim()).map(c=>c._text.trim());
      if(lines.length)pages.add(page[1]);
      for(const line of lines){
        if(/\/Symbols\/.*ValuesLabel$/i.test(path) && /\d/.test(line)){valuesPage=true;amounts.push(line);}
        const symbol=path.match(/\/Symbols\/(?:Top|Bottom)\/(Symbol\d+)\/PSPLabelHolder_MLA\/payoutValue$/);
        if(symbol && /[1-9]/.test(line) && line.split(/\r?\n/).filter(x=>/\d/.test(x)).length>=2){symbolIds.add(symbol[1]);amounts.push(line);}
        if(line.length>=12 && /[a-z\u3400-\u9fff]/i.test(line)){
          const tumble=path.match(/\/TumbleFeatureHolder\/Rule(\d+)\/TR\1Label$/);
          if(tumble){ruleIds.add(tumble[1]);rules.push(line);}
          if(/\/[^/]*Rules\//i.test(path)){rulesPage=true;rules.push(line);}
        }
      }
    }
    for(const child of node.transform.children)walk(child.gameObject,path);
  }
  if(opened && target('close'))for(const root of runtime.sceneRoots)if(root.name==='GameRoot')walk(root,'');
  const page=pages.size===1 ? Array.from(pages)[0] : '';
  const payout=valuesPage || symbolIds.size>=2, rule=rulesPage || ruleIds.size>=2;
  const kind=page && payout!==rule ? (payout?'paytable':'rules') : '';
  let gestureHit=false;
  if(want==='panelGesture' && gesture?.target===canvas && Number.isFinite(gesture.x) && Number.isFinite(gesture.y)){
    const c=opened ? unique('next') : unique('pay');
    gestureHit=!hits.busy && !!c && colliderAt(gesture.x,gesture.y)===c;
  }
  return {page,kind,opened,open,next,gestureHit,element:canvas,text:(kind==='rules'?rules:kind==='paytable'?amounts:[]).join('\n')};
}
