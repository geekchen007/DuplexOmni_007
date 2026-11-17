# Signal Desk

> 面向真实双轨采集、脚本合成和流式人机对话的事件级语音数据生产与发布工作台。

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.116%2B-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![WebSocket](https://img.shields.io/badge/Streaming-WebSocket-4B32C3)](https://fastapi.tiangolo.com/advanced/websockets/)
[![FFmpeg](https://img.shields.io/badge/FFmpeg-required-007808?logo=ffmpeg&logoColor=white)](https://ffmpeg.org/)

![Signal Desk 总览工作台](prototypes/screens/index-desktop.png)

[项目概览](#项目概览) · [核心能力](#核心能力) · [系统架构](#系统架构) ·
[快速开始](#快速开始) · [使用流程](#使用流程) · [配置说明](#配置说明) ·
[数据与发布](#数据与发布) · [API](#api) · [开发与测试](#开发与测试) ·
[部署与边界](#部署与边界)

---

## 项目概览

Signal Desk 把“任务配方、对话生成、双轨采集、事件质检、版本发布”放在同一条
可追踪的产线中。当前 P0 已连接 DashScope 与豆包真实模型，可从网页完成：

```text
任务 → 剧本 → 双角色 TTS → 双轨 WAV → 事件质检 → 发布 ZIP
```

也可以录制真人双轨，或通过豆包 Seeduplex 与真人进行持续双向音频流对话。
三种来源最终都归一到同一套 `session + event + revision + release` 数据契约。

| 维度 | 当前实现 |
| --- | --- |
| 前端 | 原生 HTML / CSS / JavaScript，无构建步骤 |
| 后端 | Python 3.11+、FastAPI、Uvicorn |
| 实时语音 | WebSocket 持续 PCM16 输入、模型音频块流式播放 |
| 数据存储 | SQLite WAL、本地 WAV、可下载 ZIP |
| 合成模型 | `qwen-flash`、`qwen3-tts-flash`、`qwen3-asr-flash` |
| 混合对话 | 豆包 Seeduplex `1.2.6.1` |
| 音频格式 | 24 kHz PCM16 双轨 WAV；上传音频经 FFmpeg 转码 |
| 回放选择 | `Serena`（用户）、`Cherry`（助手） |

## 核心能力

- **任务配方**：20 个场景模板、每个模板 3 条示例，共 60 条可填入示例。
- **脚本合成**：先生成并校验结构化蓝本，再渲染双角色 TTS，最后按时间轴合成独立轨。
- **丰富交互**：支持附和、打断、插问、等待和定向单行为配方。
- **真人采集**：浏览器录音或导入两条真实音轨，上传后自动执行 ASR。
- **流式混合生产**：真人与豆包持续对话，支持插话、即时播放和播放进度确认。
- **事件质检**：按事件查看双轨、转写和处理结果，支持乐观并发修订与历史保留。
- **发布门禁**：只编译全部事件通过的会话，输出 manifest、事件、校验和与 ZIP。
- **生产总览**：查看会话、事件、通过率、音频时长和最新发布。

## 系统架构

### 三种生产方式

| 方式 | 数据来源 | 适用场景 | 当前实现 |
| --- | --- | --- | --- |
| 脚本合成 | Qwen 剧本 + 双角色 TTS | 批量构造可控交互样本 | 已连接真实模型，时间轴为合成结果 |
| 真人双轨 | 麦克风录制或音轨导入 | 保留真实声学表现 | 上传、ASR、混音、事件初审 |
| 混合生产 | 真人麦克风 + Seeduplex | 真实打断、附和与插问 | 持续双向流、播放记录、双轨落盘 |

三种方式只在采集或生成入口不同。进入质检后统一使用会话、事件、修订和发布对象。

### 统一数据对象

```text
Session
├── Track(user / assistant / mix)
├── Event(type, actor, start_ms, end_ms, expected_action)
├── AnnotationRevision(revision, reviewer, review_note)
└── Release(manifest, events, checksums, summary, archive)
```

时间使用整数毫秒，事件通过 `revision` 做乐观并发控制。旧版本提交会返回冲突，
不会静默覆盖已审核内容。

### 模块职责

| 层 | 关键文件 | 职责 |
| --- | --- | --- |
| 前端工作台 | `prototypes/` | 总览、任务台、录制台、质检台、发布台、混合采集、春节活动 |
| HTTP 应用 | `server/main.py` | FastAPI 生命周期、页面挂载和主业务 API |
| 流式对话 | `server/duplex_stream.py` | WebSocket 会话、PCM16 分帧、播放确认和双轨落盘 |
| 混合采集 | `server/hybrid_api.py`、`server/hybrid_service.py` | 分轮上传、豆包对话、真实播放区间校验 |
| 模型适配 | `server/dashscope_service.py`、`server/seeduplex_service.py` | Chat、TTS、ASR、Seeduplex WebSocket 协议 |
| 合成执行 | `server/generator.py` | 结构化剧本、TTS 调度、双轨时间轴与事件抽取 |
| 音频处理 | `server/audio.py` | FFmpeg 转码、重采样、双轨混音、SHA-256 |
| 数据访问 | `server/database.py` | SQLite WAL、会话、事件修订、发布记录 |
| 发布编译 | `server/release_service.py` | 审批门禁、稳定清单哈希、校验和与 ZIP |
| 春节活动 | `server/spring_api.py`、`server/spring_service.py` | 乡音识别、灯谜判题、语音互动与降级 |

### 核心数据流

```text
浏览器工作台
  → FastAPI 参数校验
  → DashScope 生成 / 用户上传 / Seeduplex 流式对话
  → FFmpeg 与音频归一化
  → user.wav + assistant.wav + mix.wav
  → SQLite 会话与事件
  → 双轨质检与事件修订
  → 发布编译器
  → manifest.jsonl + events.jsonl + checksums.sha256 + ZIP
```

## 快速开始

### 1. 环境要求

需要 **Python 3.11+** 和 **FFmpeg**：

```powershell
python --version
ffmpeg -version
```

Windows 尚未安装 FFmpeg 时：

```powershell
winget install Gyan.FFmpeg
```

安装后重新打开终端，确认 `ffmpeg -version` 可用。

### 2. 安装依赖

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

也可以不创建虚拟环境，直接使用当前 Python：

```powershell
python -m pip install -r requirements.txt
```

### 3. 配置 DashScope

默认密钥文件：

```text
D:\AI_ProjX\.env\.env.dashscope
```

文件至少包含：

```dotenv
API_LOGGER_API_KEY=你的 DashScope API Key
API_LOGGER_API_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
API_LOGGER_MODEL=qwen-flash
```

也可以使用进程环境变量：

```powershell
$env:DASHSCOPE_API_KEY = "你的 DashScope API Key"
```

`DASHSCOPE_API_KEY` 优先于密钥文件中的 `API_LOGGER_API_KEY`。密钥只在后端读取，
不会写入前端页面或返回浏览器。

自定义密钥文件时，不经过 `run.ps1`，直接启动 Uvicorn：

```powershell
$env:DASHSCOPE_ENV_FILE = "D:\path\to\keys.env"
python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
```

> `run.ps1` 会把 `DASHSCOPE_ENV_FILE` 设置为上面的默认路径，因此使用自定义文件时
> 需要直接执行 Uvicorn，或修改启动脚本。

### 4. 可选：配置豆包 Seeduplex

混合生产、乡音识别和语音灯谜使用豆包。默认配置文件：

```text
D:\AI_ProjX\.env\env.doubao.txt
```

支持单行：

```dotenv
DOUBAO_API_KEY=你的豆包语音 API Key
```

也支持带说明文字的多行文件，以及 `ARK_API_KEY`、`ARK_MODEL`、
`ARK_BASE_URL` 等兼容字段。未配置豆包时，脚本合成、真人双轨和文字灯谜仍可使用。

### 5. 启动服务

```powershell
.\run.ps1
```

打开：

- 总览：<http://127.0.0.1:8000/>
- 操作指南：<http://127.0.0.1:8000/guide.html>
- API 文档：<http://127.0.0.1:8000/api/docs>
- 健康检查：<http://127.0.0.1:8000/api/health>

开发模式：

```powershell
.\run.ps1 -Reload
```

指定端口：

```powershell
.\run.ps1 -Port 8080
```

前台运行时使用 `Ctrl+C` 停止服务。不要直接以 `file://` 打开
`prototypes/` 中的页面，真实数据、模型调用、录音和媒体文件都依赖后端源站。

## 使用流程

### 页面入口

| 页面 | 地址 | 主要用途 |
| --- | --- | --- |
| 总览 | `/` | 查看生产链、会话、事件、通过率和最新发布 |
| 任务台 | `/task-console.html` | 选择场景模板、交互配方和事件配额 |
| 录制台 | `/recording-room.html` | 麦克风录制、双轨导入与自动 ASR |
| 混合房间 | `/hybrid-room.html?task=<id>` | 真人与 Seeduplex 持续双向对话 |
| 双轨质检 | `/qa-workbench.html` | 播放混音、检查独立轨、修订事件 |
| 发布台 | `/release-compiler.html` | 编译已通过会话并下载数据包 |
| 操作指南 | `/guide.html` | 分步骤操作说明与常见问题 |
| 春节活动 | `/spring-festival.html` | 乡音猜猜看与新春猜灯谜 |

### 推荐生产流程

1. **建立任务**：在任务台选择模板，填写场景并设置目标事件数。
2. **生成或采集**：选择脚本合成、真人双轨或混合生产。
3. **检查双轨**：在质检台试听混音，查看独立轨、转写和事件时间。
4. **复核事件**：修改预期动作或状态，填写复核说明；每次修改都有修订记录。
5. **批准会话**：所有事件通过后，会话才可进入发布范围。
6. **编译发布**：在发布台选择语言和名称，生成可追溯 ZIP。

### 脚本合成

- 剧本由 `qwen-flash` 生成，并通过 Pydantic 结构校验。
- 双角色语音由 `qwen3-tts-flash` 渲染，默认音色为 `Serena` 和 `Cherry`。
- 附和、打断、插问和等待会写入时间轴与实际事件。
- 合成时间轴用于可控造数，不等同于自然双工实测。

### 真人双轨

- 支持 `.webm`、`.wav`、`.mp3`、`.m4a`、`.ogg`、`.mp4`。
- 单条完整音轨上传上限为 80 MB。
- FFmpeg 统一转为 24 kHz 单声道 PCM16，再生成双声道混音。
- 自动 ASR 失败时仍保留真实音频，并将警告写入事件详情供人工复核。
- 浏览器麦克风需要 `localhost` 或 HTTPS，并需要用户授权。

### 混合生产与 Seeduplex

豆包先开场，麦克风持续上传，模型音频块即时播放，自然判停由豆包处理。
开始一次即可直接聊天，无需逐轮录音或发送。识别到用户发言时，页面依据豆包通知
清空旧播放队列。

- 输入采样率：16 kHz；输出采样率：24 kHz。
- 每一次交互最多 10 分钟，单段上传上限 30 MB。
- 保存真人与助手实际已播放双轨、原始流和事件。
- 中断的会话标记为待返工，并保留可复核记录。
- 浏览器时间轴尚未校准声学延迟，不能直接作为精确首字或端点延迟指标。

### 春节活动

打开 <http://127.0.0.1:8000/spring-festival.html>：

- **乡音猜猜看**：录音经 Seeduplex 转写，生成乡音卡。
- **新春猜灯谜**：语音答案由 Seeduplex 转写，按题库判题并播放语音回应。

Seeduplex 不可用时，页面会显示明确错误；文字输入仍可使用本地方言词汇规则和灯谜题库。
录音会转发到豆包语音接口，原始上传和临时 16 kHz 转码文件在请求结束后删除，
只保留当前活动播放所需的 24 kHz 回复音频。

## 配置说明

### DashScope

| 环境变量 | 默认值 | 作用 |
| --- | --- | --- |
| `DASHSCOPE_ENV_FILE` | `D:\AI_ProjX\.env\.env.dashscope` | 密钥文件路径 |
| `DASHSCOPE_API_KEY` | 空 | DashScope API Key，优先于文件配置 |
| `DASHSCOPE_API_URL` | `https://dashscope.aliyuncs.com/compatible-mode/v1` | Chat 兼容接口 |
| `DASHSCOPE_CHAT_MODEL` | `qwen-flash` | 剧本与活动文本模型 |
| `DASHSCOPE_TTS_MODEL` | `qwen3-tts-flash` | 双角色语音合成 |
| `DASHSCOPE_ASR_MODEL` | `qwen3-asr-flash` | 真人音轨转写 |
| `PIPELINE_USER_VOICE` | `Serena` | 用户音色 |
| `PIPELINE_ASSISTANT_VOICE` | `Cherry` | 助手音色 |
| `PIPELINE_RUNTIME_DIR` | `<项目根>/runtime` | 数据库、媒体和发布目录 |

### 豆包 Seeduplex

| 环境变量 | 作用 |
| --- | --- |
| `DOUBAO_ENV_FILE` | 豆包配置文件路径 |
| `DOUBAO_API_KEY` | 豆包 API Key |
| `DOUBAO_MODEL` | 对话模型，默认 `1.2.6.1` |
| `DOUBAO_API_URL` | 豆包 OpenAPI 地址 |
| `DOUBAO_SPEECH_URL` | 双向语音 WebSocket 地址 |

默认语音地址：

```text
wss://openspeech.bytedance.com/api/v3/duplex/realtime/dialogue
```

配置在进程启动时读取并缓存。修改密钥文件或模型配置后需要重启服务。

## 项目结构

```text
full_duplex_data_pipeline/
├── README.md
├── requirements.txt
├── run.ps1                         # Windows 启动脚本
├── pytest.ini
├── server/                         # FastAPI 应用与业务模块
│   ├── main.py                     # 主路由、前端和媒体挂载
│   ├── config.py                   # 环境文件与模型配置
│   ├── database.py                 # SQLite 数据访问与修订
│   ├── audio.py                    # 音频转码、重采样与混音
│   ├── dashscope_service.py        # Chat / TTS / ASR 适配
│   ├── generator.py                # 结构化剧本与双轨合成
│   ├── hybrid_api.py               # 真人 × AI 分轮采集 API
│   ├── hybrid_service.py           # 播放记录校验与双轨构建
│   ├── duplex_stream.py            # Seeduplex WebSocket 持续双向流
│   ├── seeduplex_service.py        # 豆包语音协议客户端
│   ├── spring_api.py               # 春节活动 API
│   ├── spring_service.py           # 乡音与灯谜业务
│   └── release_service.py          # 发布门禁与 ZIP 编译
├── prototypes/                     # 可直接由 FastAPI 提供的前端页面
│   ├── assets/                     # CSS、JavaScript、场景目录
│   └── screens/                    # 桌面端与移动端界面截图
├── tests/                          # Python、页面逻辑和流式采集回归测试
├── docs/                           # 方案、产品故事与交互规格
├── opensource/                     # 4 个 Git submodule 参考项目
├── runtime/                        # 本机数据库、音频和发布包，不纳入版本控制
└── runtime_test_archive/           # 早期测试数据归档，不纳入版本控制
```

`runtime/` 和 `runtime_test_archive/` 可能包含真实录音和会话数据。仓库默认忽略这两个目录；
备份时应整体保护，公开发布前应完成脱敏和授权检查。

## 数据与发布

### 运行时目录

```text
runtime/
├── pipeline.db
├── media/sessions/<session_id>/
│   ├── user.wav
│   ├── assistant.wav
│   ├── mix.wav
│   └── manifest.json
└── releases/<release_id>/
    ├── manifest.jsonl
    ├── events.jsonl
    ├── summary.json
    ├── checksums.sha256
    ├── audio/
    └── <release_id>.zip
```

SQLite 使用 WAL 模式，保存任务、会话、事件、事件修订和发布记录。WAV 文件独立存放，
数据库只保存路径、字节数和 SHA-256。

### 发布包

发布编译器只选择指定语言下状态为 `approved` 的会话，并生成：

- `manifest.jsonl`：会话、音轨、转写、模型元数据与 manifest hash。
- `events.jsonl`：事件时间窗、预期动作、复核状态与修订号。
- `summary.json`：样本数、事件数、音频时长、来源分布和 split 摘要。
- `checksums.sha256`：发布目录内除自身外所有文件校验和。
- `audio/`：冻结后的用户、助手和混音轨。
- `<release_id>.zip`：上述内容的可下载归档。

发布 ID 和时间戳会变化；同一输入集合的稳定 `manifest_hash` 不包含 `release_id`。

## API

交互式文档：<http://127.0.0.1:8000/api/docs>

### 系统与任务

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `/api/health` | 服务与模型配置状态 |
| `GET` | `/api/dashboard` | 生产总览统计 |
| `GET` | `/api/tasks` | 任务列表 |
| `POST` | `/api/tasks` | 创建任务 |
| `GET` | `/api/tasks/{task_id}` | 任务详情 |
| `GET` | `/api/system/ffmpeg` | FFmpeg 可用性 |

### 会话与质检

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `/api/sessions` | 会话列表 |
| `GET` | `/api/sessions/latest` | 最新会话 |
| `GET` | `/api/sessions/{session_id}` | 会话详情 |
| `POST` | `/api/sessions` | 创建真人双轨占位会话 |
| `POST` | `/api/sessions/generate` | 使用真实模型生成脚本合成会话 |
| `POST` | `/api/sessions/{id}/tracks/{user\|assistant}` | 上传并归一化独立音轨 |
| `PATCH` | `/api/sessions/{id}/events/{event_id}` | 按修订号更新事件 |
| `POST` | `/api/sessions/{id}/approve` | 批量批准会话事件 |

### 混合采集

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `/api/hybrid/status` | Seeduplex 配置状态 |
| `POST` | `/api/hybrid/sessions` | 创建 AI 开场会话 |
| `POST` | `/api/hybrid/sessions/{id}/turn` | 提交单段真实麦克风录音 |
| `WS` | `/api/hybrid/stream/{task_id}` | 持续 PCM16 输入、流式播放与进度确认 |
| `POST` | `/api/hybrid/sessions/{id}/finish` | 按播放记录生成最终双轨 |

### 发布

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `/api/releases` | 发布列表 |
| `GET` | `/api/releases/latest` | 最新发布 |
| `POST` | `/api/releases` | 编译已批准会话 |
| `GET` | `/api/releases/{id}/download` | 下载发布 ZIP |

### 春节活动

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `/api/spring/status` | 豆包配置与活动降级状态 |
| `POST` | `/api/spring/dialect` | 乡音识别与卡片文案 |
| `POST` | `/api/spring/riddle/start` | 开始一轮灯谜 |
| `POST` | `/api/spring/riddle/answer` | 判断文字答案 |
| `POST` | `/api/spring/voice` | 语音转写、判题与语音回应 |

## 开发与测试

运行自动化测试：

```powershell
python -m pytest -q
```

测试使用临时运行目录、临时 SQLite 和模拟模型，不调用真实 API，也不会修改本机
`runtime/`。当前测试覆盖任务与会话流程、事件修订冲突、发布编译、流式协议、
混合采集、场景目录、春节活动和页面交互逻辑。

针对性运行：

```powershell
python -m pytest tests/test_pipeline.py -q
python -m pytest tests/test_interaction_production.py -q
python -m pytest tests/test_duplex_stream.py -q
```

`tests/check_*.py` 和 `tests/check_capture_worklet.js` 是联调检查脚本，可能依赖正在运行的服务
或真实浏览器环境，不应替代自动化回归测试。

## 部署与边界

当前版本适合本机或受控内网使用：

- FastAPI 默认只监听 `127.0.0.1:8000`。
- 混合采集锁是进程内状态，当前应使用**单 Worker**；横向扩容前需要共享锁、
  任务队列和对象存储。
- 项目尚未实现用户登录、角色权限、租户隔离和接口限流，不应直接暴露到公网。
- SQLite 和本地媒体目录属于当前实例；多人并发和长期归档前应迁移到 PostgreSQL
  与 S3/MinIO。
- 合成时间轴、浏览器播放时间轴和声学延迟不是同一指标；事件结论仍需听音复核。
- 发布统计目前提供 train/test 数量摘要，但尚未生成独立 train/test 文件；
  `family_cross` 为当前占位值，正式训练前必须实现成员族切分并验证为零。
- 审核流程当前没有独立身份系统，`reviewer` 字段由调用方提供。

停止服务后应整体备份 `runtime/`，并单独保管项目外的密钥文件。不要只复制正在写入的
SQLite 主文件，应同时保留 WAL 相关文件或先正常停止服务。

## 开源参考

四个上游项目以 Git submodule 固定版本，仅作为实现参考，未直接拼入产品构建：

| 目录 | 主要作用 | 许可证 |
| --- | --- | --- |
| `opensource/DuplexOmni/` | 端到端合成数据 DAG、TTS、对齐、codec 和噪声 | Apache-2.0 |
| `opensource/duplexgen-code/` | 词级决策点、话轮预测和偏好标注 | Apache-2.0 |
| `opensource/DuplexChat/` | 双人重建、分离、可恢复分片采集 | MIT |
| `opensource/Easy-Turn/` | 声学与语言融合的话轮状态基线 | Apache-2.0 |

首次克隆完整工作区：

```powershell
git clone --recurse-submodules https://github.com/geekchen007/DuplexOmni_007.git
```

已克隆后初始化子模块：

```powershell
git submodule update --init --recursive
```

上游许可证不等于数据授权。模型权重、checkpoint、训练集和原始播客音频均未随主仓库分发。
详见 [opensource/README.md](opensource/README.md)。

## 项目文档

- [全双工语音数据产线方案](docs/data_pipeline_solution.md)
- [产品交互故事](docs/full_duplex_data_pipeline_story.html)
- [豆包 Seeduplex 集成故事](docs/doubao_seeduplex_integration_story.html)
- [小艺 Omni 演示故事](docs/Xiaoyi_Omni_Demo_Story.html)
- [春节营销调研](docs/Xiaoyi_Spring_Festival_Marketing_Research.md)
- [前端页面说明](prototypes/README.md)
- [开源参考与许可证](opensource/README.md)
