"""Domain logic for dialect guessing and Spring Festival riddles."""

from __future__ import annotations

import re
import secrets
from typing import Any

from server.doubao_service import DoubaoError


DIALECT_SYSTEM = """你是春节活动里的方言文化猜猜看主持人。
只输出一个 JSON 对象，不使用 Markdown。根据用户提供的转写、用词和主动线索，
猜测最可能的文化区域。不得声称识别真实身份、籍贯或人口属性。
结果要轻松、尊重、有多地区可能，并为不能确定的用户保留普通话/多地区结果。"""

DIALECT_USER = """用户转写：{transcript}
用户主动线索：{hint}

返回结构：
{{
  "region": "文化区域名称",
  "places": ["可能地区1", "可能地区2"],
  "confidence": 0.0,
  "evidence": ["依据1", "依据2"],
  "fun_line": "一句不冒犯的趣味点评",
  "blessing": "一句带年味的新春祝福"
}}
confidence 必须在 0.3 到 0.9 之间。"""

DIALECT_NOTICE = "结果仅为 AI 趣味猜测，不用于识别真实身份或籍贯。"


DIALECT_RULES: tuple[tuple[set[str], str, list[str], str], ...] = (
    (
        {"阿拉", "侬", "白相", "老灵", "伐", "囡囡"},
        "江浙沪吴语文化区",
        ["上海", "苏南", "浙北"],
        "新岁顺遂，侬好我好大家好。",
    ),
    (
        {"啥子", "巴适", "幺儿", "摆龙门阵", "安逸"},
        "川渝方言文化区",
        ["成都", "重庆", "川东"],
        "新年巴适得板，日子安逸又红火。",
    ),
    (
        {"咋整", "贼拉", "得瑟", "整挺好", "唠嗑"},
        "东北方言文化区",
        ["辽宁", "吉林", "黑龙江"],
        "新一年嘎嘎顺，天天都有好彩头。",
    ),
    (
        {"唔该", "点解", "靓", "返工", "得闲"},
        "粤语文化区",
        ["广州", "佛山", "香港"],
        "新岁好意头，事事顺景，日日开心。",
    ),
    (
        {"恁", "中", "俺", "得劲", "弄啥嘞"},
        "中原方言文化区",
        ["河南", "山东西部", "皖北"],
        "新年得劲，家和万事兴。",
    ),
    (
        {"厝", "阮", "夭寿", "好康"},
        "闽台方言文化区",
        ["闽南", "潮汕", "台湾"],
        "新正如意，平安顺遂，好康连连。",
    ),
)


RIDDLES: tuple[dict[str, Any], ...] = (
    {
        "id": "firecracker",
        "category": "春节器物",
        "prompt": "小小一包红衣裳，肚里藏着千根线；点着火来噼啪响，吓得年兽不敢前。",
        "answer": "鞭炮",
        "aliases": ["炮仗", "爆竹", "烟花"],
        "hints": [
            "想想过年时会在院子里噼啪响的东西。",
            "它常穿红衣，成串挂起来。",
        ],
    },
    {
        "id": "tangyuan",
        "category": "年味食物",
        "prompt": "圆圆像月亮，甜甜像蜜糖；十五碗里滚，家家盼团圆。",
        "answer": "汤圆",
        "aliases": ["元宵", "汤团"],
        "hints": [
            "它常在元宵节出现，白白圆圆。",
            "里面可能包着芝麻或花生。",
        ],
    },
    {
        "id": "spring-couplet",
        "category": "春节习俗",
        "prompt": "红纸裁成双，墨字写吉祥；左右门边站，新年先登场。",
        "answer": "春联",
        "aliases": ["对联", "门联"],
        "hints": [
            "它通常贴在门框两边。",
            "上下两联讲究对仗。",
        ],
    },
    {
        "id": "fu-character",
        "category": "春节习俗",
        "prompt": "方方一张红脸，黑字写着吉祥；偏偏要倒着站，福气才进厅堂。",
        "answer": "福字",
        "aliases": ["倒福", "福"],
        "hints": [
            "这个字常倒贴在门上。",
            "取的是“福到了”的谐音。",
        ],
    },
    {
        "id": "butterfly",
        "category": "春日生灵",
        "prompt": "头上两根毛，身穿彩花袍；飞到花丛里，快乐又逍遥。",
        "answer": "蝴蝶",
        "aliases": ["蝶", "蝴蝶儿"],
        "hints": [
            "它有一对彩色翅膀。",
            "春天常在花丛中飞。",
        ],
    },
    {
        "id": "table",
        "category": "生活器物",
        "prompt": "有面没有口，有脚没有手；虽有四只脚，自己不会走。",
        "answer": "桌子",
        "aliases": ["饭桌", "桌"],
        "hints": [
            "年夜饭少不了它。",
            "它通常有四条腿。",
        ],
    },
)


