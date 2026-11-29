"""设备实情登记表（Device Facts Registry）：把型号级的真实踩坑固化成可执行的规则。

# 为什么需要这张表

MIoT 官方 spec 只告诉你「这个属性存在、可读可写、枚举值有哪些」，
但它 **不会** 告诉你：

- 领普 ES5 的 `p1082`（无人持续时长）是**枚举分钟档**，不是秒数，不能写 `> 600`
- 小米人体传感器 `bmgl01` 的 `p1` 是**光照枚举**(1=弱/2=强)，不是 lux 数值
- `bmgl01` 的 `p2`(无移动时长) 用 `include[2]` 是**合法写法**，不是类型错配
- 书房空调 `xiaomi.aircondition.mt1` 挂在全屋 7 个 deviceInput 上，**7 天零产出**
  （这台设备根本不往中枢推属性变化事件）
- `deviceGet` 读到 `0` 不等于「条件不成立」——0 可能是合法的枚举值
- `-10001 Ping timeout` 不是网关不稳，而是自动化在对**已失联设备**做 deviceGet

这些全部来自 xgg 项目 9 天 / 23 万行日志的实测。它们是「型号级」知识，
换一台同型号设备同样成立，所以做成数据表比散落在提示词里可靠得多。

# 三个层次

1. `DEVICE_FACTS`       —— 型号级硬事实（属性号、枚举语义、上报特性）
2. `KNOWN_PITFALLS`     —— 跨型号的通用暗坑（每条都带「怎么判、怎么修」）
3. `check_plan()`       —— 把上两层套到一条待部署的自动化上，产出「会误判什么」

`check_plan()` 的输出会同时喂给：
- 校验器（硬错误 → 阻止部署）
- 聊天 AI（软提醒 → 让它解释给用户听）
- 前端预览（人话警告）
"""
from __future__ import annotations

import re
from typing import Any

