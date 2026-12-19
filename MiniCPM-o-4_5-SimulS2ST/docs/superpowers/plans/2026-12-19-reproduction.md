# MiniCPM-o 4.5 英中同传复现实施计划

**目标**　分别交付发布权重复测和从 OpenBMB 底座独立训练的结果，保留作者参照列。

**架构**　离线数据工厂生成按 ID 连接的语料、对齐和语音码。训练与流式回放使用相同的时间单位、token 预算和模型版本。评分只消费回放日志和独立参考答案。

**技术栈**　Python 3.11+、PyTorch、Transformers、PEFT、可选 ms-swift 插件、OpenBMB Duplex、SEGALE、SacreBLEU、XCOMET。

## 首次交付与后续验收

- [x] 核对模型卡、实际训练参数、双工设置及评分实现。见 [组件选型](../../components.md) 和 configs/reproduction.toml。
- [x] 本轮建立 data、training、runtime、evaluation 接口文档，完成候选释放和句级罚分的 CPU 测试。运行 python -m unittest discover -s tests -v。
- [ ] 第 1 周在 Linux CUDA 环境建立 runtime/load.py 和 tests/test_load.py。固定两份快照及底座 token2wav 资源，审阅远程代码并离线加载。检查 fast tokenizer、无视觉分支、特殊 ID、采样率及一个授权短音频的生成。分别记录原始配置和统一解码配置。
- [ ] 第 1 周实现 runtime/replay.py 与 evaluation/score.py。先测静音、末块不足一秒、超时和 EOF，再连续回放 ACL dev 五场。保存每场源流、事件、译音、对齐和计分签名，验证离线重算与原分相同。
- [ ] 第 1–2 周做 data/prepare.py 与 data/encode.py。先手查 16–32 条含倒装、条件句、数字和长停顿的样本。核对短语证据、码区间及解码回听。抽样与拒收均留清单。
- [ ] 第 2 周实现 training/collator.py、training/loss.py 与 tests/test_causality.py。先核对单批标签及梯度，再过拟合小样本，比较断点恢复和合并前后 logits。任何未来泄漏、码表不符、空梯度均阻止扩量。
- [ ] 第 3–4 周在 training/train.py 上跑 5–10 h 数据。联合训练为主实验，分阶段训练用于定位误差。固定数据划分和随机种子，比较底座、发布权重、自训、级联，输出质量与延迟表和十个失败样例。
- [ ] 第 5–6 周扩到 50–100 h，分别改变短语等待、连续 Talker、KV 窗口，至少三个工作点。按每小时合格数据的制备成本、训练 tokens/s 和峰值显存估算预算。
- [ ] 第 7–8 周仅在数据授权、预算及前述检查通过后扩到 300–1,000 h。在未调参的 MCIF 和获准场景集上复核。另一人从锁文件、清单、检查点和原始日志独立复跑。

周期沿用原方案，假设 GPU、语料及音色可用。小时数指源音频量。仓库初始化后每项单独提交代码、测试及配置，模型和语料留在仓外。

## 进度记录

2026-12-19 已初始化 Git 并留下三个后续提交：`9a9d020` 固定离线快照加载入口，`3f672c3` 建立回放事件与串行计时基础，`ea5973b` 实现按全局有效标签数归一的双分支 loss。对应离线测试通过；上方真实验收项仍不勾选。

当前主机只有 CPU PyTorch，未安装 `minicpmo-utils`，也没有两份模型快照或授权音频。下一步需在 Linux CUDA 主机缓存固定 revision 与底座 `assets/token2wav/*`，完成授权短音频生成，再接入 Duplex 连续回放和 ACL 五场重算。数据准备需同时提供许可记录、音频和人工抽检样本，不能用合成清单替代。

