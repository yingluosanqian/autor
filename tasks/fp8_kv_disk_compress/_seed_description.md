我们要研究 **真实 LLM KV cache 的磁盘存储压缩**。评估精度在 **FP32 实数域**，不是 FP8 元素域。

## 研究问题

LLM 推理中 KV cache 是 FP8（per-tensor symmetric quant）格式的热数据。
冷会话时希望换出到磁盘释放显存/主机内存。FP8 直接落盘每元素 1 byte，
长上下文/多用户场景磁盘成本仍显著。需要进一步压缩、并能在重激活时恢复
成可用形式喂回推理。

研究目标：**在精度损失（FP32 实数域）和磁盘存储成本（bytes/element）
之间找到优于现有发表方法的 trade-off 点**。

不是 toy 问题——目标是越过已发表 SOTA 的 Pareto 包络。

## 评估数据：bootstrap 阶段由 AI 决定具体协议

合成高斯数据没有 outlier、没有 channel 异质性，对偏向 outlier-aware 方法
的现有 SOTA（KIVI、KVQuant）不公平。所以本任务**评估输入必须是真实的
LLM KV cache dump**，不是合成数据。

具体协议（哪个开源模型、哪些 prompt、哪些层、多少 token、fp16 还是 fp8、
单 tensor 还是多 tensor 平均）由 bootstrap 阶段的 worker 自行决定，目标
是"在 bootstrap budget 内尽可能贴近真实推理路径上 KV cache 的统计结构"。
不需要完美——关键约束：

- 必须从一个**真实的开源 LLM**（如 Llama-3.2、Qwen、Phi 等）的真实推理过程
  dump 出来，不是合成
- 必须**确定性可复现**（固定模型权重、固定 prompt、固定 seed）
- 必须**保留 outlier 结构** —— 真实 KV cache 在某些 channel 上有重 outlier，
  这是评价 outlier-aware 压缩方法的关键信号源
- 数据生成代码保存在 `data/prepare.py`，dump 出的张量保存在
  `data/kv_truth.pt`（或类似 PyTorch 张量格式），所有后续 codec 评估
  都基于同一份 dump
- 数据应足够大以让 metric 稳定（建议 ≥1M elements），但小到能在 CPU 上
  分钟级别压缩+解压（建议 ≤100M elements）

## Codec 接口契约

```python
def compress(x_fp8: torch.Tensor, scale: float) -> bytes: ...
def decompress(blob: bytes) -> torch.Tensor: ...   # 返回 fp32 实数张量
```

**关键要求**：

- `compress` 输出 `blob` **必须自包含**一切解压所需信息——scale、shape、
  dtype tag、codebook、headers……都打包进 blob
- `decompress` **直接返回 fp32 实数张量**，shape 与 ground truth 相同
- `decompress` 只接受 `blob` 一个参数，不接受外部 scale

模拟真实场景：磁盘上只有 `compressed.bin`，重新加载会话时整张张量必须
从这一个文件完整恢复。

## 评估协议

每个 work node 的 `code/run.py`：

1. 从 `tasks/<name>/data/kv_truth.pt` 加载 ground truth（fp32 张量 + 已经
   计算好的 fp8 量化 + scale）。**所有节点共享同一份输入。**
2. `blob = compress(x_fp8, scale)`
3. 写盘 `compressed.bin`、读回、断言 round-trip 字节相等
4. `x_recovered = decompress(blob_read)` (fp32, 同 shape)
5. **FP32 实数域上**算误差：
   - `mean_abs_err = (x_recovered - x_fp32_ground_truth).abs().mean()`
   - `max_abs_err  = (x_recovered - x_fp32_ground_truth).abs().max()`
6. `bytes_per_element = len(blob) / x_fp32_ground_truth.numel()`

## 主指标（Pareto）

| name | direction | unit | 含义 |
|---|---|---|---|
| `mean_abs_err` | lower | float32 unit | 实数域误差均值 |
| `max_abs_err` | lower | float32 unit | 实数域误差最大值 |
| `bytes_per_element` | lower | bytes | `len(blob) / numel`，含全部 metadata |

