---
slug: core-node-dictionary
title: 极客版自动化节点辞典与图结构
tags: [节点, graph, 连线, 数据结构, 自动化]
confidence: verified
source: 极客版真实自动化节点全量统计与结构分析
---

# 自动化（graph）数据结构

## 关键：没有 links 数组

```json
{"id": "<gid>", "nodes": [ {"id":"...", "type":"...", "props":{...}, "outputs":{...}, "inputs":null} ]}
```

连线**只存在上游节点的 `outputs` 里**，例如：

```json
"outputs": {"output": ["condition1737519258730.trigger"]}
```

下游节点的 `inputs` 恒为 `null`。
→ **做链路分析必须从 outputs 反查；读 inputs 会得到全空**，会得出「这个自动化没有连线」的错误结论。

`setGraph` 的入参则需要额外带上 `cfg`（见 `core-api-catalog` / `setGraph` 一节）。

## 节点类型（按全库实际频次）

| 类型 | 角色 | 读法 |
|---|---|---|
| `deviceInput` | 设备/属性变化触发 | `props` 里 `did/siid/piid/operator/v1/v2/include/preload`；`eiid` 表示事件而非属性 |
| `deviceOutput` | 下发动作 | `props` 里 `did/siid/piid/value`；带 `eiid` 的是「触发设备事件」 |
| `deviceGet` | 主动查设备当前值 | 常跟在 deviceOutput 后做复核；查询失败会写 -10001 |
| `varChange` | 变量变化触发 | `props.id/scope/operator/v1/v2`，**`preload` 必须 true** |
| `varGet` | 读变量 | 不是触发，只在被 trigger 拉起时取值 |
| `varSetNumber` / `varSetString` | 写变量 | `props.elements` 是表达式数组，元素可为常量或 `{"type":"var"}` 引用 |
| `condition` | 条件闸门 | **两个入口**：`trigger`（何时评估）与 `condition`（是否成立）。只连 condition 不连 trigger → 永不执行 |
| `logicAnd` / `logicOr` / `logicNot` | 布尔合成 | `inputs` 是**稀疏可扩**的 `input0/input1/...`，加端口不用重排 |
| `signalOr` | 多路信号合并 | 任一到达即输出（与 logicOr 的区别：它看「事件到达」不看「布尔真」） |
| `statusLast` | 状态已保持多久 | `props.timeout` **毫秒**。不是瞬时判断 |
| `delay` | 延时 | `props.timeout` **毫秒** |
| `loop` | 轮询 | `props.interval` **毫秒**；有独立 `start`/`stop` 输入 |
| `alarmClock` | 定时 | `props.hour/minute/second`，另有 `type: periodicAlarm`、`filter` |
| `timeRange` | 时间窗 | `props.start/end` = `{"hour":17,"minute":0,"second":0}`，可跨夜 |
| `eventSequence` | 顺序事件 | 必须按先后发生 |
| `onLoad` | 启用/重载时触发 | 常用作兜底初始化 |
| `register` | 订阅注册 | |
| `nop` | 空节点 | 占位/注释用 |

## 五个必踩的字段坑

1. **`delay` / `statusLast` 的时长在 `props.timeout`，单位毫秒**。
   按 `second`/`minute`/`hour` 去统计会全部得到 0 或 None。
2. **`loop` 的间隔在 `props.interval`**，也不在 `timeout`。
   写「时长」格式化函数时只看 `timeout`，loop 会渲染成 `None秒`。
3. **`varChange` 的 `preload: true` 不能省**。
   少了它，变量「不变化」时节点不输出，接在后面的闸门等于不存在 ——
   表现为「闸门加了但一点效果没有」。
4. **`logicAnd` 的 inputs 是稀疏字典**，可以只存在 `input0/1/3`；
   扩端口直接写 `inputN`，不用重排已有输入。
5. **`deviceOutput` 到中枢网关 `siid4` 是发事件不是控设备**（详见 `core-pitfalls`）。

## 编排判据（从真实自动化里看出来的）

- 同一时刻多个定时任务会互相抢网关 API（日志出现 -10006），
  **惯例是把闹钟错开 2 分钟串行**，例如 0:02 → 0:04 → 0:06 → 0:08 → 0:10。
  派生变量（如「年-月-日」拼出来的日期）必须排在最晚一环，否则源变量没刷完就拼，
  跨零点后会读到昨天的值。
- `deviceGet` 普遍跟在 `deviceOutput` 之后：**下发 → 回查 → 等事件确认** 三段式。
  这是应对方便设备下发超时（-205006）的标准做法，不是冗余。
