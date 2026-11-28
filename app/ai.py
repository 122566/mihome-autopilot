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
                        "max_tokens": 4096,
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
        cleaned = raw.strip()
        m = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
        if m:
            cleaned = m.group(1).strip()
        try:
            obj = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise AIError(f"AI 未返回合法 JSON：{raw[:240]}") from exc
        if not isinstance(obj, dict):
            raise AIError("AI 返回 JSON 顶层必须是对象")
        return obj

    async def test_connection(self) -> dict[str, Any]:
        txt = await self.complete([{"role": "user", "content": "Reply with OK only."}], temperature=0)
        return {"ok": True, "protocol": self.protocol, "model": self.model, "reply": txt[:40]}