# ============================================================ 一、型号级硬事实
#
# 每条的 key 是 model 的**前缀匹配**（越具体的写越前面）。
# 字段说明：
#   role            这个型号在家庭里通常扮演什么角色
#   props           属性号 -> (中文名, 类型, 单位/枚举说明)
#   unreported      True 表示「不向中枢上报属性变化」（写了 deviceInput 也永远不触发）
#   battery         True 表示电池类设备，长期离线是常态，不能当故障
#   notes           踩坑点（会原样给 AI 看）
DEVICE_FACTS: dict[str, dict[str, Any]] = {
    # ---------------- 人在/存在传感器 ----------------
    "linp.sensor_occupy.es5": {
        "role": "presence",
        "label": "领普人在传感器 ES5",
        "props": {
            "2.1078": ("有人无人", "bool", "0=无人 1..255=有人"),
            "2.1081": ("有人持续时长", "enum_min", "枚举分钟档：1/2/3/5/10/15/20/30/45/60/90/120"),
            "2.1082": ("无人持续时长", "enum_min", "枚举分钟档，不是秒！不能写 >600"),
            "2.5": ("无人判定时长", "number", ""),
            "2.1005": ("光照度", "number_lux", ""),
        },
        "notes": [
            "p1082（无人持续时长）是【枚举分钟档】，只能取 1/2/3/5/10/15/20/30/45/60/90/120；"
            "写成 >600 这种秒数比较永远不成立。要表达「无人满 10 分钟」应选档位 10。",
            "p1078 布尔属性用 '=' 或 include[0] 都能正常出 true/false。",
            "与小米人体传感器（p1024 秒数）混用做 logicAnd 是「双重无人确认」，"
            "毫米波判档位 + 红外判秒数，不要当成重复配置删掉。",
        ],
    },
    "linp.sensor_occupy.hb01": {
        "role": "presence",
        "label": "领普人在传感器 HB01",
        "props": {
            "2.1078": ("有人无人", "bool", "0=无人"),
        },
        "notes": ["与 ES 系列同源语义，p1078 是有人无人布尔位。"],
    },
    "linp.sensor_occupy": {
        "role": "presence",
        "label": "领普人在传感器（ES 系列）",
        "props": {
            "2.1078": ("有人无人", "bool", "0=无人 1..255=有人"),
            "2.1079": ("无人持续时长", "number", "秒数"),
            "2.1080": ("有人持续时长", "number", "秒数"),
            "2.1005": ("光照度", "number_lux", ""),
        },
        "notes": [
            "⚠️ 领普人在传感器**没有** siid=2/piid=1。默认按 2.1 生成的触发条件"
            "会被 spec 校验拦下（siid=2 不存在 piid=1）。必须用 2.1078。",
        ],
    },
    "izq.sensor_occupy": {
        "role": "presence",
        "label": "子擎存在传感器 Loong",
        "props": {"2.1078": ("有人无人", "bool", "0=无人")},
        "notes": ["子擎的有人无人也在 p1078。"],
    },
    "ainice.sensor_occupy": {
        "role": "presence",
        "label": "AInice 电子围栏存在传感器",
        "props": {},
        "notes": [
            "名称叫「电子围栏」但实际常被用作**离家判定**而不是位置传感。"
            "用它当「房间内有人」的判据不等价 —— 人在房间里也可能被判离家。",
            "围栏的成员槽位属性（s8/s9 p1）在网关侧**根本不上报**，"
            "include[0] 和 =0 都只出 null，换 operator 也无效。",
        ],
    },
    # ---------------- 红外人体传感器 ----------------
    "lumi.motion.bmgl01": {
        "role": "motion",
        "label": "小米人体传感器（bmgl01）",
        "props": {
            "2.1": ("光照度", "enum", "1=弱 2=强 —— 这是枚举，不是 lux 数值！不能写 >50"),
            "2.2": ("无移动时长", "enum_min", "value-list 只有 {2:'2~5分钟无人移动', 5:'5分钟以上无人移动'}"),
        },
        "notes": [
            "p1 是**光照枚举**(1=弱/2=强)，不是 lux。拿它写 '>50' 永远不成立。",
            "p2 用 include[2] 是**合法写法**（枚举选择），不要误判为类型错配去改。"
            "但它只在档位**变化那一刻**上报，是脉冲而非持续状态。",
            "同一属性的 deviceInput：operator='=' / include 在枚举属性上可能输出 null，"
            "而 '>=' 数值比较能出 true/false。判据优先用数值比较 + condition 守卫。",
        ],
    },
    "xiaomi.motion.pir1": {
        "role": "motion",
        "label": "小米人体传感器 2S",
        "props": {
            "2.1024": ("无移动持续时长", "number_sec", "单位秒，value-range [120,1800,60]，只能取 120 的整数倍"),
            "2.1005": ("光照度", "number_lux", "range [0,1000,0.1]"),
        },
        "notes": [
            "p1024 是**秒**且只能取 120 的整数倍。写 300 会被拒或取整，应写 360。",
        ],
    },
    # ---------------- 无线开关 / 米极桥 ----------------
    "lemesh.switch.sw8a01": {
        "role": "bridge_switch",
        "label": "8 键米极桥",
        "props": {
            "2.1": ("按键1", "bool", "true=按下"),
            "3.1": ("按键2", "bool", ""),
            "4.1": ("按键3", "bool", ""),
            "12.1": ("按键4", "bool", ""),
            "6": ("继电器锁定", "", ""),
            "7.1": ("继电器1开关", "bool", ""),
        },
        "battery": True,
        "notes": [
            "siid 编号**不连续**：按键1/2/3 是 siid2/3/4，按键4 是 **siid12**（不是 siid5）。"
            "siid5 是背光灯，siid6/7 是继电器锁定/开关。照 siid2,3,4,5 猜按键 4 必错。",
            "电池类无线开关，长期离线是常态。依赖它的自动化在没人按键时零动作是正常的，"
            "不能据此判定自动化有 bug。",
        ],
    },
    "lumi.remote.mcn001": {
        "role": "wall_switch",
        "label": "小米无线开关（mcn001）",
        "props": {},
        "battery": True,
        "notes": ["电池类，长期离线正常。只在被按键时产生事件。"],
    },
    # ---------------- 空调 ----------------
    "xiaomi.aircondition.mt1": {
        "role": "climate",
        "label": "小米空调 mt1",
        "props": {"2.1": ("开关", "bool", ""), "4.7": ("温度", "number", "")},
        "unreported": True,
        "notes": [
            "⚠️ 实测：全屋挂了 7 个 deviceInput 到这台设备，**7 天全部 0 产出**。"
            "属性和编号都对（spec 有 s2/p1 开关、s4/p7 温度），deviceOutput 也能正常下发，"
            "但它**不往中枢上报属性变化事件**。所以任何以它为触发源的自动化都不会跑起来。",
            "正确做法：别依赖它上报。改用「房间无人传感器 + 定时轮询」或米家云端触发。"
            "把阈值从 ≥30 改到 ≥5 **不能**解决 —— 它连 ≥3 都零产出。",
        ],
    },
    "xiaomi.aircondition.mc4": {
        "role": "climate",
        "label": "小米空调 mc4",
        "props": {"2.1": ("开关", "bool", ""), "4.7": ("温度", "number", "")},
        "notes": ["同 spec 结构，属性齐全可正常触发（与 mt1 形成对照）。"],
    },
    # ---------------- 灯具 ----------------
    "yeelink.light": {
        "role": "light",
        "label": "Yeelink 灯具",
        "props": {"2.1": ("开关", "bool", "可写"), "2.2": ("亮度", "number", "")},
        "notes": [],
    },
    "mijia.light.group": {
        "role": "light",
        "label": "米家灯组（虚拟设备）",
        "props": {"2.1": ("开关", "bool", "")},
        "notes": [
            "灯组是**虚拟设备**，控制它等于控制组内所有灯。"
            "要判断「某盏灯当前状态」不能读灯组，得读具体灯。",
        ],
    },
    # ---------------- 网关 ----------------
    "xiaomi.gateway.hub": {
        "role": "hub",
        "label": "小米中枢网关",
        "props": {"4.1": ("虚拟事件（发/收）", "event", "siid4/aiid1 发事件、siid4/eiid1 收事件")},
        "notes": [
            "中枢自身是「虚拟事件总线」：did=网关did + siid4 时，"
            "aiid1 = **发**一个具名事件，eiid1 = **收**事件（事件名在 arguments[0].v1）。"
            "这不是控设备。",
            "签名完全相同的多次下发，网关侧无法区分来源，只能靠 gid 反查。"
            "所以事件命名必须可区分（<动作>_<房间><设备>）。",
        ],
    },
    "lumi.gateway.mcn001": {
        "role": "hub",
        "label": "小米多模网关 2",
        "props": {},
        "notes": ["多模网关不是中枢，**不提供 CentralLink 端口**（80 端口没这个服务）。"],
    },
    "qdhkl.gateway.b19": {
        "role": "climate",
        "label": "VRF 中央空调控制器",
        "props": {},
        "notes": [
            "⚠️ 名称/型号里带 gateway，但它是**空调控制器不是网关**。"
            "早期按关键词匹配会把它误判成 hub，进而让桥接把虚拟事件下发到它身上，"
            "导致双边联动永久失联。",
        ],
    },
    # ---------------- 其他常见坑 ----------------
    "miaomiaoce.sensor_ht": {
        "role": "sensor",
        "label": "秒秒测温湿度计",
        "props": {"2.1": ("温度", "number", ""), "2.2": ("湿度", "number", "")},
        "battery": True,
        "notes": ["电池类，按固定间隔上报，没变化就不报。"],
    },
    "lumi.sensor_magnet": {
        "role": "contact",
        "label": "小米门窗传感器",
        "props": {"2.1": ("接触状态", "bool", "true=闭合/合上")},
        "battery": True,
        "notes": [
            "⚠️ 「名字叫压力传感器」的可能是门窗磁（isa.magnet.dw2hl），"
            "被装在餐凳下当落座检测。**按名字猜用途必错，必须按 model 判**。",
        ],
    },
}


