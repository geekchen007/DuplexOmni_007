# 训练入口设计

先用单卡单批验证 PyTorch + PEFT 的 forward 和损失，再接 ms-swift 3.9.1 的注册接口。复现实验从 base 启动，released 只作对照。训练参数见 ../configs/reproduction.toml。

- collator 按拍交错音频块、历史译文和动作。文本侧只监督动作及译文，语音侧只监督可发音码、有效 WAIT 和相应静音码。padding 和上下文置 -100。READ/WRITE 是逻辑动作，核实底座实际 ID 后映射。超长样本按完整边界重切，禁止直接截断码序列。
- 检查音频编码器自身的未来感受野。替换未来音频及未来译文，在 eval 模式比较当前 logits。Talker 只能读已提交语义，队列未空时即使 READ 仍可发音。
- 各分支按有效标签数归一，空分支贡献零，跨卡按总有效数加权。联合目标为文本 CE + 0.2 × 语音 CE。归一化和语音梯度是否回传 Thinker 需做对照，公开配置的 auto 不足以确定行为。
- 主线直接联合 LoRA 并全训两个投影。核对 392 对 LoRA、投影梯度及冻结参数，保存 adapter、投影、优化器、调度器、RNG 和数据游标。诊断线先训 Thinker + 音频投影，再固定 Thinker 训 Talker + 语义投影，最后联合。单独报告诊断线。
- 单机多卡优先 torchrun DDP。每次记录有效 batch、吞吐、显存、拒收数和两路有效 token。若 SWIFT 模板无法保留对齐字段，沿用已验证的 PyTorch 循环。

`loss.masked_cross_entropy()` 只累计非 `-100` 标签。`loss.dual_branch_loss()` 先按各分支全局有效标签数归一，再应用文本/语音权重；任意分支无有效标签时贡献为零。DDP 默认平均梯度，因此返回目标乘以 world size，使平均后的梯度仍按全局有效数归一。返回对象同时保留两路均值与有效数供日志核对；这不代替因果性、LoRA 或断点恢复检查。
