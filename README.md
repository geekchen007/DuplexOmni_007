# Signal Desk

全双工语音数据产线的 P0 实现。现有五个 HTML 工作台已连接 FastAPI 和
DashScope 真实模型，可完成：

```text
任务 → 剧本 → 双角色 TTS → 双轨 WAV → 事件质检 → 发布 ZIP
```

## 启动

配置文件默认读取：

```text
D:\AI_ProjX\.env\.env.dashscope
```

也可以设置 `DASHSCOPE_ENV_FILE` 指向其他文件。密钥只在后端读取，不会返回前端。

```powershell
pip install -r requirements.txt
.\run.ps1
```

打开 <http://127.0.0.1:8000/>。

首次使用可打开[操作指南与常见问题](http://127.0.0.1:8000/guide.html)，
按步骤完成真人录制、双轨导入、脚本合成、事件复核和发布包下载。

任务台提供 20 个场景模板，每个模板 3 条可填入的示例，共 60 条；
覆盖出行预订、生活服务、效率设备、信息讲解和自然对话。
脚本合成可选丰富交互配方，要求附和、打断、插问和等待实际出现在音频中，
也支持定向单行为配方。合成时间轴不是自然双工实测结果。

混合生产使用豆包 Seeduplex `1.2.6.1` 持续双向音频流：豆包先开场，
麦克风持续上传，模型音频块即时播放，自然判停由豆包处理。配置文件默认读取
`D:\AI_ProjX\.env\env.doubao.txt`，可用 `DOUBAO_ENV_FILE` 覆盖，密钥只在后端读取。
开始一次即可直接聊天，无需逐轮录音或发送。识别到发言时依据豆包通知清空旧播放队列。
按浏览器播放记录保存双轨，保留原始流与事件；中断标为待返工。每次最多十分钟。
附和、打断和插问仍需听音复核；浏览器时间轴未校准声学延迟，不能当作精确声学指标。

开发模式：

```powershell
.\run.ps1 -Reload
```

## 真实模型

- 剧本：`qwen-flash`
- 语音：`qwen3-tts-flash`
- 转写：`qwen3-asr-flash`
- 用户音色：`Serena`
- 助手音色：`Cherry`

模型名和音色可通过 `DASHSCOPE_CHAT_MODEL`、`DASHSCOPE_TTS_MODEL`、
`DASHSCOPE_ASR_MODEL`、`PIPELINE_USER_VOICE`、`PIPELINE_ASSISTANT_VOICE` 覆盖。

## 春节活动

打开 <http://127.0.0.1:8000/spring-festival.html>，可直接体验：

- 乡音猜猜看：录音通过豆包 Seeduplex 转写并获得语音回应，再生成乡音卡。
- 新春猜灯谜：语音答案由 Seeduplex 转写，按标准灯谜判题并播放豆包回应。

豆包配置默认读取：

```text
D:\AI_ProjX\.env\env.doubao.txt
```

支持裸 API Key、单行 `DOUBAO_API_KEY=...`，以及包含说明文字与
`豆包语音 API Key=...` 的多行文件。语音连接默认使用
`wss://openspeech.bytedance.com/api/v3/duplex/realtime/dialogue`，
模型为 `1.2.6.1`。

可通过 `DOUBAO_ENV_FILE`、`DOUBAO_API_KEY` 和 `DOUBAO_SPEECH_URL`
覆盖。Seeduplex 请求失败时，语音入口会显示明确错误，文字输入仍可使用本地
方言词汇规则和灯谜题库完成活动。

录音会上传给本地 FastAPI 服务并转发到豆包语音接口；原始上传和临时 16 kHz
转码文件在请求结束后删除，只保留当前活动需要播放的 24 kHz 回复音频。
麦克风被拒绝时，可使用“导入录音”或直接输入文字。

## 功能

- 任务台：创建真实合成批次，等待模型生成后自动进入质检。
- 录制台：浏览器麦克风录制并上传；也支持导入两个真实音轨。上传后自动执行 ASR。
- 混合生产：真人与豆包持续流式对话，可直接插话，保存真人与助手已播放双轨。
- 双轨质检：播放真实混音，查看独立轨道、事件、转写和修订冲突。
- 发布台：只编译全部事件均通过的会话，生成 manifest、events、checksums 和 ZIP。
- 总览：读取真实会话、事件、通过率和最新发布。

## 数据目录

```text
runtime/
  pipeline.db
  media/sessions/<session_id>/
    user.wav
    assistant.wav
    mix.wav
    manifest.json
  releases/<release_id>/
    manifest.jsonl
    events.jsonl
    checksums.sha256
    audio/
  releases/<release_id>.zip
```

## API

交互式文档：<http://127.0.0.1:8000/api/docs>

主要接口：

- `GET /api/health`
- `POST /api/tasks`
- `POST /api/sessions/generate`
- `POST /api/hybrid/sessions`
- `GET /api/hybrid/status`
- `WS /api/hybrid/stream/{task_id}`：持续 PCM16 输入、流式播放与播放进度确认。
- `POST /api/hybrid/sessions/{id}/turn`
- `POST /api/hybrid/sessions/{id}/finish`
- `POST /api/sessions/{id}/tracks/{user|assistant}`
- `PATCH /api/sessions/{id}/events/{event_id}`
- `POST /api/sessions/{id}/approve`
- `POST /api/releases`
- `GET /api/releases/{id}/download`

## 测试

```powershell
pytest -q
```

测试使用临时目录，不调用真实模型。
