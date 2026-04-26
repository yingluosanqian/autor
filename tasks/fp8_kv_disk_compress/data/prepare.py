#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import math
import os
import random
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer


TASK = "fp8_kv_disk_compress"
MODEL_ID = "gpt2"
MODEL_REVISION = "607a30d783dfa663caf39e06633721c8d4cfcd7e"
TOKENIZER_ID = MODEL_ID
TOKENIZER_REVISION = MODEL_REVISION
SEED = 1729
MAX_TOKENS = 1024
LAYER_INDICES = [3, 11]
KV_KINDS = ["key", "value"]
SATURATION_RANGE = [-127, 127]

PROMPT_TEXT = """
Alice was beginning to get very tired of sitting by her sister on the bank, and of having nothing to do: once or twice she had peeped into the book her sister was reading, but it had no pictures or conversations in it, and what is the use of a book, thought Alice, without pictures or conversations?

After two or three cups of coffee, the clerk returned to the ledger and found that the column of figures looked less like arithmetic and more like weather. The morning was bright, the street was noisy, and the window kept reflecting a row of umbrellas that had no business appearing under a clear sky.

It is a truth universally acknowledged that a meeting which begins with the phrase "this will only take five minutes" has already laid the groundwork for a much longer afternoon. Someone adjusts a chair, someone opens a laptop, and someone else starts apologizing for the document that everybody has not yet read.

Call me Ishmael. Some years ago, never mind how long precisely, having little or no money in my purse and nothing particular to interest me on shore, I thought I would sail about a little and see the watery part of the world.

The remedy for confusion is usually not speed but sequence. First gather the facts. Then state the assumptions. Then separate what is known from what is merely convenient to believe. Most preventable mistakes survive by hiding inside sentences that were never made specific.

The astronomer folded the printout into quarters and placed it beside a bowl of oranges. Outside the observatory the wind moved the pines in deliberate waves. Inside, a narrow line on the graph kept refusing every tidy explanation.

When the train finally arrived, it did so with the exhausted dignity of a machine that had completed too many promises. Passengers stood, checked the platform name twice, and stepped forward with the expression people wear when they are ready to forgive a timetable but not yet willing to trust it.

A careful mechanic listens before touching a tool. A careful editor reads before touching a sentence. A careful engineer measures the cost of being wrong before arguing about the cost of being slow. The disciplines are different; the patience is the same.
""" * 6