# ============================================================ 二、跨型号通用暗坑
#
# 每条都能落到「怎么判 / 怎么修」，不是泛泛而谈。
KNOWN_PITFALLS: list[dict[str, Any]] = [
    {
        "id": "deviceget-reads-raw-value",
        "title": "deviceGet 日志里的 0 不等于「条件不成立」",
        "symptom": "看到 deviceGet 记录 0 / false，就断定条件恒假，生成一堆假故障",
        "cause": "日志 i 行最后一段是节点**实际读到的原始值**，不是比较结果。"
                 "0 可能是合法枚举（如有人无人 0=无人）",
        "fix": "判断比较是否成立只能看下游端口有没有产出（src=<deviceGet>.output 是否出现）。"
               "要看懂数值，先用 spec.value_name() 翻成中文语义。",
        "applies": "all",
    },
    {
        "id": "deviceinput-null-on-enum",
        "title": "deviceInput 用 '=' / include 匹配枚举属性时会输出 null（照样触发下游）",
        "symptom": "判据明明「没成立」，下游动作却执行了",
        "cause": "'='/include 是值匹配语义，匹配不上时输出 **null 而不是 false**；"
                 "而 null 会照样触发下游节点",
        "fix": "① 枚举属性优先用数值比较（>=/<=）；② 任何判据链后面必须加 condition 守卫。",
        "applies": "all",
    },
    {
        "id": "ping-timeout-means-offline-device",
        "title": "-10001 Ping timeout 不是网关不稳，是对离线设备做 deviceGet",
        "symptom": "日志里一天上百条 -10001，误以为是网关问题",
        "cause": "9 天 23 万行实测：1180 条 ping timeout **全部**来自对 online=False 设备做 deviceGet",
        "fix": "把该 deviceGet 挪到设备在线时再做，或去掉对离线设备的轮询回查。"
               "先查设备在线状态再决定是否依赖它。",
        "applies": "all",
    },
    {
        "id": "reported-value-duration-enum",
        "title": "「持续时长」类属性在不同型号上单位完全不同（秒 / 分钟枚举）",
        "symptom": "写 >600 表示「无人 10 分钟」，实际永远不成立",
        "cause": "ES5 的 p1082 是分钟枚举档（1/2/3/5/10/...），pir1 的 p1024 是秒且必须是 120 的倍数，"
                 "bmgl01 的 p2 是 {2,5} 两档枚举",
        "fix": "先查 DEVICE_FACTS 里该型号的 props 单位，再写比较值。"
               "枚举型要么用 include[档位值]，要么用 >= 档位值。",
        "applies": "all",
    },
    {
        "id": "unreported-device-as-trigger",
        "title": "有些设备根本不往中枢上报属性变化，拿它当触发源 = 自动化永不运行",
        "symptom": "自动化 enabled 但日志里 0 行，怎么调阈值都没用",
        "cause": "型号级特性（如 xiaomi.aircondition.mt1）。属性号对、能下发，但不上报。",
        "fix": "换触发源（房间传感器 / 定时轮询 / 云端触发）。调阈值无效。",
        "applies": "all",
    },
    {
        "id": "battery-device-offline-normal",
        "title": "电池类开关长期离线是常态",
        "symptom": "看到 online=False 就断定设备坏了 / 自动化有 bug",
        "cause": "无线开关只在被按下时唤醒联网",
        "fix": "电池类设备（bridge_switch / remote / magnet / sensor_ht）离线不报故障，"
               "只在其被操作时才有事件。",
        "applies": "all",
    },
    {
        "id": "name-is-not-semantics",
        "title": "设备名字 ≠ 物理原理，按名字猜用途必错",
        "symptom": "把「压力传感器」当压力传感、把「电子围栏」当位置传感",
        "cause": "用户起的名字反映的是**用法**不是型号。压力传感器实际是门窗磁装在餐凳下。",
        "fix": "一律按 model / urn 判断能力，按 roomName 判断位置。",
        "applies": "all",
    },
    {
        "id": "cross-validation-not-redundant",
        "title": "多传感器 logicAnd 是交叉验证，不是冗余，不要「优化」掉",
        "symptom": "看到同一房间两个传感器做 AND，觉得重复就删一个",
        "cause": "关要全部同意（AND），开只要一个同意（OR）—— 这是刻意的不对称，"
                 "优先保证「有人在时一定开」",
        "fix": "保留 AND。要降低误关就**增大**无人时长门槛，绝不能把 AND 改 OR。",
        "applies": "all",
    },
    {
        "id": "never-misclose",
        "title": "宁可不关，不可误关（红线）",
        "symptom": "为了「保证触发」放宽条件，导致人还在就被关灯",
        "cause": "误关代价（正在用的时候突然黑）远大于漏关（多亮一会儿手动关）",
        "fix": "禁止：AND→OR、调小无人秒数、删交叉验证传感器、删 deviceGet 复核。"
               "允许：修 loop start/stop 不对称、增大无人时长、加告警。",
        "applies": "all",
    },
    {
        "id": "local-scope-lazy-created",
        "title": "局部作用域是懒创建的，查不到不代表写错",
        "symptom": "读局部变量报 -10004 Scope does not exist",
        "cause": "自动化里写 scope=R<gid> 只是引用名，网关侧未必真的创建过",
        "fix": "这种变量等价于「本条自动化私有」，不会有别的自动化消费它，"
               "做牵连分析时可直接排除。",
        "applies": "all",
    },
    {
        "id": "port-clash-silent",
        "title": "同一目标端口被多路写入：网关不报错，实际只剩一路",
        "symptom": "图上看着两路都在，运行起来只有一路生效",
        "cause": "网关对同端口多写入是静默覆盖，不做合并也不报错",
        "fix": "生成图时确保每个 (目标节点, 目标端口) 只有一路来源；"
               "要合并多路就显式加 signalOr / logicAnd。",
        "applies": "gateway",
    },
    {
        "id": "condition-needs-trigger",
        "title": "condition 节点有两个入口，只连 condition 不连 trigger 就永不执行",
        "symptom": "加了条件闸门但一点效果都没有",
        "cause": "condition 的 trigger 入口决定「何时评估」，condition 入口决定「是否成立」",
        "fix": "两个入口都要连。另外 varChange 节点的 props.preload 必须为 true，"
               "否则变量不变化时节点不输出。",
        "applies": "gateway",
    },
    {
        "id": "loop-start-source-dead",
        "title": "loop 的 start 挂了就永久停转",
        "symptom": "轮询类自动化跑着跑着彻底不动了",
        "cause": "start 输入源失效（比如挂在对离线设备的 deviceGet 上）→ 循环永远不启动",
        "fix": "start 不要依赖可能失败/离线的节点。用 onLoad 或定时闹钟做 start 源。",
        "applies": "gateway",
    },
    {
        "id": "devices-dont-push-state",
        "title": "中枢网关没有「读设备属性」的 RPC",
        "symptom": "想直接查某灯现在开没开，发现网关没接口",
        "cause": "实测 getProp / getDeviceProp / deviceGet / getPropList 全部 -32603（方法未注册）",
        "fix": "走米家云端 /app/miotspec/prop/get；或在自动化里放 deviceGet 节点（异步，结果进日志）。",
        "applies": "gateway",
    },
]


