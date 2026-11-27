#!/usr/bin/env bash
# 一键安装 / 换机恢复脚本：
#   1. 自动检测当前服务器公网 IP（或通过 --ip <IP> 指定）
#   2. 若已有 config.json（从私有库拉取），自动把 server_addr 更新为新公网 IP；否则生成新配置
#   3. 自动下载对应架构的 frps / frpc
#   4. 生成 frps.toml 并注册 systemd 服务（frps + frp-manager）
#   5. 注册每天 23:00 定时备份到 Git（frp-backup.timer）
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FRP_VERSION="${FRP_VERSION:-0.70.1}"
WEB_PORT="${WEB_PORT:-7500}"
BIND_PORT="${BIND_PORT:-7000}"
DEFAULT_WEB_PASS="${WEB_PASSWORD:-admin123}"
MANUAL_IP=""

while [ $# -gt 0 ]; do
  case "$1" in
    --ip) MANUAL_IP="${2:-}"; shift 2 ;;
    --web-port) WEB_PORT="${2:-7500}"; shift 2 ;;
    --bind-port) BIND_PORT="${2:-7000}"; shift 2 ;;
    --password) DEFAULT_WEB_PASS="${2:-}"; shift 2 ;;
    *) echo "未知参数: $1" >&2; exit 1 ;;
  esac
done

detect_public_ip() {
  if [ -n "$MANUAL_IP" ]; then
    printf '%s' "$MANUAL_IP"
    return 0
  fi
  local ip=""
  for url in \
    "https://4.ipw.cn" \
    "http://members.3322.org/dyndns/getip" \
    "https://api.ip.sb/ip" \
    "https://ifconfig.me/ip" \
    "https://api.ipify.org"
  do
    ip=$(curl -4 -fsSL --max-time 4 "$url" 2>/dev/null | tr -d '[:space:]' || true)
    if [[ "$ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
      printf '%s' "$ip"
      return 0
    fi
  done
  return 1
}

PUBLIC_IP=$(detect_public_ip || true)
if [ -z "$PUBLIC_IP" ]; then
  echo "无法自动检测公网 IP，请使用: sudo bash install.sh --ip <服务器公网IP>" >&2
  exit 1
fi
echo "[install] 检测到当前公网 IP: $PUBLIC_IP"

mkdir -p "$APP_DIR/data"
chmod +x "$APP_DIR/backup.sh" "$APP_DIR/install.sh"

# 1. 下载 frps / frpc（如不存在）
ARCH_RAW=$(uname -m)
case "$ARCH_RAW" in
  x86_64|amd64) ARCH="amd64" ;;
  aarch64|arm64) ARCH="arm64" ;;
  *) echo "不支持的架构: $ARCH_RAW" >&2; exit 1 ;;
esac

if [ ! -x "$APP_DIR/frps" ] || [ ! -x "$APP_DIR/frpc" ]; then
  echo "[install] 下载 frp v${FRP_VERSION} (${ARCH})..."
  TMP_DIR=$(mktemp -d)
  TAR_NAME="frp_${FRP_VERSION}_linux_${ARCH}.tar.gz"
  GH_URL="https://github.com/fatedier/frp/releases/download/v${FRP_VERSION}/${TAR_NAME}"
  if ! curl -fsSL --max-time 60 "https://ghfast.top/${GH_URL}" -o "$TMP_DIR/frp.tar.gz" 2>/dev/null; then
    curl -fsSL --max-time 60 "${GH_URL}" -o "$TMP_DIR/frp.tar.gz"
  fi
  tar -xzf "$TMP_DIR/frp.tar.gz" -C "$TMP_DIR"
  cp "$TMP_DIR/frp_${FRP_VERSION}_linux_${ARCH}/frps" "$APP_DIR/frps"
  cp "$TMP_DIR/frp_${FRP_VERSION}_linux_${ARCH}/frpc" "$APP_DIR/frpc"
  chmod +x "$APP_DIR/frps" "$APP_DIR/frpc"
  rm -rf "$TMP_DIR"
