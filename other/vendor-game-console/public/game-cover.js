(function () {
  'use strict';
  var popup, label, enlarged, enlargedMark, current, keyboardMode = false, mouseX, mouseY;
  function isFp(game) {
    return game.sourceSite === 'fp' || (game.mode === 'vendor' && /^tes-[0-9]+$/.test(game.id) &&
      !!game.brand && game.provider === 'FP / ' + game.brand);
  }
  function platformMark(game) { return !game.logoUrl && !game.brandLogoUrl && isFp(game); }
  function leave(anchor) { if (current === anchor) hide(); }
  function hide() {
    current = null;
    if (popup) popup.hidden = true;
  }
  function position(anchor) {
    var rect = anchor.getBoundingClientRect(), width = popup.offsetWidth, height = popup.offsetHeight;
    var right = document.documentElement.clientWidth - width - 5;
    var bottom = document.documentElement.clientHeight - height - 5;
    var left = rect.right + 8 <= right ? rect.right + 8 : rect.left - width - 8;
    popup.style.left = Math.max(5, Math.min(right, left)) + 'px';
    popup.style.top = Math.max(5, Math.min(bottom, rect.top)) + 'px';
  }
  function show(anchor, source, name) {
    if (!document.body.contains(anchor)) return;
    if (!popup) {
      popup = document.createElement('div');
      popup.className = 'game-cover-preview';
      popup.setAttribute('aria-hidden', 'true');
      enlarged = document.createElement('img');
      enlarged.alt = '';
      enlargedMark = document.createElement('strong');
      enlargedMark.className = 'game-cover-wordmark-large';
      enlargedMark.textContent = 'TES Admin';
      label = document.createElement('span');
      popup.appendChild(enlarged);
      popup.appendChild(enlargedMark);
      popup.appendChild(label);
    }
    var layer = anchor.closest('dialog[open], [popover]') || document.body;
    if (popup.parentNode !== layer) layer.appendChild(popup);
    current = anchor;
    enlarged.hidden = !source;
    enlargedMark.hidden = !!source;
    if (source) enlarged.src = source;
    label.textContent = name;
    popup.hidden = false;
    position(anchor);
  }
  function create(game, choice) {
    var name = game.name || game.nameEn || game.brand || '游戏';
    var source = game.logoUrl || game.brandLogoUrl;
    var platform = platformMark(game);
    var caption = platform ? '来源平台 TES Admin · ' + name + '暂无专属封面'
      : !game.logoUrl && source ? game.brand + ' · 厂牌标识（' + name + '暂无专属封面）' : name;
    var box = document.createElement(!choice && (source || platform) ? 'button' : 'span');
    box.className = 'game-cover';
    box.textContent = platform ? '' : game.brand || String(name).slice(0, 2);
    if (!source && !platform) {
      box.title = name + ' · 暂无封面';
      box.setAttribute('aria-label', box.title);
      return box;
    }
    if (!choice) box.type = 'button';
    box.setAttribute('aria-label', game.logoUrl ? '放大' + name + '的封面' : '放大' + caption);
    if (platform) {
      box.classList.add('game-cover-platform');
      var mark = document.createElement('strong');
      mark.textContent = 'TES Admin';
      box.appendChild(mark);
    } else {
      var image = document.createElement('img');
      image.alt = '';
      if (choice && 'loading' in image) image.loading = 'lazy';
      image.addEventListener('error', function () {
        if (current === box) hide();
        image.hidden = true;
        box.disabled = true;
        box.title = name + ' · 封面无法加载';
        box.setAttribute('aria-label', box.title);
      });
      image.src = source;
      box.appendChild(image);
    }
    if (!game.logoUrl) {
      var marker = document.createElement('small');
      marker.className = 'game-cover-brand';
      marker.textContent = platform ? '平台' : '厂牌';
      box.appendChild(marker);
    }
    var anchor = choice || box;
    box.previewCover=open;
    function open() { if (!box.disabled) show(anchor, source, caption); }
    function hover() { if (!keyboardMode && current !== anchor) open(); }
    anchor.addEventListener('mouseenter', hover);
    anchor.addEventListener('mousemove', hover);
    anchor.addEventListener('focus', open);
    box.addEventListener('click', function (event) { if (choice) event.stopPropagation(); open(); });
    anchor.addEventListener('mouseleave', function () {
      if (!keyboardMode || document.activeElement !== anchor) leave(anchor);
    });
    anchor.addEventListener('blur', function () { leave(anchor); });
    return box;
  }
  document.addEventListener('keydown', function (event) { keyboardMode = true; if (event.key === 'Escape') hide(); }, true);
  document.addEventListener('mousemove', function (event) {
    if (event.clientX !== mouseX || event.clientY !== mouseY) keyboardMode = false;
    mouseX = event.clientX; mouseY = event.clientY;
  }, true);
  document.addEventListener('mousedown', function () { keyboardMode = false; }, true);
  document.addEventListener('click', function (event) { if (current && !current.contains(event.target)) hide(); });
  document.addEventListener('scroll', function () {
    if (!current) return;
    if (document.activeElement === current) {
      var r = current.getBoundingClientRect();
      var hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      if (hit && current.contains(hit)) { position(current); return; }
    }
    hide();
  }, true);
  window.addEventListener('resize', hide);
  if (window.MutationObserver) new MutationObserver(function () {
    if (current && !document.body.contains(current)) hide();
  }).observe(document.body, {childList: true, subtree: true});
  window.gameCover = {hide:hide,preview:function(box){if(box.previewCover) box.previewCover();},create: create, isFp:isFp, platformMark:platformMark};
}());
