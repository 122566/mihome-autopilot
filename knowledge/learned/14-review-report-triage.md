# 逐条实测 agy 审查报告：11 项 P0 里 8 项成立

2026-11-29 收到一份 17k 行项目的审查报告，列了 11 项 P0、13 项 P1。
**不能照单全收** —— 逐条实测后：8 项真、3 项不成立或过重。

这份文件记录「怎么判断一条审查结论值不值得改」。

---

## 一、先复现，再动手

判据只有一条：**能不能写出一段代码，让它在修复前失败、修复后通过**。

不能复现的，就是「听起来对」的建议，不是缺陷。

### 真成立（8 项）

| # | 缺陷 | 复现方式 |
|---|---|---|
| 1 | 聊天「确认执行」100% 失败 | `issue_pending` 后原样回传 → `提交的方案内容与生成时不一致` |
| 2 | 回滚误删用户自动化 | 网关侧因分歧跳过 → `restored/failed` 都空 → 走进 `delete_managed` |
| 3 | XSS（多处未转义） | `data-name="${h.name}"` 一个引号就能逃逸属性 |
| 4 | 改 base_url 会带上已存 Key | `AIClient(override={"base_url":"https://attacker/v1"})` → `api_key` 仍是真值 |
| 5 | MCP 路径可绕过鉴权 | `config.save({"mcp":{"path":"/healthz"}})` 被接受 |
| 6 | 续接聊天流漏 Authorization | `fetch()` 没 headers，开口令后必 401 |
| 8 | 场景缺 `value_format` | c2g/g2c 两个分支都没有，mihome_only 有 |
| 9 | SSE 25s 空闲超时失效 | `last_ev` 在过滤空行**之前**刷新，心跳也算活着 |
| 10 | 事件循环被同步阻塞 | `find_hubs()` 没包 `to_thread`（同函数里 `fetch_passcode` 包了） |
| 11 | passcode 并发竞态 | `_PASSCODE_AT` 在请求**前**写入并释放锁 |

### 不成立 / 过重（3 项）

| # | 报告说法 | 实测结论 |
|---|---|---|
| 7 | 网关图缺 `[AP]` 前缀校验 | 编译侧 `_with_prefix` 到处都在用，**不可能**产出无前缀图。属防御性缺失，不是 bug |
| 8 前半 | `type=0` 是错的 | 实测家里 **85 条 type=0、41 条 type=1**，两种都合法。错的是缺 `value_format` |
| 4 定级 | 列为 P0「可套取 Key」 | `/api/ai/models` 受全局口令保护。**前提是先有口令**，属 P1 |

**关键教训**：报告的「定级」不等于「风险」。要看**触发前提**——
需要先有口令才能利用的，就不是 P0。

---

## 二、最有价值的发现是报告没提的那个

按报告修完 `value_format`，去真部署验证 —— **还是失败**：

```
scene action payload desc invalid
  func: ...SceneEditHandle.CheckActionTypePayload, scene_edit.go:4662
```

根因是我们自己的 bug，报告完全没看到：

```python
# 错：把推送当成"设备命令"
{"command": "push", "value": txt}, protocol_type=1

# 对：从家里 126 条真实场景抄出来的结构
{"title": "智能通知", "desc": txt}, protocol_type=2
```

**修复后真部署成功**，云端回读确认数据完整。

这条说明：**静态审查看不到「结构对不对」，只有真跑一次才知道。**
凡是有「写入外部系统」的路径，审查报告最多指出可疑，最终必须实测。

---

## 三、一个容易忽略的云端行为

部署成功后回读，发现 `payload_json` 变成 `null`，内容跑到了 `payload` 字符串里：

```json
{
  "payload": "{\"delay_time\":0, \"desc\":\"...\", \"title\":\"智能通知\"}",
  "payload_json": null
}
```

**不是数据丢了** —— 云端写时收 json、读时给字符串。判断「写成功没有」时
不能因为 `payload_json` 是 null 就以为失败。

同理 `type`/`value_format` 回读变成 0（我们发的 1）：云端会按场景实际语义规范化。
**回读值 ≠ 写入值，只要语义对就算成功。**

---

## 四、写回归测试的两个坑

### 坑 1：`inspect.getsource` 会读到注释

```python
src = inspect.getsource(chat_ai)
src.index("last_ev = now")   # ← 先命中的是注释里那句
```

我在注释里写「原来无条件 `last_ev = now`」，测试就断言到了注释上。

**修法**：断言源码时先剔除注释行。

```python
code = "\n".join(ln for ln in src.split("\n") if not ln.strip().startswith("#"))
```

### 坑 2：断言文案而不是断言行为

`config.save({"mcp":{"path":"/api/healthz"}})` 报的是
「不能占用 /api」而不是「不需要口令」——**两道防线都有效**，只是文案不同。
按文案断言会假失败。

**修法**：按「被拒了」断言，或者按路径分类分别断言对应文案。

---

## 五、可复用的排查顺序

1. **先测单点耗时 / 单点行为**，别靠读代码猜
   （这次就是靠 curl 各接口耗时，分出「连接慢」和「列表慢」是两件事）
2. **复现优先于修复**：写出失败用例，再动手
3. **修完必须真跑一次**（涉及外部系统时）
4. **报告里的定级要按「触发前提」重新评估**
5. **留意报告没提但实测暴露的问题** —— 那往往才是真痛点
