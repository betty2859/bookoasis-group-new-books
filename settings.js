// function(window, pluginId, root, config) 본문으로 실행된다 (static/js/settings/plugins.js).
// 저장은 코어 "설정 저장" 버튼이 root 안의 name 있는 input/select를 모아서 한다 -
// 목록의 체크박스/셀렉트에는 name을 주지 않고, 결과를 숨은 GROUP_LAYOUT / CATEGORY_EXCLUDE(JSON)에만 담는다.
// 코어는 설정을 "지금 보고 있는 세션" DB에 저장하므로, 그 세션의 그룹·카테고리·설정을 서버에서 다시 읽어 온다.
var STYLE_FALLBACK = { row: '기본 줄', coverflow: '커버플로우', hero: '히어로 + 줄', shelf: '책장 선반', rank: '순위형', book3d: '3D 책', timeline: '날짜별 타임라인', bento: '모자이크' };
var SESSION_LABEL = { general: '일반 도서', adult: '성인 도서', audiobook: '오디오북', video: '영상' };
var UNGROUPED = '__ungrouped__';
var session = window.currentLibraryType || 'general';
var box = root.querySelector('[data-role="gnbs-groups"]');
var jsonInput = root.querySelector('[data-role="gnbs-layout-json"]');
var excludeInput = root.querySelector('[data-role="gnbs-exclude-json"]');
var sessionEl = root.querySelector('[data-role="gnbs-session"]');
var defaultSel = root.querySelector('[data-role="gnbs-default-style"]');
var styles = STYLE_FALLBACK;
var units = {};          // key -> {key, name, color, kind, parent, categories}
var rows = [];           // 홈에 줄로 나오는 후보 (순서대로): {key, show, style}
var excluded = new Set(); // 그룹 줄 / 미분류(묶음) 줄에서 뺀 카테고리 id
var expanded = new Set();

function el(tag, cls, text) {
  var n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = text;
  return n;
}
function setVal(name, value) {
  var input = root.querySelector('[name="' + name + '"]');
  if (!input || value === undefined || value === null) return;
  if (input.type === 'checkbox') input.checked = value === true || value === 1 || value === '1' || value === 'true';
  else input.value = value;
}
function fillStyleOptions(sel, withDefault) {
  sel.replaceChildren();
  if (withDefault) {
    var o = el('option', null, '기본 스타일');
    o.value = '';
    sel.appendChild(o);
  }
  Object.keys(styles).forEach(function (k) {
    var op = el('option', null, styles[k]);
    op.value = k;
    sel.appendChild(op);
  });
}
function catId(key) { return String(key).slice(2); }
function childrenOf(parentKey) {   // 그룹(또는 미분류 묶음)에 속한 카테고리
  return Object.keys(units).map(function (k) { return units[k]; }).filter(function (u) {
    if (u.kind !== 'category') return false;
    return parentKey === UNGROUPED ? !u.parent : u.parent === parentKey;
  });
}
function rowIndex(key) {
  for (var i = 0; i < rows.length; i++) if (rows[i].key === key) return i;
  return -1;
}
function sync() {
  jsonInput.value = JSON.stringify(rows.map(function (r) {
    var item = { key: r.key, show: !!r.show };
    if (r.style) item.style = r.style;
    return item;
  }));
  excludeInput.value = JSON.stringify(Array.from(excluded));
}
function move(from, to) {
  if (to < 0 || to >= rows.length || from === to) return;
  var item = rows.splice(from, 1)[0];
  rows.splice(to, 0, item);
  draw();
}
// 그룹 안 카테고리를 '따로 한 줄'로 켜고 끈다 (켜면 그 그룹 바로 아래에 줄이 생긴다)
function setSeparate(cat, on) {
  var idx = rowIndex(cat.key);
  if (on && idx === -1) {
    var at = rowIndex(cat.parent || UNGROUPED);
    // 같은 그룹에서 이미 따로 꺼낸 카테고리들 뒤에 넣는다
    var pos = at === -1 ? rows.length : at + 1;
    while (pos < rows.length && units[rows[pos].key] && units[rows[pos].key].parent === cat.parent && units[rows[pos].key].kind === 'category' && cat.parent) pos++;
    rows.splice(pos, 0, { key: cat.key, show: true, style: '' });
  } else if (!on && idx !== -1) {
    if (cat.parent) rows.splice(idx, 1);   // 그룹 안 카테고리는 목록에서 뺀다
    else rows[idx].show = false;          // 그룹 없는 카테고리는 숨김으로
  } else if (on && idx !== -1) {
    rows[idx].show = true;
  }
  draw();
}

