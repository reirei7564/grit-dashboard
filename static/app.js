'use strict';
const $ = (id) => document.getElementById(id);
let logOffset = 0;
let logBusy = false;
let csrfToken = null;
let metricsHours = 24;
const WEEKDAYS = ['월', '화', '수', '목', '금', '토', '일'];

// ------------------------------------------------------------------ API helper
async function api(url, options = {}) {
  const opts = {...options, headers: {...(options.headers || {})}, credentials: 'same-origin'};
  const method = (opts.method || 'GET').toUpperCase();
  if (method !== 'GET' && csrfToken) opts.headers['X-CSRF-Token'] = csrfToken;
  if (opts.json !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(opts.json);
    delete opts.json;
  }
  const response = await fetch(url, opts);
  if (response.status === 401) {
    window.location.href = '/login';
    throw new Error('로그인이 필요합니다.');
  }
  let data;
  try { data = await response.json(); } catch { data = {}; }
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map(d => d.msg).join(', ') : data.detail;
    throw new Error(detail || `HTTP ${response.status}`);
  }
  return data;
}
function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#039;'}[ch]));
}
function formatBytes(bytes) {
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}
function formatDuration(seconds) {
  seconds = Math.max(0, Math.round(seconds || 0));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  return `${hours}h ${minutes}m`;
}
function fmtTime(value) { return value ? new Date(value).toLocaleString() : '--'; }
function setConnection(online, label = '') {
  $('connection').textContent = online ? '● CONNECTED' : '● DISCONNECTED';
  $('connection').style.color = online ? 'var(--green)' : 'var(--red)';
  if (label) $('connection').title = label;
}

// ------------------------------------------------------------------ auth
async function initAuth() {
  const status = await (await fetch('/api/auth/status', {credentials: 'same-origin'})).json();
  if (!status.authenticated) { window.location.href = '/login'; return false; }
  csrfToken = status.csrf_token;
  $('user-chip').textContent = status.username;
  return true;
}
$('logout-btn').addEventListener('click', async () => {
  try { await api('/api/auth/logout', {method: 'POST'}); } catch {}
  window.location.href = '/login';
});

// ------------------------------------------------------------------ overview / players
async function updateDashboard() {
  try {
    const data = await api('/api/health');
    const p = data.players || {online:0,max:0,names:[]};
    const online = data.minecraft_status === 'online';
    $('headline').textContent = online ? `${p.online} PLAYER(S) ONLINE` : 'SERVER OFFLINE';
    $('server-info').textContent = `Paper Server · ${p.online}/${p.max || 0} online`;
    $('status').textContent = online ? 'ONLINE' : 'OFFLINE';
    $('status').style.color = online ? 'var(--green)' : 'var(--red)';
    $('players').textContent = p.online ?? 0;
    $('maximum').textContent = p.max || '--';
    $('api-status').textContent = String(data.rcon_status || 'UNKNOWN').toUpperCase().startsWith('CONNECTED') ? 'OK' : (online ? 'WARN' : 'OFF');
    $('player-count').textContent = `${p.online || 0} ONLINE`;
    setConnection(true, data.rcon_status);
    renderPlayers(p.names || []);
  } catch (error) {
    $('headline').textContent = 'Dashboard API unavailable';
    $('status').textContent = 'ERROR';
    $('status').style.color = 'var(--red)';
    $('api-status').textContent = 'ERROR';
    setConnection(false, error.message);
  }
}
function renderPlayers(names) {
  const list = $('player-list');
  if (!names.length) { list.innerHTML = '<div class="empty">Nobody is currently online.</div>'; return; }
  list.innerHTML = names.map(name => `<div class="player-entry"><div class="player"><span>▣ ${escapeHtml(name)}</span><span class="online-dot">● ONLINE</span></div><div class="player-actions"><button class="action-btn danger" data-player-action="kick" data-player="${escapeHtml(name)}">KICK</button><button class="action-btn" data-player-action="whitelist" data-player="${escapeHtml(name)}">WHITELIST +</button><button class="action-btn" data-player-action="unwhitelist" data-player="${escapeHtml(name)}">WHITELIST -</button><button class="action-btn admin" data-player-action="op" data-player="${escapeHtml(name)}">GIVE OP</button><button class="action-btn" data-player-action="deop" data-player="${escapeHtml(name)}">REMOVE OP</button></div></div>`).join('');
}
$('player-list').addEventListener('click', async event => {
  const button = event.target.closest('button[data-player-action]');
  if (!button) return;
  const name = button.dataset.player;
  const action = button.dataset.playerAction;
  const labels = {kick:'접속 종료', whitelist:'화이트리스트 추가', unwhitelist:'화이트리스트 제거', op:'관리자 권한 부여', deop:'관리자 권한 제거'};
  if (!confirm(`${name} 플레이어에게 ${labels[action]} 작업을 실행할까요?`)) return;
  button.disabled = true;
  try {
    const method = (action === 'unwhitelist' || action === 'deop') ? 'DELETE' : 'POST';
    const endpointAction = action === 'unwhitelist' ? 'whitelist' : action === 'deop' ? 'op' : action;
    const result = await api(`/api/players/${encodeURIComponent(name)}/${endpointAction}`, {method});
    alert(`${labels[action]} 완료\n${result.result || ''}`);
    await updateDashboard();
  } catch (error) { alert(`작업 실패: ${error.message}`); }
  finally { button.disabled = false; }
});

