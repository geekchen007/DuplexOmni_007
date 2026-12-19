# 第三方源码快照

这些目录由 `git clone --depth 1` 建在本地，主仓忽略目录内容。它们只提供源码与
配置，不包含 Hugging Face 模型权重、Git LFS 数据或需要单独安装的 Python 依赖。
训练、推理和评测仍应按 `docs/components.md` 分环境部署。

## 核心链路

| 目录 | 上游 | 固定提交 | 用途 |
| --- | --- | --- | --- |
| `MiniCPM-o` | `OpenBMB/MiniCPM-o` | `c338612890a93889f08be0155c62706c6e4d00ef` | MiniCPM 模型与训练源码；使用稀疏检出，省去演示资产 |
| `MiniCPM-o-Demo` | `OpenBMB/MiniCPM-o-Demo` | `47709a9210dfd71afa76c058e017fc8c4db5c8d2` | Duplex 会话接口参考 |
| `ms-swift` | `modelscope/ms-swift` | `fd4ea9bfbcdc240a8a92ac902d1634f828868def` (`v3.9.1`) | 实验方案锁定的训练框架 |

## 数据制备

| 目录 | 上游 | 固定提交 | 用途 |
| --- | --- | --- | --- |
| `GigaSpeech` | `SpeechColab/GigaSpeech` | `44289e4bb6d65291456cf94de495ea83668d1df1` | 语料导入工具 |
| `metricx` | `google-research/metricx` | `fc4978eb064670f7cc33e93ea4f52d38396b8ae6` | 译文质量筛选 |
| `simalign` | `cisnlp/simalign` | `ca1932a3655e54880f6f92b73c59100c171c31da` | 首选词对齐 |
| `awesome-align` | `neulab/awesome-align` | `5f150d45bbe51e167daf0a84abebaeb07c3323d1` | 词对齐备选 |
| `MOSS-TTS` | `OpenMOSS/MOSS-TTS` | `6d24d68d3cb785c9ce8b627e18e1ae83c162c7f0` | v1.5 译音合成 |
| `Qwen3-ASR` | `QwenLM/Qwen3-ASR` | `7c6daf77a2421100f5fb066495372c00129d39ff` | 强制对齐与独立转写 |

## 基线与评测

| 目录 | 上游 | 固定提交 | 用途 |
| --- | --- | --- | --- |
| `SimulStreaming` | `ufal/SimulStreaming` | `077ea37d5ab4ff98bc567e4507f140dc4e5d5ad6` | 流式对照系统 |
| `StreamSpeech` | `ictnlp/StreamSpeech` | `220273fd13aaae648f7aaae83282df1f60246f93` | 训练与数据组织参考 |
| `Speech-to-Speech-Latency` | `SakaiXue6666/Speech-to-Speech-Latency` | `9455b7746008809084ffdb28e9659b15d607a30e` | SEGALE 与 LongYAAL；使用稀疏检出，省去内置语料与图片 |
| `COMET` | `Unbabel/COMET` | `499c9e110bdb9f23b34b8c18d50350caa83dda98` | XCOMET 评分 |
| `sacrebleu` | `mjpost/sacrebleu` | `c596d9d2072a8f84200574a7a5c56c618e8d37e8` | BLEU 评分 |

`minicpmo-utils`、PEFT 等发布在包索引上的依赖不在此目录重复保存源码；应分别在
推理和训练虚拟环境中安装。多数组件会约束不同版本的 Transformers，不能直接合并到
同一个 Python 环境。
