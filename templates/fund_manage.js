const API = '';
let funds = [];
let pendingCode = null;
var _recCancelled = false;

function showMsg(text, type) {
  const el = document.getElementById('msg');
  el.textContent = text;
  el.className = 'msg ' + type;
  el.style.animation = 'none';
  el.offsetHeight;
  el.style.animation = 'fadeIn 0.2s';
  el.style.display = 'block';
  setTimeout(() => { el.style.display = 'none'; }, 3000);
}

function htmlEscape(s) {
  if (typeof s !== 'string') return s;
  return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}

async function loadList() {
  const r = await fetch(API + '/api/list');
  const d = await r.json();
  funds = d.funds || [];
  render();
}

function render() {
  const el = document.getElementById('list');
  document.getElementById('count').textContent = funds.length + ' 只';
  if (!funds.length) {
    el.innerHTML = '<div class="empty">暂无监控基金</div>';
    return;
  }
  el.innerHTML = funds.map(f => {
    const name = htmlEscape(f.name || '');
    const code = htmlEscape(f.code || '');
    return `<div class="fund-row">
      <div class="info">
        <span class="name">${name || code}</span>
        <span class="code">${name ? code : ''}</span>
      </div>
      <button class="del-btn" onclick="openModal('${htmlEscape(f.code)}', '${htmlEscape(f.name || '')}')">删除</button>
    </div>`;
  }).join('');
}

async function addFunds() {
  const input = document.getElementById('addInput');
  const raw = input.value.trim();
  if (!raw) return;
  const codes = raw.split(/[\s,，、;；]+/).filter(Boolean);
  const r = await fetch(API + '/api/add', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ codes }),
  });
  const d = await r.json();
  input.value = '';
  if (d.ok) {
    const parts = [];
    if (d.added.length) parts.push('✅ 添加 ' + d.added.join(', '));
    if (d.skipped.length) parts.push('⏭️ 已存在 ' + d.skipped.join(', '));
    if (d.invalid.length) parts.push('⚠️ 格式错误 ' + d.invalid.join(', '));
    showMsg(parts.join('；') + `（当前 ${d.total} 只）`, 'ok');
    await loadList();
    loadSavedTables();
  } else {
    showMsg('❌ ' + (d.error || '添加失败'), 'err');
  }
}

function openModal(code, name) {
  pendingCode = code;
  document.getElementById('modalCode').textContent = code;
  document.getElementById('modalName').textContent = name;
  document.getElementById('modal').classList.add('show');
}

function closeModal() {
  pendingCode = null;
  document.getElementById('modal').classList.remove('show');
}

async function confirmRemove() {
  if (!pendingCode) return;
  const code = pendingCode;
  closeModal();
  const r = await fetch(API + '/api/remove', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ codes: [code] }),
  });
  const d = await r.json();
  if (d.ok) {
    showMsg('已移除 ' + code + '（当前 ' + d.total + ' 只）', 'ok');
    await loadList();
    loadSavedTables();
  } else {
    showMsg('❌ ' + (d.error || '移除失败'), 'err');
  }
}

document.getElementById('addInput').addEventListener('keydown', e => {
  if (e.key === 'Enter') addFunds();
});

// 搜索建议（300ms 防抖，至少输入2个字符）
let searchTimer = null;
document.getElementById('addInput').addEventListener('input', e => {
  clearTimeout(searchTimer);
  const q = e.target.value.trim();
  if (!q) { closeSuggestions(); return; }
  if (q.length < 2) return; // 少于2个字符不搜索
  searchTimer = setTimeout(async () => {
    const r = await fetch(API + '/api/search?q=' + encodeURIComponent(q));
    const d = await r.json();
    showSuggestions(d.results || []);
  }, 300);
});

document.getElementById('addInput').addEventListener('blur', () => {
  setTimeout(closeSuggestions, 200);
});

function showSuggestions(results) {
  const el = document.getElementById('suggestions');
  if (!results.length) { el.classList.remove('show'); return; }
  el.innerHTML = results.map(r => `
    <div class="item" data-code="${r.code}" data-name="${r.name.replace(/"/g,'&quot;')}">
      <span class="sname">${r.name}</span>
      <span class="scode">${r.code}</span>
    </div>
  `).join('');
  el.classList.add('show');
  // 点击选中
  el.querySelectorAll('.item').forEach(item => {
    item.addEventListener('click', () => {
      const code = item.dataset.code;
      const name = item.dataset.name;
      document.getElementById('addInput').value = code;
      closeSuggestions();
    });
  });
}

function closeSuggestions() {
  document.getElementById('suggestions').classList.remove('show');
}

loadList();

async function loadFeatures() {
  const r = await fetch(API + '/api/tasks');
  const d = await r.json();
  if (!d.ok) return;
  const el = document.getElementById('features');
  el.innerHTML = d.tasks.map(t => {
    const running = t.running;
    let badgeHtml = '';
    if (running) {
      badgeHtml = '<span class="timer-badge running">▶ 正在运行</span>';
    } else if (t.timer_enabled) {
      badgeHtml = '<span class="timer-badge enabled">◉ 定时器已启用</span>';
    } else {
      badgeHtml = '<span class="timer-badge disabled">○ 定时器未启用</span>';
    }
    const statusClass = running ? 'ok' : 'unknown';
    const statusText = running ? '运行中' : (t.last_result === '0' ? '上次成功' : t.last_result ? '上次失败' : '');
    return `
      <div class="feature-row" data-task-id="${t.id}">
        <div class="feature-icon">${t.icon}</div>
        <div class="feature-body">
          <div class="feature-name">${t.label}</div>
          <div class="feature-desc">${t.desc || ''}</div>
          <div class="feature-info">${statusText}${t.next_run ? ' · 下次 ' + t.next_run : ''}<span class="feature-running"></span></div>
        </div>
        <div class="feature-meta">
          <span class="feature-time">${t.time}</span>${badgeHtml}
          <span class="feature-status ${statusClass}"></span>
          <span class="task-actions">
            <button class="task-btn start-btn" onclick="startTask('${t.id}')" title="启动">▶</button>
            <button class="task-btn stop-btn" onclick="stopTask('${t.id}')" title="停止">⏹</button>
          </span>
        </div>
      </div>
    `;
  }).join('');
}

async function startTask(taskId) {
  const btn = document.querySelector(`[data-task-id="${taskId}"] .start-btn`);
  if (btn) btn.disabled = true;
  try {
    const r = await fetch(API + '/api/task/start', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({task_id: taskId}),
    });
    let d;
    try { d = await r.json(); } catch(e) { d = {ok: false, error: '响应解析失败'}; }
    if (d.ok) {
      showMsg('✔ ' + (d.message || '任务已启动'), 'ok');
    } else {
      showMsg('✖ ' + (d.error || '启动失败'), 'fail');
    }
  } catch(e) {
    showMsg('✖ 启动失败: ' + (e.message || e), 'fail');
  }
  if (btn) btn.disabled = false;
  setTimeout(loadFeatures, 2000);
}

async function stopTask(taskId) {
  if (!confirm('确定停止任务「' + taskId + '」？')) return;
  const btn = document.querySelector(`[data-task-id="${taskId}"] .stop-btn`);
  if (btn) btn.disabled = true;
  try {
    const r = await fetch(API + '/api/task/stop', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({task_id: taskId}),
    });
    let d;
    try { d = await r.json(); } catch(e) { d = {ok: false, error: '响应解析失败'}; }
    if (d.ok) {
      showMsg('✔ ' + (d.message || '任务已停止'), 'ok');
    } else {
      showMsg('✖ ' + (d.error || '停止失败'), 'fail');
    }
  } catch(e) {
    showMsg('✖ 停止失败: ' + (e.message || e), 'fail');
  }
  if (btn) btn.disabled = false;
  setTimeout(loadFeatures, 2000);
}


function updateHeartbeat() {
  fetch(API + '/api/heartbeat?_t=' + Date.now()).then(r => r.json()).then(d => {
    if (!d.ok) return;
    const hb = d.heartbeats || {};
    document.querySelectorAll('.feature-row').forEach(row => {
      const name = row.dataset.taskId;
      const el = row.querySelector('.feature-running');
      if (name && hb[name] && el) {
        el.textContent = '  ▶ 运行中';
        el.style.display = 'inline';
      } else if (el) {
        el.textContent = '';
        el.style.display = 'none';
      }
    });
    // 自动感知后台运行的推荐任务（页面加载后才启动/server重启后的孤儿任务）：
    // 心跳存在、进程存活且未完成，且推荐按钮未被禁用（未在显示进度）→ 恢复进度条
    var recHb = hb['fund_recommend'];
    if (d.alive && d.alive.fund_recommend && recHb &&
        recHb.phase !== '完成' && recHb.phase !== '失败' && (recHb.overall_pct || 0) < 100) {
      var btn = document.getElementById('recFilterBtn');
      if (btn && !btn.disabled) {
        _resumeRecommendProgress();
      }
    }
  });
}

loadFeatures();
updateHeartbeat();
loadSavedTables();
setInterval(updateHeartbeat, 30000);

/** 页面加载时恢复已保存的推荐/自选基金表格 */
async function loadSavedTables() {
  // 并行请求推荐表+自选表+心跳，避免串行等待(省约1.2s)
  var rtHtml = null, ftHtml = null, hbR = null;
  try {
    var results = await Promise.all([
      fetch(API + '/api/recommend-table' + '?_t=' + Date.now()).then(function(r){ return r.ok ? r.text() : null; }),
      fetch(API + '/api/fund-table' + '?_t=' + Date.now()).then(function(r){ return r.ok ? r.text() : null; }),
      fetch(API + '/api/heartbeat?_t=' + Date.now()).then(function(r){ return r.json(); }).catch(function(){ return null; })
    ]);
    rtHtml = results[0]; ftHtml = results[1]; hbR = results[2];
  } catch(e) {}
  try {
    if (rtHtml && rtHtml.indexOf('<tbody>') > 0) {
      var rtEl = document.getElementById('recommendFullTable');
      if (rtEl) { rtEl.innerHTML = rtHtml; document.getElementById('recommendFullTableCard').style.display = ''; }
    }
  } catch(e) {}
  try {
    if (ftHtml && ftHtml.indexOf('<tbody>') > 0) {
      var ftEl = document.getElementById('fundFullTable');
      if (ftEl) { ftEl.innerHTML = ftHtml; document.getElementById('fundFullTableCard').style.display = ''; setupDragSort(); }
    }
  } catch(e) {}
  // 检查是否有推荐任务正在后台运行，有则恢复进度显示
  // （仅限非终态心跳：完成/失败/进度满 100% 的残留心跳不应触发"推荐中"恢复）
  try {
    var recHbR = hbR && hbR.heartbeats && hbR.heartbeats.fund_recommend;
    if (hbR && hbR.ok && hbR.alive && hbR.alive.fund_recommend && recHbR &&
        recHbR.phase !== '完成' && recHbR.phase !== '失败' && (recHbR.overall_pct || 0) < 100) {
      _resumeRecommendProgress();
    }
  } catch(e) {}
}
/** 页面恢复时接手正在运行的推荐进度 */
function _resumeRecommendProgress() {
  _recCancelled = false;
  var btn = document.getElementById('recFilterBtn');
  var cancelBtn = document.getElementById('recCancelBtn');
  var prog = document.getElementById('recFilterProgress');
  var statusEl = document.getElementById('recFilterStatus');
  if (btn) { btn.disabled = true; btn.textContent = '⏳ 推荐中'; }
  if (cancelBtn) cancelBtn.style.display = 'inline-block';
  if (prog) prog.style.width = '5%';
  if (statusEl) statusEl.textContent = '恢复进度...';
  var MAX_WAIT = 1800000;
  var poll = setInterval(async function() {
    if (_recCancelled) { clearInterval(poll); return; }
    try {
      var hb = await fetch(API + '/api/heartbeat?_t=' + Date.now()).then(function(r){ return r.json(); });
      var recData = hb.heartbeats && hb.heartbeats.fund_recommend;
      var recAlive = hb.alive && hb.alive.fund_recommend;
      var recDone = recData && (recData.overall_pct >= 100 || recData.phase === '完成' || recData.phase === '刷新完成');
      if (recAlive && recData && !recDone) {
        var pct = recData.total > 0 ? Math.round(recData.progress / recData.total * 100) : 0;
        var displayPct = recData.overall_pct != null ? Math.round(recData.overall_pct) : pct;
        if (prog) prog.style.width = Math.min(displayPct, 99) + '%';
        var phaseIcon = {'获取排行':'📥','初筛':'📊','限购':'🔒','评分':'🧮','保存':'💾','预取':'📦','完成':'✅',
                         '刷新涨跌':'📋','更新涨跌':'📋','涨跌':'📋','重新评分':'📋','检查自选基金':'📋'};
        var icon = phaseIcon[recData.phase] || '⏳';
        var statusParts = [icon];
        if (recData.phase) statusParts.push(recData.phase);
        if (recData.detail) statusParts.push(recData.detail);
        if (recData.elapsed != null) statusParts.push(Math.round(recData.elapsed) + 's');
        if (statusEl) statusEl.textContent = statusParts.join(' | ');
        if (btn) btn.textContent = '⏳ ' + displayPct + '%';
      } else if (!recAlive || recDone) {
        clearInterval(poll);
        if (cancelBtn) cancelBtn.style.display = 'none';
        if (prog) prog.style.width = '100%';
        if (statusEl) statusEl.textContent = '⏳ 获取当日涨跌...';
        if (btn) btn.textContent = '⏳ 刷新涨跌';
        var _tdStart = Date.now();
        poll = setInterval(async function() {
          if (_recCancelled) { clearInterval(poll); return; }
          try {
            var hb2 = await fetch(API + '/api/heartbeat?_t=' + Date.now()).then(function(r){ return r.json(); });
            var rec2 = hb2.heartbeats && hb2.heartbeats['recommend-td-refresh'];
            var tdAlive = hb2.alive && hb2.alive['recommend-td-refresh'];
            if (tdAlive && rec2) {
              var pct = rec2.total > 0 ? Math.round(rec2.progress / rec2.total * 100) : 0;
              if (prog) prog.style.width = Math.min(pct, 99) + '%';
              if (statusEl) statusEl.textContent = '📋 刷新涨跌 ' + (rec2.detail || '') + ' | ' + pct + '%';
              if (btn) btn.textContent = '⏳ ' + pct + '%';
            } else if (!tdAlive) {
              clearInterval(poll);
              if (prog) prog.style.width = '100%';
              if (statusEl) statusEl.textContent = '⏳ 渲染表格...';
              if (btn) btn.textContent = '⏳ 渲染表格';
              var rtPromise = fetch(API + '/api/recommend-table' + '?_t=' + Date.now()).then(function(r){ return r.ok ? r.text() : null; });
              var ftPromise = fetch(API + '/api/fund-table?fresh=1&_t=' + Date.now()).then(function(r){ return r.ok ? r.text() : null; });
              try { var _rt = await rtPromise; if (_rt && _rt.indexOf('<tbody>') > 0) { var _re = document.getElementById('recommendFullTable'); if (_re) { _re.innerHTML = _rt; document.getElementById('recommendFullTableCard').style.display = ''; } } else if (_rt) { var _re2 = document.getElementById('recommendFullTable'); if (_re2) { _re2.innerHTML = _rt; document.getElementById('recommendFullTableCard').style.display = ''; } } } catch(e) {}
              try { var _ft = await ftPromise; if (_ft && _ft.indexOf('<tbody>') > 0) { var _fe = document.getElementById('fundFullTable'); if (_fe) { _fe.innerHTML = _ft; document.getElementById('fundFullTableCard').style.display = ''; setupDragSort(); } } else if (_ft) { var _fe2 = document.getElementById('fundFullTable'); if (_fe2) { _fe2.innerHTML = _ft; document.getElementById('fundFullTableCard').style.display = ''; } } } catch(e) {}
              if (btn) { btn.disabled = false; btn.textContent = '▶ 运行推荐'; }
              if (statusEl) statusEl.textContent = '✔ 已恢复（上次推荐已完成）';
              if (prog) prog.style.width = '0%';
              setTimeout(function() { if (prog) prog.style.width = '0%'; if (statusEl && statusEl.textContent.indexOf('已恢复') >= 0) statusEl.textContent = ''; }, 4000);
            }
          } catch(e) {}
        }, 800);
      }
    } catch(e) {}
  }, 800);
}

// ── 自选基金自动刷新 ──
var _autoRefreshTimer = null;          // 每秒检查一次，不再用两个定时器互相打架
var _autoRefreshEnabled = false;
var _autoRefreshInterval = 600;       // 默认10分钟（秒）
var _autoRefreshNextAt = 0;           // 下次刷新时间戳（用绝对时间，切后台也不漂移）
var _autoRefreshInFlight = false;
var _autoRefreshLastAt = 0;
var _autoRefreshLastOk = null;
var _autoRefreshStatusTimer = null;
var _closeRefreshPending = false;      // 15:00 收盘补抓进行中
var _closeRefreshDone = false;
var _eveningRefreshTimer = null;       // 晚上净值公布后的定时更新
var _eveningRefreshPending = false;
var _eveningDone = false;
var _lastFundTableHtml = '';

/** 当前 A 股时段：open / lunch / closed。节假日由 _isTradingTime 兜底。 */
function _marketSessionNow() {
  var d = new Date();
  var day = d.getDay();
  if (day === 0 || day === 6) return 'closed';
  var mins = d.getHours() * 60 + d.getMinutes();
  if (mins >= 570 && mins < 690) return 'open';   // 9:30-11:30
  if (mins >= 780 && mins < 900) return 'open';   // 13:00-15:00
  if (mins >= 690 && mins < 780) return 'lunch';  // 午休
  return 'closed';
}

function _fmtClock(ts) {
  if (!ts) return '--:--:--';
  var d = new Date(ts);
  function p(n) { return (n < 10 ? '0' : '') + n; }
  return p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
}

function _setAutoStatus(text, color) {
  var el = document.getElementById('fundAutoRefreshStatus');
  if (!el) return;
  el.textContent = text || '';
  el.style.color = color || '#555';
  el.title = text || '';
}

function _clearAutoStatusLater(ms) {
  if (_autoRefreshStatusTimer) clearTimeout(_autoRefreshStatusTimer);
  _autoRefreshStatusTimer = setTimeout(function() {
    if (!_autoRefreshEnabled) _setAutoStatus('');
  }, ms);
}

function _refreshAutoBtnUI() {
  var btn = document.getElementById('fundAutoRefreshBtn');
  if (!btn) return;
  if (_autoRefreshEnabled) {
    btn.style.borderColor = '#42a5f5';
    btn.style.color = '#42a5f5';
    btn.textContent = '🔄 自动刷新中';
  } else {
    btn.style.borderColor = 'rgba(255,255,255,0.1)';
    btn.style.color = '#888';
    btn.textContent = '🔄 自动刷新';
  }
}

function _startAutoRefreshTicker() {
  if (_autoRefreshTimer) clearInterval(_autoRefreshTimer);
  _autoRefreshTimer = setInterval(_autoRefreshTick, 1000);
}

function _updateCountdownDisplay(remain) {
  if (!_autoRefreshEnabled) return;
  if (remain === undefined) {
    remain = Math.ceil((_autoRefreshNextAt - Date.now()) / 1000);
  }
  if (remain < 0) remain = 0;
  var min = Math.floor(remain / 60);
  var sec = remain % 60;
  var prefix = _autoRefreshLastOk === false ? '上次刷新失败 · '
             : (_autoRefreshLastAt ? ('已更新 ' + _fmtClock(_autoRefreshLastAt) + ' · ') : '');
  var tail = min > 0 ? (min + '分' + (sec < 10 ? '0' : '') + sec + '秒') : (sec + '秒');
  _setAutoStatus(prefix + '下次 ' + tail, _autoRefreshLastOk === false ? '#e0a030' : '#555');
}

function _autoRefreshTick() {
  if (!_autoRefreshEnabled) return;
  var session = _marketSessionNow();
  if (session === 'closed') {
    if (_closeRefreshPending) return;
    if (!_closeRefreshDone) {
      // 15:00 先补抓一次收盘数据，抓完再停自动刷新并安排晚上净值更新
      _closeRefreshDone = true;
      _closeRefreshPending = true;
      _doAutoRefresh(true);
      return;
    }
    _stopAutoRefresh(true);
    return;
  }
  if (session === 'lunch') {
    _setAutoStatus('午间休市，13:00 继续', '#888');
    return;
  }
  if (document.hidden) {
    _setAutoStatus('页面在后台，已暂停刷新', '#888');
    return;
  }
  if (_autoRefreshInFlight) return;
  var remain = Math.ceil((_autoRefreshNextAt - Date.now()) / 1000);
  if (remain <= 0) {
    _doAutoRefresh(false);
    return;
  }
  _updateCountdownDisplay(remain);
}

function _stopAutoRefresh(closed) {
  _autoRefreshEnabled = false;
  if (_autoRefreshTimer) { clearInterval(_autoRefreshTimer); _autoRefreshTimer = null; }
  if (_autoRefreshStatusTimer) { clearTimeout(_autoRefreshStatusTimer); _autoRefreshStatusTimer = null; }
  _refreshAutoBtnUI();
  if (closed) {
    _scheduleEveningNavRefresh();
  } else {
    if (_eveningRefreshTimer) { clearTimeout(_eveningRefreshTimer); _eveningRefreshTimer = null; }
    _setAutoStatus('');
  }
  _savePref('fundAutoRefresh', '0');
}

/** 晚上官方净值陆续公布：收盘后按 20:05 / 20:45 / 21:25 / 22:05 尝试刷新 */
function _scheduleEveningNavRefresh() {
  if (_eveningDone) return;
  if (_eveningRefreshTimer) { clearTimeout(_eveningRefreshTimer); _eveningRefreshTimer = null; }
  var now = new Date();
  var mins = now.getHours() * 60 + now.getMinutes();
  var candidates = [20 * 60 + 5, 20 * 60 + 45, 21 * 60 + 25, 22 * 60 + 5];
  var next = null;
  for (var i = 0; i < candidates.length; i++) {
    if (candidates[i] > mins) { next = candidates[i]; break; }
  }
  if (next === null) {
    _eveningDone = true;
    _setAutoStatus('今日净值暂未更新，可点「立即刷新」重试', '#e0a030');
    _clearAutoStatusLater(10000);
    return;
  }
  var target = new Date(now);
  target.setHours(Math.floor(next / 60), next % 60, 0, 0);
  var delay = target.getTime() - now.getTime();
  if (delay < 1000) delay = 1000;
  _eveningRefreshTimer = setTimeout(function() {
    _eveningRefreshTimer = null;
    if (_autoRefreshInFlight) {
      // 用户刚好在手动刷新，等这次结束后再排下一次
      _eveningRefreshPending = false;
      _scheduleEveningNavRefresh();
      return;
    }
    _eveningRefreshPending = true;
    _doAutoRefresh(true);
  }, delay);
  _setAutoStatus('已收盘 · ' + _fmtClock(target.getTime()).slice(0, 5) + ' 尝试更新净值', '#888');
}

function _tableHasOfficialNav(html) {
  // 表格里“净值”徽章=官方净值；“估算”徽章=持仓估算；全都没有估算才认为净值已公布
  return !!html && html.indexOf('>净值</span>') >= 0 && html.indexOf('>估算</span>') < 0;
}

function toggleAutoRefresh() {
  if (_autoRefreshEnabled) {
    _stopAutoRefresh(false);
    return;
  }
  if (!_isTradingTime || _marketSessionNow() === 'closed') {
    _setAutoStatus('非交易时间，无法开启', '#888');
    _clearAutoStatusLater(3000);
    return;
  }
  _autoRefreshEnabled = true;
  _autoRefreshLastAt = 0;
  _autoRefreshLastOk = null;
  _closeRefreshDone = false;
  _closeRefreshPending = false;
  _eveningDone = false;
  if (_eveningRefreshTimer) { clearTimeout(_eveningRefreshTimer); _eveningRefreshTimer = null; }
  _refreshAutoBtnUI();
  _autoRefreshNextAt = Date.now();
  _startAutoRefreshTicker();
  _updateCountdownDisplay(0);
  _doAutoRefresh(false);
  _savePref('fundAutoRefresh', '1');
}

/** 保存偏好设置到服务端 */
function _savePref(key, val) {
  fetch(API + '/api/prefs').then(function(r){ return r.json(); }).then(function(d){
    var prefs = (d.ok && d.prefs) || {};
    prefs[key] = val;
    fetch(API + '/api/prefs', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({prefs:prefs})});
  }).catch(function(){});
}

/** 保存刷新间隔选择 */
function _saveRefreshInterval() {
  var sel = document.getElementById('fundRefreshInterval');
  if (!sel) return;
  _autoRefreshInterval = parseInt(sel.value, 10) || 600;
  _savePref('fundRefreshInterval', String(_autoRefreshInterval));
  if (_autoRefreshEnabled) {
    _autoRefreshNextAt = Date.now() + _autoRefreshInterval * 1000;
    _updateCountdownDisplay();
  }
}

function _finishRefresh(manual, failed) {
  _autoRefreshInFlight = false;
  var btn = document.getElementById('fundManualRefreshBtn');
  if (btn) { btn.disabled = false; btn.textContent = '⟳ 立即刷新'; }
  if (_closeRefreshPending) {
    _closeRefreshPending = false;
    _stopAutoRefresh(true);
    return;
  }
  if (_eveningRefreshPending) {
    _eveningRefreshPending = false;
    if (!failed && _tableHasOfficialNav(_lastFundTableHtml)) {
      _eveningDone = true;
      _setAutoStatus('今日净值已更新 ' + _fmtClock(_autoRefreshLastAt), '#66bb6a');
      _clearAutoStatusLater(10000);
      return;
    }
    _scheduleEveningNavRefresh();
    return;
  }
  if (_autoRefreshEnabled) {
    if (failed) {
      _autoRefreshNextAt = Date.now() + Math.min(60, _autoRefreshInterval) * 1000;
      _setAutoStatus('刷新失败，稍后自动重试', '#e0a030');
    } else {
      _autoRefreshNextAt = Date.now() + _autoRefreshInterval * 1000;
      _updateCountdownDisplay();
    }
    return;
  }
  if (manual) {
    _setAutoStatus(failed ? '刷新失败' : ('已更新 ' + _fmtClock(_autoRefreshLastAt)),
                   failed ? '#e0a030' : '#66bb6a');
    _clearAutoStatusLater(5000);
  }
}

function _doAutoRefresh(manual) {
  if (_autoRefreshInFlight) return;
  if (!manual) {
    if (!_autoRefreshEnabled) return;
    if (_marketSessionNow() !== 'open') return;
  }
  _autoRefreshInFlight = true;
  var btn = document.getElementById('fundManualRefreshBtn');
  if (btn && manual) { btn.disabled = true; btn.textContent = '刷新中...'; }
  _setAutoStatus(manual ? '手动刷新中...' : '刷新中...', '#42a5f5');
  var ct = document.getElementById('fundFullTable');
  var before = ct ? ct.innerHTML : '';
  fetch(API + '/api/fund-table?fresh=1&_t=' + Date.now())
    .then(function(r){ return r.ok ? r.text() : null; })
    .then(function(h){
      if (!h || h.indexOf('<tbody>') < 0) throw new Error('表格数据为空');
      _lastFundTableHtml = h;
      // 内容没变化就不动 DOM，避免表格闪一下、滚动条跳回顶部
      if (ct && h !== before) {
        // 在替换前一刻记录滚动位置，避免请求期间用户滚动后被拉回原处
        var scroller = document.getElementById('fundTableScroll');
        var tableScrollTop = scroller ? scroller.scrollTop : 0;
        var tableScrollLeft = scroller ? scroller.scrollLeft : 0;
        var pageX = window.scrollX;
        var pageY = window.scrollY;
        ct.innerHTML = h;
        var nextScroller = document.getElementById('fundTableScroll');
        if (nextScroller) {
          nextScroller.scrollTop = tableScrollTop;
          nextScroller.scrollLeft = tableScrollLeft;
        }
        window.scrollTo(pageX, pageY);
        setupDragSort();
        setTimeout(freezeLeftColumns, 0);
      }
      _autoRefreshLastAt = Date.now();
      _autoRefreshLastOk = true;
      _finishRefresh(manual, false);
    })
    .catch(function(){
      _autoRefreshLastOk = false;
      _finishRefresh(manual, true);
    });
}

// 切回页面时，如果已经错过刷新时间，立刻补一次（后台时不会反复请求）
document.addEventListener('visibilitychange', function(){
  if (!document.hidden && _autoRefreshEnabled
      && _marketSessionNow() === 'open'
      && Date.now() >= _autoRefreshNextAt
      && !_autoRefreshInFlight) {
    _doAutoRefresh(false);
  }
});

// ── 交易时间判断（统一入口，节省流量）──
var _isTradingTime = false;