// ------------------------------------------------------------------ console / logs
$('console-form').addEventListener('submit', async event => {
  event.preventDefault();
  const input = $('console-input');
  const output = $('console-output');
  const command = input.value.trim();
  if (!command) return;
  output.textContent += `\n\n> ${command}\nExecuting...`;
  input.value = '';
  output.scrollTop = output.scrollHeight;
  try {
    const result = await api('/api/console', {method:'POST', json:{command}});
    output.textContent += `\n${result.result || '(No response)'}`;
  } catch (error) { output.textContent += `\n[ERROR] ${error.message}`; }
  output.scrollTop = output.scrollHeight;
});
async function loadAllowedCommands() {
  try { const data = await api('/api/console/allowed'); $('allowed-commands').textContent = `허용 명령: ${data.commands.join(', ')}`; } catch {}
}

async function updateServerLogs() {
  if (logBusy) return;
  logBusy = true;
  try {
    const data = await api(`/api/logs?offset=${logOffset}`);
    logOffset = data.offset;
    if (data.logs?.length) {
      const output = $('server-log-output');
      if (output.textContent === 'Connecting to server logs...' || output.textContent.startsWith('[LOG ERROR]')) output.textContent = data.logs.join('\n');
      else output.textContent += '\n' + data.logs.join('\n');
      const lines = output.textContent.split('\n');
      if (lines.length > 300) output.textContent = lines.slice(-300).join('\n');
      output.scrollTop = output.scrollHeight;
    }
  } catch (error) {
    if ($('server-log-output').textContent === 'Connecting to server logs...') $('server-log-output').textContent = `[LOG ERROR] ${error.message}`;
  } finally { logBusy = false; }
}

// ------------------------------------------------------------------ stats
async function updateStats() {
  try {
    const data = await api('/api/stats');
    $('stat-cpu').textContent = `${data.cpu_percent.toFixed(1)}%`;
    $('cpu-bar').style.width = `${Math.min(100, data.cpu_percent)}%`;
    $('stat-memory').textContent = `${data.memory_percent.toFixed(1)}%`;
    $('memory-bar').style.width = `${Math.min(100, data.memory_percent)}%`;
    $('memory-detail').textContent = `${data.memory_used_gb} GB / ${data.memory_total_gb} GB`;
    $('server-cpu-detail').textContent = `Paper process CPU: ${data.server_cpu_percent}%` + (data.server_uptime_seconds != null ? ` · uptime ${formatDuration(data.server_uptime_seconds)}` : '');
    $('server-memory-detail').textContent = `Paper process RAM: ${data.server_memory_mb} MB`;
    $('stat-tps').textContent = data.tps == null ? '--' : `${data.tps} TPS`;
    $('tps-detail').textContent = data.tps_raw || 'Unavailable';
    $('stat-mspt').textContent = data.mspt == null ? '--' : `${data.mspt} MSPT`;
    $('mspt-detail').textContent = data.mspt_raw || 'Unavailable';
    $('stats-updated').textContent = `Last update: ${new Date().toLocaleTimeString()} · 성능 기록은 1분마다 저장됩니다.`;
  } catch (error) {
    $('tps-detail').textContent = error.message;
    $('mspt-detail').textContent = error.message;
  }
}

