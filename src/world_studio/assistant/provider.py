"""Minimal provider-independent LLM interface with one initial OpenAI-compatible adapter."""

from __future__ import annotations

import contextlib
import json
import os
import re
import urllib.error
import urllib.request
from typing import Any, Protocol

from world_studio.assistant.models import AssistantStatus
from world_studio.core.errors import AssistantUnavailableError

_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)


class LLMProvider(Protocol):
    """Minimal JSON-completion protocol for World Studio's authoring assistant."""

    def status(self) -> AssistantStatus: ...

    def complete_json(
        self, *, system_prompt: str, user_prompt: str, model: str | None = None
    ) -> dict[str, Any]: ...


def _parse_json_object(raw_text: str) -> dict[str, Any]:
    cleaned = raw_text.strip()
    m = _JSON_FENCE_RE.match(cleaned)
    if m:
        cleaned = m.group(1).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise AssistantUnavailableError(f"LLM returned invalid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise AssistantUnavailableError("LLM response must be a JSON object")
    return parsed


_DEFAULT_OPENAI_MODELS: tuple[str, ...] = (
    "gpt-6.3-astra",
    "gpt-6.2-sol",
    "gpt-4.1-mini",
    "gpt-4o-mini",
)


class OpenAICompatibleProvider:
    """Single initial LLM adapter supporting OpenAI and any OpenAI-compatible endpoint (Ollama, LM Studio, OpenRouter)."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout_s: float = 60.0,
    ) -> None:
        raw_base = (
            base_url
            if base_url is not None
            else os.environ.get("WORLD_STUDIO_LLM_BASE_URL", "https://api.openai.com/v1")
        )
        self._base_url = raw_base.rstrip("/")
        self._api_key = (
            api_key
            if api_key is not None
            else (
                os.environ.get("WORLD_STUDIO_LLM_API_KEY")
                or os.environ.get("OPENAI_API_KEY")
                or ""
            ).strip()
        )
        self._model = (
            model
            if model is not None
            else os.environ.get("WORLD_STUDIO_LLM_MODEL", "gpt-6.3-astra").strip()
        )
        raw_models = os.environ.get("WORLD_STUDIO_LLM_MODELS", "").strip()
        parsed_models = (
            [m.strip() for m in raw_models.split(",") if m.strip()]
            if raw_models
            else list(_DEFAULT_OPENAI_MODELS)
        )
        if self._model and self._model not in parsed_models:
            parsed_models.insert(0, self._model)
        self._available_models = parsed_models
        self._timeout_s = timeout_s

    @property
    def is_local_endpoint(self) -> bool:
        lower = self._base_url.lower()
        return "localhost" in lower or "127.0.0.1" in lower or "0.0.0.0" in lower

    @property
    def is_configured(self) -> bool:
        return bool(self._model) and (bool(self._api_key) or self.is_local_endpoint)

    def status(self) -> AssistantStatus:
        if self.is_configured:
            return AssistantStatus(
                configured=True,
                provider="openai_compatible",
                model=self._model,
                available_models=list(self._available_models),
                message=f"Connected to {self._model}",
            )
        return AssistantStatus(
            configured=False,
            provider="openai_compatible",
            model=self._model or None,
            available_models=list(self._available_models),
            message=(
                "AI assistant is not configured. Set WORLD_STUDIO_LLM_API_KEY "
                "(or OPENAI_API_KEY) and optionally WORLD_STUDIO_LLM_BASE_URL / WORLD_STUDIO_LLM_MODEL."
            ),
        )

    def complete_json(
        self, *, system_prompt: str, user_prompt: str, model: str | None = None
    ) -> dict[str, Any]:
        if not self.is_configured:
            raise AssistantUnavailableError(self.status().message)

        selected_model = (model or "").strip() or self._model
        url = f"{self._base_url}/chat/completions"
        body: dict[str, Any] = {
            "model": selected_model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if not selected_model.startswith(("gpt-6", "gpt-5", "o1", "o3", "o4")):
            body["temperature"] = 0.2
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout_s) as resp:
                raw_resp = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            err_body = ""
            with contextlib.suppress(Exception):
                err_body = exc.read().decode("utf-8", errors="replace")[:400]
            raise AssistantUnavailableError(
                f"LLM endpoint returned HTTP {exc.code}: {err_body or exc.reason}"
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise AssistantUnavailableError(f"Could not reach LLM endpoint: {exc}") from exc

        try:
            payload = json.loads(raw_resp)
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise AssistantUnavailableError(
                f"Unexpected response structure from LLM endpoint: {exc}"
            ) from exc

        if not isinstance(content, str) or not content.strip():
            raise AssistantUnavailableError("LLM returned an empty response")
        return _parse_json_object(content)
