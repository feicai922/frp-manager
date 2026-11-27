# FRP Manager — 轻量级 FRP 内网穿透 Web 控制台

基于官方 `frps` + Python 标准库（零第三方依赖）+ **Bootstrap 5.3** 构建的极简内网穿透管理面板，支持明暗双主题、端口冲突实时校验、独立复制配置、一键导出全部映射及定时备份迁移。

---

## 界面预览

| 浅色模式 | 深色模式 |
| :---: | :---: |
| ![浅色模式](docs/light.png) | ![深色模式](docs/dark.png) |

**独立复制单条映射配置（完整 `frpc.toml` / `[[proxies]]` 片段 / 一行启动命令）：**

![独立复制配置](docs/config-modal.png)

---

## 核心特性

- **零依赖部署**：后端仅使用 Python 3 标准库 + SQLite，无需安装 Node.js / Docker / 额外 pip 包。
- **明暗双主题**：基于 Bootstrap 5.3，支持自动跟随系统主题与右上角一键切换浅色/深色模式。
- **实时状态监控**：对接 `frps` 内置 API，实时展示每条映射的在线/离线状态、当前连接数与今日流量。
- **端口冲突校验**：新增/编辑映射时，前后端同时校验「同节点本地端口」与「服务器公网端口」是否被占用。
- **独立复制 & 批量导出**：
  - 单条映射支持一键复制 **完整 `frpc.toml`** / **仅 `[[proxies]]` 片段** / **Linux 一行后台启动命令**；
  - 支持 **按节点导出** 合并配置；
  - 支持 **一键导出全部映射**（含发给 AI 批量搜索更新服务器 `frpc.toml` 的完整指令与 JSON 清单）。
- **换机自动迁移**：配合私有 Git 仓库与每日 23:00 定时备份，换新服务器后一条命令自动检测新公网 IP 并恢复全部映射。

---

## 快速安装

在全新的 Linux 服务器（Ubuntu / Debian / CentOS 等）上执行：

```bash
git clone https://github.com/feicai922/frp-manager.git /opt/frp-manager
cd /opt/frp-manager
sudo bash install.sh --password <你的管理密码>
```

> 若不传 `--password`，默认管理密码为 `admin123`（安装后可在 `/opt/frp-manager/config.json` 中修改并 `systemctl restart frp-manager`）。

### 可选参数

| 参数 | 说明 | 默认值 |
|---|---|---|
| `--ip <IP>` | 手动指定服务器公网 IP | 自动探测 |
| `--web-port <PORT>` | Web 控制台端口 | `7500` |
| `--bind-port <PORT>` | `frps` 主连接端口 | `7000` |
| `--password <PASS>` | Web 控制台登录密码 | `admin123` |

安装完成后，请确保云厂商防火墙 / 安全组已放行 `7500/tcp`、`7000/tcp` 及需要映射的公网端口段，然后浏览器访问：

```text
http://<服务器公网IP>:7500
```

---

## 换机迁移与每日自动备份（私有仓库）

> ⚠️ `config.json` 包含你的 `frp_token` 与登录密码，备份时**务必使用私有仓库（Private）**。

1. 在服务器上绑定你自己的私有 Git 仓库并执行首次备份：
   ```bash
   cd /opt/frp-manager
   git remote set-url origin <你的私有仓库地址>
   bash backup.sh
   ```
   `install.sh` 已自动注册 `frp-backup.timer`，每天 **23:00** 自动将 `config.json`、`frps.toml` 与 `data/mappings.db` 提交推送到私有仓库。

2. 以后更换新服务器时，只需从你的私有仓库拉取并运行 `install.sh`：
   ```bash
   git clone <你的私有仓库地址> /opt/frp-manager
   cd /opt/frp-manager && sudo bash install.sh
   ```
   脚本会自动检测新服务器公网 IP 并更新 `config.json` 中的 `server_addr`，同时保留原有的 `frp_token`、登录密码和全部历史映射规则。