var dragFrom = null;
function drawSubList(parentKey) {
  var list = el('div', 'gnbs__sub');
  var cats = childrenOf(parentKey);
  if (!cats.length) {
    list.appendChild(el('div', 'gnbs__subempty', parentKey === UNGROUPED ? '그룹에 속하지 않은 카테고리가 없습니다.' : '이 그룹에 카테고리가 없습니다.'));
    return list;
  }
  var head = el('div', 'gnbs__subhead');
  head.appendChild(el('span', null, '카테고리'));
  head.appendChild(el('span', null, parentKey === UNGROUPED ? '묶음 줄에 포함' : '그룹 줄에 포함'));
  head.appendChild(el('span', null, '따로 한 줄'));
  list.appendChild(head);
  cats.forEach(function (c) {
    var line = el('div', 'gnbs__subrow');
    var idx = rowIndex(c.key);
    var separate = idx !== -1 && rows[idx].show;
    var inGroup = !excluded.has(catId(c.key));
    if (!inGroup && !separate) line.classList.add('is-hidden');
    var nm = el('span', 'gnbs__subname', c.name);
    if (!inGroup && !separate) nm.appendChild(el('small', null, '숨김'));
    line.appendChild(nm);

    var a = el('input');
    a.type = 'checkbox';
    a.checked = inGroup;
    a.setAttribute('aria-label', c.name + ' ' + (parentKey === UNGROUPED ? '묶음' : '그룹') + ' 줄에 포함');
    a.addEventListener('change', function () { if (a.checked) excluded.delete(catId(c.key)); else excluded.add(catId(c.key)); draw(); });
    line.appendChild(a);

    var b = el('input');
    b.type = 'checkbox';
    b.checked = separate;
    b.setAttribute('aria-label', c.name + ' 따로 한 줄로 표시');
    b.addEventListener('change', function () { setSeparate(c, b.checked); });
    line.appendChild(b);
    list.appendChild(line);
  });
  var tools = el('div', 'gnbs__subtools');
  [['모두 포함', function () { cats.forEach(function (c) { excluded.delete(catId(c.key)); }); }],
   ['모두 빼기', function () { cats.forEach(function (c) { excluded.add(catId(c.key)); }); }]].forEach(function (t) {
    var btn = el('button', null, t[0]);
    btn.type = 'button';
    btn.addEventListener('click', function () { t[1](); draw(); });
    tools.appendChild(btn);
  });
  list.appendChild(tools);
  return list;
}
function draw() {
  box.replaceChildren();
  rows.forEach(function (r, i) {
    var u = units[r.key] || { name: r.key, kind: 'group' };
    var row = el('div', 'gnbs__g' + (r.show ? '' : ' is-off') + (u.parent ? ' is-child' : ''));
    row.draggable = true;
    row.addEventListener('dragstart', function (e) { dragFrom = i; row.classList.add('is-dragging'); e.dataTransfer.effectAllowed = 'move'; try { e.dataTransfer.setData('text/plain', String(i)); } catch (x) { /* 무시 */ } });
    row.addEventListener('dragend', function () { row.classList.remove('is-dragging'); dragFrom = null; });
    row.addEventListener('dragover', function (e) { e.preventDefault(); row.classList.add('is-over'); });
    row.addEventListener('dragleave', function () { row.classList.remove('is-over'); });
    row.addEventListener('drop', function (e) { e.preventDefault(); row.classList.remove('is-over'); if (dragFrom !== null) move(dragFrom, i); });

    row.appendChild(el('span', 'gnbs__handle', '⋮⋮'));
    var cb = el('input');
    cb.type = 'checkbox';
    cb.checked = !!r.show;
    cb.setAttribute('aria-label', u.name + ' 표시');
    cb.addEventListener('change', function () {
      if (u.parent && !cb.checked) { setSeparate(u, false); return; }
      r.show = cb.checked; row.classList.toggle('is-off', !cb.checked); sync();
    });
    row.appendChild(cb);

    var name = el('span', 'gnbs__gname');
    var dot = el('span', 'gnbs__dot');
    if (/^#[0-9a-f]{3,8}$/i.test(String(u.color || ''))) dot.style.background = u.color;
    name.appendChild(dot);
    name.appendChild(el('span', 'gnbs__tag gnbs__tag--' + (u.kind || 'group'),
      u.kind === 'category' ? '카테고리' : (u.kind === 'ungrouped' ? '묶음' : '그룹')));
    if (u.parent && units[u.parent]) name.appendChild(el('span', 'gnbs__parent', units[u.parent].name + ' › '));
    name.appendChild(document.createTextNode(u.name));
    if (u.kind === 'group' || u.kind === 'ungrouped') {
      var cats = childrenOf(r.key);
      var hiddenN = cats.filter(function (c) { return excluded.has(catId(c.key)); }).length;
      var exp = el('button', 'gnbs__expand', '카테고리 ' + cats.length + '개' + (hiddenN ? ' · 뺀 ' + hiddenN + '개' : '') + (expanded.has(r.key) ? ' ▴' : ' ▾'));
      exp.type = 'button';
      exp.title = '카테고리별로 포함/숨김/따로 표시';
      exp.addEventListener('click', function () { if (expanded.has(r.key)) expanded.delete(r.key); else expanded.add(r.key); draw(); });
      name.appendChild(exp);
    }
    row.appendChild(name);

    var sel = el('select');
    sel.setAttribute('aria-label', u.name + ' 스타일');
    fillStyleOptions(sel, true);
    sel.value = r.style || '';
    sel.addEventListener('change', function () { r.style = sel.value; sync(); });
    row.appendChild(sel);

    var mv = el('div', 'gnbs__move');
    [['▲', -1], ['▼', 1]].forEach(function (m) {
      var b = el('button', null, m[0]);
      b.type = 'button';
      b.title = m[1] < 0 ? '위로' : '아래로';
      b.disabled = (m[1] < 0 && i === 0) || (m[1] > 0 && i === rows.length - 1);
      b.addEventListener('click', function () { move(i, i + m[1]); });
      mv.appendChild(b);
    });
    row.appendChild(mv);
    box.appendChild(row);
    if ((u.kind === 'group' || u.kind === 'ungrouped') && expanded.has(r.key)) box.appendChild(drawSubList(r.key));
  });
  sync();
}

function buildRows(list, cfg) {
  var layout = null;
  try { layout = cfg.GROUP_LAYOUT ? JSON.parse(cfg.GROUP_LAYOUT) : null; } catch (e) { layout = null; }
  var out = [];
  var has = function (k) { return out.some(function (o) { return o.key === k; }); };
  var top = list.filter(function (u) { return !u.parent; });   // 그룹 + 그룹 없는 카테고리 + 묶음
  if (Array.isArray(layout)) {
    layout.forEach(function (it) {
      var u = it && units[it.key];
      if (!u || has(u.key)) return;
      if (u.parent && it.show === false) return;  // 그룹 안 카테고리는 켠 것만 목록에 둔다
      out.push({ key: u.key, show: it.show !== false, style: styles[it.style] ? it.style : '' });
    });
    top.forEach(function (u) {   // 설정 뒤에 생긴 그룹·카테고리
      if (has(u.key)) return;
      out.push({ key: u.key, show: u.key !== UNGROUPED && cfg.NEW_GROUPS_SHOW !== false, style: '' });
    });
    return out;
  }
  // 이전 방식(이름 입력) 설정을 그대로 옮겨 온다
  var norm = function (s) { return String(s || '').replace(/\s+/g, '').toLowerCase(); };
  var split = function (s) { return String(s || '').split(/[,;\n]/).map(function (x) { return x.trim(); }).filter(Boolean); };
  var wanted = split(cfg.GROUPS).map(norm);
  var excl = split(cfg.EXCLUDE_GROUPS).map(norm);
  var incUngrouped = cfg.INCLUDE_UNGROUPED === true || cfg.INCLUDE_UNGROUPED === 'true' || cfg.INCLUDE_UNGROUPED === '1';
  top.forEach(function (u) {
    var n = norm(u.name);
    var show = u.key === UNGROUPED ? incUngrouped
      : (wanted.length ? wanted.indexOf(n) !== -1 : true) && excl.indexOf(n) === -1;
    out.push({ key: u.key, show: show, style: '', _w: wanted.indexOf(n) });
  });
  if (wanted.length) out.sort(function (a, b) { return (a._w < 0 ? 999 : a._w) - (b._w < 0 ? 999 : b._w); });
  out.forEach(function (o) { delete o._w; });
  return out;
}

async function load() {
  fillStyleOptions(defaultSel, false);
  try {
    var res = await fetch('/api/media/context-menu/book/plugins/action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ type: session, plugin_id: pluginId, action_id: 'gnb.admin.load', context: {} }),
    });
    var json = await res.json();
    if (!json || !json.success) throw new Error((json && json.error) || '불러오기 실패');
    styles = json.styles || STYLE_FALLBACK;
    fillStyleOptions(defaultSel, false);
    var cfg = json.config || config || {};
    Object.keys(cfg).forEach(function (k) { if (k !== 'GROUP_LAYOUT' && k !== 'CATEGORY_EXCLUDE') setVal(k, cfg[k]); });
    units = {};
    (json.groups || []).forEach(function (u) { units[u.key] = u; });
    try { excluded = new Set((JSON.parse(cfg.CATEGORY_EXCLUDE || '[]') || []).map(String)); } catch (e) { excluded = new Set(); }
    rows = buildRows(json.groups || [], cfg);
    draw();
    showStatus(json.status);
    sessionEl.replaceChildren();
    sessionEl.appendChild(document.createTextNode('지금 '));
    sessionEl.appendChild(el('b', null, SESSION_LABEL[session] || session));
    sessionEl.appendChild(document.createTextNode(' 세션의 설정입니다. 다른 세션(일반/성인/오디오북/영상)은 상단에서 세션을 바꾼 뒤 따로 저장하세요.'));
  } catch (err) {
    console.error('[group_new_books] 설정 불러오기 실패:', err);
    sessionEl.replaceChildren(el('span', 'gnbs__err', '그룹 목록을 불러오지 못했습니다: ' + err.message +
      ' (플러그인을 먼저 활성화하고 서버를 재시작했는지 확인하세요)'));
    Object.keys(config || {}).forEach(function (k) { if (k !== 'GROUP_LAYOUT' && k !== 'CATEGORY_EXCLUDE') setVal(k, config[k]); });
  }
}