class SpringActivityError(ValueError):
    """Raised for an unknown or invalid activity state."""


def fallback_dialect(transcript: str, hint: str = "") -> dict[str, Any]:
    """Guess a broad cultural region from recognizable vocabulary."""
    source_text = re.sub(r"\s+", "", f"{transcript}{hint}")
    for words, region, places, blessing in DIALECT_RULES:
        hits = [word for word in words if word in source_text]
        if not hits:
            continue
        evidence = [f"“{word}”带有该地区常见口语特征" for word in hits[:3]]
        return {
            "region": region,
            "places": places,
            "confidence": min(0.82, 0.56 + len(hits) * 0.08),
            "evidence": evidence,
            "fun_line": "一开口，熟悉的年味就有画面了。",
            "blessing": blessing,
            "source": "fallback",
            "notice": DIALECT_NOTICE,
        }
    return {
        "region": "普通话 / 多地区",
        "places": ["暂时没有锁定", "再补一句家乡话试试"],
        "confidence": 0.32,
        "evidence": ["暂未捕捉到足够有辨识度的方言词"],
        "fun_line": "线索还在路上，再来一句家乡话就能点亮更多灯笼。",
        "blessing": "新年常欢喜，所愿皆如愿。",
        "source": "fallback",
        "notice": DIALECT_NOTICE,
    }


async def guess_dialect(
    transcript: str,
    hint: str,
    service: Any,
) -> dict[str, Any]:
    """Use Doubao when possible and fall back to local vocabulary rules."""
    cleaned = re.sub(r"\s+", " ", transcript).strip()[:500]
    if len(cleaned) < 2:
        raise SpringActivityError("请先说一句家乡话或输入文字")
    try:
        raw = await service.chat_json(
            system=DIALECT_SYSTEM,
            user=DIALECT_USER.format(
                transcript=cleaned,
                hint=hint.strip()[:80] or "无",
            ),
            temperature=0.45,
            max_tokens=600,
        )
        result = _normalize_dialect_result(raw)
        result["source"] = "doubao"
        result["notice"] = DIALECT_NOTICE
        return result
    except (DoubaoError, KeyError, TypeError, ValueError):
        return fallback_dialect(cleaned, hint)


def _normalize_dialect_result(raw: dict[str, Any]) -> dict[str, Any]:
    region = str(raw.get("region", "")).strip()[:40]
    places = _clean_list(raw.get("places"), 4, 20)
    evidence = _clean_list(raw.get("evidence"), 3, 80)
    fun_line = str(raw.get("fun_line", "")).strip()[:120]
    blessing = str(raw.get("blessing", "")).strip()[:120]
    if not region or not places or not evidence or not fun_line or not blessing:
        raise ValueError("incomplete dialect result")
    try:
        confidence = float(raw.get("confidence", 0.55))
    except (TypeError, ValueError):
        confidence = 0.55
    return {
        "region": region,
        "places": places,
        "confidence": round(max(0.3, min(0.9, confidence)), 2),
        "evidence": evidence,
        "fun_line": fun_line,
        "blessing": blessing,
    }


def _clean_list(value: Any, limit: int, max_length: int) -> list[str]:
    if not isinstance(value, list):
        return []
    result = []
    for item in value[:limit]:
        text = str(item).strip()[:max_length]
        if text:
            result.append(text)
    return result


