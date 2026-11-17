# 全双工语音数据产线：自有方案

## 结论

P0 不重写四套造数系统，也不把四个仓库直接拼成单体。自研部分只保留三块：

1. 统一数据契约；
2. 面向事件的工作台；
3. 可复现的版本编译器。

其余能力通过窄适配器复用开源实现。所有生产路径最终都编译成同一种
`session + event + revision + release` 数据，训练、回归和质检不再各自维护格式。

## 开源选型

| 层 | 首选 | 复用方式 | 不自研的理由 |
| --- | --- | --- | --- |
| 合成造数 | DuplexOmni | 通过 `synthesis_adapter` 调用 writer/director、TTS、对齐、parquet、codec 和噪声阶段 | 已有完整可运行 DAG |
| 决策点 | DuplexGen | 复用词级 slot 思路、候选点 schema 和偏好判别流程 | 已解决“在哪里判断”而非只判断整句结束 |
| 存量双轨 | DuplexChat | 复用 diarization、双人分离、断点 ledger、稳定分片和 WebDataset 输出思路 | 已有大规模可恢复采集经验 |
| 话轮基线 | Easy-Turn | 作为自动预标器与评测基线，复用四类状态定义 | 有公开模型、训练集和测试集 |
| 音频存储 | S3/MinIO + WAV | 原始轨、规范化轨、混音和派生轨分开存 | 避免把大文件塞进数据库 |
| 元数据 | PostgreSQL | 任务、修订、授权、事件和发布使用事务与 `If-Match` | 比文件扫描和 SQLite 更适合多人协作 |
| 批处理 | 现有 DuplexOmni 脚本 + 轻量 Worker | 以不可变输入清单和 `config_hash` 幂等执行 | P0 不需要先引入重工作流平台 |

前端实际开发优先使用 MIT 的 `wavesurfer.js` 做多轨波形，不重写音频绘制。
本次 HTML 样例只验证信息架构和交互，不包含该依赖。

## 统一模型

```text
Session
├── Track(user / assistant / mix)
├── DecisionPoint(start_ms, visible_context, candidate_actions)
├── Event(type, expected_action, time_window, observations)
├── AnnotationRevision(etag, labels, reason, reviewer)
└── Release(snapshot_id, split, artifacts, checksums)
```

关键约束：

- 时间原点统一为对齐后的会话起点，标注使用整数毫秒，区间左闭右开。
- 原始轨只增不改；规范化、对齐、分离和增广都生成新对象。
- 决策点记录模型当时可见的上下文，避免训练时看到未来音频。
- 每个事件分开记录 `expected`、`simulated`、`human_recorded` 和 `live_observed`。
- 修订采用乐观并发；旧修订提交返回冲突并保留完整历史。
- 人声、克隆参考、派生变体和合成模板共同构造成员族。先按族切 split，再增广。

基础动作标签采用：

`hold | continue | yield | backchannel`

Easy-Turn 的 `complete / incomplete / backchannel / wait` 仅作为预标信号，通过
映射层产生上述动作建议，不直接成为训练真值。任务更新、工具返回等由事件层表达。

## 生产链

```text
真人双轨 ─┐
脚本合成 ─┼─> 规范化 ─> 对齐/决策点 ─> 机检 ─> 人审 ─> 快照编译器 ─> train / regression
混合生产 ─┘
```

三种来源只在采集/生成插件上不同。下游都执行相同的会话校验、事件抽取、质检、
授权检查和版本冻结。

### 真人双轨

复用 DuplexChat 的重建与恢复经验，但录音室由 WebRTC 房间和独立本地采样轨组成。
提交前校验分片序号、校验和、总长、设备偏移和同步残差。无法对齐的会话不能进入
待审，只能返录或进入人工修复。

### 脚本合成

复用 DuplexOmni 的 writer/director 和 TTS/对齐阶段，复用 DuplexGen 的词级决策点。
同一触发词按受控种子生成 `continue / yield / backchannel` 成对变体；触发词实际
音频时间、期望停播窗口和实际停播点分别记录。

### 混合生产

固定获授权的真人用户轨，只替换助手轨或扰动事件窗口。父会话、真实片段和所有
变体写入同一 lineage，并在切分前绑定到同一 split。

## 工作台

1. 任务台：模板、事件配额、批次和异常重派；
2. 录音台：授权、设备检查、双端采样、断点续传；
3. 双轨质检台：波形、词级转写、决策点、四类观测、修订与仲裁；
4. 发布台：覆盖、泄漏、完整性、训练/回归导出；
5. 总览台：把五个对象和生产链放在一个视图里。

## P0 边界

- 先做中文主链，中文和泰英混说只作为压力切片。
- 先支持真人双轨、纯合成和真人用户轨加合成助手轨三种来源。
- 机器预标可先使用 Easy-Turn 或规则+ASR，人工决定最终动作。
- 不先建设模型训练 UI；训练消费冻结后的 parquet/JSONL + WAV。
- 不先引入复杂工作流平台；批处理可由不可变 job manifest 驱动。

## 验收

- 同一输入清单重编译得到相同 release hash。
- 双轨、授权、校验和、模型版本和对齐残差 100% 可追溯。
- 会话、说话人和派生族跨 split 交叉数为 0。
- 返工只创建新修订，不覆盖原始对象。
- 任一回归失败可定位到 `release_id / session_id / event_id`。

## 当前实现状态

- FastAPI + SQLite WAL 已实现任务、会话、事件修订和发布 API。
- `qwen-flash` 生成结构化剧本，`qwen3-tts-flash` 以 Serena/Cherry 双音色渲染。
- 后端解码实际音频时长，生成独立 user/assistant 轨和双声道 mix WAV。
- 浏览器录音和音轨导入可上传，`qwen3-asr-flash` 生成转写。
- 发布编译器输出 manifest、events、checksums、summary 和 ZIP；同一输入重复编译哈希一致。
- 五个 HTML 工作台已经连接真实 API，不再是模拟数据。

P0 的边界仍然包括：尚未接入双人 WebRTC 信令、生产级任务队列、身份权限和模型训练/在线
推理服务。这些能力不影响当前从任务配方到可下载数据集版本的闭环。
