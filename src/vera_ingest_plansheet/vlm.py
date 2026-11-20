"""OpenAI-compatible and Ollama vision calls. The API key is read from the environment only."""

from __future__ import annotations

import base64
import json
import os
import time
from typing import Any, Callable

from .options import CREDENTIAL_ENV, PlansheetOptions
from .schema import SchemaError

Validator = Callable[[Any], dict[str, Any]]
_RETRYABLE_STATUS = frozenset({429, 503})
_MAX_POST_ATTEMPTS = 4
# qwen3-vl-8b-instruct is served by a single provider. When that provider
# rate-limits the shared pool, OpenRouter tries the next vision model.
_FALLBACK_MODELS = ("qwen/qwen2.5-vl-72b-instruct",)


class VlmError(RuntimeError):
    """The vision backend is missing, unreachable, or returned unusable JSON."""


def require_credential(config: PlansheetOptions) -> None:
    """Fail before any page is rendered when a hosted backend has no key."""
    if config.vlm_backend != "openai_compatible":
        return
    if not os.environ.get(CREDENTIAL_ENV, "").strip():
        raise VlmError(
            f"Set the {CREDENTIAL_ENV} environment variable before converting with "
            "plansheet. In the desktop app, save OpenRouter under Settings → AI providers."
        )


def _retry_delay(response: Any, attempt: int) -> float:
    """Seconds to wait after a rate limit. Honor Retry-After when it is a number of seconds."""
    header = ""
    headers = getattr(response, "headers", None)
    if headers is not None:
        header = str(headers.get("retry-after", "")).strip()
    if header:
        try:
            return min(60.0, max(1.0, float(header)))
        except ValueError:
            pass
    detail = _response_detail(response).lower()
    if "rate-limited upstream" in detail or "retry shortly" in detail:
        return min(60.0, float(15 * (attempt + 1)))
    return min(60.0, float(2 ** (attempt + 1)))


def _response_detail(response: Any) -> str:
    """A short provider sentence. Prefer the upstream raw message over the JSON envelope."""
    if response is None:
        return ""
    text = str(getattr(response, "text", "") or "").strip()
    try:
        body = json.loads(text)
    except json.JSONDecodeError:
        return text.replace("\n", " ")[:400]
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return text.replace("\n", " ")[:400]
    metadata = error.get("metadata") if isinstance(error.get("metadata"), dict) else {}
    raw = str(metadata.get("raw") or "").strip()
    provider = str(metadata.get("provider_name") or "").strip()
    sentence = raw or str(error.get("message") or "").strip()
    if provider and provider.lower() not in sentence.lower():
        sentence = f"{sentence} (provider {provider})"
    return sentence.replace("\n", " ")[:500]


def fallback_models(primary: str) -> list[str]:
    """Vision models to try after ``primary`` when its provider returns an error."""
    chosen = primary.strip()
    return [model for model in _FALLBACK_MODELS if model != chosen]


def _parse_json(text: str) -> Any:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.endswith("```"):
            cleaned = cleaned[: cleaned.rfind("```")]
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        cleaned = cleaned[start : end + 1]
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise SchemaError(f"response was not JSON ({exc})") from exc


class VlmClient:
    """One configured backend. Tests can replace :meth:`complete_json`."""

    def __init__(self, config: PlansheetOptions) -> None:
        self.config = config
        self.served_models: set[str] = set()

    def complete_json(
        self,
        images: list[bytes],
        prompt: str,
        *,
        validate: Validator,
    ) -> dict[str, Any]:
        """Call the model, validate, and retry once with the validator error."""
        last_error = ""
        request_prompt = prompt
        for _attempt in range(2):
            text = self._complete(images, request_prompt)
            try:
                return validate(_parse_json(text))
            except SchemaError as exc:
                last_error = str(exc)
                request_prompt = (
                    f"{prompt}\n\nThe previous response failed validation: {last_error}. "
                    "Return only a JSON object that matches the requested schema."
                )
        raise VlmError(f"Vision model returned unusable JSON: {last_error}")

    def _complete(self, images: list[bytes], prompt: str) -> str:
        if self.config.vlm_backend == "ollama":
            return self._ollama(images, prompt)
        return self._openai_compatible(images, prompt)

    def _post(self, url: str, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        try:
            import httpx
        except ImportError as exc:
            raise VlmError(
                'plansheet needs httpx. Install the vlm extra: pip install "vera-ingest-plansheet[vlm]"'
            ) from exc
        response = None
        try:
            for attempt in range(_MAX_POST_ATTEMPTS):
                response = httpx.post(url, json=payload, headers=headers, timeout=180.0)
                if response.status_code not in _RETRYABLE_STATUS or attempt == _MAX_POST_ATTEMPTS - 1:
                    break
                time.sleep(_retry_delay(response, attempt))
            response.raise_for_status()
        except httpx.HTTPError as exc:
            detail = _response_detail(response)
            if response is not None and response.status_code == 429:
                detail = detail or (
                    "Each sheet is its own request. "
                    "Wait a minute and convert again; finished vision calls are cached."
                )
                raise VlmError(
                    f"Vision model {self.config.vlm_model} is rate-limited (429) at "
                    f"{self.config.vlm_base_url}. {detail}"
                ) from exc
            message = f"Vision backend {self.config.vlm_base_url} failed: {exc}"
            if detail:
                message = f"{message} {detail}"
            raise VlmError(message) from exc
        body = response.json()
        if not isinstance(body, dict):
            raise VlmError("Vision backend returned a non-object response")
        return body

    def _openai_compatible(self, images: list[bytes], prompt: str) -> str:
        key = os.environ.get(CREDENTIAL_ENV, "").strip()
        if not key:
            raise VlmError(f"Set the {CREDENTIAL_ENV} environment variable before converting.")
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        for image in images:
            encoded = base64.b64encode(image).decode("ascii")
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{encoded}"},
                }
            )
        base = self.config.vlm_base_url.rstrip("/")
        payload: dict[str, Any] = {
            "model": self.config.vlm_model,
            "temperature": 0,
            "messages": [{"role": "user", "content": content}],
            "response_format": {"type": "json_object"},
        }
        fallbacks = fallback_models(self.config.vlm_model)
        if fallbacks:
            payload["models"] = fallbacks
        body = self._post(
            f"{base}/chat/completions",
            payload,
            {
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://github.com/dkylewillis/vera",
                "X-Title": "VERA plansheet",
            },
        )
        served = body.get("model")
        if isinstance(served, str) and served.strip():
            self.served_models.add(served.strip())
        try:
            return str(body["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as exc:
            raise VlmError("Vision backend response had no message content") from exc

    def _ollama(self, images: list[bytes], prompt: str) -> str:
        base = self.config.vlm_base_url.rstrip("/")
        body = self._post(
            f"{base}/api/chat",
            {
                "model": self.config.vlm_model,
                "stream": False,
                "format": "json",
                "messages": [
                    {
                        "role": "user",
                        "content": prompt,
                        "images": [base64.b64encode(image).decode("ascii") for image in images],
                    }
                ],
            },
            {"Content-Type": "application/json"},
        )
        message = body.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise VlmError("Ollama response had no message content")
        return message["content"]
