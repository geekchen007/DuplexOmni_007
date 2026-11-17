# 小艺新春声场实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 superpowers:executing-plans 逐任务实现此计划。步骤使用复选框（`- [x]`）语法跟踪进度。

**目标：** 在现有 Signal Desk 中交付可完成“乡音猜猜看”和“新春猜灯谜”的语音营销活动页。

**架构：** FastAPI 新增独立 `/api/spring/*` 路由，后端保护豆包密钥并在模型失败时降级；原生 HTML/CSS/JS 负责浏览器语音识别、双玩法状态和 Canvas 分享卡。

**技术栈：** FastAPI、Pydantic、httpx、原生 HTML/CSS/JS、Web Speech API、MediaRecorder、Canvas、pytest。

---

## 文件结构

- 创建 `server/doubao_service.py`：豆包环境读取、状态和 JSON 聊天调用。
- 创建 `server/spring_service.py`：方言规则、提示词、灯谜题库、判题和得分。
- 创建 `server/spring_api.py`：活动接口与请求模型。
- 修改 `server/main.py`：注册活动路由。
- 修改 `prototypes/index.html`：增加春节活动入口。
- 创建 `prototypes/spring-festival.html`：活动页结构。
- 创建 `prototypes/assets/spring.css`：活动专属视觉和响应式布局。
- 创建 `prototypes/assets/spring.js`：录音、识别、玩法与分享卡。
- 创建 `tests/test_spring_festival.py`：后端行为测试。
- 创建 `docs/superpowers/specs/2026-11-15-spring-voice-festival-design.md`：设计规格。

## 任务 1：豆包配置与 JSON 调用

**文件：**

- 创建：`server/doubao_service.py`
- 测试：`tests/test_spring_festival.py`

### 步骤 1：编写裸 API Key 和 KEY=VALUE 的失败测试

```python
def test_doubao_settings_support_bare_key(tmp_path):
    env_file = tmp_path / "doubao.env"
    env_file.write_text("sk-test\n", encoding="utf-8")

    settings = load_doubao_settings(env_file)

    assert settings.api_key == "sk-test"
    assert settings.chat_url.endswith("/chat/completions")


def test_doubao_settings_support_key_value_file(tmp_path):
    env_file = tmp_path / "doubao.env"
    env_file.write_text(
        "ARK_API_KEY=sk-test\nARK_MODEL=doubao-test\n"
        "ARK_BASE_URL=https://example.test/api/v3\n",
        encoding="utf-8",
    )

    settings = load_doubao_settings(env_file)

    assert settings.api_key == "sk-test"
    assert settings.model == "doubao-test"
    assert settings.chat_url == "https://example.test/api/v3/chat/completions"
```

### 步骤 2：运行测试确认模块不存在

运行：`pytest tests/test_spring_festival.py -q`

预期：导入失败，提示 `server.doubao_service` 不存在。

### 步骤 3：实现最小配置读取

```python
@dataclass(frozen=True)
class DoubaoSettings:
    api_key: str = field(repr=False)
    model: str
    api_base: str
    env_file: Path

    @property
    def chat_url(self) -> str:
        return f"{self.api_base.rstrip('/')}/chat/completions"


def load_doubao_settings(env_file: Path | None = None) -> DoubaoSettings:
    path = env_file or Path(
        os.getenv("DOUBAO_ENV_FILE", str(DEFAULT_DOUBAO_ENV_FILE))
    )
    values, bare = _read_env(path)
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
    return DoubaoSettings(api_key, model, api_base, path)
```

### 步骤 4：运行测试确认配置读取通过

运行：`pytest tests/test_spring_festival.py -q`

预期：两个配置测试通过。

### 步骤 5：增加 JSON 调用错误测试

```python
@pytest.mark.asyncio
async def test_chat_json_rejects_non_object(monkeypatch):
    service = DoubaoService(DoubaoSettings("sk-test", "model", "https://x", Path("x")))
    monkeypatch.setattr(service, "_request", AsyncMock(return_value="[]"))

    with pytest.raises(DoubaoError):
        await service.chat_json(system="s", user="u")
```