// ── 大盘指数看板 ──
var _marketTimer = null;
var _marketIndicesRequestSeq = 0;
var _marketTrendRequestSeq = 0;
var _latestMarketIndices = [];
var _latestMarketIsTrading = false;
var _marketCloseDate = '';
var _marketCloseFetches = 0;
var _marketIndicesInFlight = false;
function loadMarketIndices() {
  if (_marketIndicesInFlight) return;  // 5秒轮询时避免上一次请求未返回又叠加
  var _now = new Date();
  var _nowH = _now.getHours();
  var _afterClose = _nowH >= 15;
  if (_afterClose && _marketTimer) {
    // 收盘后清掉 30 秒轮询，但不能直接 return：再补一次收盘价，
    // 否则最后停留在 14:59:30 的涨跌，和收盘后的真实涨跌对不上。
    clearInterval(_marketTimer);
    _marketTimer = null;
    var _today = _now.toDateString();
    if (_marketCloseDate !== _today) {
      _marketCloseDate = _today;
      _marketCloseFetches = 0;
    }
    if (_marketCloseFetches >= 2) return;
    _marketCloseFetches++;
    // 第一次收盘抓取后 15 秒再确认一次，避免刚好卡在 15:00:00 数据未落定
    if (_marketCloseFetches === 1) {
      setTimeout(loadMarketIndices, 15000);
    }
  }
  var requestSeq = ++_marketIndicesRequestSeq;
  _marketIndicesInFlight = true;
  fetch(API + '/api/market-indices?_t=' + Date.now()).then(function(r){ return r.json(); }).then(function(d){
    if (requestSeq !== _marketIndicesRequestSeq) return;
    if (!d.ok || !d.indices || !d.indices.length) { return; }  // 单次失败保留现有看板，避免折线图/看板消失
    _latestMarketIndices = d.indices;
    _latestMarketIsTrading = d.is_trading === true;
    document.getElementById('marketBoard').style.display = '';
    var container = document.getElementById('marketIndices');
    var timeEl = document.getElementById('marketTime');
    // 不重建HTML，只更新已有元素的文本（避免清除折线图）
    for (var i = 0; i < d.indices.length; i++) {
      var idx = d.indices[i];
      var color = idx.change_pct > 0 ? '#ef5350' : (idx.change_pct < 0 ? '#66bb6a' : '#888');
      var sign = idx.change_pct > 0 ? '+' : '';
      var ptsSign = idx.change_points > 0 ? '+' : '';
      var card = container.children[i];
      if (card) {
        // 更新价格
        var priceEl = card.querySelector('[data-role="price"]');
        if (priceEl) priceEl.textContent = idx.price.toFixed(2);
        // 更新点数
        var ptsEls = card.querySelectorAll('[data-role="change"]');
        if (ptsEls.length >= 2) {
          ptsEls[0].textContent = ptsSign + idx.change_points.toFixed(2);
          ptsEls[0].style.color = color;
          ptsEls[1].textContent = sign + idx.change_pct.toFixed(2) + '%';
          ptsEls[1].style.color = color;
        }
      } else {
        // 首次加载或数量变化时回退到重建
        var html = '';
        for (var j = i; j < d.indices.length; j++) {
          var jdx = d.indices[j];
          var jcolor = jdx.change_pct > 0 ? '#ef5350' : (jdx.change_pct < 0 ? '#66bb6a' : '#888');
          var jsign = jdx.change_pct > 0 ? '+' : '';
          var jptsSign = jdx.change_points > 0 ? '+' : '';
          html += '<div style="background:rgba(255,255,255,0.03);border-radius:8px;padding:8px 10px;" data-idx-name="' + jdx.name + '">'
            + '<div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:4px;">'
            + '<span style="color:#aaa;font-size:12px;">' + jdx.name + '</span>'
            + '<span style="font-family:Consolas;font-weight:600;font-size:14px;color:#e0e0e0;" data-role="price">' + jdx.price.toFixed(2) + '</span>'
            + '</div>'
            + '<div style="display:flex;align-items:center;gap:8px;">'
            + '<span class="marketSparkline" style="display:inline-block;width:160px;height:48px;flex-shrink:0;"></span>'
            + '<span style="font-family:Consolas;font-size:12px;color:' + jcolor + ';" data-role="change">' + jptsSign + jdx.change_points.toFixed(2) + '</span>'
            + '<span style="font-family:Consolas;font-size:12px;font-weight:600;color:' + jcolor + ';" data-role="change">' + jsign + jdx.change_pct.toFixed(2) + '%</span>'
            + '</div>'
            + '<div style="display:flex;align-items:center;gap:8px;margin-top:4px;">'
            + '<span class="marketKline" style="display:inline-block;width:160px;height:36px;flex-shrink:0;"></span>'
            + '<span style="color:#555;font-size:10px;">30日K线</span>'
            + '</div>'
            + '</div>';
        }
        container.insertAdjacentHTML('beforeend', html);
        break;
      }
    }
    timeEl.textContent = new Date().toLocaleTimeString('zh-CN', {hour:'2-digit',minute:'2-digit',second:'2-digit'});
    // 加载分时折线图（K线由独立低频定时器刷新，不随指数更新连带，避免频繁请求）
    _renderMarketSparklines();
    _paintMarketKlines();
    _syncMarketTrendWithLiveIndices();
    _refreshOpenMarketTrend();
  }).catch(function(){}).finally(function(){ _marketIndicesInFlight = false; });
}
/** 渲染大盘分时折线图 */
var _marketTrendData = [];
var _activeMarketTrendIndex = -1;
/** 解析交易时间偏移量：09:30→0, 11:30→120, 13:00→120, 15:00→240 */
function _parseTradingOffset(tStr) {
  var m = tStr.match(/(\d{2}):(\d{2})/);
  if (!m) return 0;
  var mins = parseInt(m[1], 10) * 60 + parseInt(m[2], 10);
  if (mins < 570) return 0;       // 09:30之前
  if (mins <= 690) return mins - 570; // 09:30-11:30
  if (mins < 780) return 120;     // 11:30-13:00 午休
  return 120 + (mins - 780);      // 13:00-15:00
}
function _syncMarketTrendWithLiveIndices() {
  if (!_latestMarketIsTrading || !_marketTrendData.length) return;
  var liveQuotes = {};
  _latestMarketIndices.forEach(function(idx){ liveQuotes[idx.symbol] = idx; });
  var now = new Date();
  var pad2 = function(value){ return ('0' + value).slice(-2); };
  var nowText = pad2(now.getHours()) + ':' + pad2(now.getMinutes());
  var dateText = now.getFullYear() + '-' + pad2(now.getMonth() + 1) + '-' + pad2(now.getDate());
  var timestamp = dateText + ' ' + nowText + ':00';
  var currentOffset = _parseTradingOffset(nowText);
  _marketTrendData.forEach(function(t){
    var quote = liveQuotes[t.symbol];
    if (!quote || typeof quote.price !== 'number' || !isFinite(quote.price)) return;
    t.current_price = quote.price;
    if (typeof quote.prev_close === 'number' && quote.prev_close > 0) {
      t.pre_close = quote.prev_close;
    }
    if (t.points && t.points.length) {
      t.points = t.points.filter(function(point){ return point.offset < currentOffset; });
      t.points.push({t: timestamp, close: quote.price, offset: currentOffset});
      t.closes = t.points.map(function(point){ return point.close; });
    }
  });
}
function _refreshOpenMarketTrend() {
  var backdrop = document.getElementById('trendBackdrop');
  if (_activeMarketTrendIndex >= 0 && backdrop && backdrop.style.display === 'flex') {
    showMarketTrend(_activeMarketTrendIndex);
  }
}
function _renderMarketSparklines() {
  var requestSeq = ++_marketTrendRequestSeq;
  fetch(API + '/api/market-trends?_t=' + Date.now()).then(function(r){ return r.json(); }).then(function(d){
    if (requestSeq !== _marketTrendRequestSeq) return;
    if (!d.ok || !d.trends) return;
    var previousBySymbol = {};
    _marketTrendData.forEach(function(trend){ previousBySymbol[trend.symbol] = trend; });
    d.trends = d.trends.map(function(trend){
      var previous = previousBySymbol[trend.symbol];
      if ((!trend.points || trend.points.length < 2) && previous && previous.points && previous.points.length >= 2) {
        return previous;
      }
      return trend;
    });
    _marketTrendData = d.trends;
    _syncMarketTrendWithLiveIndices();
    var containers = document.querySelectorAll('.marketSparkline');
    for (var i = 0; i < d.trends.length; i++) {
      var t = d.trends[i];
      // 优先用 points（含 offset），降级到 closes
      var ptsData = t.points || t.closes.map(function(c, idx){ return {close: c, offset: (t.points && t.points[idx] ? t.points[idx].offset : idx / (t.closes.length-1) * 240)}; });
      var closes = ptsData.map(function(p){ return p.close; });
      if (!closes || closes.length < 2) continue;
      // 把实时现价纳入Y轴范围
      var allPrices = closes.slice();
      if (t.current_price !== undefined) allPrices.push(t.current_price);
      var mn = allPrices[0], mx = allPrices[0];
      for (var k = 1; k < allPrices.length; k++) {
        if (allPrices[k] < mn) mn = allPrices[k];
        if (allPrices[k] > mx) mx = allPrices[k];
      }
      var range = mx - mn || 1;
      var sw = 160, sh = 48, pad = 2, maxOff = 240;
      var svgPts = [];
      for (var k = 0; k < ptsData.length; k++) {
        var off = ptsData[k].offset !== undefined ? ptsData[k].offset : k / (ptsData.length - 1) * maxOff;
        var x = off / maxOff * (sw - pad * 2) + pad;
        var y = sh - pad - (closes[k] - mn) / range * (sh - pad * 2);
        svgPts.push(x.toFixed(1) + ',' + y.toFixed(1));
      }
      var basePrice = t.pre_close || closes[0];
      // 用实时现价（如有）判定颜色，确保和显示数值一致
      var latestPrice = t.current_price !== undefined ? t.current_price : closes[closes.length - 1];
      var lineColor = latestPrice >= basePrice ? '#ef5350' : '#66bb6a';
      var polyPts = svgPts.join(' ');
      var bgPts = polyPts + ' ' + (sw - pad).toFixed(1) + ',' + (sh - pad).toFixed(1) + ' ' + pad.toFixed(1) + ',' + (sh - pad).toFixed(1);
      // 如果后端传了实时现价，在折线末端画一个圆点标记当前价位
      var dot = '';
      if (t.current_price !== undefined) {
        var lastX = parseFloat(svgPts[svgPts.length - 1].split(',')[0]);
        var dotY = sh - pad - (t.current_price - mn) / range * (sh - pad * 2);
        dot = '<circle cx="' + lastX.toFixed(1) + '" cy="' + dotY.toFixed(1) + '" r="2.5" fill="' + lineColor + '" stroke="#fff" stroke-width="0.5"/>';
      }
      var svg = '<svg width="160" height="48" viewBox="0 0 160 48" style="display:block;cursor:pointer;" onclick="showMarketTrend(' + i + ')">'
        + '<polyline fill="none" stroke="' + lineColor + '" stroke-width="2" points="' + polyPts + '"/>'
        + '<polygon fill="' + lineColor + '" fill-opacity="0.08" points="' + bgPts + '"/>'
        + dot
        + '</svg>';
      if (containers[i]) containers[i].innerHTML = svg;
    }
    _refreshOpenMarketTrend();
  }).catch(function(){});
}
/** 渲染大盘30日K线（迷你蜡烛图） */
var _marketKlineData = [];
/** 构建K线SVG（迷你版，仅蜡烛） */
function _buildKlineSvg(kl, w, h, onClickIdx) {
  if (!kl || kl.length < 2) return '';
  var mn = Infinity, mx = -Infinity;
  for (var i = 0; i < kl.length; i++) {
    if (kl[i].l < mn) mn = kl[i].l;
    if (kl[i].h > mx) mx = kl[i].h;
  }
  var range = mx - mn || 1;
  var pad = 2;
  var cw = w - pad * 2, ch = h - pad * 2;
  var n = kl.length;
  var candleW = cw / n;
  var bodyW = Math.max(candleW * 0.6, 1.2);
  var parts = [];
  for (var i = 0; i < n; i++) {
    var k = kl[i];
    var up = k.c >= k.o;
    var color = up ? '#ef5350' : '#66bb6a';
    var x = pad + i * candleW + candleW / 2;
    var yHigh = pad + (1 - (k.h - mn) / range) * ch;
    var yLow = pad + (1 - (k.l - mn) / range) * ch;
    var yO = pad + (1 - (k.o - mn) / range) * ch;
    var yC = pad + (1 - (k.c - mn) / range) * ch;
    var bodyTop = Math.min(yO, yC), bodyBot = Math.max(yO, yC);
    var bodyH = Math.max(bodyBot - bodyTop, 1);
    parts.push('<line x1="' + x.toFixed(1) + '" y1="' + yHigh.toFixed(1) + '" x2="' + x.toFixed(1) + '" y2="' + yLow.toFixed(1) + '" stroke="' + color + '" stroke-width="1"/>');
    parts.push('<rect x="' + (x - bodyW / 2).toFixed(1) + '" y="' + bodyTop.toFixed(1) + '" width="' + bodyW.toFixed(1) + '" height="' + bodyH.toFixed(1) + '" fill="' + color + '"/>');
  }
  return '<svg width="' + w + '" height="' + h + '" viewBox="0 0 ' + w + ' ' + h + '" style="display:block;cursor:pointer;" onclick="showMarketKline(' + onClickIdx + ')">' + parts.join('') + '</svg>';
}
function _renderMarketKlines() {
  fetch(API + '/api/market-kline?_t=' + Date.now()).then(function(r){ return r.json(); }).then(function(d){
    if (!d.ok || !d.klines) return;
    _marketKlineData = d.klines;
    _paintMarketKlines();
  }).catch(function(){});
}
function _paintMarketKlines() {
  if (!_marketKlineData.length) return;
  var containers = document.querySelectorAll('.marketKline');
  for (var i = 0; i < _marketKlineData.length; i++) {
    var kl = _marketKlineData[i].klines || [];
    var svg = _buildKlineSvg(kl, 160, 36, i);
    if (containers[i]) containers[i].innerHTML = svg;
  }
}
/** 大盘K线周期：默认近1月，支持 1月/3月/6月/1年/2年/3年 */
var _MARKET_KLINE_PERIODS = [
  ['1m', '近1月'], ['3m', '近3月'], ['6m', '近6月'],
  ['1y', '近1年'], ['2y', '近2年'], ['3y', '近3年']
];
var _marketKlineModal = { idx: 0, name: '', period: '1m', cache: {} };

function _setMarketKlineActive(period) {
  var btns = document.querySelectorAll('#mktKRangeBtns button');
  for (var i = 0; i < btns.length; i++) {
    var on = btns[i].getAttribute('data-period') === period;
    btns[i].style.borderColor = on ? '#42a5f5' : '#444';
    btns[i].style.color = on ? '#fff' : '#ccc';
    btns[i].style.background = on ? 'rgba(66,165,245,0.15)' : 'rgba(255,255,255,0.04)';
  }
}

function showMarketKline(idx) {
  var t = _marketKlineData[idx];
  if (!t || !t.klines || t.klines.length < 2) return;
  _marketKlineModal.idx = idx;
  _marketKlineModal.name = t.name;
  _marketKlineModal.period = '1m';
  _marketKlineModal.cache = {};
  var btnHtml = '';
  for (var i = 0; i < _MARKET_KLINE_PERIODS.length; i++) {
    var p = _MARKET_KLINE_PERIODS[i];
    btnHtml += '<button data-period="' + p[0] + '" onclick="switchMarketKlinePeriod(\'' + p[0] + '\')" style="margin:0 3px;padding:3px 12px;border-radius:4px;border:1px solid #444;background:rgba(255,255,255,0.04);color:#ccc;font-size:12px;cursor:pointer;">' + p[1] + '</button>';
  }
  var backdrop = document.getElementById('trendBackdrop');
  if (!backdrop) {
    backdrop = document.createElement('div');
    backdrop.id = 'trendBackdrop';
    backdrop.style.cssText = 'position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,0.6);z-index:99998;display:flex;align-items:center;justify-content:center;';
    document.body.appendChild(backdrop);
  }
  backdrop.style.display = 'flex';
  backdrop.onclick = function(){ backdrop.style.display = 'none'; };
  backdrop.innerHTML = '<div style="background:#1a1a1a;border:1px solid #333;border-radius:8px;padding:16px;max-width:800px;width:96%;" onclick="event.stopPropagation();">'
    + '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">'
    + '<span id="mktKTitle" style="color:#e0e0e0;font-size:15px;font-weight:600;">' + t.name + ' - 近1月K线</span>'
    + '<span onclick="document.getElementById(\'trendBackdrop\').style.display=\'none\'" style="cursor:pointer;color:#555;font-size:20px;">&times;</span></div>'
    + '<div style="text-align:center;margin-bottom:6px;" id="mktKRangeBtns">' + btnHtml + '</div>'
    + '<div id="mktTooltip" style="text-align:center;font-size:13px;color:#e0e0e0;min-height:22px;margin-bottom:6px;">\u79fb\u52a8\u9f20\u6807\u67e5\u770b\u8be6\u60c5</div>'
    + '<div id="mktKBody" style="min-height:260px;text-align:center;color:#888;padding-top:110px;">加载中...</div>'
    + '</div>';
  switchMarketKlinePeriod('1m');
}

function switchMarketKlinePeriod(period) {
  _marketKlineModal.period = period;
  _setMarketKlineActive(period);
  var body = document.getElementById('mktKBody');
  if (!body) return;
  var key = _marketKlineModal.idx + ':' + period;
  var cached = _marketKlineModal.cache[key];
  if (cached) { _renderMarketKlineBody(cached); return; }
  body.innerHTML = '<div style="padding-top:110px;color:#888;">加载中...</div>';
  fetch(API + '/api/market-kline?period=' + encodeURIComponent(period) + '&_t=' + Date.now())
    .then(function(r){ return r.json(); })
    .then(function(d){
      if (!d.ok || !d.klines || !d.klines.length) throw new Error(d.error || 'K线数据为空');
      var item = d.klines[_marketKlineModal.idx];
      if (!item || !item.klines || item.klines.length < 2) throw new Error('K线数据不足');
      _marketKlineModal.cache[key] = item;
      if (_marketKlineModal.period !== period) return;
      _renderMarketKlineBody(item);
    })
    .catch(function(err){
      if (_marketKlineModal.period !== period) return;
      body.innerHTML = '<div style="padding-top:110px;color:#ef5350;">' + htmlEscape(err.message || '加载失败') + '</div>';
    });
}

function _renderMarketKlineBody(t) {
  var body = document.getElementById('mktKBody');
  if (!body) return;
  var kl = t.klines || [];
  if (kl.length < 2) { body.innerHTML = '<div style="padding-top:110px;color:#888;">K线数据不足</div>'; return; }
  var name = t.name || _marketKlineModal.name;
  var label = t.period_label || '';
  var title = document.getElementById('mktKTitle');
  if (title) title.textContent = name + ' - ' + label + 'K线';
  var mn = Infinity, mx = -Infinity;
  for (var i = 0; i < kl.length; i++) {
    if (kl[i].l < mn) mn = kl[i].l;
    if (kl[i].h > mx) mx = kl[i].h;
  }
  var range = mx - mn || 1;
  var vMax = 0;
  for (var i = 0; i < kl.length; i++) if (kl[i].v > vMax) vMax = kl[i].v;
  vMax = vMax || 1;
  var w = 720, h = 420, pad = 44, cw = w - pad * 2;
  var ch = 240, vh = 80, vGap = 24;
  var n = kl.length;
  var candleW = cw / n;
  var bodyW = Math.max(candleW * 0.62, 0.8);
  var parts = [];
  // 水平参考线（价格区）
  var gridRows = 5;
  for (var g = 0; g <= gridRows; g++) {
    var gy = pad + g / gridRows * ch;
    var gv = mx - range * g / gridRows;
    parts.push('<line x1="' + pad + '" y1="' + gy.toFixed(1) + '" x2="' + (pad + cw) + '" y2="' + gy.toFixed(1) + '" stroke="rgba(255,255,255,0.06)" stroke-width="1"/>');
    parts.push('<text x="' + (pad - 4) + '" y="' + (gy + 3).toFixed(1) + '" font-size="10" fill="#777" text-anchor="end">' + gv.toFixed(0) + '</text>');
  }
  // 蜡烛 + 成交量柱
  var pts = [];
  for (var i = 0; i < n; i++) {
    var k = kl[i];
    var up = k.c >= k.o;
    var color = up ? '#ef5350' : '#66bb6a';
    var x = pad + i * candleW + candleW / 2;
    var yHigh = pad + (1 - (k.h - mn) / range) * ch;
    var yLow = pad + (1 - (k.l - mn) / range) * ch;
    var yO = pad + (1 - (k.o - mn) / range) * ch;
    var yC = pad + (1 - (k.c - mn) / range) * ch;
    var bodyTop = Math.min(yO, yC), bodyBot = Math.max(yO, yC);
    var bodyH = Math.max(bodyBot - bodyTop, 1);
    parts.push('<line x1="' + x.toFixed(1) + '" y1="' + yHigh.toFixed(1) + '" x2="' + x.toFixed(1) + '" y2="' + yLow.toFixed(1) + '" stroke="' + color + '" stroke-width="1"/>');
    parts.push('<rect x="' + (x - bodyW / 2).toFixed(1) + '" y="' + bodyTop.toFixed(1) + '" width="' + bodyW.toFixed(1) + '" height="' + bodyH.toFixed(1) + '" fill="' + color + '"/>');
    // 成交量柱
    var vTop = pad + ch + vGap;
    var vH = Math.max(k.v / vMax * vh, 0.5);
    parts.push('<rect x="' + (x - bodyW / 2).toFixed(1) + '" y="' + (vTop + vh - vH).toFixed(1) + '" width="' + bodyW.toFixed(1) + '" height="' + vH.toFixed(1) + '" fill="' + color + '" fill-opacity="0.45"/>');
    pts.push({x: x, idx: i, k: k});
  }
  // 分隔线
  parts.push('<line x1="' + pad + '" y1="' + (pad + ch + vGap - 6).toFixed(1) + '" x2="' + (pad + cw) + '" y2="' + (pad + ch + vGap - 6).toFixed(1) + '" stroke="rgba(255,255,255,0.1)" stroke-width="1"/>');
  parts.push('<text x="' + (pad + 4) + '" y="' + (pad + ch + vGap - 10).toFixed(1) + '" font-size="10" fill="#777">成交量</text>');
  // 十字光标
  parts.push('<line id="mktKCrossX" x1="0" y1="0" x2="0" y2="0" stroke="#888" stroke-width="1" stroke-dasharray="4,3" opacity="0"/>');
  parts.push('<line id="mktKCrossY" x1="0" y1="0" x2="0" y2="0" stroke="#888" stroke-width="1" stroke-dasharray="4,3" opacity="0"/>');
  body.innerHTML = '<svg id="mktKSvg" width="' + w + '" height="' + h + '" viewBox="0 0 ' + w + ' ' + h + '" style="display:block;margin:0 auto;background:transparent;cursor:crosshair;max-width:100%;height:auto;">' + parts.join('') + '</svg>';
  var svg = document.getElementById('mktKSvg');
  var crossX = document.getElementById('mktKCrossX');
  var crossY = document.getElementById('mktKCrossY');
  var tooltip = document.getElementById('mktTooltip');
  svg.onmousemove = function(e) {
    var rect = svg.getBoundingClientRect();
    var scaleX = w / rect.width;
    var scaleY = h / rect.height;
    var mouseX = (e.clientX - rect.left) * scaleX;
    var mouseY = (e.clientY - rect.top) * scaleY;
    var nearest = pts[0];
    for (var k = 1; k < pts.length; k++) {
      if (Math.abs(pts[k].x - mouseX) < Math.abs(nearest.x - mouseX)) nearest = pts[k];
    }
    var kk = nearest.k;
    // 最后一根用行情的昨收做基准，和看板涨跌保持完全一致；
    // 其余K线仍用前一根收盘价。
    var prevC = (nearest.idx === kl.length - 1 && t.prev_close)
      ? t.prev_close
      : (kl[nearest.idx - 1] ? kl[nearest.idx - 1].c : kk.o);
    var chg = kk.c - prevC;
    var pct = prevC ? (chg / prevC * 100) : 0;
    var sign = chg >= 0 ? '+' : '';
    var color = chg >= 0 ? '#ef5350' : '#66bb6a';
    tooltip.innerHTML = '<span style="color:#aaa;">' + kk.d + '</span> '
      + '<span style="color:#aaa;">开</span><span style="font-family:Consolas;color:#e0e0e0;">' + kk.o.toFixed(2) + '</span> '
      + '<span style="color:#aaa;">高</span><span style="font-family:Consolas;color:#e0e0e0;">' + kk.h.toFixed(2) + '</span> '
      + '<span style="color:#aaa;">低</span><span style="font-family:Consolas;color:#e0e0e0;">' + kk.l.toFixed(2) + '</span> '
      + '<span style="color:#aaa;">收</span><span style="font-family:Consolas;color:#e0e0e0;">' + kk.c.toFixed(2) + '</span> '
      + '<span style="font-family:Consolas;color:' + color + ';font-weight:600;">' + sign + chg.toFixed(2) + '</span> '
      + '<span style="font-family:Consolas;color:' + color + ';">' + sign + pct.toFixed(2) + '%</span> '
      + '<span style="color:#aaa;">量</span><span style="font-family:Consolas;color:#e0e0e0;">' + (kk.v / 100000000).toFixed(1) + '亿</span>';
    crossX.setAttribute('x1', nearest.x); crossX.setAttribute('x2', nearest.x);
    crossX.setAttribute('y1', pad); crossX.setAttribute('y2', pad + ch + vGap + vh);
    crossX.setAttribute('opacity', '0.5');
    crossY.setAttribute('y1', mouseY.toFixed(1));
    crossY.setAttribute('y2', mouseY.toFixed(1));
    crossY.setAttribute('x1', pad); crossY.setAttribute('x2', pad + cw);
    crossY.setAttribute('opacity', '0.5');
  };
  svg.onmouseleave = function() {
    crossX.setAttribute('opacity', '0');
    crossY.setAttribute('opacity', '0');
    tooltip.innerHTML = '\u79fb\u52a8\u9f20\u6807\u67e5\u770b\u8be6\u60c5';
  };
}
/** 大盘分时折线图弹窗 */
function showMarketTrend(idx) {
  _activeMarketTrendIndex = idx;
  var t = _marketTrendData[idx];
  if (!t) return;
  var ptsData = t.points || t.closes.map(function(c, i){ return {close: c, offset: i / (t.closes.length-1) * 240}; });
  var closes = ptsData.map(function(p){ return p.close; });
  if (!closes || closes.length < 2) return;
  var name = t.name;
  // 把实时现价纳入Y轴范围，确保圆点不被裁剪
  var allPrices = closes.slice();
  if (t.current_price !== undefined) allPrices.push(t.current_price);
  var mn = allPrices[0], mx = allPrices[0];
  for (var k = 1; k < allPrices.length; k++) {
    if (allPrices[k] < mn) mn = allPrices[k];
    if (allPrices[k] > mx) mx = allPrices[k];
  }
  var range = mx - mn || 1;
  var maxOff = 240;
  var w = 480, h = 220, pad = 30, cw = w - pad * 2, ch = h - pad * 2;
  var pts = [];
  for (var i = 0; i < ptsData.length; i++) {
    var off = ptsData[i].offset !== undefined ? ptsData[i].offset : i / (ptsData.length - 1) * maxOff;
    var x = pad + off / maxOff * cw;
    var y = pad + ch - (closes[i] - mn) / range * ch;
    pts.push({x: x, y: y, idx: i, val: closes[i], off: off, time: ptsData[i].t || ''});
  }
  var basePrice = t.pre_close || closes[0];
  // 用实时现价判定颜色，与显示数值一致
  var latestPrice = t.current_price !== undefined ? t.current_price : closes[closes.length - 1];
  var lineColor = latestPrice >= basePrice ? '#ef5350' : '#66bb6a';
  var polyPts = pts.map(function(p){ return p.x.toFixed(1) + ',' + p.y.toFixed(1); }).join(' ');
  // 画实时现价标记线 + 圆点
  var currentDot = '';
  if (t.current_price !== undefined) {
    var lastP = pts[pts.length - 1];
    var dotY = pad + ch - (t.current_price - mn) / range * ch;
    currentDot = '<circle cx="' + lastP.x.toFixed(1) + '" cy="' + dotY.toFixed(1) + '" r="4" fill="' + lineColor + '" stroke="#fff" stroke-width="1"/>'
      + '<line x1="' + pad + '" y1="' + dotY.toFixed(1) + '" x2="' + (pad + cw) + '" y2="' + dotY.toFixed(1) + '" stroke="' + lineColor + '" stroke-width="1" stroke-dasharray="4,3" opacity="0.4"/>';
  }
  var svgHtml = '<svg id="mktTrendSvg" width="' + w + '" height="' + h + '" viewBox="0 0 ' + w + ' ' + h + '" style="display:block;margin:0 auto;background:transparent;cursor:crosshair;">'
    + '<polyline fill="none" stroke="' + lineColor + '" stroke-width="2" points="' + polyPts + '"/>'
    + '<polygon fill="' + lineColor + '" fill-opacity="0.08" points="' + polyPts + ' ' + (pad+cw) + ',' + (pad+ch) + ' ' + pad + ',' + (pad+ch) + '"/>'
    + currentDot
    + '<line id="mktCrosshair" x1="0" y1="0" x2="0" y2="0" stroke="#888" stroke-width="1" stroke-dasharray="4,3" opacity="0"/>'
    + '</svg>';
  var backdrop = document.getElementById('trendBackdrop');
  if (!backdrop) {
    backdrop = document.createElement('div');
    backdrop.id = 'trendBackdrop';
    backdrop.style.cssText = 'position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,0.6);z-index:99998;display:flex;align-items:center;justify-content:center;';
    backdrop.onclick = function(){ backdrop.style.display = 'none'; _activeMarketTrendIndex = -1; };
    document.body.appendChild(backdrop);
  }
  backdrop.style.display = 'flex';
  backdrop.innerHTML = '<div style="background:#1a1a1a;border:1px solid #333;border-radius:8px;padding:16px;max-width:550px;width:90%;" onclick="event.stopPropagation();">'
    + '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">'
    + '<span style="color:#e0e0e0;font-size:15px;font-weight:600;">' + name + ' - 今日分时走势</span>'
    + '<span onclick="document.getElementById(\'trendBackdrop\').style.display=\'none\';_activeMarketTrendIndex=-1;" style="cursor:pointer;color:#555;font-size:20px;">&times;</span></div>'
    + '<div id="mktTooltip" style="text-align:center;font-size:13px;color:#e0e0e0;min-height:22px;margin-bottom:6px;">\u79fb\u52a8\u9f20\u6807\u67e5\u770b\u8be6\u60c5</div>'
    + svgHtml + '</div>';
  var svg = document.getElementById('mktTrendSvg');
  var crosshair = document.getElementById('mktCrosshair');
  var tooltip = document.getElementById('mktTooltip');
  svg.onmousemove = function(e) {
    var rect = svg.getBoundingClientRect();
    var scaleX = w / rect.width;
    var mouseX = (e.clientX - rect.left) * scaleX;
    var nearest = pts[0];
    for (var k = 1; k < pts.length; k++) {
      if (Math.abs(pts[k].x - mouseX) < Math.abs(nearest.x - mouseX)) nearest = pts[k];
    }
    var pointPrice = nearest.val;
    var pointBase = t.pre_close || closes[0];
    var timeStr = nearest.time ? nearest.time.slice(11, 16) : '';
    if (nearest.idx === pts.length - 1 && _latestMarketIsTrading) {
      var liveQuote = _latestMarketIndices.find(function(item){ return item.symbol === t.symbol; });
      if (liveQuote && typeof liveQuote.price === 'number' && isFinite(liveQuote.price)) {
        pointPrice = liveQuote.price;
        if (typeof liveQuote.prev_close === 'number' && liveQuote.prev_close > 0) {
          pointBase = liveQuote.prev_close;
        }
        var liveTime = new Date();
        timeStr = ('0' + liveTime.getHours()).slice(-2) + ':' + ('0' + liveTime.getMinutes()).slice(-2);
      }
    }
    var openVal = pointBase;
    var chg = pointPrice - openVal;
    var pct = openVal ? (chg / openVal * 100) : 0;
    var sign = chg >= 0 ? '+' : '';
    var color = chg >= 0 ? '#ef5350' : '#66bb6a';
    tooltip.innerHTML = '<span style="color:#aaa;">' + timeStr + '</span> '
      + '<span style="font-family:Consolas;color:#e0e0e0;">' + pointPrice.toFixed(2) + '</span> '
      + '<span style="font-family:Consolas;color:' + color + ';font-weight:600;">' + sign + chg.toFixed(2) + '</span> '
      + '<span style="font-family:Consolas;color:' + color + ';">' + sign + pct.toFixed(2) + '%</span>';
    crosshair.setAttribute('x1', nearest.x);
    crosshair.setAttribute('x2', nearest.x);
    crosshair.setAttribute('y1', pad);
    crosshair.setAttribute('y2', pad + ch);
    crosshair.setAttribute('opacity', '0.6');
  };
  svg.onmouseleave = function() {
    crosshair.setAttribute('opacity', '0');
    tooltip.innerHTML = '\u79fb\u52a8\u9f20\u6807\u67e5\u770b\u8be6\u60c5';
  };
}

// ── 大盘看板：页面加载立即拉取行情，再检测交易时间决定是否开启定时刷新 ──
loadMarketIndices();
_loadScoreCurves();  // 预取评分曲线，评分明细弹窗直接可用
// 大盘30日K线：页面加载立即渲染（非交易时段也显示最近30日；交易时段再定时刷新）
_renderMarketKlines();
(function _initMarketTimer() {
  fetch(API + '/api/check-trade-time?_t=' + Date.now()).then(function(r){ return r.json(); }).then(function(d){
    if (!d.ok) return;
    _isTradingTime = d.is_trading === true;
    // 从服务端恢复偏好设置
    _loadPrefs();
    if (_isTradingTime) {
      _marketTimer = setInterval(loadMarketIndices, 5000);    // 大盘涨跌(指数) 5s 更新
      // 分时折线 30s；30日K线低频(5分钟)即可，避免频繁请求
      setInterval(_renderMarketSparklines, 30000);
      setInterval(_renderMarketKlines, 300000);
    } else if (d.next_check_seconds > 0) {
      setTimeout(function(){
        _isTradingTime = true;
        loadMarketIndices();
        _marketTimer = setInterval(loadMarketIndices, 5000);
        setInterval(_renderMarketSparklines, 30000);
        setInterval(_renderMarketKlines, 300000);
      }, d.next_check_seconds * 1000);
    }
  }).catch(function(){
    // 检测失败则持续重试（大盘定时器依赖这个结果）
    setTimeout(_initMarketTimer, 5000);
  });
})();
/** 从服务端加载偏好设置 */
function _loadPrefs() {
  fetch(API + '/api/prefs').then(function(r){ return r.json(); }).then(function(d){
    if (!d.ok || !d.prefs) return;
    var savedInterval = parseInt(d.prefs.fundRefreshInterval, 10);
    if (savedInterval && [60,120,300,600,1800].indexOf(savedInterval) >= 0) {
      _autoRefreshInterval = savedInterval;
      var sel = document.getElementById('fundRefreshInterval');
      if (sel) sel.value = savedInterval;
    }
    if (_isTradingTime && d.prefs.fundAutoRefresh === '1') toggleAutoRefresh();
  }).catch(function(){});
}

// ── 表格横向滚动冻结左侧标识列（自选: 代码+名称, 优选: #+基金）──
function freezeLeftColumns() {
  ['fundFullTable', 'recommendFullTable'].forEach(function(containerId) {
    var container = document.getElementById(containerId);
    if (!container) return;
    var table = container.querySelector('table');
    if (!table || table.dataset.frozen) return;
    var headRow = table.querySelector('thead tr');
    if (!headRow) return;
    var headCells = headRow.querySelectorAll('th');
    if (!headCells.length) return;
    var n = 2;  // 冻结前 2 列
    var widths = [];
    for (var i = 0; i < n && i < headCells.length; i++) {
      widths.push(headCells[i].getBoundingClientRect().width);
    }
    var rows = table.querySelectorAll('tr');
    rows.forEach(function(tr) {
      var cells = tr.querySelectorAll('th, td');
      var acc = 0;
      for (var i = 0; i < n && i < cells.length; i++) {
        var cell = cells[i];
        cell.style.position = 'sticky';
        cell.style.left = acc + 'px';
        cell.style.zIndex = tr.tagName === 'TH' ? '3' : '2';
        cell.style.background = tr.tagName === 'TH' ? '#2a2a2a' : '#12121e';
        cell.style.minWidth = widths[i] + 'px';
        cell.style.boxShadow = '2px 0 3px rgba(0,0,0,0.25)';
        acc += widths[i];
      }
    });
    table.dataset.frozen = '1';
  });
}
// 监听表格容器内容变化（覆盖所有 innerHTML 更新点），自动冻结首列
(function initTableFreeze() {
  ['fundFullTable', 'recommendFullTable'].forEach(function(id) {
    var el = document.getElementById(id);
    if (!el) return;
    new MutationObserver(function() { freezeLeftColumns(); })
      .observe(el, { childList: true, subtree: true });
  });
  setTimeout(freezeLeftColumns, 1200);
  setTimeout(freezeLeftColumns, 4000);
})();

function setupDragSort() {
  var tbody = document.querySelector('#fundFullTable table tbody');
  if (!tbody) return;
  var rows = tbody.querySelectorAll('tr');
  for (var i = 0; i < rows.length; i++) {
    rows[i].draggable = true;
    rows[i].style.cursor = 'grab';
    rows[i].ondragstart = function(e) {
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('text/plain', Array.from(tbody.children).indexOf(this));
      this.style.opacity = '0.4';
    };
    rows[i].ondragend = function(e) {
      this.style.opacity = '1';
      document.querySelectorAll('#fundFullTable table tbody tr').forEach(function(r) { r.style.borderBottom = ''; r.style.background = ''; });
    };
    rows[i].ondragover = function(e) {
      e.preventDefault();
      e.dataTransfer.dropEffect = 'move';
      document.querySelectorAll('#fundFullTable table tbody tr').forEach(function(r) { r.style.borderBottom = ''; r.style.background = ''; });
      this.style.borderBottom = '2px solid #42a5f5';
      this.style.background = 'rgba(66,165,245,0.08)';
    };
    rows[i].ondragleave = function(e) {
      this.style.borderBottom = '';
      this.style.background = '';
    };
    rows[i].ondrop = function(e) {
      e.preventDefault();
      this.style.borderBottom = '';
      this.style.background = '';
      var fromIdx = parseInt(e.dataTransfer.getData('text/plain'));
      if (isNaN(fromIdx)) return;
      var allRows = Array.from(tbody.children);
      var toIdx = allRows.indexOf(this);
      if (fromIdx === toIdx) return;
      // 获取重排后的 code 顺序
      var codes = [];
      for (var j = 0; j < allRows.length; j++) {
        var codeCell = allRows[j].querySelector('td:first-child');
        if (codeCell) { codes.push(codeCell.textContent.trim()); }
      }
      // 交换
      var item = codes.splice(fromIdx, 1)[0];
      codes.splice(toIdx, 0, item);
      // 发送到后端保存
      fetch(API + '/api/reorder-funds', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({codes: codes}),
      }).then(function(r){ return r.json(); }).then(function(d){
        if (d.ok) { /* 重刷表格以反映新顺序 */ loadFundTable(); }
      });
    };
  }
}

// 加载自选基金表（独立刷新用）
function loadFundTable() {
  var ct = document.getElementById('fundFullTable');
  if (!ct) return;
  ct.innerHTML = '<p style="padding:12px 4px;color:#666;">⏳ 加载中…</p>';
  fetch(API + '/api/fund-table' + '?_t=' + Date.now()).then(function(r){ return r.ok ? r.text() : null; }).then(function(h){
    if (h && h.indexOf('<tbody>') > 0) { ct.innerHTML = h; document.getElementById('fundFullTableCard').style.display = ''; setupDragSort(); }
    else if (h) { ct.innerHTML = h; document.getElementById('fundFullTableCard').style.display = ''; }
  });
}

async function loadHeartbeat() {
  const r = await fetch(API + '/api/heartbeat?_t=' + Date.now());
  const d = await r.json();
  if (!d.ok) return;
  const hb = d.heartbeats || {};
  // 给每个正在运行的任务的行加一个"运行中"标记
  document.querySelectorAll('.feature-row').forEach(row => {
    const name = row.dataset.taskId;
    if (name && hb[name]) {
      row.querySelector('.feature-running').textContent = '▶ 运行中';
      row.querySelector('.feature-running').style.display = 'inline';
    } else if (name) {
      row.querySelector('.feature-running').textContent = '';
      row.querySelector('.feature-running').style.display = 'none';
    }
  });
}
setInterval(loadFeatures, 30000);




