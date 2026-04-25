我们要研究 **FP8 KV cache 的磁盘存储压缩**。

场景：在 LLM 推理服务中，FP8（per-tensor quant）格式的 KV cache 在
GPU 上是热数据，但当用户会话变冷时，我们希望把它换出到磁盘以释放显存
和主机内存。问题是 FP8 KV cache 直接落盘体积仍然不小，且我们希望在
之后需要时（用户重新激活会话）能把数据"解压"回原本的 FP8 表示，再喂
回推理路径。

研究问题：**如何用比 FP8 更低的精度把 KV cache 写到磁盘，
然后在重新加载时解压回 FP8，使得整体方案在以下两个目标之间取得好的
trade-off**：

1. **精度损失**：解压回的 FP8 张量与原始 FP8 张量之间的距离
   （例如逐元素的 mean absolute error / max absolute error，或者
   下游 attention output 的差异——你来选合适的代理指标）。
2. **磁盘存储成本**：每个原始 FP8 元素平均占用多少 bytes（包括所有
   side-channel：scale、zero-point、code-book、metadata 等都要计入）。

这是一个 **多目标、有 trade-off 的研究问题**——不是单一目标优化。
不同的方法会落在精度-存储平面上的不同位置；我们想画出 Pareto 前沿。

## 评估输入

用合成的、形状贴近实际 KV cache 的 FP8 张量来评估即可（例如
`[batch=1, num_heads=32, seq_len=4096, head_dim=128]`，FP8 E4M3 编码，
固定随机种子从一个合理的分布——如 N(0, 1) 后 quant—生成）。CPU 上跑，
不需要 GPU。

## 范围与边界

- **In scope**：任何无损 / 有损压缩方法，包括但不限于：
  - 进一步 quantize 到更低 bit width（int4, int3, fp4, nf4, …）
  - blockwise / vector quant + codebook
  - 低秩分解
  - 熵编码 / 字典压缩
  - 上述方法的组合
- **Out of scope**：
  - 修改上游模型的训练或 quantization 配方；
  - GPU 解压路径的 latency 优化（v1 用 CPU 跑，latency 不计）；
  - 跨会话共享存储（每个张量独立压缩）。

## 实现约束

- CPU only，纯 Python（numpy、torch CPU、纯 stdlib 都可以）。
- 每个 work node 的 `code/run.py` 必须是确定性的（固定种子），
  必须实际跑出 `report_metrics.json`，不允许 stub 数字。
