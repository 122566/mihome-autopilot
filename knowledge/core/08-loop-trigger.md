---
slug: core-loop-trigger
title: loop 触发链的致命缺陷：stop 后不会自恢复
tags: [loop, trigger, condition, 执行链, 排错]
confidence: verified
source: 极客版 loop 故障复盘与拓扑分析
---

# loop 触发链：最隐蔽的一类「自动化静默失效」

## 结构长什么样

```
loop.output → condition.trigger → deviceOutput
```

`condition` 有两个入口：`trigger`（何时评估）和 `condition`（是否成立）。
**只有 trigger 到来且 condition 为真，才输出 met。**
把动作挂在 `loop.trigger` 上，等于「只有轮询时才可能执行」。

## 为什么会永久失效

```
loop.start  ← 某设备的状态边沿（如「灯 == true」）或网关虚拟事件
loop.stop   ← 另一个状态边沿（如「灯 == false」）
```

一旦 `stop` 触发，loop 停了；而 `start` 又依赖**同一个设备**的边沿事件。
如果这个设备停止上报状态（挂在网关侧失联、但 `devList` 里 `online` 仍为 true），
**start 永远不会再来，loop 永远不重启，动作永不下发。**

此时日志会呈现一种很具欺骗性的样子：条件其实已经满足，
但整晚该自动化 0 条 `deviceOutput` —— 看起来像「条件没成立」，实际是「执行链断了」。

## 判据（三步定位）

1. 找动作节点（`deviceOutput`），看它的上游是不是 `condition.met`。
2. 找该 `condition` 的 `trigger` 来源，若是 `loop.output` → 属于此类。
3. 在日志里搜该 `loop` 的 `.start` / `.stop`：**最后一次是 stop 且之后再无 start = 确诊**。
   同时确认 `devList` 里目标设备 `online=true` —— 设备在线但不上报，才是最难察觉的形态。

## 缓解与修法（按改动量从小到大）

1. **不需要改图**：用「自动化启用/重载时」（`onLoad`）触发做兜底，
   定期重载一次自动化，loop 就会重新 `start`。
2. **不改判定严格度的小改**：给 `condition.trigger` 并联一个独立定时器来源
   （「每 N 分钟」），不再只依赖 loop。注意这**不改变** condition 的判定逻辑，只是多一个评估时机。
3. **治本**：关灯类动作不挂 `loop.trigger`，改由「状态变化」直接拉起；
   轮询只用于兜底复核。
4. 加「状态沉默告警」：设备 `online=true` 但 N 小时无事件 → 报警并建议重载/重连。

## 红线

修这类问题**只允许**动触发结构，**不许**顺手改判定条件
（`logicAnd` 换 `logicOr`、调小无人秒数、删传感器交叉验证）——
放宽条件会带来「人还在就被关灯」，代价远大于漏关。
