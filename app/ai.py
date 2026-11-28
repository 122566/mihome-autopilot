"""多协议异步 AI 客户端（支持 OpenAI 兼容 / Anthropic Claude / Google Gemini）。"""
from __future__ import annotations

import json
import re
from typing import Any

import httpx

from . import config

DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
}


class AIError(Exception):
    pass


def _balanced_json(text: str) -> list[str]:
    """从一段文本里抠出所有**括号配平**的 JSON 对象片段。

    不用正则匹配 ```块：实测模型会先给一个 ```json 块、后面又续一段裸 JSON，
    正则只取第一块 → `Extra data: line 22 column 1`。这里改成扫描器：
    从每个 `{` 开始做深度计数（跳过字符串内的括号），配平即是一个候选。
    """
    out: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        if text[i] != "{":
            i += 1
            continue
        depth = 0
        in_str = False
        esc = False
        start = i
        j = i
        while j < n:
            c = text[j]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
            else:
                if c == '"':
                    in_str = True
                elif c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                    if depth == 0:
                        out.append(text[start:j + 1])
                        break
            j += 1
        i = (j + 1) if depth == 0 and j > start else i + 1
    return out


def _repair_truncated(text: str) -> str | None:
    """尝试修补被截断的 JSON（模型撞到 max_tokens 时会吐半截）。

    只做最小修补：补齐未闭合的字符串引号、并把括号按栈补全。
    修不回来就返回 None，让上层给用户一句人话。
    """
    s = text.strip()
    if not s.startswith("{"):
        return None
    stack: list[str] = []
    in_str = False
    esc = False
    for c in s:
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c in "{[":
            stack.append(c)
        elif c in "}]":
            if stack and ((c == "}" and stack[-1] == "{") or (c == "]" and stack[-1] == "[")):
                stack.pop()
            else:
                return None
    if in_str:
        # 结尾停在字符串中间：先把引号闭上
        if s.endswith("\\"):
            s = s[:-1]
        s += '"'
    # 去掉可能残留的尾逗号，再按栈补全括号
    s = re.sub(r",\s*$", "", s.rstrip())
    for opener in reversed(stack):
        s += "}" if opener == "{" else "]"
    return s


def extract_json_object(raw: str) -> dict[str, Any] | None:
    """从模型输出里稳定地取出一个 JSON 对象。

    顺序：① 所有配平片段里挑像「方案」的那个 → ② 去掉围栏再试 →
    ③ 修补截断再试。全失败返回 None（由调用方给用户人话提示）。
    """
    text = str(raw or "")
    if not text.strip():
        return None

    cands = _balanced_json(text)
    # 优先挑带 status/spec/blueprint 键的（这才是我们要的结构）
    def score(o: Any) -> int:
        if not isinstance(o, dict):
            return -1
        s = 0
        if "status" in o:
            s += 3
        if "spec" in o or "blueprint" in o:
            s += 3
        if "triggers" in o or "actions" in o:
            s += 2
        return s

    parsed: list[tuple[int, dict[str, Any]]] = []
    for c in cands:
        try:
            o = json.loads(c)
        except json.JSONDecodeError:
            continue
        if isinstance(o, dict):
            parsed.append((score(o), o))
    if parsed:
        parsed.sort(key=lambda x: x[0], reverse=True)
        return parsed[0][1]

    # 去掉 ``` 围栏后整体再试一次
    nofence = re.sub(r"```(?:json)?", "", text).replace("```", "").strip()
    try:
        o = json.loads(nofence)
        if isinstance(o, dict):
            return o
    except json.JSONDecodeError:
        pass

    # 截断修补
    for candidate in (nofence, text.strip()):
        fixed = _repair_truncated(candidate)
        if fixed:
            try:
                o = json.loads(fixed)
                if isinstance(o, dict):
                    return o
            except json.JSONDecodeError:
                continue
    return None