function drawChart(canvasId, points, series, emptyText = 'Collecting samples...') {
  const canvas = $(canvasId);
  const ctx = canvas.getContext('2d');
  const width = canvas.width, height = canvas.height;
  ctx.clearRect(0, 0, width, height);
  ctx.strokeStyle = '#594348'; ctx.lineWidth = 1;
  for (let i = 0; i < 5; i++) { const y = 12 + i * (height - 28) / 4; ctx.beginPath(); ctx.moveTo(35, y); ctx.lineTo(width - 8, y); ctx.stroke(); }
  if (!points.length) { ctx.fillStyle = '#ad9b91'; ctx.font = '14px IBM Plex Mono, monospace'; ctx.fillText(emptyText, 40, height / 2); return; }
  series.forEach(s => {
    const max = s.max || 100;
    ctx.strokeStyle = s.color; ctx.lineWidth = 2; ctx.beginPath();
    let started = false;
    points.forEach((point, index) => {
      const value = point[s.key];
      if (value == null) { started = false; return; }
      const x = 35 + (points.length === 1 ? 0 : index * (width - 50) / (points.length - 1));
      const y = height - 16 - Math.max(0, Math.min(max, Number(value))) * (height - 35) / max;
      if (!started) { ctx.moveTo(x, y); started = true; } else ctx.lineTo(x, y);
    });
    ctx.stroke();
  });
  // y축 라벨 (첫 번째 시리즈 기준)
  ctx.fillStyle = '#ad9b91'; ctx.font = '10px IBM Plex Mono, monospace';
  const first = series[0];
  ctx.fillText(String(first.max || 100), 2, 16); ctx.fillText('0', 2, height - 14);
}
// 예전 함수 이름 유지 (CPU/MEMORY 그래프)
function drawMetrics(points) {
  drawChart('metrics-chart', points, [{key:'cpu_percent', color:'#d88ba7'}, {key:'memory_percent', color:'#a3c58c'}]);
}
async function updateMetricsHistory() {
  try {
    const [history, summary] = await Promise.all([
      api(`/api/stats/history?hours=${metricsHours}`), api(`/api/stats/summary?hours=${metricsHours}`)]);
    const points = history.points || [];
    drawMetrics(points);
    const maxPlayers = Math.max(5, ...points.map(p => p.players_online || 0));
    drawChart('tps-chart', points, [{key:'tps', color:'#d7b578', max:20}, {key:'players_online', color:'#8fb7d8', max:maxPlayers}]);
    const fmt = (v, suffix = '') => v == null ? '--' : `${v}${suffix}`;
    const items = [
      ['AVG CPU', fmt(summary.avg_cpu, '%')], ['PEAK CPU', fmt(summary.max_cpu, '%')],
      ['AVG TPS', fmt(summary.avg_tps)], ['MIN TPS', fmt(summary.min_tps)],
      ['PEAK PLAYERS', fmt(summary.peak_players)], ['UPTIME', fmt(summary.uptime_percent, '%')],
    ];
    $('metrics-summary').innerHTML = items.map(([k, v]) => `<div class="summary-item"><div class="eyebrow">${k}</div><div class="v">${escapeHtml(v)}</div></div>`).join('');
  } catch { drawMetrics([]); drawChart('tps-chart', [], []); }
}
$('range-select').addEventListener('click', event => {
  const button = event.target.closest('button[data-hours]'); if (!button) return;
  metricsHours = Number(button.dataset.hours);
  document.querySelectorAll('#range-select button').forEach(b => b.classList.toggle('active', b === button));
  $('range-label').textContent = `LAST ${button.textContent}`;
  updateMetricsHistory();
});

// ------------------------------------------------------------------ world
async function updateWorld() {
  try {
    const data = await api('/api/world');
    const props = data.properties || {};
    const rows = [
      ['WORLD NAME', data.world_name], ['WORLD SIZE', `${data.world_size_mb} MB`],
      ['WORLD DIRECTORY', data.world_exists ? 'AVAILABLE' : 'NOT FOUND'], ['SERVER VERSION', data.server_version],
      ['GAMEMODE', props.gamemode || '--'], ['DIFFICULTY', props.difficulty || '--'],
      ['MAX PLAYERS', props['max-players'] || '--'], ['VIEW DISTANCE', props['view-distance'] || '--']
    ];
    $('world-info').innerHTML = rows.map(([k,v]) => `<div class="player"><span class="eyebrow">${escapeHtml(k)}</span><span class="small">${escapeHtml(v)}</span></div>`).join('');
  } catch (error) { $('world-info').innerHTML = `<div class="empty">${escapeHtml(error.message)}</div>`; }
}

