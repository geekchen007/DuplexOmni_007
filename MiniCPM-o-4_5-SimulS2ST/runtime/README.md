# 流式回放契约

每场独立重置，先用首场前 10 秒预热再清状态。按源时钟喂入一秒块，屏蔽参考切句。英文 ASR 旁路运行，中文文本与译音共享会话。先保留原生 Duplex 基线，再逐项实现连续 Talker 与声码器、短语 WAIT 排空、24 单元 KV 裁剪与位置重排。EOF 后最多 60 个排空单元且不超过 60 秒。记录队列峰值及超时余量。

runs/<run_id>/ 保存配置快照、环境、输出 WAV 和 events.jsonl。每行记录 talk_id、递增 seq、event、已读源时长 source_ms、相对单调时钟 wall_ms、关联 phrase_id、文本增量或 PCM 样本范围。事件包括输入到达、模型读入、不可撤回提交、首码、PCM 就绪、实际播放、EOF、结束及错误。无播放时钟则标为缺测，不能用 PCM 就绪冒充首声。

CU 以已到达源音频定位输出，CA 加入计算耗时，实际可听时间另报。重建译音时间线时保留静音与串行播放约束。保存原始时间戳以便调整对齐口径。

## 快照加载

`load_snapshot(kind)` 只接受 `base` 或 `released`，默认从本地缓存读取配置指定的固定 revision。它关闭视觉分支、使用 fast tokenizer 和 SDPA，并把底座快照的 `assets/token2wav` 显式传给 `init_tts()`。缺少文件、CUDA、模型能力或特殊 token ID 不匹配时直接失败，不访问替代 revision。

先在 Linux CUDA 主机缓存两份快照及底座的 `assets/token2wav/*`，再执行真实加载和授权短音频生成检查。离线单测只验证参数与失败条件，不能代替这一步。

## 事件与时钟

`source_chunks()` 按样本边界切输入并保留静音与不足一秒的尾块。`EventLog` 为每个 talk 维护独立递增 `seq`，拒绝倒退的 `source_ms`、`wall_ms`、未知事件以及缺失的提交文本或 PCM 范围。同一日志文件只能新写入，避免续跑时重号。
