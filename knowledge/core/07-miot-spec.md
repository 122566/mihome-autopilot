---
slug: core-miot-spec
title: MIoT 官方 spec：取属性/事件/枚举中文名
tags: [miot, spec, 属性名, 事件名, 枚举, 中文名]
confidence: verified
source: 官方两站点实测（miot-spec.org + home.miot-spec.com），94 个 urn 全量核对
---

# MIoT 官方 spec

节点里只给 `urn`（型号）和 `siid/piid`，**没有中文属性名**。
中文名必须查官方 spec，不能猜 —— 手写映射表实测错了 27 条。

## 两个数据源

| 地址 | 给什么 |
|---|---|
| `https://miot-spec.org/miot-spec-v2/instance?type=<urn>` | 英文结构：services / properties / events / value-list（含真实取值与索引顺序） |
| `https://home.miot-spec.com/spec/<urn>` | HTML 内嵌 i18n，**中文名在这里** |

页面里内嵌的键格式（正则直接抓）：

```
"service:002"                    → 服务名「标准」
"service:002:property:1079"      → 属性名「无人持续时长」
"service:002:event:1008"         → 事件名「检测到移动」
"service:002:property:1082:valuelist:005" → 枚举「15 分钟持续无人」
```

## 三个必踩的坑

### 1. valuelist 的索引是「第几项」不是「取值」

`valuelist:005` 里的 `005` 是序号。真实取值要去英文结构 `value-list[].value` 里按顺序对齐。
直接把序号当取值，会让 `include [2]` 显示成第 2 项的中文 —— **名字和值对不上，比显示数字更误导**。

### 2. 页面按语言分块重复内嵌

de / en / es / fr / it / ja / ko / pl / ru / th / tr / zh-CN / zh-TW 各来一遍，中文在最后。
所以解析时**后出现的中文必须覆盖先出现的英文**（setdefault 会留下第一条英文）。
同一 `(siid,piid,idx)` 在页面里同时有 `No One` 和 `无人`，就是这个原因。

### 3. 官方偶尔给日文汉字

如 `輝度`、`温度センサーモード`。含假名的一律视为「查不到」，交给兜底，不要直接用。

## 清洗规则

- 去括号备注：`有人无人（极客版用无人状态取反判断有人）` → `有人无人`
- 繁体转简体：`開關` → `开关`、`在線持續時長` → `在线持续时长`
- 去转义斜杠与制表符：`在线\/离线` → `在线/离线`
- 去「设备N - 」前缀
- 常见英文词翻译：`Switch Status`→开关状态、`No Motion Duration`→无人持续时长、
  `Has Someone Duration`→有人持续时长、`Current Position`→当前位置、`Target Position`→目标位置

## 缓存与离线

- 内存缓存 + 磁盘缓存（`data/miot_spec/<urn>.json`），命中不联网。
- **随包带一份离线快照**（覆盖自动化里真正用到的 urn 与 (siid,piid)），断网可用。
- **抓取失败的结果不能写进内存缓存**：否则该 urn 永远返回空，网络恢复了也不再重试。
  失败只返回空结构，下次重新抓。

## 兜底顺序

1. 官方 spec（最权威）
2. 本地核对过的兜底表（按「型号关键字 + siid + piid」）
3. **显示「属性 2.1079」这样的数字，绝不编造**

## 事件名与属性名的区别

`deviceInput` 带 `eiid` 的是**事件**，不是属性：
- 中枢网关虚拟事件（`siid4 eiid1`）：真实事件名在 `arguments[0].v1` 里，直接取。
- 其它设备事件：查 `spec.event_name(urn, siid, eiid)`，如 `2/1008` → 「检测到移动」。

事件节点的 `arguments` 里还可能带过滤条件（如光照阈值），不是事件名，别混。