var ALL_DIM_KEYS = ['y1','m3','m1','sharpe','win_rate','profit_ratio','sortino','recovery','sy6','sy3','max_dd','rate','scale','annual_return','institutional','f5','sy2','volatility','calmar','max_loss_days','td'];
var DIM_INFO = {
  'y1': {name:'近1年收益',desc:'近1个自然年净值复利收益(约243个交易日)',cat:'perf'},
  'm3': {name:'近3月收益',desc:'近66个交易日净值复利收益',cat:'perf'},
  'm1': {name:'近1月收益',desc:'近22个交易日净值复利收益',cat:'perf'},
  'f5': {name:'近一周收益',desc:'最近5个交易日净值复利收益',cat:'perf'},
  'sy6': {name:'近6月收益',desc:'近6个自然月净值复利收益(约119个交易日)',cat:'perf'},
  'sy2': {name:'近2年收益',desc:'近2个自然年净值复利收益(约484个交易日)',cat:'perf'},
  'sy3': {name:'近3年收益',desc:'近3个自然年净值复利收益(约728个交易日)',cat:'perf'},
  'annual_return': {name:'年化收益率',desc:'基于全部净值(约3年)的年化复合收益',cat:'perf'},
  'max_dd': {name:'最大回撤',desc:'基于全部净值(约3年)的最大回撤',cat:'risk'},
  'volatility': {name:'波动率',desc:'基于全部净值(约3年)的年化波动率',cat:'risk'},
  'max_loss_days': {name:'最大连跌天数',desc:'全部净值(约3年)最长连续下跌天数',cat:'risk'},
  'sharpe': {name:'夏普比率',desc:'超额年化收益÷年化波动率',cat:'quality'},
  'sortino': {name:'索提诺比率',desc:'超额年化收益÷下行波动率',cat:'quality'},
  'profit_ratio': {name:'盈亏比',desc:'平均盈利÷平均亏损(全部净值)',cat:'quality'},
  'win_rate': {name:'上行胜率',desc:'赚钱交易日占比(全部净值)',cat:'quality'},
  'recovery': {name:'修复系数',desc:'区间总收益÷最大回撤',cat:'quality'},
  'calmar': {name:'卡玛比率',desc:'年化收益÷最大回撤',cat:'quality'},
  'rate': {name:'费率',desc:'申购费率(%)',cat:'other'},
  'scale': {name:'基金规模',desc:'基金规模(亿)',cat:'other'},
  'institutional': {name:'机构持有比例',desc:'机构持有比例(%)',cat:'other'},
  'td': {name:'当日涨跌',desc:'当日实时涨跌幅(盘中估算/收盘净值)',cat:'perf'},
};
// 支持按窗口（计算周期）的维度：全部/近1年/近2年/近3年
var _WINDOW_DIMS = ['max_dd','volatility','max_loss_days','sharpe','sortino','calmar','recovery','win_rate','profit_ratio','annual_return'];
var _WINDOW_OPTS = [['all','全部'],['1y','近1年'],['2y','近2年'],['3y','近3年']];
function _windowSelectHtml(key, cur) {
  if (_WINDOW_DIMS.indexOf(key) < 0) return '<span style="color:#444;">—</span>';
  cur = cur || 'all';
  var opts = _WINDOW_OPTS.map(function(o){ return '<option value="' + o[0] + '"' + (o[0]===cur?' selected':'') + '>' + o[1] + '</option>'; }).join('');
  return '<select onchange="markDimsDirty()" style="background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:4px;color:#ccc;padding:2px 4px;font-size:11px;">' + opts + '</select>';
}
function _dimDesc(key, desc, lookback) {
  if (_WINDOW_DIMS.indexOf(key) < 0) return desc;
  var lb = lookback || 'all';
  var lbl = {'all':'全部(约3年)', '1y':'近1年', '2y':'近2年', '3y':'近3年'}[lb] || '全部(约3年)';
  var base = {
    max_dd:'基于'+lbl+'净值的最大回撤',
    volatility:'基于'+lbl+'净值的年化波动率',
    max_loss_days: lbl+'最长连续下跌天数',
    sharpe:'超额年化收益÷年化波动率(基于'+lbl+'净值)',
    sortino:'超额年化收益÷下行波动率(基于'+lbl+'净值)',
    calmar:'年化收益÷最大回撤(基于'+lbl+'净值)',
    recovery:'区间总收益÷最大回撤(基于'+lbl+'净值)',
    win_rate:'赚钱交易日占比(基于'+lbl+'净值)',
    profit_ratio:'平均盈利÷平均亏损(基于'+lbl+'净值)',
    annual_return:'基于'+lbl+'净值的年化复合收益'
  };
  return base[key] || desc;
}
_CAT_NAMES = {perf:'📈 收益表现', risk:'🛡️ 风险指标', quality:'⭐ 收益性价比', other:'📋 基金特征'};
_CAT_ORDER = ['perf','risk','quality','other'];


// ── 20 个维度的默认评分曲线断点 ──────────────
// 与 fund_scoring.py 的 _DEFAULT_CURVES 保持一致
_DEFAULT_CURVES = {
  y1:              [[-40,0], [-20,15], [-10,25], [0,40], [5,55], [10,68], [20,82], [35,93], [50,100]],
  m3:              [[-40,0], [-20,12], [-10,25], [0,40], [5,55], [10,68], [20,82], [35,93], [50,100]],
  m1:              [[-25,0], [-15,12], [-8,25], [0,40], [3,55], [6,68], [12,83], [20,95], [30,100]],
  f5:              [[-15,0], [-8,12], [-3,25], [0,40], [1,55], [3,72], [5,86], [8,96], [12,100]],
  sy6:             [[-50,0], [-25,12], [-10,25], [0,40], [8,55], [18,70], [35,85], [60,96], [80,100]],
  sy2:             [[-60,0], [-25,15], [0,35], [25,55], [50,72], [100,90], [200,100]],
  sy3:             [[-80,0], [-30,15], [0,35], [40,55], [80,72], [150,90], [250,100]],
  annual_return:   [[-30,0], [-15,12], [-5,28], [0,40], [5,55], [10,70], [20,85], [35,96], [50,100]],
  sharpe:          [[-1,0], [0,25], [0.5,45], [1,65], [1.5,82], [2,92], [3,100]],
  sortino:         [[-1,0], [0,25], [0.5,45], [1,65], [1.5,82], [2,92], [3,100]],
  profit_ratio:    [[0,0], [0.5,15], [1,50], [1.5,70], [2,85], [3,100]],
  win_rate:        [[30,0], [40,12], [45,28], [50,48], [55,68], [60,84], [65,94], [70,100]],
  recovery:        [[-2,0], [0,25], [0.5,45], [1,65], [1.5,78], [2,88], [3,96], [5,100]],
  max_dd:          [[0,100], [5,90], [10,75], [15,60], [20,45], [30,25], [45,10], [60,0]],
  volatility:      [[5,100], [10,90], [15,75], [20,58], [30,35], [45,12], [60,0]],
  calmar:          [[-2,0], [0,25], [0.5,45], [1,65], [1.5,80], [2,90], [3,97], [5,100]],
  max_loss_days:   [[0,100], [3,85], [5,70], [8,50], [12,30], [20,10], [30,0]],
  rate:            [[0,100], [0.15,80], [0.5,40], [1.5,0]],
  scale:           [[0,0], [1,70], [20,100], [50,70], [100,30]],
  institutional:   [[5,10], [30,50], [60,90]],
  td:              [[-5,0], [-2,40], [0,60], [2,80], [5,100]],
};

// 把后端返回的 curve 转成 JS 断点数组，没有则用默认
var _scoringCurveMode = 'absolute';
var _storedDimCurvesByKey = {};
function _updateCurveModeUi() {
  var select = document.getElementById('scoringCurveMode');
  var hint = document.getElementById('curveModeHint');
  if (select) select.value = _scoringCurveMode;
  if (!hint) return;
  var hints = {
    absolute: '固定质量锚点，分数不随当前推荐样本池变化。',
    relative: '按当前推荐与自选样本映射分位，样本变化会改变分数。',
    custom_absolute: '使用手工曲线按固定标准评分，不随样本池变化。'
  };
  hint.textContent = hints[_scoringCurveMode] || hints.absolute;
}

function _getCurvePoints(dimKey, serverCurve) {
  if (_scoringCurveMode !== 'absolute' && serverCurve && serverCurve.points && serverCurve.points.length >= 2) {
    return serverCurve.points;
  }
  var def = _DEFAULT_CURVES[dimKey];
  return def ? def.map(function(p){ return [p[0], p[1]]; }) : [[0,0],[100,100]];
}


async function loadDims(customDims, customMode) {
  var dims;
  if (customDims) {
    dims = customDims;
    if (customMode) _scoringCurveMode = customMode;
    _storedDimCurvesByKey = {};
    dims.forEach(function(dim){
      if (dim.curve && dim.curve.points) _storedDimCurvesByKey[dim.key] = JSON.parse(JSON.stringify(dim.curve));
    });
  } else {
    const r = await fetch(API + '/api/dims');
    const d = await r.json();
    if (!d.ok || !d.dims) return;
    dims = d.dims;
    _scoringCurveMode = ['absolute', 'relative', 'custom_absolute'].indexOf(d.curve_mode) >= 0 ? d.curve_mode : 'absolute';
    _storedDimCurvesByKey = {};
    dims.forEach(function(dim){
      if (dim.curve && dim.curve.points) _storedDimCurvesByKey[dim.key] = JSON.parse(JSON.stringify(dim.curve));
    });
  }
  _updateCurveModeUi();
  const el = document.getElementById('dimsList');
  if (!el) return;
  const allKeys = ['y1','m3','m1','sharpe','win_rate','profit_ratio','sortino','recovery','sy6','sy3','max_dd','rate','scale','annual_return','institutional','f5','sy2','volatility','calmar','max_loss_days'];
  const usedKeys = dims.map(function(x){ return x.key; });
  
  el.innerHTML = '<div style="overflow-x:auto;"><table style="width:100%;border-collapse:collapse;font-size:11px;" id="dimsTable"><thead><tr style="background:#2a2a2a;">'
    + '<th style="padding:4px 6px;text-align:left;color:#888;border-bottom:1px solid #333;">开关</th>'
    + '<th style="padding:4px 6px;text-align:left;color:#888;border-bottom:1px solid #333;">维度</th>'
    + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #333;">权重</th>'
    + '<th style="padding:4px 6px;text-align:left;color:#888;border-bottom:1px solid #333;">说明</th>'
    + '<th style="padding:4px 6px;text-align:center;color:#888;border-bottom:1px solid #333;">窗口</th>'
    + '<th style="padding:4px 6px;text-align:center;color:#888;border-bottom:1px solid #333;">曲线</th>'
    + '<th style="padding:4px 6px;text-align:center;color:#888;border-bottom:1px solid #333;"></th>'
    + '</tr></thead><tbody>'
    + function() {
        var cats = {};
        dims.forEach(function(dim) {
            var cat = dim.category || DIM_INFO[dim.key]?.cat || '';
            if (!cats[cat]) cats[cat] = [];
            cats[cat].push(dim);
        });
        var html = '';
        _CAT_ORDER.forEach(function(cat) {
            var items = cats[cat];
            if (!items || items.length === 0) return;
            html += '<tr style="background:rgba(255,255,255,0.03);"><td colspan="6" style="padding:8px 6px 4px;font-size:12px;color:#888;letter-spacing:1px;border-bottom:none;">' + (_CAT_NAMES[cat] || cat) + '</td></tr>';
            items.forEach(function(dim) {
                const pct = Math.round(dim.weight * 100);
                const pts = _getCurvePoints(dim.key, dim.curve);
                html += '<tr>'
          + '<td style="padding:3px 6px;text-align:center;border-bottom:1px solid #333;"><input type="checkbox" ' + (dim.enabled !== false ? 'checked' : '') + ' onchange="markDimsDirty()"></td>'
          + '<td style="padding:3px 6px;border-bottom:1px solid #333;color:#e0e0e0;">' + htmlEscape(dim.name) + '<br><span style="color:#555;font-size:10px;font-family:Consolas;">' + htmlEscape(dim.key) + '</span></td>'
          + '<td style="padding:3px 6px;border-bottom:1px solid #333;text-align:right;"><input type="number" min="0" max="100" value="' + pct + '" style="width:50px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:4px;color:#e0e0e0;padding:2px 6px;text-align:right;font-family:Consolas;font-size:12px;" onchange="markDimsDirty()">%</td>'
          + '<td style="padding:3px 6px;border-bottom:1px solid #333;color:#666;font-size:11px;">' + htmlEscape(_dimDesc(dim.key, dim.desc, dim.lookback)) + '</td>'
          + '<td style="padding:3px 6px;border-bottom:1px solid #333;text-align:center;">' + _windowSelectHtml(dim.key, dim.lookback) + '</td>'
          + '<td style="padding:3px 6px;text-align:center;border-bottom:1px solid #333;"><button onclick="toggleCurveEditor(this)" style="background:none;border:none;color:#42a5f5;cursor:pointer;font-size:14px;" title="调整评分曲线">📐</button></td>'
          + '<td style="padding:3px 6px;text-align:center;border-bottom:1px solid #333;"><button onclick="removeDim(this)" style="background:none;border:none;color:#ef5350;cursor:pointer;font-size:14px;">✖</button></td>'
          + '</tr>'
          + '<tr class="curve-edit-row" style="display:none;background:rgba(255,255,255,0.02);">'
          + '<td colspan="7" style="padding:6px 12px;">'
          + '<div style="font-size:11px;color:#888;margin-bottom:4px;">评分曲线断点（输入值 → 得分）；编辑后使用自定义绝对曲线</div>'
          + '<div style="display:flex;gap:12px;align-items:flex-start;">'
          + '<table style="border-collapse:collapse;font-size:11px;" id="curve-tbl-' + dim.key + '">'
          + pts.map(function(p, j) {
            return '<tr><td style="padding:2px 4px;"><input type="number" step="any" value="' + p[0] + '" style="width:70px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:3px;color:#e0e0e0;padding:2px 4px;font-family:Consolas;font-size:11px;" onchange="markCurveDirty();drawCurvePreview(\'' + dim.key + '\')"> →</td><td style="padding:2px 4px;"><input type="number" step="any" value="' + p[1] + '" style="width:60px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:3px;color:#e0e0e0;padding:2px 4px;font-family:Consolas;font-size:11px;" onchange="markCurveDirty();drawCurvePreview(\'' + dim.key + '\')"></td><td style="padding:2px 4px;">' + (j > 0 ? '<button onclick="this.closest(\'tr\').remove();markCurveDirty();drawCurvePreview(\'' + dim.key + '\')" style="background:none;border:none;color:#ef5350;cursor:pointer;font-size:12px;">✖</button>' : '') + '</td></tr>';
          }).join('')
          + '<tr><td colspan="3" style="padding:2px 4px;"><button onclick="addCurvePoint(this,\'' + dim.key + '\')" style="background:none;border:1px dashed rgba(255,255,255,0.2);border-radius:3px;color:#888;padding:2px 10px;font-size:10px;cursor:pointer;">+ 添加断点</button></td></tr>'
          + '</table>'
          + '<div id="curve-preview-' + dim.key + '" style="flex:1;min-width:0;"></div>'
          + '</div>'
          + '</td></tr>';
            });
        });
        return html;
    }()
    + '</tbody></table></div>'
    + '<div id="addDimArea" style="padding:8px 4px;text-align:center;"></div>';
  renderAddDimBtn();
  updateDimsTotal();
  // 重置按钮为绿色（未修改状态）
  var saveBtn = document.getElementById('dimsSaveBtn');
  if (saveBtn) saveBtn.style.background = 'linear-gradient(135deg,#66bb6a,#43a047)';
}

function updateDimsTotal() {
  var total = 0;
  document.querySelectorAll('#dimsTable tbody tr').forEach(function(row) {
    var cb = row.querySelector('input[type=checkbox]');
    var inp = row.querySelector('td:nth-child(3) input[type=number]');
    if (cb && inp && cb.checked) total += parseInt(inp.value) || 0;
  });
  var el = document.getElementById('dimsTotal');
  if (!el) {
    el = document.createElement('div');
    el.id = 'dimsTotal';
    el.style.cssText = 'text-align:right;padding:4px 4px 8px;font-size:12px;';
    document.getElementById('addDimArea').before(el);
  }
  var color = total === 100 ? '#66bb6a' : '#ef5350';
  el.innerHTML = '合计: <span style="font-weight:600;color:' + color + ';">' + total + '%</span>';
}
function renderAddDimBtn() {
  const area = document.getElementById('addDimArea');
  if (!area) return;
  const rows = document.querySelectorAll('#dimsTable tbody tr');
  const used = [];
  rows.forEach(function(r){ const s=r.querySelector('td:nth-child(2) span'); if(s) used.push(s.textContent); });
  const avail = ALL_DIM_KEYS.filter(function(k){ return used.indexOf(k) < 0; });
  if (avail.length === 0) {
    area.innerHTML = '<span style="font-size:11px;color:#555;">已包含所有维度</span>';
    return;
  }
  area.innerHTML = '<select id="addDimSelect" style="background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.15);border-radius:4px;color:#ccc;padding:4px 8px;font-size:12px;">'
    + avail.map(function(k){ return '<option value="' + k + '">' + DIM_INFO[k].name + ' (' + k + ')</option>'; }).join('')
    + '</select> '
    + '<button onclick="doAddDim()" style="background:rgba(255,255,255,0.05);border:1px dashed rgba(255,255,255,0.2);border-radius:6px;color:#888;padding:6px 16px;font-size:12px;cursor:pointer;">+ 添加</button>';
}

function doAddDim() {
  const sel = document.getElementById('addDimSelect');
  if (!sel) return;
  const key = sel.value;
  const info = DIM_INFO[key];
  if (!info) return;
  const tbody = document.querySelector('#dimsTable tbody');
  const tr = document.createElement('tr');
  const pts = _getCurvePoints(key, null);
  tr.innerHTML = '<td style="padding:3px 6px;text-align:center;border-bottom:1px solid #333;"><input type="checkbox" checked onchange="markDimsDirty()"></td>'
    + '<td style="padding:3px 6px;border-bottom:1px solid #333;color:#e0e0e0;">' + htmlEscape(info.name) + '<br><span style="color:#555;font-size:10px;font-family:Consolas;">' + htmlEscape(key) + '</span></td>'
    + '<td style="padding:3px 6px;border-bottom:1px solid #333;text-align:right;"><input type="number" min="0" max="100" value="5" style="width:50px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:4px;color:#e0e0e0;padding:2px 6px;text-align:right;font-family:Consolas;font-size:12px;" onchange="markDimsDirty()">%</td>'
    + '<td style="padding:3px 6px;border-bottom:1px solid #333;color:#666;font-size:11px;">' + htmlEscape(info.desc) + '</td>'
    + '<td style="padding:3px 6px;border-bottom:1px solid #333;text-align:center;">' + _windowSelectHtml(key, 'all') + '</td>'
    + '<td style="padding:3px 6px;text-align:center;border-bottom:1px solid #333;"><button onclick="toggleCurveEditor(this)" style="background:none;border:none;color:#42a5f5;cursor:pointer;font-size:14px;" title="调整评分曲线">📐</button></td>'
    + '<td style="padding:3px 6px;text-align:center;border-bottom:1px solid #333;"><button onclick="removeDim(this)" style="background:none;border:none;color:#ef5350;cursor:pointer;font-size:14px;">✖</button></td>';
  tbody.appendChild(tr);
  // 添加曲线编辑子行
  var curveSubRow = document.createElement('tr');
  curveSubRow.className = 'curve-edit-row';
  curveSubRow.style.cssText = 'display:none;background:rgba(255,255,255,0.02);';
  var pts2 = _getCurvePoints(key, null);
  curveSubRow.innerHTML = '<td colspan="7" style="padding:6px 12px;">'
    + '<div style="font-size:11px;color:#888;margin-bottom:4px;">评分曲线断点（输入值 → 得分）</div>'
    + '<div style="display:flex;gap:12px;align-items:flex-start;">'
    + '<table style="border-collapse:collapse;font-size:11px;" id="curve-tbl-' + key + '">'
    + pts2.map(function(p, j) {
      return '<tr><td style="padding:2px 4px;"><input type="number" step="any" value="' + p[0] + '" style="width:70px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:3px;color:#e0e0e0;padding:2px 4px;font-family:Consolas;font-size:11px;" onchange="markDimsDirty();drawCurvePreview(\'' + key + '\')"> →</td><td style="padding:2px 4px;"><input type="number" step="any" value="' + p[1] + '" style="width:60px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:3px;color:#e0e0e0;padding:2px 4px;font-family:Consolas;font-size:11px;" onchange="markDimsDirty();drawCurvePreview(\'' + key + '\')"></td><td style="padding:2px 4px;">' + (j > 0 ? '<button onclick="this.closest(\'tr\').remove();markDimsDirty();drawCurvePreview(\'' + key + '\')" style="background:none;border:none;color:#ef5350;cursor:pointer;font-size:12px;">✖</button>' : '') + '</td></tr>';
    }).join('')
    + '<tr><td colspan="3" style="padding:2px 4px;"><button onclick="addCurvePoint(this,\'' + key + '\')" style="background:none;border:1px dashed rgba(255,255,255,0.2);border-radius:3px;color:#888;padding:2px 10px;font-size:10px;cursor:pointer;">+ 添加断点</button></td></tr>'
    + '</table>'
    + '<div id="curve-preview-' + key + '" style="flex:1;min-width:0;"></div>'
    + '</div>'
    + '</td></tr>';
  tbody.appendChild(curveSubRow);
  renderAddDimBtn();
  updateDimsTotal();
  markDimsDirty();
}
function removeDim(btn) {
  var row = btn.closest('tr');
  var subRow = row.nextElementSibling;
  if (subRow && subRow.classList.contains('curve-edit-row')) subRow.remove();
  row.remove();
  markDimsDirty();
  renderAddDimBtn();
}

function markDimsDirty() {
  updateDimsTotal();
  document.getElementById('dimsSaveBtn').style.background = 'linear-gradient(135deg,#ef5350,#e53935)';
}
function markCurveDirty() {
  _scoringCurveMode = 'custom_absolute';
  _updateCurveModeUi();
  markDimsDirty();
}
async function setScoringCurveMode(mode) {
  if (['absolute', 'relative', 'custom_absolute'].indexOf(mode) < 0) return;
  var select = document.getElementById('scoringCurveMode');
  if (select) select.disabled = true;
  try {
    const r = await fetch(API + '/api/dims/curve-mode', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({mode: mode})
    });
    const d = await r.json();
    if (!d.ok) throw new Error(d.error || '模式切换失败');
    _scoringCurveMode = d.curve_mode;
    await loadDims();
    showMsg('✔ 评分口径已切换，正在刷新分数', 'ok');
    _refreshTablesWithProgress(null, null, null, function(){
      showMsg('✔ 评分口径和推荐分数已更新', 'ok');
    });
  } catch(e) {
    showMsg('✖ ' + (e.message || '评分模式切换失败'), 'fail');
    await loadDims();
  } finally {
    if (select) select.disabled = false;
  }
}
function toggleCurveEditor(btn) {
  var row = btn.closest('tr');
  var curveRow = row.nextElementSibling;
  if (curveRow && curveRow.classList.contains('curve-edit-row')) {
    var showing = curveRow.style.display === 'none';
    curveRow.style.display = showing ? 'table-row' : 'none';
    if (showing) {
      // 获取曲线 key
      var keyEl = row.querySelector('td:nth-child(2) span');
      if (keyEl) drawCurvePreview(keyEl.textContent);
    }
  }
}
// 曲线图表状态注册表（避免重复绑定事件）
_curveChartState = {};
_curveDragInited = false;
_curveDragData = null;
// 全局级拖拽事件（只绑一次）
document.addEventListener('mousemove', function(evt) {
  if (!_curveDragData) return;
  var st = _curveChartState[_curveDragData.key];
  if (!st) return;
  var rect = st.svg.getBoundingClientRect();
  var scX = st.W / rect.width, scY = st.H / rect.height;
  var mx = (evt.clientX - rect.left) * scX;
  var my = (evt.clientY - rect.top) * scY;
  var idx = _curveDragData.idx;
  function rx2(px) { return Math.round((st.xMin + (px - st.pad.l) / (st.W - st.pad.l - st.pad.r) * (st.xMax - st.xMin)) * 100) / 100; }
  function ry2(py) { return Math.max(0, Math.min(100, Math.round((st.yMax - (py - st.pad.t) / (st.H - st.pad.t - st.pad.b) * (st.yMax - st.yMin)) * 100) / 100)); }
  var newX = rx2(mx);
  var newY = ry2(my);
  if (idx > 0) { var pv = st.pts[idx-1][0]; if (newX < pv) newX = pv; }
  if (idx < st.pts.length - 1) { var nv = st.pts[idx+1][0]; if (newX > nv) newX = nv; }
  st.pts[idx] = [newX, newY];
  if (st.inputsList && st.inputsList[idx]) {
    st.inputsList[idx].xInp.value = newX;
    st.inputsList[idx].yInp.value = newY;
  }
  markCurveDirty(_curveDragData.key);
  // 拖拽重绘（不重建DOM）
  var pathD = st.pts.map(function(p, i) { return (i === 0 ? 'M' : 'L') + st.sx(p[0]).toFixed(1) + ',' + st.sy(p[1]).toFixed(1); }).join(' ');
  st.path.setAttribute('d', pathD);
  st.circles.forEach(function(c, i) {
    if (i < st.pts.length) { c.setAttribute('cx', st.sx(st.pts[i][0]).toFixed(1)); c.setAttribute('cy', st.sy(st.pts[i][1]).toFixed(1)); }
  });
  st.labels.forEach(function(t, i) {
    if (i < st.pts.length) { t.setAttribute('x', st.sx(st.pts[i][0]).toFixed(1)); t.textContent = st.pts[i][0]; }
  });
});
document.addEventListener('mouseup', function() {
  if (_curveDragData) {
    var st = _curveChartState[_curveDragData.key];
    if (st && st.svg) st.svg.style.cursor = '';
    _curveDragData = null;
  }
});

function addCurvePoint(btn, key) {
  var tbl = document.getElementById('curve-tbl-' + key);
  if (!tbl) return;
  var rows = tbl.querySelectorAll('tr');
  var lastVal = 100, lastScore = 100;
  for (var i = rows.length - 1; i >= 0; i--) {
    var inputs = rows[i].querySelectorAll('input[type=number]');
    if (inputs.length >= 2) {
      lastVal = parseFloat(inputs[0].value) + 10;
      lastScore = parseFloat(inputs[1].value);
      break;
    }
  }
  var newRow = document.createElement('tr');
  newRow.innerHTML = '<td style="padding:2px 4px;"><input type="number" step="any" value="' + lastVal + '" style="width:70px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:3px;color:#e0e0e0;padding:2px 4px;font-family:Consolas;font-size:11px;" onchange="markCurveDirty();drawCurvePreview(\'' + key + '\')"> →</td>'
    + '<td style="padding:2px 4px;"><input type="number" step="any" value="' + lastScore + '" style="width:60px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:3px;color:#e0e0e0;padding:2px 4px;font-family:Consolas;font-size:11px;" onchange="markCurveDirty();drawCurvePreview(\'' + key + '\')"></td>'
    + '<td style="padding:2px 4px;"><button onclick="this.closest(\'tr\').remove();markCurveDirty();drawCurvePreview(\'' + key + '\')" style="background:none;border:none;color:#ef5350;cursor:pointer;font-size:12px;">✖</button></td>';
  tbl.querySelector('tr:last-child').before(newRow);
  markCurveDirty();
  drawCurvePreview(key);
}

function drawCurvePreview(key) {
  var container = document.getElementById('curve-preview-' + key);
  if (!container) return;
  var tbl = document.getElementById('curve-tbl-' + key);
  if (!tbl) return;
  // 读取断点数据
  var pts = [];
  var inputsList = [];
  var rows = tbl.querySelectorAll('tr');
  for (var i = 0; i < rows.length; i++) {
    var inputs = rows[i].querySelectorAll('input[type=number]');
    if (inputs.length >= 2) {
      var x = parseFloat(inputs[0].value);
      var y = parseFloat(inputs[1].value);
      if (!isNaN(x) && !isNaN(y)) { pts.push([x, y]); inputsList.push({xInp:inputs[0], yInp:inputs[1]}); }
    }
  }
  if (pts.length < 2) { container.innerHTML = ''; return; }
  var W = 560, H = 200, pad = {t:14, r:12, b:26, l:42};
  var xMin = pts[0][0], xMax = pts[pts.length - 1][0];
  var yMin = 0, yMax = 100;
  if (xMax === xMin) xMax = xMin + 1;
  function sv(v, lo, hi, a, b) { return a + (v - lo) / (hi - lo) * (b - a); }
  function sx(v) { return sv(v, xMin, xMax, pad.l, W - pad.r); }
  function sy(v) { return sv(v, yMax, yMin, pad.t, H - pad.b); }
  function rx(px) { return Math.round((xMin + (px - pad.l) / (W - pad.l - pad.r) * (xMax - xMin)) * 100) / 100; }
  function ry(py) { return Math.max(0, Math.min(100, Math.round((yMax - (py - pad.t) / (H - pad.t - pad.b) * (yMax - yMin)) * 100) / 100)); }
  var svgId = 'curve-svg-' + key;

  // 创建/重建完整 SVG
  var pathD = pts.map(function(p, i) { return (i === 0 ? 'M' : 'L') + sx(p[0]).toFixed(1) + ',' + sy(p[1]).toFixed(1); }).join(' ');
  var gridHtml = '';
  for (var g = 0; g <= 100; g += 20) {
    var gy = sy(g);
    gridHtml += '<line x1="' + pad.l + '" y1="' + gy + '" x2="' + (W - pad.r) + '" y2="' + gy + '" stroke="rgba(255,255,255,0.05)" stroke-width="1"/>';
  }
  var dotsHtml = pts.map(function(p, i) {
    return '<circle data-idx="' + i + '" cx="' + sx(p[0]).toFixed(1) + '" cy="' + sy(p[1]).toFixed(1) + '" r="7" fill="#42a5f5" stroke="#fff" stroke-width="2" style="cursor:grab;"/>';
  }).join('');
  var labelsHtml = pts.map(function(p) {
    return '<text class="clbl" x="' + sx(p[0]).toFixed(1) + '" y="' + (H - 3) + '" text-anchor="middle" fill="#aaa" font-size="9" font-family="Consolas">' + p[0] + '</text>';
  }).join('');
  container.innerHTML = '<svg id="' + svgId + '" width="' + W + '" height="' + H + '" viewBox="0 0 ' + W + ' ' + H + '" style="background:rgba(0,0,0,0.3);border-radius:6px;width:100%;">'
    + '<rect x="0" y="0" width="' + W + '" height="' + H + '" fill="none"/>'
    + gridHtml
    + '<path class="cpath" d="' + pathD + '" fill="none" stroke="#42a5f5" stroke-width="2.5" stroke-linejoin="round"/>'
    + dotsHtml
    + '<text x="' + (W - 4) + '" y="14" text-anchor="end" fill="#888" font-size="9" font-family="Consolas">100</text>'
    + '<text x="' + (W - 4) + '" y="' + (H - 6) + '" text-anchor="end" fill="#888" font-size="9" font-family="Consolas">0</text>'
    + labelsHtml
    + '</svg>';

  // 缓存 DOM 引用用于拖拽更新
  var svgEl = document.getElementById(svgId);
  var pathEl = svgEl.querySelector('.cpath');
  var circleEls = svgEl.querySelectorAll('circle');
  var labelEls = svgEl.querySelectorAll('.clbl');
  _curveChartState[key] = {
    svg: svgEl, path: pathEl, circles: circleEls, labels: labelEls,
    pts: pts, inputsList: inputsList,
    W:W, H:H, pad:pad, xMin:xMin, xMax:xMax, yMin:yMin, yMax:yMax,
    sx: sx, sy: sy,
  };

  // mousedown：每个 SVG 独立绑定
  if (!svgEl._dragBound) {
    svgEl._dragBound = true;
    svgEl.addEventListener('mousedown', function(evt) {
      var t = evt.target;
      if (t.tagName === 'circle' && t.hasAttribute('data-idx')) {
        _curveDragData = {idx: parseInt(t.getAttribute('data-idx')), key: key};
        this.style.cursor = 'grabbing';
        evt.preventDefault();
      }
    });
  }
}


/** 刷新推荐表和自选表，通过 progFill/progPct/progText 显示td刷新进度 */
async function _refreshTablesWithProgress(progFill, progPct, progText, onDone) {
  try {
    var poll = setInterval(function() {
      fetch(API + '/api/heartbeat?_t=' + Date.now()).then(function(r){ return r.json(); }).then(function(hb) {
        if (!hb.ok) return;
        var recHb = hb.heartbeats && hb.heartbeats['recommend-td-refresh'];
        if (recHb) {
          var p = recHb.total > 0 ? Math.round(recHb.progress / recHb.total * 100) : 0;
          if (progFill) progFill.style.width = Math.min(p, 99) + '%';
          if (progPct) progPct.textContent = p + '%';
          if (progText) progText.textContent = '📋 刷新涨跌 ' + (recHb.detail || '') + ' | ' + p + '%';
        }
      }).catch(function(){});
    }, 800);
    // 并发启动自选表请求（不阻塞下方补算轮询），就绪后渲染
    var ftPromise = fetch(API + '/api/fund-table' + '?_t=' + Date.now()).then(function(r){ return r.ok ? r.text() : null; }).catch(function(){ return null; });
    // 等待后台补算窗口指标完成（改维度窗口时），再刷新推荐表
    var t0 = Date.now();
    while (Date.now() - t0 < 120000) {
      var bf = null;
      try {
        var hb2 = await fetch(API + '/api/heartbeat?_t=' + Date.now()).then(function(r){ return r.json(); });
        bf = hb2 && hb2.heartbeats && hb2.heartbeats['fund-backfill'];
      } catch(e) {}
      if (!bf) break; // 无补算任务或已完成
      var bp = bf.total > 0 ? Math.round(bf.progress / bf.total * 100) : 0;
      if (progFill) progFill.style.width = Math.min(bp, 99) + '%';
      if (progPct) progPct.textContent = bp + '%';
      if (progText) progText.textContent = '🔧 补算窗口指标 ' + (bf.detail || '') + ' | ' + bp + '%';
      await new Promise(function(r){ setTimeout(r, 1200); });
    }
    // 渲染自选表（已就绪）
    try { var ftH = await ftPromise; if (ftH) { if (ftH.indexOf('<tbody>') > 0) { var ftE = document.getElementById('fundFullTable'); if (ftE) { ftE.innerHTML = ftH; document.getElementById('fundFullTableCard').style.display = ''; setupDragSort(); } } else { var ftE2 = document.getElementById('fundFullTable'); if (ftE2) { ftE2.innerHTML = ftH; document.getElementById('fundFullTableCard').style.display = ''; } } } } catch(e) {}
    // 刷新推荐表（补算后按新窗口评分）
    var rtR = await fetch(API + '/api/recommend-table' + '?_t=' + Date.now());
    if (rtR.ok) { var rtH = await rtR.text(); if (rtH.indexOf('<tbody>') > 0) { var rtE = document.getElementById('recommendFullTable'); if (rtE) { rtE.innerHTML = rtH; document.getElementById('recommendFullTableCard').style.display = ''; } } else if (rtH) { var rtE2 = document.getElementById('recommendFullTable'); if (rtE2) { rtE2.innerHTML = rtH; document.getElementById('recommendFullTableCard').style.display = ''; } } }
    clearInterval(poll);
  } catch(e) {}
  if (onDone) onDone();
}