运行测试，确认因缺少 `_request` 或验证逻辑而失败；实现 JSON 校验后再次运行确认通过。

## 任务 2：乡音猜测与降级

**文件：**

- 创建：`server/spring_service.py`
- 测试：`tests/test_spring_festival.py`

### 步骤 1：编写方言回退测试

```python
def test_dialect_fallback_recognizes_wu_phrases():
    result = fallback_dialect("阿拉今朝一道去白相，老灵额")

    assert result["region"] == "江浙沪吴语文化区"
    assert "上海" in result["places"]
    assert result["source"] == "fallback"


def test_dialect_fallback_does_not_claim_identity():
    result = fallback_dialect("新年快乐，恭喜发财")

    assert "身份" not in result["fun_line"]
    assert result["confidence"] < 0.6
```

### 步骤 2：运行测试确认缺失

运行：`pytest tests/test_spring_festival.py -q`

预期：`fallback_dialect` 未定义。

### 步骤 3：实现关键词规则和模型结果归一化

```python
DIALECT_RULES = (
    ({"阿拉", "侬", "白相", "老灵", "伐"}, "江浙沪吴语文化区", ["上海", "苏南", "浙北"]),
    ({"啥子", "巴适", "幺儿", "摆龙门阵"}, "川渝方言文化区", ["成都", "重庆", "川东"]),
    ({"咋整", "贼拉", "得瑟", "整挺好"}, "东北方言文化区", ["辽宁", "吉林", "黑龙江"]),
    ({"唔该", "点解", "靓", "返工"}, "粤语文化区", ["广州", "佛山", "香港"]),
)


def fallback_dialect(transcript: str) -> dict:
    hits = [word for word in transcript if word in normalized]
    # 返回地区、依据、祝福和固定 confidence。
```

### 步骤 4：运行回退测试

运行：`pytest tests/test_spring_festival.py -q`

预期：回退测试通过。

### 步骤 5：编写豆包结果测试并实现提示词

```python
@pytest.mark.asyncio
async def test_guess_dialect_uses_valid_model_result():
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
```

实现 `guess_dialect()`：清洗输入、调用 `chat_json()`、裁剪数组和置信度；任何 `DoubaoError` 都转回 `fallback_dialect()`。

### 步骤 6：运行方言测试

运行：`pytest tests/test_spring_festival.py -q`

预期：全部通过。

## 任务 3：灯谜题库、提示与计分

**文件：**

- 修改：`server/spring_service.py`
- 测试：`tests/test_spring_festival.py`

### 步骤 1：编写灯谜生命周期测试

```python
def test_riddle_start_hides_answer():
    riddle = start_riddle(exclude=[])

    assert "answer" not in riddle
    assert riddle["prompt"]
    assert riddle["round_id"]


def test_riddle_correct_answer_scores():
    riddle = next(item for item in RIDDLES if item["id"] == "firecracker")
    result = judge_riddle("firecracker", "鞭炮", attempt=1, hints_used=0)

    assert result["correct"] is True
    assert result["score_delta"] == 100
    assert "answer" not in result


def test_third_wrong_attempt_reveals_answer():
    result = judge_riddle("firecracker", "饺子", attempt=3, hints_used=1)

    assert result["correct"] is False
    assert result["answer"] == "鞭炮"
    assert result["completed"] is True
```

### 步骤 2：运行测试确认灯谜函数缺失

运行：`pytest tests/test_spring_festival.py -q`

预期：`start_riddle` 或 `judge_riddle` 未定义。

### 步骤 3：实现题库与判题