# ============================================================ 三、匹配与检查
def _model_key(model: str) -> str | None:
    """按最长前缀匹配 DEVICE_FACTS。"""
    m = str(model or "").lower()
    if not m:
        return None
    best = None
    for key in DEVICE_FACTS:
        if m.startswith(key.lower()) or key.lower() in m:
            if best is None or len(key) > len(best):
                best = key
    return best


def facts_for(model: str) -> dict[str, Any]:
    key = _model_key(model)
    return DEVICE_FACTS.get(key, {}) if key else {}


def prop_info(model: str, siid: Any, piid: Any) -> dict[str, Any] | None:
    """查某个型号某个属性的登记信息。"""
    f = facts_for(model)
    props = f.get("props") or {}
    key = f"{int(siid)}.{int(piid)}" if str(siid).isdigit() and str(piid).isdigit() else f"{siid}.{piid}"
    if key in props:
        name, typ, note = props[key]
        return {"name": name, "type": typ, "note": note, "model_label": f.get("label", "")}
    return None


def is_unreported(model: str) -> bool:
    return bool(facts_for(model).get("unreported"))


def is_battery(model: str) -> bool:
    return bool(facts_for(model).get("battery"))


def is_duration_enum(model: str, siid: Any, piid: Any) -> bool:
    info = prop_info(model, siid, piid)
    return bool(info and info["type"] == "enum_min")