async function saveDims() {
  const btn = document.getElementById('dimsSaveBtn');
  const progArea = document.getElementById('saveProgressArea');
  const progFill = document.getElementById('saveProgressFill');
  const progPct = document.getElementById('saveProgressPct');
  const progText = document.getElementById('saveProgressText');
  if (btn) { btn.disabled = true; btn.textContent = '⏳ 保存中'; }
  if (progArea) progArea.style.display = '';
  if (progFill) progFill.style.width = '30%';
  if (progPct) progPct.textContent = '30%';
  if (progText) progText.textContent = '正在保存...';
  const rows = document.querySelectorAll('#dimsTable tbody tr');
  const dims = [];
  rows.forEach(function(row) {
    var cb = row.querySelector('input[type=checkbox]');
    if (!cb) return;
    var num = row.querySelector('input[type=number]');
    var key = row.querySelector('td:nth-child(2) span').textContent;
    var name = row.querySelector('td:nth-child(2)').textContent.replace(key,'').trim();
    if (name.endsWith('\n')) name = name.slice(0,-1).trim();
    const desc = row.querySelectorAll('td')[3].textContent;
    var lbTd = row.querySelectorAll('td')[4];
    var lbSel = lbTd ? lbTd.querySelector('select') : null;
    const lookback = lbSel ? lbSel.value : 'all';
    var curvePoints = null;
    var curveRow = row.nextElementSibling;
    if (curveRow && curveRow.classList.contains('curve-edit-row')) {
      var inpRows = curveRow.querySelectorAll('table tr');
      var pts = [];
      for (var j = 0; j < inpRows.length; j++) {
        var inputs = inpRows[j].querySelectorAll('input[type=number]');
        if (inputs.length >= 2) {
          var x = parseFloat(inputs[0].value);
          var y = parseFloat(inputs[1].value);
          if (!isNaN(x) && !isNaN(y)) pts.push([x, y]);
        }
      }
      if (pts.length >= 2) curvePoints = {points: pts};
    }
    if (_scoringCurveMode === 'absolute' && _storedDimCurvesByKey[key]) {
      curvePoints = _storedDimCurvesByKey[key];
    }
    var cat = DIM_INFO[key]?.cat || '';
    dims.push({name: name, key: key, weight: parseInt(num.value) / 100, enabled: cb.checked, desc: _dimDesc(key, desc, lookback), lookback: lookback, curve: curvePoints, category: cat});
  });
  try {
    if (progFill) progFill.style.width = '60%';
    if (progPct) progPct.textContent = '60%';
    if (progText) progText.textContent = '正在保存...';
    const controller = new AbortController();
    const timeout = setTimeout(function() { controller.abort(); }, 30000);
    const r = await fetch(API + '/api/dims', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({dims: dims, curve_mode: _scoringCurveMode}),
      signal: controller.signal,
    });
    clearTimeout(timeout);
    const d = await r.json();
    if (progFill) progFill.style.width = '100%';
    if (progPct) progPct.textContent = '100%';
    if (progText) progText.textContent = '保存完成';
    if (d.ok) {
      showMsg('✔ 权重已保存', 'ok');
      if (progText) progText.textContent = '✔ 保存完成，刷新表格...';
      if (btn) { btn.textContent = '⏳ 刷新表格'; }
      // 权重变更后刷新评分表格（缓存已被服务端清除）
      _refreshTablesWithProgress(progFill, progPct, progText, function() {
        if (progFill) progFill.style.width = '100%';
        if (progPct) progPct.textContent = '100%';
        if (progText) progText.textContent = '✔ 刷新完成';
        if (btn) { btn.disabled = false; btn.textContent = '💾 保存权重'; btn.style.background = 'linear-gradient(135deg,#66bb6a,#43a047)'; }
        try { loadDims(); } catch(e) {}
        setTimeout(function() {
          if (progArea) progArea.style.display = 'none';
          if (progFill) progFill.style.width = '0%';
          if (progPct) progPct.textContent = '0%';
        }, 2000);
      });
    } else {
      if (progFill) progFill.style.width = '0%';
      if (progPct) progPct.textContent = '0%';
      if (progText) progText.textContent = '';
      if (btn) { btn.disabled = false; btn.textContent = '💾 保存权重'; btn.style.background = 'linear-gradient(135deg,#66bb6a,#43a047)'; }
      showMsg('✖ ' + (d.error || '保存失败'), 'fail');
    }
  } catch(e) {
    if (progFill) progFill.style.width = '0%';
    if (progPct) progPct.textContent = '0%';
    if (progText) progText.textContent = '';
    if (btn) { btn.disabled = false; btn.textContent = '💾 保存权重'; btn.style.background = 'linear-gradient(135deg,#66bb6a,#43a047)'; }
    if (progArea) progArea.style.display = 'none';
    showMsg('✖ 保存失败' + (e.name === 'AbortError' ? '（超时）' : ''), 'fail');
  }
}

async function resetDims() {
  if (!confirm('确定重置为默认权重配置？')) return;
  function _defCurve(k) { var c = _DEFAULT_CURVES[k]; return c ? {points: c.map(function(p){return [p[0],p[1]]})} : null; }
  const defaults = [
    {name:'近3月收益',key:'m3',weight:0.12,enabled:true,desc:'近66个交易日净值复利收益，中期趋势',curve:_defCurve('m3'),category:'perf'},
    {name:'近1月收益',key:'m1',weight:0.15,enabled:true,desc:'近22个交易日净值复利收益，捕捉短期动量',curve:_defCurve('m1'),category:'perf'},
    {name:'近1年收益',key:'y1',weight:0.09,enabled:true,desc:'近1个自然年净值复利收益(约243个交易日)，反映一年表现',curve:_defCurve('y1'),category:'perf'},
    {name:'近一周收益',key:'f5',weight:0.03,enabled:true,desc:'最近5个交易日净值复利收益，捕捉短期动量',curve:_defCurve('f5'),category:'perf'},
    {name:'近6月收益',key:'sy6',weight:0.06,enabled:true,desc:'近6个自然月净值复利收益(约119个交易日)',curve:_defCurve('sy6'),category:'perf'},
    {name:'近2年收益',key:'sy2',weight:0.05,enabled:true,desc:'近2个自然年净值复利收益(约484个交易日)，填补中期维度',curve:_defCurve('sy2'),category:'perf'},
    {name:'近3年收益',key:'sy3',weight:0.07,enabled:true,desc:'近3个自然年净值复利收益(约728个交易日)，看穿越牛熊能力',curve:_defCurve('sy3'),category:'perf'},
    {name:'年化收益率',key:'annual_return',weight:0.04,enabled:true,desc:'基于全部净值(约3年)的年化复合收益',curve:_defCurve('annual_return'),category:'perf'},
    {name:'最大回撤',key:'max_dd',weight:0.10,enabled:true,desc:'基于全部净值(约3年)的最大回撤',curve:_defCurve('max_dd'),category:'risk'},
    {name:'波动率',key:'volatility',weight:0.03,enabled:true,desc:'基于全部净值(约3年)的年化波动率，衡量震荡幅度',curve:_defCurve('volatility'),category:'risk'},
    {name:'最大连跌天数',key:'max_loss_days',weight:0.02,enabled:true,desc:'全部净值(约3年)最长连续下跌天数',curve:_defCurve('max_loss_days'),category:'risk'},
    {name:'夏普比率',key:'sharpe',weight:0.06,enabled:true,desc:'超额年化收益÷年化波动率',curve:_defCurve('sharpe'),category:'quality'},
    {name:'索提诺比率',key:'sortino',weight:0.06,enabled:true,desc:'超额年化收益÷下行波动率，更贴近风险感受',curve:_defCurve('sortino'),category:'quality'},
    {name:'盈亏比',key:'profit_ratio',weight:0.07,enabled:true,desc:'平均盈利÷平均亏损，>1说明赚比亏多',curve:_defCurve('profit_ratio'),category:'quality'},
    {name:'上行胜率',key:'win_rate',weight:0.07,enabled:true,desc:'赚钱交易日占总交易日比例',curve:_defCurve('win_rate'),category:'quality'},
    {name:'修复系数',key:'recovery',weight:0.04,enabled:true,desc:'区间总收益÷最大回撤，衡量跌后恢复能力',curve:_defCurve('recovery'),category:'quality'},
    {name:'卡玛比率',key:'calmar',weight:0.03,enabled:true,desc:'年化收益÷最大回撤，衡量收益/风险比',curve:_defCurve('calmar'),category:'quality'},
    {name:'费率',key:'rate',weight:0.03,enabled:true,desc:'申购费率(%)，越低越好',curve:_defCurve('rate'),category:'other'},
    {name:'基金规模',key:'scale',weight:0.02,enabled:true,desc:'基金规模(亿)，1~50亿最理想',curve:_defCurve('scale'),category:'other'},
    {name:'机构持有比例',key:'institutional',weight:0.02,enabled:true,desc:'机构持有比例(%)，专业机构认可度',curve:_defCurve('institutional'),category:'other'},
    {name:'当日涨跌',key:'td',weight:0.03,enabled:true,desc:'当日实时涨跌幅(盘中估算/收盘净值)，捕捉盘中动量',curve:_defCurve('td'),category:'perf'},
  ];
  const r = await fetch(API + '/api/dims', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({dims: defaults, curve_mode: 'absolute'}),
  });
  const d = await r.json();
  if (d.ok) {
    _scoringCurveMode = 'absolute';
    _updateCurveModeUi();
    showMsg('✔ 已重置为默认配置', 'ok');
    loadDims();
  } else {
    showMsg('✖ ' + (d.error || '重置失败'), 'fail');
  }
}

async function calibrateCurves() {
  if (!confirm('按当前推荐和自选样本的相对分位重建评分曲线，并切换为“样本分位”模式。确定继续？')) return;
  var btn = document.getElementById('calibrateBtn');
  var progArea = document.getElementById('saveProgressArea');
  var progFill = document.getElementById('saveProgressFill');
  var progPct = document.getElementById('saveProgressPct');
  var progText = document.getElementById('saveProgressText');
  if (btn) { btn.disabled = true; btn.textContent = '⏳ 校准中'; }
  if (progArea) progArea.style.display = '';
  if (progFill) progFill.style.width = '30%';
  if (progPct) progPct.textContent = '30%';
  if (progText) progText.textContent = '正在校准...';
  try {
    const r = await fetch(API + '/api/dims/calibrate', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'
    });
    const d = await r.json();
    if (d.ok) {
      showMsg('✔ ' + (d.message || '校准完成'), 'ok');
      if (progFill) progFill.style.width = '100%';
      if (progPct) progPct.textContent = '100%';
      if (progText) progText.textContent = '校准完成，刷新表格...';
      if (btn) btn.textContent = '⏳ 刷新表格';
      // 刷新评分维度显示
      try { loadDims(); } catch(e) {}
      // 刷新表格（缓存已被服务端清除）
      _refreshTablesWithProgress(progFill, progPct, progText, function() {
        if (progFill) progFill.style.width = '100%';
        if (progPct) progPct.textContent = '100%';
        if (progText) progText.textContent = '✔ 刷新完成';
        if (btn) { btn.disabled = false; btn.textContent = '📐 自动校准'; }
        setTimeout(function() {
          if (progArea) progArea.style.display = 'none';
          if (progFill) progFill.style.width = '0%';
          if (progPct) progPct.textContent = '0%';
        }, 2000);
      });
    } else {
      if (progFill) progFill.style.width = '0%';
      if (progPct) progPct.textContent = '0%';
      if (progText) progText.textContent = '';
      if (btn) { btn.disabled = false; btn.textContent = '📐 自动校准'; }
      showMsg('✖ ' + (d.error || '校准失败'), 'fail');
    }
  } catch(e) {
    if (progFill) progFill.style.width = '0%';
    if (progPct) progPct.textContent = '0%';
    if (progText) progText.textContent = '';
    if (btn) { btn.disabled = false; btn.textContent = '📐 自动校准'; }
    showMsg('✖ 校准失败: ' + (e.message || e), 'fail');
  }
}

loadDims();
loadPresets();

// ── 预设管理 ──────────────────────────────────
async function loadPresets() {
  try {
    const r = await fetch(API + '/api/dims-presets');
    const d = await r.json();
    if (!d.ok) return;
    const sel = document.getElementById('presetSelect');
    if (!sel) return;
    sel.innerHTML = Object.keys(d.presets).map(function(name) {
      return '<option value="' + htmlEscape(name) + '">' + htmlEscape(name) + '</option>';
    }).join('');
    if (d.current && d.presets[d.current]) sel.value = d.current;
  } catch(e) {}
}

async function loadPreset() {
  const sel = document.getElementById('presetSelect');
  if (!sel) return;
  const name = sel.value;
  if (!name) return;
  if (!confirm('加载预设将替换当前所有维度配置，确定继续？')) return;
  try {
    const r = await fetch(API + '/api/dims-presets');
    const d = await r.json();
    if (!d.ok) return;
    const preset = d.presets[name];
    if (!preset || !preset.dims) return;
    loadDims(preset.dims, 'custom_absolute');
    // 自动保存到后端
    const saveR = await fetch(API + '/api/dims', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({dims: preset.dims, curve_mode: 'custom_absolute'}),
    });
    const saveD = await saveR.json();
    if (saveD.ok) {
      _scoringCurveMode = 'custom_absolute';
      _updateCurveModeUi();
      showMsg('✔ 已加载并保存预设「' + name + '」', 'ok');
      const btn = document.getElementById('dimsSaveBtn');
      if (btn) btn.style.background = 'linear-gradient(135deg,#66bb6a,#43a047)';
    } else {
      showMsg('✔ 已加载预设，但自动保存失败: ' + (saveD.error || ''), 'fail');
    }
  } catch(e) {}
}

async function savePreset() {
  const sel = document.getElementById('presetSelect');
  if (!sel) return;
  const name = sel.value;
  if (!name || name === '系统默认') {
    showMsg('系统默认预设不可覆盖', 'fail');
    return;
  }
  try {
    const r = await fetch(API + '/api/dims-presets', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({action: 'save', name: name}),
    });
    const d = await r.json();
    if (d.ok) {
      showMsg('✔ 预设已覆盖保存', 'ok');
      loadPresets();
    } else {
      showMsg('✖ ' + (d.error || '保存失败'), 'fail');
    }
  } catch(e) { showMsg('✖ 保存失败', 'fail'); }
}

async function saveAsPreset() {
  const name = prompt('请输入新预设名称：');
  if (!name || !name.trim()) return;
  try {
    const r = await fetch(API + '/api/dims-presets', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({action: 'save_as', name: name.trim()}),
    });
    const d = await r.json();
    if (d.ok) {
      showMsg('✔ 预设已保存', 'ok');
      loadPresets();
    } else {
      showMsg('✖ ' + (d.error || '保存失败'), 'fail');
    }
  } catch(e) { showMsg('✖ 保存失败', 'fail'); }
}

async function deletePreset() {
  const sel = document.getElementById('presetSelect');
  if (!sel) return;
  const name = sel.value;
  if (!name || name === '系统默认') {
    showMsg('系统默认预设不可删除', 'fail');
    return;
  }
  if (!confirm('确定删除预设「' + name + '」？')) return;
  try {
    const r = await fetch(API + '/api/dims-presets', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({action: 'delete', name: name}),
    });
    const d = await r.json();
    if (d.ok) {
      showMsg('✔ 预设已删除', 'ok');
      loadPresets();
    } else {
      showMsg('✖ ' + (d.error || '删除失败'), 'fail');
    }
  } catch(e) { showMsg('✖ 删除失败', 'fail'); }
}

// 加载全市场筛选配置参数
loadRecommendConfig();

async function loadRecommendConfig() {
  try {
    const r = await fetch(API + '/api/recommend-config');
    const d = await r.json();
    if (d.ok && d.config) {
      var el1 = document.getElementById('recTopN');
      if (el1) el1.value = d.config.top_n || 200;
      var el4 = document.getElementById('recShowTop');
      if (el4) el4.value = d.config.show_top || 20;
      var el5 = document.getElementById('recSkipMissingPerf');
      if (el5) el5.checked = d.config.skip_missing_perf !== false;
      var el6 = document.getElementById('recSkipLimited');
      if (el6) el6.checked = d.config.skip_limited === true;
      var el7 = document.getElementById('recRankSort');
      if (el7 && d.config.rank_sort) el7.value = d.config.rank_sort;
      // 加载筛选条件
      var condDiv = document.getElementById('filterConditions');
      if (condDiv) {
        condDiv.innerHTML = '';
        var conditions = d.config.filter_conditions || [];
        if (conditions.length === 0) {
          conditions = [{field: 'y1', op: 'gte', value: 20}];
        }
        conditions.forEach(function(c) { addFilterCondition(c.field, c.op, c.value); });
      }
    }
  } catch(e) {}
}
loadMonitorConfig();
async function loadMonitorConfig() {
  try {
    const r = await fetch(API + '/api/monitor-config');
    const d = await r.json();
    if (!d.ok || !d.config) return;
    var map = {
      mc_alert_drop_once: 'alert_drop_once', mc_alert_jump_once: 'alert_jump_once',
      mc_alert_accum_drop: 'alert_accum_drop', mc_accum_jump: 'accum_jump',
      mc_stock_drop_red: 'stock_alert_drop_red', mc_stock_jump_red: 'stock_alert_jump_red',
      mc_stock_accum_drop_red: 'stock_alert_accum_drop_red', mc_stock_accum_jump_red: 'stock_alert_accum_jump_red',
    };
    for (var elId in map) {
      var el = document.getElementById(elId);
      if (el) el.value = d.config[map[elId]] !== undefined ? d.config[map[elId]] : el.value;
    }
    var pollEl = document.getElementById('mc_poll_interval');
    if (pollEl) pollEl.value = String(d.config.poll_interval_seconds || 600);
  } catch(e) {}
}
async function saveMonitorConfig() {
  var btn = document.querySelector('#monitorConfigArea button');
  if (btn) btn.disabled = true;
  var statusEl = document.getElementById('mcSaveStatus');
  if (statusEl) statusEl.textContent = '保存中...';
  try {
    var body = {
      alert_drop_once: parseFloat(document.getElementById('mc_alert_drop_once').value) || -3,
      alert_jump_once: parseFloat(document.getElementById('mc_alert_jump_once').value) || 5,
      alert_accum_drop: parseFloat(document.getElementById('mc_alert_accum_drop').value) || -7,
      accum_jump: parseFloat(document.getElementById('mc_accum_jump').value) || 10,
      stock_alert_drop_red: parseFloat(document.getElementById('mc_stock_drop_red').value) || -5,
      stock_alert_jump_red: parseFloat(document.getElementById('mc_stock_jump_red').value) || 7,
      stock_alert_accum_drop_red: parseFloat(document.getElementById('mc_stock_accum_drop_red').value) || -10,
      stock_alert_accum_jump_red: parseFloat(document.getElementById('mc_stock_accum_jump_red').value) || 12,
      poll_interval_seconds: parseInt(document.getElementById('mc_poll_interval').value) || 600,
    };
    const r = await fetch(API + '/api/monitor-config', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body),
    });
    const d = await r.json();
    if (d.ok) {
      if (statusEl) { statusEl.textContent = '✔ 已保存'; statusEl.style.color = '#66bb6a'; }
      setTimeout(function() { if (statusEl) statusEl.textContent = ''; }, 3000);
    } else {
      if (statusEl) { statusEl.textContent = '✖ ' + (d.error || '保存失败'); statusEl.style.color = '#ef5350'; }
    }
  } catch(e) {
    if (statusEl) { statusEl.textContent = '✖ 保存失败'; statusEl.style.color = '#ef5350'; }
  }
  if (btn) btn.disabled = false;
}

// ── 推送配置（邮件多收件人 + 企业微信 webhook） ──────────────
function openPushConfig() {
  var old = document.getElementById('pushConfigModal');
  if (old) old.remove();
  var el = document.createElement('div');
  el.id = 'pushConfigModal';
  el.style.cssText = 'position:fixed;inset:0;z-index:10000;background:rgba(0,0,0,0.65);display:flex;align-items:center;justify-content:center;';
  el.innerHTML =
    '<div style="background:#1a1a1a;border:1px solid #333;border-radius:10px;padding:18px;width:520px;max-width:94vw;max-height:84vh;overflow-y:auto;font-size:13px;color:#ccc;box-shadow:0 8px 30px rgba(0,0,0,0.5);">'
    + '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">'
    + '<div style="font-size:15px;font-weight:600;color:#e0e0e0;">📮 推送配置</div>'
    + '<button onclick="closePushConfig()" style="background:none;border:none;color:#888;font-size:18px;cursor:pointer;">✕</button></div>'
    + '<div style="font-size:11px;color:#888;margin-bottom:10px;line-height:1.5;">邮件由 QQ 邮箱 SMTP 发送（发件人/授权码在 <code>.env</code> 的 QQ_EMAIL / QQ_MAIL_AUTH）。下方默认显示<b>当前实际生效</b>的配置：未显式配置收件人时回退到发件邮箱，微信 webhook 未在配置文件中填写时回退 <code>.env</code> 的 WECHAT_WEBHOOK。保存后即固化到配置文件。</div>'
    + '<div id="pcStatus" style="font-size:11px;margin-bottom:8px;">加载中...</div>'
    + '<div style="font-weight:600;color:#ccc;margin:8px 0 4px;">📧 收件邮箱（多个收件人）</div>'
    + '<div id="pcRecipients"></div>'
    + '<button onclick="addRecipientRow()" style="margin-top:6px;background:#333;border:1px solid #555;border-radius:4px;color:#ccc;padding:4px 10px;font-size:12px;cursor:pointer;">＋ 添加邮箱</button>'
    + '<div style="font-weight:600;color:#ccc;margin:12px 0 4px;">💬 企业微信 Webhook</div>'
    + '<input id="pcWebhook" type="text" placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=..." style="width:100%;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:4px;color:#ccc;padding:6px 8px;font-family:Consolas;font-size:12px;box-sizing:border-box;">'
    + '<div style="display:flex;gap:8px;margin-top:14px;align-items:center;flex-wrap:wrap;">'
    + '<button onclick="savePushConfig()" style="background:linear-gradient(135deg,#42a5f5,#1e88e5);border:none;border-radius:6px;color:#fff;padding:6px 16px;font-size:12px;cursor:pointer;">💾 保存</button>'
    + '<button onclick="testPushConfig()" style="background:linear-gradient(135deg,#66bb6a,#43a047);border:none;border-radius:6px;color:#fff;padding:6px 16px;font-size:12px;cursor:pointer;">🚀 发送测试</button>'
    + '<span id="pcSaveStatus" style="font-size:11px;color:#888;"></span></div></div>';
  document.body.appendChild(el);
  loadPushConfig();
}
function closePushConfig() {
  var el = document.getElementById('pushConfigModal');
  if (el) el.remove();
}
function setPcStatus(text, color) {
  var s = document.getElementById('pcStatus');
  if (s) { s.textContent = text; s.style.color = color || '#888'; }
}
function addRecipientRow(email) {
  var box = document.getElementById('pcRecipients');
  if (!box) return;
  var row = document.createElement('div');
  row.style.cssText = 'display:flex;gap:6px;align-items:center;margin-top:4px;';
  var input = document.createElement('input');
  input.type = 'text';
  input.placeholder = 'you@qq.com';
  input.value = email || '';
  input.style.cssText = 'flex:1;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:4px;color:#ccc;padding:5px 8px;font-family:Consolas;font-size:12px;';
  var del = document.createElement('button');
  del.textContent = '✕';
  del.title = '移除';
  del.style.cssText = 'background:#333;border:1px solid #555;border-radius:4px;color:#ef5350;padding:3px 8px;font-size:11px;cursor:pointer;';
  del.onclick = function() { row.remove(); };
  row.appendChild(input);
  row.appendChild(del);
  box.appendChild(row);
}
async function loadPushConfig() {
  setPcStatus('加载中...');
  try {
    var r = await fetch(API + '/api/push-config');
    var d = await r.json();
    if (!d.ok || !d.config) { setPcStatus('✖ 加载失败', '#ef5350'); return; }
    var cfg = d.config;
    // 收件人列表：显式配置优先，空则回显发件邮箱(当前实际生效)，便于看到/编辑
    var recs = (cfg.email_recipients && cfg.email_recipients.length) ? cfg.email_recipients
              : (cfg.qq_email ? [cfg.qq_email] : ['']);
    var box = document.getElementById('pcRecipients');
    box.innerHTML = '';
    recs.forEach(function(em) { addRecipientRow(em); });
    // webhook：配置文件优先，空则回显 .env 的(当前实际生效)
    var wh = document.getElementById('pcWebhook');
    if (wh) wh.value = cfg.wechat_webhook || cfg.wechat_env_webhook || '';
    var msgs = [];
    if (cfg.smtp_configured) msgs.push('SMTP ✅');
    else msgs.push('SMTP ⚠️ 未配置');
    msgs.push('收件人: ' + ((cfg.effective_recipients && cfg.effective_recipients.length)
              ? cfg.effective_recipients.join(', ') : '未配置'));
    var wcTxt = cfg.wechat_source === 'config' ? '配置文件 ✅'
              : cfg.wechat_source === 'env' ? '.env ✅' : '未配置 ⚠️';
    msgs.push('微信: ' + wcTxt);
    setPcStatus(msgs.join(' · '));
  } catch(e) { setPcStatus('✖ 加载失败', '#ef5350'); }
}
async function savePushConfig() {
  var recs = [];
  document.querySelectorAll('#pcRecipients input').forEach(function(inp) {
    var v = inp.value.trim();
    if (v) recs.push(v);
  });
  var webhook = (document.getElementById('pcWebhook') || {}).value || '';
  var status = document.getElementById('pcSaveStatus');
  if (status) { status.textContent = '保存中...'; status.style.color = '#888'; }
  try {
    var r = await fetch(API + '/api/push-config', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({email_recipients: recs, wechat_webhook: webhook}),
    });
    var d = await r.json();
    if (status) {
      status.textContent = d.ok ? '✔ 已保存' : '✖ ' + (d.error || '保存失败');
      status.style.color = d.ok ? '#66bb6a' : '#ef5350';
    }
  } catch(e) {
    if (status) { status.textContent = '✖ 保存失败'; status.style.color = '#ef5350'; }
  }
}
async function testPushConfig() {
  var status = document.getElementById('pcSaveStatus');
  if (status) { status.textContent = '发送中...'; status.style.color = '#888'; }
  try {
    var r = await fetch(API + '/api/push-config/test', { method: 'POST' });
    var d = await r.json();
    if (!d.ok) {
      if (status) { status.textContent = '✖ ' + (d.error || '测试失败'); status.style.color = '#ef5350'; }
      return;
    }
    var parts = (d.results || []).map(function(t) {
      var label = t.channel === 'mail' ? '📧 邮件' : '💬 微信';
      return t.ok ? (label + ' ✅') : (label + ' ❌ ' + (t.error || '失败'));
    });
    if (status) { status.textContent = parts.join('　'); status.style.color = '#ccc'; }
  } catch(e) {
    if (status) { status.textContent = '✖ 测试失败'; status.style.color = '#ef5350'; }
  }
}
function addFilterCondition(field, op, value) {
  var condDiv = document.getElementById('filterConditions');
  if (!condDiv) return;
  var fieldOpts = {y1:'近1年收益',sy6:'近6月收益',m3:'近3月收益',m1:'近1月收益',sy2:'近2年收益',sy3:'近3年收益',f5:'近一周收益',sc:'规模(亿)'};
  var html = '<div style="display:flex;gap:4px;align-items:center;margin-top:4px;">';
  html += '<select class="condField" style="background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:4px;color:#e0e0e0;padding:4px 8px;font-family:Consolas;">';
  for (var k in fieldOpts) {
    html += '<option value="' + k + '"' + (k === field ? ' selected' : '') + '>' + fieldOpts[k] + '</option>';
  }
  html += '</select>';
  html += '<select class="condOp" style="background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:4px;color:#e0e0e0;padding:4px 8px;font-family:Consolas;">';
  html += '<option value="gte"' + (op === 'gte' ? ' selected' : '') + '>≥</option>';
  html += '<option value="lte"' + (op === 'lte' ? ' selected' : '') + '>≤</option>';
  html += '</select>';
  html += '<input type="number" class="condVal" value="' + (value || 0) + '" min="0" style="width:60px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:4px;color:#e0e0e0;padding:4px 8px;font-family:Consolas;">';
  var unit = (field === 'sc') ? '亿' : '%';
  html += '<span style="color:#888;font-size:12px;">' + unit + '</span>';
  html += '<button onclick="this.parentElement.remove()" style="background:none;border:none;color:#ef5350;cursor:pointer;font-size:16px;padding:2px 6px;" title="删除条件">✕</button>';
  html += '</div>';
  condDiv.insertAdjacentHTML('beforeend', html);
}

function cancelRecommend() {
  var btn = document.getElementById('recFilterBtn');
  var cancelBtn = document.getElementById('recCancelBtn');
  var prog = document.getElementById('recFilterProgress');
  var statusEl = document.getElementById('recFilterStatus');
  _recCancelled = true;
  if (cancelBtn) cancelBtn.style.display = 'none';
  if (btn) { btn.disabled = false; btn.textContent = '▶ 运行推荐'; }
  if (prog) prog.style.width = '0%';
  if (statusEl) statusEl.textContent = '✖ 已取消';
  fetch(API + '/api/recommend/stop', { method: 'POST' }).catch(function(){});
}

async function runRecommendFromFilter() {
  var btn = document.getElementById('recFilterBtn');
  var prog = document.getElementById('recFilterProgress');
  var statusEl = document.getElementById('recFilterStatus');
  if (!btn) return;
  try {
    var topN = parseInt(document.getElementById('recTopN').value) || 200;
    var showTop = parseInt(document.getElementById('recShowTop').value) || 20;
    var skipMissing = document.getElementById('recSkipMissingPerf') ? document.getElementById('recSkipMissingPerf').checked : true;
    var skipLimited = document.getElementById('recSkipLimited') ? document.getElementById('recSkipLimited').checked : false;
    var rankSortEl = document.getElementById('recRankSort');
    var rankSort = rankSortEl ? rankSortEl.value : '1n';
    // 收集筛选条件
    var condDiv = document.getElementById('filterConditions');
    var conditions = [];
    if (condDiv) {
      var rows = condDiv.querySelectorAll('div');
      rows.forEach(function(row) {
        var fieldEl = row.querySelector('.condField');
        var opEl = row.querySelector('.condOp');
        var valEl = row.querySelector('.condVal');
        if (fieldEl && opEl && valEl) {
          conditions.push({field: fieldEl.value, op: opEl.value, value: parseFloat(valEl.value) || 0});
        }
      });
    }
    var cfgResp = await fetch(API + '/api/recommend-config', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({top_n: topN, filter_conditions: conditions, show_top: showTop, skip_missing_perf: skipMissing, skip_limited: skipLimited, rank_sort: rankSort}),
    });
    var cfgData = await cfgResp.json();
    if (!cfgData.ok) {
      if (statusEl) statusEl.textContent = '⚠ 筛选参数保存失败';
    }
  } catch(e) {
    if (statusEl) statusEl.textContent = '⚠ 筛选参数保存失败';
  }
  if (btn) { btn.disabled = true; btn.textContent = '⏳ 推荐中'; }
  var cancelBtn = document.getElementById('recCancelBtn');
  if (cancelBtn) cancelBtn.style.display = 'inline-block';
  _recCancelled = false;
  if (prog) prog.style.width = '5%';
  if (statusEl) statusEl.textContent = '启动中...';
  try {
    const r = await fetch(API + '/api/recommend', { method: 'POST' });
    if (!r.ok) {
      // HTTP 错误（非 200），直接显示状态码
      if (btn) { btn.disabled = false; btn.textContent = '▶ 运行推荐'; }
      if (prog) prog.style.width = '0%';
      if (statusEl) statusEl.textContent = '✖ 服务错误: HTTP ' + r.status;
      return;
    }
    const d = await r.json();
    if (!d.ok) {
      if (btn) { btn.disabled = false; btn.textContent = '▶ 运行推荐'; }
      if (prog) prog.style.width = '0%';
      if (statusEl) statusEl.textContent = '✖ ' + (d.error || '启动失败');
      return;
    }
    // 显示运行模式与预计时长（产品友好提示）
    if (d.mode_text) {
      if (statusEl) statusEl.textContent = '🚀 ' + d.mode_text + (d.est_text ? '，' + d.est_text : '');
    }
    var startTime = Date.now();
    var MAX_WAIT = 1800000; // 30分钟超时保护
    var poll = setInterval(async function() {
      if (_recCancelled) { clearInterval(poll); return; }
      try {
        var hb = await fetch(API + '/api/heartbeat?_t=' + Date.now()).then(function(r){ return r.json(); });
        var recData = hb.heartbeats && hb.heartbeats.fund_recommend;
        var recAlive = hb.alive && hb.alive.fund_recommend;
        // 如果心跳显示已完成，即使 alive 也视为结束
        var recDone = recData && (recData.overall_pct >= 100 || recData.phase === '完成' || recData.phase === '刷新完成');
        // 检测错误
        var recFailed = recData && (recData.phase === '失败' || recData.error);
        if (recFailed) {
          clearInterval(poll);
          var errMsg = recData.error || '推荐过程出错';
          if (prog) prog.style.width = '0%';
          if (statusEl) { statusEl.textContent = '✖ ' + errMsg; statusEl.style.color = '#ef5350'; }
          if (btn) { btn.disabled = false; btn.textContent = '▶ 运行推荐'; }
          if (cancelBtn) cancelBtn.style.display = 'none';
          showMsg('✖ ' + errMsg, 'fail');
          setTimeout(function(){ if(statusEl) statusEl.style.color = ''; }, 8000);
          return;
        }
        if (recAlive && recData && !recDone) {
          var pct = recData.total > 0 ? Math.round(recData.progress / recData.total * 100) : 0;
          // 优先使用全局进度 overall_pct，避免阶段切换时进度回退
          var displayPct = recData.overall_pct != null ? Math.round(recData.overall_pct) : pct;
          if (prog) prog.style.width = Math.min(displayPct, 99) + '%';
          // 构建详细状态字符串
          var phaseIcon = {'获取排行':'📥','初筛':'📊','限购':'🔒','评分':'🧮','保存':'💾','完成':'✅',
                           '刷新涨跌':'📋','更新涨跌':'📋','涨跌':'📋','重新评分':'📋','检查自选基金':'📋'};
          var icon = phaseIcon[recData.phase] || '⏳';
          // 友好阶段文案
          var friendlyPhase = {'获取排行':'获取市场数据','初筛':'初步筛选','限购':'检查限购','评分':'分析基金',
                               '保存':'保存结果','刷新涨跌':'更新今日行情','更新涨跌':'更新今日行情',
                               '涨跌':'更新行情','重新评分':'重新评分','检查自选基金':'补充自选基金',
                               '重新筛选':'重新筛选','预取持仓':'准备数据','预取行情':'拉取行情'};
          var fPhase = friendlyPhase[recData.phase] || recData.phase;
          // 剩余时间估算（按进度线性外推）
          var remainText = '';
          if (recData.overall_pct != null && recData.overall_pct > 1 && recData.overall_pct < 100 && recData.elapsed != null) {
            var remainSec = recData.elapsed / recData.overall_pct * (100 - recData.overall_pct);
            remainText = remainSec < 60 ? '· 约剩 ' + Math.round(remainSec) + ' 秒' : '· 约剩 ' + Math.round(remainSec/60) + ' 分钟';
          }
          var statusParts = [icon, fPhase, displayPct + '%'];
          // 追加后端 detail（当前评分基金/耗时/速率等细粒度进度）
          if (recData.detail && recData.detail !== recData.phase) statusParts.push(recData.detail);
          if (remainText) statusParts.push(remainText);
          if (statusEl) statusEl.textContent = statusParts.join(' ');
          if (btn) btn.textContent = '⏳ ' + displayPct + '%';
        } else if (!recAlive || recDone) {
          clearInterval(poll);
          // 如果进程结束但没到完成阶段且没有错误标记，可能是异常退出
          if (!recDone && recData && recData.overall_pct != null && recData.overall_pct < 100) {
            var errMsg = recData.error || '推荐进程意外退出（阶段：' + (recData.phase || '?') + '）';
            if (prog) prog.style.width = '0%';
            if (statusEl) { statusEl.textContent = '✖ ' + errMsg; statusEl.style.color = '#ef5350'; }
            if (btn) { btn.disabled = false; btn.textContent = '▶ 运行推荐'; }
            if (cancelBtn) cancelBtn.style.display = 'none';
            showMsg('✖ ' + errMsg, 'fail');
            setTimeout(function(){ if(statusEl) statusEl.style.color = ''; }, 8000);
            return;
          }
          // 正常完成：渲染表格（td刷新已在推荐进程内部完成）
          if (cancelBtn) cancelBtn.style.display = 'none';
          if (prog) prog.style.width = '100%';
          if (statusEl) statusEl.textContent = '⏳ 渲染表格...';
          if (btn) btn.textContent = '⏳ 渲染表格';
          // 结果文件已保存完毕（_supplement_self_selected 在保存前已执行），仅稍等磁盘落盘后并行拉取两张表
          await new Promise(function(r){ setTimeout(r, 300); });
          var rtPromise = fetch(API + '/api/recommend-table' + '?_t=' + Date.now()).then(function(r){ return r.ok ? r.text() : null; });
          var ftPromise = fetch(API + '/api/fund-table?fresh=1&_t=' + Date.now()).then(function(r){ return r.ok ? r.text() : null; });
          var _tableOk = true;
          try { var _rt = await rtPromise; if (_rt && _rt.indexOf('<tbody>') > 0) { var _re = document.getElementById('recommendFullTable'); if (_re) { _re.innerHTML = _rt; document.getElementById('recommendFullTableCard').style.display = ''; } } else if (_rt) { var _re2 = document.getElementById('recommendFullTable'); if (_re2) { _re2.innerHTML = _rt; document.getElementById('recommendFullTableCard').style.display = ''; } } } catch(e) { _tableOk = false; }
          try { var _ft = await ftPromise; if (_ft && _ft.indexOf('<tbody>') > 0) { var _fe = document.getElementById('fundFullTable'); if (_fe) { _fe.innerHTML = _ft; document.getElementById('fundFullTableCard').style.display = ''; setupDragSort(); } } else if (_ft) { var _fe2 = document.getElementById('fundFullTable'); if (_fe2) { _fe2.innerHTML = _ft; document.getElementById('fundFullTableCard').style.display = ''; } } } catch(e) { _tableOk = false; }
          // 获取超时统计
          var _timeoutInfo = '';
          try { var _r = await fetch(API + '/api/recommend?_t=' + Date.now()).then(function(r){ return r.json(); }); if (_r && _r.timeout_count > 0) { _timeoutInfo = ' ⚠' + _r.timeout_count + '次超时'; } } catch(e) {}
          if (btn) { btn.disabled = false; btn.textContent = '▶ 运行推荐'; }
          // 友好完成反馈：数量 + 耗时（隐藏内部超时细节）
          var _doneCount = recData && recData.total ? recData.total : '';
          // 用时取"点击到完成"的墙钟时间：心跳 start=服务器启动(≈用户点击)时刻，
          // 比 recData.elapsed(推荐进程内部计时, 不含进程启动/导入的几秒)更准确，
          // 与用户实际等待一致。start 缺失时回退 elapsed。
          var _doneTime = '';
          var _doneSecs = null;
          if (recData && recData.start != null) {
            _doneSecs = (Date.now() / 1000) - recData.start;
          } else if (recData && recData.elapsed != null) {
            _doneSecs = recData.elapsed;
          }
          if (_doneSecs != null) {
            _doneTime = _doneSecs < 60 ? Math.round(_doneSecs) + ' 秒' : (Math.round(_doneSecs/6)/10) + ' 分钟';
          }
          if (statusEl) statusEl.textContent = (_tableOk ? '✔ 推荐完成' : '✔ 推荐完成（部分数据缺失）')
            + (_doneCount ? '：' + _doneCount + ' 只基金' : '')
            + (_doneTime ? '，用时 ' + _doneTime : '');
          if (prog) prog.style.width = '0%';
          setTimeout(function() { if (prog) prog.style.width = '0%'; if (statusEl && statusEl.textContent.indexOf('刷新完成') >= 0) statusEl.textContent = ''; }, 4000);
          return;
        }
      } catch(e) {
        // 轮询异常：不立即放弃，继续下一次轮询
        if (Date.now() - startTime > 60000 && statusEl) {
          statusEl.textContent = '⚠ 连接异常，后台任务可能仍在运行...';
        }
      }
      if (Date.now() - startTime > MAX_WAIT) {
        clearInterval(poll);
        if (prog) prog.style.width = '0%';
        if (statusEl) statusEl.textContent = '⏰ 超时';
        if (btn) { btn.disabled = false; btn.textContent = '▶ 运行推荐'; }
      }
    }, 2000);
  } catch(e) {
    if (prog) prog.style.width = '0%';
    if (statusEl) statusEl.textContent = '启动失败';
    if (btn) { btn.disabled = false; btn.textContent = '▶ 运行推荐'; }
    showMsg('✖ 启动失败: ' + (e.message || e), 'fail');
  }
}

