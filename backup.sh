#!/usr/bin/env bash
# 每日 23:00 自动备份 FRP 配置与映射数据库到私有 Git 仓库
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "[backup] 当前目录尚未初始化 git 仓库，跳过备份。" >&2
  exit 0
fi

if ! git remote get-url origin >/dev/null 2>&1; then
  echo "[backup] 尚未配置 git remote origin，跳过远端推送。" >&2
  exit 0
fi

if [ -f "$APP_DIR/data/mappings.db" ] && command -v python3 >/dev/null 2>&1; then
  python3 -c '
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
c.execute("PRAGMA wal_checkpoint(TRUNCATE);")
c.close()
' "$APP_DIR/data/mappings.db" >/dev/null 2>&1 || true
fi

git add -f config.json frps.toml data/mappings.db 2>/dev/null || true
git add -A install.sh backup.sh app.py README.md .gitignore 2>/dev/null || true

if git diff --cached --quiet; then
  echo "[backup] $(date '+%F %T') 无配置变更，跳过提交。"
  exit 0
fi

git commit -m "backup: $(date '+%F %T')"
git push origin HEAD
echo "[backup] $(date '+%F %T') 已推送到私有仓库。"
