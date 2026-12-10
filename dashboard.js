// function(pluginId, shadowRoot, items) 본문으로 실행된다 (docs/guide_plugins.md §5-1).
// items[0] = {type:'meta', ...}, 나머지 = {type:'group', key, title, style, libraries, books}
// 카드 동작은 코어 홈 "신규 추가 도서"(ui.js createBookCard + hideTitle)와 같고,
// 그룹마다 스타일 8종(row/coverflow/hero/shelf/rank/book3d/timeline/bento), 배치 3종(rows/tabs/cards)을 그린다.
// 서버 값은 textContent / 속성으로만 넣는다 (innerHTML 금지 - XSS 방지).
var root = shadowRoot.querySelector('.gnb');
var SVG_NS = 'http://www.w3.org/2000/svg';
var RPC_URL = '/api/media/context-menu/book/plugins/action';
var data = { meta: {}, groups: [] };
var favButtons = [];
var cleanups = [];

// ====================================================================== 공통 도구
function t(key, fallback, params) {
  try {
    if (window.i18n && typeof window.i18n.t === 'function') {
      var v = window.i18n.t(key, params);
      if (v && v !== key) return v;
    }
  } catch (e) { /* i18n 없음 */ }
  return fallback;
}
// 코어 showToast는 플러그인에 열려 있지 않아서, 같은 모양의 알림을 직접 띄운다 (글자는 textContent로만)
var toastTimer = null;
function toast(msg, type) {
  if (typeof window.showToast === 'function') { window.showToast(msg, type); return; }
  var box = document.getElementById('gnb-toast');
  if (!box) {
    box = document.createElement('div');
    box.id = 'gnb-toast';
    box.setAttribute('role', 'status');
    box.setAttribute('aria-live', 'polite');
    box.style.cssText = 'position:fixed;bottom:2rem;left:50%;transform:translateX(-50%) translateY(20px);' +
      'background:rgba(var(--app-panel-rgb,17,24,39),0.95);border:1px solid rgba(168,85,247,0.5);' +
      'color:var(--app-text-primary,#e5e7eb);padding:0.75rem 1.5rem;border-radius:50px;font-size:0.9rem;font-weight:600;' +
      'box-shadow:0 10px 25px rgba(0,0,0,0.5);z-index:99999;opacity:0;pointer-events:none;max-width:90vw;' +
      'transition:opacity 0.3s ease,transform 0.3s ease;';
    document.body.appendChild(box);
  }
  box.style.borderColor = type === 'error' ? 'rgba(239,68,68,0.6)' : 'rgba(168,85,247,0.5)';
  box.textContent = String(msg || '');
  box.style.opacity = '1';
  box.style.transform = 'translateX(-50%) translateY(0)';
  clearTimeout(toastTimer);
  toastTimer = setTimeout(function () {
    box.style.opacity = '0';
    box.style.transform = 'translateX(-50%) translateY(20px)';
  }, type === 'error' ? 4000 : 2500);
}
function el(tag, cls, text) {
  var n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = text;
  return n;
}
function stop(e) { e.preventDefault(); e.stopPropagation(); }
function store(key, val) {
  try {
    if (val === undefined) return window.localStorage.getItem('gnb.' + key);
    window.localStorage.setItem('gnb.' + key, val);
  } catch (e) { return null; }
  return null;
}
function cardWidth() {
  var v = getComputedStyle(shadowRoot.host).getPropertyValue('--book-card-width');
  var n = parseFloat(v);
  return n > 40 ? n : 160;
}
function safeUrl(u) {
  u = String(u || '');
  return (u.charAt(0) === '/' && u.charAt(1) !== '/') || /^https?:\/\//i.test(u) ? u : '';
}
function safeColor(c) { return /^#[0-9a-f]{3,8}$/i.test(String(c || '')) ? c : ''; }
function fallbackCover(book) {
  var p = new URLSearchParams();
  p.set('title', book.display || book.series_name || book.title || 'Book');
  p.set('format', String(book.file_format || 'text').toLowerCase());
  p.set('seed', String(book.id || ''));
  return '/covers/fallback?' + p.toString();
}
function coverSrc(book) { return safeUrl(book.cover) || fallbackCover(book); }
function label(book) { return book.display || book.series_name || book.title || ''; }
function dbType() { return data.meta.db_type || 'general'; }
function isBookSession() { return dbType() === 'general' || dbType() === 'adult'; }

// ---------- 아이콘 (lucide 폰트는 Shadow DOM 안에 안 들어와서 같은 모양을 SVG로) ----------
function icon(parts, cls) {
  var svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '2');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  if (cls) svg.setAttribute('class', cls);
  parts.forEach(function (d) {
    var tag = typeof d === 'string' ? 'path' : d.tag;
    var n = document.createElementNS(SVG_NS, tag);
    if (typeof d === 'string') n.setAttribute('d', d);
    else Object.keys(d.attrs).forEach(function (k) { n.setAttribute(k, d.attrs[k]); });
    svg.appendChild(n);
  });
  return svg;
}
var ICONS = {
  squarePlus: [{ tag: 'rect', attrs: { x: '3', y: '3', width: '18', height: '18', rx: '2' } }, 'M8 12h8', 'M12 8v8'],
  left: ['m15 18-6-6 6-6'],
  right: ['m9 18 6-6-6-6'],
  down: ['m6 9 6 6 6-6'],
  bookOpen: ['M12 7v14', 'M3 18a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h5a4 4 0 0 1 4 4 4 4 0 0 1 4-4h5a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1h-6a3 3 0 0 0-3 3 3 3 0 0 0-3-3z'],
  star: ['M11.525 2.295a.53.53 0 0 1 .95 0l2.31 4.679a2.123 2.123 0 0 0 1.595 1.16l5.166.756a.53.53 0 0 1 .294.904l-3.736 3.638a2.123 2.123 0 0 0-.611 1.878l.882 5.14a.53.53 0 0 1-.771.56l-4.618-2.428a2.122 2.122 0 0 0-1.973 0L6.396 21.01a.53.53 0 0 1-.77-.56l.881-5.139a2.122 2.122 0 0 0-.611-1.879L2.16 9.795a.53.53 0 0 1 .294-.906l5.165-.755a2.122 2.122 0 0 0 1.597-1.16z'],
  info: [{ tag: 'circle', attrs: { cx: '12', cy: '12', r: '10' } }, 'M12 16v-4', 'M12 8h.01'],
  more: [{ tag: 'circle', attrs: { cx: '5', cy: '12', r: '1' } }, { tag: 'circle', attrs: { cx: '12', cy: '12', r: '1' } }, { tag: 'circle', attrs: { cx: '19', cy: '12', r: '1' } }],
  sliders: ['M20 7h-9', 'M14 17H5', { tag: 'circle', attrs: { cx: '17', cy: '17', r: '3' } }, { tag: 'circle', attrs: { cx: '7', cy: '7', r: '3' } }],
  sparkles: ['M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z'],
  shuffle: ['m18 14 4 4-4 4', 'm18 2 4 4-4 4', 'M2 18h1.973a4 4 0 0 0 3.3-1.7l5.454-8.6a4 4 0 0 1 3.3-1.7H22', 'M2 6h1.972a4 4 0 0 1 3.6 2.2', 'M22 18h-6.041a4 4 0 0 1-3.3-1.8l-.359-.45'],
  x: ['M18 6 6 18', 'm6 6 12 12'],
};

// ---------- 서버 호출 ----------
async function rpc(actionId, context) {
  var res = await fetch(RPC_URL, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ type: dbType(), plugin_id: pluginId, action_id: actionId, context: context || {} }),
  });
  var json = await res.json();
  if (!json || !json.success) throw new Error((json && json.error) || 'request failed');
  return json;
}
// silent=true: 자동 새로고침 - 내용(서명)이 같으면 다시 그리지 않고, 다르면 스크롤 위치를 지켜서 다시 그린다
var lastFetch = Date.now();
async function refresh(silent) {
  try {
    var limit = data.meta.per_group || 20;
    var res = await fetch('/api/media/dashboard/widgets/' + encodeURIComponent(pluginId) + '/data?type=' +
      encodeURIComponent(dbType()) + '&limit=' + limit + '&_=' + Date.now(), { cache: 'no-store' });
    var json = await res.json();
    lastFetch = Date.now();
    if (!json || !json.success) return;
    var nextMeta = (json.items || []).find(function (x) { return x && x.type === 'meta'; }) || {};
    if (silent && nextMeta.sig && nextMeta.sig === data.meta.sig) {
      data.meta.refreshing = nextMeta.refreshing;   // 내용은 같음 - 다시 그리지 않는다
      return;
    }
    var keep = silent ? captureView() : null;
    load(json.items);
    render(keep);
  } catch (err) {
    console.error('[group_new_books] 새로고침 실패:', err);
  }
}

// ---------- 자동 새로고침: 탭이 보일 때만, 메뉴·설정을 여는 중엔 미룬다 ----------
var timer = null;
var quickTries = 0;
function userBusy() {
  return !!floating || motion > 0 || !!root.querySelector('.gnb-prefs') ||
    (shadowRoot.activeElement && shadowRoot.activeElement.tagName === 'SELECT');
}
function schedule() {
  clearTimeout(timer);
  if (!shadowRoot.host.isConnected) return;
  var sec = Number(data.meta.auto_refresh) || 0;
  // 서버가 '뒤에서 갱신 중'이라고 하면 곧 한 번 더 받아 온다 (최대 3번)
  if (data.meta.refreshing && quickTries < 3) { quickTries += 1; sec = 4; } else if (!data.meta.refreshing) { quickTries = 0; }
  if (!sec) return;
  timer = setTimeout(tick, sec * 1000);
}
function tick() {
  if (!shadowRoot.host.isConnected) { cleanupGlobal(); return; }  // 홈을 떠나 위젯이 사라짐
  if (document.visibilityState !== 'visible' || userBusy()) { schedule(); return; }
  refresh(true).then(schedule, schedule);
}
function onVisible() {
  if (!shadowRoot.host.isConnected) { cleanupGlobal(); return; }
  var sec = Number(data.meta.auto_refresh) || 0;
  if (document.visibilityState === 'visible' && sec && Date.now() - lastFetch > sec * 1000 && !userBusy()) {
    clearTimeout(timer);
    refresh(true).then(schedule, schedule);
  }
}
function cleanupGlobal() {
  clearTimeout(timer);
  hidePreview();
  document.removeEventListener('visibilitychange', onVisible);
}
document.addEventListener('visibilitychange', onVisible);

// 다시 그릴 때 지킬 화면 상태: 줄마다 가로 스크롤 위치
var cfIndex = {};
function captureView() {
  var view = { scroll: {} };
  root.querySelectorAll('section.gnb__row[data-key]').forEach(function (sec) {
    var tr = sec.querySelector('.gnb__track');
    if (tr && tr.scrollLeft) view.scroll[sec.dataset.key] = tr.scrollLeft;
  });
  return view;
}