var _scoreCurves = null;
var _scoreCurvesLoading = false;
var _scoreCurvesWaiters = [];
function _loadScoreCurves(cb) {
  if (_scoreCurves !== null) { if (cb) cb(); return; }
  if (cb) _scoreCurvesWaiters.push(cb);
  if (_scoreCurvesLoading) return;
  _scoreCurvesLoading = true;
  fetch(API + '/api/score-curves').then(function(r){ return r.json(); }).then(function(d){
    _scoreCurves = (d && d.ok && d.curves) ? d.curves : {};
  }).catch(function(){ _scoreCurves = {}; }).finally(function(){
    _scoreCurvesLoading = false;
    var ws = _scoreCurvesWaiters; _scoreCurvesWaiters = [];
    ws.forEach(function(f){ try { f(); } catch(e) {} });
  });
}

function _scoreCurveSvg(item) {
  var curve = _scoreCurves && _scoreCurves[item[0]];
  if (!curve || !curve.points || curve.points.length < 2) {
    return '<span style="color:#555;">-</span>';
  }
  var pts = curve.points.map(function(p){ return [Number(p[0]), Number(p[1])]; });
  var raw = item[3];
  var rawText = '';
  var rawMissing = (raw === null || raw === undefined || raw === '');
  if (typeof raw === 'string') rawText = raw;
  if (typeof raw === 'string') raw = parseFloat(raw.replace('%','').replace('+',''));
  raw = Number(raw);
  var hasVal = !rawMissing && isFinite(raw);
  var score = Number(item[1]);
  if (!isFinite(score)) score = 50;
  if (!rawText) rawText = hasVal ? (Math.abs(raw) >= 100 ? raw.toFixed(0) : raw.toFixed(2)) : '';

  // 横轴：原始值；纵轴：0~100 分。曲线以外的当前值会扩展横轴，保证当前点可见
  var xs = pts.map(function(p){ return p[0]; });
  var xMin = Math.min.apply(null, xs), xMax = Math.max.apply(null, xs);
  if (hasVal) { xMin = Math.min(xMin, raw); xMax = Math.max(xMax, raw); }
  if (xMax === xMin) xMax = xMin + 1;
  var W = 330, H = 98, padL = 32, padR = 10, padT = 12, padB = 20;
  function sx(v){ return padL + (v - xMin) / (xMax - xMin) * (W - padL - padR); }
  function sy(v){ return H - padB - Math.max(0, Math.min(100, v)) / 100 * (H - padT - padB); }
  var grid = '';
  [0, 25, 50, 75, 100].forEach(function(g){
    var y = sy(g);
    grid += '<line x1="' + padL + '" y1="' + y.toFixed(1) + '" x2="' + (W-padR) + '" y2="' + y.toFixed(1) + '" stroke="rgba(255,255,255,0.06)" stroke-width="1"/>'
      + '<text x="' + (padL-4) + '" y="' + (y+2.5).toFixed(1) + '" text-anchor="end" font-size="8" fill="#666" font-family="Consolas">' + g + '</text>';
  });
  var poly = pts.map(function(p){ return sx(p[0]).toFixed(1) + ',' + sy(p[1]).toFixed(1); }).join(' ');
  var dots = pts.map(function(p){
    return '<circle cx="' + sx(p[0]).toFixed(1) + '" cy="' + sy(p[1]).toFixed(1) + '" r="2" fill="#42a5f5" stroke="#1a1a1a" stroke-width="0.5"><title>' + htmlEscape(p[0] + ' → ' + p[1] + '分') + '</title></circle>';
  }).join('');
  // 每个断点都标原始值（与评分维度表的曲线预览一致）
  var xlabels = pts.map(function(p, i){
    var anchor = i === 0 ? 'start' : (i === pts.length-1 ? 'end' : 'middle');
    return '<text x="' + sx(p[0]).toFixed(1) + '" y="' + (H-5) + '" text-anchor="' + anchor + '" font-size="7.5" fill="#888" font-family="Consolas">' + htmlEscape(p[0]) + '</text>';
  }).join('');
  var out = '<svg width="' + W + '" height="' + H + '" viewBox="0 0 ' + W + ' ' + H + '" style="display:block;width:100%;max-width:' + W + 'px;">'
    + '<rect x="0" y="0" width="' + W + '" height="' + H + '" fill="rgba(0,0,0,0.22)" rx="4"/>'
    + grid
    + '<text x="4" y="' + (padT+7) + '" font-size="8" fill="#666">得分</text>'
    + '<text x="4" y="' + (H-5) + '" font-size="8" fill="#666">原始值</text>'
    + '<polyline fill="none" stroke="#42a5f5" stroke-width="1.8" stroke-linejoin="round" points="' + poly + '"/>'
    + dots;
  if (hasVal) {
    var px = sx(raw), py = sy(score);
    var labelX = Math.max(padL + 28, Math.min(W - padR - 28, px));
    out += '<line x1="' + px.toFixed(1) + '" y1="' + padT + '" x2="' + px.toFixed(1) + '" y2="' + (H-padB) + '" stroke="#ffb74d" stroke-width="1" stroke-dasharray="3,2"/>'
      + '<circle cx="' + px.toFixed(1) + '" cy="' + py.toFixed(1) + '" r="4" fill="#ffb74d" stroke="#1a1a1a" stroke-width="1"/>'
      + '<text x="' + labelX.toFixed(1) + '" y="9" text-anchor="middle" font-size="8.5" fill="#ffb74d">当前 ' + htmlEscape(rawText) + ' → ' + score.toFixed(1) + '分</text>';
  } else {
    out += '<text x="' + (padL+4) + '" y="9" font-size="8.5" fill="#888">无原始值（按中性 50 分）</text>';
  }
  xlabels += '</svg>';
  out += xlabels;
  return '<div title="' + htmlEscape((curve.desc || item[0]) + '：横轴原始值，纵轴得分') + '">' + out + '</div>';
}

function showScoreDetail(items) {
  if (_scoreCurves === null) {
    _loadScoreCurves(function(){ showScoreDetail(items); });
    return;
  }
  // 按权重降序排列
  items = items.slice().sort(function(a,b){ return b[2] - a[2]; });
  var html = '<div style="background:#1a1a1a;border:1px solid #333;border-radius:8px;padding:16px;margin:8px 0;font-size:12px;color:#ccc;max-height:80vh;overflow-y:auto;">'
    + '<div style="font-size:13px;font-weight:600;color:#e0e0e0;margin-bottom:10px;">\u7ef4\u5ea6\u8bc4\u5206\u660e\u7ec6</div>';
  var total = 0, weightSum = 0;
  items.forEach(function(item){
    var weight = item[2], value = item[3], score = item[1];
    var contrib = (value === null || value === undefined) ? 50 * weight : score * weight;
    total += contrib; weightSum += weight;
  });
  var normTotal = weightSum > 0 ? (total / weightSum).toFixed(1) : '0.0';
  html += '<div style="overflow-x:auto;"><table style="width:100%;border-collapse:collapse;font-size:11px;">'
    + '<thead><tr style="background:#2a2a2a;"><th style="padding:4px 6px;text-align:left;color:#888;border-bottom:1px solid #444;">\u7ef4\u5ea6</th>'
    + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;">\u503c</th>'
    + '<th style="padding:4px 6px;text-align:center;color:#888;border-bottom:1px solid #444;white-space:nowrap;">\u8bc4\u5206\u66f2\u7ebf <span style="color:#555;font-weight:400;">(\u6a2a\u8f74\u539f\u59cb\u503c / \u7eb5\u8f74\u5f97\u5206)</span></th>'
    + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;">\u5f97\u5206</th>'
    + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;">\u6743\u91cd</th>'
    + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;">\u8d21\u732e</th></tr></thead><tbody>';
  items.forEach(function(item){
    var name = item[0], score = item[1], weight = item[2], value = item[3];
    var isNull = (value === null || value === undefined);
    var contrib = isNull ? 50 * weight : score * weight;
    var valStr = isNull ? '-' : (typeof value === 'number' ? value.toFixed(2) : value);
    var scoreColor = isNull ? '#ffa726' : (score >= 80 ? '#66bb6a' : score >= 40 ? '#ffa726' : '#ef5350');
    html += '<tr><td style="padding:3px 6px;border-bottom:1px solid #333;color:' + (isNull ? '#888' : '#e0e0e0') + ';cursor:help;" title="' + (item[4] || name) + '">' + name + (isNull ? ' <span style="color:#555;">(中性)</span>' : '') + '</td>'
      + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (isNull ? '#555' : '#888') + ';">' + valStr + '</td>'
      + '<td style="padding:2px 4px;text-align:center;border-bottom:1px solid #333;">' + _scoreCurveSvg(item) + '</td>'
      + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + scoreColor + ';">' + (isNull ? '50.0' : score.toFixed(1)) + '</td>'
      + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + (weight * 100).toFixed(0) + '%</td>'
      + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + contrib.toFixed(1) + '</td></tr>';
  });
  html += '<tr><td style="padding:4px 6px;border-top:1px solid #555;color:#888;" colspan="2">\u5408\u8ba1</td>'
    + '<td style="border-top:1px solid #555;"></td>'
    + '<td style="padding:4px 6px;text-align:right;border-top:1px solid #555;font-family:Consolas;font-weight:600;color:#66bb6a;">' + normTotal + '</td>'
    + '<td style="padding:4px 6px;text-align:right;border-top:1px solid #555;font-family:Consolas;color:#888;">' + (weightSum * 100).toFixed(0) + '%</td>'
    + '<td style="padding:4px 6px;text-align:right;border-top:1px solid #555;font-family:Consolas;color:#888;">' + total.toFixed(1) + '</td></tr>'
    + '</tbody></table></div>'
    + '<button id="__closeScoreBtn" style="margin-top:10px;background:#333;border:1px solid #555;border-radius:4px;color:#ccc;padding:4px 12px;cursor:pointer;">\u5173\u95ed</button></div>';
  var el = document.getElementById("scoreDetailModal");
  if (!el) {
    el = document.createElement("div");
    el.id = "scoreDetailModal";
    document.body.appendChild(el);
  }
  el.innerHTML = html;
  var btn = document.getElementById("__closeScoreBtn");
  if (btn) btn.onclick = function(){ el.style.display = "none"; };
  el.style.cssText = "position:fixed;top:50%;left:50%;transform:translate(-50%,-50%);z-index:9999;max-width:1040px;width:96%;max-height:90vh;overflow-y:auto;";
}

function showEstError(code) {
  var el = document.getElementById("estErrorModal");
  if (!el) {
    el = document.createElement("div");
    el.id = "estErrorModal";
    document.body.appendChild(el);
  }
  el.innerHTML = '<div style="background:#1a1a1a;border:1px solid #333;border-radius:8px;padding:14px 16px;font-size:12px;color:#ccc;max-width:560px;width:92%;">'
    + '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;white-space:nowrap;">'
    + '<div style="display:flex;align-items:baseline;gap:8px;min-width:0;"><span style="font-size:13px;font-weight:600;color:#e0e0e0;white-space:nowrap;">📈 持仓估算 vs 实际净值差异</span> <span id="estErrorTitle" style="color:#666;font-size:11px;font-family:Consolas;white-space:nowrap;">' + code + '</span></div>'
    + '<span onclick="document.getElementById(\'estErrorModal\').style.display=\'none\'" style="cursor:pointer;color:#555;font-size:16px;margin-left:8px;flex-shrink:0;white-space:nowrap;">&times;</span></div>'
    + '<div id="estErrorContent" style="padding:4px 0;color:#888;">⏳ 加载中...</div>'
    + '</div>';
  el.style.cssText = "position:fixed;top:50%;left:50%;transform:translate(-50%,-50%);z-index:9999;max-height:90vh;overflow-y:auto;width:min(92vw,560px);";
  fetch(API + '/api/est-error?code=' + encodeURIComponent(code))
    .then(function(r){ return r.json(); })
    .then(function(d){
      var content = document.getElementById('estErrorContent');
      if (!content) return;
      // 标题显示基金名称（代码）
      var titleEl = document.getElementById('estErrorTitle');
      if (titleEl && d.name) titleEl.textContent = d.name + '（' + code + '）';
      if (!d.ok) { content.innerHTML = '<span style="color:#ef5350;">' + (d.error || '获取失败') + '</span>'; return; }
      if (!d.detail || d.detail.length === 0) {
        content.innerHTML = '<span style="color:#666;">暂无数据（盘中显示估算，收盘后结算即可查看差异）</span>';
        return;
      }
      var maeColor = d.mae < 1.0 ? '#66bb6a' : (d.mae <= 2.0 ? '#ffa726' : '#ef5350');
      var maeLabel = d.mae < 1.0 ? '准' : (d.mae <= 2.0 ? '中' : '偏差大');
      // 总计方向：净累计 = Σ(实际-估算)，正=总共好于估算，负=总共差于估算
      var sumErr = 0;
      for (var _i = 0; _i < d.detail.length; _i++) { sumErr += d.detail[_i].err; }
      var meanErr = sumErr / d.detail.length;
      var totalColor = sumErr >= 0 ? '#66bb6a' : '#ef5350';
      var totalText = sumErr >= 0 ? '好' : '差';
      var html = '<div style="margin-bottom:10px;padding:8px;background:rgba(0,0,0,0.3);border-radius:6px;text-align:center;">'
        + '<div style="white-space:nowrap;">近' + d.count + '天实际总共比估算<span style="color:' + totalColor + ';font-weight:600;">' + totalText + '</span> <span style="font-family:Consolas;font-weight:600;color:' + totalColor + ';">' + (sumErr >= 0 ? '+' : '') + sumErr.toFixed(2) + '%</span></div>'
        + '<div style="margin-top:4px;font-size:11px;color:#888;white-space:nowrap;">平均每天 ' + (meanErr >= 0 ? '+' : '') + meanErr.toFixed(2) + '% · 绝对误差 ±' + d.mae + '% ' + maeLabel + '</div>'
        + '</div>'
        + '<table style="width:100%;border-collapse:collapse;font-size:11px;white-space:nowrap;">'
        + '<thead><tr style="background:#2a2a2a;"><th style="padding:4px 8px;text-align:left;color:#888;border-bottom:1px solid #444;white-space:nowrap;">日期</th>'
        + '<th style="padding:4px 8px;text-align:right;color:#888;border-bottom:1px solid #444;white-space:nowrap;" title="盘中持仓估算涨跌">估算</th>'
        + '<th style="padding:4px 8px;text-align:right;color:#888;border-bottom:1px solid #444;white-space:nowrap;" title="收盘后实际净值涨跌">实际</th>'
        + '<th style="padding:4px 8px;text-align:right;color:#888;border-bottom:1px solid #444;white-space:nowrap;">误差</th></tr></thead><tbody>';
      d.detail.forEach(function(it){
        var est = it.est, actual = it.actual, err = it.err;
        // 方向+大小结合：好(正误差,实际好于估算)绿色系，差(负误差)红色系；|误差|越大颜色越深
        var errAbs = Math.abs(err);
        var errColor;
        if (err >= 0) {
          errColor = errAbs < 0.5 ? '#81c784' : (errAbs <= 1.0 ? '#66bb6a' : '#1e7d34');
        } else {
          errColor = errAbs < 0.5 ? '#e57373' : (errAbs <= 1.0 ? '#ef5350' : '#c62828');
        }
        html += '<tr><td style="padding:3px 8px;border-bottom:1px solid #333;color:#888;font-family:Consolas;white-space:nowrap;">' + it.date + '</td>'
          + '<td style="padding:3px 8px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#ccc;white-space:nowrap;">' + (est != null ? est.toFixed(2) + '%' : '-') + '</td>'
          + '<td style="padding:3px 8px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#ccc;white-space:nowrap;">' + (actual != null ? actual.toFixed(2) + '%' : '-') + '</td>'
          + '<td style="padding:3px 8px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;font-weight:600;color:' + errColor + ';white-space:nowrap;" title="绿=实际好于估算,红=实际差于估算;颜色越深|误差|越大">' + (err >= 0 ? '+' : '') + err.toFixed(2) + '%</td></tr>';
      });
      html += '</tbody></table>';
      content.innerHTML = html;
    })
    .catch(function(){ var c = document.getElementById('estErrorContent'); if (c) c.innerHTML = '<span style="color:#ef5350;">请求失败</span>'; });
}

