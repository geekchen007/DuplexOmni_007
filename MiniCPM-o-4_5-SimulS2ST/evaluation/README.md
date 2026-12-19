# 对标协议

[ACL 60/60 dev](https://huggingface.co/datasets/ymoslem/acl-6060) 按五场、468 条参考核对。分句镜像可核对文本，连续回放须取得完整录音并校验时间轴。[IWSLT 2025 MCIF](https://iwslt.org/2025/simultaneous) 英中留作独立验证。按 SoX tempo 生成各档并同步换算参考时间。

1. 相同源流分别跑底座、发布权重、自训、SimulStreaming 级联及有接入权限的小艺。每行附输入块长、硬件、运行时、音色、ASR 和速度。
2. 原文算 WER。中文提交文本和译音回转写分别算分。作者用 ElevenLabs scribe_v2，离线替代可用 Qwen3-ASR，另列结果。SEGALE 重分句，NFKC 后计算语料 BLEU，记录中文分词签名。XCOMET-XL 输入源文、译文和参考。作者 TASER 依赖外部裁判，未纳入首轮。
3. 保留 CU 和 CA 两条时间线，报告 LongYAAL、尾延迟、首条稳定字幕与首声 P50/P95、积压、漏译和重复。空对齐逐条区分真漏译与工具失败。上游默认排除结构性空对齐，复现表按完整参考清单左连接，真漏译给 10 秒和零分，工具失败单报并阻止完整分数发布。penalty.py 仅聚合已算出的句延迟与 XCOMET，不计算 LongYAAL 本身。
4. 作者 1× 译音参照如下，均为单次 dev 结果。独立测试另表。

| 时钟 | BLEU | XCOMET-XL | LongYAAL ms | 尾延迟 ms |
|---|---:|---:|---:|---:|
| CU | 48.62 | 0.773 | 4562 | 3895 |
| CA | 48.78 | 0.774 | 5322 | 4678 |

`score.serial_playback()` 从 PCM 就绪时钟与样本数重建串行时间线：后块不能越过前块，晚到块保留等待空档。CU 与 CA 必须分别传入各自的原始时钟。`nearest_rank()` 与 `delay_summary()` 只聚合已对齐延迟，不替代 SEGALE、LongYAAL 或 XCOMET。