// ====================================================================== 떠 있는 메뉴 (document.body - 코어 스타일 사용)
var floating = null;
function closeFloating(restoreFocus) {
  var f = floating;
  floating = null;
  if (!f) return;
  f.el.remove();
  document.removeEventListener('pointerdown', f.onDown, true);
  document.removeEventListener('keydown', f.onKey, true);
  window.removeEventListener('scroll', f.onScroll, true);
  window.removeEventListener('resize', f.onResize);
  // 키보드로 닫으면 메뉴를 연 버튼으로 포커스를 돌려준다
  if (restoreFocus === true && f.owner && typeof f.owner.focus === 'function' && f.owner.isConnected) {
    try { f.owner.focus({ preventScroll: true }); } catch (e) { /* 무시 */ }
  }
}
function menuItems(node) {
  return Array.prototype.slice.call(node.querySelectorAll('.context-menu-item'));
}
function focusItem(node, idx) {
  var items = menuItems(node);
  if (!items.length) return;
  idx = (idx + items.length) % items.length;
  items[idx].focus({ preventScroll: true });
  items[idx].scrollIntoView({ block: 'nearest' });  // 메뉴 안에서만 스크롤
}
function openFloating(node, owner, place) {
  closeFloating();
  node.tabIndex = -1;
  node.style.outline = 'none';
  node.style.overscrollBehavior = 'contain';   // 메뉴 끝까지 스크롤해도 페이지가 따라 움직이지 않게
  document.body.appendChild(node);
  place(node);
  var inside = function (t) { return t === node || (t && t.nodeType === 1 && node.contains(t)); };
  var onDown = function (e) {
    var path = typeof e.composedPath === 'function' ? e.composedPath() : [];
    if (path.indexOf(node) === -1 && (!owner || path.indexOf(owner) === -1)) closeFloating();
  };
  // 메뉴 자신의 스크롤(휠·스크롤바·키보드)은 무시하고, 페이지가 스크롤될 때만 닫는다
  var onScroll = function (e) { if (!inside(e.target)) closeFloating(); };
  var onResize = function () { closeFloating(); };
  var onKey = function (e) {
    if (e.key === 'Escape') { e.preventDefault(); closeFloating(true); return; }
    var items = menuItems(node);
    if (!items.length) return;
    var cur = items.indexOf(document.activeElement);
    if (e.key === 'ArrowDown') { e.preventDefault(); focusItem(node, cur + 1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); focusItem(node, cur < 0 ? items.length - 1 : cur - 1); }
    else if (e.key === 'Home') { e.preventDefault(); focusItem(node, 0); }
    else if (e.key === 'End') { e.preventDefault(); focusItem(node, items.length - 1); }
    else if ((e.key === 'Enter' || e.key === ' ') && cur >= 0) { e.preventDefault(); items[cur].click(); }
    else if (e.key === 'PageDown' || e.key === 'PageUp') {
      e.preventDefault();
      node.scrollBy({ top: (e.key === 'PageDown' ? 1 : -1) * node.clientHeight * 0.8 });
    }
    else if (e.key === 'Tab') { closeFloating(); }
  };
  floating = { el: node, owner: owner, onDown: onDown, onKey: onKey, onScroll: onScroll, onResize: onResize };
  document.addEventListener('pointerdown', onDown, true);
  document.addEventListener('keydown', onKey, true);
  window.addEventListener('scroll', onScroll, true);
  window.addEventListener('resize', onResize);
  // 메뉴에 포커스를 줘서 화살표 키가 페이지가 아니라 메뉴를 움직이게 한다
  try { node.focus({ preventScroll: true }); } catch (e) { /* 무시 */ }
}
function placeAtPoint(x, y) {   // 코어 .context-menu는 position:absolute(문서 기준)
  return function (node) {
    node.style.display = 'block';
    var w = node.offsetWidth, h = node.offsetHeight, gap = 8;
    var left = Math.min(x, window.innerWidth - w - gap);
    var top = y + h > window.innerHeight - gap ? Math.max(gap, y - h) : y;
    node.style.left = (Math.max(gap, left) + window.scrollX) + 'px';
    node.style.top = (top + window.scrollY) + 'px';
  };
}
function placeNear(anchor) {
  return function (node) {
    var r = anchor.getBoundingClientRect();
    placeAtPoint(r.left, r.bottom + 6)(node);
  };
}
// items: [{icon:'lc-..', label, onClick, active, header, divider}]
function buildMenu(entries, title) {
  var menu = el('div', 'context-menu');
  menu.setAttribute('role', 'menu');
  menu.style.position = 'absolute';
  menu.style.minWidth = '200px';
  menu.style.maxHeight = '70vh';
  menu.style.overflowY = 'auto';
  if (title) {
    var head = el('div', 'context-menu-header');
    head.appendChild(el('span', 'context-menu-title', title));
    menu.appendChild(head);
  }
  var ul = el('ul', 'context-menu-list');
  entries.forEach(function (it) {
    if (it.divider) {
      var hr = el('li');
      hr.style.cssText = 'height:1px;margin:0.3rem 0;background:rgba(255,255,255,0.08);';
      ul.appendChild(hr);
      return;
    }
    if (it.header) {
      var h = el('li', null, it.header);
      h.style.cssText = 'padding:0.35rem 1rem 0.2rem;font-size:0.72rem;color:var(--app-text-muted);';
      ul.appendChild(h);
      return;
    }
    var li = el('li', 'context-menu-item' + (it.active ? ' active' : ''));
    li.setAttribute('role', 'menuitem');
    li.tabIndex = -1;
    li.style.outline = 'none';
    li.addEventListener('focus', function () { li.style.background = 'rgba(255,255,255,0.08)'; });
    li.addEventListener('blur', function () { li.style.background = ''; });
    li.addEventListener('mousemove', function () { if (document.activeElement !== li) li.focus({ preventScroll: true }); });
    var i = el('i', 'lc ' + (it.icon || 'lc-chevron-right'));
    if (it.iconColor) i.style.color = it.iconColor;
    li.appendChild(i);
    li.appendChild(el('span', null, it.label));
    li.addEventListener('click', function (e) { stop(e); closeFloating(); it.onClick(e); });
    ul.appendChild(li);
  });
  menu.appendChild(ul);
  return menu;
}

// ====================================================================== 동작
function openDetail(e, book) {
  if (typeof window.openBookDetail === 'function') {
    window.openBookDetail(e, book.series_name || book.title, book.library_id, book.id);
  }
}
function openRead(e, book) {
  if (e) stop(e);
  if (dbType() === 'video' || typeof window.openReader !== 'function') return openDetail(e, book);
  window.openReader(book.id, book.file_format, label(book), 0, book.total_pages);
}
function favName(book) { return book.series_name || book.raw_title || book.title || ''; }
function setFav(btn, on) {
  btn.classList.toggle('active', !!on);
  btn.dataset.fav = on ? '1' : '0';
  btn.title = on ? '즐겨찾기 해제' : '즐겨찾기 추가';
  btn.setAttribute('aria-pressed', on ? 'true' : 'false');
}
async function toggleFavorite(book, btn) {
  if (btn && btn.getAttribute('aria-busy') === 'true') return;
  var next = Number(book.is_favorite) === 1 ? 0 : 1;
  var name = favName(book);
  var same = favButtons.filter(function (x) { return x.name === name; });
  same.forEach(function (x) { x.book.is_favorite = next; setFav(x.btn, next === 1); });
  if (btn) btn.setAttribute('aria-busy', 'true');
  var ok = false;
  try {
    var fd = new FormData();
    fd.append('type', dbType());
    fd.append('series_name', name);
    fd.append('is_favorite', String(next));
    var res = await fetch('/api/media/series/favorite', { method: 'POST', body: fd });
    var json = await res.json();
    ok = !!(json && json.success);
  } catch (err) {
    console.error('[group_new_books] 즐겨찾기 요청 실패:', err);
  }
  if (btn) btn.removeAttribute('aria-busy');
  if (ok) {
    toast(next === 1 ? t('book_list.fav_added', name + ' 즐겨찾기에 추가했습니다.', { name: name })
                     : t('book_list.fav_removed', name + ' 즐겨찾기를 해제했습니다.', { name: name }), 'success');
  } else {
    same.forEach(function (x) { x.book.is_favorite = next ? 0 : 1; setFav(x.btn, next !== 1); });
    toast(t('book_list.fav_update_failed', '즐겨찾기 변경에 실패했습니다.'), 'error');
  }
}
async function markRead(book, read) {
  try {
    var res = await fetch(read ? '/api/media/read' : '/api/media/unread', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ db_type: dbType(), book_id: book.id, scope: 'book', series_name: '', library_id: null }),
    });
    var json = await res.json();
    if (!json || !json.success) throw new Error((json && json.error) || 'failed');
    toast(read ? '읽음으로 표시했습니다.' : '읽지 않음으로 표시했습니다.', 'success');
    refresh();
  } catch (err) {
    console.error('[group_new_books] 읽음 상태 변경 실패:', err);
    toast('읽음 상태를 바꾸지 못했습니다.', 'error');
  }
}
async function showInfo(book, anchorOrPoint) {
  var menu = el('div', 'card-info-menu');
  menu.style.position = 'fixed';
  menu.textContent = t('card_info.loading', '불러오는 중…');
  var place = function (node) {
    var r = anchorOrPoint.getBoundingClientRect ? anchorOrPoint.getBoundingClientRect()
      : { left: anchorOrPoint.x, top: anchorOrPoint.y, bottom: anchorOrPoint.y };
    var m = node.getBoundingClientRect(), gap = 8;
    var top = r.top - m.height - 6;
    if (top < gap) top = r.bottom + 6;
    node.style.left = Math.max(gap, Math.min(r.left, window.innerWidth - m.width - gap)) + 'px';
    node.style.top = top + 'px';
  };
  openFloating(menu, anchorOrPoint.getBoundingClientRect ? anchorOrPoint : null, place);
  var mine = floating;
  try {
    var p = new URLSearchParams({ type: dbType(), book_id: String(book.id) });
    var res = await fetch('/api/media/card-info?' + p.toString(), { cache: 'no-store' });
    var json = await res.json();
    if (floating !== mine) return;
    if (!json || !json.success) throw new Error((json && json.error) || 'card-info failed');
    var formats = (json.formats || []).map(function (f) { return String(f).toUpperCase(); });
    var fmt = formats.length <= 1 ? (formats[0] || String(book.file_format || '-').toUpperCase())
      : t('card_info.formats_more', formats[0] + ' 외 ' + (formats.length - 1), { first: formats[0], count: formats.length - 1 });
    var dl = el('dl');
    [[t('card_info.path', '도서 경로'), json.physical_path || '-'],
     [t('card_info.category', '카테고리'), book.category || '-'],
     [t('card_info.added', '추가일'), String(json.added_at || book.created_at || '').slice(0, 10) || '-'],
     [t('card_info.format', '포맷'), fmt]].forEach(function (row) {
      dl.appendChild(el('dt', null, row[0]));
      dl.appendChild(el('dd', null, row[1]));
    });
    menu.replaceChildren(dl);
    place(menu);
  } catch (err) {
    if (floating !== mine) return;
    console.error('[group_new_books] 정보 조회 실패:', err);
    menu.textContent = t('card_info.load_fail', '정보를 불러오지 못했습니다.');
  }
}
function savePrefs(prefs) {
  return rpc('gnb.prefs.save', { prefs: prefs }).then(function () { return refresh(); })
    .catch(function (err) { toast(err.message || '설정을 저장하지 못했습니다.', 'error'); });
}
function currentPrefs() { return JSON.parse(JSON.stringify(data.meta.prefs || {})); }
function hideGroup(group) {
  var p = currentPrefs();
  p.hidden = (p.hidden || []).concat([group.key]);
  savePrefs(p).then(function () { toast("'" + group.group_name + "' 그룹을 숨겼습니다. '내 홈 설정'에서 다시 켤 수 있어요.", 'success'); });
}
function setGroupStyle(group, style) {
  var p = currentPrefs();
  p.styles = p.styles || {};
  p.styles[group.key] = style;
  savePrefs(p);
}