def glossary_for_ai(profile: dict[str, Any]) -> str:
    """把「用户家里实际有哪些型号 + 该型号的坑」压成一段给 AI 看的文本。

    只列出**当前家庭里真实存在**的型号，避免把无关型号的噪音塞进提示词。
    """
    seen: dict[str, list[str]] = {}
    for d in (profile.get("devices") or []):
        model = str(d.get("model") or "")
        f = facts_for(model)
        if not f:
            continue
        key = _model_key(model) or model
        seen.setdefault(key, [])
        nm = str(d.get("name") or "")
        if nm and nm not in seen[key]:
            seen[key].append(nm)
    if not seen:
        return ""
    lines = ["## 你家设备型号的已知注意事项（实测结论，可直接引用）"]
    for key, names in seen.items():
        f = DEVICE_FACTS[key]
        label = f.get("label", key)
        sample = "、".join(names[:4]) + ("等" if len(names) > 4 else "")
        lines.append(f"\n### {label}（{key}）—— 你家里有：{sample}")
        if f.get("props"):
            lines.append("属性对照：")
            for pk, (pname, ptyp, pnote) in f["props"].items():
                extra = f"（{pnote}）" if pnote else ""
                lines.append(f"- {pk} = {pname} [{ptyp}]{extra}")
        for n in f.get("notes") or []:
            lines.append(f"- ⚠️ {n}")
        if f.get("unreported"):
            lines.append("- ⚠️ **这台设备不向中枢上报属性变化**，别用它当触发源。")
        if f.get("battery"):
            lines.append("- 电池类设备，长期离线是常态，不要当故障汇报。")
    return "\n".join(lines)


