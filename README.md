<p align="center">
  <img src="docs/assets/icon.svg" width="112" height="112" alt="MiHome AutoPilot Icon" />
</p>

<h1 align="center">MiHome AutoPilot</h1>

<p align="center">
  <strong>面向普通家庭的小米智能家居双边自动化助手：米家 App 云端 × 中枢网关本地极客版</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12+"/>
  <img src="https://img.shields.io/badge/FastAPI-0.115%2B-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI"/>
  <img src="https://img.shields.io/badge/Docker-Ready-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker"/>
  <img src="https://img.shields.io/badge/License-MIT-green?style=flat-square" alt="License MIT"/>
</p>

---

**MiHome AutoPilot** 让普通用户在米家绑定中枢网关后，只需扫码登录一次，即可通过**自然语言或快捷模板**在后台自动生成：
1. **中枢网关本地自动化**（高可靠延时、状态机、断网可用）
2. **米家 App 云端自动化**（手机地理围栏、小爱音箱播报、App 推送）
3. **双边协同联动**（通过中枢虚拟事件总线或可选米极桥通道自动桥接）

并在运行过程中持续从日志与反馈中学习各家户型与设备习性，自动发现误关反例并推送一键优化提案。

---

## 为什么做这个项目？

| 痛点 | 传统手工配置 / 裸 AI 生成 | MiHome AutoPilot 的做法 |
|---|---|---|
| **极客版门槛高** | 节点图包含 20+ 节点、端口易错接、`statusLast` 毫秒单位坑多 | AI 只填**高层蓝图 DSL**，由确定性编译器生成合规图 |
| **容易误写坏设备** | LLM 直接生成 `siid/piid` 容易把只读属性写进控制节点 | 内置 **MIoT Spec 静态校验器**，写入前拦截非法与只读属性 |
| **云端与本地割裂** | 手机围栏/小爱播报在云端，人在防误关在中枢，手动配很繁琐 | 自动分配 `ap:<slug>:c2g/g2c` **虚拟事件总线**（或米极桥）打通双边 |
| **千人千面户型差异** | 不同家庭墙开接线、传感器安装位置完全不同 | 扫描后生成**设备歧义校准**卡片，一次点选永久记住 |
| **怕改坏原有规则** | 自动脚本误删或覆盖用户手建的米家自动化 | 强制 **`[AP]` 托管前缀隔离 + 改前快照 + 一键回滚** |

---

## 系统架构

```mermaid
flowchart LR
    User["小白用户 / Web 控制台"] --> Planner["AI 规划 / 快捷模板"]
    Planner --> Compiler["蓝图确定性编译器 (8类模板)"]
    Compiler --> Validator["MIoT Spec & 暗坑静态校验器"]
    Validator -->|中枢本地| GW["CentralLink 本地加密直连 (ECJPAKE + AES-GCM)"]
    Validator -->|米家云端| Cloud["米家云端 RC4-1024 API (带 [AP] 前缀隔离)"]
    GW <-->|虚拟事件总线 / 米极桥| Cloud
    GW -->|日志 & 反例采样| Evo["三层自进化引擎 (L1事实 / L2提案 / L3规则)"]
    Evo --> Planner
```

---

## 核心特性

- **扫码即连**：米家 App 扫码登录，自动发现家庭、中枢网关与 6 位动态连接码，无需手动抓包。
- **双模式创建**：支持 **AI 自然语言规划**（带歧义澄清问答），也支持 **免 AI 快捷模板表单**（零 API 成本可用）。
- **双边原子部署**：支持 `gateway_only`、`mihome_only` 与 `dual_bridged` 自动落点决策；双边部署第二步失败时自动回滚第一步。
- **三层自进化闭环**：
  - **L1 设备实测事实**：自动统计 `-205006` 下发超时率，对不稳定设备自动注入 `delay + deviceGet` 复核。
  - **L2 自动验效与反例发现**：识别「自动关灯后短时间内人工重新开灯」的误关反例，生成一键调优提案。
  - **L3 作用域规则沉淀**：按 `global / room / model` 作用域保存偏好与 Guard 下限，防止不同房间互相误伤。

---

## 聊天助手（问 AI）

除了表单和 AI 规划，「问 AI」页提供了完整的对话式排错：

- **能查真实数据**：设备清单、实时状态、全屋自动化、运行日志、中枢变量
- **会定位断点**：把 2MB 的网关日志在服务端聚合成「哪个节点执行过几次、哪里断了」，
  AI 读的是结论不是原始行
- **改动必须二次确认**：任何创建/启停都只生成一张待确认卡片，你点了才落库。
  用户手建的自动化（不带 `[AP]` 前缀）AI 一律不能碰
- **不会聊着没反馈**：生成跑在服务端独立任务里，SSE 只是订阅者。
  断网/切后台/关页面都不会丢结果，重连后自动接上；轮次用尽会强制收口给结论

## 设备实情与踩坑映射表

这是本项目最值钱的部分：把型号级的真实踩坑固化成**可执行的规则**，而不是散落在文档里。