def set_determinism(seed: int) -> None:
    os.environ.setdefault("PYTHONHASHSEED", str(seed))
    random.seed(seed)
    torch.manual_seed(seed)
    torch.use_deterministic_algorithms(True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def legacy_cache(past_key_values: object) -> list[tuple[torch.Tensor, torch.Tensor]]:
    if hasattr(past_key_values, "to_legacy_cache"):
        past_key_values = past_key_values.to_legacy_cache()
    if not isinstance(past_key_values, (list, tuple)):
        raise TypeError(f"Unsupported past_key_values type: {type(past_key_values)!r}")
    return list(past_key_values)


def quantize_symmetric_int8(x_fp32: torch.Tensor) -> tuple[torch.Tensor, float]:
    absmax = float(x_fp32.abs().max().item())
    scale = absmax / 127.0 if absmax > 0.0 else 1.0
    scaled = x_fp32 / scale
    rounded = torch.sign(scaled) * torch.floor(scaled.abs() + 0.5)
    clipped = torch.clamp(rounded, SATURATION_RANGE[0], SATURATION_RANGE[1])
    return clipped.to(torch.int8), float(scale)


def tensor_stats(x_fp32: torch.Tensor) -> dict[str, object]:
    flat_abs = x_fp32.abs().reshape(-1)
    channel_abs_mean = x_fp32.abs().mean(dim=tuple(range(x_fp32.ndim - 1)))
    channel_values = [float(v) for v in channel_abs_mean.tolist()]
    return {
        "absmax": float(flat_abs.max().item()),
        "p99_abs": float(torch.quantile(flat_abs, 0.99).item()),
        "p999_abs": float(torch.quantile(flat_abs, 0.999).item()),
        "channel_abs_mean_by_last_dim": channel_values,
        "channel_abs_mean_summary": {
            "count": len(channel_values),
            "mean": float(channel_abs_mean.mean().item()),
            "min": float(channel_abs_mean.min().item()),
            "max": float(channel_abs_mean.max().item()),
            "std": float(channel_abs_mean.std(unbiased=False).item()),
        },
    }


def quantization_error_stats(x_fp32: torch.Tensor, x_fp8: torch.Tensor, scale: float) -> dict[str, float]:
    x_recovered = x_fp8.to(torch.float32) * float(scale)
    abs_err = (x_recovered - x_fp32).abs().reshape(-1)
    return {
        "mean_abs_err": float(abs_err.mean().item()),
        "max_abs_err": float(abs_err.max().item()),
    }


def build_samples() -> tuple[list[dict[str, object]], dict[str, object], dict[str, object]]:
    tokenizer = AutoTokenizer.from_pretrained(TOKENIZER_ID, revision=TOKENIZER_REVISION)
    model = AutoModelForCausalLM.from_pretrained(MODEL_ID, revision=MODEL_REVISION)
    model.eval()

    tokenized = tokenizer(
        PROMPT_TEXT,
        return_tensors="pt",
        truncation=True,
        max_length=MAX_TOKENS,
    )
    input_ids = tokenized["input_ids"].to("cpu")
    attention_mask = tokenized.get("attention_mask")
    if attention_mask is not None:
        attention_mask = attention_mask.to("cpu")
    token_count = int(input_ids.shape[-1])

    with torch.no_grad():
        outputs = model(input_ids=input_ids, attention_mask=attention_mask, use_cache=True, return_dict=True)

    pkv = legacy_cache(outputs.past_key_values)
    samples: list[dict[str, object]] = []
    sample_stats: dict[str, object] = {}
    source_common = {
        "model_id": MODEL_ID,
        "model_revision": MODEL_REVISION,
        "prompt_index": 0,
        "token_start": 0,
        "token_end": token_count,
        "original_kv_dtype": str(pkv[0][0].dtype).replace("torch.", ""),
    }

    for layer_index in LAYER_INDICES:
        layer_k, layer_v = pkv[layer_index]
        for kv_kind, tensor in zip(KV_KINDS, (layer_k, layer_v)):
            x_fp32 = tensor.detach().to(torch.float32).contiguous().cpu()
            x_fp8, scale = quantize_symmetric_int8(x_fp32)
            sample_name = f"prompt0_layer{layer_index}_{kv_kind}_tokens0_{token_count}"
            samples.append(
                {
                    "name": sample_name,
                    "x_fp32": x_fp32,
                    "x_fp8": x_fp8.contiguous().cpu(),
                    "scale": float(scale),
                    "source": {
                        **source_common,
                        "layer_index": layer_index,
                        "kv_kind": kv_kind,
                    },
                }
            )
            sample_stats[sample_name] = {
                **tensor_stats(x_fp32),
                "quantization_error": quantization_error_stats(x_fp32, x_fp8, scale),
            }

    quantization = {
        "scheme": "symmetric_int8_per_tensor",
        "scale_granularity": "single_scalar_per_tensor",
        "rounding_rule": "nearest_with_half_away_from_zero",
        "saturation_range": SATURATION_RANGE,
    }
    protocol = {
        "token_count": token_count,
        "prompt_index": 0,
    }
    return samples, quantization, {"sample_stats": sample_stats, "protocol": protocol}


def validate_payload(payload: dict[str, object]) -> None:
    if payload["task"] != TASK:
        raise ValueError("task field mismatch")
    samples = payload["samples"]
    if not isinstance(samples, list) or not (1 <= len(samples) <= 64):
        raise ValueError("samples must be a non-empty list with <= 64 items")

    total_numel = 0
    for sample in samples:
        if not isinstance(sample["name"], str):
            raise TypeError("sample name must be str")
        x_fp32 = sample["x_fp32"]
        x_fp8 = sample["x_fp8"]
        if not isinstance(x_fp32, torch.Tensor) or not isinstance(x_fp8, torch.Tensor):
            raise TypeError("sample tensors must be torch.Tensor")
        if x_fp32.dtype != torch.float32:
            raise TypeError("x_fp32 must be torch.float32")
        if x_fp8.dtype != torch.int8:
            raise TypeError("x_fp8 must be torch.int8")
        if x_fp32.shape != x_fp8.shape:
            raise ValueError("x_fp32 and x_fp8 shape mismatch")
        if x_fp32.ndim not in (3, 4, 5):
            raise ValueError("sample rank must be 3, 4, or 5")
        numel = int(x_fp32.numel())
        if numel < 100_000 or numel > 50_000_000:
            raise ValueError("sample numel outside contract range")
        total_numel += numel
        if not math.isfinite(float(sample["scale"])):
            raise ValueError("scale must be finite")

    if total_numel < 1_000_000 or total_numel > 100_000_000:
        raise ValueError("total numel outside contract range")


def write_manifest(
    data_dir: Path,
    kv_truth_path: Path,
    payload: dict[str, object],
    extra: dict[str, object],
) -> dict[str, object]:
    samples = payload["samples"]
    sample_names = [sample["name"] for sample in samples]
    sample_shapes = [list(sample["x_fp32"].shape) for sample in samples]
    sample_numel = [int(sample["x_fp32"].numel()) for sample in samples]
    total_numel = int(sum(sample_numel))
    kv_truth_sha256 = sha256_file(kv_truth_path)
    token_count = extra["protocol"]["token_count"]

    manifest = {
        "task": TASK,
        "created_by": "OpenAI Codex GPT-5",
        "model_id": MODEL_ID,
        "model_revision": MODEL_REVISION,
        "tokenizer_id": TOKENIZER_ID,
        "tokenizer_revision": TOKENIZER_REVISION,
        "prompt_texts_or_dataset_ids": [PROMPT_TEXT],
        "seed": SEED,
        "layer_indices": LAYER_INDICES,
        "kv_kinds": KV_KINDS,
        "token_ranges": [[0, token_count] for _ in sample_names],
        "original_kv_dtype": samples[0]["source"]["original_kv_dtype"],
        "quantization_rule": {
            "formula": "scale = max(abs(x_fp32)) / 127 if absmax > 0 else 1.0; x_fp8 = clamp(round_half_away_from_zero(x_fp32 / scale), -127, 127).to(int8)",
            "scheme": payload["quantization"]["scheme"],
            "scale_granularity": payload["quantization"]["scale_granularity"],
            "rounding_rule": payload["quantization"]["rounding_rule"],
            "saturation_range": payload["quantization"]["saturation_range"],
        },
        "sample_names": sample_names,
        "sample_shapes": sample_shapes,
        "sample_numel": sample_numel,
        "total_numel": total_numel,
        "kv_truth_sha256": kv_truth_sha256,
        "kv_truth_bytes": kv_truth_path.stat().st_size,
        "prepare_py_sha256": sha256_file(data_dir / "prepare.py"),
        "sample_statistics": extra["sample_stats"],
        "rationale": (
            "This canonical input uses one deterministic CPU forward pass of the open-source GPT-2 "
            "checkpoint pinned to a commit hash, with a self-contained long-form prompt truncated to "
            f"{token_count} tokens. Four samples are extracted from the same run: key and value tensors "
            "from layers 3 and 11. That keeps the total size comfortably above the 1M-element floor, "
            "covers both KV kinds and separated network depths, and stays cheap enough for repeated CPU "
            "evaluation. Per-tensor symmetric int8 quantization with one scalar scale per sample matches "
            "the task interface while preserving the original float32 tensors as truth for error scoring."
        ),
    }

    manifest_path = data_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return manifest


def main() -> None:
    set_determinism(SEED)
    data_dir = Path(__file__).resolve().parent
    data_dir.mkdir(parents=True, exist_ok=True)
    kv_truth_path = data_dir / "kv_truth.pt"

    samples, quantization, extra = build_samples()
    payload = {
        "task": TASK,
        "samples": samples,
        "quantization": quantization,
    }
    validate_payload(payload)
    torch.save(payload, kv_truth_path, pickle_protocol=2)
    manifest = write_manifest(data_dir, kv_truth_path, payload, extra)

    print(json.dumps(
        {
            "task": TASK,
            "kv_truth_path": str(kv_truth_path),
            "kv_truth_sha256": manifest["kv_truth_sha256"],
            "sample_names": manifest["sample_names"],
            "sample_numel": manifest["sample_numel"],
            "total_numel": manifest["total_numel"],
            "kv_truth_bytes": manifest["kv_truth_bytes"],
        },
        indent=2,
        sort_keys=True,
    ))


if __name__ == "__main__":
    main()