// ---------- 갱신 상태 / 지금 갱신 ----------
var statusBox = root.querySelector('[data-role="gnbs-status"]');
var statusText = root.querySelector('[data-role="gnbs-status-text"]');
var refreshBtn = root.querySelector('[data-role="gnbs-refresh"]');
function ago(ts) {
  if (!ts) return '아직 없음';
  var s = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (s < 60) return s + '초 전';
  if (s < 3600) return Math.round(s / 60) + '분 전';
  return Math.round(s / 3600) + '시간 전';
}
function showStatus(st, extra) {
  if (!statusText) return;
  st = st || {};
  var parts = ['마지막 갱신 ' + ago(st.last_build)];
  if (st.last_elapsed !== undefined && st.last_elapsed !== null) parts.push(st.last_elapsed + '초 걸림');
  if (st.building) parts.push('지금 갱신 중');
  if (st.pending) parts.push('반영 대기 카테고리 ' + st.pending + '개');
  if (st.redis === false) parts.push('Redis 없음(서버 메모리 캐시 사용)');
  if (st.fast_index !== undefined) parts.push(st.fast_index ? '빠른 조회 인덱스 사용 중' : '빠른 조회 인덱스 없음(기존 방식으로 조회)');
  if (st.fails) parts.push('연속 실패 ' + st.fails + '회: ' + (st.last_error || ''));
  if (extra) parts.push(extra);
  statusText.textContent = parts.join(' · ');
  statusBox.classList.toggle('is-bad', !!st.fails);
}
if (refreshBtn) {
  refreshBtn.addEventListener('click', async function () {
    refreshBtn.disabled = true;
    statusText.textContent = '모든 카테고리를 다시 계산하는 중…';
    try {
      var res = await fetch('/api/media/context-menu/book/plugins/action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ type: session, plugin_id: pluginId, action_id: 'gnb.admin.refresh', context: {} }),
      });
      var json = await res.json();
      if (!json || !json.success) throw new Error((json && json.error) || '갱신 실패');
      showStatus(json.status, '카테고리 ' + json.rebuilt + '개 갱신 완료');
    } catch (err) {
      statusText.textContent = '갱신하지 못했습니다: ' + err.message;
    }
    refreshBtn.disabled = false;
  });
}

