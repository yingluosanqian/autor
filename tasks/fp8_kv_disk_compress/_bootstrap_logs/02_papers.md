# Review loop log

- completed_at: `2026-04-25T20:20:06+00:00`
- status: `OK`
- worker:   backend=`claude`, session=`7d53e21a-a91e-4a6b-9e98-f424f80da96e`
- reviewer: backend=`codex`, session=`019dc64a-190f-7942-87ad-013e86eb73ad`
- turns: 6

---

## worker — attempt 1 (backend=claude, dur=224.5s, exit=0)

**files_created** (16): `nodes/p1_kvquant/abstract.md`, `nodes/p1_kvquant/key_idea.md`, `nodes/p1_kvquant/meta.json`, `nodes/p1_kvquant/notes.md`, `nodes/p2_kivi/abstract.md`, `nodes/p2_kivi/key_idea.md`, `nodes/p2_kivi/meta.json`, `nodes/p2_kivi/notes.md`, `nodes/p3_cachegen/abstract.md`, `nodes/p3_cachegen/key_idea.md`, `nodes/p3_cachegen/meta.json`, `nodes/p3_cachegen/notes.md`, `nodes/p4_smoothquant/abstract.md`, `nodes/p4_smoothquant/key_idea.md`, `nodes/p4_smoothquant/meta.json`, `nodes/p4_smoothquant/notes.md`

```
All four paper nodes are well-formed with contiguous `version_index` 1–4 and three distinct `baseline_candidate` papers.

## Paper nodes

- **p1_kvquant** — *baseline_candidate* — Hooper et al. 2024, NeurIPS. Sub-4-bit KV codec built on per-channel keys, non-uniform sensitivity-weighted codebooks, and per-vector dense+sparse outlier isolation.
- **p2_kivi** — *baseline_candidate* — Liu et al. 2024, ICML. Tuning-free 2-bit KV quantization with per-channel keys and per-token values, motivated by an empirical study of KV element distributions.
- **p3_cachegen** — *baseline_candidate* — Liu et al. 2024, SIGCOMM. Custom KV-tensor bitstream encoder for storage/streaming — closest published work to our "compress KV blob to disk" setting.
- **p4_smoothquant** — *background* — Xiao et al. 2023, ICML. Channel-wise rescaling that migrates activation outliers into weights; included as motivation for channel-asymmetric codecs in our outlier-rich KV truth (not portable, since cross-tensor migration is out of scope).

No fetch failures; all four abstracts came back from arxiv.org cleanly.
```

---

## reviewer — attempt 1 (backend=codex, dur=78.3s, exit=0)

```
- Structural checks passed in the current snapshot: 4 paper nodes exist, each has `abstract.md` / `key_idea.md` / `notes.md` / `meta.json`, metadata fields and `purpose` values are present, notes are within 100-300 words, diversity is acceptable, and there are no `nodes/w*` directories present.
- [p1_kvquant/key_idea.md](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/p1_kvquant/key_idea.md:1): bullet 1 is not derivable from [abstract.md](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/p1_kvquant/abstract.md:10). The abstract mentions per-channel key quantization, but it does not say values use per-token quantization.
- [p2_kivi/key_idea.md](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/p2_kivi/key_idea.md:5): bullet 5 adds zero-point / non-zero-mean codebook detail that is not stated in [abstract.md](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/p2_kivi/abstract.md:10).
- [p3_cachegen/key_idea.md](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/p3_cachegen/key_idea.md:2): bullets 2-3 overreach relative to [abstract.md](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/p3_cachegen/abstract.md:10). The abstract says CacheGen uses a custom encoder and adapts compression levels, but it does not support the added claims about token-locality, small local dynamic range, or specifically “later layers and certain channels” tolerating coarser quantization.
- [p4_smoothquant/key_idea.md](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/p4_smoothquant/key_idea.md:3): bullets 3-4 are not derivable from [abstract.md](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/p4_smoothquant/abstract.md:10). The abstract mentions a mathematically equivalent transformation and offline migration of quantization difficulty, but not the explicit `diag(s)` formulation or a closed-form rule for choosing `s`.

VERDICT: RETRY
```

---

## worker — attempt 2 (backend=claude, dur=35.9s, exit=0)

**files_modified** (4): `nodes/p1_kvquant/key_idea.md`, `nodes/p2_kivi/key_idea.md`, `nodes/p3_cachegen/key_idea.md`, `nodes/p4_smoothquant/key_idea.md`

```
## Changes

- **p1_kvquant/key_idea.md** — bullet 1 rewritten to only state per-channel keys (removed the unsupported per-token-V claim); other bullets retitled to stay verbatim-aligned with the abstract's named techniques (pre-RoPE, non-uniform datatypes, per-vector dense-and-sparse, Q-Norm).
- **p2_kivi/key_idea.md** — bullet 5 replaced. The abstract's quoted gains (2.6x peak memory reduction, 2.35-3.47x throughput, hardware-friendly impl) are now the bullet, dropping the unsupported zero-point / non-zero-mean codebook detail.
- **p3_cachegen/key_idea.md** — bullets 2-3 replaced. Removed the token-locality / small local dynamic range / "later layers and certain channels" specifics that the abstract does not state; replaced with abstract-derivable facts about adaptive compression levels, delay/quality trade-off, and the 3.2-3.7x fetch-plus-process delay reduction.
- **p4_smoothquant/key_idea.md** — bullets 3-4 replaced. Dropped the explicit `diag(s)` formulation and closed-form `s` rule; replaced with abstract-derivable facts about training-free / accuracy-preserving / general-purpose PTQ and the W8A8 model coverage list.

`meta.json` `num_key_ideas: 5` is unchanged for all four. No nodes renumbered, no other files touched.
```

---

## reviewer — attempt 2 (backend=codex, dur=25.3s, exit=0)

```
- Structural checks pass in the current snapshot: 4 paper-node directories, no `nodes/w*` directories present, all required files exist, `meta.json` fields and `purpose` values are valid, `num_key_ideas` matches 5 bullets in each node, notes are still within 100-300 words, and the paper set is diverse enough.
- Remaining issue: [p4_smoothquant/key_idea.md](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/p4_smoothquant/key_idea.md:5) still overreaches the abstract. [abstract.md](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/p4_smoothquant/abstract.md:10) supports the `1.56x` speedup and `2x` memory reduction claim, but it does not state “allowing 530B-parameter LLMs to be served on a single node,” so that bullet is not fully derivable from the abstract.

VERDICT: RETRY
```

---

## worker — attempt 3 (backend=claude, dur=13.3s, exit=0)

**files_modified** (1): `nodes/p4_smoothquant/key_idea.md`

```
## Changes

- **p4_smoothquant/key_idea.md** bullet 5 — dropped the unsupported "530B-parameter LLMs ... single node" clause; the bullet now only states the 1.56x speedup and 2x memory reduction with negligible accuracy loss, which is verbatim from the abstract.

Bullet count remains 5; `num_key_ideas` unchanged. No other files touched.
```

---

## reviewer — attempt 3 (backend=codex, dur=16.0s, exit=0)

```
- Re-check passed: 4 paper-node directories are present; no `nodes/w*` directories are present; every paper node has `abstract.md`, `key_idea.md`, `notes.md`, and `meta.json`; `meta.json` fields and `purpose` values are valid; there are 3 `baseline_candidate` papers; abstracts are substantive; each `key_idea.md` has 5 single-sentence bullets and now reads as abstract-derivable; notes remain within 100-300 words and tied to the task’s research question and baseline-port framing; diversity is acceptable.

VERDICT: PASS
```
