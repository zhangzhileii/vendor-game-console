// 只在同一个可见弹窗中识别正文和一对按钮。不能用固定屏幕坐标猜测。
() => {
  const norm = s => String(s || '').toLowerCase().replace(/[\s.,!?，。！？:：]/g, '');
  const rules = [
    ['yourinternetseemsabitslowwouldyouliketorefreshorcontinuewaiting','refresh','wait'],
    ['您的网络有点慢点击刷新可能更快或继续等待','刷新','等待'],
    ['transactionfailed','reload','quit'],
    ['交易失败','重新加载','退出'],
    ['交易失败','刷新','退出']
  ];
  const valid = (text, rule) => text.includes(rule[0]) &&
    !/insufficientbalance|depositnow|余额不足|充值|retrying|正在重试/.test(text);
  const visible = el => {
    const r=el.getBoundingClientRect();
    if (r.width<=1 || r.height<=1 || r.bottom<=0 || r.right<=0 || r.top>=innerHeight || r.left>=innerWidth) return false;
    for (let p=el;p;p=p.parentElement) {
      const s=getComputedStyle(p);
      if (p.hidden || p.inert || p.getAttribute('aria-hidden')==='true' ||
          s.display==='none' || s.visibility!=='visible' || Number(s.opacity)<.02) return false;
    }
    return true;
  };
  const results=[];
  const body=document.body;
  if (!body) return null;
  const text=norm(body.innerText);
  for (const rule of rules.filter(r=>text.includes(r[0]))) {
    const controls=new Map();
    for (const e of body.querySelectorAll('button,[role=button],input[type=button],a,div,span,label,p,strong,b')) {
      if (e.children.length && !e.matches('button,[role=button],a')) continue;
      const label=norm(e.value || e.innerText);
      if (![rule[1],rule[2]].includes(label) || !visible(e)) continue;
      const button=e.closest('button,[role=button],input[type=button],a') || e;
      if (norm(button.value || button.innerText)===label) controls.set(button,label);
    }
    for (const [el,label] of controls) {
      if (label!==rule[1] || el.closest('form,[inert],:disabled,[aria-disabled=true]')) continue;
      for (let box=el.parentElement;box;box=box.parentElement) {
        if (box.matches('body,html,form')) break;
        const message=norm(box.innerText);
        if (message.length>400) break;
        if (!valid(message,rule)) {
          if (box.matches('dialog,[role=dialog],[role=alertdialog],[aria-modal=true]')) break;
          continue;
        }
        const walker=document.createTreeWalker(box,NodeFilter.SHOW_TEXT);
        let shown='',t;
        while ((t=walker.nextNode())) if (t.data.trim() && visible(t.parentElement)) shown+=t.data;
        if (!valid(norm(shown),rule)) continue;
        const local=[...controls].filter(([node])=>box.contains(node));
        if (local.length!==2 || !local.some(([,v])=>v===rule[2])) continue;
        if (local.some(([node])=>node.closest('dialog,[role=dialog],[role=alertdialog],[aria-modal=true]')!==
            el.closest('dialog,[role=dialog],[role=alertdialog],[aria-modal=true]'))) continue;
        const r=el.getBoundingClientRect();
        if (el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)))
          results.push({element:el,point:null,kind:rule[1],box});
        break;
      }
    }
  }
  if (results.length) return results.length===1 ? results[0] : null;
  // 部分 PG 版本在 Cocos 画布中显示错误。只投影实际启用的按钮中心。
  const cc=window.cc, scene=cc?.director?.getScene?.(), canvas=cc?.game?.canvas;
  if (!scene || !canvas || !visible(canvas)) return null;
  const labels=[], stack=[scene];
  while (stack.length) {
    const n=stack.pop();
    if (!n || n.activeInHierarchy===false || n.opacity===0 || n.scaleX===0 || n.scaleY===0) continue;
    stack.push(...(n.children || []));
    for (const c of n._components || []) {
      if (c.enabled===false || c.enabledInHierarchy===false || typeof c.string!=='string') continue;
      const s=norm(c.string.replace(/<[^>]*>/g,''));
      if (s) labels.push([n,s]);
    }
  }
  const inside=(node,box)=>{for(let p=node;p;p=p.parent) if(p===box)return true;return false;};
  for (const rule of rules) for (const [node,label] of labels) {
    if (label!==rule[1]) continue;
    let button=node;
    while (button && !(button._components || []).some(c=>
      (c.__classname__==='cc.Button' || (cc.Button && c instanceof cc.Button)) &&
      c.enabled!==false && c.enabledInHierarchy!==false && c.interactable!==false)) button=button.parent;
    if (!button) continue;
    for (let box=button.parent;box && box!==scene;box=box.parent) {
      const local=labels.filter(([n])=>inside(n,box)).map(([,s])=>s);
      if (local.length>12 || !valid(local.join(''),rule) || local.filter(s=>s===rule[1]).length!==1 ||
          local.filter(s=>s===rule[2]).length!==1) continue;
      const view=cc.view, vp=view?.getViewportRect?.(), camera=cc.Camera?.findCamera?.(button);
      if (!vp || !camera || !button.convertToWorldSpaceAR || !button.width || !button.height) break;
      const offset=cc.v2((.5-button.anchorX)*button.width,(.5-button.anchorY)*button.height);
      const p=camera.getWorldToScreenPoint(button.convertToWorldSpaceAR(offset));
      const u=(vp.x+p.x*view.getScaleX())/canvas.width, v=(vp.y+p.y*view.getScaleY())/canvas.height;
      const r=canvas.getBoundingClientRect(), x=(view._isRotated?v:u)*r.width, y=(view._isRotated?u:1-v)*r.height;
      if (x>0 && y>0 && x<r.width && y<r.height && document.elementFromPoint(r.left+x,r.top+y)===canvas)
        results.push({element:canvas,point:{x,y},kind:rule[1],box,button});
      break;
    }
  }
  return results.length===1 ? results[0] : null;
}
