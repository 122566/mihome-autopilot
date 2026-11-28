---
slug: core-protocol-centrallink
title: CentralLink 协议（小米中枢网关 · 极客版）
tags: [协议, websocket, ecjpake, aes-gcm, 握手, 登录码, 保活]
confidence: verified
source: 逆向网关前端 bundle gateway.<hash>.js（class Rr / class u / class p / Nr）+ 纯 Python 复刻 30/30 对拍 + 真实网关抓包
---

# CentralLink 协议

网关后台是一个单页应用（`http://<网关IP>/`），所有业务走 **WebSocket**：

```
ws://<网关>/centrallinkws/     仅接受二进制帧，首字节 = DATA_TYPE
```

`DATA_TYPE`：

| 值 | 名称 |
|---|---|
| 1 | PROTOCOL_LIST |
| 2 | SELECTED_PROTOCOL |
| 3 | SESSION_KEY_EXCHANGE |
| 4 | ERROR |
| 5 | DATA |
| 16 | SERVER_PUB_KEY（**仅 QR 扫码**方式，passcode 不经过它）|
| 32 | ECJPAKE_ROUND_ONE |
| 33 | ECJPAKE_ROUND_TWO |

## passcode（6 位登录码）握手状态机

```
open ──▶ [1]  JSON(["passcode"])
     ◀── [2]  {"protocol":"passcode"}          ← 此时前端才弹窗向用户要码
     ──▶ [32] ECJPAKE.writeRoundOne()          330B
     ◀── [32] peer roundOne → readRoundOne + writeRoundTwo
     ──▶ [33] ECJPAKE.writeRoundTwo()          165B
     ◀── [33] peer roundTwo（168B，前 3 字节版本 [3,0,22]）→ readRoundTwo → key32
# ye(key32)：
     J    = FrameCipher(key32[0:16], key32[16:24])     ← 只用于换钥阶段
     c24  = 24B 随机；TX = FrameCipher(c24[0:16], c24[16:24])
     ──▶ [3]  J.encrypt(c24)
     ◀── [3]  s24 = J.decrypt(...)；RX = FrameCipher(s24[0:16], s24[16:24])
     secure session established
```

超时（`CIPHER_STEPS`）：协议协商 / ecjpake r1 / r2 / 换钥 各 5s；前端另有首次 60s 等用户输码。

## 登录码失败长什么样（最容易误判的一条）

| 失败类型 | 表现 |
|---|---|
| **登录码无效/过期** | 发完 round one 后约 **6ms** 收到**空 body 的 `ERROR(4)` 帧**，不进入 round two |
| **协议/编码实现错误**（如 ZKP 哈希字段顺序错） | 同样是 round one 后 6ms 收到**空 body `ERROR(4)`** |
| **协议列表被拒** | `dt==4` 出现在**协议协商阶段**（还没发 R1） |
| 不会出现的 | HTTP 401；round two 阶段的 `ECJPAKE round two failed` 只在 r2 校验失败时出现 |

所以判据是**看 ERROR 帧出现在哪个阶段 + body 长度**，不是看「有没有报错」。

**一次登录码只能用一次**：失败后必须向用户要新码，重试同一个码没有意义。

## ECJPAKE：与标准实现不同的三处（照着标准写必挂）

### 1. 两套点编码，不能混用

| 符号 | 内容 | 长度 | 用途 |
|---|---|---|---|
| `K(pt)` | `[u32be 65][0x04][X32be][Y32be]` | **69B** | 仅哈希输入 |
| `P(pt)` | `[0x41][0x04][X32be][Y32be]` | **66B** | 线上点 |
| `D(zk)` | `P(V) || [0x20] || r32` | **99B** | ZKP 载荷 |

round one 字段边界固定 `[0,66,132,165,231,297]`，**总长 330B** —— 抓包后先量长度即可自查。

### 2. ZKP 哈希顺序：`K(V)` 在 `K(pub)` 之前

```
z = SHA256( K(base) || K(V) || K(pub) || u32be(len(role)) || role ) mod N
r = (k - z * priv) mod N            # 签名
V ≟ r*base + z*pub                  # 验签
pub = priv * base                   # 注意：base 不是 G
```