function showHoldings(code, name) {
  var backdrop = document.getElementById("holdingsBackdrop");
  if (!backdrop) {
    backdrop = document.createElement("div");
    backdrop.id = "holdingsBackdrop";
    document.body.appendChild(backdrop);
  }
  backdrop.style.cssText = "position:fixed;top:0;left:0;right:0;bottom:0;z-index:9998;background:rgba(0,0,0,0.5);";
  backdrop.onclick = function(){ backdrop.style.display='none'; var m=document.getElementById('holdingsModal'); if(m)m.style.display='none'; };

  var el = document.getElementById("holdingsModal");
  if (!el) {
    el = document.createElement("div");
    el.id = "holdingsModal";
    document.body.appendChild(el);
  }
  el.innerHTML = '<div style="background:#1a1a1a;border:1px solid #333;border-radius:8px;padding:16px;font-size:12px;color:#ccc;max-width:1200px;overflow-x:auto;">'
    + '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">'
    + '<div><span style="font-size:13px;font-weight:600;color:#e0e0e0;">\ud83d\udcc8 ' + name + '</span> <span style="color:#666;font-size:11px;">' + code + '</span> <span id="hldReportPeriod" style="color:#555;font-size:10px;"></span></div>'
    + '<div><span onclick="showHldDimsEditor()" style="cursor:pointer;color:#888;font-size:11px;margin-right:12px;border:1px solid #444;padding:2px 8px;border-radius:4px;">⚙ 评分设置</span>'
    + '<span onclick="this.closest(\'#holdingsModal\').style.display=\'none\';document.getElementById(\'holdingsBackdrop\').style.display=\'none\'" style="cursor:pointer;color:#555;font-size:16px;">&times;</span></div></div>'
    + '<div id="holdingsContent" style="text-align:center;padding:20px;color:#888;">\u23f3 \u52a0\u8f7d\u4e2d...</div>'
    + '</div>';
  el.style.cssText = "position:fixed;top:50%;left:50%;transform:translate(-50%,-50%);z-index:9999;width:98%;max-width:1200px;overflow-x:auto;";
  el.onclick = function(e){ e.stopPropagation(); };

  window._hldFundCode = code;
  window._hldFundName = name;
  window._hldFundName = name;
  fetch(API + '/api/holdings?code=' + code)
    .then(function(r){ return r.json(); })
    .then(function(d){
      var content = document.getElementById('holdingsContent');
      // 显示报告期
      var rpEl = document.getElementById('hldReportPeriod');
      if (rpEl && d.report && d.report.quarter) {
        rpEl.textContent = '📋 ' + d.report.quarter + (d.report.date ? ' · ' + d.report.date : '');
      }
      if (!d.ok || !d.holdings || d.holdings.length === 0) {
        content.innerHTML = '<span style="color:#666;">暂无持仓数据</span>';
        return;
      }
      // 存储当前持仓数据供评分明细使用
      window._hldHoldingsData = d.holdings;
      var tbl = '<div style="overflow-x:auto;"><table style="width:100%;border-collapse:collapse;font-size:12px;margin-top:4px;white-space:nowrap;">'
        + '<thead><tr style="background:#2a2a2a;"><th style="padding:4px 6px;text-align:left;color:#888;border-bottom:1px solid #444;position:sticky;left:0;z-index:3;background:#2a2a2a;">股票</th>'
        + '<th style="padding:4px 6px;text-align:center;color:#888;border-bottom:1px solid #444;">代码</th>'
        + '<th style="padding:4px 6px;text-align:center;color:#888;border-bottom:1px solid #444;" title="综合评分(0-100)，基于ROE/毛利率/负债率等12个维度加权计算。可点击设置按钮调整维度权重。">评分</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;">占比</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;">实时涨跌</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="当前股价(元)。实时交易价格。">当前价</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="今日开盘价(元)。">今开</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="振幅(%)=(最高-最低)÷昨收。反映日内价格波动剧烈程度。">振幅</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="市盈率(PE)=股价÷每股收益。衡量股价相对于盈利是否合理，PE越高说明市场对该公司未来越乐观，但也可能意味着估值泡沫。横向同行业对比更有意义。">PE</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="市净率PB=股价÷每股净资产。衡量股价相对于净资产是否合理，适用于金融/周期股，PB<1可能破净。与PE互补使用。">市净率PB</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="近1周涨跌幅(%)。股票过去5个交易日的价格表现。">近1周涨跌</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="PEG=市盈率÷净利润增速。核心看股价匹配业绩增长速度。PEG≈1估值合理，PEG＜1低估，PEG＞2泡沫风险大。仅适用于净利润连续稳定增长的企业，亏损/周期股不适用。">PEG</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="股息率=股息发放率×每股收益÷股价。衡量每年现金分红回报，适合长期吃股息的保守投资者。数据来自最新财报，部分股票可能无数据。">股息率</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="市销率(PS)=总市值÷营业收入。不看利润只看营收规模，适用于亏损/微利/周期底部企业。PS越低说明营收相对市值越便宜，需同行业对比。">PS(市销率)</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="净资产收益率(ROE)=净利润÷净资产。巴菲特最看重的指标，衡量公司为股东创造回报的能力。>15%优秀，>20%卓越。">ROE</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="成本费用利润率(%)=利润总额÷成本费用总额。衡量每付出1元成本能创造多少利润，越高说明成本控制越好。>100%优秀。">成本费用利润率</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="销售净利率=净利润÷营收。衡量每元营收能产生多少净利润，>15%优秀。">销售净利率</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="主营业务利润率=主营业务利润÷营收。反映核心业务的盈利水平。">主营利润率</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="主营业务收入增长率(%)。与净利润增长率对照看，若营收增长但利润不增，说明增收不增利、利润质量堪忧。">营收增长率</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="净利润增长率(%)。净利润同比增速，衡量盈利增长动力。>10%良好，与营收增长率对照判断成长质量。">净利润增长率</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="资产负债率=总负债÷总资产。衡量财务杠杆风险，<50%稳健，50-70%正常，>70%偏高需警惕。">资产负债率</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="速动比率=(流动资产-存货)÷流动负债。衡量短期偿债能力，>1安全，<1需警惕流动性风险。">速动比率</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="流动比率=流动资产÷流动负债。比速动比率更宽松的偿债指标，>2较安全。">流动比率</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="每股经营性现金流(元)。衡量公司真实现金造血能力，比每股收益(EPS)更真实。每股现金流>EPS说明利润质量高。">每股经营现金流</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="经营现金流÷净利润。衡量利润的现金支撑质量。>1说明利润有真实现金流保障，>0.5可接受，<0.5需警惕。">现金流/净利润</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="每股净资产(元)。每股含多少净资产，是PB(市净率)的估值基础。净资产越高说明家底越厚。">每股净资产</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="每股未分配利润(元)。公司累积的可分配利润，越高说明分红潜力越大。">每股未分配利润</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="每股资本公积金(元)。公司资本储备，越高说明高送转潜力越大。">每股资本公积</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="换手率(%)=成交量÷流通股本。反映股票交易活跃度，换手率太低说明流动性差。">换手率</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="量比=当前成交量÷过去5日均量。量比>1放量，<1缩量，>2明显放量、可能有行情启动。">量比</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="总市值(亿元)。公司整体市场估值，值越大说明公司规模越大。">总市值</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="52周最高价(元)。过去一年内的最高成交价。">52周最高</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="52周最低价(元)。过去一年内的最低成交价。">52周最低</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="52周相对位置(%)=当前价在52周高低区间内的位置。100%≈最高价，0%≈最低价。>70%偏高位，<30%偏低位。">52周位置</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="近1月收益率(%)。过去约22个交易日的价格表现。">近1月收益</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="近3月收益率(%)。过去约66个交易日的价格表现。">近3月收益</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="近1年收益率(%)。过去约252个交易日的价格表现。">近1年收益</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="近1年最大回撤(%)。过去一年内从最高点到最低点的最大跌幅，衡量下行风险。">近1年回撤</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="近2年最大回撤(%)。过去两年内从最高点到最低点的最大跌幅。">近2年回撤</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="流通市值(亿元)。可在二级市场自由交易的市值部分，区分大小盘风格。">流通市值</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="总资产(亿元)。公司全部资产规模，体量越大抗风险能力越强。">总资产</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="总资产利润率ROA(%)=净利润÷总资产。衡量全部资产的盈利效率，与ROE互补。">ROA</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="净资产增长率(%)。衡量公司净资产的扩张速度，越高说明成长性越好。">净资产增长率</th>'
        + '<th style="padding:4px 6px;text-align:center;color:#888;border-bottom:1px solid #444;" title="股票上市日期，越长说明公司经营历史越久。">上市日期</th>'
        + '<th style="padding:4px 6px;text-align:center;color:#888;border-bottom:1px solid #444;" title="公司所属行业/机构类型。">行业</th>'
        + '<th style="padding:4px 6px;text-align:left;color:#888;border-bottom:1px solid #444;max-width:140px;" title="公司主营业务简介。">主营业务</th>'
        + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;" title="注册资本(元)。公司注册时的资本总额。">注册资本</th>'
        + '<th style="padding:4px 6px;text-align:center;color:#888;border-bottom:1px solid #444;" title="公司成立日期。">成立日期</th></tr></thead><tbody>';
      d.holdings.forEach(function(h){
        var chgStr = '';
        var chgColor = '#888';
        if (h.chg !== null && h.chg !== undefined) {
          chgStr = (h.chg > 0 ? '+' : '') + h.chg.toFixed(2) + '%';
          chgColor = h.chg > 0 ? '#ef5350' : '#66bb6a';
        } else {
          chgStr = '-';
        }
        var stockFullCode = (h.m || 'sz') + h.c;
        var peStr = '-';
        if (h.pe !== null && h.pe !== undefined && h.pe > 0) {
          peStr = h.pe.toFixed(2);
        } else if (h.pe !== null && h.pe !== undefined && h.pe < 0) {
          peStr = '<span style="color:#ef5350;">亏损</span>';
        }
        var growthStr = '-';
        var growthColor = '#888';
        if (h.ret_1w !== null && h.ret_1w !== undefined) {
          growthStr = (h.ret_1w > 0 ? '+' : '') + h.ret_1w.toFixed(2) + '%';
          growthColor = h.ret_1w > 0 ? '#ef5350' : '#66bb6a';
        }
        var pegStr = '-';
        var pegColor = '#888';
        if (h.peg !== null && h.peg !== undefined && h.peg > 0) {
          pegStr = h.peg.toFixed(2);
          pegColor = h.peg < 1 ? '#66bb6a' : (h.peg <= 2 ? '#ffa726' : '#ef5350');
        }
        // 数据季度标记：圆点颜色直接按季度分
        var dotColor = '#888';
        var dotTitle = '无财报数据';
        var fglQuarter = '';
        if (h.fgl_date) {
          var fglM = parseInt(h.fgl_date.substring(5, 7), 10);
          var fglY = parseInt(h.fgl_date.substring(0, 4), 10);
          if (fglM <= 3) dotColor = '#4dd0e1';
          else if (fglM <= 6) dotColor = '#66bb6a';
          else if (fglM <= 9) dotColor = '#ffa726';
          else dotColor = '#ab47bc';
          fglQuarter = _quarterName(h.fgl_date);
          dotTitle = fglY + '年' + fglQuarter;
        }
        // 个股状态徽章（仅显示图标，点击弹出综合评估）
        var stateEmoji = {'healthy':'\uD83D\uDFE2','overbought':'\uD83D\uDD34','oversold':'\uD83D\uDFE0',
                          'sideways':'\u26AA','deteriorating':'\u26AB'};
        var stateHtml = '';
        if (h._state && h._state.state && stateEmoji[h._state.state]) {
          var _stR = h._state.reason || '';
          stateHtml = '<span style="font-size:13px;margin-left:2px;cursor:pointer;" '
            + 'title="' + _stR + '（点击查看完整评估）" '
            + 'onclick="event.stopPropagation();showStockAssess(\'' + htmlEscape(h.n || '') + '\',\'' + (stockFullCode || '') + '\',\'' + (h.c || '') + '\',\'' + ((typeof window._hldFundCode === 'string' && window._hldFundCode) || '') + '\',\'' + htmlEscape(h.p || 0) + '\',\'' + htmlEscape((typeof window._hldFundName === 'string' && window._hldFundName) || '') + '\')">'
            + stateEmoji[h._state.state] + '</span>';
        }
        var qBadge = '';
        if (h.fgl_date && fglQuarter) {
          qBadge = '<span onclick="event.stopPropagation();showFinReport(\'' + stockFullCode + '\')" style="cursor:pointer;color:' + dotColor + ';font-size:10px;border:1px solid ' + dotColor + ';border-radius:3px;padding:0 3px;line-height:14px;margin-right:3px;" title="' + dotTitle + ' · 点击查看财报详细分析">' + fglQuarter + '</span>';
        } else {
          qBadge = '<span style="color:#555;font-size:10px;margin-right:3px;" title="暂无财报数据">--</span>';
        }
        tbl += '<tr><td style="padding:3px 6px;border-bottom:1px solid #333;color:#e0e0e0;max-width:120px;overflow:hidden;text-overflow:ellipsis;position:sticky;left:0;z-index:1;background:#1a1a1a;">'
        + qBadge
        + ' <span onclick="event.stopPropagation();showStockInfo(\'' + htmlEscape(h.n || '') + '\',\'' + stockFullCode + '\')" style="cursor:pointer;border-bottom:1px dashed rgba(255,255,255,0.25);" title="' + dotTitle + '\nK线:最新交易日\n行情:今日实时\n上市：' + (h.listing_date || '-') + '\n行业：' + (h.industry || '-') + '\n点击查看详情">' + htmlEscape(h.n || '') + '</span>' + stateHtml + '</td>'
          + '<td style="padding:3px 6px;text-align:center;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + htmlEscape(h.c || '') + '</td>'
          + '<td style="padding:3px 6px;text-align:center;border-bottom:1px solid #333;font-family:Consolas;font-weight:600;cursor:pointer;color:' + (h.hld_score != null ? (h.hld_score >= 80 ? '#66bb6a' : h.hld_score >= 60 ? '#42a5f5' : h.hld_score >= 40 ? '#ffa726' : '#ef5350') : '#888') + ';" title="财报:' + (h.fgl_date || '无') + ' 点击查看评分明细" onclick="event.stopPropagation();showHldScoreDetail(\'' + htmlEscape(h.n || '') + '\',\'' + htmlEscape(h.c || '') + '\',this)">' + (h.hld_score != null ? h.hld_score.toFixed(1) : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#66bb6a;">' + (h.p || 0).toFixed(2) + '%</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + chgColor + ';">' + chgStr + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + (h.price != null ? h.price.toFixed(2) : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + (h.open != null ? h.open.toFixed(2) : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.amplitude != null ? (h.amplitude >= 5 ? '#ef5350' : h.amplitude >= 2 ? '#ffa726' : '#888') : '#888') + ';">' + (h.amplitude != null ? h.amplitude.toFixed(2) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + peStr + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.pb != null ? (h.pb < 10 ? '#66bb6a' : h.pb < 30 ? '#ffa726' : '#ef5350') : '#888') + ';">' + (h.pb != null ? h.pb.toFixed(2) : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + growthColor + ';">' + growthStr + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + pegColor + ';">' + pegStr + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + (h.dividend_yield ? (h.dividend_yield * 100).toFixed(2) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + (h.ps ? h.ps.toFixed(2) : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.roe != null ? (h.roe >= 15 ? '#66bb6a' : h.roe >= 5 ? '#ffa726' : '#ef5350') : '#888') + ';">' + (h.roe != null ? h.roe.toFixed(1) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.cost_profit_margin != null ? (h.cost_profit_margin >= 100 ? '#66bb6a' : h.cost_profit_margin >= 50 ? '#ffa726' : '#ef5350') : '#888') + ';">' + (h.cost_profit_margin != null ? h.cost_profit_margin.toFixed(1) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.net_profit_margin != null ? (h.net_profit_margin >= 15 ? '#66bb6a' : h.net_profit_margin >= 5 ? '#ffa726' : '#ef5350') : '#888') + ';">' + (h.net_profit_margin != null ? h.net_profit_margin.toFixed(1) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.main_biz_margin != null ? (h.main_biz_margin >= 30 ? '#66bb6a' : h.main_biz_margin >= 15 ? '#ffa726' : '#ef5350') : '#888') + ';">' + (h.main_biz_margin != null ? h.main_biz_margin.toFixed(1) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.rev_growth != null ? (h.rev_growth >= 10 ? '#ef5350' : h.rev_growth >= 0 ? '#ffa726' : '#66bb6a') : '#888') + ';">' + (h.rev_growth != null ? (h.rev_growth > 0 ? '+' : '') + h.rev_growth.toFixed(1) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.net_profit_growth != null ? (h.net_profit_growth >= 10 ? '#ef5350' : h.net_profit_growth >= 0 ? '#ffa726' : '#66bb6a') : '#888') + ';">' + (h.net_profit_growth != null ? (h.net_profit_growth > 0 ? '+' : '') + h.net_profit_growth.toFixed(1) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.debt_ratio != null ? (h.debt_ratio < 50 ? '#66bb6a' : h.debt_ratio <= 70 ? '#ffa726' : '#ef5350') : '#888') + ';">' + (h.debt_ratio != null ? h.debt_ratio.toFixed(1) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.quick_ratio != null ? (h.quick_ratio >= 1 ? '#66bb6a' : h.quick_ratio >= 0.5 ? '#ffa726' : '#ef5350') : '#888') + ';">' + (h.quick_ratio != null ? h.quick_ratio.toFixed(2) : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.current_ratio != null ? (h.current_ratio >= 2 ? '#66bb6a' : h.current_ratio >= 1 ? '#ffa726' : '#ef5350') : '#888') + ';">' + (h.current_ratio != null ? h.current_ratio.toFixed(2) : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.cf_ps != null ? '#888' : '#888') + ';">' + (h.cf_ps != null ? h.cf_ps.toFixed(2) : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.cashflow_to_profit != null ? (h.cashflow_to_profit >= 1 ? '#66bb6a' : h.cashflow_to_profit >= 0.5 ? '#ffa726' : '#ef5350') : '#888') + ';">' + (h.cashflow_to_profit != null ? h.cashflow_to_profit.toFixed(2) : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + (h.nav_ps != null ? h.nav_ps.toFixed(2) : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + (h.retained_ps != null ? h.retained_ps.toFixed(2) : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + (h.capital_reserve_ps != null ? h.capital_reserve_ps.toFixed(2) : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.turnover != null ? (h.turnover >= 5 ? '#ef5350' : h.turnover >= 1 ? '#ffa726' : '#888') : '#888') + ';">' + (h.turnover != null ? h.turnover.toFixed(2) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.vol_ratio != null ? (h.vol_ratio >= 2 ? '#ef5350' : h.vol_ratio >= 0.8 ? '#ffa726' : '#66bb6a') : '#888') + ';">' + (h.vol_ratio != null ? h.vol_ratio.toFixed(2) : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + (h.mkt_cap != null ? h.mkt_cap.toFixed(1) + '亿' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + (h.wk_high != null ? h.wk_high.toFixed(2) : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + (h.wk_low != null ? h.wk_low.toFixed(2) : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.wk_position != null ? (h.wk_position >= 70 ? '#ef5350' : h.wk_position >= 30 ? '#ffa726' : '#66bb6a') : '#888') + ';">' + (h.wk_position != null ? h.wk_position.toFixed(1) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.ret_1m != null ? (h.ret_1m >= 0 ? '#ef5350' : '#66bb6a') : '#888') + ';">' + (h.ret_1m != null ? (h.ret_1m > 0 ? '+' : '') + h.ret_1m.toFixed(2) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.ret_3m != null ? (h.ret_3m >= 0 ? '#ef5350' : '#66bb6a') : '#888') + ';">' + (h.ret_3m != null ? (h.ret_3m > 0 ? '+' : '') + h.ret_3m.toFixed(2) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.ret_1y != null ? (h.ret_1y >= 0 ? '#ef5350' : '#66bb6a') : '#888') + ';">' + (h.ret_1y != null ? (h.ret_1y > 0 ? '+' : '') + h.ret_1y.toFixed(2) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.mdd_1y != null ? (h.mdd_1y >= 30 ? '#ef5350' : h.mdd_1y >= 15 ? '#ffa726' : '#66bb6a') : '#888') + ';">' + (h.mdd_1y != null ? '-' + h.mdd_1y.toFixed(1) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.mdd_2y != null ? (h.mdd_2y >= 30 ? '#ef5350' : h.mdd_2y >= 15 ? '#ffa726' : '#66bb6a') : '#888') + ';">' + (h.mdd_2y != null ? '-' + h.mdd_2y.toFixed(1) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + (h.float_mkt_cap != null ? h.float_mkt_cap.toFixed(1) + '亿' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + (h.total_assets != null ? h.total_assets.toFixed(1) + '亿' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.roa != null ? (h.roa >= 10 ? '#66bb6a' : h.roa >= 5 ? '#ffa726' : '#ef5350') : '#888') + ';">' + (h.roa != null ? h.roa.toFixed(1) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + (h.net_asset_growth != null ? (h.net_asset_growth >= 10 ? '#66bb6a' : h.net_asset_growth >= 0 ? '#ffa726' : '#ef5350') : '#888') + ';">' + (h.net_asset_growth != null ? h.net_asset_growth.toFixed(1) + '%' : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:center;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + (h.listing_date || '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:center;border-bottom:1px solid #333;color:#888;font-size:11px;">' + (h.industry || '-') + '</td>'
          + '<td style="padding:3px 6px;border-bottom:1px solid #333;color:#888;font-size:11px;max-width:140px;overflow:hidden;text-overflow:ellipsis;" title="' + htmlEscape(h.main_biz || '') + '">' + htmlEscape((h.main_biz || '') ? (h.main_biz.length > 30 ? h.main_biz.substring(0, 28) + '…' : h.main_biz) : '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + (h.reg_capital || '-') + '</td>'
          + '<td style="padding:3px 6px;text-align:center;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + (h.establish_date || '-') + '</td></tr>';
      });
      tbl += '</tbody></table></div>';
      content.innerHTML = tbl;
      // 列拖动排序（带localStorage持久化）
      (function(){
        var tblEl = content.querySelector('table');
        if (!tblEl) return;
        var thead = tblEl.querySelector('thead');
        var tbody = tblEl.querySelector('tbody');
        // 获取当前列名列表
        function _getColNames() {
          return Array.from(thead.querySelectorAll('tr:first-child th')).map(function(t){ return t.textContent; });
        }
        // 按保存的顺序重排列
        function _applySavedOrder(saved) {
          if (!saved || !saved.length) return;
          var cur = _getColNames();
          var order = saved.filter(function(n){ return cur.indexOf(n) >= 0; });
          if (order.length < 2) return;
          var headerRow = thead.querySelector('tr:first-child');
          // 收集所有 th 按保存顺序排序后重新追加
          var allThs = Array.from(headerRow.querySelectorAll('th'));
          allThs.sort(function(a, b){
            return order.indexOf(a.textContent) - order.indexOf(b.textContent);
          });
          allThs.forEach(function(th){ headerRow.appendChild(th); });
          // 数据行按新表头顺序重排
          Array.from(tbody.querySelectorAll('tr')).forEach(function(tr){
            var tds = tr.querySelectorAll('td');
            if (tds.length < order.length) return;
            var sortedTds = [];
            Array.from(headerRow.querySelectorAll('th')).forEach(function(th){
              var origIdx = cur.indexOf(th.textContent);
              if (origIdx >= 0 && origIdx < tds.length) sortedTds.push(tds[origIdx]);
            });
            sortedTds.forEach(function(td){ tr.appendChild(td); });
          });
        }
        // 从服务端加载顺序
        if (window._hldColOrder && window._hldColOrder.length) {
          _applySavedOrder(window._hldColOrder);
        }
        fetch(API + '/api/holdings-col-order').then(function(r){ return r.json(); }).then(function(d){
          if (d.ok && d.order && d.order.length) {
            window._hldColOrder = d.order;
            _applySavedOrder(d.order);
          }
        }).catch(function(){});
        var ths = thead.querySelectorAll('tr:first-child th');
        // 获取th的当前索引
        function _thIdx(t) {
          var all = thead.querySelectorAll('tr:first-child th');
          for (var i = 0; i < all.length; i++) { if (all[i] === t) return i; }
          return -1;
        }
        // 保存当前顺序到服务端
        function _saveOrder() {
          var names = _getColNames();
          window._hldColOrder = names;
          fetch(API + '/api/holdings-col-order', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({order:names})});
        }
        var dragSrcEl = null;
        Array.from(ths).forEach(function(th){
          th.draggable = true;
          th.style.cursor = 'grab';
          var origTitle = th.title || '';
          th.title = (origTitle ? origTitle + '\n' : '') + '拖动调整顺序，双击移至最前';
          th.addEventListener('dragstart', function(e){
            dragSrcEl = th;
            e.dataTransfer.effectAllowed = 'move';
            th.style.opacity = '0.5';
          });
          th.addEventListener('dragend', function(){
            th.style.opacity = '';
            Array.from(thead.querySelectorAll('th')).forEach(function(t){ t.style.borderLeft = ''; });
          });
          th.addEventListener('dragover', function(e){
            e.preventDefault();
            e.dataTransfer.dropEffect = 'move';
            Array.from(thead.querySelectorAll('th')).forEach(function(t){ t.style.borderLeft = ''; });
            th.style.borderLeft = '2px solid #888';
          });
          th.addEventListener('dragleave', function(){
            th.style.borderLeft = '';
          });
          th.addEventListener('drop', function(e){
            e.preventDefault();
            th.style.borderLeft = '';
            if (!dragSrcEl || dragSrcEl === th) return;
            var srcIdx = _thIdx(dragSrcEl);
            var tgtIdx = _thIdx(th);
            if (srcIdx < 0 || tgtIdx < 0 || srcIdx === tgtIdx) return;
            var headerRow = thead.querySelector('tr:first-child');
            if (tgtIdx > srcIdx) {
              headerRow.insertBefore(dragSrcEl, th.nextSibling);
            } else {
              headerRow.insertBefore(dragSrcEl, th);
            }
            Array.from(tbody.querySelectorAll('tr')).forEach(function(tr){
              var tds = tr.querySelectorAll('td');
              if (tds.length <= Math.max(srcIdx, tgtIdx)) return;
              var srcTd = tds[srcIdx];
              var tgtTd = tds[tgtIdx];
              if (tgtIdx > srcIdx) {
                tr.insertBefore(srcTd, tgtTd.nextSibling);
              } else {
                tr.insertBefore(srcTd, tgtTd);
              }
            });
            _saveOrder();
            dragSrcEl = null;
          });
          // 双击列头将该列移至最前
          th.addEventListener('dblclick', function(e){
            e.stopPropagation();
            var curIdx = _thIdx(th);
            if (curIdx <= 0) return;
            var headerRow = thead.querySelector('tr:first-child');
            headerRow.insertBefore(th, headerRow.firstChild);
            Array.from(tbody.querySelectorAll('tr')).forEach(function(tr){
              var tds = tr.querySelectorAll('td');
              if (tds.length <= curIdx) return;
              tr.insertBefore(tds[curIdx], tds[0]);
            });
            _saveOrder();
          });
        });
      })();
    })
    .catch(function(){
      var content = document.getElementById('holdingsContent');
      if (content) content.innerHTML = '<span style="color:#ef5350;">加载失败</span>';
    });
}

/** 持仓评分设置弹窗 */
var _hldDimsData = null;
/** 锁定为绝对标准的维度（自动校准不改变曲线） */
var _HLD_LOCKED_KEYS = {roe:1, debt_ratio:1, quick_ratio:1, mdd_1y:1, pe:1, net_profit_margin:1};
/** 维度分类映射 */
var _HLD_DIM_CAT = {
  roe:'盈利能力', main_biz_margin:'盈利能力', net_profit_margin:'盈利能力',
  cost_profit_margin:'盈利能力', roa:'盈利能力',
  rev_growth:'成长性', net_profit_growth:'成长性',
  debt_ratio:'偿债/风险', quick_ratio:'偿债/风险', mdd_1y:'偿债/风险',
  cf_ps:'现金流', cashflow_to_profit:'现金流',
  pe:'估值', pb:'估值',
  ret_1m:'市场表现', ret_3m:'市场表现', ret_1y:'市场表现', wk_position:'市场表现'
};
var _HLD_CAT_ORDER = ['盈利能力','成长性','偿债/风险','现金流','估值','市场表现'];
/** 维度数据源分类：财报(季报) vs 行情(日频) vs K线(日频) */
var _HLD_DATA_SRC = {
  roe:'财报', main_biz_margin:'财报', net_profit_margin:'财报',
  cost_profit_margin:'财报', roa:'财报',
  rev_growth:'财报', net_profit_growth:'财报',
  debt_ratio:'财报', quick_ratio:'财报',
  cf_ps:'财报', cashflow_to_profit:'财报',
  mdd_1y:'K线', wk_position:'K线',
  ret_1m:'K线', ret_3m:'K线', ret_1y:'K线',
  pe:'行情', pb:'行情'
};
var _HLD_SRC_COLORS = { '财报':'#42a5f5', 'K线':'#ffa726', '行情':'#66bb6a' };
var _HLD_SRC_TIPS = { '财报':'基于最新季度财报数据，滞后1-3个月', 'K线':'基于近252个交易日K线数据，最新交易日', '行情':'基于当日实时行情数据' };
/** 持仓评分维度详细解释 */
var _HLD_DIM_DESC = {
  roe:'【绝对标准】净资产收益率。净利润÷净资产，巴菲特最看重的指标。>15%优秀，>20%卓越。越高越好。自动校准不改变此曲线。',
  main_biz_margin:'主营业务利润率。主营业务利润÷营收，反映核心业务盈利水平。越高说明主业竞争力越强。',
  net_profit_margin:'【绝对标准】销售净利率。净利润÷营收，每元营收能赚多少利润。>15%优秀。越高越好。自动校准不改变此曲线。',
  debt_ratio:'【绝对标准】资产负债率。总负债÷总资产，衡量财务杠杆风险。<50%稳健，50-70%正常，>70%偏高。越低越好。自动校准不改变此曲线。',
  rev_growth:'营收增长率。主营业务收入同比增速，衡量公司成长性。>10%优秀。越高越好。',
  quick_ratio:'【绝对标准】速动比率。(流动资产-存货)÷流动负债，衡量短期偿债能力。>1安全，<0.5警惕。越高越安全。自动校准不改变此曲线。',
  cf_ps:'每股经营性现金流。经营现金流÷总股本，比EPS更真实的现金造血能力。越高越好。',
  mdd_1y:'【绝对标准】近1年最大回撤。过去1年内从最高到最低的最大跌幅。<15%优秀，>30%需警惕。越低越好。自动校准不改变此曲线。',
  ret_1m:'近1月收益率。过去22个交易日的价格表现，短期动量指标。越高越好。',
  ret_3m:'近3月收益率。过去66个交易日的价格表现，中期动量指标。越高越好。',
  ret_1y:'近1年收益率。过去252个交易日的价格表现，长期动量指标。越高越好。',
  pe:'【绝对标准】市盈率PE。股价÷每股收益，最常用的估值指标。同行业对比更有意义。自动校准不改变此曲线。',
  wk_position:'52周相对位置。当前价在52周高低区间内的位置%。>70%偏高位，<30%偏低位。',
  pb:'市净率PB。股价÷每股净资产。与PE互补，适用于金融/周期股，PB<1可能破净。',
  roa:'总资产利润率ROA。净利润÷总资产。衡量全部资产的盈利效率，与ROE互补。越高越好。',
  gross_margin:'销售毛利率。(营收-营业成本)÷营收。衡量产品定价权和护城河。注意：新浪数据源可能无数据。',
  net_profit_growth:'净利润增长率。净利润同比增速，衡量盈利增长动力。>10%良好。越高越好。',
  cost_profit_margin:'成本费用利润率。利润总额÷成本费用总额。每元成本能创造多少利润，>100%优秀。越高越好。',
  cashflow_to_profit:'经营现金流÷净利润。衡量利润的现金支撑质量。>1说明利润有真实现金流保障，<0.5需警惕。越高越好。',
  main_biz_cost_ratio:'主营业务成本率。主营业务成本÷营收，越低说明毛利率越高。越低越好。',
  turnover:'换手率。成交量÷流通股本，反映交易活跃度。过高可能见顶，过低可能无人问津。',
  vol_ratio:'量比。当前成交量÷5日均量。>2明显放量，<0.5明显缩量。',
  amplitude:'振幅。(最高-最低)÷昨收。反映日内波动程度，过高说明多空分歧大。',
  float_mkt_cap:'流通市值。可在二级市场自由交易的市值，区分大小盘风格。',
  p:'持仓占比。该股票占基金净值的比例，越高说明基金经理越看好。',
  ret_1w:'近1周涨跌幅。过去5个交易日的价格表现，超短期动量。越高越好。',
  turnover_amount:'成交额。当日总成交金额，衡量流动性。',
  volume:'成交量。当日总成交手数，衡量交易活跃度。',
  limit_up:'涨停价。当日最大可成交价(昨收×1.1/1.2)。盘中可能无数据。',
  limit_down:'跌停价。当日最小可成交价(昨收×0.9/0.8)。',
  nav_ps:'每股净资产。净资产÷总股本，是PB的估值基础。越高家底越厚。',
  retained_ps:'每股未分配利润。公司累积可分配利润，越高分红潜力越大。',
  capital_reserve_ps:'每股资本公积金。公司资本储备，越高转增股本潜力越大。',
  total_assets:'总资产。公司全部资产规模，体量越大抗风险能力越强。',
  current_ratio:'流动比率。流动资产÷流动负债，比速动比率更宽松的偿债指标。>2安全。',
  net_asset_growth:'净资产增长率。净资产同比增速，衡量股东权益增长。越高越好。',
  mdd_2y:'近2年最大回撤。过去2年内最大跌幅，更长周期的风险衡量。越低越好。'
};
/** 持仓评分字段中文名映射 */
var _HLD_FIELD_NAMES = {
  p:'占比%', ret_1w:'近1周涨跌%', pb:'市净率PB', turnover:'换手率%',
  vol_ratio:'量比', float_mkt_cap:'流通市值(亿)', open:'今开(元)',
  amplitude:'振幅%', nav_ps:'每股净资产(元)',
  total_assets:'总资产(亿)', current_ratio:'流动比率',
  net_asset_growth:'净资产增长率%', capital_reserve_ps:'每股资本公积(元)',
  roa:'总资产利润率%', ret_1m:'近1月收益%', ret_3m:'近3月收益%',
  mdd_2y:'近2年回撤%', gross_margin:'销售毛利率%',
  retained_ps:'每股未分配利润(元)',
  main_biz_margin:'主营业务利润率%',
  net_profit_growth:'净利润增长率%', turnover_amount:'成交额(万元)',
  volume:'成交量(手)', limit_up:'涨停价', limit_down:'跌停价',
  main_biz_cost_ratio:'主营业务成本率%', total_asset_growth:'总资产增长率%',
  cash_ratio:'现金比率%', cost_profit_margin:'成本费用利润率%',
  cashflow_to_profit:'经营现金流/净利润'
};
var _HLD_FIELD_DESC = {
  p:'该股票占基金净值比例', ret_1w:'过去5个交易日涨跌幅', pb:'股价÷每股净资产',
  turnover:'成交量÷流通股本', vol_ratio:'当前量÷5日均量',
  float_mkt_cap:'可自由交易市值', open:'今日开盘价',
  amplitude:'(最高-最低)÷昨收',
  nav_ps:'净资产÷总股本',
  retained_ps:'累计可分配利润', total_assets:'公司全部资产规模',
  current_ratio:'流动资产÷流动负债', net_asset_growth:'净资产同比增速',
  capital_reserve_ps:'资本储备金', roa:'净利润÷总资产',
  ret_1m:'近22个交易日涨幅', ret_3m:'近66个交易日涨幅',
  mdd_2y:'近2年最大回撤', gross_margin:'(营收-成本)÷营收',
  main_biz_margin:'主营业务利润÷营收',
  net_profit_growth:'净利润同比增速，用于PEG计算',
  turnover_amount:'当日成交额(万元)', volume:'当日成交量(手)',
  limit_up:'当日涨停价', limit_down:'当日跌停价',
  main_biz_cost_ratio:'主营业务成本÷营收，越低利润越高',
  total_asset_growth:'总资产同比增速，衡量扩张速度',
  cash_ratio:'(现金+等价物)÷流动负债，最保守偿债指标',
  cost_profit_margin:'利润÷成本费用，衡量成本控制',
  cashflow_to_profit:'经营现金流÷净利润，>1利润质量高'
};
function showHldDimsEditor() {
  var backdrop = document.getElementById("hldDimBackdrop");
  if (!backdrop) {
    backdrop = document.createElement("div"); backdrop.id = "hldDimBackdrop";
    document.body.appendChild(backdrop);
  }
  backdrop.style.cssText = "position:fixed;top:0;left:0;right:0;bottom:0;z-index:99998;background:rgba(0,0,0,0.5);";
  backdrop.onclick = function(){ backdrop.style.display='none'; var m=document.getElementById('hldDimModal'); if(m)m.style.display='none'; };
  var el = document.getElementById("hldDimModal");
  if (!el) { el = document.createElement("div"); el.id = "hldDimModal"; document.body.appendChild(el); }
  fetch(API + '/api/holdings-dims').then(function(r){ return r.json(); }).then(function(d){
    if (!d.ok || !d.dims) return;
    _hldDimsData = d.dims;
    // 按分类排序
    var sorted = d.dims.slice().sort(function(a, b){
      var ca = _HLD_DIM_CAT[a.key] || '';
      var cb = _HLD_DIM_CAT[b.key] || '';
      var ia = _HLD_CAT_ORDER.indexOf(ca);
      var ib = _HLD_CAT_ORDER.indexOf(cb);
      if (ia !== ib) return ia - ib;
      return (a.name || a.key).localeCompare(b.name || b.key);
    });
    var html = '<div style="background:#1a1a1a;border:1px solid #333;border-radius:8px;padding:16px;font-size:12px;color:#ccc;max-width:600px;">'
      + '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">'
      + '<span style="font-size:14px;font-weight:600;color:#e0e0e0;">📊 持仓评分设置</span>'
      + '<span onclick="closeHldDimEditor()" style="cursor:pointer;color:#555;font-size:16px;">&times;</span></div>'
      + '<div style="font-size:11px;color:#666;margin-bottom:8px;">调整各维度权重，分数越高代表该股票在该维度表现越好。</div>'
      + '<div style="overflow-x:auto;"><table style="width:100%;border-collapse:collapse;font-size:11px;"><thead><tr style="background:#2a2a2a;">'
      + '<th style="padding:4px 6px;text-align:left;color:#888;border-bottom:1px solid #333;">维度</th>'
      + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #333;">权重</th>'
      + '<th style="padding:4px 6px;text-align:center;color:#888;border-bottom:1px solid #333;">曲线</th>'
      + '<th style="padding:4px 6px;text-align:center;color:#888;border-bottom:1px solid #333;"></th></tr></thead><tbody>';
    var lastCat = '';
    sorted.forEach(function(dim, i){
      var cat = _HLD_DIM_CAT[dim.key] || '';
      if (cat && cat !== lastCat) {
        html += '<tr style="background:rgba(255,255,255,0.03);"><td colspan="4" style="padding:4px 8px;color:#888;font-size:10px;font-weight:600;letter-spacing:1px;border-bottom:1px solid #333;">▸ ' + htmlEscape(cat) + '</td></tr>';
        lastCat = cat;
      }
      var pct = dim.w;
      html += '<tr>'
        + '<td style="padding:3px 6px;border-bottom:1px solid #333;color:#e0e0e0;cursor:help;" title="' + htmlEscape(_HLD_DIM_DESC[dim.key] || '') + '">' + htmlEscape(dim.name) + (_HLD_LOCKED_KEYS[dim.key] ? ' <span style="color:#888;font-size:9px;">🔒</span>' : '') + '<br><span style="color:#555;font-size:10px;">' + htmlEscape(dim.key) + '</span></td>'
        + '<td style="padding:3px 6px;border-bottom:1px solid #333;text-align:right;"><input type="number" min="0" max="100" value="' + pct + '" style="width:50px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:4px;color:#e0e0e0;padding:2px 6px;text-align:right;font-family:Consolas;font-size:12px;" onchange="markHldDimsDirty();updateHldTotalWeight()">%</td>'
        + '<td style="padding:3px 6px;text-align:center;border-bottom:1px solid #333;"><button onclick="toggleHldCurve(this,' + i + ')" style="background:none;border:none;color:#42a5f5;cursor:pointer;font-size:14px;">📐</button></td>'
        + '<td style="padding:3px 6px;text-align:center;border-bottom:1px solid #333;"><button onclick="removeHldDim(this)" style="background:none;border:none;color:#ef5350;cursor:pointer;font-size:14px;">✖</button></td>'
        + '</tr>'
        + '<tr class="hld-curve-row" style="display:none;background:rgba(255,255,255,0.02);" data-idx="' + i + '">'
        + '<td colspan="3" style="padding:6px 12px;">'
        + '<div style="font-size:11px;color:#888;margin-bottom:4px;">评分曲线（值 → 得分）</div>'
        + '<table style="border-collapse:collapse;font-size:11px;">'
        + dim.curve.map(function(p, j){
          return '<tr><td style="padding:2px 4px;"><input type="number" step="any" value="' + p[0] + '" style="width:70px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:3px;color:#e0e0e0;padding:2px 4px;font-family:Consolas;font-size:11px;" onchange="markHldDimsDirty()"> →</td>'
            + '<td style="padding:2px 4px;"><input type="number" step="any" value="' + p[1] + '" style="width:60px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:3px;color:#e0e0e0;padding:2px 4px;font-family:Consolas;font-size:11px;" onchange="markHldDimsDirty()"></td>'
            + '<td style="padding:2px 4px;">' + (j > 0 ? '<button onclick="this.closest(\'tr\').remove();markHldDimsDirty()" style="background:none;border:none;color:#ef5350;cursor:pointer;font-size:12px;">✖</button>' : '') + '</td></tr>';
        }).join('')
        + '<tr><td colspan="3" style="padding:2px 4px;"><button onclick="addHldCurvePoint(this,' + i + ')" style="background:none;border:1px dashed rgba(255,255,255,0.2);border-radius:3px;color:#888;padding:2px 10px;font-size:10px;cursor:pointer;">+ 添加断点</button></td></tr>'
        + '</table></td></tr>';
    });
    html += '</tbody></table></div>'
      + '<div style="display:flex;justify-content:space-between;align-items:center;margin-top:6px;">'
      + '<div><button onclick="addHldDim()" style="background:none;border:1px dashed rgba(255,255,255,0.2);border-radius:4px;color:#888;padding:4px 14px;font-size:11px;cursor:pointer;">+ 添加维度</button></div>'
      + '<div id="hldTotalWeight" style="font-size:11px;color:#666;">总权重: <span id="hldTotalWeightVal">0</span></div></div>'
      + '<div style="display:flex;gap:8px;justify-content:flex-end;margin-top:10px;padding-top:8px;border-top:1px solid #333;">'
      + '<button onclick="calibrateHldDims()" style="background:linear-gradient(135deg,#ffa726,#f57c00);border:none;color:#fff;padding:4px 16px;border-radius:4px;cursor:pointer;font-size:12px;">📐 自动校准</button>'
      + '<button onclick="saveHldDims()" style="background:#42a5f5;border:none;color:#fff;padding:4px 16px;border-radius:4px;cursor:pointer;font-size:12px;">💾 保存</button>'
      + '<button onclick="resetHldDims()" style="background:rgba(255,255,255,0.05);border:1px solid #444;color:#888;padding:4px 16px;border-radius:4px;cursor:pointer;font-size:12px;">↺ 重置</button>'
      + '<button onclick="closeHldDimEditor()" style="background:rgba(255,255,255,0.05);border:1px solid #444;color:#888;padding:4px 16px;border-radius:4px;cursor:pointer;font-size:12px;">取消</button>'
      + '</div></div>';
    el.innerHTML = html;
    updateHldTotalWeight();
  });
  el.style.cssText = "position:fixed;top:50%;left:50%;transform:translate(-50%,-50%);z-index:99999;width:95%;max-width:620px;max-height:80vh;overflow-y:auto;";
  el.onclick = function(e){ e.stopPropagation(); };
}
function closeHldDimEditor() {
  document.getElementById('hldDimModal').style.display = 'none';
  document.getElementById('hldDimBackdrop').style.display = 'none';
}
function removeHldDim(btn) {
  var tr = btn.closest('tr');
  if (tr) {
    var name = tr.querySelector('td:first-child')?.textContent.trim() || '';
    if (confirm('确定删除维度「' + name + '」？')) {
      tr.remove();
      var curveRow = tr.nextElementSibling;
      if (curveRow && curveRow.classList.contains('hld-curve-row')) curveRow.remove();
      markHldDimsDirty(); updateHldTotalWeight();
    }
  }
}
function addHldDim() {
  // 从当前持仓数据中提取可用的数值列
  var data = window._hldHoldingsData;
  if (!data || !data.length) { alert('请先打开基金持仓弹窗'); return; }
  // 获取已有的维度key
  var existingKeys = (_hldDimsData || []).map(function(d){ return d.key; });
  // 找出可用字段（排除非数值字段和已有维度）
  var skipKeys = {n:'n',c:'c',m:'m',chg:'chg',peg:'peg',dividend_yield:'dividend_yield',
                   listing_date:'listing_date',industry:'industry',main_biz:'main_biz',
                   reg_capital:'reg_capital',establish_date:'establish_date',
                   hld_score:'hld_score',hld_dim_scores:'hld_dim_scores',
                   wk_high:'wk_high',wk_low:'wk_low',ps:'ps',price:'price',mkt_cap:'mkt_cap'};
  var first = data[0];
  var available = [];
  // 字段中文名映射
  var FIELD_NAMES = {
    p:'占比%', ret_1w:'近1周涨跌%', pb:'市净率PB', turnover:'换手率%',
    vol_ratio:'量比', float_mkt_cap:'流通市值(亿)', open:'今开(元)',
    amplitude:'振幅%', nav_ps:'每股净资产(元)',
    total_assets:'总资产(亿)', current_ratio:'流动比率',
    net_asset_growth:'净资产增长率%', capital_reserve_ps:'每股资本公积(元)',
    roa:'总资产利润率%', ret_1m:'近1月收益%', ret_3m:'近3月收益%',
    mdd_2y:'近2年回撤%', gross_margin:'销售毛利率%',
    retained_ps:'每股未分配利润(元)',
    establish_date:'成立日期', listing_date:'上市日期',
    main_biz_margin:'主营业务利润率%',
    net_profit_growth:'净利润增长率%', turnover_amount:'成交额(万元)',
    volume:'成交量(手)', limit_up:'涨停价', limit_down:'跌停价',
    main_biz_cost_ratio:'主营业务成本率%', total_asset_growth:'总资产增长率%',
    cash_ratio:'现金比率%', cost_profit_margin:'成本费用利润率%',
    cashflow_to_profit:'经营现金流/净利润'
  };
  var FIELD_DESC = {
    p:'该股票占基金净值比例', ret_1w:'过去5个交易日涨跌幅', pb:'股价÷每股净资产',
    turnover:'成交量÷流通股本', vol_ratio:'当前量÷5日均量',
    float_mkt_cap:'可自由交易市值', open:'今日开盘价',
    amplitude:'(最高-最低)÷昨收',
    nav_ps:'净资产÷总股本',
    retained_ps:'累计可分配利润', total_assets:'公司全部资产规模',
    current_ratio:'流动资产÷流动负债', net_asset_growth:'净资产同比增速',
    capital_reserve_ps:'资本储备金', roa:'净利润÷总资产',
    ret_1m:'近22个交易日涨幅', ret_3m:'近66个交易日涨幅',
    mdd_2y:'近2年最大回撤', gross_margin:'(营收-成本)÷营收',
    main_biz_margin:'主营业务利润÷营收',
    net_profit_growth:'净利润同比增速', turnover_amount:'当日成交额(万元)',
    volume:'当日成交量(手)', limit_up:'当日涨停价', limit_down:'当日跌停价',
    main_biz_cost_ratio:'主营业务成本÷营收', total_asset_growth:'总资产同比增速',
    cash_ratio:'(现金+等价物)÷流动负债', cost_profit_margin:'利润÷成本费用',
    cashflow_to_profit:'经营现金流÷净利润'
  };
  for (var key in first) {
    if (skipKeys[key]) continue;
    if (existingKeys.indexOf(key) >= 0) continue;
    if (typeof first[key] === 'number') available.push(key);
  }
  if (!available.length) { alert('没有可添加的维度了'); return; }
  // 显示选择框
  var selectHtml = '<div style="background:#1a1a1a;border:1px solid #333;border-radius:8px;padding:16px;font-size:12px;color:#ccc;max-width:400px;">'
    + '<div style="font-size:13px;font-weight:600;color:#e0e0e0;margin-bottom:10px;">选择要添加的维度</div>'
    + '<select id="hldNewDimSelect" style="width:100%;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:4px;color:#e0e0e0;padding:6px 8px;font-size:12px;margin-bottom:6px;">'
    + available.map(function(k){
        var label = _HLD_FIELD_NAMES[k] || k.replace(/_/g,' ');
        var desc = _HLD_FIELD_DESC[k] || '';
        return '<option value="' + k + '">' + label + (desc ? ' — ' + desc : '') + '</option>';
      }).join('')
    + '</select>'
    + '<select id="hldNewDimCat" style="width:100%;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:4px;color:#e0e0e0;padding:6px 8px;font-size:12px;margin-bottom:10px;">'
    + _HLD_CAT_ORDER.map(function(c){ return '<option value="' + c + '">' + c + '</option>'; }).join('')
    + '<option value="">其他</option></select>'
    + '<div style="display:flex;gap:8px;justify-content:flex-end;">'
    + '<button onclick="confirmAddHldDim()" style="background:#42a5f5;border:none;color:#fff;padding:4px 16px;border-radius:4px;cursor:pointer;font-size:12px;">确认添加</button>'
    + '<button onclick="this.closest(\'[id]\').style.display=\'none\'" style="background:rgba(255,255,255,0.05);border:1px solid #444;color:#888;padding:4px 16px;border-radius:4px;cursor:pointer;font-size:12px;">取消</button>'
    + '</div></div>';
  var backdrop = document.getElementById("hldAddDimBackdrop");
  if (!backdrop) { backdrop = document.createElement("div"); backdrop.id = "hldAddDimBackdrop"; document.body.appendChild(backdrop); }
  backdrop.style.cssText = "position:fixed;top:0;left:0;right:0;bottom:0;z-index:99999;background:rgba(0,0,0,0.5);";
  backdrop.onclick = function(){ backdrop.style.display='none'; var m=document.querySelector('[id="hldAddDimModal"]'); if(m)m.style.display='none'; };
  var el = document.getElementById("hldAddDimModal");
  if (!el) { el = document.createElement("div"); el.id = "hldAddDimModal"; document.body.appendChild(el); }
  el.style.cssText = "position:fixed;top:50%;left:50%;transform:translate(-50%,-50%);z-index:100000;";
  el.innerHTML = selectHtml;
}
function confirmAddHldDim() {
  var sel = document.getElementById('hldNewDimSelect');
  if (!sel) return;
  var key = sel.value;
  if (!key) return;
  // 生成默认曲线
  var data = window._hldHoldingsData;
  var vals = [];
  data.forEach(function(h){ var v = h[key]; if (typeof v === 'number') vals.push(v); });
  vals.sort(function(a,b){ return a - b; });
  var curve = [];
  if (vals.length >= 2) {
    var mn = vals[0], mx = vals[vals.length-1];
    for (var i = 0; i <= 5; i++) {
      var x = mn + (mx - mn) * i / 5;
      curve.push([Math.round(x*100)/100, Math.round(i*20)]);
    }
  } else {
    curve = [[0,0],[100,100]];
  }
  // 添加到编辑器
  var tbl = document.querySelector('#hldDimModal table tbody');
  if (!tbl) return;
  // 读取分类并更新映射
  var catSel = document.getElementById('hldNewDimCat');
  var cat = catSel ? catSel.value : '';
  if (cat) _HLD_DIM_CAT[key] = cat;
  // 找到分类插入位置
  var insertBefore = null;
  if (cat) {
    var rows = tbl.querySelectorAll('tr:not(.hld-curve-row)');
    var foundCat = false;
    for (var ri = 0; ri < rows.length; ri++) {
      var td = rows[ri].querySelector('td[colspan]');
      if (td) {
        var txt = td.textContent.trim();
        if (txt === '▸ ' + cat) { foundCat = true; continue; }
        if (foundCat && txt.startsWith('▸ ')) { insertBefore = rows[ri]; break; }
      }
    }
    if (!foundCat) {
      // 当前分类没有分类行，找到正确位置插入
      var catIdx = _HLD_CAT_ORDER.indexOf(cat);
      for (var ri2 = 0; ri2 < rows.length; ri2++) {
        var td2 = rows[ri2].querySelector('td[colspan]');
        if (td2) {
          var txt2 = td2.textContent.trim();
          if (txt2.startsWith('▸ ')) {
            var existingCatIdx = _HLD_CAT_ORDER.indexOf(txt2.replace('▸ ',''));
            if (existingCatIdx > catIdx) { insertBefore = rows[ri2]; break; }
          }
        }
      }
    }
  }
  var idx = Date.now(); // 唯一ID
  var label = _HLD_FIELD_NAMES[key] || key.replace(/_/g,' ');
  var isLocked = _HLD_LOCKED_KEYS[key];
  // 创建主行（仅TD）
  var tr = document.createElement('tr');
  tr.innerHTML = '<td style="padding:3px 6px;border-bottom:1px solid #333;color:#e0e0e0;cursor:help;" title="' + htmlEscape(_HLD_DIM_DESC[key] || '') + '">' + htmlEscape(label) + (isLocked ? ' <span style="color:#666;font-size:9px;">🔒</span>' : '') + '<br><span style="color:#555;font-size:10px;">' + key + '</span></td>'
    + '<td style="padding:3px 6px;border-bottom:1px solid #333;text-align:right;"><input type="number" min="0" max="100" value="5" style="width:50px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:4px;color:#e0e0e0;padding:2px 6px;text-align:right;font-family:Consolas;font-size:12px;" onchange="markHldDimsDirty();updateHldTotalWeight()">%</td>'
    + '<td style="padding:3px 6px;text-align:center;border-bottom:1px solid #333;"><button onclick="toggleHldCurve(this,' + idx + ')" style="background:none;border:none;color:#42a5f5;cursor:pointer;font-size:14px;">📐</button></td>'
    + '<td style="padding:3px 6px;text-align:center;border-bottom:1px solid #333;"><button onclick="removeHldDim(this)" style="background:none;border:none;color:#ef5350;cursor:pointer;font-size:14px;">✖</button></td>';
  // 创建曲线行
  var cr = document.createElement('tr');
  cr.className = 'hld-curve-row';
  cr.style.display = 'none';
  cr.style.background = 'rgba(255,255,255,0.02)';
  cr.setAttribute('data-idx', idx);
  var curveHtml = '<td colspan="4" style="padding:6px 12px;">'
    + '<div style="font-size:11px;color:#888;margin-bottom:4px;">评分曲线（值 → 得分）</div>'
    + '<table style="border-collapse:collapse;font-size:11px;">';
  curve.forEach(function(p, j){
    curveHtml += '<tr><td style="padding:2px 4px;"><input type="number" step="any" value="' + p[0] + '" style="width:70px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:3px;color:#e0e0e0;padding:2px 4px;font-family:Consolas;font-size:11px;" onchange="markHldDimsDirty()"> →</td>'
      + '<td style="padding:2px 4px;"><input type="number" step="any" value="' + p[1] + '" style="width:60px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:3px;color:#e0e0e0;padding:2px 4px;font-family:Consolas;font-size:11px;" onchange="markHldDimsDirty()"></td>'
      + '<td style="padding:2px 4px;">' + (j > 0 ? '<button onclick="this.closest(\'tr\').remove();markHldDimsDirty()" style="background:none;border:none;color:#ef5350;cursor:pointer;font-size:12px;">✖</button>' : '') + '</td></tr>';
  });
  curveHtml += '<tr><td colspan="3" style="padding:2px 4px;"><button onclick="addHldCurvePoint(this,' + idx + ')" style="background:none;border:1px dashed rgba(255,255,255,0.2);border-radius:3px;color:#888;padding:2px 10px;font-size:10px;cursor:pointer;">+ 添加断点</button></td></tr>'
    + '</table></td>';
  cr.innerHTML = curveHtml;
  // 如果分类行不存在且选定了分类，创建分类行并插入
  if (cat && !foundCat) {
    var catTr = document.createElement('tr');
    catTr.style.background = 'rgba(255,255,255,0.03)';
    catTr.innerHTML = '<td colspan="4" style="padding:4px 8px;color:#888;font-size:10px;font-weight:600;letter-spacing:1px;border-bottom:1px solid #333;">▸ ' + cat + '</td>';
    if (insertBefore) {
      tbl.insertBefore(catTr, insertBefore);
    } else {
      tbl.appendChild(catTr);
    }
  }
  // 重新查找插入位置（因刚可能插入了分类行）
  if (cat && !insertBefore) {
    var insertAfter = tbl.querySelector('tr:last-child');
    tbl.appendChild(tr);
    tbl.appendChild(cr);
  } else if (insertBefore) {
    tbl.insertBefore(tr, insertBefore);
    tbl.insertBefore(cr, insertBefore);
  } else {
    tbl.appendChild(tr);
    tbl.appendChild(cr);
  }
  // 关闭添加弹窗
  var backdrop = document.getElementById('hldAddDimBackdrop');
  if (backdrop) backdrop.style.display = 'none';
  var modal = document.getElementById('hldAddDimModal');
  if (modal) modal.style.display = 'none';
  // 更新数据
  _hldDimsData.push({key: key, name: label, w: 5, curve: curve});
  markHldDimsDirty();
  updateHldTotalWeight();
}
function toggleHldCurve(btn, idx) {
  var row = btn.closest('tr').nextElementSibling;
  if (row && row.classList.contains('hld-curve-row') && parseInt(row.dataset.idx) === idx) {
    row.style.display = row.style.display === 'none' ? '' : 'none';
  }
}
function addHldCurvePoint(btn, idx) {
  var tbl = btn.closest('table');
  var lastRow = tbl.querySelector('tr:last-child');
  var newRow = document.createElement('tr');
  newRow.innerHTML = '<td style="padding:2px 4px;"><input type="number" step="any" value="0" style="width:70px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:3px;color:#e0e0e0;padding:2px 4px;font-family:Consolas;font-size:11px;" onchange="markHldDimsDirty()"> →</td>'
    + '<td style="padding:2px 4px;"><input type="number" step="any" value="0" style="width:60px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.1);border-radius:3px;color:#e0e0e0;padding:2px 4px;font-family:Consolas;font-size:11px;" onchange="markHldDimsDirty()"></td>'
    + '<td style="padding:2px 4px;"><button onclick="this.closest(\'tr\').remove();markHldDimsDirty()" style="background:none;border:none;color:#ef5350;cursor:pointer;font-size:12px;">✖</button></td>';
  lastRow.parentNode.insertBefore(newRow, lastRow);
}
function markHldDimsDirty() { _hldDimsDirty = true; }
/** 实时更新总权重显示 */
function updateHldTotalWeight() {
  var total = 0;
  var modal = document.getElementById('hldDimModal');
  if (modal) {
    var tbody = modal.querySelector('table > tbody');
    if (tbody) {
      // 只取 tbody 的直接子 tr（排除嵌套曲线表内的 tr）
      Array.prototype.forEach.call(tbody.children, function(tr){
        if (tr.tagName !== 'TR' || tr.classList.contains('hld-curve-row')) return;
        var td = tr.querySelector('td:nth-child(2)');
        if (td) {
          var inp = td.querySelector('input[type="number"]');
          if (inp) total += parseInt(inp.value) || 0;
        }
      });
    }
  }
  var el = document.getElementById('hldTotalWeightVal');
  if (el) {
    el.textContent = total;
    var container = el.parentElement;
    if (container) {
      if (total === 100) {
        container.style.color = '#66bb6a';
      } else if (total > 100) {
        container.style.color = '#ef5350';
      } else {
        container.style.color = '#ffa726';
      }
    }
  }
}
var _hldDimsDirty = false;
function _readHldDimsFromUI() {
  var tbl = document.getElementById('hldDimModal').querySelector('table');
  var rows = tbl.querySelectorAll('tbody tr:not(.hld-curve-row)');
  var dims = [];
  rows.forEach(function(tr){
    var nameEl = tr.querySelector('td:first-child');
    if (!nameEl) return;
    var key = nameEl.textContent.trim();
    // Actually key is in the span
    var keySpan = nameEl.querySelector('span');
    if (!keySpan) return;
    var dimKey = keySpan.textContent.trim();
    var wInput = tr.querySelector('input[type="number"]');
    var w = wInput ? parseInt(wInput.value) || 1 : 1;
    // Read curve from the hidden row
    var curveRow = tr.nextElementSibling;
    var curve = [];
    if (curveRow && curveRow.classList.contains('hld-curve-row')) {
      var inputs = curveRow.querySelectorAll('tr:not(:last-child)');
      inputs.forEach(function(cr){
        var ins = cr.querySelectorAll('input');
        if (ins.length >= 2) curve.push([parseFloat(ins[0].value)||0, parseFloat(ins[1].value)||0]);
      });
    }
    var orig = _hldDimsData.find(function(d){ return d.key === dimKey; });
    dims.push({key: dimKey, name: orig ? orig.name : dimKey, w: w, curve: curve.length >= 2 ? curve : (orig ? orig.curve : [[0,0],[100,100]])});
  });
  return dims;
}
function saveHldDims() {
  var dims = _readHldDimsFromUI();
  fetch(API + '/api/holdings-dims/save', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({dims:dims})})
    .then(function(r){ return r.json(); }).then(function(d){
      if (d.ok) { closeHldDimEditor(); _refreshHoldingsContent(); }
      else alert('保存失败: ' + (d.error||''));
    });
}
function resetHldDims() {
  if (!confirm('确定重置为默认设置？')) return;
  fetch(API + '/api/holdings-dims/reset', {method:'POST'})
    .then(function(r){ return r.json(); }).then(function(d){
      if (d.ok) { closeHldDimEditor(); _refreshHoldingsContent(); }
    });
}
/** 刷新持仓弹窗评分数据（无需重新打开弹窗） */
function _refreshHoldingsContent() {
  var code = window._hldFundCode;
  var name = window._hldFundName;
  if (!code || !name) return;
  var content = document.getElementById('holdingsContent');
  if (content) content.innerHTML = '<span style="color:#888;">⏳ 刷新评分...</span>';
  showHoldings(code, name);
}
function calibrateHldDims() {
  // 从持仓弹窗中获取当前基金代码
  var modal = document.getElementById('holdingsModal');
  var code = '';
  if (modal) {
    var m = modal.textContent.match(/\b\d{6}\b/);
    if (m) code = m[0];
  }
  if (!code) { alert('请先打开基金持仓弹窗'); return; }
  if (!confirm('基于当前基金持仓数据自动校准评分曲线，确定继续？')) return;
  var btn = document.querySelector('#hldDimModal button:first-child');
  if (btn) { btn.disabled = true; btn.textContent = '⏳ 校准中...'; }
  fetch(API + '/api/holdings-dims/calibrate', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({code:code})})
    .then(function(r){ return r.json(); }).then(function(d){
      if (d.ok) {
        if (btn) { btn.disabled = false; btn.textContent = '📐 自动校准'; }
        closeHldDimEditor();
        _refreshHoldingsContent();
      } else {
        if (btn) { btn.disabled = false; btn.textContent = '📐 自动校准'; }
        alert('校准失败: ' + (d.error||''));
      }
    }).catch(function(e){
      if (btn) { btn.disabled = false; btn.textContent = '📐 自动校准'; }
      alert('校准失败: ' + (e.message||e));
    });
}