// ------------------------------------------------------------------ backups
async function updateBackups() {
  try {
    const data = await api('/api/backups');
    const hours = data.automatic_interval_hours;
    $('backup-schedule').textContent = hours ? `AUTO EVERY ${hours}H` : 'AUTO OFF';
    const select = $('backup-interval');
    if (![...select.options].some(o => Number(o.value) === hours)) select.add(new Option(`${hours}h`, hours));
    if (document.activeElement !== select) select.value = String(hours);
    const status = [];
    if (data.status?.running) status.push(`진행 중: ${data.status.operation}`);
    else if (data.status?.last_error) status.push(`마지막 오류: ${data.status.last_error}`);
    if (data.next_automatic_backup) status.push(`다음 자동 백업: ${fmtTime(data.next_automatic_backup)}`);
    $('backup-status').textContent = status.join(' · ');
    $('retention-info').textContent = `auto/scheduled ${data.keep_count} · safety ${data.safety_keep_count} · manual kept`;
    $('backup-dir-info').textContent = data.backup_dir;
    const list = $('backup-list');
    if (!data.backups.length) { list.innerHTML = '<tr><td colspan="5" class="muted">No backups created yet.</td></tr>'; return; }
    list.innerHTML = data.backups.map(item => `<tr><td>${escapeHtml(item.filename)}</td><td><span class="badge ${item.kind === 'safety' ? 'warn' : item.kind === 'manual' ? 'good' : ''}">${escapeHtml(item.kind)}</span></td><td>${fmtTime(item.created_at)}</td><td>${formatBytes(item.size_bytes)}</td><td><div class="toolbar"><a class="action-btn" href="/api/backups/${encodeURIComponent(item.filename)}/download">DOWNLOAD</a><button class="action-btn admin" data-backup-action="restore" data-filename="${escapeHtml(item.filename)}" ${data.server_running ? 'disabled title="서버를 먼저 종료하세요"' : ''}>RESTORE</button><button class="action-btn danger" data-backup-action="delete" data-filename="${escapeHtml(item.filename)}">DELETE</button></div></td></tr>`).join('');
  } catch (error) { $('backup-list').innerHTML = `<tr><td colspan="5" class="muted">${escapeHtml(error.message)}</td></tr>`; }
}
$('create-backup').addEventListener('click', async () => {
  const button = $('create-backup'); button.disabled = true; button.textContent = 'CREATING...';
  try {
    const result = await api('/api/backups', {method:'POST'});
    let message = `백업 완료: ${result.filename}\n크기: ${formatBytes(result.size_bytes)}`;
    if (result.skipped_files?.length) message += `\n건너뛴 파일: ${result.skipped_files.length}개 (사용 중)`;
    alert(message); await updateBackups();
  }
  catch (error) { alert(`백업 실패: ${error.message}`); }
  finally { button.disabled = false; button.textContent = 'CREATE BACKUP'; }
});
$('refresh-backups').addEventListener('click', updateBackups);
$('backup-interval').addEventListener('change', async event => {
  try {
    const data = await api('/api/backups/settings', {method:'PUT', json:{interval_hours:Number(event.target.value)}});
    alert(data.automatic_interval_hours ? `자동 백업: ${data.automatic_interval_hours}시간마다\n다음: ${fmtTime(data.next_automatic_backup)}` : '자동 백업을 껐습니다.');
  } catch (error) { alert(`설정 변경 실패: ${error.message}`); }
  updateBackups();
});
$('backup-list').addEventListener('click', async event => {
  const button = event.target.closest('button[data-backup-action]'); if (!button) return;
  const filename = button.dataset.filename, action = button.dataset.backupAction;
  if (action === 'restore') {
    if (!confirm(`${filename} 백업으로 월드를 복원할까요?\n서버가 종료되어 있어야 하고, 현재 월드는 별도 안전 백업됩니다.`)) return;
  } else if (!confirm(`${filename} 백업 파일을 영구 삭제할까요?`)) return;
  button.disabled = true;
  try {
    if (action === 'restore') {
      const result = await api(`/api/backups/${encodeURIComponent(filename)}/restore`, {method:'POST'});
      alert(`월드 복원 완료\n복원된 월드: ${result.restored_worlds.join(', ')}\n안전 백업: ${result.safety_backup?.filename || '없음'}\n`);
    } else { await api(`/api/backups/${encodeURIComponent(filename)}`, {method:'DELETE'}); alert('백업을 삭제했습니다.'); }
    await updateBackups();
  } catch (error) { alert(`작업 실패: ${error.message}`); }
  finally { button.disabled = false; }
});

// ------------------------------------------------------------------ analytics
async function updateAnalytics() {
  try {
    const tz = -new Date().getTimezoneOffset();
    const [data, daily] = await Promise.all([api('/api/players/analytics/history'), api(`/api/players/analytics/daily?days=14&tz_offset_minutes=${tz}`)]);
    const t = data.totals || {};
    $('player-totals').innerHTML = [
      ['UNIQUE PLAYERS', t.unique_players ?? 0], ['SESSIONS', t.sessions ?? 0], ['TOTAL PLAYTIME', formatDuration(t.playtime_seconds)],
      ['ONLINE NOW', t.online_now ?? 0],
    ].map(([k, v]) => `<div class="summary-item"><div class="eyebrow">${k}</div><div class="v">${escapeHtml(v)}</div></div>`).join('');
    const days = (daily.days || []).map(d => ({...d, hours: d.playtime_seconds / 3600}));
    const maxH = Math.max(1, ...days.map(d => d.hours)), maxU = Math.max(3, ...days.map(d => d.unique_players));
    drawChart('daily-chart', days.some(d => d.sessions) ? days : [], [{key:'hours', color:'#d88ba7', max:Math.ceil(maxH)}, {key:'unique_players', color:'#a3c58c', max:maxU}], 'No sessions recorded in the last 14 days.');
    const list = $('analytics-list');
    if (!data.players.length) { list.innerHTML = '<tr><td colspan="7" class="muted">No player sessions recorded yet. GRIT must be running while players join.</td></tr>'; return; }
    list.innerHTML = data.players.map(p => `<tr><td><span class="clickable" data-player-sessions="${escapeHtml(p.player_name)}">${escapeHtml(p.player_name)}</span></td><td>${p.sessions}</td><td>${formatDuration(p.playtime_seconds)}</td><td>${formatDuration(p.average_session_seconds)}</td><td>${formatDuration(p.longest_session_seconds)}</td><td>${fmtTime(p.last_seen)}</td><td><span class="badge ${p.online?'good':''}">${p.online?'ONLINE':'OFFLINE'}</span></td></tr>`).join('');
  } catch (error) { $('analytics-list').innerHTML = `<tr><td colspan="7" class="muted">${escapeHtml(error.message)}</td></tr>`; }
}
$('analytics-list').addEventListener('click', async event => {
  const el = event.target.closest('[data-player-sessions]'); if (!el) return;
  const name = el.dataset.playerSessions;
  const box = $('player-sessions');
  try {
    const data = await api(`/api/players/${encodeURIComponent(name)}/sessions?limit=20`);
    box.innerHTML = `<div class="eyebrow" style="margin-bottom:8px">RECENT SESSIONS · ${escapeHtml(name)} <button class="quiet-btn" id="close-sessions">CLOSE</button></div><table><thead><tr><th>JOINED</th><th>LEFT</th><th>DURATION</th></tr></thead><tbody>${data.sessions.map(s => `<tr><td>${fmtTime(s.joined_at)}</td><td>${s.left_at ? fmtTime(s.left_at) : '<span class="badge good">ONLINE</span>'}</td><td>${formatDuration(s.duration_seconds)}</td></tr>`).join('')}</tbody></table>`;
    box.classList.remove('hidden');
    $('close-sessions').addEventListener('click', () => box.classList.add('hidden'));
  } catch (error) { alert(error.message); }
});