// 우클릭(또는 길게 누르기) 메뉴 - 항목 6
function openCardMenu(e, book, group) {
  stop(e);
  var entries = [
    { icon: 'lc-external-link', label: '상세 보기', onClick: function (ev) { openDetail(ev, book); } },
    { icon: 'lc-book-open', label: dbType() === 'audiobook' ? '듣기' : (dbType() === 'video' ? '보기' : '읽기'), onClick: function () { openRead(null, book); } },
    { icon: 'lc-star', iconColor: '#eab308', label: Number(book.is_favorite) === 1 ? '즐겨찾기 해제' : '즐겨찾기 추가',
      onClick: function () { var f = favButtons.find(function (x) { return x.book === book; }); toggleFavorite(book, f && f.btn); } },
  ];
  if (isBookSession()) {
    entries.push(Number(book.is_read) === 1
      ? { icon: 'lc-rotate-ccw', label: '읽지 않음으로 표시', onClick: function () { markRead(book, false); } }
      : { icon: 'lc-circle-check', label: '읽음으로 표시', onClick: function () { markRead(book, true); } });
  }
  if (data.meta.is_admin && isBookSession()) {
    var pt = { x: e.clientX, y: e.clientY };
    entries.push({ icon: 'lc-info', label: '도서 정보', onClick: function () { showInfo(book, pt); } });
  }
  if (data.meta.allow_prefs) {
    entries.push({ divider: true });
    entries.push({ icon: 'lc-eye-off', label: "'" + group.group_name + "' 그룹 숨기기", onClick: function () { hideGroup(group); } });
  }
  openFloating(buildMenu(entries, label(book)), null, placeAtPoint(e.clientX, e.clientY));
}

// 그룹 제목 클릭 - 항목 1 (카테고리로 이동) + 사용자 스타일 바꾸기
function goCategory(id) {
  if (typeof window.selectCategory === 'function') window.selectCategory(id);
}
function openGroupMenu(e, group, anchor) {
  // 제목 클릭: 카테고리로 이동만 (스타일·숨기기는 옆의 ⋯ 버튼 - 목록이 길어도 바로 닿게)
  stop(e);
  var libs = group.libraries || [];
  if (!libs.length) return;
  if (libs.length === 1) return goCategory(libs[0].id);
  var entries = [{ header: '카테고리로 이동 (' + libs.length + ')' }];
  libs.forEach(function (l) { entries.push({ icon: 'lc-folder-open', label: l.name, onClick: function () { goCategory(l.id); } }); });
  openFloating(buildMenu(entries, group.group_name), anchor, placeNear(anchor));
}
function openStyleMenu(e, group, anchor) {
  stop(e);
  if (!data.meta.allow_prefs) return;
  var entries = [{ header: '표시 스타일 (내 홈에만 적용)' }];
  var styles = data.meta.styles || {};
  Object.keys(styles).forEach(function (k) {
    entries.push({ icon: k === group.style ? 'lc-check' : 'lc-palette', label: styles[k], active: k === group.style,
      onClick: function () { if (k !== group.style) setGroupStyle(group, k); } });
  });
  entries.push({ divider: true });
  entries.push({ icon: 'lc-eye-off', label: '이 줄 숨기기', onClick: function () { hideGroup(group); } });
  openFloating(buildMenu(entries, group.group_name), anchor, placeNear(anchor));
}

// ====================================================================== 카드
// ====================================================================== v0.7.0 공통
function hoverCapable() {
  try { return window.matchMedia('(hover: hover) and (pointer: fine)').matches; } catch (e) { return false; }
}
function feature(name) { return !!(data.meta.features && data.meta.features[name]); }
function fmtN(n) { return Number(n || 0).toLocaleString('ko-KR'); }
function hashStr(str) {  // FNV-1a 32bit
  var h = 0x811c9dc5;
  for (var i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; }
  return h >>> 0;
}
function bookFacts(book, group) {
  var facts = [];
  var fmt = String(book.file_format || '').trim();
  if (fmt && isBookSession()) facts.push(fmt.toUpperCase());
  var pages = Number(book.total_pages) || 0;
  if (pages > 0 && isBookSession() && fmt.toLowerCase() !== 'epub') facts.push(fmtN(pages) + '쪽');
  if (Number(book.series_total) > 1) facts.push('시리즈 ' + fmtN(book.series_total) + '권');
  return facts;
}
function readState(book) {
  if (!isBookSession()) return '';
  if (Number(book.is_read) === 1) return '다 읽음';
  if (book.progress !== null && book.progress !== undefined && Number(book.progress) > 0) return '읽는 중 ' + Math.round(Number(book.progress)) + '%';
  return '안 읽음';
}

// ---------- 표지 미리보기 (마우스를 올려 두면) ----------
var PV = { el: null, timer: 0, card: null, cache: {}, pending: {} };
var PV_DELAY = 650;
function previewOn() { return feature('preview') && hoverCapable(); }
function ensurePvStyle() {
  if (document.getElementById('gnb-pv-style')) return;
  var st = document.createElement('style');
  st.id = 'gnb-pv-style';
  st.textContent =
    '.gnb-pv{position:fixed;z-index:10050;width:300px;box-sizing:border-box;padding:12px 14px;border-radius:10px;' +
    'background:var(--app-bg-elevated,var(--app-bg-card,#1f2937));border:1px solid var(--app-border,#374151);' +
    'color:var(--app-text-primary,#e5e7eb);box-shadow:0 10px 30px rgba(0,0,0,.35);font-size:13px;line-height:1.5;' +
    'pointer-events:none;opacity:0;transform:translateY(4px);transition:opacity .12s ease,transform .12s ease}' +
    '.gnb-pv.on{opacity:1;transform:none}' +
    '.gnb-pv__t{font-weight:700;font-size:14px;line-height:1.4;margin-bottom:8px;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;word-break:keep-all}' +
    '.gnb-pv__g{display:grid;grid-template-columns:auto minmax(0,1fr);column-gap:14px;row-gap:3px;font-size:12.5px;line-height:1.45}' +
    '.gnb-pv__k{color:var(--app-text-muted,#9ca3af);white-space:nowrap}' +
    '.gnb-pv__v{color:var(--app-text-primary,#e5e7eb);font-weight:600;overflow-wrap:anywhere;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}' +
    '.gnb-pv__v.is-loading{color:var(--app-text-muted,#9ca3af);font-weight:400}' +
    '.gnb-pv__s{margin-top:8px;padding-top:8px;border-top:1px solid var(--app-border,#374151);color:var(--app-text-secondary,#d1d5db);' +
    'font-size:12px;line-height:1.55;overflow:hidden;display:-webkit-box;-webkit-line-clamp:4;-webkit-box-orient:vertical}' +
    '@media (prefers-reduced-motion:reduce){.gnb-pv{transition:none}}';
  document.head.appendChild(st);
}
function fetchPreview(book) {
  var id = book.id;
  if (Object.prototype.hasOwnProperty.call(PV.cache, id)) return Promise.resolve(PV.cache[id]);
  if (PV.pending[id]) return PV.pending[id];
  PV.pending[id] = rpc('gnb.preview', { book_id: id }).then(function (r) {
    PV.cache[id] = r;
    return r;
  }, function (err) {
    if (!/잠시/.test(String(err && err.message))) PV.cache[id] = null;  // 속도 제한이면 다음에 다시
    return null;
  }).then(function (r) { delete PV.pending[id]; return r; });
  return PV.pending[id];
}
function hidePreview() {
  clearTimeout(PV.timer);
  PV.timer = 0;
  PV.card = null;
  if (PV.el) { PV.el.remove(); PV.el = null; }
}
function placePreview(card) {
  if (!PV.el || !card.isConnected) return;
  var r = card.getBoundingClientRect();
  var w = PV.el.offsetWidth || 280, h = PV.el.offsetHeight || 120;
  var vw = window.innerWidth || document.documentElement.clientWidth;
  var vh = window.innerHeight || document.documentElement.clientHeight;
  var left = Math.max(8, Math.min(vw - w - 8, r.left + r.width / 2 - w / 2));
  var top = r.bottom + 8;
  if (top + h > vh - 8) top = Math.max(8, r.top - h - 8);
  PV.el.style.left = Math.round(left) + 'px';
  PV.el.style.top = Math.round(top) + 'px';
}
function pvRow(grid, key, value, cls) {
  var k = el('div', 'gnb-pv__k', key);
  var v = el('div', 'gnb-pv__v' + (cls ? ' ' + cls : ''), value);
  grid.appendChild(k);
  grid.appendChild(v);
  return { k: k, v: v };
}
function showPreview(card, book, group) {
  if (!card.isConnected || motion > 0 || floating || !previewOn()) return;
  hidePreview();
  ensurePvStyle();
  PV.card = card;
  var box = document.createElement('div');
  box.className = 'gnb-pv';
  box.setAttribute('role', 'tooltip');
  box.appendChild(el('div', 'gnb-pv__t', label(book)));
  var grid = el('div', 'gnb-pv__g');
  // 저자·출판사·장르는 서버에서 받아 채운다 (먼저 자리만)
  var author = isBookSession() ? pvRow(grid, '저자', '불러오는 중…', 'is-loading') : null;
  var cat = book.category || (group && group.group_name) || '';
  if (cat) pvRow(grid, '카테고리', cat);
  var day = String(book.created_at || '').slice(0, 10);
  if (day) pvRow(grid, '추가일', day + (relDay(book.created_at) ? ' (' + relDay(book.created_at).replace(' 추가', '') + ')' : ''));
  var fmt = String(book.file_format || '').trim();
  if (fmt && isBookSession()) pvRow(grid, '포맷', fmt.toUpperCase());
  var pages = Number(book.total_pages) || 0;
  if (pages > 0 && isBookSession() && fmt.toLowerCase() !== 'epub') pvRow(grid, '쪽수', fmtN(pages) + '쪽');
  if (Number(book.series_total) > 1) pvRow(grid, '시리즈', fmtN(book.series_total) + '권');
  var rs = readState(book);
  if (rs) pvRow(grid, '읽음', rs);
  box.appendChild(grid);
  document.body.appendChild(box);
  PV.el = box;
  placePreview(card);
  requestAnimationFrame(function () { if (PV.el === box) box.classList.add('on'); });
  if (!isBookSession()) return;
  fetchPreview(book).then(function (info) {
    if (PV.el !== box) return;
    if (info && info.author) {
      author.v.className = 'gnb-pv__v';
      author.v.textContent = info.author;
    } else { author.k.remove(); author.v.remove(); }
    var anchor = author && author.v.isConnected ? author.v.nextSibling : grid.firstChild;
    [['출판사', info && info.publisher], ['장르', info && info.genre]].forEach(function (it) {
      if (!it[1]) return;
      var k = el('div', 'gnb-pv__k', it[0]), v = el('div', 'gnb-pv__v', it[1]);
      grid.insertBefore(k, anchor);
      grid.insertBefore(v, anchor);
    });
    if (info && info.summary) box.appendChild(el('div', 'gnb-pv__s', info.summary));
    placePreview(card);
  });
}
function attachPreview(card, book, group) {
  if (!previewOn()) return;
  card.removeAttribute('title');   // 브라우저 기본 말풍선과 겹치지 않게
  card.addEventListener('mouseenter', function () {
    if (motion > 0) return;
    clearTimeout(PV.timer);
    PV.timer = setTimeout(function () { showPreview(card, book, group); }, PV_DELAY);
  });
  card.addEventListener('mouseleave', hidePreview);
  card.addEventListener('pointerdown', hidePreview);
  card.addEventListener('contextmenu', hidePreview);
}
function pvAway() { if (PV.el || PV.timer) hidePreview(); }
window.addEventListener('scroll', pvAway, true);                    // 코어 본문은 안쪽 상자가 스크롤된다 - capture로 모두 잡는다
window.addEventListener('wheel', pvAway, { capture: true, passive: true });
window.addEventListener('keydown', function (e) { if (e.key === 'Escape') pvAway(); }, true);