// ---------- 빠른 조회 인덱스 (MariaDB 전용, 관리자 버튼) ----------
var idxBody = root.querySelector('[data-role="gnbs-index-body"]');
var idxCreate = root.querySelector('[data-role="gnbs-index-create"]');
var idxDrop = root.querySelector('[data-role="gnbs-index-drop"]');
var idxPoll = null;
async function rpcAdmin(action, context) {
  var res = await fetch('/api/media/context-menu/book/plugins/action', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ type: session, plugin_id: pluginId, action_id: action, context: context || {} }),
  });
  var json = await res.json();
  if (!json || !json.success) throw new Error((json && json.error) || '요청 실패');
  return json;
}
function line(text, cls) { var d = el('div', cls || null, text); idxBody.appendChild(d); return d; }
function renderIndex(st) {
  idxBody.replaceChildren();
  var engine = st.engine === 'mariadb' ? 'MariaDB ' + (st.engine_version || '').split('-')[0]
    : (st.engine === 'sqlite' ? 'SQLite' : (st.engine || '알 수 없음'));
  line('DB: ' + engine + (st.core_version ? ' · BookOasis ' + st.core_version : ''), 'muted');
  (st.targets || []).forEach(function (t) {
    if (!t.table) { line(t.label + ': 대상 없음' + (t.error ? ' (' + t.error + ')' : ''), 'muted'); return; }
    var txt = t.label + ': ' + (t.exists ? '있음' : '없음');
    if (t.exists && t.created_by_plugin) txt += ' (이 플러그인이 만듦)';
    if (t.rows) txt += ' · 약 ' + Number(t.rows).toLocaleString() + '권';
    if (t.scanning) txt += ' · 스캔 중 카테고리 ' + t.scanning + '개';
    line(txt, t.exists ? 'ok' : null);
  });
  var job = st.job || {};
  if (job.running) {
    line((job.mode === 'drop' ? '제거' : '만드는') + ' 중… (다른 작업과 겹치면 몇 초 쉬었다 다시 시도합니다)');
  } else if (job.finished && job.results && job.results.length) {
    job.results.forEach(function (r) {
      var dbLabel = { general: '일반 도서', adult: '성인 도서' }[r.db] || r.db;
      line('최근 ' + (job.mode === 'drop' ? '제거' : '생성') + ' · ' + dbLabel + ': ' +
        (r.ok ? '완료 (' + r.elapsed + '초)' : '실패 - ' + (r.busy ? '다른 작업이 테이블을 쓰는 중이라 미뤘습니다. 잠시 뒤 다시 눌러 주세요.' : (r.error || ''))),
        r.ok ? 'ok' : 'bad');
    });
  }
  if (st.reason) line(st.reason, 'muted');
  idxCreate.hidden = !st.can_create;
  idxDrop.hidden = !st.can_drop;
  idxCreate.disabled = idxDrop.disabled = !!job.running;
  clearTimeout(idxPoll);
  if (job.running) idxPoll = setTimeout(loadIndex, 1500);
}
async function loadIndex() {
  if (!root.isConnected) return;  // 설정 화면을 닫았으면 멈춘다
  try {
    var json = await rpcAdmin('gnb.admin.index_status');
    renderIndex(json.index);
    if (!json.index.job || !json.index.job.running) {
      // 끝났으면 갱신 상태(빠른 조회 사용 여부)도 다시 읽는다
      var adm = await rpcAdmin('gnb.admin.load');
      showStatus(adm.status);
    }
  } catch (err) {
    idxBody.textContent = '인덱스 상태를 확인하지 못했습니다: ' + err.message;
  }
}
if (idxCreate) {
  idxCreate.addEventListener('click', async function () {
    var ok = window.confirm(
      '일반·성인 도서 DB의 books 테이블에 조회용 인덱스(idx_books_library_created)를 추가합니다.\n\n' +
      '· 책 데이터는 바뀌지 않습니다.\n' +
      '· 만드는 동안에도 읽기·쓰기(스캔)는 계속됩니다(온라인 생성).\n' +
      '· 다른 작업이 테이블을 쓰는 중이면 기다리지 않고 미뤘다가 다시 시도합니다.\n' +
      '· BookOasis 3.2.4가 같은 이름으로 만드는 인덱스라 업데이트 때 중복되지 않습니다.\n\n계속할까요?');
    if (!ok) return;
    idxCreate.disabled = true;
    try { await rpcAdmin('gnb.admin.index_create', { confirm: 'CREATE_INDEX' }); } catch (err) { window.alert(err.message); }
    loadIndex();
  });
}
if (idxDrop) {
  idxDrop.addEventListener('click', async function () {
    if (!window.confirm('이 플러그인이 만든 인덱스를 제거합니다. 홈 위젯은 이전 방식으로 동작합니다. 계속할까요?')) return;
    idxDrop.disabled = true;
    try { await rpcAdmin('gnb.admin.index_drop', { confirm: 'DROP_INDEX' }); } catch (err) { window.alert(err.message); }
    loadIndex();
  });
}

