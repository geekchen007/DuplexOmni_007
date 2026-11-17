"""Small Doubao/Ark adapter used by the Spring Festival activity."""

from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx


DEFAULT_DOUBAO_ENV_FILE = Path(r"D:\AI_ProjX\.env\env.doubao.txt")
DEFAULT_API_BASE = "https://ark.cn-beijing.volces.com/api/v3"
DEFAULT_MODEL = "doubao-seed-1-6-flash-250828"
DEFAULT_SEEDUPLEX_URL = (
    "wss://openspeech.bytedance.com/api/v3/duplex/realtime/dialogue"
)


class DoubaoError(RuntimeError):
    """Raised when the configured Doubao endpoint cannot produce JSON."""


@dataclass(frozen=True)
class DoubaoSettings:
    """Doubao connection values. The key is excluded from repr output."""

    api_key: str = field(repr=False)
    model: str
    api_base: str
    env_file: Path
    wss_url: str = DEFAULT_SEEDUPLEX_URL

    @property
    def chat_url(self) -> str:
        base = self.api_base.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"


def _first_set(*values: str | None) -> str:
    for value in values:
        if value and value.strip():
            return value.strip().strip('"').strip("'")
    return ""


def _read_env_file(path: Path) -> tuple[dict[str, str], str]:
    values: dict[str, str] = {}
    bare_lines: list[str] = []
    labeled_values: list[str] = []
    if not path.exists():
        return values, ""
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", line)
        if match:
            key, value = match.groups()
            values[key] = value.strip().strip('"').strip("'")
            continue
        if "=" in line:
            value = line.split("=", 1)[1].strip().strip('"').strip("'")
            if re.fullmatch(r"[A-Za-z0-9._~+/=-]{16,256}", value):
                labeled_values.append(value)
                continue
        bare_lines.append(line)
    uuid_key = next(
        (
            line
            for line in [*labeled_values, *bare_lines]
            if re.fullmatch(
                r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                line,
            )
        ),
        "",
    )
    fallback = labeled_values[-1] if labeled_values else (
        bare_lines[-1] if bare_lines else ""
    )
    return values, uuid_key or fallback


def load_doubao_settings(env_file: Path | None = None) -> DoubaoSettings:
    """Load a bare key or KEY=VALUE env file plus process overrides."""
    path = env_file or Path(
        os.getenv("DOUBAO_ENV_FILE", str(DEFAULT_DOUBAO_ENV_FILE))
    )
    values, bare = _read_env_file(path)
    api_key = _first_set(
        os.getenv("DOUBAO_API_KEY"),
        values.get("ARK_API_KEY"),
        values.get("DOUBAO_API_KEY"),
        bare,
    )
    model = _first_set(
        os.getenv("DOUBAO_MODEL"),
        values.get("ARK_MODEL"),
        values.get("DOUBAO_MODEL"),
        DEFAULT_MODEL,
    )
    api_base = _first_set(
        os.getenv("DOUBAO_API_URL"),
        values.get("ARK_BASE_URL"),
        values.get("DOUBAO_API_URL"),
        DEFAULT_API_BASE,
    )
    wss_url = _first_set(
        os.getenv("DOUBAO_SPEECH_URL"),
        values.get("SEEDUPLEX_URL"),
        values.get("DOUBAO_SPEECH_URL"),
        DEFAULT_SEEDUPLEX_URL,
    )
    return DoubaoSettings(
        api_key=api_key,
        model=model,
        api_base=api_base,
        env_file=path,
        wss_url=wss_url,
    )


class DoubaoService:
    """Call the OpenAI-compatible chat endpoint and return one JSON object."""

    def __init__(self, settings: DoubaoSettings | None = None) -> None:
        self.settings = settings or load_doubao_settings()

    @property
    def configured(self) -> bool:
        return bool(self.settings.api_key and self.settings.chat_url)

    def status(self) -> dict[str, Any]:
        host = httpx.URL(self.settings.chat_url).host if self.configured else None
        return {
            "configured": self.configured,
            "api_host": host,
            "model": self.settings.model,
        }

    async def chat_json(
        self,
        *,
        system: str,
        user: str,
        temperature: float = 0.4,
        max_tokens: int = 600,
    ) -> dict[str, Any]:
        if not self.configured:
            raise DoubaoError("Doubao is not configured")
        payload = {
            "model": self.settings.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "max_tokens": max_tokens,
        }
        content = await self._request(payload, self.settings.api_key)
        return _parse_json_object(content)

    async def _request(self, payload: dict[str, Any], api_key: str) -> str:
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=50) as client:
                    response = await client.post(
                        self.settings.chat_url,
                        headers=headers,
                        json=payload,
                    )
                if response.status_code in {429, 500, 502, 503, 504} and attempt < 2:
                    await asyncio.sleep(0.7 * (attempt + 1))
                    continue
                if not response.is_success:
                    raise DoubaoError(_error_hint(response))
                data = response.json()
                return str(data["choices"][0]["message"]["content"])
            except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
                last_error = exc
                if attempt < 2:
                    await asyncio.sleep(0.7 * (attempt + 1))
        raise DoubaoError(f"Doubao request failed: {type(last_error).__name__}")


def _parse_json_object(content: str) -> dict[str, Any]:
    value = content.strip()
    if value.startswith("```"):
        value = re.sub(r"^```(?:json)?\s*", "", value)
        value = re.sub(r"\s*```$", "", value)
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        match = re.search(r"\{.*\}", value, re.DOTALL)
        if not match:
            raise DoubaoError("Doubao returned non-JSON content") from exc
        try:
            parsed = json.loads(match.group(0))
        except json.JSONDecodeError as nested:
            raise DoubaoError("Doubao returned invalid JSON") from nested
    if not isinstance(parsed, dict):
        raise DoubaoError("Doubao returned a non-object JSON value")
    return parsed


def _error_hint(response: httpx.Response) -> str:
    try:
        data = response.json()
        error = data.get("error", {})
        code = error.get("code") or data.get("code") or response.status_code
        message = (
            error.get("message")
            or data.get("message")
            or "upstream request failed"
        )
        return f"Doubao request failed: {code} {message}"[:500]
    except (ValueError, AttributeError):
        return f"Doubao request failed with HTTP {response.status_code}"

