<p align="center">
  <img src="docs/assets/icon.svg" width="96" height="96" alt="MiHome AutoPilot Icon" />
</p>

<h1 align="center">MiHome AutoPilot</h1>

<p align="center">
  <strong>说人话就能编排小米智能家居</strong><br/>
  <sub>米家 App 云端 × 中枢网关本地极客版，双边自动编译、校验与排错</sub>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12+"/>
  <img src="https://img.shields.io/badge/FastAPI-0.115%2B-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI"/>
  <img src="https://img.shields.io/badge/Docker-Ready-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker"/>
  <img src="https://img.shields.io/badge/License-MIT-green?style=flat-square" alt="License MIT"/>
</p>

> 本仓库 fork 自 [littlepawn/mihome-autopilot](https://github.com/littlepawn/mihome-autopilot)，
> 在其基础上新增「流程向导」填表式创建与 macOS 现场调试支持（scripts/start-mac.command + docs/MAC_GUIDE.md）。

---

<p align="center">
  <img src="docs/screenshots/overview.png" alt="概览页" width="100%"/>
</p>

## 核心特性

- **高层蓝图 + 确定性编译**：AI 只生成结构化规则，由编译器产出合规的中枢节点图或米家云端场景（含 TCA 触发/动作匹配、范围阈值、多动作排序）。
- **双边自动协同**：支持纯中枢本地（`gateway_only`）、纯米家云端（`mihome_only`）以及跨端联动（`dual_bridged`，自动分配中枢虚拟事件打通本地与云端）。
- **MIoT Spec 静态校验与安全护栏**：拦截只读属性误写、非法算子、悬空端口；`[AP]` / `自动托管` 前缀隔离既有规则，写前自动快照、支持一键回滚与原子补偿。
- **双栏智能日志 + 对话排错**：同屏查看米家 App 真实执行日志（`/app/scene/history`）与中枢网关结构化日志；在「问 AI」中可直接查状态、查日志，也可直接对话创建中枢或米家自动化（需点击卡片确认后才落库）。

## 功能页面

| 页面 | 说明 |
|---|---|
| **概览** | 全屋自动化健康结论、设备/规则统计与快捷入口 |
| **自动化** | 统一查看中枢本地与米家云端规则（中文可读详情），托管规则支持启停、回滚、删除 |
| **问 AI** | 对话式排错与创建自动化（支持截图、查设备/TCA/日志、生成待确认卡片） |
| **新建自动化** | AI 自然语言生成，或免 AI 可视化自由编排 |
| **流程向导** | 填表式快速创建常用自动化：灯光场景、离家/回家、按键控制窗帘、传感器联动、定时、空调（VRF）、门窗联动（面向集成商上门调试） |
| **设备与网关** | 米家扫码登录、自动接管中枢网关、家庭画像扫描与校准 |
| **中枢变量** | 查看中枢全局/局部变量及引用关系 |
| **健康检查** | 异常自动化、离线设备、已学习规则与优化提案 |
| **智能日志** | 米家 App 侧与中枢网关侧双栏日志对照，支持失败筛选、折叠去重与 72h 历史补齐 |
| **系统设置** | AI 协议与模型（支持本地代理免 Key）、MCP 开关、备份与清理策略 |

## 快速开始

### Docker Compose（推荐）

```bash
git clone https://github.com/122566/mihome-autopilot.git
cd mihome-autopilot
docker compose up -d --build
```

> Linux 建议在 `docker-compose.yml` 中启用 `network_mode: host` 以直连局域网中枢网关（80 端口）。打开 `http://localhost:8788`。

### 本地 Python 3.12+

```bash
git clone https://github.com/122566/mihome-autopilot.git
cd mihome-autopilot
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8788
```

### macOS 现场调试（集成商带 Mac 上门）

```bash
git clone https://github.com/122566/mihome-autopilot.git
cd mihome-autopilot
chmod +x scripts/start-mac.command
./scripts/start-mac.command 客户名   # 每个客户一个独立档案，双击也能启动
```

> Mac 上不要用 Docker：容器在虚拟机里，访问不到客户家的 192.168.x 局域网中枢网关。
> 完整的上门流程、多客户档案管理与排错见 [macOS 现场调试指南](docs/MAC_GUIDE.md)。

### 三步上手

1. **连接**：打开「设备与网关」→ 米家 App 扫码登录，自动取码并接管中枢网关、扫描设备。
2. **创建**：在「流程向导」选模板填表（灯光模式、离家回家、按键控窗帘等），或在「新建自动化 / 问 AI」用大白话描述需求，确认中文预览与校验结果后部署。
3. **排错**：在「智能日志」对照米家云端与中枢执行记录，或在「问 AI」直接追问故障原因。

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `AUTOPILOT_PORT` | `8788` | 监听端口 |
| `AUTOPILOT_TOKEN` | 空 | 访问口令（非本机独占场景**务必设置**，主界面与 MCP 共用） |
| `AUTOPILOT_DATA_DIR` | `./data` | SQLite、配置与备份持久化目录 |
| `PUID` / `PGID` | `1000` | 容器运行 UID/GID |

> AI 为可选项；使用 `localhost` / `127.0.0.1` / `host.docker.internal` 本地代理时允许留空 API Key。

## MCP 服务

在「系统设置 → MCP 服务」开启后，可让 Claude Desktop、Cursor 等外部 AI 客户端接入（默认只读 + 仅生成待确认方案，写操作需显式授权）：

```json
{
  "mcpServers": {
    "mihome-autopilot": {
      "type": "http",
      "url": "http://你的IP:8788/mcp",
      "headers": { "Authorization": "Bearer <你的 AUTOPILOT_TOKEN>" }
    }
  }
}
```

## 文档与安全

- [用户使用手册](docs/USER_GUIDE.md) · [系统架构说明](docs/ARCHITECTURE.md) · [设备实测档案](docs/DEVICE_FACTS.md) · [macOS 现场调试指南](docs/MAC_GUIDE.md)
- 米家凭证与 AI Key 仅存本地 `data/`，不上传第三方；本工具仅修改自己创建的托管规则，绝不改动用户既有自动化。

## 免责声明

本项目为个人开源工具，与小米 / 米家官方无关联。使用自动化控制真实家电前请核对预览与校验结果，并自行承担使用风险。