function syncLimitLabels() {
  var mode = root.querySelector('[data-role="gnbs-limit-mode"]');
  var days = root.querySelector('[data-role="gnbs-days-label"]');
  var cap = root.querySelector('[data-role="gnbs-cap-label"]');
  if (!mode) return;
  if (mode.value === 'count') {
    days.textContent = '기간 제한 (최근 N일, 0 = 없음)';
    cap.textContent = '그룹당 표시 권수 (최대 1000)';
  } else {
    days.textContent = '기간 (최근 N일)';
    cap.textContent = '그룹당 최대 권수 (홈 속도 보호, 최대 1000)';
  }
}
root.querySelector('[data-role="gnbs-limit-mode"]').addEventListener('change', syncLimitLabels);
load().then(function () {
  // 이전 버전에서 '0 = 제한 없음'으로 저장한 값은 새 기준의 기본값으로 보여 준다
  var cap = root.querySelector('[name="PER_GROUP_LIMIT"]');
  if (cap && (cap.value === '0' || cap.value === '')) cap.value = '300';
  var mode = root.querySelector('[name="LIMIT_MODE"]');
  var days = root.querySelector('[name="RECENT_DAYS"]');
  if (mode && mode.value === 'days' && days && (days.value === '0' || days.value === '')) days.value = '7';
  syncLimitLabels();
  loadIndex();
});