MIoT 官方 spec 只告诉你「属性存在、可读写、枚举有哪些」，它不会告诉你：
「这台空调根本不往中枢上报属性」「这个字段单位是分钟不是秒」
「这个 8 键开关的按键 4 在 siid12 而不是 siid5」。

这些结论来自 9 天 / 23 万行真实网关日志的实测，已整理进
[`docs/DEVICE_FACTS.md`](docs/DEVICE_FACTS.md)，代码里是
[`app/device_facts.py`](app/device_facts.py)。

它的作用贯穿全局：

| 位置 | 效果 |
|---|---|
| 校验器 | 拿「不上报的设备」当触发源 → 直接拒绝部署 |
| AI 规划 & 聊天 | 只注入**你家真实拥有**的型号的注意事项，AI 不再凭 spec 瞎猜属性号 |
| 前端预览 | 把「分钟档枚举被当秒数用」这类问题翻成人话警告 |

举例：你家里有台空调，全屋 7 个 `deviceInput` 挂在它上面，7 天零产出 ——
因为这台型号根本不推属性变化。以前这种问题要查日志查到吐血，现在是部署前就被拦下。

## 快速开始

### 方式一：Docker Compose（推荐）

> 需使用 `network_mode: host`，以便容器直接访问局域网内的中枢网关（80 端口）。

```bash
git clone https://github.com/kanshan/mihome-autopilot.git
cd mihome-autopilot
docker compose up -d --build
```

浏览器打开 `http://localhost:8788`。

### 方式二：本地 Python 3.12+ 运行

```bash
git clone https://github.com/kanshan/mihome-autopilot.git
cd mihome-autopilot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8788
```

浏览器打开 `http://127.0.0.1:8788`。

---

## 三步上手

1. **快速引导**：在「1. 快速引导」点击获取二维码，用手机米家 App 扫码 → 选择中枢网关并连接 → 点击「扫描家庭设备画像」→ 回答几道设备校准问题。
2. **创建自动化**：在「2. 创建自动化」用一句话描述需求（或选模板表单），查看中文人话预览与 Spec 校验结果后点击部署。
3. **管理与进化**：在「3. 双边管理」随时启停、回滚或删除托管规则；在「4. 学习与进化」查看设备健康度与一键采纳调优提案。

详细图文步骤请参阅 **[小白保姆级用户手册](docs/USER_GUIDE.md)**。

---

## 目录结构

```text
mihome-autopilot/
├── app/
│   ├── central_link/        # 中枢网关本地协议 (ECJPAKE + AES-GCM + deflate)
│   ├── static/              # 零构建前端控制台 (浅色/深色/跟随系统)
│   ├── xiaomi_cloud.py      # 米家云端扫码登录与带护栏的读写客户端
│   ├── gateway.py           # 中枢网关连接管理与备份复核闭环
│   ├── home_profile.py      # 家庭设备画像与歧义校准引擎
│   ├── bridge.py            # 虚拟事件总线与米极桥通道分配器
│   ├── blueprint.py         # 8 类高层蓝图 DSL 与落点规划器
│   ├── compiler.py          # 确定性双边编译器
│   ├── validator.py         # MIoT Spec 与暗坑静态校验器
│   ├── evolution.py         # L1/L2/L3 三层自进化引擎
│   ├── planner.py           # AI 规划与双边原子部署
│   ├── chat.py              # 聊天编排（独立任务 + SSE 订阅 + 防空转兜底）
│   ├── chat_ai.py           # 流式 AI 客户端（墙钟超时 / 空流重试 / 原生 tool_calls）
│   ├── chat_tools.py        # LLM 工具集（只读全开，写操作只生成待确认卡片）
│   ├── device_facts.py      # 设备实情登记表（型号级踩坑 → 可执行规则）
│   └── main.py              # FastAPI 服务入口
├── knowledge/core/          # 极客版协议、节点辞典与排错硬知识
├── docker/entrypoint.sh     # 容器入口（修挂载卷属主 + 降权运行）
├── docs/
│   ├── USER_GUIDE.md        # 面向小白的完整用户手册
│   ├── DEVICE_FACTS.md      # 设备实情与踩坑映射表
│   └── ARCHITECTURE.md      # 系统架构与安全设计文档
└── tests/                   # pytest 单元测试与端到端测试
```

---

## 文档导航

- [小白保姆级用户手册](docs/USER_GUIDE.md)
- [设备实情与踩坑映射表](docs/DEVICE_FACTS.md)
- [系统架构与协议安全设计](docs/ARCHITECTURE.md)
- [极客版协议与排错硬知识](knowledge/core/01-protocol.md)

---

## 风险提示与免责声明

1. 本项目与小米公司无任何官方关联，米家云端接口基于公开社区协议研究实现，存在随官方接口调整而失效的风险。
2. 程序内置写前限流、托管前缀 `[AP]` 隔离及改前备份机制，但仍建议初次部署新自动化时保持「停用观察」，确认符合预期后再长期启用。
3. 本项目遵循 [MIT License](LICENSE) 开源，请勿将未加访问鉴权的控制台直接暴露在公网环境。
