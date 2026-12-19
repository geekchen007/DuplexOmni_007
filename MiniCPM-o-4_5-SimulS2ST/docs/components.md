# 上游证据与接入选择

## 可核查的复现边界

[作者模型卡](https://huggingface.co/owaski/MiniCPM-o-4_5-SimulS2ST-zh-r4-1000h/blob/bbb7a086177451b28ae07935800625e6629916da/README.md) 给出合并权重、训练配方与 Open-LiveTranslate 提交号。此次检索未找到对应训练、评测源码或原始逐例对齐。发布权重限制非商业使用，原音色授权存在不确定性。使用另获授权的音色并在结果中标注差异。

- [args.json](https://huggingface.co/owaski/MiniCPM-o-4_5-SimulS2ST-zh-r4-1000h/blob/bbb7a086177451b28ae07935800625e6629916da/args.json) 指向集群上的 loss_plugin.py，模型和模板为 minicpmo4_5_duplex，损失为 minicpm_duplex。[SWIFT 讨论](https://github.com/modelscope/ms-swift/issues/10368) 涉及 Megatron 支持，不能据此推断标准 SFT 已支持双路监督。
- [duplex_settings.json](https://huggingface.co/owaski/MiniCPM-o-4_5-SimulS2ST-zh-r4-1000h/blob/bbb7a086177451b28ae07935800625e6629916da/duplex_settings.json) 中 DUPLEX_ACCUM=4，但导出的 Trainer 参数为 2。采用后者，4 × 2 × 2 = 16，与模型卡一致。原始 243,329 条中 196 条缺语音，剩 243,133 条，按 batch 16 向上取整为 15,196 步。seed 42 无法单独确定抽样集合。
- [底座代码和资源](https://huggingface.co/openbmb/MiniCPM-o-4_5/tree/503e754207c94da6bb26850b4469f367c9ea3582) 提供语音解码资源 assets/token2wav。[Duplex 参考](https://github.com/OpenBMB/MiniCPM-o-Demo/blob/main/docs/en/architecture/duplex.md) 用于核对会话接口。发布版缺少底座禁词表，TTS 注意力和音频配置也不同。原样运行与统一配置的消融分别登记。

## 组件选择

| 环节 | 优先接入与理由 | 接入检查 |
|---|---|---|
| 语料与校验 | [GigaSpeech XL](https://github.com/SpeechColab/GigaSpeech) 与 [Parakeet TDT v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2) 对应作者来源和英文识别器 | 核对许可、音频可用率、英文规范化及 WER 分母 |
| 翻译与筛选 | [Qwen3.8-27B-FP8](https://huggingface.co/Qwen/Qwen3.8-27B-FP8) 贪心翻译，[MetricX-24](https://github.com/google-research/metricx) 走无参考 QE | 保存提示、切句和模型版本，勿把参考模式与 QE 混用 |
| 英中词对齐 | [SimAlign](https://github.com/cisnlp/simalign) 配 LaBSE，备选 [awesome-align](https://github.com/neulab/awesome-align) | 先验证 LaBSE 加载、中文分词与索引回映，替代方案另编号 |
| 合成与定时 | [MOSS-TTS](https://github.com/OpenMOSS/MOSS-TTS) v1.5、[Qwen3-ForcedAligner](https://github.com/QwenLM/Qwen3-ASR)、[minicpmo-utils](https://pypi.org/project/minicpmo-utils/) | TTS 波形经底座语音 tokenizer 重新编码。先验收 25 Hz 码、WAIT 和静音码，不能直接用合成器内部码 |
| 对照系统 | [SimulStreaming](https://github.com/ufal/SimulStreaming) 取英文转写接文本翻译，另接固定中文 TTS。[StreamSpeech](https://github.com/ictnlp/StreamSpeech) 参考数据与训练组织 | Whisper 直接翻译方向是译入英文，英中需验证文本模型中文能力 |
| 评分 | [Speech-to-Speech-Latency](https://github.com/SakaiXue6666/Speech-to-Speech-Latency) 提供 SEGALE 与 LongYAAL，[COMET](https://github.com/Unbabel/COMET) 提供 XCOMET，[SacreBLEU](https://github.com/mjpost/sacrebleu) 记录签名 | 按参考 ID 补齐空句后聚合，保留原工具输出用于核对 |

## 环境隔离

requirements/ 下为候选直接依赖。Linux GPU 主机用匹配 CUDA 的 torch 与 torchaudio，推理装 model.txt，训练另建环境装 train.txt。align.txt 仅用于词对齐，eval.txt 用于基础评分。SoX 为系统工具。NeMo、教师推理、MetricX、MOSS、Qwen3-ASR 和 SEGALE 各自按上游环境部署，经文件交换结果，避免强行共用 Transformers 版本。逐个验证导入、单例推理和输出格式后保存 Git SHA、模型 revision、pip freeze、驱动及 CUDA 版本。目前未做 GPU 依赖解析或版本锁定。
