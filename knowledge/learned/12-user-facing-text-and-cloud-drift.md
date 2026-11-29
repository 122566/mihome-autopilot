# 界面文案与「本地记录 vs 云端现实」

2026-11-29 13:57 用户报两个问题，都是**界面在说内部的话**：

1. 预览页触发条件直接糊出 JSON
2. 米家 App 里删了自动化，网页仍显示「已启用」

---

## 1. 结构体值不能直接 `str()` 给用户看

**现象**（用户截图原文）：

```
触发条件
「小米书房无线开关（双开）」= {'sub_props': {'attr': [{'key':
'prop.xiaomi.remote.mcn002.2.2', 'value': 1, 'value_type': 1}],
'express': 0}}
```

数据是对的 —— 那确实是「单击右键」在米家协议里的真实表示。
但**内部实现细节不该出现在任何面向用户的位置**。

**根因**：`_fmt_val()` 只处理了 `bool`，其余一律 `str(v)`。
遥控器按键的 value 是 `sub_props` 结构体，于是 `str(dict)` 原样上屏。

**修法两层**：

```python
def _fmt_val(v):
    if isinstance(v, bool):  return "是" if v else "否"
    if isinstance(v, dict):
        sub = (v.get("sub_props") or {}).get("attr") or []
        if sub: return f"按键 {sub[0].get('value')}"
        return "变化"
    if isinstance(v, (list, tuple)): return "、".join(_fmt_val(x) for x in v)
    return str(v)
```

再加一层 `_human_trigger()`：**优先用节点名**（米家 TCA 的 `name` 本来就是中文文案
「单击右键」「灯开」），而不是拿 value 去拼。

结果：`「小米书房无线开关（双开） 单击右键」`

**判据**：面向用户的文本，凡是从协议结构体派生的，都必须有一层翻译。
`str(dict)` / `json.dumps` 出现在 UI 路径上就是 bug，不是「调试信息」。

---

## 2. 本地台账只知道「我建过」，不知道「现在还活着」

**现象**：用户在米家 App 里手动删掉 `[AP] 书房无线开关右键单击开书房灯`，
网页列表仍显示绿色「已启用」，还能点「停用/回滚」。

**根因**：`/api/automations` 只 `store.list_managed_automations()`，**从不回云端核对**。
`mihome_scene_id` 记着一个已经不存在的场景 id。

这是**单侧真相**问题：数据库是「我做过什么」的账本，不是「现在是什么」的事实源。
凡是外部系统可以单方面改变的状态，本地台账都必须回源核对。

**修法**：

```python
@app.get("/api/automations")
async def automations_list(verify: bool = True):
    items = store.list_managed_automations()
    scenes = await asyncio.to_thread(xiaomi_cloud.scene_list, home_id)
    alive = {str(s["scene_id"]) for s in scenes}
    for m in items:
        sid = str(m.get("mihome_scene_id") or "")
        if not sid:                 m["verify_state"] = "gateway"   # 中枢侧规则，不适用
        elif sid in alive:          m["verify_state"] = "alive"
        else:
            m["verify_state"] = "gone"; m["gone"] = True
            store.mark_managed_gone(m["id"])
```

界面：`gone` 时状态列显示「米家里已删除」，操作列只剩「清理记录」
（不再给「停用/启用」——那些按钮会去改一个不存在的场景，只会报错）。

**三个必须守住的边界**：

| 情况 | 处理 | 理由 |
|---|---|---|
| 云端查不到这个 scene_id | 标 `gone` + 落库 | 用户在米家删了 |
| 云端**连不上** | 标 `unknown`，不落库 | 查不了 ≠ 已删除，误报更糟 |
| 记录没有 scene_id | 标 `gateway` | 中枢侧规则，云端本来就没有 |

**为什么用 `gone` 而不是复用 `deleted`**：
`deleted` 会被 `learning.scan_user_feedback` 当成「用户不满意」去学偏好
（见 `11-ai-prompt-blind-spots.md` §3）。用户在米家删的属于**外部变更**，
不该反过来教系统「这家人不喜欢这类自动化」。

**判据**：任何本地缓存的外部状态，都要问一句
「如果对方在我们背后改了，我怎么知道？」答不上来就必须回源核对。

---

## 3. 这类 bug 的共同点

两个问题都不是「算错了」，而是**把内部表示直接交给了用户**：

- 一个交出了协议结构体（该翻译没翻译）
- 一个交出了过期快照（该核对没核对）

共同判据：**界面上的每一句话，都要能回答「用户能拿它做什么判断？」**
`{'sub_props': ...}` 回答不了；「已启用」在场景已删时是**错的**，比不显示更糟。