def start_riddle(exclude: list[str]) -> dict[str, Any]:
    """Return a riddle without exposing its answer."""
    excluded = set(exclude)
    candidates = [item for item in RIDDLES if item["id"] not in excluded]
    if not candidates:
        candidates = list(RIDDLES)
    riddle = secrets.choice(candidates)
    return {
        "id": riddle["id"],
        "round_id": riddle["id"],
        "category": riddle["category"],
        "prompt": riddle["prompt"],
        "hint": riddle["hints"][0],
        "remaining_hints": len(riddle["hints"]),
    }


def normalize_answer(value: str) -> str:
    """Normalize punctuation and whitespace before riddle matching."""
    return re.sub(
        r"[\s，。！？、,.!?：:；;“”\"'（）()《》<>]",
        "",
        str(value),
    ).lower()


def judge_riddle(
    round_id: str,
    answer: str,
    *,
    attempt: int,
    hints_used: int,
) -> dict[str, Any]:
    """Judge one riddle answer and calculate its score."""
    riddle = _riddle_by_id(round_id)
    attempt = max(1, min(3, int(attempt)))
    hints_used = max(0, min(2, int(hints_used)))
    accepted = {
        normalize_answer(riddle["answer"]),
        *(normalize_answer(item) for item in riddle["aliases"]),
    }
    normalized_answer = normalize_answer(answer)
    negated = any(
        marker in normalized_answer
        for marker in ("不是", "不对", "并非", "猜错")
    )
    correct = not negated and (
        normalized_answer in accepted
        or any(
            len(item) >= 2 and item in normalized_answer
            for item in accepted
        )
    )
    if correct:
        score_delta = max(0, 100 - hints_used * 20 - (attempt - 1) * 15)
        feedback = "灯亮，答对了！"
        hint = None
        revealed = None
    elif attempt >= 3:
        score_delta = 0
        feedback = "这一盏先留给下一局，看看答案再出发。"
        hint = None
        revealed = riddle["answer"]
    else:
        score_delta = 0
        feedback = "再想一步，年味快出来了。"
        hint = riddle["hints"][min(hints_used, len(riddle["hints"]) - 1)]
        revealed = None
    result = {
        "correct": correct,
        "score_delta": score_delta,
        "feedback": feedback,
        "hint": hint,
        "completed": correct or attempt >= 3,
        "attempt": attempt,
    }
    if revealed:
        result["answer"] = revealed
    return result


async def judge_riddle_with_hint(
    round_id: str,
    answer: str,
    *,
    attempt: int,
    hints_used: int,
    service: Any,
) -> dict[str, Any]:
    """Use Doubao for a playful non-answer hint, then fall back locally."""
    result = judge_riddle(
        round_id,
        answer,
        attempt=attempt,
        hints_used=hints_used,
    )
    if result["correct"] or result["completed"]:
        return result
    riddle = _riddle_by_id(round_id)
    try:
        raw = await service.chat_json(
            system=(
                "你是春节灯谜主持人。只输出 JSON 对象。"
                "给一句有年味、不直接泄露答案的提示。"
            ),
            user=(
                f"谜面：{riddle['prompt']}\n"
                f"标准答案：{riddle['answer']}\n"
                f"用户答案：{answer}\n"
                '返回 {"feedback":"一句鼓励","hint":"一句新提示"}'
            ),
            temperature=0.65,
            max_tokens=260,
        )
        hint = str(raw.get("hint", "")).strip()[:100]
        feedback = str(raw.get("feedback", "")).strip()[:100]
        if hint and normalize_answer(riddle["answer"]) not in normalize_answer(hint):
            result["hint"] = hint
            result["feedback"] = feedback or result["feedback"]
    except (DoubaoError, TypeError, ValueError):
        pass
    return result


def _riddle_by_id(round_id: str) -> dict[str, Any]:
    for riddle in RIDDLES:
        if riddle["id"] == round_id:
            return riddle
    raise SpringActivityError("没有找到这道灯谜")


def get_riddle(round_id: str) -> dict[str, Any]:
    """Return a full riddle record for server-side prompt construction."""
    return _riddle_by_id(round_id).copy()