```python
def normalize_answer(value: str) -> str:
    return re.sub(r"[\s，。！？、,.!?：:；;“”\"'（）()]", "", value).lower()


def judge_riddle(round_id: str, answer: str, *, attempt: int, hints_used: int):
    riddle = _riddle_by_id(round_id)
    correct = normalize_answer(answer) in {
        normalize_answer(riddle["answer"]),
        *(normalize_answer(item) for item in riddle["aliases"]),
    }
    score_delta = max(0, 100 - max(0, hints_used) * 20 - (attempt - 1) * 15) if correct else 0
    return {
        "correct": correct,
        "score_delta": score_delta,
        "feedback": "灯亮，答对了！" if correct else "再想一步，年味快出来了。",
        "hint": riddle["hint"] if attempt < 3 and not correct else None,
        "answer": riddle["answer"] if attempt >= 3 and not correct else None,
        "completed": correct or attempt >= 3,
    }
```

### 步骤 4：运行灯谜测试

运行：`pytest tests/test_spring_festival.py -q`

预期：灯谜测试通过。

### 步骤 5：实现豆包提示降级测试

```python
@pytest.mark.asyncio
async def test_riddle_hint_falls_back_when_model_fails():
    result = await judge_riddle_with_hint(
        "firecracker",
        "饺子",
        attempt=1,
        hints_used=0,
        service=FailingService(),
    )

    assert result["correct"] is False
    assert result["hint"] == "想想过年时会在院子里噼啪响的东西。"
```

实现模型提示后运行测试，预期通过。

## 任务 4：FastAPI 路由与入口

**文件：**

- 创建：`server/spring_api.py`
- 修改：`server/main.py`
- 修改：`prototypes/index.html`
- 测试：`tests/test_spring_festival.py`

### 步骤 1：编写接口测试

```python
def test_spring_dialect_endpoint(isolated_client):
    response = isolated_client.post(
        "/api/spring/dialect",
        json={"transcript": "阿拉今朝去白相", "self_reported_hint": ""},
    )

    assert response.status_code == 200
    assert response.json()["region"] == "江浙沪吴语文化区"
    assert "api_key" not in response.text.lower()
```

### 步骤 2：运行接口测试确认 404

运行：`pytest tests/test_spring_festival.py::test_spring_dialect_endpoint -q`

预期：状态码 404。

### 步骤 3：注册路由

```python
from server.spring_api import router as spring_router

app.include_router(spring_router)
```

实现 `GET /api/spring/status`、`POST /api/spring/dialect`、`POST /api/spring/riddle/start` 和 `POST /api/spring/riddle/answer`。Pydantic 限制输入长度和尝试次数。

### 步骤 4：运行后端测试

运行：`pytest tests/test_spring_festival.py -q`

预期：全部通过。

### 步骤 5：在总览加入活动入口

在 `index.html` 主导航加入：

```html
<a class="nav-spring" href="spring-festival.html">
  <span class="nav-index">05</span>
  <span class="nav-name">新春声场</span>
  <span class="nav-count">NEW</span>
</a>
```

在 `app.css` 增加 `.side-nav a.nav-spring` 的朱砂色左边框，不改变其他工作台。

## 任务 5：活动页面与交互

**文件：**

- 创建：`prototypes/spring-festival.html`
- 创建：`prototypes/assets/spring.css`
- 创建：`prototypes/assets/spring.js`

### 步骤 1：搭建语义结构

页面包括：

- 顶栏活动名、返回 Signal Desk、豆包与浏览器语音状态。
- 两个模式按钮，使用 `aria-pressed` 表示当前模式。
- 中央声波灯笼，录音按钮带清晰状态文字。
- 实时候选文本、可编辑输入框和提交按钮。
- 方言结果区或灯谜题面/提示/进度/计分。
- 生成分享卡按钮、Canvas 预览和下载链接。

页面不得把 API Key 写入 HTML、JS 或 data 属性。

### 步骤 2：实现录音与语音识别

- `MediaRecorder` 用于声波动效，不把 Blob 发送到服务器。
- `webkitSpeechRecognition` 或 `SpeechRecognition` 用于获得转写，语言设为 `zh-CN`。
- 识别失败或不支持时，聚焦文本输入并显示可执行提示。
- 录音按钮在无麦克风权限时恢复可用，不能永久禁用。

### 步骤 3：实现方言流程

- 提交转写至 `/api/spring/dialect`。
- 结果展示地区、置信度、依据、祝福和来源。
- 更新分享卡预览。

