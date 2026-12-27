"""轻量级中文 Web 控制台（零前端构建依赖，支持电脑与手机局域网访问）。"""

from __future__ import annotations

import hmac
import os
import json
import logging
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .config import ConfigStore
from .controller import HeatingController

logger = logging.getLogger("mihome_agent.web")

CONTROL_PIN = os.getenv("CONTROL_PIN", "123456")


def verify_control_pin(pin: Any) -> bool:
    if not isinstance(pin, str):
        pin = "" if pin is None else str(pin)
    return hmac.compare_digest(pin.strip(), CONTROL_PIN)

HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>MiHomeAgent 地暖壁挂炉联动控制台</title>
<style>
  :root {
    --bg: #0f172a; --card: #1e293b; --border: #334155;
    --text: #e2e8f0; --muted: #94a3b8;
    --green: #22c55e; --amber: #f59e0b; --red: #ef4444; --blue: #38bdf8;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 16px; background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
    line-height: 1.5;
  }
  .container { max-width: 1080px; margin: 0 auto; }
  header {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 12px; margin-bottom: 16px;
  }
  h1 { margin: 0; font-size: 20px; }
  .badges { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .badge {
    display: inline-block; padding: 3px 10px; border-radius: 999px;
    font-size: 12px; font-weight: 600; background: #334155;
  }
  .badge.green { background: rgba(34,197,94,.2); color: #86efac; border: 1px solid rgba(34,197,94,.4); }
  .badge.amber { background: rgba(245,158,11,.2); color: #fcd34d; border: 1px solid rgba(245,158,11,.4); }
  .badge.red { background: rgba(239,68,68,.2); color: #fca5a5; border: 1px solid rgba(239,68,68,.4); }
  .badge.blue { background: rgba(56,189,248,.2); color: #7dd3fc; border: 1px solid rgba(56,189,248,.4); }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 14px; margin-bottom: 14px; }
  .card {
    background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px;
  }
  .card h2 { margin: 0 0 12px 0; font-size: 15px; color: #cbd5e1; border-bottom: 1px solid var(--border); padding-bottom: 8px; }
  .metrics { display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px; }
  .metric { background: rgba(15,23,42,.55); padding: 10px; border-radius: 8px; }
  .metric .label { font-size: 12px; color: var(--muted); }
  .metric .val { font-size: 20px; font-weight: 700; margin-top: 2px; }
  .metric .sub { font-size: 11px; color: var(--muted); margin-top: 2px; font-family: Consolas, monospace; }
  .burning-on { color: #fb923c; }
  .burning-off { color: #94a3b8; }
  table { width: 100%; border-collapse: collapse; font-size: 14px; }
  th, td { text-align: left; padding: 8px 6px; border-bottom: 1px solid var(--border); }
  th { color: var(--muted); font-weight: 600; font-size: 12px; }
  .form-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 10px; font-size: 14px; }
  .form-row input[type=number], .form-row input[type=text] {
    background: #0f172a; color: var(--text); border: 1px solid var(--border);
    border-radius: 6px; padding: 6px 8px; width: 100px; font-size: 14px;
  }
  .form-row input.wide { width: 100%; }
  button {
    background: #2563eb; color: #fff; border: none; border-radius: 8px;
    padding: 8px 14px; font-size: 13px; font-weight: 600; cursor: pointer;
  }
  button:hover { opacity: .9; }
  button.secondary { background: #475569; }
  button.warn { background: #d97706; }
  button.success { background: #16a34a; }
  .btn-group { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
  .alert {
    padding: 10px 12px; border-radius: 8px; margin-bottom: 12px; font-size: 13px;
    background: rgba(239,68,68,.15); border: 1px solid rgba(239,68,68,.4); color: #fecaca;
    display: none;
  }
  .decision-box {
    background: rgba(15,23,42,.6); padding: 10px 12px; border-radius: 8px;
    font-size: 13px; margin-top: 10px; border-left: 3px solid var(--blue);
  }
  .logs { max-height: 240px; overflow-y: auto; font-family: Consolas, monospace; font-size: 12px; }
  .log-line { padding: 4px 0; border-bottom: 1px dashed rgba(148,163,184,.18); }
  .log-ERROR { color: #fca5a5; }
  .log-WARN { color: #fcd34d; }
  .toast {
    position: fixed; right: 16px; bottom: 16px; background: #0ea5e9; color: #0f172a;
    padding: 10px 16px; border-radius: 8px; font-weight: 700; font-size: 13px; display: none;
  }
  .modal-mask {
    position: fixed; inset: 0; background: rgba(2, 6, 23, .72);
    display: none; align-items: center; justify-content: center; z-index: 999; padding: 16px;
  }
  .modal-card {
    background: var(--card); border: 1px solid var(--border); border-radius: 14px;
    width: 100%; max-width: 340px; padding: 18px;
  }
  .modal-card h3 { margin: 0 0 8px 0; font-size: 16px; }
  .modal-card p { margin: 0 0 12px 0; font-size: 13px; color: var(--muted); }
  .modal-card input[type=password] {
    width: 100%; background: #0f172a; color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 10px 12px; font-size: 16px; letter-spacing: 2px;
  }
  .modal-err { color: #fca5a5; font-size: 12px; min-height: 18px; margin-top: 6px; }
</style>
</head>
<body>
<div class="container">
  <header>
    <h1>MiHomeAgent 地暖 × 小松鼠壁挂炉联动控制台</h1>
    <div class="badges">
      <span id="modeBadge" class="badge amber">加载中...</span>
      <span id="tokenBadge" class="badge blue">Token --</span>
      <button class="secondary" onclick="triggerPoll()">立即刷新</button>
    </div>
  </header>

  <div id="errorBanner" class="alert"></div>

  <div class="grid">
    <div class="card">
      <h2>小松鼠壁挂炉实时状态</h2>
      <div class="metrics">
        <div class="metric"><div class="label">当前模式</div><div id="bSeason" class="val">--</div></div>
        <div class="metric"><div class="label">采暖运行</div><div id="bHeating" class="val">--</div></div>
        <div class="metric"><div class="label">燃烧状态</div><div id="bBurning" class="val">--</div><div id="bRawFlags" class="sub"></div></div>
        <div class="metric"><div class="label">在线 / 信号</div><div id="bOnline" class="val">--</div></div>
        <div class="metric"><div class="label">采暖出水温度</div><div id="bWaterTemp" class="val">--</div></div>
        <div class="metric"><div class="label">采暖设定温度</div><div id="bTargetTemp" class="val">--</div></div>
        <div class="metric" style="grid-column: span 2;"><div class="label">生活热水（当前 / 目标）</div><div id="bDhw" class="val">--</div></div>
      </div>
      <div id="decisionBox" class="decision-box">等待首次采样...</div>
    </div>

    <div class="card">
      <h2>三档动态水温策略（40 ~ 50℃ · 修改需验证密码）</h2>
      <div class="form-row">
        <label><input type="checkbox" id="dryRun" /> 模拟运行（干跑：仅观察决策，不发控制指令）</label>
      </div>
      <div class="form-row">
        <label><input type="checkbox" id="autoEnabled" /> 启用自动联动控制</label>
      </div>
      <div class="form-row"><span>1 屋开阀目标水温 (℃)</span><input type="number" id="temp1" min="40" max="50" /></div>
      <div class="form-row"><span>2 屋开阀目标水温 (℃)</span><input type="number" id="temp2" min="40" max="50" /></div>
      <div class="form-row"><span>3 屋及以上目标水温 (℃)</span><input type="number" id="temp3" min="40" max="50" /></div>
      <div class="form-row">
        <label><input type="checkbox" id="manualOverride" /> 手动锁定采暖水温 (℃)</label>
        <input type="number" id="manualTemp" min="40" max="50" />
      </div>
      <div class="form-row"><span>全关停泵防抖 (秒)</span><input type="number" id="closedDelay" min="30" max="3600" /></div>
      <div class="form-row"><span>开阀启动防抖 (秒)</span><input type="number" id="openDelay" min="0" max="1800" /></div>
      <div class="form-row"><span>轮询周期 (秒)</span><input type="number" id="pollSec" min="10" max="300" /></div>
      <div style="font-size:12px;color:var(--muted);margin-top:4px;">
        断网防失温保护：取暖季（24h 内开过阀）若米家断连超 30 分钟且停在夏季模式，将自动切冬季 45℃。
      </div>
      <div class="btn-group">
        <button onclick="saveConfig()">保存策略配置</button>
      </div>
    </div>
  </div>

  <div class="card" style="margin-bottom: 14px;">
    <h2>各房间地暖温控器（<span id="openSummary">--</span>）</h2>
    <table>
      <thead>
        <tr><th>房间</th><th>开关</th><th>当前温度</th><th>设定温度</th><th>温差</th><th>阀门状态</th></tr>
      </thead>
      <tbody id="thermostatRows">
        <tr><td colspan="6" style="color:var(--muted)">加载中...</td></tr>
      </tbody>
    </table>
  </div>

  <div class="grid">
    <div class="card">
      <h2>壁挂炉手动直控（需验证密码）</h2>
      <div class="form-row">
        <span>直接设定采暖水温 (40~50℃)</span>
        <input type="number" id="directTemp" min="40" max="50" value="45" />
      </div>
      <div class="btn-group">
        <button onclick="manualTemp()">立即设温</button>
        <button class="success" onclick="manualSeason(true)">切冬季（开采暖）</button>
        <button class="warn" onclick="manualSeason(false)">切夏季（停采暖泵）</button>
      </div>
    </div>

    <div class="card" id="tokenCard">
      <h2 id="tokenCardTitle">连接状态 / 备用 Token</h2>
      <div id="relayStatusNote" style="font-size:13px;color:var(--muted);margin-bottom:8px;"></div>
      <div id="tokenInputArea">
        <div class="form-row">
          <input class="wide" type="text" id="newToken" placeholder="粘贴新的 Bearer JWT Token..." />
        </div>
        <div class="btn-group">
          <button onclick="updateToken()">更新 Token 并测试</button>
        </div>
      </div>
    </div>
  </div>

  <div class="card">
    <h2>运行日志与决策历史</h2>
    <div id="logBox" class="logs"></div>
  </div>
</div>
<div id="toast" class="toast"></div>

<div id="pinModal" class="modal-mask">
  <div class="modal-card">
    <h3>请输入管理密码</h3>
    <p id="pinModalDesc">此操作将修改参数或控制壁挂炉，请输入 6 位数字密码确认。</p>
    <input type="password" id="pinInput" inputmode="numeric" pattern="[0-9]*" autocomplete="off" placeholder="请输入数字密码" />
    <div style="margin-top:10px;font-size:12px;color:var(--muted);">
      <label><input type="checkbox" id="rememberPin" /> 本次打开页面记住密码（关闭页面自动失效）</label>
    </div>
    <div id="pinErr" class="modal-err"></div>
    <div class="btn-group" style="justify-content:flex-end;">
      <button class="secondary" onclick="closePinModal()">取消</button>
      <button onclick="confirmPinModal()">确认执行</button>
    </div>
  </div>
</div>

<script>
let configLoaded = false;
let sessionPin = '';
let pendingAction = null;

function askPinAndRun(desc, fn) {
  if (sessionPin) {
    fn(sessionPin);
    return;
  }
  pendingAction = fn;
  document.getElementById('pinModalDesc').textContent = desc;
  document.getElementById('pinErr').textContent = '';
  const input = document.getElementById('pinInput');
  input.value = '';
  document.getElementById('pinModal').style.display = 'flex';
  setTimeout(() => input.focus(), 50);
}

function closePinModal() {
  document.getElementById('pinModal').style.display = 'none';
  pendingAction = null;
}

async function confirmPinModal() {
  const pin = document.getElementById('pinInput').value.trim();
  if (!pin) {
    document.getElementById('pinErr').textContent = '请输入数字密码';
    return;
  }
  const fn = pendingAction;
  const remember = document.getElementById('rememberPin').checked;
  if (!fn) { closePinModal(); return; }
  const ok = await fn(pin);
  if (ok) {
    if (remember) sessionPin = pin;
    closePinModal();
  }
}

document.addEventListener('keydown', (e) => {
  const modal = document.getElementById('pinModal');
  if (modal.style.display === 'flex') {
    if (e.key === 'Enter') confirmPinModal();
    if (e.key === 'Escape') closePinModal();
  }
});

function showToast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.display = 'block';
  setTimeout(() => { el.style.display = 'none'; }, 2800);
}

function fmtRemain(sec) {
  if (sec === null || sec === undefined) return '未知';
  if (sec <= 0) return '已过期';
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  return `剩余 ${h}h ${m}m`;
}

function render(data) {
  const cfg = data.config;
  const tok = data.token_info;
  const b = data.boiler;
  const d = data.decision;

  const modeBadge = document.getElementById('modeBadge');
  if (!cfg.auto_control_enabled) {
    modeBadge.className = 'badge red'; modeBadge.textContent = '自动控制已暂停';
  } else if (cfg.dry_run) {
    modeBadge.className = 'badge amber'; modeBadge.textContent = '模拟运行（仅监控不发指令）';
  } else {
    modeBadge.className = 'badge green'; modeBadge.textContent = '自动联动运行中';
  }

  const tokenBadge = document.getElementById('tokenBadge');
  const relayNote = document.getElementById('relayStatusNote');
  const tokenInputArea = document.getElementById('tokenInputArea');
  if (tok.mode === 'mqtt_relay') {
    tokenInputArea.style.display = 'none';
    if (tok.relay_connected) {
      tokenBadge.className = 'badge green';
      tokenBadge.textContent = tok.upstream_connected
        ? '本地 MQTT 中继在线（免 Token · 小程序同步）'
        : '本地 MQTT 中继在线（离线兜底模式）';
      relayNote.textContent = `壁挂炉已接入本机端口 :${tok.listen_port}（来源 ${tok.relay_peer}），当前永久免微信 Token。`;
    } else {
      tokenBadge.className = 'badge amber';
      tokenBadge.textContent = `等待壁挂炉接入中继 (:${tok.listen_port})`;
      relayNote.textContent = `正在监听端口 :${tok.listen_port}，请确认 Padavan 已配置 192.168.50.134:1883 转发规则。`;
    }
  } else {
    tokenInputArea.style.display = 'block';
    relayNote.textContent = '当前为云端小程序 API 模式，Token 有效期 12 小时，可在此随时热更新。';
    if (tok.expired) {
      tokenBadge.className = 'badge red'; tokenBadge.textContent = '壁挂炉 Token 已过期';
    } else {
      tokenBadge.className = (tok.remaining_sec < 3600) ? 'badge amber' : 'badge blue';
      tokenBadge.textContent = '壁挂炉 Token ' + fmtRemain(tok.remaining_sec);
    }
  }

  const errs = [];
  if (data.mijia_error) errs.push('米家异常: ' + data.mijia_error);
  if (data.boiler_error) errs.push('壁挂炉异常: ' + data.boiler_error);
  const errEl = document.getElementById('errorBanner');
  if (errs.length) { errEl.textContent = errs.join(' | '); errEl.style.display = 'block'; }
  else { errEl.style.display = 'none'; }

  if (b) {
    document.getElementById('bSeason').textContent = b.winter_mode ? '冬季(采暖开)' : '夏季(停采暖)';
    document.getElementById('bHeating').textContent = b.heating_active ? '加热/循环中' : '待机';
    const burnEl = document.getElementById('bBurning');
    if (b.burning) {
      burnEl.textContent = '🔥 燃烧中';
      burnEl.className = 'val burning-on';
    } else {
      burnEl.textContent = b.heating_active ? '未点火(仅循环)' : '未燃烧';
      burnEl.className = 'val burning-off';
    }
    document.getElementById('bRawFlags').textContent = b.raw_status_flags || '';
    document.getElementById('bWaterTemp').textContent = b.water_temp !== null ? (b.water_temp + ' ℃') : '--';
    document.getElementById('bTargetTemp').textContent = b.target_temp !== null ? (b.target_temp + ' ℃') : '--';
    document.getElementById('bDhw').textContent = (b.dhw_active ? '用水中 ' : '') + (b.dhw_temp ?? '--') + ' / ' + (b.dhw_target_temp ?? '--') + ' ℃';
    document.getElementById('bOnline').textContent = (b.online ? '在线' : '离线') + ' (RSSI ' + b.rssi + ')';
  }

  if (d) {
    document.getElementById('decisionBox').innerHTML =
      `<b>[${d.timestamp}] 动作: ${d.action}</b>${d.dry_run ? ' (模拟)' : ''}<br/>${d.reason}`;
  }

  const rows = data.thermostats || [];
  const openCnt = rows.filter(r => r.valve_open === true).length;
  document.getElementById('openSummary').textContent = `${openCnt} / ${rows.length} 屋开阀`;
  const tbody = document.getElementById('thermostatRows');
  tbody.innerHTML = rows.map(r => {
    const diff = (r.target_temp !== null && r.current_temp !== null) ? (r.target_temp - r.current_temp) : null;
    const diffTxt = diff === null ? '--' : ((diff > 0 ? '+' : '') + diff + ' ℃');
    const valveHtml = r.valve_open === true
      ? '<span class="badge green">开阀</span>'
      : (r.valve_open === false ? '<span class="badge">关阀</span>' : '<span class="badge red">未知</span>');
    return `<tr>
      <td><b>${r.room}</b></td>
      <td>${r.power_on ? '开' : '关'}</td>
      <td>${r.current_temp ?? '--'} ℃</td>
      <td>${r.target_temp ?? '--'} ℃</td>
      <td>${diffTxt}</td>
      <td>${valveHtml}</td>
    </tr>`;
  }).join('');

  if (!configLoaded) {
    document.getElementById('dryRun').checked = cfg.dry_run;
    document.getElementById('autoEnabled').checked = cfg.auto_control_enabled;
    document.getElementById('temp1').value = cfg.temp_1_room;
    document.getElementById('temp2').value = cfg.temp_2_rooms;
    document.getElementById('temp3').value = cfg.temp_3plus_rooms;
    document.getElementById('manualOverride').checked = cfg.manual_temp_override;
    document.getElementById('manualTemp').value = cfg.manual_target_temp;
    document.getElementById('closedDelay').value = cfg.all_closed_delay_sec;
    document.getElementById('openDelay').value = cfg.any_open_delay_sec;
    document.getElementById('pollSec').value = cfg.poll_interval_sec;
    configLoaded = true;
  }

  const logBox = document.getElementById('logBox');
  logBox.innerHTML = (data.events || []).map(ev =>
    `<div class="log-line log-${ev.level}">[${ev.time}] [${ev.level}] ${ev.message}</div>`
  ).join('');
}

async function fetchStatus() {
  const res = await fetch('/api/status');
  const data = await res.json();
  render(data);
}

async function triggerPoll() {
  const res = await fetch('/api/poll', { method: 'POST' });
  const data = await res.json();
  render(data);
  showToast('已刷新最新状态');
}

async function postWithPin(url, payload, pin, okMsg) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...payload, pin })
  });
  const data = await res.json();
  if (res.status === 403) {
    sessionPin = '';
    const errEl = document.getElementById('pinErr');
    if (document.getElementById('pinModal').style.display === 'flex') {
      errEl.textContent = data.error || '密码错误，请重试';
    } else {
      alert(data.error || '密码错误');
    }
    return false;
  }
  if (!res.ok || data.error) {
    alert(data.error || '操作失败');
    return false;
  }
  configLoaded = false;
  render(data);
  showToast(okMsg);
  return true;
}

function saveConfig() {
  const payload = {
    dry_run: document.getElementById('dryRun').checked,
    auto_control_enabled: document.getElementById('autoEnabled').checked,
    temp_1_room: Number(document.getElementById('temp1').value),
    temp_2_rooms: Number(document.getElementById('temp2').value),
    temp_3plus_rooms: Number(document.getElementById('temp3').value),
    manual_temp_override: document.getElementById('manualOverride').checked,
    manual_target_temp: Number(document.getElementById('manualTemp').value),
    all_closed_delay_sec: Number(document.getElementById('closedDelay').value),
    any_open_delay_sec: Number(document.getElementById('openDelay').value),
    poll_interval_sec: Number(document.getElementById('pollSec').value),
  };
  askPinAndRun('保存策略配置前，请输入管理密码确认：', (pin) =>
    postWithPin('/api/config', payload, pin, '策略配置已保存并立即生效')
  );
}

function manualTemp() {
  const temp = Number(document.getElementById('directTemp').value);
  askPinAndRun(`立即下发采暖目标水温 ${temp}℃，请输入管理密码确认：`, (pin) =>
    postWithPin('/api/boiler/temp', { temp }, pin, `已下发目标水温 ${temp}℃`)
  );
}

function manualSeason(winter) {
  const txt = winter ? '冬季模式（开启采暖）' : '夏季模式（停止采暖泵）';
  askPinAndRun(`立即切换壁挂炉为「${txt}」，请输入管理密码确认：`, (pin) =>
    postWithPin('/api/boiler/season', { winter }, pin, `已切换至${txt}`)
  );
}

function updateToken() {
  const token = document.getElementById('newToken').value.trim();
  if (!token) { alert('请先粘贴 Token'); return; }
  askPinAndRun('更新壁挂炉备用 Token，请输入管理密码确认：', async (pin) => {
    const ok = await postWithPin('/api/boiler/token', { token }, pin, 'Token 已更新并重新拉取状态');
    if (ok) document.getElementById('newToken').value = '';
    return ok;
  });
}

fetchStatus();
setInterval(fetchStatus, 10000);
</script>
</body>
</html>
"""


def make_handler(config_store: ConfigStore, controller: HeatingController):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            logger.debug("HTTP %s - %s", self.address_string(), fmt % args)

        def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            body = self.rfile.read(length).decode("utf-8", errors="replace")
            return json.loads(body)

        def do_GET(self) -> None:
            if self.path in ("/", "/index.html"):
                raw = HTML_PAGE.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            if self.path == "/api/status":
                self._send_json(controller.get_snapshot())
                return
            self._send_json({"error": "Not Found"}, status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            try:
                if self.path == "/api/poll":
                    self._send_json(controller.run_once())
                    return
                if self.path in ("/api/config", "/api/boiler/temp", "/api/boiler/season", "/api/boiler/token"):
                    body = self._read_json()
                    if not verify_control_pin(body.get("pin")):
                        self._send_json(
                            {"error": "管理密码错误，未执行修改"},
                            status=HTTPStatus.FORBIDDEN,
                        )
                        return
                    if self.path == "/api/config":
                        body.pop("pin", None)
                        config_store.update(body)
                        self._send_json(controller.run_once())
                        return
                    if self.path == "/api/boiler/temp":
                        temp = int(body["temp"])
                        self._send_json(controller.manual_set_temp(temp))
                        return
                    if self.path == "/api/boiler/season":
                        winter = bool(body["winter"])
                        self._send_json(controller.manual_set_winter(winter))
                        return
                    if self.path == "/api/boiler/token":
                        token = str(body.get("token", "")).strip()
                        controller.boiler.set_token(token)
                        self._send_json(controller.run_once())
                        return
                self._send_json({"error": "Not Found"}, status=HTTPStatus.NOT_FOUND)
            except Exception as exc:
                logger.exception("处理 POST %s 失败", self.path)
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)

    return Handler


def start_web_server(config_store: ConfigStore, controller: HeatingController) -> ThreadingHTTPServer:
    cfg = config_store.get()
    server = ThreadingHTTPServer((cfg.web_host, cfg.web_port), make_handler(config_store, controller))
    logger.info("Web 控制台已启动: http://%s:%d", cfg.web_host, cfg.web_port)
    return server