## Baseline 参照系（关键）

bootstrap 阶段在创建 baseline work 节点时，**必须包含 ≥1 个已发表 SOTA
方法的实现**（如 KIVI / KVQuant / Coupled Quantization / AQLM / QuIP#
等），meta.json 标 `provenance: "published_baseline_port"`。这些节点的
metric 在 dashboard 上画出"已发表方法包络线"，作为 iterate 阶段 Pareto
推进的客观参照。

bootstrap 在 budget（默认 4 小时）内尽可能多地实现 SOTA baseline，
最少 1 个。AI 自决先 port 哪个、port 几个。port 不必完美还原原 paper，
"在我们 task 上的合理近似"即可，meta.json 里说明 port 的取舍。

## 范围

**In scope**：任何能减小 (mean_abs_err, max_abs_err, bytes_per_element)
三元组的方法，目标是越过 published baseline 包络。

**Out of scope**：
- 修改上游模型训练或量化配方
- 跨张量共享存储

## 实现约束

- 评估**程序**在 CPU 上跑（仿真），Python ≥ 3.9，允许 `numpy` /
  `torch` CPU / `transformers`（bootstrap 需要它做 KV dump）/ stdlib
- 每个 work node `code/run.py` 必须确定性，必须真实执行
- `decompress` 不接受外部参数（除 `blob`）

## **算法的 GPU 友好性约束**（关键）

**实际 deployment 是在 GPU 上做 KV cache 压缩/解压**，所以本研究的方法
必须能**在 GPU 上高效实现**。但本任务为了简单只在 CPU 上做仿真评估
——评估端在 CPU 跑得通，并不等于这个算法能用。

**算法被淘汰的判据**（worker / reviewer 自己主观评估，无需精确测量）：

会被淘汰（**不能选**）的类型：
- **强串行的熵编码**：算术编码 / range coder / LZMA / ZSTD / LZ77 /
  Huffman 长依赖流、自适应字典——这些底层是状态机，GPU warp 内
  无法并行，单线程性能在 GPU 上反而比 CPU 还慢
- **变长比特位流**串行扫描（解码每个 symbol 都依赖前一个的位偏移）
- **不规则内存访问**严重的算法（哈希表查询、链表追踪、动态分配）
- **强分支 / 数据依赖控制流**到处都是
- **大状态机**（如 FSE、ANS 单符号串行版）

可接受的类型（**这是本任务该探索的方向**）：
- **块独立**的方案：每个 block / row / chunk 独立压缩，GPU 一个 thread block
  处理一个数据块
- **定点 / 固定 bitwidth** 量化：标量量化、向量量化、低秩 / SVD、PQ、RVQ
  ——核心是定长矩阵运算，天然 GPU 友好
- **bit-packed 定长编码**（如 4-bit、5-bit 包到 uint8 / uint32），每元素
  位置可以并行算出来
- **每张量 / 每通道 / 每行**的 scale 和 codebook 查表（broadcast 友好）
- **块级、并行的熵或残差** scheme（如 multi-symbol rANS with block independence、
  bit-plane 的并行打包）
- **稀疏 outlier patch**（只要稀疏路径本身是定长 record，例如固定 K 个
  `(idx, value)` pair）

**评估方法**：worker 在 `meta.json` 里增加一个字段：

```json
"gpu_efficiency_note": "<一句话主观评价：为什么这个 codec 能在 GPU 上跑得动，或为什么它的关键步骤是 GPU 友好的>"
```

reviewer 检查这一字段是否合理；如果出现明显 GPU 不友好的核心机制
（典型：codec 内部用了 LZMA / 算术编码 / 复杂 entropy coder 作为
"压缩比关键贡献"），即使 CPU 上数字漂亮也 RETRY。

把"是否可以 deploy"作为研究判据的核心。**"在 CPU 上跑得快"不是研究目标。**