/** 持仓评分明细弹窗 */
function showHldScoreDetail(stockName, stockCode, tdEl) {
  var data = window._hldHoldingsData;
  if (!data) return;
  var h = null;
  for (var i = 0; i < data.length; i++) {
    if (data[i].c === stockCode) { h = data[i]; break; }
  }
  if (!h || !h.hld_dim_scores) return;
  var dims = h.hld_dim_scores.sort(function(a,b){ return b.w - a.w; });
  var html = '<div style="background:#1a1a1a;border:1px solid #333;border-radius:8px;padding:16px;margin:8px 0;font-size:12px;color:#ccc;max-height:80vh;overflow-y:auto;">'
    + '<div style="font-size:13px;font-weight:600;color:#e0e0e0;margin-bottom:6px;">📊 ' + htmlEscape(stockName) + ' <span style="color:#666;font-size:11px;">' + stockCode + '</span> 评分明细</div>'
    + '<div style="font-size:11px;color:#666;margin-bottom:4px;">总分: <span style="font-weight:600;color:' + (h.hld_score >= 80 ? '#66bb6a' : h.hld_score >= 60 ? '#42a5f5' : h.hld_score >= 40 ? '#ffa726' : '#ef5350') + ';">' + h.hld_score + '</span></div>'
    + '<div style="font-size:10px;color:#555;margin-bottom:6px;border-bottom:1px solid #333;padding-bottom:6px;">'
    + '📅 <span style="color:#4dd0e1;">●</span>一季报 <span style="color:#66bb6a;">●</span>半年报 <span style="color:#ffa726;">●</span>三季报 <span style="color:#ab47bc;">●</span>年报'
    + ' — 财报数据按季度着色，点击股票名前的 Q 标签可查看财报详细分析。仅供参考。'
    + '</div>'
    + '<table style="width:100%;border-collapse:collapse;font-size:11px;">'
    + '<thead><tr style="background:#2a2a2a;"><th style="padding:4px 6px;text-align:left;color:#888;border-bottom:1px solid #444;">维度</th>'
    + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;">实际值</th>'
    + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;">得分</th>'
    + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;">权重</th>'
    + '<th style="padding:4px 6px;text-align:right;color:#888;border-bottom:1px solid #444;">贡献</th></tr></thead><tbody>';
  // 先算总权重
  var totalW = 0;
  dims.forEach(function(d){ totalW += d.w; });
  var totalContrib = 0;
  dims.forEach(function(d){
    var val = d.v;
    var score = d.s;
    var isNull = (val === null || val === undefined);
    // 贡献 = 得分 × 权重 ÷ 总权重，使贡献之和 = 总分
    var rawScore = isNull ? 50 : score;
    var contrib = totalW > 0 ? rawScore * d.w / totalW : 0;
    totalContrib += contrib;
    var valStr = isNull ? '-' : (typeof val === 'number' ? (Math.abs(val) >= 100 ? val.toFixed(1) : val.toFixed(2)) : val);
    var scoreColor = isNull ? '#ffa726' : (score >= 80 ? '#66bb6a' : score >= 40 ? '#ffa726' : '#ef5350');
    var src = _HLD_DATA_SRC[d.k] || '';
    var srcColor = '#888';
    var srcTip = '';
    var srcLabel = '';
    if (src === '财报' && h.fgl_date) {
      var _fglM = parseInt(h.fgl_date.substring(5, 7), 10);
      var _fglY = parseInt(h.fgl_date.substring(0, 4), 10);
      var _q;
      if (_fglM <= 3) { _q = '一季报'; srcColor = '#4dd0e1'; }
      else if (_fglM <= 6) { _q = '半年报'; srcColor = '#66bb6a'; }
      else if (_fglM <= 9) { _q = '三季报'; srcColor = '#ffa726'; }
      else { _q = '年报'; srcColor = '#ab47bc'; }
      srcLabel = _q;
      srcTip = _fglY + '年' + _q;
    } else if (src) {
      srcColor = _HLD_SRC_COLORS[src] || '#888';
      srcLabel = src;
      srcTip = _HLD_SRC_TIPS[src] || '';
    }
    html += '<tr><td style="padding:3px 6px;border-bottom:1px solid #333;color:#e0e0e0;cursor:help;" title="' + htmlEscape(_HLD_DIM_DESC[d.k] || '') + '">' + htmlEscape(d.n) + (_HLD_LOCKED_KEYS[d.k] ? ' <span style="color:#888;font-size:9px;">🔒</span>' : '') + (isNull ? ' <span style="color:#555;">(中性)</span>' : '') + (src ? ' <span style="color:' + srcColor + ';font-size:8px;border:1px solid ' + srcColor + ';border-radius:2px;padding:0 3px;cursor:help;" title="' + htmlEscape(srcTip) + '">' + srcLabel + '</span>' : '') + '</td>'
      + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + valStr + '</td>'
      + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:' + scoreColor + ';">' + (isNull ? '50.0' : score.toFixed(1)) + '</td>'
      + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + d.w + '%</td>'
      + '<td style="padding:3px 6px;text-align:right;border-bottom:1px solid #333;font-family:Consolas;color:#888;">' + contrib.toFixed(1) + '</td></tr>';
  });
  var avgScore = totalW > 0 ? totalContrib.toFixed(1) : '0.0';
  html += '<tr><td style="padding:4px 6px;border-top:1px solid #555;color:#888;" colspan="2">合计</td>'
    + '<td style="padding:4px 6px;text-align:right;border-top:1px solid #555;font-family:Consolas;font-weight:600;color:#66bb6a;">' + avgScore + '</td>'
    + '<td style="padding:4px 6px;text-align:right;border-top:1px solid #555;font-family:Consolas;color:#888;">' + totalW + '%</td>'
    + '<td style="padding:4px 6px;text-align:right;border-top:1px solid #555;font-family:Consolas;color:#888;">' + totalContrib.toFixed(1) + '</td></tr>'
    + '<td style="padding:4px 6px;text-align:right;border-top:1px solid #555;font-family:Consolas;color:#888;">' + totalContrib.toFixed(1) + '</td></tr>'
    + '</tbody></table>'
    + '<button onclick="this.closest(\'#hldScoreModal\').style.display=\'none\';document.getElementById(\'hldScoreBackdrop\').style.display=\'none\'" style="margin-top:10px;background:#333;border:1px solid #555;border-radius:4px;color:#ccc;padding:4px 12px;cursor:pointer;">关闭</button></div>';
  var backdrop = document.getElementById("hldScoreBackdrop");
  if (!backdrop) { backdrop = document.createElement("div"); backdrop.id = "hldScoreBackdrop"; document.body.appendChild(backdrop); }
  backdrop.style.cssText = "position:fixed;top:0;left:0;right:0;bottom:0;z-index:99998;background:rgba(0,0,0,0.5);";
  backdrop.onclick = function(){ backdrop.style.display='none'; var m=document.getElementById('hldScoreModal'); if(m)m.style.display='none'; };
  var el = document.getElementById("hldScoreModal");
  if (!el) { el = document.createElement("div"); el.id = "hldScoreModal"; document.body.appendChild(el); }
  el.style.cssText = "position:fixed;top:50%;left:50%;transform:translate(-50%,-50%);z-index:99999;width:95%;max-width:500px;";
  el.onclick = function(e){ e.stopPropagation(); };
  el.innerHTML = html;
}

function _quarterName(dateStr) {
  var m = parseInt(String(dateStr || '').substring(5, 7), 10);
  if (!isFinite(m)) return '财报';
  if (m <= 3) return '一季报';
  if (m <= 6) return '半年报';
  if (m <= 9) return '三季报';
  return '年报';
}
function _frColor(score) {
  return score >= 80 ? '#66bb6a' : score >= 65 ? '#42a5f5' : score >= 50 ? '#ffa726' : '#ef5350';
}
function _frVal(v, unit) {
  if (v === null || v === undefined || v === '') return '-';
  var n = Number(v);
  if (!isFinite(n)) return htmlEscape(String(v));
  var s = Math.abs(n) >= 100 ? n.toFixed(1) : n.toFixed(2);
  return s + (unit || '');
}
function closeFinReport() {
  var b = document.getElementById('finReportBackdrop');
  var m = document.getElementById('finReportModal');
  if (b) b.style.display = 'none';
  if (m) m.style.display = 'none';
}
function showFinReport(fullCode) {
  var m = String(fullCode || '').match(/^(sh|sz|hk)(\d{6})$/);
  var market = m ? m[1] : '';
  var code = m ? m[2] : String(fullCode || '').replace(/\D/g, '');
  if (!code) return;
  if (!market) market = code.charAt(0) === '6' ? 'sh' : 'sz';
  var name = code;
  var list = window._hldHoldingsData || [];
  for (var i = 0; i < list.length; i++) {
    if (list[i].c === code) { name = list[i].n || name; break; }
  }

  var backdrop = document.getElementById('finReportBackdrop');
  if (!backdrop) {
    backdrop = document.createElement('div');
    backdrop.id = 'finReportBackdrop';
    document.body.appendChild(backdrop);
  }
  backdrop.style.cssText = 'position:fixed;top:0;left:0;right:0;bottom:0;z-index:99998;background:rgba(0,0,0,0.62);';
  backdrop.onclick = closeFinReport;

  var el = document.getElementById('finReportModal');
  if (!el) {
    el = document.createElement('div');
    el.id = 'finReportModal';
    document.body.appendChild(el);
  }
  el.style.cssText = 'position:fixed;top:50%;left:50%;transform:translate(-50%,-50%);z-index:99999;width:94%;max-width:780px;';
  el.onclick = function(e){ e.stopPropagation(); };
  el.innerHTML = '<div style="background:#1a1a2e;border:1px solid rgba(255,255,255,0.08);border-radius:12px;box-shadow:0 12px 48px rgba(0,0,0,0.6);max-height:88vh;display:flex;flex-direction:column;">'
    + '<div style="flex-shrink:0;padding:16px 20px 10px;border-bottom:1px solid rgba(255,255,255,0.06);display:flex;justify-content:space-between;align-items:center;background:#1a1a2e;border-radius:12px 12px 0 0;">'
    + '<div><span style="font-size:16px;font-weight:700;color:#e0e0e0;">' + htmlEscape(name) + '</span>'
    + ' <span style="font-family:Consolas;font-size:12px;color:#666;">' + htmlEscape(code) + '</span>'
    + ' <span style="font-size:11px;color:#777;margin-left:6px;">财报详细分析</span></div>'
    + '<span onclick="closeFinReport()" style="cursor:pointer;color:#555;font-size:20px;line-height:1;">&times;</span></div>'
    + '<div id="finReportContent" style="flex:1;overflow-y:auto;padding:14px 20px 8px;color:#ccc;font-size:12px;scrollbar-width:thin;scrollbar-color:rgba(255,255,255,0.08) transparent;">'
    + '<div style="text-align:center;padding:30px;color:#888;">⏳ 正在解析财报...</div></div>'
    + '<div style="flex-shrink:0;padding:8px 20px 12px;font-size:10px;color:#555;text-align:center;border-top:1px solid rgba(255,255,255,0.04);">数据来源：新浪财经公开财报 · 自动分析仅供参考，不构成投资建议</div>'
    + '</div>';

  var reqId = (window._frReqId || 0) + 1;
  window._frReqId = reqId;
  fetch(API + '/api/stock-fin-report?code=' + encodeURIComponent(code) + '&market=' + encodeURIComponent(market))
    .then(function(r){ return r.json(); })
    .then(function(d){
      if (reqId !== window._frReqId) return;  // 已切换到另一只股票
      var content = document.getElementById('finReportContent');
      if (!content) return;
      if (!d || !d.ok) {
        content.innerHTML = '<div style="padding:24px;text-align:center;color:#ef5350;">' + htmlEscape((d && d.error) || '财报数据获取失败') + '</div>';
        return;
      }
      var h = [];
      // ── 综合评分 + 摘要 ──
      var scoreColor = _frColor(d.score);
      var reportLabel = (d.period_labels && d.period_labels[0]) || d.report_date || '-';
      h.push('<div style="display:flex;gap:14px;align-items:flex-start;padding:2px 0 12px;">'
        + '<div style="flex-shrink:0;width:70px;height:70px;border-radius:50%;border:3px solid ' + scoreColor + ';display:flex;flex-direction:column;align-items:center;justify-content:center;background:rgba(255,255,255,0.02);">'
        + '<span style="font-size:22px;font-weight:700;color:' + scoreColor + ';font-family:Consolas;">' + Number(d.score).toFixed(1) + '</span>'
        + '<span style="font-size:10px;color:#888;">' + htmlEscape(d.grade) + '</span></div>'
        + '<div style="flex:1;min-width:0;">'
        + '<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:5px;">'
        + '<span style="font-size:10px;color:#888;border:1px solid #444;border-radius:3px;padding:1px 5px;">' + htmlEscape(reportLabel) + ' 财报</span>'
        + '<span style="font-size:10px;color:#888;border:1px solid #444;border-radius:3px;padding:1px 5px;">现价 ' + _frVal(d.quote && d.quote.price, '') + '</span>'
        + '<span style="font-size:10px;color:' + ((d.quote && d.quote.change_pct > 0) ? '#ef5350' : (d.quote && d.quote.change_pct < 0 ? '#66bb6a' : '#888')) + ';border:1px solid #444;border-radius:3px;padding:1px 5px;">' + (d.quote && d.quote.change_pct > 0 ? '+' : '') + _frVal(d.quote && d.quote.change_pct, '%') + '</span>'
        + '<span style="font-size:10px;color:#888;border:1px solid #444;border-radius:3px;padding:1px 5px;" title="按现在的利润水平，股价大约多少年能回本">大约几年回本 ' + _frVal(d.quote && d.quote.pe, '年') + '</span>'
        + '<span style="font-size:10px;color:#888;border:1px solid #444;border-radius:3px;padding:1px 5px;" title="股价是公司每股净资产的几倍，倍数越高通常越贵">股价相对净资产 ' + _frVal(d.quote && d.quote.pb, '倍') + '</span>'
        + '<span style="font-size:10px;color:#888;border:1px solid #444;border-radius:3px;padding:1px 5px;">市值 ' + _frVal(d.quote && d.quote.market_cap, '亿') + '</span>'
        + '</div>'
        + '<div style="color:#8ab4f8;font-size:10px;margin-bottom:2px;">一句话看懂</div>'
        + '<div style="color:#ddd;line-height:1.65;">' + htmlEscape(d.summary || '') + '</div>'
        + (d.company && d.company.main_business ? '<div style="color:#777;font-size:11px;margin-top:5px;line-height:1.5;">主营：' + htmlEscape(d.company.main_business) + '</div>' : '')
        + '</div></div>');

      // ── 六维评分条 ──
      h.push('<div style="font-size:11px;color:#888;font-weight:600;margin:4px 0 6px;">📊 六个方面评分</div>');
      (d.dimensions || []).forEach(function(dim){
        var c = _frColor(dim.score);
        h.push('<div style="margin-bottom:8px;">'
          + '<div style="display:flex;justify-content:space-between;margin-bottom:2px;">'
          + '<span style="color:#ccc;">' + dim.icon + ' ' + htmlEscape(dim.name)
          + ' <span style="color:#555;font-size:10px;">重要程度 ' + dim.weight + '%</span></span>'
          + '<span style="color:' + c + ';font-family:Consolas;font-weight:600;">' + Number(dim.score).toFixed(1) + '</span></div>'
          + '<div style="height:5px;background:rgba(255,255,255,0.06);border-radius:3px;overflow:hidden;">'
          + '<div style="height:100%;width:' + Math.max(0, Math.min(100, dim.score)) + '%;background:' + c + ';border-radius:3px;"></div></div>'
          + '<div style="color:#999;font-size:11px;line-height:1.55;margin-top:3px;">' + htmlEscape(dim.text || '') + '</div>'
          + '<div style="display:flex;gap:5px;flex-wrap:wrap;margin-top:3px;">'
          + (dim.metrics || []).map(function(m){
              return '<span style="font-size:10px;color:#888;background:rgba(255,255,255,0.03);border-radius:3px;padding:1px 5px;">' + htmlEscape(m[0]) + ' <b style="color:#bbb;font-family:Consolas;">' + htmlEscape(m[1]) + '</b></span>';
            }).join('')
          + '</div></div>');
      });

      // ── 多期趋势表 ──
      if (d.periods && d.periods.length && d.trend && d.trend.length) {
        h.push('<div style="font-size:11px;color:#888;font-weight:600;margin:10px 0 5px;">📅 最近几期变化 <span style="color:#555;font-weight:400;">（最近 ' + d.periods.length + ' 期，最新在前；一季报/半年报/三季报是“年初到现在”的累计数，不是单季）</span></div>');
        h.push('<div style="overflow-x:auto;"><table style="width:100%;border-collapse:collapse;font-size:11px;white-space:nowrap;">'
          + '<thead><tr style="background:#252535;"><th style="padding:4px 6px;text-align:left;color:#888;border-bottom:1px solid #444;">指标</th>'
          + (d.period_labels || []).map(function(p){ return '<th style="padding:4px 8px;text-align:right;color:#888;border-bottom:1px solid #444;">' + htmlEscape(p) + '</th>'; }).join('')
          + '</tr></thead><tbody>');
        d.trend.forEach(function(row){
          var isGrowth = row.key === 'rev_growth' || row.key === 'profit_growth';
          h.push('<tr><td style="padding:3px 6px;border-bottom:1px solid #2a2a3a;color:#aaa;">' + htmlEscape(row.name) + '</td>');
          (row.values || []).forEach(function(v){
            var color = '#ccc';
            if (isGrowth && v !== null && v !== undefined) color = v >= 0 ? '#ef5350' : '#66bb6a';
            h.push('<td style="padding:3px 8px;text-align:right;border-bottom:1px solid #2a2a3a;font-family:Consolas;color:' + color + ';">' + _frVal(v, row.unit) + '</td>');
          });
          h.push('</tr>');
        });
        h.push('</tbody></table></div>');
      }

      // ── 风险提示 ──
      if (d.risks && d.risks.length) {
        h.push('<div style="font-size:11px;color:#888;font-weight:600;margin:12px 0 4px;">⚠️ 需要留意的地方</div>');
        d.risks.forEach(function(r){
          h.push('<div style="padding:3px 0;color:#e0b060;font-size:11px;line-height:1.5;">• ' + htmlEscape(r) + '</div>');
        });
      }
      if (d.glossary && d.glossary.length) {
        h.push('<details style="margin-top:12px;border-top:1px solid rgba(255,255,255,0.05);padding-top:6px;">'
          + '<summary style="cursor:pointer;color:#888;font-size:11px;font-weight:600;">📖 名词说明（点开）</summary>');
        d.glossary.forEach(function(g){
          h.push('<div style="padding:3px 0;font-size:11px;line-height:1.5;">'
            + '<span style="color:#bbb;">' + htmlEscape(g.term || '') + '</span>：'
            + '<span style="color:#888;">' + htmlEscape(g.desc || '') + '</span></div>');
        });
        h.push('</details>');
      }
      if (d.company && (d.company.listing_date || d.company.industry)) {
        h.push('<div style="margin-top:10px;padding-top:6px;border-top:1px solid rgba(255,255,255,0.05);color:#666;font-size:10px;">'
          + '上市：' + htmlEscape(d.company.listing_date || '-') + ' · 公司类型：' + htmlEscape(d.company.industry || '-')
          + '</div>');
      }
      content.innerHTML = h.join('');
    })
    .catch(function(){
      if (reqId !== window._frReqId) return;
      var content = document.getElementById('finReportContent');
      if (content) content.innerHTML = '<div style="padding:24px;text-align:center;color:#ef5350;">财报分析加载失败，请稍后重试</div>';
    });
}