顺序写反时**自己跟自己握手照样通过**（两端同一套错误顺序，彼此自洽），单测发现不了；
真实网关上会被直接拒绝，表现为空 `ERROR(4)`。这是本项目踩过的最大坑。

### 3. round two 的基点两侧不同，点集相同

- 发送侧（签名）：`selfShort + peerShort + peerLong`
- 接收侧（校验）：`selfShort + selfLong + peerShort`

共享点 `n ≡ secret (mod N)`（前端算 `x3*curveOrder + secret`），
`m = longPriv * secret`，`v = (S_peer - peerLong * m) * longPriv`，
最终密钥 = `sha256(v.x 32B big-endian)`。

`role` 字符串左右不对称：发起方 `"client"`，网关 `"server"`。

### 4. 输入校验（不做会崩成 TypeError 而不是协议错误）

- `parse_d` 必须拒 `r = 0`（否则 `r*G` 是无穷远点，`Point.x()` 返回 `None`，
  后续抛 `TypeError: unsupported operand type(s) for *: 'NoneType' and 'NoneType'`）。
- 点运算入口先判 `p.x() is None or p.y() is None` → 抛 `ValueError`（可被上层转成「登录码错误」）。

## 业务数据帧

```
DATA 帧载荷 = cipher.encrypt( [uint32 LE 原文长度] || raw-deflate(json) )
AES-GCM-128：IV = salt(8B) || counter(uint32 LE)
帧 = counter(4B LE) || ct || tag(16B)
```

TX / RX 各一套 cipher、各自计数器，从 1 开始。收侧 `counter <= last` 判重放拒绝。

**计数器必须 GCM 校验通过后再推进**：先写 `_rx_last = counter` 再解密的话，
一条伪造帧（counter 极大、tag 非法）会先把 `_rx_last` 顶高，随后抛 `InvalidTag`；
此后所有真实帧都被判 replay，RX 方向永久废掉，只能重连。
通用原则：任何防重放/序号状态都在**消息认证通过之后**才推进。

RPC 是 JSON-RPC 2.0：`{"jsonrpc":"2.0","id":N,"method":"/api/<name>","params":{...}}`，
`id` 从 0 自增、模 4294967295；网关推送的 `method` 以 `/push/` 开头。

## 保活与重连（实测，不是猜）

- **网关对空闲 TCP 约 60 秒就发 FIN**。直连、经代理都一样，是网关自身行为。
- 每 30 秒发一次请求可跑满 300 秒仍存活；完全不发数据 60 秒断。
- 协议本身没有 ping/pong，`websockets.connect(ping_interval=None)` 必须关掉自带 ping，
  否则与协议帧抢时序，表现为握手偶发失败或长时间收不到数据。
- 自己做应用层保活，两层错开（本项目：WS ping 20s + 应用层 `getDevList` 25s），
  任何一层单独失效都有另一层兜住。
- **断线后重连要重新走完整 passcode 握手** = 需要新的 6 位登录码。
  因此登录码只放内存、绝不落盘、绝不进日志；重连优先复用缓存，被拒立刻把
  「需要重新输入登录码」暴露给 UI，不要静默重试到死。
- 网关对同一来源的连接有限制，**多个客户端同时握手会互相踢掉**。
  所以连接必须收敛到一个常驻协程里排队执行，不能「来一个请求就开一条连接」。
- 长连接生命周期三处必须做对：
  1. `_reader_loop` 开头 `me = asyncio.current_task()`，`finally` 里 `if self._reader is not me: return`
     （旧 reader 不许碰当前状态，否则会把新会话的 `session_established` 置 False、清空新 `_pending`）。
  2. `_hard_close` 里 `task, self._reader = self._reader, None`，`cancel()` 后 `await task`。
  3. 清理（cancel track / close link / 落库 session_close / 清 `last_down_reason`）**必须放 finally**，
     否则 ping loop 抛异常时整段跳过，会话表挂一堆未关闭的孤儿行。
