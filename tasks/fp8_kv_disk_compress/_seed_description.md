我们要研究 **FP8 KV cache 的磁盘存储压缩**，但是评估精度必须在 **FP32（real-value）域上**进行，**不是** FP8 元素值之间的距离。

## 场景

LLM 推理中 KV cache 是 FP8（per-tensor symmetric quant）格式的热数据。
冷会话时希望换出到磁盘以释放显存/主机内存。问题是 FP8 直接落盘每元素仍占
1 byte，长上下文/多用户场景下磁盘成本显著。需要进一步压缩，并且能在重新
激活会话时恢复成可用 FP8 喂回推理路径——但**质量评估必须看最底层的实数
失真**，不是 FP8 编码值之间的差。

## 数据生成（每次评估的起点）

整个评估始于一个**实数（FP32）张量** `x_fp32`：

1. 固定种子 `seed=0`，用 `numpy.default_rng(0).standard_normal(shape).astype(float32)`
   生成 `x_fp32`，shape `[1, 32, 4096, 128]`。这就是**原始数据**——所有最终
   误差都参照它。
2. 计算 per-tensor symmetric quant scale：
   `scale = float(np.max(np.abs(x_fp32))) / FP8_E4M3_MAX`，其中 `FP8_E4M3_MAX = 448.0`。
3. 量化得到 FP8 张量：
   `x_fp8 = torch.from_numpy(x_fp32 / scale).to(torch.float8_e4m3fn)`。
4. **`x_fp8` 和 `scale` 一起作为 codec 的输入。** scale 是已知的 metadata。

注意：步骤 1-3 在 codec 外部完成，不计入 codec 字节数。从步骤 4 开始才是
codec 的工作。

## Codec 接口契约

```python
def compress(x_fp8: torch.Tensor, scale: float) -> bytes: ...
def decompress(blob: bytes) -> torch.Tensor: ...   # 返回 fp32 实数张量
```

**关键要求**：

- `compress` 输出的 `blob` **必须自包含**一切解压所需信息——包括但不限于
  `scale`、shape、dtype tag、codebook、blockwise scales、headers……
  **scale 也算 codec 字节开销**（不可通过外部参数传给 decompress）。
- `decompress` **直接返回实数 FP32 张量**，shape 与原 `x_fp32` 相同。codec
  内部负责执行"解压 → 反量化（乘 scale）"的全过程。
- `decompress` 只接受 `blob` 一个参数，不接受外部 scale。

这模拟了真实场景：磁盘上只有 `compressed.bin`，重新加载会话时整张张量必须
能从这一个文件完整恢复。

## 评估协议（在 FP32 域上）

每个 work node 的 `code/run.py` 必须执行：

1. 用上面"数据生成"步骤生成 `x_fp32`、`scale`、`x_fp8`。
2. `blob = compress(x_fp8, scale)`
3. 把 `blob` 写到节点目录下的 `compressed.bin`，再读回 `blob_read`，断言
   `blob_read == blob`。
4. `x_recovered = decompress(blob_read)`，要求 dtype 是 `torch.float32`、
   shape 与 `x_fp32` 相同。
5. 在 **FP32 实数域**计算误差：
   - `diff = (x_recovered.to(float32) - x_fp32).abs()`
   - `mean_abs_err = diff.mean().item()`        # 主指标，越小越好
   - `max_abs_err = diff.max().item()`          # 主指标，越小越好
6. `bytes_per_element = len(blob) / x_fp32.numel()`     # 主指标，越小越好

## 主指标（参与 Pareto 前沿）

| name | direction | unit | 含义 |
|---|---|---|---|
| `mean_abs_err` | lower | float32 unit | 实数域上逐元素 abs 误差的均值 |
| `max_abs_err` | lower | float32 unit | 实数域上逐元素 abs 误差的最大值 |
| `bytes_per_element` | lower | bytes | `len(blob) / numel`，含全部 side-channel |

## 诊断指标（dashboard 展示，不进 Pareto）

可选地也报告"FP8 域距离"作为**诊断**——帮助理解 codec 内部行为，但**不
作为评估目标**：

| name | direction | unit | 含义 |
|---|---|---|---|
| `fp8_domain_mae` | (diagnostic) | fp8 element units | `mean(\|x_fp8_recovered.to(f32) - x_fp8.to(f32)\|)`，需要 codec 中间也能拿到 FP8 重建结果 |

如果某个 codec 不产生中间 FP8（如直接从 blob 出 fp32），这个诊断指标可以省略。

## 重要的精度损失分解

注意整个 pipeline 实际上有**两段精度损失**：

1. **量化损失**：`x_fp32 → x_fp8`（在 codec 之外发生，所有 codec 都共享）
2. **压缩损失**：`compress → decompress` 引入的额外失真

我们关心的是 `x_fp32 → x_recovered` 的**总误差**——量化损失 + 压缩损失之和。
这意味着即使是"完全无损 FP8 round-trip"的 codec（identity baseline），
在 FP32 域上也**有非零误差**——那个误差就是 FP8 量化误差本身，是所有方法
的下界。

## 范围与边界

- **In scope**：任何能减小 (mean_abs_err, max_abs_err, bytes_per_element)
  三元组的方法，包括但不限于：
  - 进一步 quantize 到更低 bit width（int4 / int3 / fp4 / nf4 / 2-bit）
  - blockwise / vector / product quantization + codebook
  - 学习 codebook（k-means on data）
  - 低秩分解
  - 熵编码 / 字典压缩
  - outlier-aware sparse + dense 混合
  - 直接操作 FP8 字节布局（mantissa 截断等）
  - 上述方法的组合
  - 任何利用 KV cache 结构 `[B, H, S, D]` 的方法（per-head, per-channel,
    per-token 处理等）
- **Out of scope**：
  - 修改上游模型的训练或量化配方
  - GPU 解压路径的 latency 优化（v1 用 CPU 跑，latency 不计）
  - 跨张量共享存储（每张张量独立压缩）
  - 任何"只在 FP8 域上看起来好但 FP32 域上变差"的 codec —— 评估只看 FP32 域

## 实现约束

- CPU only，Python ≥ 3.9。允许 `numpy`、CPU 版 `torch`（用于 FP8 dtype +
  fp32 算术）、纯 stdlib。其他第三方库不允许引入，避免把"压缩比"问题外包给
  重型依赖。
- 每个 work node 的 `code/run.py` 必须确定性（固定种子）、必须真实执行、
  实际产出 `report_metrics.json`，不允许 stub 数字。
- `decompress` 不接受外部参数（除 `blob`），任何"忘记把 scale 写进 blob 还
  从全局变量读"等绕过都不允许——audit 会发现。
