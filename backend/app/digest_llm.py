"""Lightweight async BYO LLM client for AI Digest generation (OpenAI-compatible, DeepSeek, Anthropic, Gemini)."""

from __future__ import annotations

import logging
import urllib.parse
from dataclasses import dataclass
from typing import Any

import httpx

from .url_safety import URLValidationError, validate_llm_base_url_async

logger = logging.getLogger(__name__)

SUPPORTED_LLM_PROVIDERS = ("openai", "deepseek", "anthropic", "gemini")
REASONING_EFFORT_LEVELS = ("default", "none", "low", "medium", "high", "max")
PROFILE_REASONING_EFFORT_LEVELS = ("inherit", *REASONING_EFFORT_LEVELS)

DEFAULT_LLM_MODELS: dict[str, str] = {
    "openai": "gpt-4o-mini",
    "deepseek": "deepseek-flash",
    "anthropic": "claude-3-5-haiku-latest",
    "gemini": "gemini-2.5-flash",
}

DEFAULT_LLM_BASE_URLS: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "anthropic": "https://api.anthropic.com",
    "gemini": "https://generativelanguage.googleapis.com",
}

OPENAI_DEEPSEEK_THINKING_MAX_TOKENS: dict[str, int] = {
    "low": 4096,
    "medium": 4096,
    "high": 6144,
    "max": 8192,
}

ANTHROPIC_THINKING_BUDGETS: dict[str, int] = {
    "low": 1024,
    "medium": 2048,
    "high": 4096,
    "max": 8192,
}

GEMINI_THINKING_BUDGETS: dict[str, int] = {
    "low": 1024,
    "medium": 2048,
    "high": 4096,
    "max": 8192,
}


class DigestLLMError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass
class DigestLLMResult:
    provider: str
    model: str
    markdown: str
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_effort: str = "default"


def sanitize_api_key(raw: str | None) -> str:
    clean = str(raw or "").strip()
    if clean.lower().startswith("bearer "):
        clean = clean[7:].strip()
    return clean


def normalize_provider(raw: str | None) -> str:
    val = str(raw or "").strip().lower()
    if val in SUPPORTED_LLM_PROVIDERS:
        return val
    return ""


def normalize_reasoning_effort(raw: str | None, *, allow_inherit: bool = False) -> str:
    val = str(raw or "").strip().lower()
    allowed = PROFILE_REASONING_EFFORT_LEVELS if allow_inherit else REASONING_EFFORT_LEVELS
    if val in allowed:
        return val
    return ""


def is_deepseek_base_url(base_url: str | None) -> bool:
    """Return True if `base_url` targets DeepSeek's API host (e.g. api.deepseek.com)."""
    try:
        parsed = urllib.parse.urlparse(str(base_url or "").strip())
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        return host == "api.deepseek.com" or host.endswith(".deepseek.com")
    except Exception:
        return False


def _is_openai_official_base_url(base_url: str | None) -> bool:
    try:
        parsed = urllib.parse.urlparse(str(base_url or "").strip())
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        return host == "api.openai.com"
    except Exception:
        return False


def default_model_for(provider: str) -> str:
    return DEFAULT_LLM_MODELS.get(provider, DEFAULT_LLM_MODELS["openai"])


def default_base_url_for(provider: str) -> str:
    return DEFAULT_LLM_BASE_URLS.get(provider, DEFAULT_LLM_BASE_URLS["openai"])