// ------------------------------------------------------------------ control
async function updateControl() {
  try {
    const data = await api('/api/control');
    const server = data.server || {};
    $('control-status').textContent = data.operation ? data.operation.toUpperCase() : (server.running ? 'RUNNING' : 'STOPPED');
    $('control-status').className = `badge ${data.operation ? 'warn' : server.running ? 'good' : 'bad'}`;
    const uptime = server.uptime_seconds != null ? ` · Uptime: ${formatDuration(server.uptime_seconds)}` : '';
    $('control-detail').textContent = `PID: ${server.pid ?? '--'} · Java RAM: ${server.memory_mb ?? 0} MB · Java CPU: ${server.cpu_percent ?? 0}%${uptime} · Last action: ${data.last_action || 'none'}${data.last_error ? ' · Error: ' + data.last_error : ''}`;
    $('control-operation').textContent = data.recent_crash_restarts ? `최근 ${data.crash_restart_window_minutes}분 자동 재시작: ${data.recent_crash_restarts}/${data.crash_restart_limit}` : '';
    if (document.activeElement !== $('auto-restart')) $('auto-restart').checked = !!data.auto_restart_enabled;
    if (document.activeElement !== $('auto-start')) $('auto-start').checked = !!data.auto_start_on_launch;
    const busy = !!data.operation;
    $('server-start').disabled = busy || !!server.running;
    $('server-stop').disabled = busy || !server.running;
    $('server-restart').disabled = busy;
  } catch (error) { $('control-detail').textContent = error.message; }
}
function warnSeconds() { return Number($('warn-seconds').value || 0); }
$('server-start').addEventListener('click', async () => {
  try { const data = await api('/api/control/start', {method:'POST'}); alert(data.message); }
  catch (error) { alert(`시작 요청 실패: ${error.message}`); }
  setTimeout(updateControl, 1500);
});
$('server-stop').addEventListener('click', async () => {
  const warn = warnSeconds();
  if (!confirm(warn ? `${warn}초 동안 게임 안에 경고한 뒤 서버를 종료할까요?` : '서버를 종료할까요?')) return;
  try { const data = await api('/api/control/stop', {method:'POST', json:{warn_seconds:warn}}); alert(data.message); }
  catch (error) { alert(`종료 요청 실패: ${error.message}`); }
  setTimeout(updateControl, 1500);
});
$('server-restart').addEventListener('click', async () => {
  const warn = warnSeconds();
  if (!confirm(warn ? `${warn}초 경고 후 서버를 정상 종료하고 다시 시작할까요?` : '서버를 정상 종료한 뒤 다시 시작할까요?')) return;
  try { const data = await api('/api/control/restart', {method:'POST', json:{warn_seconds:warn}}); alert(data.message); }
  catch (error) { alert(`재시작 요청 실패: ${error.message}`); }
  setTimeout(updateControl, 2000);
});
$('refresh-control').addEventListener('click', updateControl);
$('auto-restart').addEventListener('change', async event => {
  try { const data = await api('/api/control/auto-restart', {method:'POST', json:{enabled:event.target.checked}}); alert(`자동 재시작 ${data.auto_restart_enabled?'활성화':'비활성화'}`); }
  catch (error) { alert(`설정 변경 실패: ${error.message}`); event.target.checked = !event.target.checked; }
});
$('auto-start').addEventListener('change', async event => {
  try { const data = await api('/api/control/auto-start', {method:'POST', json:{enabled:event.target.checked}}); alert(`GRIT 실행 시 서버 자동 시작 ${data.auto_start_on_launch?'활성화':'비활성화'}`); }
  catch (error) { alert(`설정 변경 실패: ${error.message}`); event.target.checked = !event.target.checked; }
});

