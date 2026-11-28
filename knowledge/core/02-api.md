---
slug: core-api-catalog
title: 网关 RPC 接口清单（自动化 / 变量 / 日志 / 备份）
tags: [api, rpc, graph, 自动化, 备份, 日志, 变量]
confidence: verified
source: 逆向网关前端 bundle 的 callAPI / registerAPI / registerPush 调用点 + 真实网关逐个验证返回形状
---

# 网关 RPC 接口清单

协议是 JSON-RPC 2.0：`{"jsonrpc":"2.0","id":N,"method":"/api/<name>","params":{...}}`，
成功在 `result`，出错在 `error{code,message}`。网关推送的 `method` 以 `/push/` 开头。

## 自动化（极客版叫 graph）

| 方法 | 参数 | 返回 |
|---|---|---|
| `getGraphList` | `{}` | 列表，**每项 keys = `id / userData / uiType / enable`**，名字在 `userData.name` |
| `getGraph` | `{id}` | **只回 `{id, nodes}`，不含 `cfg`** |
| `setGraph` | `{id, nodes, cfg}` | 写入/更新。`cfg` 不能省（见下） |
| `deleteGraph` | `{id}` | 删除，不可逆 |
| `changeGraphConfig` | 配置对象 | 改开关/名称等元信息 |

**`setGraph` 的三层结构不能少任何一层**：

```json
{"id": "<gid>", "nodes": [...], "cfg": {"enable":1, "uiType":..., "userData":{"name":"..."}}}
```

`cfg` 的合法来源是 `getGraphList` 里对应的那一项（它本身就是 rule config 本体）。
**不要拿 `getGraph` 的结果冒充 cfg** —— 那会丢掉名字和启用状态。
只发 `{id, nodes}` 会被网关拒绝。

`setGraph` 之后回读 `getGraph` 只能比对 `nodes`，因为 `cfg` 不回传。

## 变量

| 方法 | 参数 | 注意 |
|---|---|---|
| `getVarScopeList` | `{}` | **回 `{"scopes":[...]}` 是 dict 不是裸 list**；按裸 list 解析会循环 0 次 |
| `getVarList` | `{scope}` | `scope="global"` 或 `R<gid>` |
| `getVarValue` / `setVarValue` | `{scope,id[,value]}` | value 只接受 number/string |
| `getVarConfig` / `setVarConfig` | `{scope,id[,userData]}` | 中文名在 `userData.name` |
| `createVar` | `{scope,id,type,value,userData}` | |
| `deleteVar` | `{scope,id,all?}` | |

**局部作用域是懒创建的**：自动化里写 `scope="R<gid>"` 只是引用名，
网关上未必存在。查不到时返回 `{"code":-10004,"message":"Scope R<gid> does not exist"}`。

## 日志

| 方法 | 参数 | 注意 |
|---|---|---|
| `getLog` | `{num}` | **`num` 是页码不是条数**，`0` = 最新一页，越大越旧 |

## 备份（两套体系，不要混）

**A. 网关整机/场景备份**（参数外层带 `from`）：

| 方法 | 参数 |
|---|---|
| `getBackupList` | `{from}` |
| `createBackup` | `{from, params:{fileName}}` → 返回 `progress_id`，轮询 `getBackupProgress` 到 100 |
| `getBackupProgress` | `{from, params:{progress_id}}` |
| `downloadBackup` | `{from, params:{did, ts, fileName}}` |
| `generateBackup` | `{from, params:{did, ts, fileName}}`（内部先 download 再取内容） |
| `loadBackup` | 备份对象（恢复） |
| `deleteBackup` | `{from, params:{...}}` |
| `getBackupConfig` / `setBackupConfig` | `{from, ...}` |

`from` 的取值（`cloud` / `local` / `usb`）是运行时参数，bundle 里没写死；
拿不到就先试 `{"from":"cloud"}`，失败再换，**不要硬编码断言**。

**B. 变量导出/导入**（不带 `from`）：`generateBackup()` 遍历 scope 抓全部 →
`loadBackup(obj)` 先清空再逐个 `createVar` + `setVarValue`。

混用会导致「备份显示成功但回滚无效」。记录时必须区分 `source=gateway` / `source=vars` / `source=local`。

## 设备

`getDevList {}` → `{"devList": {...}}`，**devList 是 dict 不是 list**，key 是 did：

```json
{"<did>": {"name":"示例空调","roomId":"...","roomName":"示例房间","model":"xiaomi.aircondition.mt1",
           "modelName":"示例空调型号","urn":"urn:miot-spec-v2:device:...",
           "online":true,"pushAvailable":true,"icon":"..."}}
```

**不含任何实时属性值**（温度、亮度都不在）。要实时值只能 `deviceGet` 或在自动化里用 `deviceInput`。
它也是最好的保活探测器：无副作用、开销小。

## 推送

`registerPush(name, fn)` → 订阅 `/push/<name>`；`sendPush(name, params)`。
自动化状态变化、场景执行结果从这里来。
**推送是可选增强，不能依赖它做正确性判断** —— 实测中枢网关前端并没有用它做设备状态同步，
设备/变量变化都不会主动推过来，所以状态类页面必须靠主动查询 + 轮询。

## 设备属性读值：网关侧**没有**这个 RPC（实测结论）

逐个探测过下列方法，全部返回
`{"code":-32603,"message":"cannot read property 'func' of undefined"}`
（说明网关侧根本没注册这些 handler）：

| 试过的方法 | 结果 |
|---|---|
| `getProp {did,siid,piid}` | -32603 |
| `getDeviceProp` / `getDevProp` | -32603 |
| `deviceGet`（当 RPC 调用） | -32603 |
| `getPropList` | -32603 |
| `getDeviceStatus {did}` | -32603 |

**结论：想拿设备当前值，只有两条路**

1. **米家云端** `POST /app/miotspec/prop/get`，body `{"params":[{"did","siid","piid"}...]}`，
   返回 `result[]` 每项含 `siid/piid/value/code`。这是问答场景的正确做法。
2. **在自动化里放 `deviceGet` 节点**——异步的、结果进日志，不适合即时查询。

同理 `setProp` 这类「直接控制设备」的 RPC 也不存在：
要控制设备就写一条含 `deviceOutput` 的自动化，或用米家场景 `RunScene`。
**别对网关发明 RPC 名字**，-32603 就是在告诉你这个方法没注册。
