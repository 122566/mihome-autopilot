<p align="center">
  <img src="docs/assets/icon.svg" width="112" height="112" alt="MiHome AutoPilot Icon" />
</p>

<h1 align="center">MiHome AutoPilot</h1>

<p align="center">
  <strong>不写节点图，也能让小米智能家居按你想要的方式自动运行</strong><br/>
  <sub>米家 App 云端 × 中枢网关本地极客版，双边自动编排</sub>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12+"/>
  <img src="https://img.shields.io/badge/FastAPI-0.115%2B-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI"/>
  <img src="https://img.shields.io/badge/Docker-Ready-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker"/>
  <img src="https://img.shields.io/badge/License-MIT-green?style=flat-square" alt="License MIT"/>
</p>

---

## 界面

<table>
<tr>
<td width="50%"><img src="docs/screenshots/dashboard.png" alt="概览页"/><br/><sub><b>概览</b>：一句话告诉你现在家里自动化怎么样</sub></td>
<td width="50%"><img src="docs/screenshots/ai-chat.png" alt="问 AI"/><br/><sub><b>问 AI</b>：用大白话排错，它会翻真实日志定位到具体是哪条规则</sub></td>
</tr>
</table>

> 截图使用虚构的演示数据（设备名、账号、IP 均为示例），不含任何真实家庭信息。

---

## 它解决什么问题

中枢网关极客版能力很强，但**节点图不是给普通住户用的**：一张图 20 多个节点、端口接错就静默不工作、
延时单位是毫秒、设备属性号要去 spec 里查。结果就是「买了网关，但自动化还是那几条最土的」。

MiHome AutoPilot 的做法是：**你只需要说人话，剩下的交给确定性编译器。**

| 痛点 | 手工配 / 让 AI 直接生成节点图 | 本项目 |
|---|---|---|
| **节点图门槛高** | 20+ 节点、端口易错接、`statusLast` 毫秒坑 | AI 只填空**高层蓝图**，由编译器生成合规节点图 |
| **容易写坏设备** | LLM 猜 `siid/piid`，把只读属性当控制下发 | **MIoT Spec 校验**：只读属性、非法枚举、悬空端口一律拦下 |
| **云端与本地割裂** | 手机围栏/小爱播报在云端，人在传感在中枢，要手工配两套 | 自动分配 `ap:*` **虚拟事件总线**（或米极桥）打通两边 |
| **怕改坏原有规则** | 脚本误删/覆盖你自己建的自动化 | `[AP]` 托管前缀隔离 + 改前快照 + 一键回滚 |
| **出问题查不出来** | 日志几万行，不知道哪条规则在捣乱 | 「问 AI」直接定位到具体规则和时刻 |

---

## 八个页面，一条主线

| 页面 | 做什么 |
|---|---|
| **概览** | 一句话结论（一切正常 / 有几点看一下 / 建议尽快处理）+ 两个入口：新建自动化、哪里不对劲 |
| **自动化** | 全部规则（中枢本地 / 米家云端 / 碰碰贴 / 手动场景分色标记），可启停、回滚、删除 |
| **问 AI** | 对话式排错。能查设备、状态、日志、变量，**支持上传/粘贴截图** |
| **新建自动化** | 两种方式：AI 说人话生成，或可视化自由编排（下拉选设备、选动作，不用填属性号） |
| **设备与网关** | 扫码登录、连接中枢、扫描家庭画像、设备角色校准 |
| **中枢变量** | 查看/编辑网关全局变量（跨规则共享状态用） |
| **健康检查** | 先给结论再给证据：需要你处理的事、设备情况、我家的规矩、技术细节（折叠） |
| **系统设置** | AI 模型、访问口令、数据保留策略、备份管理 |

---

## 快速开始

### Docker Compose（推荐）

> 需要 `network_mode: host`，容器才能直接访问局域网内的中枢网关（80 端口）。

```bash
git clone https://github.com/littlepawn/mihome-autopilot.git
cd mihome-autopilot
docker compose up -d --build
```

打开 `http://localhost:8788`。

### 本地 Python 3.12+

```bash
git clone https://github.com/littlepawn/mihome-autopilot.git
cd mihome-autopilot
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8788
```

---

## 三步上手

1. **连上**：在「设备与网关」点「获取二维码」→ 手机米家 App 扫码 → 选中枢网关 → 扫描家庭画像。
2. **建规则**：在「新建自动化」说一句人话，比如
   「晚上客厅有人但光线暗的时候开顶灯和灯带，两个传感器都无人 5 分钟后关灯」。
   看中文预览和校验结果，没问题就部署。
3. **有事就问**：觉得不对就打开「问 AI」说「客厅灯昨晚自己亮了」，
   它会翻日志告诉你具体是哪条规则、几点几分、为什么触发。