def mihome_caps_for_ai(
    profile: dict[str, Any], *, user_text: str = "", max_devices: int = 6
) -> str:
    """把「米家侧真实可用的触发条件」压成给 AI 看的文本。

    ⚠️ 为什么必须有这段：spec 只说「设备有什么属性」，不说「米家场景开放哪些」，
    更不会告诉你同一个坐标上靠什么区分左右键。

    踩过的坑：用户说「书房无线开关双开版右键单击」，
    AI 手里只有 spec，于是猜「siid=3, eiid=1」或「siid=2, piid=2」——
    两个都是错的。真实坐标是 `event.2.1012` + `attr=1`（单击右键），
    这个信息只在 TCA 里，不注入 AI 就只能瞎猜。

    ⚠️ **必须按用户这句话来筛设备，不能全量注入。**
    家里 142 台设备能当触发源，全量注入是 16K 字符，会挤掉真正的上下文；
    而按数组顺序截前 N 个，又会像设备清单那样把用户想要的挤出去。
    所以：先看用户提到了哪台设备（名字里的关键词），只注入那几台的坐标。
    一台都没匹配上时才退化成「列几个最常见的」。
    """
    try:
        from . import mihome_scene_ids
    except Exception:  # noqa: BLE001
        return ""

    try:
        models = mihome_scene_ids._models()
    except Exception:  # noqa: BLE001
        return ""

    devs = profile.get("devices") or []

    def _triggerable(d: dict[str, Any]) -> bool:
        m = str(d.get("model") or "")
        return m in models and bool((models[m] or {}).get("launch"))

    # 1) 按用户原话挑设备 —— 要**按匹配质量排序**，不能「谁先命中谁入选」。
    #
    # 反例（真踩过）：用户说「书房无线开关双开版右键单击」，
    # 用「无线开关」这个核心词去比，家里 6 台无线开关**全都命中**，
    # 结果书房那台被 max_devices 挤出去，注入的全是次卧/餐厅的 —— 等于没注入。
    # 所以这里给每台打分：命中得越长、房间名也对得上，分越高。
    picked: list[dict[str, Any]] = []
    if user_text:
        _ROOMS = ("书房", "客厅", "主卧", "次卧", "餐厅", "厨房", "主卫", "次卫",
                  "阳台", "玄关", "卧室", "儿童房")

        def _core(nm: str) -> str:
            """去掉房间前缀、括号内容、品牌词，只留「这台是什么」。"""
            s = nm
            for room in _ROOMS:
                s = s.replace(room, "")
            s = re.sub(r"[（(][^）)]*[）)]", "", s)   # 去掉（双开）
            for w in ("小米", "米家", "Aqara", "aqara", "智能", "领普", "PTX", "Yeelight"):
                s = s.replace(w, "")
            return s.strip(" -_·")

        scored: list[tuple[int, int, dict[str, Any]]] = []
        for idx, d in enumerate(devs):
            if not _triggerable(d):
                continue
            nm = str(d.get("name") or "")
            if not nm:
                continue
            score = 0
            if nm in user_text:
                score = 1000 + len(nm)          # 整名命中，最长者最优
            else:
                core = _core(nm)
                if core and len(core) >= 3 and core in user_text:
                    score = 500 + len(core)
                elif len(core) >= 4 and core[:4] in user_text:
                    score = 200
            # 名字对不齐也要看「去掉括号/品牌词后是否命中」：
            # 用户说「书房无线开关双开版」，设备叫「小米书房无线开关（双开）」——
            # 整名比不到（多了「小米」和「（双开）」），但去干净后
            # 「书房无线开关」是能比到的。
            if score < 1000:
                stripped = re.sub(r"[（(][^）)]*[）)]", "", nm)
                for w in ("小米", "米家", "Aqara", "aqara", "智能", "领普", "PTX"):
                    stripped = stripped.replace(w, "")
                stripped = stripped.replace(" ", "").strip(" -_·")
                # 用去空格的用户话比，避免被设备名里的空格卡住
                if stripped and len(stripped) >= 3 and stripped in user_text.replace(" ", ""):
                    score = max(score, 900 + len(stripped))
            if score <= 0:
                continue
            # 房间名也对得上 → 加分（「书房无线开关」vs「次卧无线开关」）
            for room in _ROOMS:
                if room in nm and room in user_text:
                    score += 50
                    break
            # 按键/开关类优先：它们是「触发源」，用户描述自动化时最先要的是这个。
            # 灯/插座这类多半是**执行对象**，虽然 TCA 里也有 prop 触发，
            # 但不该挤掉真正的触发源（实测书房灯会排到无线开关前面）。
            if str(d.get("role") or "") in ("wall_switch", "remote", "bridge_switch"):
                score += 400
            scored.append((-score, idx, d))     # 负号 = 分数高的排前面

        scored.sort(key=lambda t: (t[0], t[1]))
        picked = [d for _, _, d in scored]

    # 2) 没命中就退化成「开关/遥控器类」的前几台（用户编自动化最常拿来当触发源）
    if not picked:
        picked = [
            d for d in devs
            if _triggerable(d)
            and str(d.get("role") or "") in ("wall_switch", "remote", "bridge_switch")
        ][:max_devices]
    picked = picked[:max_devices]

    if not picked:
        return ""

    lines = ["## 米家侧真实可用的触发条件（TCA 实测，直接用这些坐标，不要猜）"]
    for d in picked:
        model = str(d.get("model") or "")
        lines.append(f"\n### {d.get('name')}（{model}）")
        seen: set[str] = set()
        for it in (models[model] or {}).get("launch") or []:
            key = mihome_scene_ids._norm_key(str(it.get("key") or ""), model)
            label = str(it.get("name") or "")
            if not label or label in seen:
                continue
            seen.add(label)
            val = it.get("value")
            # sub_props 型必须写出「靠什么区分」，否则 AI 以为同一坐标只有一个条件
            hint = ""
            if isinstance(val, dict):
                attrs = (val.get("sub_props") or {}).get("attr") or []
                if attrs:
                    vals = ", ".join(str(a.get("value")) for a in attrs)
                    hint = f"  ← value_json.sub_props.attr[].value={vals}"
            lines.append(
                f"- 「{label}」→ key={key} sc_id={it.get('sc_id')} "
                f"value_type={it.get('value_type')}{hint}"
            )
    lines.append(
        "\n同一个 key 出现多次（如 2.1012 的左右键）是**不同**条件，"
        "靠 value_json 里的值区分，不要合并成一个。"
    )
    return "\n".join(lines)


