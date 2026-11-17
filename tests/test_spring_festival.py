"""Focused checks for the Spring Festival voice activity."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.doubao_service import (
    DoubaoError,
    DoubaoService,
    DoubaoSettings,
    load_doubao_settings,
)
from server.spring_api import router
from server.spring_service import (
    fallback_dialect,
    guess_dialect,
    judge_riddle,
    judge_riddle_with_hint,
    start_riddle,
)


class FakeService:
    """Return a fixed model payload without making a network request."""

    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.calls: list[dict] = []

    async def chat_json(
        self,
        *,
        system: str,
        user: str,
        temperature: float = 0.4,
        max_tokens: int = 600,
    ) -> dict:
        self.calls.append(
            {
                "system": system,
                "user": user,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        )
        return self.payload


class FailingService:
    """Simulate an unavailable model."""

    async def chat_json(
        self,
        *,
        system: str,
        user: str,
        temperature: float = 0.4,
        max_tokens: int = 600,
    ) -> dict:
        raise DoubaoError("model unavailable")


def test_doubao_settings_support_bare_key(tmp_path: Path) -> None:
    env_file = tmp_path / "doubao.env"
    env_file.write_text("sk-test\n", encoding="utf-8")

    settings = load_doubao_settings(env_file)

    assert settings.api_key == "sk-test"
    assert settings.chat_url.endswith("/chat/completions")


def test_doubao_settings_support_key_value_file(tmp_path: Path) -> None:
    env_file = tmp_path / "doubao.env"
    env_file.write_text(
        "ARK_API_KEY=sk-test\n"
        "ARK_MODEL=doubao-test\n"
        "ARK_BASE_URL=https://example.test/api/v3\n",
        encoding="utf-8",
    )

    settings = load_doubao_settings(env_file)

    assert settings.api_key == "sk-test"
    assert settings.model == "doubao-test"
    assert settings.chat_url == "https://example.test/api/v3/chat/completions"


def test_doubao_settings_prefer_uuid_in_multiline_bare_file(tmp_path: Path) -> None:
    env_file = tmp_path / "doubao.env"
    env_file.write_text(
        "doubao16\n"
        "12345678-1234-1234-1234-123456789abc\n",
        encoding="utf-8",
    )

    settings = load_doubao_settings(env_file)

    assert settings.api_key == "12345678-1234-1234-1234-123456789abc"


def test_doubao_settings_accept_labeled_key_value(tmp_path: Path) -> None:
    env_file = tmp_path / "doubao.env"
    env_file.write_text(
        "doubao16\n"
        "Doubao API Key=12345678-1234-1234-1234-123456789abc\n",
        encoding="utf-8",
    )

    settings = load_doubao_settings(env_file)

    assert settings.api_key == "12345678-1234-1234-1234-123456789abc"


@pytest.mark.asyncio
async def test_chat_json_rejects_non_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = DoubaoSettings(
        api_key="sk-test",
        model="model",
        api_base="https://example.test/api/v3",
        env_file=Path("missing.env"),
    )
    service = DoubaoService(settings)

    async def fake_request(_: dict, __: str) -> str:
        return "[]"

    monkeypatch.setattr(service, "_request", fake_request)

    with pytest.raises(DoubaoError):
        await service.chat_json(system="system", user="user")


def test_dialect_fallback_recognizes_wu_phrases() -> None:
    result = fallback_dialect("阿拉今朝一道去白相，老灵额")

    assert result["region"] == "江浙沪吴语文化区"
    assert "上海" in result["places"]
    assert result["source"] == "fallback"


def test_dialect_fallback_does_not_claim_identity() -> None:
    result = fallback_dialect("新年快乐，恭喜发财")

    assert "身份" in result["notice"]
    assert result["confidence"] < 0.6


@pytest.mark.asyncio
async def test_guess_dialect_uses_valid_model_result() -> None:
    service = FakeService(
        {
            "region": "川渝方言文化区",
            "places": ["成都", "重庆"],
            "confidence": 0.8,
            "evidence": ["“巴适”是川渝口语"],
            "fun_line": "安逸得很。",
            "blessing": "新年巴适得板。",
        }
    )

    result = await guess_dialect("这个菜巴适得很", "", service)

    assert result["region"] == "川渝方言文化区"
    assert result["source"] == "doubao"
    assert service.calls[0]["user"].find("巴适") >= 0


def test_riddle_start_hides_answer() -> None:
    riddle = start_riddle(exclude=[])

    assert "answer" not in riddle
    assert riddle["prompt"]
    assert riddle["round_id"] == riddle["id"]


def test_riddle_correct_answer_scores() -> None:
    result = judge_riddle(
        "firecracker",
        "鞭炮",
        attempt=1,
        hints_used=0,
    )

    assert result["correct"] is True
    assert result["score_delta"] == 100
    assert "answer" not in result


def test_riddle_accepts_answer_inside_spoken_sentence() -> None:
    result = judge_riddle(
        "spring-couplet",
        "我猜应该是春联吧",
        attempt=1,
        hints_used=0,
    )

    assert result["correct"] is True


def test_riddle_rejects_negated_spoken_answer() -> None:
    result = judge_riddle(
        "spring-couplet",
        "不是春联",
        attempt=1,
        hints_used=0,
    )

    assert result["correct"] is False


def test_third_wrong_attempt_reveals_answer() -> None:
    result = judge_riddle(
        "firecracker",
        "饺子",
        attempt=3,
        hints_used=1,
    )

    assert result["correct"] is False
    assert result["answer"] == "鞭炮"
    assert result["completed"] is True


@pytest.mark.asyncio
async def test_riddle_hint_falls_back_when_model_fails() -> None:
    result = await judge_riddle_with_hint(
        "firecracker",
        "饺子",
        attempt=1,
        hints_used=0,
        service=FailingService(),
    )

    assert result["correct"] is False
    assert "院子里" in result["hint"]


def test_spring_dialect_endpoint_uses_fallback_without_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOUBAO_ENV_FILE", str(tmp_path / "missing.env"))
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)

    response = client.post(
        "/api/spring/dialect",
        json={
            "transcript": "阿拉今朝一道去白相",
            "self_reported_hint": "",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["region"] == "江浙沪吴语文化区"
    assert payload["source"] == "fallback"
    assert "api_key" not in response.text.lower()


def test_spring_status_never_returns_secret(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env_file = tmp_path / "doubao.env"
    env_file.write_text("secret-value\n", encoding="utf-8")
    monkeypatch.setenv("DOUBAO_ENV_FILE", str(env_file))
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)

    response = client.get("/api/spring/status")

    assert response.status_code == 200
    assert response.json()["configured"] is True
    assert "secret-value" not in response.text


def test_spring_page_exposes_poster_trigger() -> None:
    html_path = (
        Path(__file__).resolve().parent.parent
        / "prototypes"
        / "spring-festival.html"
    )

    html = html_path.read_text(encoding="utf-8")

    assert "data-poster-button" in html


def test_spring_page_exposes_seeduplex_audio_flow() -> None:
    root = Path(__file__).resolve().parent.parent
    html = (root / "prototypes" / "spring-festival.html").read_text(
        encoding="utf-8"
    )
    script = (root / "prototypes" / "assets" / "spring.js").read_text(
        encoding="utf-8"
    )

    assert "data-reply-audio" in html
    assert "/api/spring/voice" in script