function showStockInfo(name, fullCode) {
  var backdrop = document.getElementById("stockInfoBackdrop");
  if (!backdrop) {
    backdrop = document.createElement("div");
    backdrop.id = "stockInfoBackdrop";
    document.body.appendChild(backdrop);
  }
  backdrop.style.cssText = "position:fixed;top:0;left:0;right:0;bottom:0;z-index:99998;background:rgba(0,0,0,0.5);";
  backdrop.onclick = function(){ backdrop.style.display='none'; var m=document.getElementById('stockInfoModal'); if(m)m.style.display='none'; };

  var el = document.getElementById("stockInfoModal");
  if (!el) {
    el = document.createElement("div");
    el.id = "stockInfoModal";
    document.body.appendChild(el);
  }
  el.innerHTML = '<div style="background:#1a1a2e;border:1px solid rgba(255,255,255,0.08);border-radius:12px;box-shadow:0 12px 48px rgba(0,0,0,0.6);max-height:85vh;display:flex;flex-direction:column;">'
    + '<div style="flex-shrink:0;padding:20px 20px 10px;border-bottom:1px solid rgba(255,255,255,0.06);display:flex;justify-content:space-between;align-items:center;background:#1a1a2e;border-radius:12px 12px 0 0;">'
    + '<div><span style="font-size:16px;font-weight:700;color:#e0e0e0;">' + htmlEscape(name) + '</span>'
    + ' <span style="font-family:Consolas;font-size:12px;color:#666;">' + fullCode + '</span></div>'
    + '<span onclick="var b=document.getElementById(\'stockInfoBackdrop\');var m=document.getElementById(\'stockInfoModal\');if(b)b.style.display=\'none\';if(m)m.style.display=\'none\';" style="cursor:pointer;color:#555;font-size:20px;line-height:1;">&times;</span></div>'
    + '<div id="stockInfoContent" style="flex:1;overflow-y:auto;padding:14px 20px 10px;text-align:center;color:#888;font-size:13px;scrollbar-width:thin;scrollbar-color:rgba(255,255,255,0.08) transparent;">\u23f3 \u52a0\u8f7d\u4e2d...</div>'
    + '<div style="flex-shrink:0;padding:6px 20px 14px;font-size:11px;color:#444;text-align:center;border-top:1px solid rgba(255,255,255,0.03);">点击背景关闭</div>'
    + '</div>';
  el.style.cssText = "position:fixed;top:50%;left:50%;transform:translate(-50%,-50%);z-index:99999;width:90%;max-width:420px;";
  el.onclick = function(e){ e.stopPropagation(); };

  // 并行获取行情和公司资料
  var codeNum = fullCode.replace(/[a-z]/g, '');
  var marketPro = Promise.all([
    fetch(API + '/api/stock-info?code=' + encodeURIComponent(fullCode)).then(function(r){ return r.json(); }),
    fetch(API + '/api/stock-profile?code=' + codeNum).then(function(r){ return r.json(); }).catch(function(){ return {ok:false}; }),
  ]);

  marketPro.then(function(results){
    var content = document.getElementById('stockInfoContent');
    var d = results[0], pd = results[1];
    if (!d.ok || !d.data) {
      content.innerHTML = '<span style="color:#666;">暂无数据</span>';
      return;
    }
    var s = d.data, p = pd.ok && pd.data ? pd.data : null;

    function _fmt(v, unit, dec) {
      if (v === null || v === undefined || v === '') return '-';
      if (dec !== undefined && typeof v === 'number') return v.toFixed(dec) + (unit||'');
      return v + (unit||'');
    }
    function _chgClass(v) { return v > 0 ? '#ef5350' : v < 0 ? '#66bb6a' : '#bbb'; }
    function _sec(t) { return '<div style="font-size:11px;color:#888;font-weight:600;letter-spacing:0.5px;padding:8px 0 4px;border-top:1px solid rgba(255,255,255,0.05);margin-top:4px;">' + t + '</div>'; }
    function _row(l, v, s) { return '<div style="display:flex;justify-content:space-between;padding:3px 0;font-size:12px;border-bottom:1px solid rgba(255,255,255,0.02);"><span style="color:#888;">' + l + '</span><span style="font-family:Consolas;text-align:right;' + (s||'color:#ccc;') + '">' + v + '</span></div>'; }
    function _row2(l1,v1,l2,v2) { return '<div style="display:flex;padding:3px 0;font-size:12px;border-bottom:1px solid rgba(255,255,255,0.02);"><span style="flex:1;display:flex;justify-content:space-between;padding-right:6px;"><span style="color:#888;">' + l1 + '</span><span style="font-family:Consolas;color:#ccc;text-align:right;">' + v1 + '</span></span><span style="flex:1;display:flex;justify-content:space-between;padding-left:6px;"><span style="color:#888;">' + l2 + '</span><span style="font-family:Consolas;color:#ccc;text-align:right;">' + v2 + '</span></span></div>'; }

    var chgColor = _chgClass(s.change_pct);
    var html = '';

    // ── 公司概况 ──
    if (p && p.main_business) {
      html += _sec('🏢 公司概况')
        + '<div style="padding:0 0 6px;font-size:12px;color:#ccc;line-height:1.5;">' + htmlEscape(p.main_business) + '</div>'
        + _row2('上市', _fmt(p.listing_date), '成立', _fmt(p.establish_date))
        + _row2('发行价', _fmt(p.issue_price), '注册资本', (p.registered_capital||'').replace(/万元.*/,'').replace(/(\d+)/g,function(m){return (parseInt(m)/10000).toFixed(1)+'亿';}))
        + _row2('组织', _fmt(p.organization_form), '市场', _fmt(p.listing_market));
      if (p.website) {
        var site = p.website.replace(/https?:\/\//,'').replace(/\/$/,'');
        html += _row('网址', '<span style="color:#42a5f5;">' + htmlEscape(site) + '</span>', '');
      }
    }

    // ── 财务指标 ──
    if (p && p.finances) {
      var f = p.finances;
      html += _sec('📋 财务指标')
        + _row2('每股收益', _fmt(f.eps, '', 2), '每股净资产', _fmt(f.bps, '', 2))
        + _row2('ROE', _fmt(f.roe, '%', 2), '主营利润率', _fmt(f.profit_margin, '%', 2))
        + _row2('净利增长', '<span style="color:' + _chgClass(f.net_profit_growth||0) + ';">' + (f.net_profit_growth>0?'+':'') + _fmt(f.net_profit_growth, '%', 2) + '</span>',
                '营收增长', '<span style="color:' + _chgClass(f.revenue_growth||0) + ';">' + (f.revenue_growth>0?'+':'') + _fmt(f.revenue_growth, '%', 2) + '</span>')
        + _row2('资产负债率', _fmt(f.debt_ratio, '%', 2), '流动/速动', _fmt(f.current_ratio, '', 2) + ' / ' + _fmt(f.quick_ratio, '', 2));
    }

    // ── 前五大股东 ──
    if (p && p.shareholders && p.shareholders.length) {
      html += _sec('👥 前十大股东' + (p.fund_count ? (' · ' + p.fund_count + '家基金持有') : ''));
      p.shareholders.forEach(function(sh, i){
        html += '<div style="display:flex;justify-content:space-between;align-items:center;padding:3px 0;font-size:12px;border-bottom:1px solid rgba(255,255,255,0.02);">'
          + '<span style="display:inline-flex;align-items:center;gap:6px;"><span style="display:inline-flex;align-items:center;justify-content:center;width:18px;height:18px;border-radius:50%;background:rgba(255,255,255,0.05);color:#888;font-size:10px;font-weight:600;">' + (i+1) + '</span>'
          + '<span style="color:#ccc;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:220px;">' + htmlEscape(sh.name) + '</span></span>'
          + '<span style="font-family:Consolas;font-weight:600;color:#e0e0e0;">' + _fmt(sh.pct, '%') + '</span></div>';
      });
    }

    // ── 价格区 ──
    html += _sec('')
      + '<div style="text-align:center;padding:8px 0 6px;">'
      + '<span style="font-size:28px;font-weight:700;color:#e0e0e0;">' + _fmt(s.price, '', 2) + '</span>'
      + ' <span style="font-size:16px;color:' + chgColor + ';font-weight:600;">' + (s.change_pct > 0 ? '+' : '') + _fmt(s.change_pct, '%', 2) + '</span>'
      + ' <span style="font-size:13px;color:' + chgColor + ';">' + (s.change_amt > 0 ? '+' : '') + _fmt(s.change_amt, '', 2) + '</span>'
      + '</div>';

    // ── 今日行情 ──
    html += _sec('📊 今日行情')
      + _row2('最高', _fmt(s.high, '', 2), '最低', _fmt(s.low, '', 2))
      + _row2('今开', _fmt(s.open, '', 2), '昨收', _fmt(s.prev_close, '', 2))
      + _row('振幅', _fmt(s.amplitude, '%', 2))
    // ── 成交量 ──
    + _sec('📈 成交量')
      + _row2('成交量', _fmt(s.volume, '手'), '成交额', _fmt(s.amount, '万'))
      + _row2('外盘', '<span style="color:#66bb6a;">' + _fmt(s.buy_volume, '手') + '</span>',
              '内盘', '<span style="color:#ef5350;">' + _fmt(s.sell_volume, '手') + '</span>')
      + _row('换手率', _fmt(s.turnover_rate, '%', 2))
    // ── 估值与市值 ──
    + _sec('💰 估值与市值')
      + _row2('市盈率(PE)', _fmt(s.pe, '', 2), '总市值', _fmt(s.market_cap, '亿'))
      + _row('流通市值', _fmt(s.float_market_cap, '亿'))
    // ── 区间表现 ──
    + _sec('📅 区间表现')
      + _row2('52周最高', _fmt(s.high_52w, '', 2), '52周最低', _fmt(s.low_52w, '', 2))
      + _row('60日涨跌', '<span style="color:' + _chgClass(s.chg_60d) + ';">' + (s.chg_60d > 0 ? '+' : '') + _fmt(s.chg_60d, '%', 2) + '</span>', '');

    content.innerHTML = html;
  }).catch(function(){
    var content = document.getElementById('stockInfoContent');
    if (content) content.innerHTML = '<span style="color:#ef5350;">加载失败</span>';
  });
}

// ── 个股综合评估弹窗（技术面+消息面+历史同态）──
function _saClose(){var b=document.getElementById('stockAssessBk'),m=document.getElementById('stockAssessModal');if(b)b.remove();if(m)m.remove()}
function showStockAssess(name,fullCode,code,fundCode,fundPct,fundName){
  var bk=document.createElement('div');bk.id='stockAssessBk';
  bk.style.cssText='position:fixed;inset:0;z-index:99998;background:rgba(0,0,0,0.55)';
  bk.onclick=function(){_saClose()};
  document.body.appendChild(bk);
  var el=document.createElement('div');el.id='stockAssessModal';
  el.innerHTML='<div style="background:#1a1a2e;border-radius:14px;box-shadow:0 16px 48px rgba(0,0,0,0.7);max-height:88vh;display:flex;flex-direction:column">'
    +'<div style="padding:14px 18px 8px;border-bottom:1px solid rgba(255,255,255,0.07);display:flex;justify-content:space-between;align-items:center">'
    +'<span style="font-weight:700;font-size:15px;color:#e8eaf0">📋 '+htmlEscape(name)
    +' <span style="font-size:11px;color:#666;font-weight:400">'+fullCode+'</span></span>'
    +'<span onclick="_saClose()" style="cursor:pointer;color:#666;font-size:18px">&times;</span></div>'
    +'<div id="saBody" style="flex:1;overflow-y:auto;padding:12px 16px;font-size:13px;color:#c8ccd4">⏳ 分析中…</div></div>';
  document.body.appendChild(el);
  el.style.cssText='position:fixed;top:50%;left:50%;transform:translate(-50%,-50%);z-index:99999;width:92%;max-width:480px';
  el.onclick=function(e){e.stopPropagation()};
  fetch(API+'/api/stock-assess?code='+encodeURIComponent(code)+'&_t='+Date.now())
    .then(function(r){return r.json()})
    .then(function(d){
      var body=document.getElementById('saBody');if(!body)return;
      if(!d.ok){body.innerHTML='<p style="color:#666">'+(d.error||'失败')+'</p>';return}
      var h=[];
      var st=d.state||{};var m=st.metrics||{};
      // ── 当前状态 ──
      h.push('<div style="margin-bottom:10px">'
        +'<div style="font-weight:700;color:#9fb4d8;margin-bottom:6px;font-size:12px;">— 当前状态 —</div>'
        +'<div style="font-size:18px;font-weight:700">'+st.label+'</div>'
        +'<div class="ma-dim" style="margin-top:4px">'+st.reason+'</div>'
        +'<div class="ma-dim" style="margin-top:6px">近5天 <b class="ma-v">'+m["近5日涨跌"]+'%</b> · 近20天 <b class="ma-v">'+m["近20日涨跌"]+'%</b> · 热度 <b class="ma-v">'+m["市场热度"]+'</b>（50为正常）· 比月均价 <b class="ma-v">'+m["偏离月均价"]+'%</b></div>'
        +'</div>');
      // ── 近期消息 ──
      var news=d.news_items||[];var ns=d.news_sentiment;
      var winDays=d.news_window_days||30;
      h.push('<div style="margin-bottom:10px">'
        +'<div style="font-weight:700;color:#9fb4d8;margin-bottom:4px;font-size:12px;">📰 近期消息（近'+winDays+'天 '+news.length+' 条）</div>');
      if(!news.length){h.push('<div class="ma-dim">暂无相关消息（已查近'+winDays+'天新闻与近60天公告）</div>')}

      else{
        for(var i=0;i<news.length;i++){
          var nw=news[i];var sc=nw.sentiment>0.05?'#ef7b6d':(nw.sentiment<-0.05?'#7bc47f':'#8a929b');
          var cat=(nw.cats&&nw.cats[0]&&nw.cats[0]!=='未匹配')?nw.cats[0]:'资讯';
          var src=(nw.source==='announce')?'公告':'新闻';
          h.push('<div style="padding:5px 0;border-bottom:1px solid rgba(255,255,255,0.05)">'
            +'<b style="font-family:Consolas;color:'+sc+'">'+(nw.sentiment>0?'+':'')+nw.sentiment.toFixed(2)+'</b>'
            +' <span style="font-size:10px;background:rgba(255,255,255,0.06);padding:0 5px;border-radius:3px;color:#78909c">'+cat+'</span>'
            +' <span>'+htmlEscape(nw.title)+'</span>'
            +'<div class="ma-dim" style="padding-left:6px;font-size:10px">↳ '+(nw.source==='announce'?'公司公告':'东方财富')+' · '+String(nw.published_at||'').substring(5,10)+'</div>'
            +'</div>')
        }
        if(ns){
          h.push('<div style="margin-top:7px;font-weight:600">综合情绪：<b style="color:'+(ns.score>10?'#ef7b6d':ns.score<-10?'#7bc47f':'#90a4ae')+'">'+(ns.score>0?'偏正面 +':'偏负面 ')+ns.score+'</b>'
            +'<span class="ma-dim">（利好权重'+ns.pos_weight+' ｜ 利空权重'+ns.neg_weight+'）</span></div>')
        }
      }
      h.push('</div>');
      // ── 综合判定 ──
      var cb=d.combined||{};
      h.push('<div style="margin-bottom:10px;background:rgba(255,183,77,0.07);border:1px solid rgba(255,183,77,0.2);border-radius:8px;padding:10px 12px">'
        +'<div style="font-weight:700;color:#ffb74d;margin-bottom:5px;font-size:12px;">💡 综合判定</div>'
        +'<div>'+cb.detail+'</div>'
        +'<div style="margin-top:5px;font-weight:700">▶ 建议：'+cb.action+'</div>'
        +'</div>');
      // ── 历史同态统计表（5/20/60日）──
      var hists=[['后5日',d.hist_5d],['后20日',d.hist_20d],['后60日',d.hist_60d]];
      var hasHist = hists.some(function(x){return x[1]&&x[1].occurrences>0});
      if(hasHist){
        h.push('<div style="margin-bottom:10px">'
          +'<div style="font-weight:700;color:#9fb4d8;margin-bottom:6px;font-size:12px;">📊 该股历史上「'+st.label.replace(/^.. /,'')+'」后的表现</div>'
          +'<table style="width:100%;border-collapse:collapse;font-size:11px">'
          +'<tr style="color:#78909c;text-align:center">'
          +'<td style="padding:3px;text-align:left">周期</td><td>上涨占比</td><td>平均涨跌</td><td>样本</td></tr>');
        for(var hi2=0;hi2<hists.length;hi2++){
          var hh=hists[hi2][1];
          if(hh&&hh.occurrences>0){
            var hc=hh.avg_fwd>0?'#ef7b6d':(hh.avg_fwd<0?'#7bc47f':'#8a929b');
            h.push('<tr style="border-top:1px solid rgba(255,255,255,0.05);text-align:center;color:#c8ccd4">'
              +'<td style="padding:4px;text-align:left;color:#8a929b">'+hists[hi2][0]+'</td>'
              +'<td>'+hh.win_rate+'%</td>'
              +'<td style="color:'+hc+'">'+(hh.avg_fwd>0?'+':'')+hh.avg_fwd+'%</td>'
              +'<td>'+hh.occurrences+'次</td></tr>')
          } else {
            h.push('<tr style="border-top:1px solid rgba(255,255,255,0.05);text-align:center;color:#555">'
              +'<td style="padding:4px;text-align:left;color:#8a929b">'+hists[hi2][0]+'</td>'
              +'<td colspan="3">数据不足</td></tr>')
          }
        }
        h.push('</table>'
          +'<div class="ma-dim" style="margin-top:5px">历史样本量：'+(d.hist_20d?d.hist_20d.confidence_stars:'★☆☆')+'（非重叠样本数；不代表预测置信度）</div>'
          +'</div>');
      }
      // ── 影响你持有的基金 ──
      if(fundCode && fundPct!=='' && fundPct!=='0' && fundPct!=null){
        h.push('<div style="margin-bottom:10px;background:rgba(255,255,255,0.03);border-radius:8px;padding:9px 12px">'
          +'<div style="font-weight:700;color:#9fb4d8;margin-bottom:5px;font-size:12px;">⚠️ 影响你持有的基金</div>'
          +'<div style="font-size:12px;color:#c8ccd4">' + htmlEscape(fundName || '该基金') + ' <span style="color:#555;font-size:10px;">(' + htmlEscape(fundCode) + ')</span></div>'
          +'<div style="font-size:12px;color:#c8ccd4;margin-top:2px">该股持仓占比 <b class="ma-v">'+fundPct+'%</b></div>'
          +'</div>')
      }
      body.innerHTML=h.join('')
    })
    .catch(function(){var b=document.getElementById('saBody');if(b)b.innerHTML='<p style="color:#666">网络请求失败</p>'})
}


// 走势图放大弹窗（今日分时 + 近1月/近3月/近6月/近1年/近2年/近3年）
var _trendModal = {
  svg:null, crosshair:null, tooltip:null, pts:[], w:460, h:220, pad:40,
  code:'', name:'', mode:'', timer:null, loading:false, initial:null, reqId:0
};
var _TREND_RANGES = [
  {label:'今日分时', months:0},
  {label:'近1月', months:1},
  {label:'近3月', months:3},
  {label:'近6月', months:6},
  {label:'近1年', months:12},
  {label:'近2年', months:24},
  {label:'近3年', months:36}
];
function showTrendChart(el) {
  var raw = el.getAttribute('data-trend');
  if (!raw) return;
  var data;
  try { data = JSON.parse(raw); } catch(e) { return; }
  var dates = data.d, dayVals = data.v;
  if (!dates || !dayVals || dayVals.length < 2) return;
  _trendModal.name = el.getAttribute('data-name') || '走势图';
  _trendModal.code = el.getAttribute('data-code') || '';
  _trendModal.initial = { dates: dates, vals: dayVals };
  _openTrendModal();
  _setTrendRangeActive(0);
  _loadIntraday(false);
}
function showFundIntraday(code, name) {
  if (!code) return;
  _trendModal.name = name || '今日分时';
  _trendModal.code = code;
  _trendModal.initial = null;
  _openTrendModal();
  _setTrendRangeActive(0);
  _loadIntraday(false);
}
function _openTrendModal() {
  _stopTrendTimer();
  _trendModal.reqId = (_trendModal.reqId || 0) + 1;  // 让上一个基金未完成的请求失效
  _trendModal.loading = false;
  var backdrop = document.getElementById('trendBackdrop');
  if (!backdrop) {
    backdrop = document.createElement('div');
    backdrop.id = 'trendBackdrop';
    backdrop.style.cssText = 'position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,0.6);z-index:99998;display:flex;align-items:center;justify-content:center;';
    backdrop.onclick = function(){ _closeTrendModal(); };
    document.body.appendChild(backdrop);
  }
  backdrop.style.display = 'flex';
  // 大盘分时弹窗也复用同一个 backdrop，每次打开都要把关闭行为切回本弹窗
  backdrop.onclick = function(){ _closeTrendModal(); };
  var btnHtml = '';
  for (var i = 0; i < _TREND_RANGES.length; i++) {
    var r = _TREND_RANGES[i];
    btnHtml += '<button data-months="' + r.months + '" onclick="switchTrendRange(this,' + r.months + ')" style="margin:0 3px;padding:3px 12px;border-radius:4px;border:1px solid #444;background:rgba(255,255,255,0.04);color:#ccc;font-size:12px;cursor:pointer;">' + r.label + '</button>';
  }
  backdrop.innerHTML = '<div style="background:#1a1a1a;border:1px solid #333;border-radius:8px;padding:16px;max-width:540px;width:92%;" onclick="event.stopPropagation();">'
    + '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">'
    + '<span style="color:#e0e0e0;font-size:14px;font-weight:600;">' + htmlEscape(_trendModal.name) + '</span>'
    + '<span onclick="_closeTrendModal()" style="cursor:pointer;color:#555;font-size:20px;">&times;</span></div>'
    + '<div style="text-align:center;margin-bottom:6px;" id="trendRangeBtns">' + btnHtml + '</div>'
    + '<div id="trendTooltip" style="text-align:center;font-size:13px;color:#e0e0e0;min-height:22px;margin-bottom:6px;">\u79fb\u52a8\u9f20\u6807\u67e5\u770b</div>'
    + '<svg id="trendSvg" width="' + _trendModal.w + '" height="' + _trendModal.h + '" viewBox="0 0 ' + _trendModal.w + ' ' + _trendModal.h + '" style="display:block;margin:0 auto;background:transparent;cursor:crosshair;"></svg>'
    + '<div id="trendLoadTip" style="text-align:center;font-size:11px;color:#666;min-height:14px;margin-top:6px;"></div>'
    + '</div>';
  _trendModal.svg = document.getElementById('trendSvg');
  _trendModal.tooltip = document.getElementById('trendTooltip');
  _trendModal.pts = [];
  _trendModal.mode = '';
}
function _renderTrend(dates, dayVals) {
  if (!dates || !dayVals || dayVals.length < 2) return;
  _trendModal.mode = 'trend';
  // 累计用复利（连乘）计算，与数据表"近1年收益"等净值收益一致；简单相加会高估/低估波动大的基金
  var cumVals = [], cum = 1;
  for (var vi = 0; vi < dayVals.length; vi++) { cum *= (1 + dayVals[vi] / 100); cumVals.push((cum - 1) * 100); }
  var minV = Math.min.apply(null, cumVals), maxV = Math.max.apply(null, cumVals), range = maxV - minV || 1;
  var w = _trendModal.w, h = _trendModal.h, pad = _trendModal.pad, cw = w - pad * 2, ch = h - pad * 2;
  var pts = [];
  for (var i = 0; i < cumVals.length; i++) {
    var x = pad + i / (cumVals.length - 1) * cw;
    var y = pad + ch - (cumVals[i] - minV) / range * ch;
    pts.push({x: x, y: y, idx: i, date: dates[i], val: dayVals[i], cum: cumVals[i]});
  }
  _trendModal.pts = pts;
  var lineColor = cumVals[cumVals.length-1] >= cumVals[0] ? '#ef5350' : '#4caf50';
  var polyPts = pts.map(function(p){ return p.x.toFixed(1) + ',' + p.y.toFixed(1); }).join(' ');
  var svg = _trendModal.svg;
  if (!svg) return;
  svg.innerHTML = '<polyline fill="none" stroke="' + lineColor + '" stroke-width="2" points="' + polyPts + '"/>'
    + '<polygon fill="' + lineColor + '" fill-opacity="0.08" points="' + polyPts + ' ' + (pad+cw) + ',' + (pad+ch) + ' ' + pad + ',' + (pad+ch) + '"/>'
    + '<line id="trendCrosshair" x1="0" y1="0" x2="0" y2="0" stroke="#888" stroke-width="1" stroke-dasharray="4,3" opacity="0"/>';
  _trendModal.crosshair = document.getElementById('trendCrosshair');
  var crosshair = _trendModal.crosshair;
  var tooltip = _trendModal.tooltip;
  svg.onmousemove = function(e) {
    var rect = svg.getBoundingClientRect();
    var scaleX = w / rect.width;
    var mouseX = (e.clientX - rect.left) * scaleX;
    var nearest = pts[0];
    for (var k = 1; k < pts.length; k++) {
      if (Math.abs(pts[k].x - mouseX) < Math.abs(nearest.x - mouseX)) nearest = pts[k];
    }
    var sign = nearest.val >= 0 ? '+' : '';
    var dayColor = nearest.val >= 0 ? '#ef5350' : '#66bb6a';
    tooltip.innerHTML = '<span style="color:#aaa;">' + nearest.date + '</span> <span style="color:' + dayColor + ';font-weight:600;">' + sign + nearest.val.toFixed(2) + '%</span> <span style="color:#666;font-size:11px;margin-left:8px;">\u7d2f\u8ba1' + (nearest.cum >= 0 ? '+' : '') + nearest.cum.toFixed(2) + '%</span>';
    crosshair.setAttribute('x1', nearest.x);
    crosshair.setAttribute('x2', nearest.x);
    crosshair.setAttribute('y1', pad);
    crosshair.setAttribute('y2', pad + ch);
    crosshair.setAttribute('opacity', '0.6');
  };
  svg.onmouseleave = function() {
    crosshair.setAttribute('opacity', '0');
    tooltip.innerHTML = '\u79fb\u52a8\u9f20\u6807\u67e5\u770b';
  };
}
function _trendPct(v) {
  return (v >= 0 ? '+' : '') + Number(v).toFixed(2) + '%';
}
function _setTrendRangeActive(months) {
  var btns = document.querySelectorAll('#trendRangeBtns button');
  for (var i = 0; i < btns.length; i++) {
    var m = parseInt(btns[i].getAttribute('data-months'), 10);
    if (m === months) {
      btns[i].style.borderColor = '#42a5f5';
      btns[i].style.color = '#fff';
      btns[i].style.background = 'rgba(66,165,245,0.15)';
    } else {
      btns[i].style.borderColor = '#444';
      btns[i].style.color = '#ccc';
      btns[i].style.background = 'rgba(255,255,255,0.04)';
    }
  }
}
function _stopTrendTimer() {
  if (_trendModal.timer) {
    clearInterval(_trendModal.timer);
    _trendModal.timer = null;
  }
}
function _startTrendTimer() {
  _stopTrendTimer();
  _trendModal.timer = setInterval(function(){ _loadIntraday(true); }, 60000);
}
function _closeTrendModal() {
  _stopTrendTimer();
  _trendModal.reqId = (_trendModal.reqId || 0) + 1;
  var backdrop = document.getElementById('trendBackdrop');
  if (backdrop) backdrop.style.display = 'none';
  _trendModal.loading = false;
}
function _showIntradayMessage(msg) {
  var svg = _trendModal.svg;
  if (!svg) return;
  var w = _trendModal.w, h = _trendModal.h;
  svg.innerHTML = '<text x="' + (w / 2) + '" y="' + (h / 2) + '" text-anchor="middle" fill="#777" font-size="12">' + htmlEscape(msg || '') + '</text>';
  _trendModal.pts = [];
  if (_trendModal.tooltip) _trendModal.tooltip.innerHTML = '&nbsp;';
}
function _loadIntraday(silent) {
  var tip = document.getElementById('trendLoadTip');
  if (!_trendModal.code) {
    if (tip) tip.textContent = '\u7f3a\u5c11\u57fa\u91d1\u4ee3\u7801\uff0c\u65e0\u6cd5\u52a0\u8f7d\u5206\u65f6';
    return;
  }
  if (_trendModal.loading) return;
  _trendModal.loading = true;
  var reqId = ++_trendModal.reqId;
  if (!silent) {
    if (tip) { tip.textContent = '\u52a0\u8f7d\u5206\u65f6\u4f30\u7b97\u2026'; tip.style.color = '#666'; }
    _showIntradayMessage('\u52a0\u8f7d\u4e2d\u2026');
  }
  fetch(API + '/api/fund-intraday?code=' + encodeURIComponent(_trendModal.code) + '&_t=' + Date.now())
    .then(function(r){ return r.json(); })
    .then(function(d){
      if (reqId !== _trendModal.reqId) return;  // 弹窗已关闭/已切基金/已切周期
      _trendModal.loading = false;
      if (!d || !d.ok) {
        var msg = (d && d.error) || '\u5206\u65f6\u6570\u636e\u6682\u4e0d\u53ef\u7528';
        if (silent) { if (tip) tip.textContent = '\u5237\u65b0\u5931\u8d25\uff1a' + msg; return; }
        _showIntradayMessage(msg);
        if (tip) { tip.textContent = msg; tip.style.color = '#e0a030'; }
        // 服务端无持仓/覆盖率过低时，回退到表格自带的近3月走势，避免弹窗空白
        if (_trendModal.initial && _trendModal.initial.dates && _trendModal.initial.vals) {
          _renderTrend(_trendModal.initial.dates, _trendModal.initial.vals);
          _setTrendRangeActive(3);
          if (tip) tip.textContent = msg + ' \u00b7 \u5df2\u5207\u6362\u5230\u8fd13\u6708\u8d70\u52bf';
        }
        return;
      }
      if (!d.points || d.points.length < 2) {
        if (silent) { if (tip) tip.textContent = '\u5237\u65b0\u5931\u8d25\uff1a\u6570\u636e\u4e0d\u8db3'; return; }
        _showIntradayMessage('\u5f53\u65e5\u5206\u65f6\u6570\u636e\u4e0d\u8db3');
        if (tip) tip.textContent = '\u5f53\u65e5\u5206\u65f6\u6570\u636e\u4e0d\u8db3';
        return;
      }
      _renderIntraday(d);
      if (d.is_trading) _startTrendTimer(); else _stopTrendTimer();
    })
    .catch(function(){
      if (reqId !== _trendModal.reqId) return;
      _trendModal.loading = false;
      if (silent) { if (tip) tip.textContent = '\u5237\u65b0\u5931\u8d25'; return; }
      _showIntradayMessage('\u8bf7\u6c42\u5931\u8d25');
      if (tip) { tip.textContent = '\u8bf7\u6c42\u5931\u8d25'; tip.style.color = '#e0a030'; }
    });
}
function _tableDayPct(code) {
  // 分时末点直接跟随表格当前显示的涨跌，避免两边各自估算/缓存造成 0.0x~0.2% 的差异
  try {
    var row = document.querySelector('#fundFullTable tr[data-fund-code="' + code + '"]');
    var cell = row && row.querySelector('td[data-role="day"]');
    if (!cell) return null;
    var m = (cell.textContent || '').match(/([+-]?\d+(?:\.\d+)?)%/);
    return m ? parseFloat(m[1]) : null;
  } catch (e) { return null; }
}

function _renderIntraday(d) {
  var svg = _trendModal.svg;
  if (!svg) return;
  var raw = d.points || [];
  if (raw.length < 2) { _showIntradayMessage('\u5f53\u65e5\u5206\u65f6\u6570\u636e\u4e0d\u8db3'); return; }

  var ptsData = [], vals = [];
  for (var i = 0; i < raw.length; i++) {
    var v = parseFloat(raw[i].pct);
    if (!isFinite(v)) v = 0;
    var off = parseFloat(raw[i].off);
    if (!isFinite(off)) off = 0;
    ptsData.push({ t: raw[i].t || '', off: off, pct: v, nav: raw[i].nav });
    vals.push(v);
  }
  var _tblPct = _tableDayPct(_trendModal.code);
  if (_tblPct !== null && ptsData.length) {
    ptsData[ptsData.length - 1].pct = _tblPct;
    vals[vals.length - 1] = _tblPct;
  }
  var w = _trendModal.w, h = _trendModal.h, pad = _trendModal.pad;
  var cw = w - pad * 2, ch = h - pad * 2;
  var minV = Math.min.apply(null, vals.concat([0]));
  var maxV = Math.max.apply(null, vals.concat([0]));
  if (maxV - minV < 0.2) { minV -= 0.1; maxV += 0.1; }
  var range = maxV - minV || 1;
  var y0 = pad + ch - (0 - minV) / range * ch;
  var pts = [];
  for (var j = 0; j < ptsData.length; j++) {
    var off2 = Math.max(0, Math.min(240, ptsData[j].off));
    var x = pad + off2 / 240 * cw;
    var y = pad + ch - (ptsData[j].pct - minV) / range * ch;
    pts.push({ x: x, y: y, t: ptsData[j].t, pct: ptsData[j].pct, nav: ptsData[j].nav, off: off2 });
  }
  _trendModal.pts = pts;
  _trendModal.mode = 'intraday';

  var last = pts[pts.length - 1];
  var lineColor = last.pct >= 0 ? '#ef5350' : '#66bb6a';
  var polyPts = pts.map(function(p){ return p.x.toFixed(1) + ',' + p.y.toFixed(1); }).join(' ');
  var areaPts = polyPts + ' ' + last.x.toFixed(1) + ',' + y0.toFixed(1) + ' ' + pts[0].x.toFixed(1) + ',' + y0.toFixed(1);

  var parts = [];
  parts.push('<line x1="' + pad + '" y1="' + y0.toFixed(1) + '" x2="' + (pad + cw) + '" y2="' + y0.toFixed(1) + '" stroke="#666" stroke-width="1" stroke-dasharray="4,3"/>');
  parts.push('<text x="' + (pad - 5) + '" y="' + (y0 + 3).toFixed(1) + '" text-anchor="end" font-size="9" fill="#777">0%</text>');
  parts.push('<text x="' + (pad - 5) + '" y="' + (pad + 3) + '" text-anchor="end" font-size="9" fill="#777">' + _trendPct(maxV) + '</text>');
  parts.push('<text x="' + (pad - 5) + '" y="' + (pad + ch) + '" text-anchor="end" font-size="9" fill="#777">' + _trendPct(minV) + '</text>');
  parts.push('<line x1="' + (pad + cw / 2) + '" y1="' + pad + '" x2="' + (pad + cw / 2) + '" y2="' + (pad + ch) + '" stroke="#333" stroke-width="1"/>');
  parts.push('<text x="' + pad + '" y="' + (h - 10) + '" text-anchor="start" font-size="9" fill="#777">09:30</text>');
  parts.push('<text x="' + (pad + cw / 2) + '" y="' + (h - 10) + '" text-anchor="middle" font-size="9" fill="#777">11:30/13:00</text>');
  parts.push('<text x="' + (pad + cw) + '" y="' + (h - 10) + '" text-anchor="end" font-size="9" fill="#777">15:00</text>');
  parts.push('<polygon fill="' + lineColor + '" fill-opacity="0.10" points="' + areaPts + '"/>');
  parts.push('<polyline fill="none" stroke="' + lineColor + '" stroke-width="2" points="' + polyPts + '"/>');
  parts.push('<circle cx="' + last.x.toFixed(1) + '" cy="' + last.y.toFixed(1) + '" r="3.5" fill="' + lineColor + '" stroke="#fff" stroke-width="1"/>');
  parts.push('<line id="trendCrosshair" x1="0" y1="0" x2="0" y2="0" stroke="#888" stroke-width="1" stroke-dasharray="4,3" opacity="0"/>');
  svg.innerHTML = parts.join('');

  _trendModal.crosshair = document.getElementById('trendCrosshair');
  var crosshair = _trendModal.crosshair;
  var tooltip = _trendModal.tooltip;
  svg.onmousemove = function(e) {
    var rect = svg.getBoundingClientRect();
    var scaleX = w / rect.width;
    var mouseX = (e.clientX - rect.left) * scaleX;
    var nearest = pts[0];
    for (var k = 1; k < pts.length; k++) {
      if (Math.abs(pts[k].x - mouseX) < Math.abs(nearest.x - mouseX)) nearest = pts[k];
    }
    var color = nearest.pct >= 0 ? '#ef5350' : '#66bb6a';
    var navTxt = '';
    if (nearest.nav !== undefined && nearest.nav !== null) {
      navTxt = '<span style="color:#777;font-size:11px;margin-left:8px;">\u4f30\u7b97\u51c0\u503c ' + Number(nearest.nav).toFixed(4) + '</span>';
    }
    tooltip.innerHTML = '<span style="color:#aaa;">' + htmlEscape(nearest.t) + '</span> <span style="color:' + color + ';font-weight:600;">' + _trendPct(nearest.pct) + '</span>' + navTxt;
    crosshair.setAttribute('x1', nearest.x);
    crosshair.setAttribute('x2', nearest.x);
    crosshair.setAttribute('y1', pad);
    crosshair.setAttribute('y2', pad + ch);
    crosshair.setAttribute('opacity', '0.6');
  };
  svg.onmouseleave = function() {
    crosshair.setAttribute('opacity', '0');
    tooltip.innerHTML = '\u79fb\u52a8\u9f20\u6807\u67e5\u770b';
  };

  var tip = document.getElementById('trendLoadTip');
  if (tip) {
    var cov = (typeof d.coverage === 'number') ? d.coverage.toFixed(1) : '--';
    var txt;
    if (d.source === 'exchange') {
      txt = (d.date || '') + ' \u00b7 \u6309\u4ea4\u6613\u6240\u5b9e\u65f6\u4ef7\u683c\uff08\u975e\u57fa\u91d1\u51c0\u503c\uff09';
    } else if (d.source === 'index') {
      txt = (d.date || '') + ' \u00b7 \u6309\u8ddf\u8e2a\u6307\u6570\u4f30\u7b97\uff08\u975e\u6301\u4ed3\u4f30\u7b97\uff09';
    } else {
      txt = (d.date || '') + ' \u00b7 \u524d\u5341\u5927\u6301\u4ed3\u8986\u76d6\u7387 ' + cov + '% \u00b7 \u4f30\u7b97\u4ec5\u4f9b\u53c2\u8003';
    }
    if (d.actual_pct !== undefined && d.actual_pct !== null) {
      txt += ' \u00b7 \u4eca\u65e5\u5b9e\u9645 ' + _trendPct(d.actual_pct);
    }
    if (d.warning) txt += ' \u00b7 ' + d.warning;
    tip.textContent = txt;
    tip.style.color = (d.coverage < 30 || d.stale) ? '#e0a030' : '#666';
  }
}
function switchTrendRange(btn, months) {
  _stopTrendTimer();
  _trendModal.reqId = (_trendModal.reqId || 0) + 1;  // 切周期后忽略未完成的旧请求
  _trendModal.loading = false;
  _setTrendRangeActive(months);
  var tip = document.getElementById('trendLoadTip');
  if (months === 0) {
    _loadIntraday(false);
    return;
  }
  if (tip) { tip.textContent = '\u52a0\u8f7d\u4e2d\u2026'; tip.style.color = '#666'; }
  if (!_trendModal.code) { if (tip) tip.textContent = '\u7f3a\u5c11\u57fa\u91d1\u4ee3\u7801\uff0c\u65e0\u6cd5\u5207\u6362\u5468\u671f'; return; }
  // months=自然月窗口，累计与表格"近N月/年"阶段收益同口径（服务端按官方基准日切窗）
  fetch(API + '/api/fund-trend?code=' + encodeURIComponent(_trendModal.code) + '&months=' + months + '&_t=' + Date.now())
    .then(function(r){ return r.json(); })
    .then(function(d){
      if (!d.ok) { if (tip) { tip.textContent = '\u83b7\u53d6\u5931\u8d25\uff1a' + (d.error || ''); tip.style.color = '#e0a030'; } return; }
      if (!d.d || !d.v || d.v.length < 2) { if (tip) tip.textContent = '\u6570\u636e\u4e0d\u8db3'; return; }
      if (tip) {
        tip.textContent = '\u8fd1 ' + d.period + ' \u4e2a\u4ea4\u6613\u65e5' +
          (d.partial ? ' \u00b7 \u672c\u5730\u6570\u636e\u8865\u9f50\u4e2d\uff0c\u7a0d\u540e\u91cd\u5f00\u66f4\u65b0' : '');
        tip.style.color = d.partial ? '#e0a030' : '#666';
      }
      _renderTrend(d.d, d.v);
    })
    .catch(function(){ if (tip) { tip.textContent = '\u8bf7\u6c42\u5931\u8d25'; tip.style.color = '#e0a030'; } });
}


