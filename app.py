#!/usr/bin/env python3
"""Lightweight FRP mapping manager & config generator (Bootstrap 5.3 UI)."""
import base64
import hashlib
import hmac
import http.cookies
import json
import os
import sqlite3
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
DB_PATH = os.path.join(BASE_DIR, "data", "mappings.db")


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS mappings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            node TEXT NOT NULL DEFAULT 'node1',
            proto TEXT NOT NULL DEFAULT 'tcp',
            local_ip TEXT NOT NULL DEFAULT '127.0.0.1',
            local_port INTEGER NOT NULL,
            remote_port INTEGER UNIQUE NOT NULL,
            note TEXT DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at INTEGER NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def sign_session(secret_key: str) -> str:
    exp = int(time.time()) + 86400 * 30
    payload = str(exp).encode()
    sig = hmac.new(secret_key.encode(), payload, hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def verify_session(token: str, secret_key: str) -> bool:
    if not token or "." not in token:
        return False
    exp_s, sig = token.split(".", 1)
    try:
        if int(exp_s) < int(time.time()):
            return False
    except ValueError:
        return False
    expected = hmac.new(secret_key.encode(), exp_s.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)


def fetch_frps_proxies(cfg: dict) -> dict:
    """Query frps dashboard API for live proxy status."""
    status_map = {}
    frps_ok = False
    auth_str = base64.b64encode(
        f"{cfg['frps_api_user']}:{cfg['frps_api_pass']}".encode()
    ).decode()
    for proto in ("tcp", "udp"):
        url = f"{cfg['frps_api_url'].rstrip('/')}/api/proxy/{proto}"
        req = urllib.request.Request(url, headers={"Authorization": f"Basic {auth_str}"})
        try:
            with urllib.request.urlopen(req, timeout=2) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                frps_ok = True
                for p in data.get("proxies", []) or []:
                    status_map[p.get("name", "")] = {
                        "status": p.get("status", "offline"),
                        "curConns": p.get("curConns", 0),
                        "todayTrafficIn": p.get("todayTrafficIn", 0),
                        "todayTrafficOut": p.get("todayTrafficOut", 0),
                    }
        except Exception:
            pass
    return {"frps_ok": frps_ok, "proxies": status_map}


HTML_PAGE = r"""<!doctype html>
<html lang="zh-CN" data-bs-theme="light">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>FRP 内网穿透控制台</title>
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css">
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.3/font/bootstrap-icons.min.css">
  <script>
    (() => {
      const saved = localStorage.getItem("frp-mgr-theme");
      const theme = saved || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
      document.documentElement.setAttribute("data-bs-theme", theme);
    })();
  </script>
  <style>
    body { background-color: var(--bs-tertiary-bg); }
    .code-box {
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 0.85rem;
      line-height: 1.6;
      background-color: var(--bs-secondary-bg);
      color: var(--bs-emphasis-color);
      border: 1px solid var(--bs-border-color);
      border-radius: 0.5rem;
      padding: 1rem;
      white-space: pre-wrap;
      word-break: break-all;
      margin: 0;
    }
    .status-dot {
      display: inline-block;
      width: 8px;
      height: 8px;
      border-radius: 50%;
    }
    .nav-link { cursor: pointer; }
  </style>
</head>
<body>
  <div id="app"></div>

  <!-- Toast -->
  <div class="toast-container position-fixed bottom-0 end-0 p-3" style="z-index: 1090;">
    <div id="copyToast" class="toast align-items-center text-bg-success border-0" role="alert">
      <div class="d-flex">
        <div class="toast-body"><i class="bi bi-check-circle me-1"></i><span id="toastMsg">已复制到剪贴板</span></div>
        <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast"></button>
      </div>
    </div>
  </div>

  <!-- Edit / Create Modal -->
  <div class="modal fade" id="editModal" tabindex="-1">
    <div class="modal-dialog modal-lg modal-dialog-centered">
      <div class="modal-content">
        <div class="modal-header">
          <h5 class="modal-title" id="editTitle">新建映射</h5>
          <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
        </div>
        <div class="modal-body">
          <input type="hidden" id="m_id">
          <div class="row g-3">
            <div class="col-md-6">
              <label class="form-label">隧道名称 <span class="text-danger">*</span></label>
              <input id="m_name" class="form-control" placeholder="例如：web-app">
            </div>
            <div class="col-md-6">
              <label class="form-label">所属节点 <span class="text-danger">*</span></label>
              <input id="m_node" class="form-control" value="node1" placeholder="例如：node1 / node2" oninput="checkPortConflicts()">
            </div>
            <div class="col-md-6">
              <label class="form-label">本地 IP <span class="text-danger">*</span></label>
              <input id="m_local_ip" class="form-control" value="127.0.0.1" oninput="checkPortConflicts()">
            </div>
            <div class="col-md-6">
              <label class="form-label">本地端口 <span class="text-danger">*</span></label>
              <input id="m_local_port" type="number" class="form-control" placeholder="8080" oninput="checkPortConflicts()">
              <div id="m_local_port_err" class="invalid-feedback"></div>
            </div>
            <div class="col-md-6">
              <label class="form-label">公网端口（服务器端口） <span class="text-danger">*</span></label>
              <div class="input-group has-validation">
                <input id="m_remote_port" type="number" class="form-control" placeholder="3800" oninput="checkPortConflicts()">
                <button class="btn btn-outline-secondary" type="button" onclick="pickFreePort()">
                  <i class="bi bi-magic me-1"></i>自动分配
                </button>
                <div id="m_remote_port_err" class="invalid-feedback"></div>
              </div>
            </div>
            <div class="col-md-6">
              <label class="form-label">协议</label>
              <select id="m_proto" class="form-select">
                <option value="tcp">TCP</option>
                <option value="udp">UDP</option>
              </select>
            </div>
            <div class="col-12">
              <label class="form-label">备注说明</label>
              <input id="m_note" class="form-control" placeholder="例如：node1 Web 服务">
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button type="button" class="btn btn-secondary" data-bs-dismiss="modal">取消</button>
          <button type="button" class="btn btn-primary" onclick="saveMapping()">
            <i class="bi bi-check2 me-1"></i>保存映射
          </button>
        </div>
      </div>
    </div>
  </div>

  <!-- Copy Single Config Modal -->
  <div class="modal fade" id="cfgModal" tabindex="-1">
    <div class="modal-dialog modal-lg modal-dialog-centered">
      <div class="modal-content">
        <div class="modal-header">
          <h5 class="modal-title" id="cfgTitle">独立配置</h5>
          <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
        </div>
        <div class="modal-body">
          <ul class="nav nav-pills mb-3">
            <li class="nav-item"><a class="nav-link active" data-tab="0" onclick="switchTab(0)">完整独立 frpc.toml</a></li>
            <li class="nav-item"><a class="nav-link" data-tab="1" onclick="switchTab(1)">仅 [[proxies]] 片段</a></li>
            <li class="nav-item"><a class="nav-link" data-tab="2" onclick="switchTab(2)">Linux 一行启动命令</a></li>
          </ul>
          <pre id="cfgCode" class="code-box"></pre>
        </div>
        <div class="modal-footer">
          <span class="text-body-secondary small me-auto" id="cfgHint"></span>
          <button type="button" class="btn btn-secondary" data-bs-dismiss="modal">关闭</button>
          <button type="button" class="btn btn-primary" onclick="copyText(document.getElementById('cfgCode').textContent)">
            <i class="bi bi-clipboard me-1"></i>一键复制
          </button>
        </div>
      </div>
    </div>
  </div>

  <!-- Node Export Modal -->
  <div class="modal fade" id="nodeModal" tabindex="-1">
    <div class="modal-dialog modal-lg modal-dialog-centered">
      <div class="modal-content">
        <div class="modal-header">
          <h5 class="modal-title">按节点导出合并配置</h5>
          <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
        </div>
        <div class="modal-body">
          <div class="mb-3">
            <label class="form-label">选择节点</label>
            <select id="nodeSelect" class="form-select" onchange="renderNodeConfig()"></select>
          </div>
          <pre id="nodeCode" class="code-box"></pre>
        </div>
        <div class="modal-footer">
          <button type="button" class="btn btn-secondary me-auto" data-bs-dismiss="modal">关闭</button>
          <button type="button" class="btn btn-primary" onclick="copyText(document.getElementById('nodeCode').textContent)">
            <i class="bi bi-clipboard me-1"></i>一键复制节点配置
          </button>
        </div>
      </div>
    </div>
  </div>

  <!-- Export All Modal -->
  <div class="modal fade" id="allModal" tabindex="-1">
    <div class="modal-dialog modal-lg modal-dialog-centered">
      <div class="modal-content">
        <div class="modal-header">
          <h5 class="modal-title">一键导出全部映射（发给 AI 批量更新 frpc.toml）</h5>
          <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
        </div>
        <div class="modal-body">
          <ul class="nav nav-pills mb-3">
            <li class="nav-item"><a class="nav-link active" data-alltab="0" onclick="switchAllTab(0)">发给 AI 的完整指令</a></li>
            <li class="nav-item"><a class="nav-link" data-alltab="1" onclick="switchAllTab(1)">纯 JSON 清单</a></li>
            <li class="nav-item"><a class="nav-link" data-alltab="2" onclick="switchAllTab(2)">全部合并 frpc.toml</a></li>
          </ul>
          <pre id="allCode" class="code-box" style="max-height: 55vh; overflow-y: auto;"></pre>
        </div>
        <div class="modal-footer">
          <span class="text-body-secondary small me-auto" id="allHint"></span>
          <button type="button" class="btn btn-secondary" data-bs-dismiss="modal">关闭</button>
          <button type="button" class="btn btn-primary" onclick="copyText(document.getElementById('allCode').textContent)">
            <i class="bi bi-clipboard me-1"></i>一键复制
          </button>
        </div>
      </div>
    </div>
  </div>

  <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js"></script>
  <script>
    let STATE = { authed: false, server: {}, mappings: [], frps_ok: false };
    let NODE_FILTER = "ALL";
    let CFG_TABS = ["", "", ""];
    let ALL_TABS = ["", "", ""];

    function currentTheme() {
      return document.documentElement.getAttribute("data-bs-theme") || "light";
    }

    function toggleTheme() {
      const next = currentTheme() === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-bs-theme", next);
      localStorage.setItem("frp-mgr-theme", next);
      render();
    }

    function showToast(msg) {
      document.getElementById("toastMsg").textContent = msg || "已复制到剪贴板";
      bootstrap.Toast.getOrCreateInstance(document.getElementById("copyToast"), { delay: 1800 }).show();
    }

    async function copyText(txt, msg) {
      let ok = false;
      if (navigator.clipboard && window.isSecureContext) {
        try {
          await navigator.clipboard.writeText(txt);
          ok = true;
        } catch {}
      }
      if (!ok) {
        const container = document.querySelector(".modal.show") || document.body;
        const ta = document.createElement("textarea");
        ta.value = txt;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.left = "-9999px";
        ta.style.top = "0";
        container.appendChild(ta);
        ta.focus();
        ta.select();
        ta.setSelectionRange(0, txt.length);
        try {
          ok = document.execCommand("copy");
        } catch {}
        ta.remove();
      }
      showToast(ok ? (msg || "已复制到剪贴板") : "浏览器拦截了复制，请按 Ctrl+C 手动复制");
    }

    async function api(path, opts = {}) {
      const res = await fetch(path, {
        headers: { "Content-Type": "application/json" },
        ...opts,
      });
      return res.json();
    }

    async function loadState() {
      STATE = await api("/api/state");
      render();
    }

    async function doLogin(e) {
      e.preventDefault();
      const pw = document.getElementById("login_pw").value;
      const r = await api("/api/login", { method: "POST", body: JSON.stringify({ password: pw }) });
      if (r.ok) loadState();
      else alert(r.error || "管理密码错误");
    }

    async function doLogout() {
      await api("/api/logout", { method: "POST" });
      loadState();
    }

    function fmtBytes(n) {
      if (!n) return "0 B";
      const u = ["B", "KB", "MB", "GB", "TB"];
      let i = 0;
      while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
      return n.toFixed(i ? 1 : 0) + " " + u[i];
    }

    function esc(s) {
      return String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
    }

    function themeButtonHtml() {
      const isDark = currentTheme() === "dark";
      return `<button class="btn btn-outline-secondary btn-sm" onclick="toggleTheme()" title="切换明暗主题">
        <i class="bi ${isDark ? "bi-sun-fill text-warning" : "bi-moon-stars-fill"}"></i>
        <span class="d-none d-sm-inline ms-1">${isDark ? "浅色" : "深色"}</span>
      </button>`;
    }

    function render() {
      const app = document.getElementById("app");
      if (!STATE.authed) {
        app.innerHTML = `
          <div class="container min-vh-100 d-flex flex-column justify-content-center align-items-center py-4">
            <div style="width:100%;max-width:380px">
              <div class="d-flex justify-content-end mb-2">${themeButtonHtml()}</div>
              <form class="card shadow-sm" onsubmit="doLogin(event)">
                <div class="card-body p-4">
                  <div class="text-center mb-4">
                    <div class="d-inline-flex align-items-center justify-content-center rounded-circle bg-primary-subtle text-primary mb-2" style="width:52px;height:52px">
                      <i class="bi bi-hdd-network fs-3"></i>
                    </div>
                    <h4 class="mb-1">FRP 内网穿透控制台</h4>
                    <p class="text-body-secondary small mb-0">请输入管理密码登录</p>
                  </div>
                  <div class="mb-3">
                    <label class="form-label">管理密码</label>
                    <input id="login_pw" type="password" class="form-control" placeholder="请输入管理密码" autofocus>
                  </div>
                  <button type="submit" class="btn btn-primary w-100">登录</button>
                </div>
              </form>
            </div>
          </div>`;
        return;
      }

      const s = STATE.server;
      const all = STATE.mappings || [];
      const nodes = [...new Set(all.map(m => m.node))];
      if (NODE_FILTER !== "ALL" && !nodes.includes(NODE_FILTER)) NODE_FILTER = "ALL";
      const list = NODE_FILTER === "ALL" ? all : all.filter(m => m.node === NODE_FILTER);

      let onlineCnt = 0, totalConns = 0, totalTraffic = 0;
      for (const m of all) {
        if (m.live && m.live.status === "online") onlineCnt++;
        if (m.live) {
          totalConns += (m.live.curConns || 0);
          totalTraffic += (m.live.todayTrafficIn || 0) + (m.live.todayTrafficOut || 0);
        }
      }

      const nodePills = [`<button class="btn btn-sm ${NODE_FILTER === "ALL" ? "btn-primary" : "btn-outline-secondary"}" onclick="setNodeFilter('ALL')">全部 (${all.length})</button>`]
        .concat(nodes.map(n => {
          const cnt = all.filter(m => m.node === n).length;
          return `<button class="btn btn-sm ${NODE_FILTER === n ? "btn-primary" : "btn-outline-secondary"}" onclick="setNodeFilter('${esc(n)}')">${esc(n)} (${cnt})</button>`;
        })).join("");

      const rows = list.map(m => {
        const pub = `${s.server_addr}:${m.remote_port}`;
        const online = m.live && m.live.status === "online";
        const conns = m.live ? m.live.curConns : 0;
        const traffic = m.live ? `${fmtBytes(m.live.todayTrafficIn)} / ${fmtBytes(m.live.todayTrafficOut)}` : "-";
        return `
          <tr>
            <td>
              <span class="badge rounded-pill ${online ? "text-bg-success" : "text-bg-secondary"}">
                <i class="bi ${online ? "bi-check-circle-fill" : "bi-dash-circle"} me-1"></i>${online ? "在线" : "离线"}
              </span>
            </td>
            <td class="fw-semibold">${esc(m.name)}</td>
            <td><span class="badge text-bg-info bg-opacity-25 text-info-emphasis">${esc(m.node)}</span></td>
            <td><span class="badge text-bg-light border text-uppercase">${esc(m.proto)}</span></td>
            <td><code>${esc(m.local_ip)}:${m.local_port}</code></td>
            <td>
              <div class="d-inline-flex align-items-center gap-1">
                <code>${pub}</code>
                <button class="btn btn-sm btn-link p-0 ms-1" title="复制公网地址" onclick="copyText('${pub}', '已复制 ${pub}')">
                  <i class="bi bi-clipboard"></i>
                </button>
              </div>
            </td>
            <td class="text-body-secondary small">${conns} 连接 · ${traffic}</td>
            <td class="text-body-secondary">${esc(m.note || "—")}</td>
            <td class="text-end text-nowrap">
              <button class="btn btn-sm btn-primary me-1" onclick="openCfg(${m.id})">
                <i class="bi bi-file-earmark-code me-1"></i>复制配置
              </button>
              <button class="btn btn-sm btn-outline-secondary me-1" onclick="openEdit(${m.id})" title="编辑"><i class="bi bi-pencil"></i></button>
              <button class="btn btn-sm btn-outline-danger" onclick="delMapping(${m.id}, '${esc(m.name)}')" title="删除"><i class="bi bi-trash"></i></button>
            </td>
          </tr>`;
      }).join("");

      app.innerHTML = `
        <nav class="navbar border-bottom bg-body mb-4">
          <div class="container-xl">
            <span class="navbar-brand fw-semibold mb-0 h1 d-flex align-items-center gap-2">
              <i class="bi bi-hdd-network text-primary"></i>
              FRP 内网穿透控制台
            </span>
            <div class="d-flex align-items-center gap-2">
              <span class="badge text-bg-secondary d-none d-sm-inline-block">${s.server_addr}:${s.bind_port}</span>
              <span class="badge ${STATE.frps_ok ? "text-bg-success" : "text-bg-danger"}">${STATE.frps_ok ? "frps 运行中" : "frps 异常"}</span>
              ${themeButtonHtml()}
              <button class="btn btn-outline-secondary btn-sm" onclick="doLogout()"><i class="bi bi-box-arrow-right me-1"></i>退出</button>
            </div>
          </div>
        </nav>

        <div class="container-xl pb-5">
          <div class="row g-3 mb-4">
            <div class="col-6 col-lg-3"><div class="card shadow-sm"><div class="card-body">
              <div class="text-body-secondary small">总映射数</div>
              <div class="fs-3 fw-bold mt-1">${all.length}</div>
            </div></div></div>
            <div class="col-6 col-lg-3"><div class="card shadow-sm"><div class="card-body">
              <div class="text-body-secondary small">在线隧道</div>
              <div class="fs-3 fw-bold text-success mt-1">${onlineCnt}</div>
            </div></div></div>
            <div class="col-6 col-lg-3"><div class="card shadow-sm"><div class="card-body">
              <div class="text-body-secondary small">当前连接</div>
              <div class="fs-3 fw-bold mt-1">${totalConns}</div>
            </div></div></div>
            <div class="col-6 col-lg-3"><div class="card shadow-sm"><div class="card-body">
              <div class="text-body-secondary small">今日总流量</div>
              <div class="fs-3 fw-bold mt-1">${fmtBytes(totalTraffic)}</div>
            </div></div></div>
          </div>

          <div class="card shadow-sm">
            <div class="card-header bg-body d-flex flex-wrap gap-2 justify-content-between align-items-center py-3">
              <div class="d-flex flex-wrap align-items-center gap-2">
                <span class="fw-semibold me-1">端口映射</span>
                <div class="btn-group">${nodePills}</div>
              </div>
              <div class="d-flex gap-2 flex-wrap">
                <button class="btn btn-sm btn-outline-secondary" onclick="loadState()"><i class="bi bi-arrow-clockwise me-1"></i>刷新</button>
                <button class="btn btn-sm btn-outline-secondary" onclick="openNodeExport()"><i class="bi bi-download me-1"></i>按节点导出</button>
                <button class="btn btn-sm btn-outline-primary" onclick="openExportAll()"><i class="bi bi-robot me-1"></i>一键导出全部</button>
                <button class="btn btn-sm btn-primary" onclick="openEdit(null)"><i class="bi bi-plus-lg me-1"></i>新建映射</button>
              </div>
            </div>
            ${list.length ? `
              <div class="table-responsive">
                <table class="table table-hover align-middle mb-0">
                  <thead>
                    <tr>
                      <th>状态</th><th>名称</th><th>节点</th><th>协议</th>
                      <th>本地目标</th><th>公网入口</th><th>连接 / 今日流量</th><th>备注</th><th class="text-end">操作</th>
                    </tr>
                  </thead>
                  <tbody>${rows}</tbody>
                </table>
              </div>
            ` : `
              <div class="text-center py-5 text-body-secondary">
                <i class="bi bi-plug fs-1 d-block mb-2"></i>
                <div class="fw-semibold">暂无映射规则</div>
                <div class="small">点击右上角「新建映射」添加你的第一条端口穿透规则。</div>
              </div>
            `}
          </div>
        </div>`;
    }

    function setNodeFilter(n) {
      NODE_FILTER = n;
      render();
    }

    function pickFreePort() {
      const used = new Set((STATE.mappings || []).map(m => Number(m.remote_port)));
      let p = 3800;
      while (used.has(p)) p++;
      document.getElementById("m_remote_port").value = p;
      checkPortConflicts();
    }

    function checkPortConflicts() {
      const curId = Number(document.getElementById("m_id").value || 0);
      const node = (document.getElementById("m_node").value || "").trim() || "node1";
      const localIp = (document.getElementById("m_local_ip").value || "").trim() || "127.0.0.1";
      const localPort = Number(document.getElementById("m_local_port").value || 0);
      const remotePort = Number(document.getElementById("m_remote_port").value || 0);

      const others = (STATE.mappings || []).filter(m => Number(m.id) !== curId);
      const localHit = localPort > 0 ? others.find(m => m.node === node && m.local_ip === localIp && Number(m.local_port) === localPort) : null;
      const remoteHit = remotePort > 0 ? others.find(m => Number(m.remote_port) === remotePort) : null;

      const lpEl = document.getElementById("m_local_port");
      const lpErr = document.getElementById("m_local_port_err");
      if (localHit) {
        lpEl.classList.add("is-invalid");
        lpErr.textContent = `节点 ${node} 的本地端口 ${localPort} 已被「${localHit.name}」占用`;
      } else {
        lpEl.classList.remove("is-invalid");
        lpErr.textContent = "";
      }

      const rpEl = document.getElementById("m_remote_port");
      const rpErr = document.getElementById("m_remote_port_err");
      if (remoteHit) {
        rpEl.classList.add("is-invalid");
        rpErr.textContent = `服务器公网端口 ${remotePort} 已被「${remoteHit.name}」(节点 ${remoteHit.node}) 占用`;
      } else {
        rpEl.classList.remove("is-invalid");
        rpErr.textContent = "";
      }

      return { localHit, remoteHit };
    }

    function openEdit(id) {
      const m = id ? STATE.mappings.find(x => x.id === id) : null;
      document.getElementById("editTitle").textContent = m ? `编辑映射：${m.name}` : "新建映射";
      document.getElementById("m_id").value = m ? m.id : "";
      document.getElementById("m_name").value = m ? m.name : "";
      document.getElementById("m_node").value = m ? m.node : "gpu5";
      document.getElementById("m_local_ip").value = m ? m.local_ip : "127.0.0.1";
      document.getElementById("m_local_port").value = m ? m.local_port : "";
      document.getElementById("m_remote_port").value = m ? m.remote_port : "";
      document.getElementById("m_proto").value = m ? m.proto : "tcp";
      document.getElementById("m_note").value = m ? (m.note || "") : "";
      if (!m) pickFreePort();
      else checkPortConflicts();
      bootstrap.Modal.getOrCreateInstance(document.getElementById("editModal")).show();
    }

    async function saveMapping() {
      const { localHit, remoteHit } = checkPortConflicts();
      if (localHit) return alert(`节点 ${localHit.node} 的本地端口 ${localHit.local_port} 已被「${localHit.name}」占用，请更换！`);
      if (remoteHit) return alert(`服务器公网端口 ${remoteHit.remote_port} 已被「${remoteHit.name}」占用，请更换！`);
      const id = document.getElementById("m_id").value;
      const body = {
        name: document.getElementById("m_name").value.trim(),
        node: document.getElementById("m_node").value.trim() || "node1",
        local_ip: document.getElementById("m_local_ip").value.trim() || "127.0.0.1",
        local_port: Number(document.getElementById("m_local_port").value),
        remote_port: Number(document.getElementById("m_remote_port").value),
        proto: document.getElementById("m_proto").value,
        note: document.getElementById("m_note").value.trim(),
      };
      const r = await api(id ? `/api/mappings/${id}` : "/api/mappings", {
        method: id ? "PUT" : "POST",
        body: JSON.stringify(body),
      });
      if (r.ok) {
        bootstrap.Modal.getOrCreateInstance(document.getElementById("editModal")).hide();
        loadState();
      } else {
        alert(r.error || "保存失败");
      }
    }

    async function delMapping(id, name) {
      if (!confirm(`确定删除映射「${name}」吗？`)) return;
      const r = await api(`/api/mappings/${id}`, { method: "DELETE" });
      if (r.ok) loadState();
      else alert(r.error || "删除失败");
    }

    function buildProxyBlock(m) {
      return [
        `[[proxies]]`,
        `name = "${m.name}"`,
        `type = "${m.proto}"`,
        `localIP = "${m.local_ip}"`,
        `localPort = ${m.local_port}`,
        `remotePort = ${m.remote_port}`,
        `transport.useEncryption = true`,
        `transport.useCompression = true`,
      ].join("\n");
    }

    function buildSingleToml(m) {
      const s = STATE.server;
      return [
        `serverAddr = "${s.server_addr}"`,
        `serverPort = ${s.bind_port}`,
        `auth.method = "token"`,
        `auth.token = "${s.frp_token}"`,
        `loginFailExit = false`,
        ``,
        buildProxyBlock(m),
      ].join("\n");
    }

    function buildOneLiner(m) {
      const toml = buildSingleToml(m);
      const safe = m.name.replace(/[^a-zA-Z0-9_-]/g, "_");
      return `cat << 'EOF' > /tmp/frpc-${safe}.toml\n${toml}\nEOF\nnohup frpc -c /tmp/frpc-${safe}.toml > /tmp/frpc-${safe}.log 2>&1 &`;
    }

    function openCfg(id) {
      const m = STATE.mappings.find(x => x.id === id);
      if (!m) return;
      document.getElementById("cfgTitle").textContent = `独立配置：${m.name}`;
      document.getElementById("cfgHint").textContent = `${m.local_ip}:${m.local_port} → ${STATE.server.server_addr}:${m.remote_port}`;
      CFG_TABS = [buildSingleToml(m), buildProxyBlock(m), buildOneLiner(m)];
      switchTab(0);
      bootstrap.Modal.getOrCreateInstance(document.getElementById("cfgModal")).show();
    }

    function switchTab(idx) {
      document.querySelectorAll("#cfgModal .nav-link").forEach(el => {
        el.classList.toggle("active", Number(el.dataset.tab) === idx);
      });
      document.getElementById("cfgCode").textContent = CFG_TABS[idx];
    }

    function openNodeExport() {
      const nodes = [...new Set((STATE.mappings || []).map(m => m.node))];
      if (!nodes.length) return alert("暂无可导出的映射");
      const sel = document.getElementById("nodeSelect");
      sel.innerHTML = nodes.map(n => `<option value="${esc(n)}">${esc(n)}</option>`).join("");
      renderNodeConfig();
      bootstrap.Modal.getOrCreateInstance(document.getElementById("nodeModal")).show();
    }

    function renderNodeConfig() {
      const node = document.getElementById("nodeSelect").value;
      const s = STATE.server;
      const list = STATE.mappings.filter(m => m.node === node);
      const blocks = list.map(buildProxyBlock).join("\n\n");
      document.getElementById("nodeCode").textContent = [
        `serverAddr = "${s.server_addr}"`,
        `serverPort = ${s.bind_port}`,
        `auth.method = "token"`,
        `auth.token = "${s.frp_token}"`,
        `loginFailExit = false`,
        ``,
        blocks,
      ].join("\n");
    }

    function openExportAll() {
      const all = STATE.mappings || [];
      if (!all.length) return alert("暂无可导出的映射");
      const s = STATE.server;
      const payload = {
        serverAddr: s.server_addr,
        serverPort: s.bind_port,
        auth: { method: "token", token: s.frp_token },
        mappings: all.map(m => ({
          name: m.name,
          node: m.node,
          type: m.proto,
          localIP: m.local_ip,
          localPort: m.local_port,
          remotePort: m.remote_port,
          note: m.note || "",
        })),
      };
      const jsonStr = JSON.stringify(payload, null, 2);
      const promptStr = [
        `请帮我在服务器上搜索所有 frpc.toml（含 frpc.runtime.toml 等，跳过备份和缓存目录），`,
        `根据下面清单中每条映射的 name 字段（对应 [[proxies]] 里的 name）一键更新：`,
        `1. 将顶部的 serverAddr、serverPort、auth.method = "token"、auth.token 更新为清单中的最新服务端信息（若原文件用旧版 user 字段则替换为 auth.method + auth.token）；`,
        `2. 按 name 匹配 [[proxies]]，更新对应项目的 type、localIP、localPort、remotePort；`,
        `3. 更新完成后，重启受影响的 frpc 进程并验证日志出现 start proxy success。`,
        ``,
        `最新 FRP 服务端与全部映射清单（共 ${all.length} 条）：`,
        "```json",
        jsonStr,
        "```",
      ].join("\n");
      const allToml = [
        `serverAddr = "${s.server_addr}"`,
        `serverPort = ${s.bind_port}`,
        `auth.method = "token"`,
        `auth.token = "${s.frp_token}"`,
        `loginFailExit = false`,
        ``,
        all.map(buildProxyBlock).join("\n\n"),
      ].join("\n");

      ALL_TABS = [promptStr, jsonStr, allToml];
      document.getElementById("allHint").textContent = `共 ${all.length} 条映射 · ${s.server_addr}:${s.bind_port}`;
      switchAllTab(0);
      bootstrap.Modal.getOrCreateInstance(document.getElementById("allModal")).show();
    }

    function switchAllTab(idx) {
      document.querySelectorAll("#allModal .nav-link").forEach(el => {
        el.classList.toggle("active", Number(el.dataset.alltab) === idx);
      });
      document.getElementById("allCode").textContent = ALL_TABS[idx];
    }

    loadState();
  </script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _cfg(self):
        return load_config()

    def _is_authed(self, cfg) -> bool:
        raw = self.headers.get("Cookie", "")
        c = http.cookies.SimpleCookie()
        c.load(raw)
        if "frp_mgr_auth" not in c:
            return False
        return verify_session(c["frp_mgr_auth"].value, cfg["secret_key"])

    def _json(self, code: int, data: dict, extra_headers=None):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        n = int(self.headers.get("Content-Length", "0") or 0)
        if n <= 0:
            return {}
        return json.loads(self.rfile.read(n).decode("utf-8"))

    def do_GET(self):
        path = urlparse(self.path).path
        cfg = self._cfg()
        if path == "/":
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/api/state":
            if not self._is_authed(cfg):
                return self._json(200, {"authed": False, "server": {}, "mappings": [], "frps_ok": False})
            live = fetch_frps_proxies(cfg)
            conn = get_db()
            rows = [dict(r) for r in conn.execute("SELECT * FROM mappings ORDER BY remote_port ASC").fetchall()]
            conn.close()
            for r in rows:
                r["live"] = live["proxies"].get(r["name"])
            return self._json(
                200,
                {
                    "authed": True,
                    "frps_ok": live["frps_ok"],
                    "server": {
                        "server_addr": cfg["server_addr"],
                        "bind_port": cfg["bind_port"],
                        "frp_token": cfg["frp_token"],
                    },
                    "mappings": rows,
                },
            )

        self._json(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        cfg = self._cfg()
        if path == "/api/login":
            data = self._read_json()
            if hmac.compare_digest(str(data.get("password", "")), str(cfg["web_password"])):
                tok = sign_session(cfg["secret_key"])
                return self._json(
                    200,
                    {"ok": True},
                    [("Set-Cookie", f"frp_mgr_auth={tok}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000")],
                )
            return self._json(401, {"ok": False, "error": "管理密码错误"})

        if path == "/api/logout":
            return self._json(
                200,
                {"ok": True},
                [("Set-Cookie", "frp_mgr_auth=; Path=/; HttpOnly; Max-Age=0")],
            )

        if not self._is_authed(cfg):
            return self._json(401, {"ok": False, "error": "未登录"})

        if path == "/api/mappings":
            data = self._read_json()
            name = (data.get("name") or "").strip()
            node = (data.get("node") or "node1").strip()
            local_ip = (data.get("local_ip") or "127.0.0.1").strip()
            local_port = int(data.get("local_port") or 0)
            remote_port = int(data.get("remote_port") or 0)
            if not name or not (1 <= local_port <= 65535) or not (1 <= remote_port <= 65535):
                return self._json(400, {"ok": False, "error": "名称、本地端口或公网端口不合法"})
            conn = get_db()
            try:
                dup_local = conn.execute(
                    "SELECT name FROM mappings WHERE node=? AND local_ip=? AND local_port=?",
                    (node, local_ip, local_port),
                ).fetchone()
                if dup_local:
                    return self._json(400, {"ok": False, "error": f"节点 {node} 的本地端口 {local_port} 已被「{dup_local['name']}」占用"})
                dup_remote = conn.execute(
                    "SELECT name, node FROM mappings WHERE remote_port=?",
                    (remote_port,),
                ).fetchone()
                if dup_remote:
                    return self._json(400, {"ok": False, "error": f"服务器公网端口 {remote_port} 已被「{dup_remote['name']}」(节点 {dup_remote['node']}) 占用"})
                conn.execute(
                    "INSERT INTO mappings (name, node, proto, local_ip, local_port, remote_port, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        name,
                        node,
                        (data.get("proto") or "tcp").strip().lower(),
                        local_ip,
                        local_port,
                        remote_port,
                        (data.get("note") or "").strip(),
                        int(time.time()),
                    ),
                )
                conn.commit()
            except sqlite3.IntegrityError as e:
                return self._json(400, {"ok": False, "error": f"隧道名称「{name}」已存在 ({e})"})
            finally:
                conn.close()
            return self._json(200, {"ok": True})

        self._json(404, {"ok": False, "error": "not found"})

    def do_PUT(self):
        path = urlparse(self.path).path
        cfg = self._cfg()
        if not self._is_authed(cfg):
            return self._json(401, {"ok": False, "error": "未登录"})
        if path.startswith("/api/mappings/"):
            mid = int(path.rsplit("/", 1)[-1])
            data = self._read_json()
            name = (data.get("name") or "").strip()
            node = (data.get("node") or "node1").strip()
            local_ip = (data.get("local_ip") or "127.0.0.1").strip()
            local_port = int(data.get("local_port") or 0)
            remote_port = int(data.get("remote_port") or 0)
            if not name or not (1 <= local_port <= 65535) or not (1 <= remote_port <= 65535):
                return self._json(400, {"ok": False, "error": "名称、本地端口或公网端口不合法"})
            conn = get_db()
            try:
                dup_local = conn.execute(
                    "SELECT name FROM mappings WHERE node=? AND local_ip=? AND local_port=? AND id!=?",
                    (node, local_ip, local_port, mid),
                ).fetchone()
                if dup_local:
                    return self._json(400, {"ok": False, "error": f"节点 {node} 的本地端口 {local_port} 已被「{dup_local['name']}」占用"})
                dup_remote = conn.execute(
                    "SELECT name, node FROM mappings WHERE remote_port=? AND id!=?",
                    (remote_port, mid),
                ).fetchone()
                if dup_remote:
                    return self._json(400, {"ok": False, "error": f"服务器公网端口 {remote_port} 已被「{dup_remote['name']}」(节点 {dup_remote['node']}) 占用"})
                conn.execute(
                    "UPDATE mappings SET name=?, node=?, proto=?, local_ip=?, local_port=?, remote_port=?, note=? WHERE id=?",
                    (
                        name,
                        node,
                        (data.get("proto") or "tcp").strip().lower(),
                        local_ip,
                        local_port,
                        remote_port,
                        (data.get("note") or "").strip(),
                        mid,
                    ),
                )
                conn.commit()
            except sqlite3.IntegrityError as e:
                return self._json(400, {"ok": False, "error": f"隧道名称「{name}」冲突 ({e})"})
            finally:
                conn.close()
            return self._json(200, {"ok": True})
        self._json(404, {"ok": False, "error": "not found"})

    def do_DELETE(self):
        path = urlparse(self.path).path
        cfg = self._cfg()
        if not self._is_authed(cfg):
            return self._json(401, {"ok": False, "error": "未登录"})
        if path.startswith("/api/mappings/"):
            mid = int(path.rsplit("/", 1)[-1])
            conn = get_db()
            conn.execute("DELETE FROM mappings WHERE id=?", (mid,))
            conn.commit()
            conn.close()
            return self._json(200, {"ok": True})
        self._json(404, {"ok": False, "error": "not found"})


if __name__ == "__main__":
    init_db()
    cfg = load_config()
    srv = ThreadingHTTPServer(("0.0.0.0", int(cfg.get("web_port", 7500))), Handler)
    print(f"frp-manager listening on 0.0.0.0:{cfg.get('web_port', 7500)}", flush=True)
    srv.serve_forever()