class DigestLLMClient:
    """Async httpx client supporting OpenAI-compatible, DeepSeek, Anthropic Messages, and Gemini GenerateContent APIs."""

    def __init__(self, *, http_client: httpx.AsyncClient | None = None, timeout: float = 120.0) -> None:
        self._external_client = http_client
        self.timeout = timeout

    def _get_client(self) -> tuple[httpx.AsyncClient, bool]:
        if self._external_client is not None:
            return self._external_client, False
        return httpx.AsyncClient(timeout=self.timeout, follow_redirects=False), True

    async def generate_markdown(
        self,
        *,
        provider: str,
        api_key: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        base_url: str | None = None,
        max_tokens: int = 1800,
        reasoning_effort: str = "default",
        allow_private_base_url: bool = False,
    ) -> DigestLLMResult:
        prov = normalize_provider(provider)
        if not prov:
            raise DigestLLMError(
                f"Unsupported LLM provider '{provider}'. Choose openai, deepseek, anthropic, or gemini.",
                status_code=400,
            )
        effort = normalize_reasoning_effort(reasoning_effort)
        if not effort:
            raise DigestLLMError(
                f"Unsupported reasoning_effort '{reasoning_effort}'. Choose default, none, low, medium, high, or max.",
                status_code=400,
            )
        clean_key = sanitize_api_key(api_key)
        if not clean_key:
            raise DigestLLMError("AI Digest LLM API key is not configured.", status_code=400)

        resolved_model = (model or "").strip() or default_model_for(prov)
        resolved_base = (base_url or "").strip().rstrip("/") or default_base_url_for(prov)

        try:
            resolved_base = await validate_llm_base_url_async(
                resolved_base,
                allow_private=allow_private_base_url,
            )
        except URLValidationError as exc:
            raise DigestLLMError(str(exc), status_code=400) from exc

        client, should_close = self._get_client()
        try:
            if prov in ("openai", "deepseek"):
                return await self._call_openai(
                    client,
                    provider=prov,
                    base_url=resolved_base,
                    api_key=clean_key,
                    model=resolved_model,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    max_tokens=max_tokens,
                    reasoning_effort=effort,
                )
            if prov == "anthropic":
                return await self._call_anthropic(
                    client,
                    base_url=resolved_base,
                    api_key=clean_key,
                    model=resolved_model,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    max_tokens=max_tokens,
                    reasoning_effort=effort,
                )
            return await self._call_gemini(
                client,
                base_url=resolved_base,
                api_key=clean_key,
                model=resolved_model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                max_tokens=max_tokens,
                reasoning_effort=effort,
            )
        finally:
            if should_close:
                await client.aclose()

    async def _call_openai(
        self,
        client: httpx.AsyncClient,
        *,
        provider: str,
        base_url: str,
        api_key: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        reasoning_effort: str,
    ) -> DigestLLMResult:
        url = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        use_deepseek_protocol = provider == "deepseek" or is_deepseek_base_url(base_url)
        provider_label = "DeepSeek" if use_deepseek_protocol else "OpenAI-compatible"

        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }

        if use_deepseek_protocol:
            if reasoning_effort == "default":
                payload["temperature"] = 0.3
                payload["max_tokens"] = max_tokens
            elif reasoning_effort == "none":
                payload["temperature"] = 0.3
                payload["max_tokens"] = max_tokens
                payload["thinking"] = {"type": "disabled"}
            else:
                # DeepSeek thinking enabled: omit temperature and raise max_tokens so CoT never truncates final digest
                payload["thinking"] = {"type": "enabled"}
                payload["reasoning_effort"] = reasoning_effort
                payload["max_tokens"] = max(max_tokens, OPENAI_DEEPSEEK_THINKING_MAX_TOKENS[reasoning_effort])
        else:
            use_max_completion = _is_openai_official_base_url(base_url) and reasoning_effort != "default"
            token_key = "max_completion_tokens" if use_max_completion else "max_tokens"
            if reasoning_effort == "default":
                payload["temperature"] = 0.3
                payload["max_tokens"] = max_tokens
            elif reasoning_effort == "none":
                payload["temperature"] = 0.3
                payload["reasoning_effort"] = "none"
                payload[token_key] = max_tokens
            else:
                # OpenAI reasoning models reject non-default temperature; map "max" -> "high" for broad compatibility
                payload["reasoning_effort"] = "high" if reasoning_effort == "max" else reasoning_effort
                payload[token_key] = max(max_tokens, OPENAI_DEEPSEEK_THINKING_MAX_TOKENS[reasoning_effort])

        resp = await self._post(client, url, headers=headers, payload=payload, provider_label=provider_label)
        data = resp.json()
        choices = data.get("choices") or []
        if not choices or not isinstance(choices, list):
            raise DigestLLMError(f"{provider_label} returned no completion choices.", status_code=502)
        first_choice = choices[0] if isinstance(choices[0], dict) else {}
        message = first_choice.get("message") or {}
        content = message.get("content")
        # Explicitly read only `message.content` (never `reasoning_content`) so internal chain-of-thought never leaks
        if isinstance(content, list):
            text = "".join(
                str(part.get("text") or "")
                for part in content
                if isinstance(part, dict)
                and not part.get("thought")
                and part.get("type") not in {"thinking", "reasoning"}
            ).strip()
        else:
            text = str(content or "").strip()
        if not text:
            has_reasoning = bool(str(message.get("reasoning_content") or "").strip())
            finish_reason = str(first_choice.get("finish_reason") or "").lower()
            if has_reasoning or finish_reason == "length":
                raise DigestLLMError(
                    f"{provider_label} returned empty digest content because reasoning exhausted max_tokens. "
                    "Try a lower Reasoning Level or shorter digest style.",
                    status_code=502,
                )
            raise DigestLLMError(f"{provider_label} returned an empty digest response.", status_code=502)
        usage = data.get("usage") or {}
        return DigestLLMResult(
            provider=provider,
            model=str(data.get("model") or model),
            markdown=text,
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            reasoning_effort=reasoning_effort,
        )

    async def _call_anthropic(
        self,
        client: httpx.AsyncClient,
        *,
        base_url: str,
        api_key: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        reasoning_effort: str,
    ) -> DigestLLMResult:
        if base_url.endswith("/v1/messages"):
            url = base_url
        elif base_url.endswith("/v1"):
            url = f"{base_url}/messages"
        else:
            url = f"{base_url}/v1/messages"
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        payload: dict[str, Any] = {
            "model": model,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        if reasoning_effort in ANTHROPIC_THINKING_BUDGETS:
            budget = ANTHROPIC_THINKING_BUDGETS[reasoning_effort]
            payload["thinking"] = {"type": "enabled", "budget_tokens": budget}
            payload["max_tokens"] = budget + max(max_tokens, 2048)
        else:
            payload["max_tokens"] = max_tokens
            payload["temperature"] = 0.3

        resp = await self._post(client, url, headers=headers, payload=payload, provider_label="Anthropic")
        data = resp.json()
        blocks = data.get("content") or []
        # Extract strictly `type == "text"` blocks so `type == "thinking"` blocks never leak into the digest
        parts = [
            str(b.get("text") or "")
            for b in blocks
            if isinstance(b, dict) and b.get("type") == "text"
        ]
        text = "\n".join(p for p in parts if p).strip()
        if not text:
            has_thinking = any(
                isinstance(b, dict) and b.get("type") in {"thinking", "redacted_thinking"} for b in blocks
            )
            if has_thinking or str(data.get("stop_reason") or "").lower() == "max_tokens":
                raise DigestLLMError(
                    "Anthropic exhausted max_tokens during thinking before producing final digest content. "
                    "Try a lower Reasoning Level or shorter digest style.",
                    status_code=502,
                )
            raise DigestLLMError("Anthropic returned an empty digest response.", status_code=502)
        usage = data.get("usage") or {}
        return DigestLLMResult(
            provider="anthropic",
            model=str(data.get("model") or model),
            markdown=text,
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            reasoning_effort=reasoning_effort,
        )

    async def _call_gemini(
        self,
        client: httpx.AsyncClient,
        *,
        base_url: str,
        api_key: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        reasoning_effort: str,
    ) -> DigestLLMResult:
        clean_model = model.removeprefix("models/")
        encoded_model = urllib.parse.quote(clean_model, safe="-._")
        if ":generateContent" in base_url:
            url = base_url
        elif base_url.endswith("/v1beta"):
            url = f"{base_url}/models/{encoded_model}:generateContent"
        else:
            url = f"{base_url}/v1beta/models/{encoded_model}:generateContent"
        headers = {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        gen_config: dict[str, Any] = {
            "temperature": 0.3,
            "maxOutputTokens": max_tokens,
        }
        if reasoning_effort == "none":
            gen_config["thinkingConfig"] = {"thinkingBudget": 0}
        elif reasoning_effort in GEMINI_THINKING_BUDGETS:
            budget = GEMINI_THINKING_BUDGETS[reasoning_effort]
            gen_config["thinkingConfig"] = {"thinkingBudget": budget}
            gen_config["maxOutputTokens"] = budget + max(max_tokens, 2048)

        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_config,
        }
        resp = await self._post(client, url, headers=headers, payload=payload, provider_label="Gemini")
        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates or not isinstance(candidates, list):
            raise DigestLLMError("Gemini returned no candidates.", status_code=502)
        first_candidate = candidates[0] if isinstance(candidates[0], dict) else {}
        content = first_candidate.get("content") or {}
        parts = content.get("parts") or []
        # Skip any part marked with `"thought": true` so internal reasoning never appears in the digest
        text = "".join(
            str(p.get("text") or "")
            for p in parts
            if isinstance(p, dict) and not p.get("thought")
        ).strip()
        if not text:
            has_thought = any(isinstance(p, dict) and p.get("thought") for p in parts)
            if has_thought or str(first_candidate.get("finishReason") or "").upper() == "MAX_TOKENS":
                raise DigestLLMError(
                    "Gemini exhausted maxOutputTokens during thinking before producing final digest content. "
                    "Try a lower Reasoning Level or shorter digest style.",
                    status_code=502,
                )
            raise DigestLLMError("Gemini returned an empty digest response.", status_code=502)
        usage = data.get("usageMetadata") or {}
        return DigestLLMResult(
            provider="gemini",
            model=str(data.get("modelVersion") or clean_model),
            markdown=text,
            input_tokens=int(usage.get("promptTokenCount") or 0),
            output_tokens=int(usage.get("candidatesTokenCount") or 0),
            reasoning_effort=reasoning_effort,
        )

    async def _post(
        self,
        client: httpx.AsyncClient,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
        provider_label: str,
    ) -> httpx.Response:
        try:
            resp = await client.post(url, json=payload, headers=headers, follow_redirects=False)
        except httpx.TimeoutException as exc:
            logger.warning("%s digest LLM request timed out", provider_label)
            raise DigestLLMError(f"{provider_label} request timed out.", status_code=504) from exc
        except httpx.HTTPError as exc:
            logger.warning("Network error contacting %s digest LLM: %s", provider_label, exc)
            raise DigestLLMError(
                f"Network error contacting {provider_label}. Check your LLM endpoint and connectivity.",
                status_code=502,
            ) from exc

        if resp.status_code == 200:
            return resp

        if 300 <= resp.status_code < 400:
            logger.warning("%s digest LLM returned disallowed redirect HTTP %s", provider_label, resp.status_code)
            raise DigestLLMError(
                f"{provider_label} endpoint attempted an HTTP redirect ({resp.status_code}), which is not permitted.",
                status_code=502,
            )

        raw_detail = self._extract_error_detail(resp)
        safe_detail = self._extract_structured_error_detail(resp)
        logger.warning(
            "%s digest LLM returned HTTP %s: %s",
            provider_label,
            resp.status_code,
            raw_detail,
        )
        suffix = f": {safe_detail}" if safe_detail else ""
        if resp.status_code in (401, 403):
            raise DigestLLMError(
                f"{provider_label} rejected the API key (HTTP {resp.status_code}){suffix}",
                status_code=resp.status_code,
            )
        if resp.status_code == 429:
            raise DigestLLMError(
                f"{provider_label} rate limit reached (HTTP 429){suffix}",
                status_code=429,
            )
        raise DigestLLMError(
            f"{provider_label} API error (HTTP {resp.status_code}){suffix}",
            status_code=502 if resp.status_code >= 500 else resp.status_code,
        )

    @staticmethod
    def _extract_structured_error_detail(resp: httpx.Response) -> str:
        """Extract only structured JSON error message fields (never arbitrary raw HTML/text bodies)."""
        try:
            body = resp.json()
            if isinstance(body, dict):
                err = body.get("error")
                if isinstance(err, dict) and err.get("message"):
                    return str(err["message"]).strip()[:180]
                if isinstance(err, str) and err.strip():
                    return err.strip()[:180]
                if isinstance(body.get("message"), str) and body["message"].strip():
                    return body["message"].strip()[:180]
        except Exception:
            pass
        return ""

    @staticmethod
    def _extract_error_detail(resp: httpx.Response) -> str:
        structured = DigestLLMClient._extract_structured_error_detail(resp)
        if structured:
            return structured
        return (resp.text or f"HTTP {resp.status_code}")[:240]
