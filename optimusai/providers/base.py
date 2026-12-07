"""Interface commune des providers LLM."""
from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from typing import Any

import httpx

from ..types import LLMResponse

RETRY_STATUS = {408, 409, 429, 500, 502, 503, 504, 529}


class ProviderError(RuntimeError):
    pass


class LLMProvider(ABC):
    name: str = "base"

    def __init__(self, *, api_key: str | None, base_url: str, model: str, timeout: float = 300.0):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self._client: httpx.AsyncClient | None = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.timeout)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @abstractmethod
    async def _request(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
        model: str, temperature: float, max_tokens: int,
    ) -> LLMResponse: ...

    @abstractmethod
    async def list_models(self) -> list[str]: ...

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        retries: int = 3,
    ) -> LLMResponse:
        """Appel avec reprise (backoff exponentiel) sur erreurs transitoires.

        Ne lève jamais : une erreur définitive devient une réponse finish_reason="error".
        """
        model = model or self.model
        delay = 1.0
        last = "erreur inconnue"
        for attempt in range(retries + 1):
            try:
                return await self._request(messages, tools, model, temperature, max_tokens)
            except httpx.HTTPStatusError as e:
                last = f"{self.name} HTTP {e.response.status_code}: {e.response.text[:400]}"
                if e.response.status_code not in RETRY_STATUS or attempt == retries:
                    break
            except (httpx.TransportError, asyncio.TimeoutError) as e:
                last = f"{self.name} réseau: {type(e).__name__}: {e}"
                if attempt == retries:
                    break
            except ProviderError as e:
                last = str(e)
                break
            await asyncio.sleep(delay)
            delay = min(delay * 2, 20)
        return LLMResponse(content=last, finish_reason="error")
