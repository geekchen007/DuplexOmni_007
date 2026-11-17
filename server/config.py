"""Application configuration loaded from the user's DashScope env file."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = Path(r"D:\AI_ProjX\.env\.env.dashscope")


def _parse_env_file(path: Path) -> dict[str, str]:
    """Read simple KEY=VALUE pairs without modifying the process environment."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


@dataclass(frozen=True)
class Settings:
    """Runtime settings. Secrets are excluded from object representations."""

    api_key: str = field(repr=False)
    api_url: str
    chat_model: str
    tts_model: str
    asr_model: str
    user_voice: str
    assistant_voice: str
    env_file: Path
    runtime_dir: Path
    prototypes_dir: Path
    database_path: Path
    media_dir: Path

    @property
    def api_base(self) -> str:
        return self.api_url.rstrip("/")


def _first_set(*values: str | None) -> str:
    for value in values:
        if value and value.strip():
            return value.strip()
    return ""


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load and cache settings from environment overrides and the env file."""
    env_file = Path(os.getenv("DASHSCOPE_ENV_FILE", str(DEFAULT_ENV_FILE)))
    file_values = _parse_env_file(env_file)

    runtime_dir = Path(os.getenv("PIPELINE_RUNTIME_DIR", str(ROOT / "runtime")))
    media_dir = runtime_dir / "media"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    media_dir.mkdir(parents=True, exist_ok=True)

    api_key = _first_set(
        os.getenv("DASHSCOPE_API_KEY"),
        file_values.get("API_LOGGER_API_KEY"),
    )
    api_url = _first_set(
        os.getenv("DASHSCOPE_API_URL"),
        file_values.get("API_LOGGER_API_URL"),
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
    )
    chat_model = _first_set(
        os.getenv("DASHSCOPE_CHAT_MODEL"),
        file_values.get("API_LOGGER_MODEL"),
        "qwen-flash",
    )

    return Settings(
        api_key=api_key,
        api_url=api_url,
        chat_model=chat_model,
        tts_model=os.getenv("DASHSCOPE_TTS_MODEL", "qwen3-tts-flash"),
        asr_model=os.getenv("DASHSCOPE_ASR_MODEL", "qwen3-asr-flash"),
        user_voice=os.getenv("PIPELINE_USER_VOICE", "Serena"),
        assistant_voice=os.getenv("PIPELINE_ASSISTANT_VOICE", "Cherry"),
        env_file=env_file,
        runtime_dir=runtime_dir,
        prototypes_dir=ROOT / "prototypes",
        database_path=runtime_dir / "pipeline.db",
        media_dir=media_dir,
    )