// ------------------------------------------------------------------ schedules
$('sch-days').innerHTML = WEEKDAYS.map((d, i) => `<label><input type="checkbox" value="${i}" checked>${d}</label>`).join('');
function syncScheduleForm() {
  const kind = $('sch-kind').value, action = $('sch-action').value;
  $('sch-time-wrap').classList.toggle('hidden', kind !== 'daily');
  $('sch-days-wrap').classList.toggle('hidden', kind !== 'daily');
  $('sch-interval-wrap').classList.toggle('hidden', kind !== 'interval');
  $('sch-warn-wrap').classList.toggle('hidden', !['restart', 'stop'].includes(action));
  $('sch-command-wrap').classList.toggle('hidden', !['command', 'broadcast'].includes(action));
  $('sch-command').placeholder = action === 'broadcast' ? 'Server restarts at 4AM!' : 'save-all';
}
$('sch-kind').addEventListener('change', syncScheduleForm);
$('sch-action').addEventListener('change', syncScheduleForm);
syncScheduleForm();
function describeSchedule(s) {
  if (s.kind === 'interval') return `every ${s.interval_minutes} min`;
  const days = (s.weekdays || '').length === 7 ? 'daily' : [...(s.weekdays || '')].map(i => WEEKDAYS[Number(i)]).join(',');
  return `${days} ${s.time_of_day}`;
}
async function updateSchedules() {
  try {
    const data = await api('/api/schedules');
    const list = $('schedule-list');
    if (!data.schedules.length) { list.innerHTML = '<tr><td colspan="7" class="muted">No scheduled tasks. 예: 매일 04:00 재시작, 6시간마다 백업.</td></tr>'; return; }
    list.innerHTML = data.schedules.map(s => {
      const detail = s.command ? ` <span class="muted">(${escapeHtml(s.command)})</span>` : (s.warn_seconds ? ` <span class="muted">(warn ${s.warn_seconds}s)</span>` : '');
      const result = s.last_result ? `<span class="badge ${s.last_result.startsWith('ok') ? 'good' : 'bad'}" title="${escapeHtml(s.last_result)}">${escapeHtml(s.last_result.slice(0, 40))}</span><br><span class="muted small">${fmtTime(s.last_run_at)}</span>` : '<span class="muted">never</span>';
      return `<tr><td>${escapeHtml(s.name)}</td><td>${escapeHtml(s.action)}${detail}</td><td>${escapeHtml(describeSchedule(s))}</td><td>${s.running ? '<span class="badge warn">RUNNING</span>' : fmtTime(s.next_run_at)}</td><td>${result}</td><td><input type="checkbox" data-schedule-toggle="${s.id}" ${s.enabled ? 'checked' : ''}></td><td><div class="toolbar"><button class="action-btn" data-schedule-run="${s.id}">RUN NOW</button><button class="action-btn danger" data-schedule-delete="${s.id}">DELETE</button></div></td></tr>`;
    }).join('');
  } catch (error) { $('schedule-list').innerHTML = `<tr><td colspan="7" class="muted">${escapeHtml(error.message)}</td></tr>`; }
}
$('schedule-form').addEventListener('submit', async event => {
  event.preventDefault();
  const kind = $('sch-kind').value, action = $('sch-action').value;
  const payload = {name: $('sch-name').value.trim(), action, kind, enabled: true};
  if (kind === 'daily') {
    payload.time_of_day = $('sch-time').value;
    payload.weekdays = [...document.querySelectorAll('#sch-days input:checked')].map(i => i.value).join('');
  } else payload.interval_minutes = Number($('sch-interval').value);
  if (['restart', 'stop'].includes(action)) payload.warn_seconds = Number($('sch-warn').value || 0);
  if (['command', 'broadcast'].includes(action)) payload.command = $('sch-command').value;
  try { await api('/api/schedules', {method:'POST', json:payload}); $('sch-name').value = ''; await updateSchedules(); }
  catch (error) { alert(`예약 작업 추가 실패: ${error.message}`); }
});
$('schedule-list').addEventListener('click', async event => {
  const run = event.target.closest('[data-schedule-run]');
  const del = event.target.closest('[data-schedule-delete]');
  try {
    if (run) {
      if (!confirm('이 예약 작업을 지금 실행할까요?')) return;
      const data = await api(`/api/schedules/${run.dataset.scheduleRun}/run`, {method:'POST'}); alert(data.message);
    } else if (del) {
      if (!confirm('이 예약 작업을 삭제할까요?')) return;
      await api(`/api/schedules/${del.dataset.scheduleDelete}`, {method:'DELETE'});
    } else return;
  } catch (error) { alert(`작업 실패: ${error.message}`); }
  setTimeout(updateSchedules, 800);
});
$('schedule-list').addEventListener('change', async event => {
  const toggle = event.target.closest('[data-schedule-toggle]'); if (!toggle) return;
  try { await api(`/api/schedules/${toggle.dataset.scheduleToggle}`, {method:'PUT', json:{enabled:toggle.checked}}); }
  catch (error) { alert(`변경 실패: ${error.message}`); toggle.checked = !toggle.checked; }
  updateSchedules();
});

