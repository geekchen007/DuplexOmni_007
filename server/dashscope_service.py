"""DashScope chat, TTS and ASR adapters."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import httpx

from server.config import Settings, get_settings


class ModelServiceError(RuntimeError):
    """Raised when an upstream model request fails."""


class DashScopeService:
    """Narrow adapter around the DashScope OpenAI-compatible and native APIs."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    @property
    def configured(self) -> bool:
        return bool(self.settings.api_key and self.settings.api_base)

    def status(self) -> dict[str, Any]:
        return {
            "configured": self.configured,
            "api_host": httpx.URL(self.settings.api_base).host if self.configured else None,
            "chat_model": self.settings.chat_model,
            "tts_model": self.settings.tts_model,
            "asr_model": self.settings.asr_model,
            "voices": {
                "user": self.settings.user_voice,
                "assistant": self.settings.assistant_voice,
            },
        }

    async def chat_json(
        self,
        *,
        system: str,
        user: str,
        temperature: float = 0.6,
        max_tokens: int = 1800,
    ) -> dict[str, Any]:
        """Request one JSON object from the configured chat model."""
        self._require_config()
        payload = {
            "model": self.settings.chat_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "max_tokens": max_tokens,
        }
        headers = {
            "Authorization": f"Bearer {self.settings.api_key}",
            "Content-Type": "application/json",
        }
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=60) as client:
                    response = await client.post(
                        f"{self.settings.api_base}/chat/completions",
                        headers=headers,
                        json=payload,
                    )
                if response.status_code in {429, 500, 502, 503, 504} and attempt < 2:
                    await asyncio.sleep(0.8 * (attempt + 1))
                    continue
                if not response.is_success:
                    raise ModelServiceError(self._error_hint(response))
                content = response.json()["choices"][0]["message"]["content"]
                return _parse_json_object(content)
            except (httpx.HTTPError, KeyError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt < 2:
                    await asyncio.sleep(0.8 * (attempt + 1))
        raise ModelServiceError(f"chat model failed: {type(last_error).__name__}")

    async def synthesize_wav(self, text: str, voice: str, output_path: Path) -> Path:
        """Render one Chinese speech turn to a local WAV file."""
        self._require_config()
        cleaned = re.sub(r"\s+", " ", text).strip()
        if not cleaned:
            raise ModelServiceError("cannot synthesize empty text")
        if len(cleaned) > 500:
            raise ModelServiceError("speech turn exceeds 500 characters")

        import dashscope

        def _call() -> Any:
            return dashscope.MultiModalConversation.call(
                api_key=self.settings.api_key,
                model=self.settings.tts_model,
                text=cleaned,
                voice=voice,
                stream=False,
                language_type="Chinese",
            )

        response = await asyncio.to_thread(_call)
        if getattr(response, "status_code", None) != 200 or not getattr(response, "output", None):
            raise ModelServiceError(
                f"TTS failed: {getattr(response, 'code', 'unknown')} "
                f"{getattr(response, 'message', '')}".strip()
            )

        audio_url = response.output.audio.url
        output_path.parent.mkdir(parents=True, exist_ok=True)
        async with httpx.AsyncClient(timeout=90, follow_redirects=True) as client:
            async with client.stream("GET", audio_url) as download:
                download.raise_for_status()
                size = 0
                with output_path.open("wb") as handle:
                    async for chunk in download.aiter_bytes():
                        size += len(chunk)
                        if size > 30 * 1024 * 1024:
                            raise ModelServiceError("TTS audio exceeds 30 MB")
                        handle.write(chunk)
        if output_path.stat().st_size == 0:
            raise ModelServiceError("TTS returned empty audio")
        return output_path

    async def transcribe(self, audio_path: Path) -> str:
        """Transcribe one uploaded track with Qwen ASR."""
        self._require_config()
        if not audio_path.exists():
            raise ModelServiceError("audio file does not exist")

        import dashscope

        messages = [{"role": "user", "content": [{"audio": str(audio_path)}]}]

        def _call() -> Any:
            return dashscope.MultiModalConversation.call(
                api_key=self.settings.api_key,
                model=self.settings.asr_model,
                messages=messages,
                result_format="message",
                asr_options={"language": "zh", "enable_lid": True},
            )

        response = await asyncio.to_thread(_call)
        if getattr(response, "status_code", None) != 200 or not getattr(response, "output", None):
            raise ModelServiceError(
                f"ASR failed: {getattr(response, 'code', 'unknown')} "
                f"{getattr(response, 'message', '')}".strip()
            )
        try:
            parts = response.output.choices[0].message.content
            return "".join(part.get("text", "") for part in parts).strip()
        except (AttributeError, IndexError, TypeError) as exc:
            raise ModelServiceError("ASR returned an unexpected response") from exc

    def _require_config(self) -> None:
        if not self.configured:
            raise ModelServiceError(
                "DashScope is not configured. Set DASHSCOPE_ENV_FILE or DASHSCOPE_API_KEY."
            )

    @staticmethod
    def _error_hint(response: httpx.Response) -> str:
        try:
            data = response.json()
            error = data.get("error", {})
            code = error.get("code") or data.get("code") or response.status_code
            message = error.get("message") or data.get("message") or "upstream request failed"
            return f"model request failed: {code} {message}"[:500]
        except (ValueError, AttributeError):
            return f"model request failed with HTTP {response.status_code}"


def _parse_json_object(content: str) -> dict[str, Any]:
    value = content.strip()
    if value.startswith("```"):
        value = re.sub(r"^```(?:json)?\s*", "", value)
        value = re.sub(r"\s*```$", "", value)
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise json.JSONDecodeError("expected object", value, 0)
    return parsed