### 步骤 4：实现三题灯谜流程

- 每题从后端获取，调用方传递已用 ID。
- 当前尝试最多三次，显示剩余机会和提示。
- 答题后更新分数、进度与下一题按钮。
- 第三题完成后显示总分和等级。

### 步骤 5：实现 Canvas 分享卡

- 使用 900 × 1440 竖版画布。
- 方言卡展示地区、依据、祝福。
- 灯谜卡展示福气值、答对题数和等级。
- 提供 `download` 链接，不依赖第三方图片服务。

### 步骤 6：实现视觉和响应式

- 只使用设计规格中的六个主色。
- 声波灯笼是唯一持续性动效。
- 断点：1180px 三列转两列，860px 转单列，480px 缩小字号和间距。
- 通过 `:focus-visible` 保持键盘焦点。
- `prefers-reduced-motion` 下关闭扩散和呼吸动画。

### 步骤 7：静态检查

运行：

```powershell
rg -n "API_KEY|DOUBAO_API_KEY|Authorization" prototypes\spring-festival.html prototypes\assets\spring.*
```

预期：无输出。

## 任务 6：端到端验收

**文件：**

- 修改：`README.md`
- 验证：浏览器和 pytest

### 步骤 1：更新启动说明

README 增加：

```text
春节活动：http://127.0.0.1:8000/spring-festival.html
豆包配置：D:\AI_ProjX\.env\env.doubao.txt
可选覆盖：DOUBAO_MODEL、DOUBAO_API_URL、DOUBAO_API_KEY
```

### 步骤 2：运行全部测试

运行：`pytest -q`

预期：现有测试和新增测试全部通过。

### 步骤 3：启动服务

运行：`.\run.ps1`

预期：服务监听 `http://127.0.0.1:8000/`。

### 步骤 4：浏览器验收桌面端

验证：

- 两个模式可切换。
- 文本输入可完成乡音猜测。
- 三题灯谜可完成一轮。
- 两种分享卡都生成 PNG。
- 模型失败时接口返回 `source=fallback`，页面不白屏。

### 步骤 5：浏览器验收移动端

以 390 × 844 检查：

- 页面无横向滚动。
- 录音按钮和输入框可见。
- 结果卡不遮挡主要按钮。
- 触控目标至少 44px。

### 步骤 6：真实豆包配置检查

访问 `/api/spring/status`：

- `configured` 为 `true` 时，运行一次方言判断和一次错误灯谜提示，确认 `source=doubao`。
- 若模型 ID 不被当前 Key 接受，使用 `DOUBAO_MODEL` 覆盖为账号可用模型，并记录在 README。

## 自检

- 规格中的两个玩法、降级、分享卡、隐私和响应式要求均有对应任务。
- 不存在待定功能或未定义类型。
- 方言和灯谜使用同一 `DoubaoService.chat_json()` 接口。
- 风险：网页语音识别无法判断真实声学口音，规格已限制为趣味文化区域猜测。

## 执行记录

- 2026-11-15：实现完成，17 项 pytest 通过，JavaScript 语法检查通过。
- 2026-11-15：浏览器实测完成乡音猜测、三题灯谜、两张分享卡和 390px 移动布局。
- 2026-11-15：`env.doubao.txt` 的 Key 被上游拒绝，活动按设计使用本地兜底；
  实际麦克风授权未在自动验收中点击确认。

## 修订 2：改用 Seeduplex 语音协议

- 根因：`env.doubao.txt` 属于豆包语音 Seeduplex，不是方舟 Chat Completions。
- 修复：新增 `server/seeduplex_service.py`，按手册连接 WSS、发送 16 kHz PCM，
  聚合用户转写、助手文本和 24 kHz 回复音频。
- 活动页：录音结束后上传到 `/api/spring/voice`，显示 Seeduplex 回复文本和播放器；
  保留导入录音、键盘输入和文字判题降级。
- 验证：真实 Key 完成 `session.create`、音频输入、回复音频和 `session.closed`；
  语音转写与回复 WAV 已通过活动接口返回。