详细图文步骤见 [小白保姆级用户手册](docs/USER_GUIDE.md)。

---

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `AUTOPILOT_PORT` | `8788` | 监听端口 |
| **`AUTOPILOT_TOKEN`** | 空（不鉴权） | **设了之后所有 `/api` 都需要口令**。<br/>浏览器首次会遇到提示框，输入后记住；也可用 `?k=口令` 直接进入。<br/>**只要服务不只在自己电脑上用，就一定要设。** |
| `AUTOPILOT_DATA_DIR` | `./data` | 数据目录（SQLite、spec 缓存、日志） |
| `PUID` / `PGID` | `1000` | 容器内运行用户，用于修正挂载卷属主 |

AI 能力可选。不配也能用可视化编排，配了才有自然语言生成与「问 AI」。

---

## 安全说明

- **访问口令**：`AUTOPILOT_TOKEN` 一旦设置，静态页面照常打开，但所有接口都要求凭证。
  没设时服务对局域网完全开放 —— 同一个 Wi-Fi 下任何人都能控制你家设备。
- **托管隔离**：只动带 `[AP]` 前缀的规则，你手建的（米家里原本就有的）一律不碰。
- **改前快照**：更新/启停/删除前都会写快照，可一键回滚。
- **并发保护**：写入前比对节点指纹，如果你在极客版后台改过同一条规则，
  写入会被拒绝而不是覆盖你的改动。
- **备份保留**：每个规则至少保留最新 20 份，只删「超过 90 天且超量」的。

---

## 目录结构

```text
mihome-autopilot/
├── app/
│   ├── central_link/        # 中枢网关本地协议（ECJPAKE + AES-GCM + deflate）
│   ├── static/              # 零构建前端（浅色 / 深色 / 跟随系统）
│   ├── xiaomi_cloud.py      # 米家扫码登录与带护栏的读写客户端
│   ├── gateway.py           # 中枢连接管理、断线自动重连、备份复核
│   ├── home_profile.py      # 家庭设备画像与歧义校准
│   ├── bridge.py            # 虚拟事件总线与米极桥分配
│   ├── blueprint.py         # 高层蓝图 DSL、落点规划、可行性检查
│   ├── compiler.py          # 确定性双边编译器
│   ├── validator.py         # MIoT Spec + 设备实情 + 端口冲突校验
│   ├── capabilities.py      # 设备角色 → 人类语言能力（可视化编排用）
│   ├── device_facts.py      # 型号级踩坑登记表
│   ├── spec.py              # MIoT spec 抓取与缓存
│   ├── evolution.py         # 健康检查与提案
│   ├── learning.py          # 从用户实际行为里学习
│   ├── planner.py           # AI 规划与原子部署 / 回滚
│   ├── chat.py              # 聊天编排（独立任务 + SSE 订阅 + 防空转）
│   ├── chat_ai.py           # 流式 AI 客户端（墙钟超时 / 空流重试）
│   ├── chat_tools.py        # LLM 工具集（只读全开，写操作只出确认卡）
│   └── main.py              # FastAPI 入口
├── knowledge/core/          # 极客版协议、节点辞典与排错硬知识
├── docs/
│   ├── USER_GUIDE.md        # 小白用户手册
│   ├── DEVICE_FACTS.md      # 设备实情与踩坑映射表
│   ├── ARCHITECTURE.md      # 架构与安全设计
│   └── screenshots/         # 界面截图（演示数据）
└── tests/                   # 48 个用例
```

---

## 已知限制（诚实版）

- **「误关反例」检测做不了**：网关日志只记规则执行，不记用户手动操作。要做需要云端属性变更历史，目前没有。
- **设备 spec 缓存可能不全**：首次扫描后建议跑一次补全（见 `knowledge/core/07-miot-spec.md`），
  缺 `access` 信息时校验会降级为提醒而不是拦截。
- **米家云端接口非官方**：基于社区协议研究实现，官方调整后可能失效。
- **碰碰贴（NFC）只在米家里建**：本项目能识别并列出，但不能替你在米家 App 里创建 NFC 贴纸。

---

## 文档

- [小白保姆级用户手册](docs/USER_GUIDE.md)
- [设备实情与踩坑映射表](docs/DEVICE_FACTS.md)
- [系统架构与安全设计](docs/ARCHITECTURE.md)
- [极客版协议与排错硬知识](knowledge/core/01-protocol.md)

---

## 免责声明

1. 本项目与小米公司无任何关联。米家云端接口基于公开社区协议研究实现，存在随官方调整而失效的风险。
2. 内置写前限流、`[AP]` 前缀隔离与改前备份，但仍建议新规则先「停用观察」，确认符合预期后再长期启用。
3. 遵循 [MIT License](LICENSE)。**不要把未加访问口令的控制台暴露到公网。**