fi
echo "[install] frps 版本: $("$APP_DIR/frps" -v)"

# 2. 更新或初始化 config.json + 生成 frps.toml
python3 - << PY
import json, os, secrets

app_dir = ${APP_DIR@Q}
cfg_path = os.path.join(app_dir, "config.json")
frps_path = os.path.join(app_dir, "frps.toml")

if os.path.exists(cfg_path):
    with open(cfg_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    old_ip = cfg.get("server_addr")
    cfg["server_addr"] = ${PUBLIC_IP@Q}
    cfg.setdefault("bind_port", int(${BIND_PORT@Q}))
    cfg.setdefault("web_port", int(${WEB_PORT@Q}))
    print(f"[install] 已保留原配置并更新公网 IP: {old_ip} -> {cfg['server_addr']}")
else:
    cfg = {
        "server_addr": ${PUBLIC_IP@Q},
        "bind_port": int(${BIND_PORT@Q}),
        "frp_token": secrets.token_urlsafe(24),
        "frps_api_url": "http://127.0.0.1:7501",
        "frps_api_user": "admin",
        "frps_api_pass": secrets.token_urlsafe(16),
        "web_port": int(${WEB_PORT@Q}),
        "web_password": ${DEFAULT_WEB_PASS@Q},
        "secret_key": secrets.token_hex(32),
    }
    print(f"[install] 已生成全新配置 (server_addr={cfg['server_addr']})")

with open(cfg_path, "w", encoding="utf-8") as f:
    json.dump(cfg, f, indent=2, ensure_ascii=False)
os.chmod(cfg_path, 0o600)

frps_toml = (
    f"bindPort = {cfg['bind_port']}\n"
    'auth.method = "token"\n'
    f"auth.token = \"{cfg['frp_token']}\"\n\n"
    'webServer.addr = "127.0.0.1"\n'
    'webServer.port = 7501\n'
    f"webServer.user = \"{cfg['frps_api_user']}\"\n"
    f"webServer.password = \"{cfg['frps_api_pass']}\"\n"
)
with open(frps_path, "w", encoding="utf-8") as f:
    f.write(frps_toml)
os.chmod(frps_path, 0o600)
PY

# 3. 安装 systemd 服务
cat << EOF > /etc/systemd/system/frps.service
[Unit]
Description=FRP Server (frps)
After=network.target

[Service]
Type=simple
WorkingDirectory=${APP_DIR}
ExecStart=${APP_DIR}/frps -c ${APP_DIR}/frps.toml
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

cat << EOF > /etc/systemd/system/frp-manager.service
[Unit]
Description=FRP Web Manager
After=network.target frps.service

[Service]
Type=simple
WorkingDirectory=${APP_DIR}
ExecStart=/usr/bin/python3 ${APP_DIR}/app.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

# 4. 安装每日 23:00 定时备份（systemd timer）
cat << EOF > /etc/systemd/system/frp-backup.service
[Unit]
Description=Daily FRP config backup to Git

[Service]
Type=oneshot
WorkingDirectory=${APP_DIR}
ExecStart=/bin/bash ${APP_DIR}/backup.sh
EOF

cat << EOF > /etc/systemd/system/frp-backup.timer
[Unit]
Description=Run FRP backup daily at 23:00

[Timer]
OnCalendar=*-*-* 23:00:00
Persistent=true

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable --now frps frp-manager frp-backup.timer
systemctl restart frps frp-manager

echo
echo "=== 安装完成 ==="
echo "Web 控制台: http://${PUBLIC_IP}:${WEB_PORT}"
echo "FRP 服务端口: ${PUBLIC_IP}:${BIND_PORT}"
echo "定时备份: 每天 23:00 (systemctl status frp-backup.timer)"
echo "请确保云厂商防火墙/安全组已放行 ${WEB_PORT}/tcp, ${BIND_PORT}/tcp 及映射端口段。"