# ============================================================ 四、部署前检查
def check_plan(plan: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    """把设备实情套到一条待部署的自动化上，产出「这条会在哪里踩坑」。

    返回 {"errors": [...], "warnings": [...]}
      errors   —— 确定性的硬错误（如拿不上报的设备当触发源），应阻止部署
      warnings —— 需要提醒用户但允许继续（如电池设备离线）
    """
    errors: list[str] = []
    warnings: list[str] = []
    dev_map = {str(d.get("did")): d for d in (profile.get("devices") or [])}
    bp = plan.get("blueprint") or {}

    def dev_of(item: dict[str, Any]) -> dict[str, Any] | None:
        return dev_map.get(str(item.get("did") or ""))

    # ---- 触发源检查
    for t in bp.get("triggers") or []:
        dev = dev_of(t)
        if not dev:
            continue
        model = str(dev.get("model") or "")
        name = str(dev.get("name") or dev.get("did"))
        f = facts_for(model)
        if not f:
            continue
        if f.get("unreported"):
            errors.append(
                f"「{name}」（{f.get('label', model)}）不向中枢上报属性变化，"
                f"把它当触发源这条自动化永远不会运行。请换触发源（房间传感器 / 定时 / 云端触发）。"
            )
        # 持续时长单位检查
        siid, piid = t.get("siid"), t.get("piid")
        last_sec = t.get("last_sec")
        if last_sec and siid is not None and piid is not None:
            info = prop_info(model, siid, piid)
            if info and info["type"] == "enum_min":
                warnings.append(
                    f"「{name}」的 {siid}.{piid}（{info['name']}）是**分钟档枚举**，"
                    f"不是秒数。当前写的持续 {last_sec} 秒可能无法匹配任何档位，"
                    f"建议改用档位值（如 1/2/3/5/10/15/20/30 分钟）。"
                )
        # 枚举属性用 '=' 的风险
        op = str(t.get("operator") or "=")
        if siid is not None and piid is not None:
            info = prop_info(model, siid, piid)
            if info and info["type"] in ("enum", "enum_min") and op in ("=", "include"):
                warnings.append(
                    f"「{name}」的 {siid}.{piid}（{info['name']}）是枚举属性，"
                    f"用 '{op}' 匹配可能输出 null（null 仍会触发下游）。"
                    f"建议改用数值比较并在后面加 condition 守卫。"
                )
        if f.get("battery"):
            warnings.append(
                f"「{name}」是电池类设备，长期离线是常态；依赖它的自动化在没人操作时零动作属正常。"
            )

    # ---- 动作目标检查
    for a in bp.get("actions") or []:
        dev = dev_of(a)
        if not dev:
            continue
        model = str(dev.get("model") or "")
        name = str(dev.get("name") or dev.get("did"))
        if str(dev.get("role")) == "light" and "group" in model:
            warnings.append(
                f"「{name}」是**灯组**（虚拟设备），操作它会同时影响组内所有灯。"
            )

    # ---- 无人关灯类：红线提醒
    acts = bp.get("actions") or []
    turns_off = any(a.get("value") is False for a in acts)
    has_presence = any(
        str((dev_map.get(str(t.get("did"))) or {}).get("role")) in ("presence", "motion")
        for t in (bp.get("triggers") or [])
    )
    if turns_off and has_presence:
        min_sec = min(
            [int(t.get("last_sec") or 0) for t in (bp.get("triggers") or []) if t.get("last_sec")] or [0]
        )
        if min_sec and min_sec < 120:
            warnings.append(
                f"这是「无人后关设备」类自动化，但无人持续只判 {min_sec} 秒，"
                f"很容易在人还在但暂时静止时误关。建议至少 180 秒（宁可不关，不可误关）。"
            )

    return {"errors": errors, "warnings": warnings}


def pitfalls_for_ai(limit: int = 6) -> str:
    """把通用暗坑压成给 AI 的参考段落。"""
    lines = ["## 通用暗坑清单（每条都是实测过的）"]
    for p in KNOWN_PITFALLS[:limit]:
        lines.append(f"- **{p['title']}**：{p['cause']}｜处理：{p['fix']}")
    return "\n".join(lines)
