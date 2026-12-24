"""
大模型客户端（OpenAI 兼容协议）。

为什么用「OpenAI 兼容」而不是直接绑某一家 SDK：
通义千问、DeepSeek、Kimi、智谱、本地 vLLM / Ollama，全都实现了 /v1/chat/completions 这套接口。
只要按这个协议写，换模型只是改 .env 里两行（BASE_URL + MODEL），业务代码一行不动。
这就是"面向协议编程"的实际收益 —— 把厂商差异挡在外面。

没有 API Key 时会抛 LLMNotConfigured，由上层（mock_engine）接管降级，
不会让整个系统挂掉。
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from .config import settings


class LLMError(RuntimeError):
    """大模型调用失败（网络、鉴权、限流、返回格式异常都归到这里）。"""


class LLMNotConfigured(LLMError):
    """没配置 API Key —— 这是一个预期内的状态，上层要降级而不是报错给用户。"""


class LLMClient:
    """对大模型 HTTP 接口的薄封装。"""

    def __init__(self) -> None:
        self.api_key = settings.LLM_API_KEY.strip()
        self.base_url = settings.LLM_BASE_URL.rstrip("/")
        self.model = settings.LLM_MODEL

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
        model: str | None = None,
        timeout: float | None = None,
    ) -> str:
        """
        发起一次对话补全，返回纯文本内容。

        json_mode=True 时会请求模型输出 JSON（response_format）。
        注意：不是所有兼容接口都支持这个参数，所以下面有"失败自动去掉重试"的兜底，
        宁可多一次请求，也不能因为某个网关不支持就直接失败。
        """
        if not self.enabled:
            raise LLMNotConfigured("未配置 LLM_API_KEY")

        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            # model 传了就用传的（比如视觉模型 / 测试时用更短的超时），否则用默认对话模型
            "model": model or self.model,
            "messages": messages,
            "temperature": settings.LLM_TEMPERATURE if temperature is None else temperature,
            "max_tokens": max_tokens or settings.LLM_MAX_TOKENS,
        }
        if json_mode:
            # 强约束模型只吐 JSON，省掉后面"从散文里抠 JSON"的脏活
            payload["response_format"] = {"type": "json_object"}

        try:
            async with httpx.AsyncClient(timeout=timeout or settings.LLM_TIMEOUT) as client:
                resp = await client.post(url, json=payload, headers=headers)

                # 400 大概率是网关不认 response_format，去掉再试一次
                if resp.status_code == 400 and json_mode:
                    payload.pop("response_format", None)
                    resp = await client.post(url, json=payload, headers=headers)

                if resp.status_code != 200:
                    raise LLMError(f"HTTP {resp.status_code}: {resp.text[:300]}")

                data = resp.json()
                return data["choices"][0]["message"]["content"] or ""

        except httpx.TimeoutException as e:
            raise LLMError(f"大模型请求超时（{timeout or settings.LLM_TIMEOUT}s），可调小 max_tokens 或换更快的模型") from e
        except (KeyError, IndexError, json.JSONDecodeError) as e:
            # 返回体结构不符合 OpenAI 协议，通常是把 base_url 配错了（少了 /v1 之类）
            raise LLMError(f"大模型返回格式异常，请检查 BASE_URL 是否包含 /v1：{e}") from e
        except httpx.HTTPError as e:
            raise LLMError(f"网络错误：{e}") from e

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """
        文本转向量，给 Milvus 做语义检索用。

        批量是一次性发所有文本。部分厂商对单次条数有限制（如通义千问一次最多 25 条），
        所以这里按 10 条一批切分，牺牲一点速度换稳定。
        """
        if not settings.embedding_enabled:
            raise LLMNotConfigured("未配置 EMBEDDING_API_KEY")

        url = f"{settings.EMBEDDING_BASE_URL.rstrip('/')}/embeddings"
        headers = {
            "Authorization": f"Bearer {settings.EMBEDDING_API_KEY}",
            "Content-Type": "application/json",
        }

        out: list[list[float]] = []
        batch_size = 10
        async with httpx.AsyncClient(timeout=60.0) as client:
            for i in range(0, len(texts), batch_size):
                batch = texts[i:i + batch_size]
                payload = {"model": settings.EMBEDDING_MODEL, "input": batch}
                resp = await client.post(url, json=payload, headers=headers)
                if resp.status_code != 200:
                    raise LLMError(f"Embedding 失败 HTTP {resp.status_code}: {resp.text[:200]}")
                data = resp.json()["data"]
                # 接口不保证按输入顺序返回，按 index 排序更稳妥
                data.sort(key=lambda x: x.get("index", 0))
                out.extend([item["embedding"] for item in data])
        return out


# 全局单例
llm_client = LLMClient()