// ------------------------------------------------------------------ crash analyzer
let crashKey = null;
let crashAi = {enabled: false, reason: ''};

function renderCrash(report) {
  crashKey = report.fingerprint;
  const fixes = report.fixes.length
    ? `<div class="eyebrow">전에 통했던 방법</div>${report.fixes.map(f => `<div class="player"><span class="small">${escapeHtml(f.note)}</span><span class="muted small">${fmtTime(f.created_at)}</span></div>`).join('')}`
    : '';
  const suspects = report.suspects.length
    ? report.suspects.map(s => `<div class="player"><span>${escapeHtml(s.name)} ${escapeHtml(s.version || '')}</span><span class="small muted">${escapeHtml(s.reasons.join(', '))}</span></div>`).join('')
    : '<div class="muted small">설치된 플러그인과 일치하는 흔적이 없습니다.</div>';
  $('crash-result').innerHTML = `
    <div class="eyebrow">${escapeHtml(report.title)} · ${report.seen_count}회</div>
    ${fixes}
    ${report.advice ? `<p class="panel-note">${escapeHtml(report.advice)}</p>` : ''}
    <div class="eyebrow">원인 후보 플러그인</div>${suspects}
    <div class="eyebrow">핵심 로그 (가림 처리됨)</div><pre class="crash-excerpt">${escapeHtml(report.excerpt)}</pre>
    ${report.ai_summary ? `<div class="eyebrow">AI 설명</div><pre class="crash-excerpt">${escapeHtml(report.ai_summary)}</pre>` : ''}
    <div class="toolbar">
      <input id="crash-fix-note" type="text" maxlength="2000" placeholder="이 오류를 해결한 방법 기록">
      <button class="action-btn" data-crash-action="fix">SAVE FIX</button>
      <button class="action-btn" data-crash-action="ai" ${crashAi.enabled ? '' : `disabled title="${escapeHtml(crashAi.reason)}"`}>ASK AI</button>
    </div>`;
}

async function updateCrashes() {
  try {
    const data = await api('/api/crashes');
    crashAi = data.ai;
    $('discord-test').disabled = !data.discord_configured;
    $('crash-status').textContent = `AI ${data.ai.enabled ? 'ON' : 'OFF'} · DISCORD ${data.discord_configured ? 'ON' : 'OFF'}`;
    const selected = $('crash-source').value;
    $('crash-source').innerHTML = ['latest', ...data.files].map(f => `<option value="${escapeHtml(f)}">${f === 'latest' ? 'logs/latest.log' : escapeHtml(f)}</option>`).join('');
    if (['latest', ...data.files].includes(selected)) $('crash-source').value = selected;
    $('crash-list').innerHTML = data.reports.length
      ? data.reports.map(r => `<tr><td><span class="clickable" data-crash-open="${escapeHtml(r.fingerprint)}">${escapeHtml(r.title)}</span></td><td>${fmtTime(r.last_seen_at)}</td><td>${r.seen_count}</td><td>${r.fix_count}</td><td><button class="action-btn danger" data-crash-delete="${escapeHtml(r.fingerprint)}">DELETE</button></td></tr>`).join('')
      : '<tr><td colspan="5" class="muted">No errors recorded yet.</td></tr>';
  } catch (error) { $('crash-list').innerHTML = `<tr><td colspan="5" class="muted">${escapeHtml(error.message)}</td></tr>`; }
}

$('crash-analyze').addEventListener('click', async () => {
  try {
    const text = $('crash-text').value;
    renderCrash(await api('/api/crashes/analyze', {method:'POST', json:{source:$('crash-source').value, text: text.trim() ? text : null}}));
    updateCrashes();
  } catch (error) { $('crash-result').innerHTML = `<div class="empty">${escapeHtml(error.message)}</div>`; }
});
$('discord-test').addEventListener('click', async () => {
  try { await api('/api/crashes/discord-test', {method:'POST'}); alert('디스코드로 테스트 알림을 보냈습니다.'); }
  catch (error) { alert(error.message); }
});
$('crash-result').addEventListener('click', async event => {
  const button = event.target.closest('[data-crash-action]'); if (!button || !crashKey) return;
  const base = `/api/crashes/${encodeURIComponent(crashKey)}`;
  try {
    if (button.dataset.crashAction === 'fix') {
      renderCrash(await api(`${base}/fixes`, {method:'POST', json:{note:$('crash-fix-note').value}}));
    } else {
      const preview = await api(`${base}/ai-preview`);
      if (!confirm(`아래 내용을 Anthropic API로 보냅니다 (요금 발생). 계속할까요?\n\n${preview.prompt.slice(0, 1500)}`)) return;
      button.disabled = true; button.textContent = 'ASKING...';
      renderCrash(await api(`${base}/ai`, {method:'POST'}));
    }
    updateCrashes();
  } catch (error) { alert(error.message); button.disabled = false; button.textContent = button.dataset.crashAction === 'fix' ? 'SAVE FIX' : 'ASK AI'; }
});
$('crash-list').addEventListener('click', async event => {
  const open = event.target.closest('[data-crash-open]');
  const remove = event.target.closest('[data-crash-delete]');
  try {
    if (open) renderCrash(await api(`/api/crashes/${encodeURIComponent(open.dataset.crashOpen)}`));
    if (remove && confirm('이 오류 기록과 해결 방법을 삭제할까요?')) {
      await api(`/api/crashes/${encodeURIComponent(remove.dataset.crashDelete)}`, {method:'DELETE'});
      $('crash-result').innerHTML = '';
      updateCrashes();
    }
  } catch (error) { alert(error.message); }
});