function makeCard(book, group, opts) {
  opts = opts || {};
  var name = label(book);
  var card = el('div', 'gnb__card');
  card.tabIndex = 0;
  card.setAttribute('role', 'button');
  card.setAttribute('aria-label', name);
  card.title = name;

  var cover = el('div', 'gnb__cover');
  var img = el('img');
  img.loading = 'lazy';
  img.decoding = 'async';
  img.alt = name;
  img.src = coverSrc(book);
  img.onerror = function () { img.onerror = null; img.src = fallbackCover(book); };
  cover.appendChild(img);
  if (opts.spine) {
    var spine = el('div', 'gnb-b3d__spine');
    spine.style.backgroundImage = 'url("' + coverSrc(book).replace(/["\\\n\r]/g, '') + '")';
    card.appendChild(spine);
    card.appendChild(el('div', 'gnb-b3d__pages'));
  }
  cover.appendChild(el('div', 'gnb__overlay'));

  var fav = el('button', 'gnb__fav');
  fav.type = 'button';
  fav.appendChild(icon(ICONS.star));
  setFav(fav, Number(book.is_favorite) === 1);
  fav.addEventListener('click', function (e) { stop(e); toggleFavorite(book, fav); });
  favButtons.push({ btn: fav, name: favName(book), book: book });
  cover.appendChild(fav);

  if (book.progress !== null && book.progress !== undefined && data.meta.show_progress) {
    var bar = el('div', 'gnb__progress');
    bar.setAttribute('role', 'progressbar');
    bar.setAttribute('aria-valuemin', '0');
    bar.setAttribute('aria-valuemax', '100');
    bar.setAttribute('aria-valuenow', String(book.progress));
    var fill = el('span');
    fill.style.width = Math.max(2, Math.min(100, Number(book.progress))) + '%';
    bar.appendChild(fill);
    cover.appendChild(bar);
  }
  if (book.badge && book.badge.label && !opts.noBadge) {
    var badge = el('span', 'gnb__badge' + (book.badge.is_new ? ' is-new' : ''), book.badge.label);
    badge.title = book.badge.tip || '';
    cover.appendChild(badge);
  }
  if (data.meta.is_admin && isBookSession()) {
    var info = el('button', 'gnb__info-btn');
    info.type = 'button';
    info.title = t('card_info.title', '도서 정보');
    info.setAttribute('aria-label', info.title);
    info.appendChild(icon(ICONS.info));
    info.addEventListener('click', function (e) {
      stop(e);
      if (floating && floating.owner === info) return closeFloating();
      showInfo(book, info);
    });
    cover.appendChild(info);
  }
  var read = el('button', 'gnb__read');
  read.type = 'button';
  read.title = t('collections.action_read', '읽기');
  read.appendChild(icon(ICONS.bookOpen));
  read.addEventListener('click', function (e) { openRead(e, book); });
  cover.appendChild(read);

  var caption = el('div', 'gnb__caption');
  caption.appendChild(el('h4', 'gnb__caption-title', name));
  cover.appendChild(caption);
  card.appendChild(cover);

  card.addEventListener('click', function (e) {
    if (opts.onClick) return opts.onClick(e);
    openDetail(e, book);
  });
  card.addEventListener('keydown', function (e) {
    if ((e.key === 'Enter' || e.key === ' ') && e.target === card) { stop(e); openDetail(e, book); }
  });
  card.addEventListener('contextmenu', function (e) { openCardMenu(e, book, group); });
  attachPreview(card, book, group);
  return card;
}

function scrollBy(track, dir) {
  if (track._gnbStop) track._gnbStop(); // 관성으로 미끄러지는 중이면 멈추고 화살표대로
  var amount = track.clientWidth * 0.7; // 코어 scrollRow()와 같은 이동량
  track.scrollBy({ left: dir === 'left' ? -amount : amount, behavior: 'smooth' });
}

// 마우스로 줄을 잡아 끌기 + 놓으면 관성으로 미끄러짐 (터치는 브라우저 기본 스크롤을 그대로 쓴다)
// - 6px 넘게 움직여야 끌기로 본다: 그보다 적으면 평소처럼 클릭(상세 열기·읽기·즐겨찾기)
// - 끌고 난 직후의 클릭 한 번은 버려서 책이 열리지 않게 한다
var motion = 0; // 끌기·관성 중인 줄 수 (자동 새로고침 미룸)
var DRAG_START = 6, FRICTION = 0.94, MIN_V = 0.02, MAX_V = 6;
function dragScroll(tr) {
  var down = null, dragging = false, samples = [], raf = 0, suppress = false;
  function setMoving(on) {
    if (on === !!tr._gnbMoving) return;
    tr._gnbMoving = on;
    motion += on ? 1 : -1;
    tr.style.scrollBehavior = on ? 'auto' : '';
  }
  function stop() {
    if (raf) { cancelAnimationFrame(raf); raf = 0; }
    if (!dragging) setMoving(false);
  }
  tr._gnbStop = stop;
  function onMove(e) {
    if (!down || e.pointerId !== down.id) return;
    var dx = e.clientX - down.x;
    if (!dragging) {
      if (Math.abs(dx) < DRAG_START) return;
      dragging = true;
      setMoving(true);
      tr.classList.add('is-dragging');
      try { tr.setPointerCapture(e.pointerId); } catch (err) { /* 무시 */ }
      closeFloating();
      hidePreview();
    }
    e.preventDefault();
    tr.scrollLeft = down.left - dx;
    var t = performance.now();
    samples.push({ t: t, x: e.clientX });
    while (samples.length > 2 && t - samples[0].t > 100) samples.shift();
  }
  function onUp(e) {
    if (!down || e.pointerId !== down.id) return;
    down = null;
    window.removeEventListener('pointermove', onMove, true);
    window.removeEventListener('pointerup', onUp, true);
    window.removeEventListener('pointercancel', onUp, true);
    if (!dragging) return;
    dragging = false;
    tr.classList.remove('is-dragging');
    try { tr.releasePointerCapture(e.pointerId); } catch (err) { /* 무시 */ }
    suppress = true;
    setTimeout(function () { suppress = false; }, 0);
    // 마지막 0.1초 동안의 속도(px/ms)로 관성
    var v = 0;
    if (samples.length > 1) {
      var a = samples[0], b = samples[samples.length - 1];
      if (performance.now() - b.t < 80 && b.t > a.t) v = (a.x - b.x) / (b.t - a.t);
    }
    samples = [];
    v = Math.max(-MAX_V, Math.min(MAX_V, v));
    if (Math.abs(v) < MIN_V * 5) { setMoving(false); return; }
    var last = performance.now();
    function step(now) {
      var dt = Math.min(48, now - last); last = now;
      var before = tr.scrollLeft;
      tr.scrollLeft = before + v * dt;
      v *= Math.pow(FRICTION, dt / 16);
      var atEdge = tr.scrollLeft === before; // 끝에 닿음
      if (Math.abs(v) < MIN_V || atEdge || !tr.isConnected) { raf = 0; setMoving(false); return; }
      raf = requestAnimationFrame(step);
    }
    raf = requestAnimationFrame(step);
  }
  tr.addEventListener('pointerdown', function (e) {
    stop();
    if (e.pointerType !== 'mouse' || e.button !== 0) return; // 터치·펜은 기본 스크롤
    if (tr.scrollWidth <= tr.clientWidth + 1) return;       // 넘칠 게 없으면 끌기 없음
    down = { id: e.pointerId, x: e.clientX, left: tr.scrollLeft };
    samples = [{ t: performance.now(), x: e.clientX }];
    window.addEventListener('pointermove', onMove, true);
    window.addEventListener('pointerup', onUp, true);
    window.addEventListener('pointercancel', onUp, true);
  });
  tr.addEventListener('click', function (e) { if (suppress) { e.stopPropagation(); e.preventDefault(); suppress = false; } }, true);
  tr.addEventListener('dragstart', function (e) { e.preventDefault(); }); // 표지 이미지 끌어가기 막기
  tr.addEventListener('wheel', stop, { passive: true });
}
// 책이 많으면(제한 없음) 처음 30권만 만들고, 줄을 오른쪽으로 넘길 때 30권씩 이어 붙인다
var CHUNK = 30;
function progressive(scroller, total, add) {
  var n = 0;
  function more() { var end = Math.min(total, n + CHUNK); for (; n < end; n++) add(n); }
  more();
  if (n >= total) return;
  scroller.addEventListener('scroll', function () {
    if (n < total && scroller.scrollLeft + scroller.clientWidth * 2.5 >= scroller.scrollWidth) more();
  }, { passive: true });
}
function track(books, group, wrap) {
  var tr = el('div', 'gnb__track');
  progressive(tr, books.length, function (i) { tr.appendChild(wrap ? wrap(books[i], i) : makeCard(books[i], group)); });
  dragScroll(tr);
  return tr;
}

// ====================================================================== 스타일 8종
// 각 함수는 {node, nav(dir)} 를 돌려준다. nav가 없으면 화살표를 그리지 않는다.
var STYLE_RENDERERS = {
  row: function (group) {
    var tr = track(group.books, group);
    return { node: tr, nav: function (d) { scrollBy(tr, d); } };
  },

  coverflow: function (group) {
    // 위젯 폭 전체를 쓴다: 가운데 표지를 크게(카드 폭의 1.35배 이상), 양옆은 남은 폭에 고르게 펼친다.
    // 책이 많아도 가운데 주변 VIS권씩만 DOM으로 만든다.
    var books = group.books;
    var VIS = 7;
    var box = el('div', 'gnb-cf');
    var stage = el('div', 'gnb-cf__stage');
    var lab = el('div', 'gnb-cf__label');
    box.appendChild(stage);
    box.appendChild(lab);
    var idx = Math.min(books.length - 1, Math.min(VIS - 2, Math.floor((books.length - 1) / 2)));
    if (cfIndex[group.key] !== undefined) {  // 자동 새로고침 뒤에도 보던 책 위치 유지
      var keepId = cfIndex[group.key];
      var found = books.findIndex(function (b) { return b.id === keepId; });
      if (found !== -1) idx = found;
    }
    var nodes = {};
    var W = 0, cw = 0, step = 0, first = 0;
    var dragged = false;

    function size() {
      W = box.clientWidth || shadowRoot.host.clientWidth || 1000;
      // 표지 크기는 3D 책·기본 줄과 같은 카드 폭(--book-card-width, 기본 160px)
      cw = Math.round(cardWidth());
      if (W < 640) cw = Math.round(Math.min(cw, W * 0.4));
      box.style.setProperty('--gnb-w', cw + 'px');
      box.style.height = Math.round(cw * 233 / 160 + 58) + 'px';
      first = cw * 0.68;
      var last = W / 2 - cw * 0.42;
      step = Math.max(cw * 0.2, Math.min(cw * 0.55, (last - first) / (VIS - 1)));
    }
    function node(i) {
      if (nodes[i]) return nodes[i];
      var b = books[i];
      var wrap = el('div', 'gnb-cf__item');
      wrap.appendChild(makeCard(b, group, {
        onClick: function (e) {
          if (dragged) { stop(e); return; }
          if (i === idx) openDetail(e, b); else { idx = i; layout(); }
        },
      }));
      stage.appendChild(wrap);
      nodes[i] = wrap;
      return wrap;
    }
    function layout() {
      var lo = Math.max(0, idx - VIS - 1), hi = Math.min(books.length - 1, idx + VIS + 1);
      Object.keys(nodes).forEach(function (k) {
        if (k < lo || k > hi) { nodes[k].remove(); delete nodes[k]; }
      });
      for (var i = lo; i <= hi; i++) {
        var it = node(i);
        var o = i - idx, ab = Math.abs(o), side = o === 0 ? 0 : (o > 0 ? 1 : -1);
        var x = side ? side * (first + (ab - 1) * step) : 0;
        it.style.transform = 'translateX(calc(-50% + ' + Math.round(x) + 'px)) translateZ(' + (o === 0 ? 20 : -70) + 'px) rotateY(' + (side * -45) + 'deg) scale(' + (o === 0 ? 1 : 0.88) + ')';
        it.style.zIndex = String(100 - ab);
        it.style.opacity = ab > VIS ? '0' : '1';
        it.style.pointerEvents = ab > VIS ? 'none' : '';
        it.style.filter = o === 0 ? 'none' : 'brightness(' + Math.max(0.4, 0.8 - ab * 0.06) + ')';
        it.classList.toggle('is-side', o !== 0);
      }
      lab.textContent = books[idx] ? label(books[idx]) + '  (' + (idx + 1) + ' / ' + books.length + ')' : '';
      if (books[idx]) cfIndex[group.key] = books[idx].id;
    }
    function move(stepN) { idx = Math.max(0, Math.min(books.length - 1, idx + stepN)); layout(); }

    var wheelLock = 0;
    box.addEventListener('wheel', function (e) {
      var d = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : 0;
      if (!d) return;
      e.preventDefault();
      var now = Date.now();
      if (now - wheelLock < 120) return;
      wheelLock = now;
      move(d > 0 ? 1 : -1);
    }, { passive: false });
    // 끌기: 끄는 동안 표지가 한 칸씩 따라 넘어가고, 빠르게 튕기고 놓으면 속도만큼 더 넘어간다
    var drag = null;
    function cfUnit() { return Math.max(40, Math.min(step || 60, 90)); }
    function cfEnd(e) {
      if (!drag || e.pointerId !== drag.id) return;
      var d = drag; drag = null;
      window.removeEventListener('pointermove', cfMove, true);
      window.removeEventListener('pointerup', cfEnd, true);
      window.removeEventListener('pointercancel', cfEnd, true);
      if (!d.moving) return;
      motion -= 1;
      box.classList.remove('is-dragging');
      dragged = true;
      setTimeout(function () { dragged = false; }, 0);
      if (e.type === 'pointercancel') return;
      var v = 0, a = d.samples[0], b = d.samples[d.samples.length - 1];
      if (d.samples.length > 1 && performance.now() - b.t < 80 && b.t > a.t) v = (a.x - b.x) / (b.t - a.t);
      var extra = Math.round(Math.max(-8, Math.min(8, v * 180 / cfUnit())));
      if (extra) move(extra);
    }
    function cfMove(e) {
      if (!drag || e.pointerId !== drag.id) return;
      var dx = e.clientX - drag.x;
      if (!drag.moving) {
        if (Math.abs(dx) < 8) return;
        drag.moving = true;
        motion += 1;
        box.classList.add('is-dragging');
        closeFloating();
        hidePreview();
      }
      if (e.cancelable) e.preventDefault();
      var t = performance.now();
      drag.samples.push({ t: t, x: e.clientX });
      while (drag.samples.length > 2 && t - drag.samples[0].t > 100) drag.samples.shift();
      var target = Math.max(0, Math.min(books.length - 1, drag.start + Math.round(-dx / cfUnit())));
      if (target !== idx) { idx = target; layout(); }
    }
    box.addEventListener('pointerdown', function (e) {
      if (e.button !== 0 || drag) return;
      dragged = false;
      drag = { id: e.pointerId, x: e.clientX, start: idx, moving: false, samples: [{ t: performance.now(), x: e.clientX }] };
      window.addEventListener('pointermove', cfMove, true);
      window.addEventListener('pointerup', cfEnd, true);
      window.addEventListener('pointercancel', cfEnd, true);
    });
    box.addEventListener('dragstart', function (e) { e.preventDefault(); });
    box.addEventListener('click', function (e) { if (dragged) { e.stopPropagation(); e.preventDefault(); } }, true);
    var lastW = 0;
    var ro = new ResizeObserver(function () {
      var w = box.clientWidth;
      if (w && Math.abs(w - lastW) > 4) { lastW = w; size(); layout(); }
    });
    ro.observe(box);
    cleanups.push(function () { ro.disconnect(); });
    size();
    layout();
    return { node: box, nav: function (d) { move(d === 'left' ? -1 : 1); } };
  },

  hero: function (group) {
    var books = group.books;
    var first = books[0];
    var wrap = el('div', 'gnb-hero');
    var main = el('div', 'gnb-hero__main');
    if (safeColor(group.color)) main.style.setProperty('--gnb-color', group.color);
    main.appendChild(makeCard(first, group, { noBadge: true }));
    var info = el('div', 'gnb-hero__info');
    if (first.badge && first.badge.label) {
      info.appendChild(el('span', 'gnb-hero__tag' + (first.badge.is_new ? '' : ' is-added'), first.badge.label));
    }
    info.appendChild(el('div', 'gnb-hero__meta', [relDay(first.created_at), (first.category || '').split(' · ')[0]].filter(Boolean).join(' · ')));
    info.appendChild(el('div', 'gnb-hero__name', label(first)));
    var btns = el('div', 'gnb-hero__btns');
    var r = el('button', 'gnb-btn gnb-btn--primary', dbType() === 'audiobook' ? '듣기' : '읽기');
    r.type = 'button';
    r.addEventListener('click', function (e) { openRead(e, first); });
    var d = el('button', 'gnb-btn', '상세');
    d.type = 'button';
    d.addEventListener('click', function (e) { stop(e); openDetail(e, first); });
    btns.appendChild(r);
    btns.appendChild(d);
    info.appendChild(btns);
    main.appendChild(info);
    wrap.appendChild(main);
    var tr = track(books.slice(1), group);
    wrap.appendChild(tr);
    return { node: wrap, nav: function (dir) { scrollBy(tr, dir); } };
  },

  shelf: function (group) {
    var wrap = el('div', 'gnb-shelf');
    if (safeColor(group.color)) wrap.style.setProperty('--gnb-color', group.color);
    var tr = track(group.books, group);
    wrap.appendChild(tr);
    wrap.appendChild(el('div', 'gnb-shelf__board'));
    return { node: wrap, nav: function (d) { scrollBy(tr, d); } };
  },

  rank: function (group) {
    var wrap = el('div', 'gnb-rank');
    var tr = track(group.books, group, function (b, i) {
      var item = el('div', 'gnb-rank__item');
      item.appendChild(el('span', 'gnb-rank__num', String(i + 1)));
      item.appendChild(makeCard(b, group));
      return item;
    });
    wrap.appendChild(tr);
    return { node: wrap, nav: function (d) { scrollBy(tr, d); } };
  },

  book3d: function (group) {
    var wrap = el('div', 'gnb-b3d');
    var tr = track(group.books, group, function (b) { return makeCard(b, group, { spine: true }); });
    wrap.appendChild(tr);
    wrap.appendChild(el('div', 'gnb-b3d__floor'));
    return { node: wrap, nav: function (d) { scrollBy(tr, d); } };
  },

  timeline: function (group) {
    var wrap = el('div', 'gnb-tl');
    var tr = el('div', 'gnb__track');
    var books = group.books;
    var names = books.map(function (b) { return bucketName(b.created_at); });
    var counts = {};
    names.forEach(function (n) { counts[n] = (counts[n] || 0) + 1; });
    var segName = null, cards = null;
    progressive(tr, books.length, function (i) {
      if (names[i] !== segName) {
        segName = names[i];
        var seg = el('div', 'gnb-tl__seg' + (segName === '오늘' ? ' is-today' : ''));
        var lab = el('div', 'gnb-tl__label');
        lab.appendChild(el('span', 'gnb-tl__dot'));
        lab.appendChild(el('span', null, segName + ' · ' + counts[segName] + '권'));
        seg.appendChild(lab);
        cards = el('div', 'gnb-tl__cards');
        seg.appendChild(cards);
        tr.appendChild(seg);
      }
      cards.appendChild(makeCard(books[i], group));
    });
    dragScroll(tr);
    wrap.appendChild(tr);
    return { node: wrap, nav: function (d) { scrollBy(tr, d); } };
  },

  bento: function (group) {
    var grid = el('div', 'gnb-bento');
    function layout() {
      var W = grid.clientWidth || shadowRoot.host.clientWidth || 900;
      var gap = 12;
      var s = Math.max(84, Math.min(120, cardWidth() * 0.66));
      var h = s * 233 / 160;
      var big = Math.round(((2 * h + gap) * 160) / 233);
      var fit = Math.max(1, Math.floor((W - big) / (s + gap)));
      var need = Math.max(1, Math.ceil((group.books.length - 1) / 2));
      var cols = Math.min(fit, need);
      // 책이 넉넉하면 남는 폭을 칸에 나눠 꽉 채우고, 모자라면 기본 크기로 왼쪽부터 채운다
      var colW = cols === fit ? (W - big - gap - (cols - 1) * gap) / cols : s;
      grid.style.gridTemplateColumns = big + 'px repeat(' + cols + ', ' + Math.floor(colW) + 'px)';
      grid.style.gridTemplateRows = 'repeat(2, ' + Math.round(colW * 233 / 160) + 'px)';
      grid.replaceChildren();
      group.books.slice(0, 1 + cols * 2).forEach(function (b, i) {
        var c = makeCard(b, group, { noBadge: i > 0 && !(b.badge && b.badge.is_new) });
        grid.appendChild(c);
      });
    }
    // 폭이 정해진 뒤 칸 수를 계산한다
    var lastW = 0;
    var ro = new ResizeObserver(function () {
      var w = grid.clientWidth;
      if (w && Math.abs(w - lastW) > 8) { lastW = w; layout(); }
    });
    ro.observe(grid);
    cleanups.push(function () { ro.disconnect(); });
    return { node: grid, nav: null };
  },
};

function dayDiff(created) {
  var s = String(created || '').replace(' ', 'T');
  var d = new Date(s);
  if (isNaN(d)) return 9999;
  var now = new Date();
  var a = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  var b = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  return Math.round((a - b) / 86400000);
}
function bucketName(created) {
  var n = dayDiff(created);
  if (n <= 0) return '오늘';
  if (n === 1) return '어제';
  if (n < 7) return '이번 주';
  if (n < 31) return '이번 달';
  return '이전';
}
function relDay(created) {
  var n = dayDiff(created);
  if (n <= 0) return '오늘 추가';
  if (n === 1) return '어제 추가';
  if (n < 9999) return n + '일 전 추가';
  return '';
}

// ====================================================================== 그룹 한 줄 (제목 + 본문)
// ---------- 줄 필터 칩 (마우스를 올리면 보임, 마우스 쓰는 화면에서만) ----------
function filtersOn() { return feature('filters'); }
function filterKey(group) { return 'filter.' + dbType() + '.' + group.key; }
function normFmt(b) { return String(b.file_format || '').trim().toUpperCase(); }
// 전체 + 그 줄에 있는 도서 종류(형식) 전부 - 한 가지뿐이어도 보여 준다 (권수는 표시하지 않음)
function filterOptions(group) {
  if (!filtersOn() || !isBookSession()) return null;
  var books = group.books || [];
  if (!books.length) return null;
  var cnt = {};
  books.forEach(function (b) { var f = normFmt(b); if (f) cnt[f] = (cnt[f] || 0) + 1; });
  var fmts = Object.keys(cnt).sort(function (a, b) { return (cnt[b] - cnt[a]) || (a < b ? -1 : 1); });
  if (!fmts.length) return null;
  return [{ v: 'all', l: '전체' }].concat(fmts.map(function (f) { return { v: 'fmt:' + f, l: f }; }));
}
function currentFilter(group, opts) {
  opts = opts || filterOptions(group);
  if (!opts) return 'all';
  var v = store(filterKey(group));
  return opts.some(function (o) { return o.v === v; }) ? v : 'all';
}
function filtered(group) {
  var f = currentFilter(group);
  if (f === 'all') return group;
  var books = (group.books || []).filter(function (b) {
    if (f === 'unread') return Number(b.is_read) !== 1;
    if (f.indexOf('fmt:') === 0) return normFmt(b) === f.slice(4);
    return true;
  });
  return Object.assign({}, group, { books: books, filtered: true });
}
function filterChips(group, onChange) {
  var opts = filterOptions(group);
  if (!opts || !onChange) return null;
  var cur = currentFilter(group, opts);
  var box = el('div', 'gnb__chips' + (cur !== 'all' ? ' is-active' : ''));
  box.setAttribute('role', 'group');
  box.setAttribute('aria-label', (group.group_name || '') + ' 필터');
  opts.forEach(function (o) {
    var b = el('button', 'gnb__chip' + (o.v === cur ? ' on' : ''), o.l);
    b.type = 'button';
    b.setAttribute('aria-pressed', o.v === cur ? 'true' : 'false');
    b.addEventListener('click', function (e) {
      stop(e);
      store(filterKey(group), o.v);
      Array.prototype.forEach.call(box.children, function (c) {
        var on = c === b;
        c.classList.toggle('on', on);
        c.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
      box.classList.toggle('is-active', o.v !== 'all');
      onChange();
    });
    box.appendChild(b);
  });
  return box;
}

function groupHeader(group, titleText, onFilter) {
  var head = el('div', 'gnb__head');
  var title = el('button', 'gnb__title');
  title.type = 'button';
  title.title = '카테고리로 이동';
  title.appendChild(icon(ICONS.squarePlus, 'gnb__icon'));
  title.appendChild(el('span', null, titleText || group.title || group.group_name || ''));
  if ((group.libraries || []).length > 1) title.appendChild(icon(ICONS.down, 'gnb__chev'));  // 목록이 있을 때만 ▾
  var libs = group.libraries || [];
  if (libs.length === 1) title.title = "'" + libs[0].name + "' 카테고리로 이동";
  if (!libs.length) { title.style.cursor = 'default'; title.title = ''; }
  title.addEventListener('click', function (e) {
    if (floating && floating.owner === title) { stop(e); closeFloating(); return; }
    openGroupMenu(e, group, title);
  });
  var left = el('div', 'gnb__head-left');
  left.appendChild(title);
  if (data.meta.allow_prefs) {
    var more = el('button', 'gnb__more');
    more.type = 'button';
    more.title = '표시 스타일 · 숨기기';
    more.setAttribute('aria-label', (group.group_name || '') + ' 표시 스타일 · 숨기기');
    more.setAttribute('aria-haspopup', 'menu');
    more.appendChild(icon(ICONS.more));
    more.addEventListener('click', function (e) {
      if (floating && floating.owner === more) { stop(e); closeFloating(); return; }
      openStyleMenu(e, group, more);
    });
    left.appendChild(more);
  }
  title.setAttribute('aria-haspopup', libs.length > 1 ? 'menu' : 'false');
  var chips = filterChips(group, onFilter);
  if (chips) left.appendChild(chips);
  head.appendChild(left);
  return head;
}
function attachNav(head, nav) {
  if (!nav) return;
  var box = el('div', 'gnb__nav');
  ['left', 'right'].forEach(function (dir) {
    var b = el('button', 'gnb__arrow');
    b.type = 'button';
    b.title = dir === 'left' ? t('common.prev', '이전') : t('common.next', '다음');
    b.appendChild(icon(dir === 'left' ? ICONS.left : ICONS.right));
    b.addEventListener('click', function (e) { stop(e); nav(dir); });
    box.appendChild(b);
  });
  head.appendChild(box);
}
function groupBody(group) {
  if (!group.books || !group.books.length) {
    return { node: el('div', 'gnb__none', group.filtered ? '조건에 맞는 책이 없습니다.' : '최근 추가된 도서가 없습니다.'), nav: null };
  }
  var fn = STYLE_RENDERERS[group.style] || STYLE_RENDERERS.row;
  try {
    return fn(group);
  } catch (err) {
    console.error('[group_new_books] 스타일 렌더 실패(' + group.style + '):', err);
    return STYLE_RENDERERS.row(group);
  }
}
function groupSection(group, lazy) {
  var sec = el('section', 'gnb__row');
  sec.dataset.key = group.key;
  var bodyNode = null;
  var head = groupHeader(group, null, function () {  // 필터를 바꾸면 본문만 다시 그린다
    if (!bodyNode) return;
    hidePreview();
    var old = head.querySelector('.gnb__nav');
    if (old) old.remove();
    var nb = groupBody(filtered(group));
    attachNav(head, nb.nav);
    sec.replaceChild(nb.node, bodyNode);
    bodyNode = nb.node;
  });
  sec.appendChild(head);
  var fill = function () {
    var body = groupBody(filtered(group));
    attachNav(head, body.nav);
    sec.appendChild(body.node);
    bodyNode = body.node;
    var x = restoreView && restoreView.scroll[group.key];
    if (x) {
      var tr = body.node.classList && body.node.classList.contains('gnb__track') ? body.node : body.node.querySelector('.gnb__track');
      // 화면에 붙은 뒤에야 스크롤 값이 먹는다 - 다음 프레임에 되돌린다
      if (tr) requestAnimationFrame(function () {
        tr.style.scrollBehavior = 'auto';
        tr.dispatchEvent(new Event('scroll'));   // 30권씩 붙이는 줄이면 먼저 충분히 붙인다
        tr.scrollLeft = x;
        tr.dispatchEvent(new Event('scroll'));
        tr.scrollLeft = x;
        tr.style.scrollBehavior = '';
      });
    }
  };
  if (!lazy) { fill(); return sec; }
  // 항목 5: 화면 가까이 올 때 그 줄의 카드/표지를 만든다
  var ph = el('div', 'gnb__placeholder');
  sec.appendChild(ph);
  var io = new IntersectionObserver(function (entries) {
    if (!entries.some(function (en) { return en.isIntersecting; })) return;
    io.disconnect();
    ph.remove();
    fill();
  }, { rootMargin: '400px 0px' });
  io.observe(sec);
  cleanups.push(function () { io.disconnect(); });
  return sec;
}

// ====================================================================== 배치 3종
function renderRows(groups) {
  // 첫 화면은 아래쪽 줄을 늦게 만들고, 자동 새로고침 때는 깜빡임 없이 바로 만든다
  groups.forEach(function (g, i) { root.appendChild(groupSection(g, !restoreView && i >= 2)); });
}
function renderTabs(groups) {
  var key = 'tab.' + dbType();
  var cur = store(key);
  var current = groups.find(function (g) { return g.key === cur; }) || groups[0];
  var sec = el('section', 'gnb__row');
  var bodyBox = el('div');
  var tabs = el('div', 'gnb-tabs');
  var headHolder = el('div');
  function show(g) {
    current = g;
    store(key, g.key);
    Array.prototype.forEach.call(tabs.children, function (b) { b.classList.toggle('on', b.dataset.key === g.key); });
    var head = groupHeader(g, null, function () { hidePreview(); show(g); });
    var body = groupBody(filtered(g));
    attachNav(head, body.nav);
    headHolder.replaceChildren(head);
    bodyBox.replaceChildren(body.node);
  }
  groups.forEach(function (g) {
    var b = el('button', 'gnb-tab');
    b.type = 'button';
    b.dataset.key = g.key;
    b.appendChild(el('span', null, g.group_name));
    b.appendChild(el('span', 'gnb-tab__n', String((g.books || []).length)));
    b.addEventListener('click', function () { show(g); });
    tabs.appendChild(b);
  });
  sec.appendChild(headHolder);
  sec.appendChild(tabs);
  sec.appendChild(bodyBox);
  root.appendChild(sec);
  show(current);
}
function renderCards(groups) {
  var key = 'open.' + dbType();
  var openKey = store(key);
  var grid = el('div', 'gnb-gcards');
  var expanded = el('div', 'gnb-expanded');
  var btns = [];
  function toggle(g, btn) {
    var isOpen = btn.classList.contains('on');
    btns.forEach(function (b) { b.classList.remove('on'); });
    expanded.replaceChildren();
    if (isOpen) { store(key, ''); return; }
    btn.classList.add('on');
    store(key, g.key);
    expanded.appendChild(groupSection(g, false));
  }
  groups.forEach(function (g) {
    var b = el('button', 'gnb-gcard');
    b.type = 'button';
    b.dataset.key = g.key;
    if (safeColor(g.color)) b.style.setProperty('--gnb-color', g.color);
    var stack = el('div', 'gnb-gcard__stack');
    (g.books || []).slice(0, 3).reverse().forEach(function (bk, i, arr) {
      var j = arr.length - 1 - i;
      var img = el('img');
      img.loading = 'lazy';
      img.alt = '';
      img.src = coverSrc(bk);
      img.onerror = function () { img.onerror = null; img.src = fallbackCover(bk); };
      img.style.left = (j * 15) + 'px';
      img.style.top = (j * 5) + 'px';
      img.style.transform = 'rotate(' + ((j - 1) * 6) + 'deg)';
      stack.appendChild(img);
    });
    var txt = el('div');
    txt.appendChild(el('div', 'gnb-gcard__bar'));
    txt.appendChild(el('div', 'gnb-gcard__name', g.group_name));
    var n = (g.books || []).length;
    var newest = n ? relDay(g.books[0].created_at) : '';
    txt.appendChild(el('div', 'gnb-gcard__sub', n ? ('새 책 ' + n + '권' + (newest ? ' · ' + newest : '')) : '최근 추가 없음'));
    b.appendChild(stack);
    b.appendChild(txt);
    b.addEventListener('click', function () { toggle(g, b); });
    b.addEventListener('contextmenu', function (e) { openStyleMenu(e, g, b); });
    btns.push(b);
    grid.appendChild(b);
    if (g.key === openKey) setTimeout(function () { toggle(g, b); }, 0);
  });
  var sec = el('section', 'gnb__row');
  var head = el('div', 'gnb__head');
  var title = el('div', 'gnb__title');
  title.style.cursor = 'default';
  title.appendChild(icon(ICONS.squarePlus, 'gnb__icon'));
  title.appendChild(el('span', null, '그룹별 신규 추가 도서'));
  head.appendChild(title);
  sec.appendChild(head);
  sec.appendChild(grid);
  sec.appendChild(expanded);
  root.appendChild(sec);
}

// ====================================================================== 내 홈 설정 (항목 2)
function renderFooter() {
  if (!data.meta.allow_prefs) return;
  var foot = el('div', 'gnb__foot');
  var btn = el('button', 'gnb__foot-btn');
  btn.type = 'button';
  btn.appendChild(icon(ICONS.sliders));
  var hiddenN = ((data.meta.prefs || {}).hidden || []).length;
  btn.appendChild(el('span', null, '내 홈 설정' + (hiddenN ? ' · 숨긴 그룹 ' + hiddenN + '개' : '')));
  var panelBox = el('div');
  btn.addEventListener('click', function () {
    if (panelBox.firstChild) { panelBox.replaceChildren(); return; }
    panelBox.appendChild(buildPrefsPanel(function () { panelBox.replaceChildren(); }));
  });
  foot.appendChild(btn);
  root.appendChild(foot);
  root.appendChild(panelBox);
}
function buildPrefsPanel(close) {
  var meta = data.meta;
  var prefs = currentPrefs();
  var hidden = new Set(prefs.hidden || []);
  var styles = Object.assign({}, prefs.styles || {});
  var avail = (meta.available || []).slice();
  var order = (prefs.order || []).filter(function (k) { return avail.some(function (a) { return a.key === k; }); });
  avail.forEach(function (a) { if (order.indexOf(a.key) === -1) order.push(a.key); });
  var byKey = {};
  avail.forEach(function (a) { byKey[a.key] = a; });

  var panel = el('div', 'gnb-prefs');
  panel.appendChild(el('h4', null, '내 홈 설정'));
  panel.appendChild(el('p', null, '내 계정의 홈 화면에만 적용됩니다. 관리자가 켜 둔 그룹 안에서 고를 수 있어요.'));
  var list = el('div', 'gnb-prefs__list');
  panel.appendChild(list);

  function styleSelect(key) {
    var sel = el('select');
    sel.setAttribute('aria-label', '표시 스타일');
    var def = el('option', null, '기본 (' + ((meta.styles || {})[byKey[key].style] || byKey[key].style) + ')');
    def.value = '';
    sel.appendChild(def);
    Object.keys(meta.styles || {}).forEach(function (k) {
      var o = el('option', null, meta.styles[k]);
      o.value = k;
      sel.appendChild(o);
    });
    sel.value = styles[key] || '';
    sel.addEventListener('change', function () { if (sel.value) styles[key] = sel.value; else delete styles[key]; });
    return sel;
  }
  function draw() {
    list.replaceChildren();
    order.forEach(function (key, i) {
      var a = byKey[key];
      var row = el('div', 'gnb-prefs__item' + (hidden.has(key) ? ' is-off' : ''));
      var cb = el('input');
      cb.type = 'checkbox';
      cb.checked = !hidden.has(key);
      cb.setAttribute('aria-label', a.name + ' 표시');
      cb.addEventListener('change', function () { if (cb.checked) hidden.delete(key); else hidden.add(key); row.classList.toggle('is-off', !cb.checked); });
      row.appendChild(cb);
      row.appendChild(el('span', 'gnb-prefs__name', a.name));
      row.appendChild(styleSelect(key));
      var mv = el('div', 'gnb-prefs__move');
      [['▲', -1], ['▼', 1]].forEach(function (m) {
        var b = el('button', null, m[0]);
        b.type = 'button';
        b.title = m[1] < 0 ? '위로' : '아래로';
        b.disabled = (m[1] < 0 && i === 0) || (m[1] > 0 && i === order.length - 1);
        b.addEventListener('click', function () {
          var j = i + m[1];
          var tmp = order[i]; order[i] = order[j]; order[j] = tmp;
          draw();
        });
        mv.appendChild(b);
      });
      row.appendChild(mv);
      list.appendChild(row);
    });
  }
  draw();

  var row = el('div', 'gnb-prefs__row');
  var lay = el('label');
  lay.appendChild(el('span', null, '배치'));
  var laySel = el('select');
  var o0 = el('option', null, '기본 (관리자 설정)');
  o0.value = '';
  laySel.appendChild(o0);
  Object.keys(meta.layouts || {}).forEach(function (k) {
    var o = el('option', null, meta.layouts[k]);
    o.value = k;
    laySel.appendChild(o);
  });
  laySel.value = prefs.layout || '';
  lay.appendChild(laySel);
  row.appendChild(lay);
  var ord = el('label');
  ord.appendChild(el('span', null, '줄 순서'));
  var ordSel = el('select');
  var q0 = el('option', null, '기본 (관리자 설정)');
  q0.value = '';
  ordSel.appendChild(q0);
  Object.keys(meta.row_orders || {}).forEach(function (k) {
    var o = el('option', null, meta.row_orders[k]);
    o.value = k;
    ordSel.appendChild(o);
  });
  ordSel.value = prefs.row_order || '';
  ord.appendChild(ordSel);
  row.appendChild(ord);
  if (isBookSession()) {
    var hr = el('label');
    var hcb = el('input');
    hcb.type = 'checkbox';
    hcb.checked = !!meta.hide_read;
    hr.appendChild(hcb);
    hr.appendChild(el('span', null, '다 읽은 책 숨기기'));
    row.appendChild(hr);
  }
  panel.appendChild(row);

  var btns = el('div', 'gnb-prefs__btns');
  var msg = el('span', 'gnb-prefs__msg');
  var reset = el('button', 'gnb-btn', '초기화');
  reset.type = 'button';
  reset.addEventListener('click', function () {
    msg.textContent = '초기화하는 중…';
    rpc('gnb.prefs.reset', {}).then(refresh).catch(function (err) { msg.textContent = err.message; });
  });
  var cancel = el('button', 'gnb-btn', '닫기');
  cancel.type = 'button';
  cancel.addEventListener('click', close);
  var save = el('button', 'gnb-btn gnb-btn--primary', '저장');
  save.type = 'button';
  save.addEventListener('click', function () {
    var next = { hidden: Array.from(hidden), order: order.slice(), styles: styles };
    if (laySel.value) next.layout = laySel.value;
    if (ordSel.value) next.row_order = ordSel.value;
    if (hcb) next.hide_read = hcb.checked;
    msg.textContent = '저장하는 중…';
    savePrefs(next);
  });
  btns.appendChild(msg);
  btns.appendChild(reset);
  btns.appendChild(cancel);
  btns.appendChild(save);
  panel.appendChild(btns);
  return panel;
}

// ====================================================================== 요약 바 (맨 위)
function focusGroup(key) {
  var sel = '[data-key="' + (window.CSS && CSS.escape ? CSS.escape(key) : String(key).replace(/["\\]/g, '')) + '"]';
  if (data.meta.layout === 'tabs') {
    var tab = root.querySelector('.gnb-tab' + sel);
    if (tab) { tab.click(); tab.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); }
    return;
  }
  if (data.meta.layout === 'cards') {
    var card = root.querySelector('.gnb-gcard' + sel);
    if (card && !card.classList.contains('on')) card.click();
    if (card) card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    return;
  }
  var sec = root.querySelector('section.gnb__row' + sel);
  if (!sec) { toast('이 그룹은 지금 홈에 보이지 않습니다.', 'info'); return; }
  sec.scrollIntoView({ behavior: 'smooth', block: 'start' });
  sec.classList.remove('is-flash');
  void sec.offsetWidth;
  sec.classList.add('is-flash');
}
// 들어올 때마다(새로고침·재접속) 24시간 ↔ 7일 기준을 번갈아 보여 준다. 자동 새로고침 때는 그대로.
var sumBasis = (function () {
  var next = store('sum.basis') === '24h' ? '7d' : '24h';
  store('sum.basis', next);
  return next;
})();
function renderSummary(holder) {
  var sm = data.meta.summary;
  if (!feature('summary') || !sm || !(Number(sm.d7) > 0)) return;
  var basis = (sumBasis === '24h' && Number(sm.h24) > 0) ? '24h' : '7d';
  var bar = el('div', 'gnb-sum');
  bar.setAttribute('role', 'region');
  bar.setAttribute('aria-label', '최근 추가 요약');
  bar.appendChild(icon(ICONS.sparkles, 'gnb-sum__icon'));
  var plus = sm.capped ? '+' : '';
  var txt = el('div', 'gnb-sum__txt');
  [['24h', '24시간 ' + fmtN(sm.h24) + plus + '권'], ['7d', '7일 ' + fmtN(sm.d7) + plus + '권']].forEach(function (it, i) {
    if (i) txt.appendChild(el('span', 'gnb-sum__dot', '·'));
    var b = el('button', 'gnb-sum__basis' + (basis === it[0] ? ' on' : ''), it[1]);
    b.type = 'button';
    b.setAttribute('aria-pressed', basis === it[0] ? 'true' : 'false');
    b.title = it[0] === '24h' ? '그룹별 숫자를 최근 24시간 기준으로' : '그룹별 숫자를 최근 7일 기준으로';
    if (it[0] === '24h' && !(Number(sm.h24) > 0)) b.disabled = true;
    b.addEventListener('click', function () {
      if (basis === it[0]) return;
      sumBasis = it[0];
      store('sum.basis', it[0]);
      var fresh = el('div');
      renderSummary(fresh);
      if (fresh.firstChild) bar.replaceWith(fresh.firstChild);
    });
    txt.appendChild(b);
  });
  bar.appendChild(txt);
  var use24 = basis === '24h';
  var units = (sm.units || []).filter(function (u) { return Number(use24 ? u.h24 : u.d7) > 0; });
  units.sort(function (x, y) {
    return use24 ? ((Number(y.h24) - Number(x.h24)) || (Number(y.d7) - Number(x.d7)))
                 : ((Number(y.d7) - Number(x.d7)) || (Number(y.h24) - Number(x.h24)));
  });
  if (units.length) {
    var chips = el('div', 'gnb-sum__chips');
    units.forEach(function (u) {
      var b = el('button', 'gnb-sum__chip');
      b.type = 'button';
      b.appendChild(el('span', null, u.name));
      b.appendChild(el('span', 'gnb-sum__n', '+' + fmtN(use24 ? u.h24 : u.d7)));
      b.title = u.name + ' 줄로 이동 (' + (use24 ? '24시간' : '7일') + ' 안에 추가)';
      b.addEventListener('click', function () { focusGroup(u.key); });
      chips.appendChild(b);
    });
    bar.appendChild(chips);
  }
  (holder || root).appendChild(bar);
}

// ====================================================================== 오늘의 한 권
function pickCandidates() {
  var seen = {}, out = [];
  data.groups.forEach(function (g) {
    (g.books || []).forEach(function (b) {
      if (b.id === null || b.id === undefined || seen[b.id] || Number(b.is_read) === 1) return;
      seen[b.id] = 1;
      out.push({ book: b, group: g });
    });
  });
  var seed = String(data.meta.pick_seed || '');
  out.forEach(function (c) { c.score = hashStr(seed + ':' + c.book.id); });
  out.sort(function (x, y) { return (x.score - y.score) || (x.book.id - y.book.id); });
  return out;
}
// 들어올 때마다(새로고침·재접속) 다른 책. 자동 새로고침 때는 그대로, '다른 책'은 다음 후보로.
var pickStart = Math.floor(Math.random() * 1e9);
var pickOff = 0;
var pickLast = store('pick.last.' + (items && items[0] && items[0].db_type || 'general'));
function renderPick(holder) {
  if (!feature('pick') || !data.meta.pick_seed) return;
  var day = String(data.meta.pick_day || '');
  if (store('pick.hide.' + dbType()) === day) return;
  var list = pickCandidates();
  if (!list.length) return;
  var idx = (pickStart + pickOff) % list.length;
  if (list.length > 1 && pickOff === 0 && String(list[idx].book.id) === String(pickLast)) {
    pickOff = 1;  // 바로 전에 본 책이면 다음 후보로
    idx = (pickStart + pickOff) % list.length;
  }
  var c = list[idx];
  store('pick.last.' + dbType(), String(c.book.id));
  var book = c.book, group = c.group;

  var sec = el('section', 'gnb-pick');
  sec.setAttribute('aria-label', '오늘의 한 권');
  var cover = el('button', 'gnb-pick__cover');
  cover.type = 'button';
  cover.title = '상세 보기';
  var img = el('img');
  img.alt = label(book);
  img.decoding = 'async';
  img.src = coverSrc(book);
  img.onerror = function () { img.onerror = null; img.src = fallbackCover(book); };
  cover.appendChild(img);
  cover.addEventListener('click', function (e) { openDetail(e, book); });
  sec.appendChild(cover);

  var body = el('div', 'gnb-pick__body');
  var kick = el('div', 'gnb-pick__kicker');
  kick.appendChild(icon(ICONS.sparkles, 'gnb-pick__spark'));
  kick.appendChild(el('span', null, '오늘의 한 권'));
  var where = [book.category || group.group_name || '', relDay(book.created_at)].filter(Boolean).join(' · ');
  if (where) kick.appendChild(el('span', 'gnb-pick__where', where));
  body.appendChild(kick);
  body.appendChild(el('h3', 'gnb-pick__title', label(book)));
  var facts = bookFacts(book, group);
  var rs = readState(book);
  if (rs) facts.push(rs);
  if (facts.length) body.appendChild(el('div', 'gnb-pick__facts', facts.join(' · ')));
  var who = el('div', 'gnb-pick__who');
  var sum = el('p', 'gnb-pick__sum');
  body.appendChild(who);
  body.appendChild(sum);

  var acts = el('div', 'gnb-pick__acts');
  var readBtn = el('button', 'gnb-pick__btn is-primary');
  readBtn.type = 'button';
  readBtn.appendChild(icon(ICONS.bookOpen));
  readBtn.appendChild(el('span', null, isBookSession() ? '읽기' : '재생'));
  readBtn.addEventListener('click', function (e) { openRead(e, book); });
  var detBtn = el('button', 'gnb-pick__btn', '상세');
  detBtn.type = 'button';
  detBtn.addEventListener('click', function (e) { openDetail(e, book); });
  acts.appendChild(readBtn);
  acts.appendChild(detBtn);
  if (list.length > 1) {
    var other = el('button', 'gnb-pick__btn');
    other.type = 'button';
    other.appendChild(icon(ICONS.shuffle));
    other.appendChild(el('span', null, '다른 책'));
    other.addEventListener('click', function () {
      pickOff += 1;
      var fresh = el('div');
      renderPick(fresh);
      if (fresh.firstChild) sec.replaceWith(fresh.firstChild); else sec.remove();
    });
    acts.appendChild(other);
  }
  body.appendChild(acts);
  sec.appendChild(body);

  var close = el('button', 'gnb-pick__close');
  close.type = 'button';
  close.title = '오늘은 숨기기';
  close.setAttribute('aria-label', '오늘의 한 권 오늘은 숨기기');
  close.appendChild(icon(ICONS.x));
  close.addEventListener('click', function () { store('pick.hide.' + dbType(), day); sec.remove(); });
  sec.appendChild(close);
  sec.addEventListener('contextmenu', function (e) { openCardMenu(e, book, group); });
  (holder || root).appendChild(sec);

  if (isBookSession()) {
    fetchPreview(book).then(function (info) {
      if (!sec.isConnected && !holder) return;
      var line = info ? [info.author, info.publisher, info.genre].filter(Boolean).join(' · ') : '';
      if (line) who.textContent = line; else who.remove();
      if (info && info.summary) sum.textContent = info.summary; else sum.remove();
    });
  } else { who.remove(); sum.remove(); }
}

// ====================================================================== 렌더
function load(list) {
  var arr = Array.isArray(list) ? list : [];
  data.meta = arr.find(function (x) { return x && x.type === 'meta'; }) || {};
  data.groups = arr.filter(function (x) { return x && (x.type === 'group' || (!x.type && Array.isArray(x.books))); })
    .map(function (g) { g.books = Array.isArray(g.books) ? g.books : []; g.key = String(g.key || g.group_name || ''); return g; });
}
// 줄 순서 '최근 추가 순': 줄마다 가장 최근에 들어온 책 시각으로 정렬 (새 책 없는 줄은 뒤, 같으면 원래 순서).
// 화면을 연 동안 자동 새로고침으로 줄이 뒤바뀌면 보던 위치가 흔들리므로, 순서는 들어올 때(새로고침·재접속) 정하고 유지한다.
var frozenOrder = null;
function latestAt(g) {
  var best = '';
  (g.books || []).forEach(function (b) { var t = String(b.created_at || ''); if (t > best) best = t; });
  return best;
}
function orderedGroups(groups) {
  if (data.meta.row_order !== 'recent') { frozenOrder = null; return groups; }
  if (!frozenOrder) {
    frozenOrder = groups.map(function (g, i) { return { key: g.key, t: latestAt(g), i: i }; })
      .sort(function (a, b) { return a.t === b.t ? a.i - b.i : (a.t < b.t ? 1 : -1); })
      .map(function (x) { return x.key; });
  }
  var pos = {};
  frozenOrder.forEach(function (k, i) { pos[k] = i; });
  return groups.map(function (g, i) { return { g: g, p: pos[g.key] !== undefined ? pos[g.key] : frozenOrder.length + i }; })
    .sort(function (a, b) { return a.p - b.p; }).map(function (x) { return x.g; });
}
var restoreView = null;
function render(keep) {
  restoreView = keep || null;
  closeFloating();
  cleanups.forEach(function (fn) { try { fn(); } catch (e) { /* 무시 */ } });
  cleanups = [];
  favButtons = [];
  hidePreview();
  root.replaceChildren();
  var groups = orderedGroups(data.groups);
  renderSummary();
  if (groups.length) renderPick();
  if (!groups.length) {
    root.appendChild(el('div', 'gnb__empty', '표시할 그룹별 신규 도서가 없습니다.'));
  } else if (data.meta.layout === 'tabs') {
    renderTabs(groups);
  } else if (data.meta.layout === 'cards') {
    renderCards(groups);
  } else {
    renderRows(groups);
  }
  renderFooter();
}

load(items);
render();
schedule();
