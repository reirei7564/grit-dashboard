'use strict';
const $ = (id) => document.getElementById(id);

async function post(url, body) {
  const response = await fetch(url, {
    method: 'POST', credentials: 'same-origin',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
  });
  let data = {};
  try { data = await response.json(); } catch {}
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map(d => d.msg).join(', ') : data.detail;
    throw new Error(detail || `HTTP ${response.status}`);
  }
  return data;
}

async function init() {
  const status = await (await fetch('/api/auth/status', {credentials: 'same-origin'})).json();
  if (status.authenticated) { window.location.href = '/'; return; }
  if (status.setup_required) {
    if (status.setup_allowed) {
      $('login-intro').textContent = '처음 실행입니다. 대시보드 관리자 계정을 만들어 주세요. 이 계정으로만 서버를 제어할 수 있습니다.';
      $('setup-form').classList.remove('hidden');
      $('setup-password').focus();
    } else {
      $('login-intro').textContent = '관리자 계정이 아직 없습니다. 서버가 실행 중인 PC에서 http://127.0.0.1 주소로 접속해 최초 설정을 진행해 주세요.';
    }
    return;
  }
  $('login-form').classList.remove('hidden');
  $('username').focus();
}

$('login-form').addEventListener('submit', async event => {
  event.preventDefault();
  $('form-error').textContent = '';
  $('login-submit').disabled = true;
  try {
    await post('/api/auth/login', {username: $('username').value.trim(), password: $('password').value});
    window.location.href = '/';
  } catch (error) {
    $('form-error').textContent = error.message;
    $('password').value = '';
    $('password').focus();
  } finally { $('login-submit').disabled = false; }
});

$('setup-form').addEventListener('submit', async event => {
  event.preventDefault();
  $('form-error').textContent = '';
  if ($('setup-password').value !== $('setup-confirm').value) { $('form-error').textContent = '두 비밀번호가 일치하지 않습니다.'; return; }
  try {
    await post('/api/auth/setup', {username: $('setup-username').value.trim(), password: $('setup-password').value});
    window.location.href = '/';
  } catch (error) { $('form-error').textContent = error.message; }
});

init().catch(error => { $('form-error').textContent = `서버에 연결할 수 없습니다: ${error.message}`; });
