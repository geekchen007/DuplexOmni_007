# MiniCPM-o 4.5 英中同传复现

从英文流式音频并行输出英文转写、中文译文和中文译音。分别报告作者结果、公开运行时复测和从底座独立训练的结果。

先读 [组件证据与依赖](docs/components.md) 和 [八周计划](docs/superpowers/plans/2026-12-19-reproduction.md)。保留 [原始方案](docs/MiniCPM_SimulS2ST_Reproduction_Plan_CN.md)。

| 模块 | 当前交付 |
|---|---|
| [data](data/README.md) | 清单格式、合成示例与候选释放计算 |
| [training](training/README.md) | 双分支训练设计、梯度与因果性验收 |
| [runtime](runtime/README.md) | 回放事件格式、状态和时钟约定 |
| [evaluation](evaluation/README.md) | 评测协议和漏译罚分聚合 |
| [configs](configs/reproduction.toml) | 固定快照及目标实验参数 |
| [requirements](requirements/) | 按环境拆分的候选依赖 |

在仓库根目录使用 Python 3.11+ 运行离线检查，无需安装第三方包。

~~~sh
python -m unittest discover -s tests -v
~~~

当前为工程骨架。尚未实现真实音频生产、训练器、模型回放或完整评分入口。