class AIClient:
    def __init__(self, override: dict[str, Any] | None = None) -> None:
        saved = config.load().get("ai") or {}
        merged = dict(saved)
        if override:
            if override.get("protocol") and override.get("protocol") != saved.get("protocol") and not override.get("base_url"):
                merged.pop("base_url", None)
            for k, v in override.items():
                if v is not None and str(v).strip() != "":
                    merged[k] = v
        self._cfg = merged

    @property
    def protocol(self) -> str:
        p = str(self._cfg.get("protocol") or "openai").strip().lower()
        return p if p in ("openai", "anthropic", "gemini") else "openai"

    @property
    def base_url(self) -> str:
        raw = str(self._cfg.get("base_url") or DEFAULT_BASE_URLS[self.protocol]).strip().rstrip("/")
        return raw or DEFAULT_BASE_URLS[self.protocol]

    @property
    def api_key(self) -> str:
        return str(self._cfg.get("api_key") or "").strip()

    @property
    def model(self) -> str:
        defaults = {
            "openai": "gpt-4o-mini",
            "anthropic": "claude-3-5-sonnet-latest",
            "gemini": "gemini-2.0-flash",
        }
        return str(self._cfg.get("model") or defaults[self.protocol]).strip()

    @property
    def timeout(self) -> float:
        return float(self._cfg.get("timeout") or 90.0)

    def _require_key(self) -> str:
        k = self.api_key
        if not k:
            raise AIError("尚未配置 AI API Key，请先填写或保存后再操作")
        return k

    async def list_models(self) -> list[str]:
        key = self._require_key()
        proto = self.protocol
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                if proto == "gemini":
                    url = f"{self.base_url}/models"
                    r = await client.get(url, params={"key": key})
                elif proto == "anthropic":
                    url = f"{self.base_url}/models"
                    r = await client.get(
                        url,
                        headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                    )
                else:
                    url = f"{self.base_url}/models"
                    r = await client.get(url, headers={"Authorization": f"Bearer {key}"})
        except httpx.HTTPError as exc:
            raise AIError(f"拉取模型列表失败：{exc}") from exc

        if r.status_code >= 400:
            raise AIError(f"拉取模型失败 HTTP {r.status_code}：{r.text[:240]}")

        try:
            data = r.json()
        except ValueError as exc:
            raise AIError(f"模型列表响应非 JSON：{r.text[:200]}") from exc

        models: list[str] = []
        if proto == "gemini":
            for m in data.get("models") or []:
                name = str(m.get("name") or "")
                if name.startswith("models/"):
                    name = name[len("models/"):]
                if name:
                    models.append(name)
        else:
            for m in data.get("data") or []:
                mid = str(m.get("id") or "")
                if mid:
                    models.append(mid)
        return sorted(set(models))

    async def complete(self, messages: list[dict[str, str]], *, temperature: float = 0.2) -> str:
        key = self._require_key()
        proto = self.protocol
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                if proto == "anthropic":
                    sys_parts = [m["content"] for m in messages if m.get("role") == "system"]
                    chat_msgs = [{"role": m["role"], "content": m["content"]} for m in messages if m.get("role") != "system"]
                    payload: dict[str, Any] = {
                        "model": self.model,
                        "max_tokens": 8192,
                        "temperature": temperature,
                        "messages": chat_msgs,
                    }
                    if sys_parts:
                        payload["system"] = "\n\n".join(sys_parts)
                    r = await client.post(
                        f"{self.base_url}/messages",
                        headers={
                            "x-api-key": key,
                            "anthropic-version": "2023-06-01",
                            "Content-Type": "application/json",
                        },
                        json=payload,
                    )
                elif proto == "gemini":
                    sys_parts = [m["content"] for m in messages if m.get("role") == "system"]
                    contents = []
                    for m in messages:
                        if m.get("role") == "system":
                            continue
                        role = "model" if m.get("role") == "assistant" else "user"
                        contents.append({"role": role, "parts": [{"text": m["content"]}]})
                    payload = {
                        "contents": contents,
                        "generationConfig": {"temperature": temperature},
                    }
                    if sys_parts:
                        payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(sys_parts)}]}
                    r = await client.post(
                        f"{self.base_url}/models/{self.model}:generateContent",
                        params={"key": key},
                        headers={"Content-Type": "application/json"},
                        json=payload,
                    )
                else:
                    r = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                        json={"model": self.model, "messages": messages, "temperature": temperature},
                    )
        except httpx.HTTPError as exc:
            raise AIError(f"请求 AI 接口失败：{exc}") from exc

        if r.status_code >= 400:
            raise AIError(f"AI 接口返回 HTTP {r.status_code}：{r.text[:240]}")

        try:
            data = r.json()
            if proto == "anthropic":
                blocks = data.get("content") or []
                return "".join(str(b.get("text") or "") for b in blocks if b.get("type") == "text").strip()
            if proto == "gemini":
                parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
                return "".join(str(p.get("text") or "") for p in parts).strip()
            return str(data["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, ValueError, TypeError) as exc:
            raise AIError(f"解析 AI 响应失败：{r.text[:200]}") from exc

    async def complete_json(self, messages: list[dict[str, str]], *, temperature: float = 0.1) -> dict[str, Any]:
        raw = await self.complete(messages, temperature=temperature)
        obj = extract_json_object(raw)
        if obj is None:
            # 报错里**只给模型输出的开头和结尾**，绝不把整段上下文糊给用户 ——
            # 用户看到的是「AI 未返回合法 JSON: 185台设备...」这种满屏噪音，
            # 完全不知道该怎么办。这里给出可操作的话。
            head = (raw or "").strip()[:120].replace("\n", " ")
            tail = (raw or "").strip()[-120:].replace("\n", " ")
            raise AIError(
                "AI 这次没有按格式返回方案（可能输出被截断了）。"
                "请把需求说得更具体一点再试，或者一次只描述一个自动化。\n"
                f"（模型输出开头：{head}… 结尾：…{tail}）"
            )
        if not isinstance(obj, dict):
            raise AIError("AI 返回的 JSON 顶层不是对象，无法解析成方案。请再试一次。")
        return obj

    async def test_connection(self) -> dict[str, Any]:
        txt = await self.complete([{"role": "user", "content": "Reply with OK only."}], temperature=0)
        return {"ok": True, "protocol": self.protocol, "model": self.model, "reply": txt[:40]}