// ------------------------------------------------------------------ events
async function updateEvents() {
  try {
    const category = $('event-filter').value;
    const data = await api(`/api/events?limit=100${category ? `&category=${encodeURIComponent(category)}` : ''}`);
    const list = $('event-list');
    if (!data.events.length) { list.innerHTML = '<tr><td colspan="5" class="muted">No events yet.</td></tr>'; return; }
    const cls = {server:'warn', backup:'good', auth:'', schedule:'good', console:'', audit:''};
    list.innerHTML = data.events.map(e => `<tr class="event-row"><td>${fmtTime(e.created_at)}</td><td><span class="badge event-cat ${cls[e.category] ?? ''} ${/fail|crash/.test(e.action) ? 'bad' : ''}">${escapeHtml(e.category)}</span></td><td>${escapeHtml(e.action)}</td><td>${escapeHtml(e.actor)}</td><td class="small">${escapeHtml(e.detail || '')}${e.ip ? ` <span class="muted">· ${escapeHtml(e.ip)}</span>` : ''}</td></tr>`).join('');
  } catch (error) { $('event-list').innerHTML = `<tr><td colspan="5" class="muted">${escapeHtml(error.message)}</td></tr>`; }
}
$('event-filter').addEventListener('change', updateEvents);

// ------------------------------------------------------------------ security
async function updateSessions() {
  try {
    const data = await api('/api/auth/sessions');
    $('session-list').innerHTML = data.sessions.map(s => `<tr><td>${fmtTime(s.created_at)}</td><td>${fmtTime(s.last_seen_at)}</td><td>${fmtTime(s.expires_at)}</td><td>${escapeHtml(s.ip || '')}</td><td class="small">${escapeHtml((s.user_agent || '').slice(0, 60))}</td></tr>`).join('');
  } catch {}
}
$('password-form').addEventListener('submit', async event => {
  event.preventDefault();
  if ($('pw-new').value !== $('pw-confirm').value) { alert('새 비밀번호가 서로 다릅니다.'); return; }
  try {
    const data = await api('/api/auth/password', {method:'POST', json:{current_password:$('pw-current').value, new_password:$('pw-new').value}});
    csrfToken = data.csrf_token;
    event.target.reset();
    alert('비밀번호를 변경했습니다. 다른 기기의 로그인은 모두 종료되었습니다.');
    updateSessions();
  } catch (error) { alert(`변경 실패: ${error.message}`); }
});
$('logout-all').addEventListener('click', async () => {
  if (!confirm('이 브라우저를 포함한 모든 로그인 세션을 종료할까요?')) return;
  try { await api('/api/auth/logout-all', {method:'POST'}); } catch {}
  window.location.href = '/login';
});

// ------------------------------------------------------------------ navigation / boot
$('main-nav').addEventListener('click', event => {
  const button = event.target.closest('button[data-target]'); if (!button) return;
  document.querySelectorAll('#main-nav button').forEach(item => item.classList.toggle('active', item === button));
  $(button.dataset.target).scrollIntoView({behavior:'smooth',block:'start'});
});
$('refresh-world').addEventListener('click', updateWorld);

(async () => {
  try { if (!(await initAuth())) return; } catch { setConnection(false, 'auth check failed'); return; }
  updateDashboard(); updateServerLogs(); updateStats(); updateWorld(); updateBackups(); updateAnalytics(); updateControl();
  updateMetricsHistory(); updateSchedules(); updateEvents(); updateSessions(); loadAllowedCommands(); updateCrashes();
  setInterval(updateDashboard, 5000);
  setInterval(updateServerLogs, 2000);
  setInterval(updateStats, 3000);
  setInterval(updateControl, 4000);
  setInterval(updateAnalytics, 30000);
  setInterval(updateMetricsHistory, 60000);
  setInterval(updateBackups, 30000);
  setInterval(updateSchedules, 15000);
  setInterval(updateEvents, 15000);
  setInterval(updateCrashes, 30000);
})();
