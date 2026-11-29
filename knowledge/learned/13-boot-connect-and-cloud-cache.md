# 「连接报错 + 很慢」：两个独立故障

2026-11-29 14:02 用户报「连接报错，而且现在连接很慢」，截图是「还没连上」。

拆开是两个**互不相干**的问题，都容易被误判成一个：

| 表象 | 真实原因 |
|---|---|
| 「还没连上」 | 服务重启后**没人去连**，不是网关坏了 |
| 「很慢」 | 每次刷新都在**实时打米家云** |

关键证据：手动点连接只花 **0.8 秒**就通了 —— 网关一直是好的。

---

## 1. 「从未连过」和「连过又断」是两种状态，重连逻辑只覆盖了后者

`gateway._schedule_reconnect()` 的调用点在**连接断开**的处理分支里：

```python
except ...:
    self._state = "disconnected"
    self._schedule_reconnect()      # ← 只有「断」才排重连
```

服务重启后状态是「从未连过」，走不到这个分支 → 重连循环**根本没启动**。
页面就永远停在「还没连上」，用户只能手动点。

**修法**：进程启动时主动补一次。

```python
async def _boot_connect_gateway():
    await asyncio.sleep(_BOOT_CONNECT_DELAY)   # 先让 lifespan yield
    if gw_manager().status().get("connected"):  return   # 已连就不折腾
    if not xiaomi_cloud.logged_in():           return   # 没登录连也白连
    await autopilot_link.auto_connect(reason="boot")
```

四个必须守住的点：

| 条件 | 处理 | 理由 |
|---|---|---|
| 已经连着 | 直接返回 | 每次连接都要向云端要新登录码，重复连会把码顶掉 |
| 米家未登录 | 直接返回 | 连不上，还会把云端接口打爆 |
| 连接抛异常 | 吞掉，只记日志 | **不能拖垮启动** —— 应用起不来，用户连手动连的机会都没有 |
| 延迟 1 秒再连 | `_BOOT_CONNECT_DELAY` | 别挡住 lifespan，应用先就绪 |

**判据**：「自动重连」只解决「曾经连上」的场景。
「首次连接」是另一条路径，必须有独立的触发点（进程启动 / 用户登录成功）。

---

## 2. 页面每次刷新都在打云端接口

实测（2026-11-29）：

| 接口 | 耗时 | 原因 |
|---|---|---|
| `/api/overview/automations` | 0.99s | 实时 `GetSceneList` |
| `/api/automations` | 0.42s | 实时 `GetSceneList`（做存活性核对） |
| `/api/health/overview` | 0.009s | 命中缓存 |
| `/api/xiaomi/status` | 0.004s | 纯本地 |

一次刷新同时命中前两个 → **1.4s+**，网络差时更久。
问题在于把米家云当本地数据库用了。

**修法**：给 `scene_list` 加短 TTL 缓存（20s）。

```python
_SCENE_CACHE: dict[str, tuple[float, list[dict]]] = {}
_SCENE_CACHE_TTL = 20.0

def scene_list(home_id, *, use_cache=True):
    if use_cache:
        hit = _SCENE_CACHE.get(home_id)
        if hit and time.time() - hit[0] < _SCENE_CACHE_TTL:
            return hit[1]
    items = _api(...)
    if use_cache:
        _SCENE_CACHE[home_id] = (time.time(), items)
    return items
```

效果：

| 接口 | 冷 | 热 | 提升 |
|---|---|---|---|
| `/api/overview/automations` | 1.13s | **0.049s** | 23× |
| `/api/automations` | 0.42s | **0.004s** | 105× |

**为什么 TTL 用 20 秒而不是更长**：场景列表是低频变化数据（用户改自动化才变），
但「刚改完看不到变化」比「慢一秒」更让人困惑。20 秒够覆盖一次刷新里的多个请求，
又短到不会让人怀疑没生效。

**缓存必须配失效**。三个写操作之后都要清：

```python
scene_edit(...)        → invalidate_scene_cache()
scene_set_status(...)  → invalidate_scene_cache()   # enable 状态也在列表里
scene_delete(...)      → invalidate_scene_cache()
```

漏掉任何一个，用户改完就会看到旧数据，而且**会怀疑改动没成功** ——
那比慢更糟。

**判据**：缓存的三要素缺一不可 ——
① TTL ② 写后失效 ③ 绕过开关（`use_cache=False`，需要绝对新鲜数据时用）。
只有 TTL 没有失效 = 定时炸弹。

---

## 3. 这次为什么容易误判

用户说的是一件事（「连接报错 + 很慢」），实际是两件：

- 看到「还没连上」→ 以为是网络/网关故障 → 实际是**没人发起连接**
- 感觉慢 → 以为是连接慢 → 实际是**列表接口慢**

**排查顺序应该是先测单点耗时**：

```bash
for ep in /api/overview/automations /api/automations /api/health/overview; do
  curl -s -o /dev/null -w "$ep %{time_total}s\n" "http://127.0.0.1:8799$ep"
done
```

一眼就能分出「哪个接口慢」和「连接本身慢不慢」。
这次就是靠这个发现：连接 0.8s（快），列表 1.13s（慢），两个问题各归各位。
