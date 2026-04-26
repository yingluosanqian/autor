# autor

Grow a graph of research nodes by asking an LLM to keep adding to it.
Given a natural-language description of a research question, `autor`
drives an agent through three phases:

1. **spec** — turn the description into a rigorous `spec.md` (research
   question + evaluation metrics with directions + scope/non-scope).
2. **bootstrap** — search the web for ≥ 3 seed papers (paper nodes:
   `abstract.md` + `key_idea.md`) and build one baseline work node
   (work node: `code/` that actually runs + `report.md` + measured
   `report_metrics.json`).
3. **iterate** — each round, read the current graph, pick exactly one
   action (`add_paper` / `propose_work` / `merge_works`), produce one
   new node, run the code if it's a work node, get reviewed by a
   second agent.

Every node is a directory; every edge is an idea. `autor` is to
research what [Aker](../Aker) is to CUDA-kernel optimization — the
framework owns the graph state on disk and the LLM operates on it via
prompted dialog.

---

## Two node types

```
nodes/
├── w0_baseline/                # work node
│   ├── code/                   # MUST contain run.py; MUST run for real
│   │   ├── run.py
│   │   └── README.md
│   ├── report.md               # problem / method / setup / results / takeaways
│   ├── report_metrics.json     # written by code/run.py — keys match spec metrics
│   ├── meta.json               # node_id, node_type, parents, action, direction, …
│   └── notes.md                # design rationale, paths not taken
└── p1_smoothquant/             # paper node
    ├── abstract.md             # the paper's own abstract / TL;DR
    ├── key_idea.md             # 3–5 distilled bullets
    ├── meta.json               # title, authors, year, source url, …
    └── notes.md                # why this paper sits in the graph
```

- Work-node ids start with `w`, paper-node ids with `p`. The integer
  N is **shared across both types** (so `w0` and `p0` cannot coexist).
- `meta.parents` is a list of `{"node_id": ..., "relation": ...}`
  with relations like `cites` / `extends` / `implements` / `inspired_by`.

## Three iterate actions

- `add_paper` — fetch a relevant paper from the open web, summarize
  its abstract verbatim, distill 3–5 key ideas. Use this when the
  paper pool has a gap that would unblock future work.
- `propose_work` — implement a concrete idea (rooted in ≥ 1 existing
  paper or work node). Write code that runs, measure metrics, write a
  report.
- `merge_works` — combine ideas from ≥ 2 existing work nodes into a
  single new work node. Only when the parents are **complementary**
  (one improves metric A, the other metric B). Not for ablations.

## Multi-objective by design

Unlike Aker, `autor` does not sort by a single scalar. The dashboard
(`dashboard.md`, regenerated each round) shows every work node with
every declared metric as columns; the worker reads the full table and
reasons about the trade-off space.

Metrics are declared in a YAML frontmatter at the top of `spec.md`:

```yaml
---
task: fp8_kv_disk_compress
metrics:
  - name: mean_abs_err
    direction: lower
    unit: float
    description: mean |decompressed_fp8 - original_fp8|
  - name: bytes_per_element
    direction: lower
    unit: bytes
    description: total disk bytes / number of FP8 source elements
---
```

---

## Prerequisites

- **Claude Code CLI** on PATH (`claude` binary). The default backend
  drives `claude -p --output-format json` non-interactively.
- **The `claude` install must have `WebSearch` and `WebFetch` enabled**
  — the bootstrap and `add_paper` actions both rely on them to retrieve
  paper abstracts. If your install disables those tools, the worker
  cannot fetch real papers and will be forced to either bail or
  hallucinate, neither of which is desirable. Verify with
  `claude --print-tools` (or by running the smoke test in
  `tests/test_e2e_mock.py` — `read_metric_names` validates frontmatter,
  but the real fetch path needs a live install).
- **Python 3.9+**.
- Whatever Python packages a given work node decides to import. The
  worker is allowed to `pip install --user <pkg>` inside its sandbox,
  so missing deps are self-healing — but a CPU torch install can take
  minutes the first time, so plan timeouts accordingly.

---

## Install

autor depends on the standalone [`agent_session`](../agent_session)
package for its CLI-agent abstraction. Install both in editable mode:

```bash
# in a sibling directory
git clone <agent_session repo> ../agent_session
pip install -e ../agent_session --user

cd autor
pip install -e . --user
```

`--user` flag matters for the same reason as Aker — without it the
metadata can land off `python3`'s `sys.path` and `autor` reports
`PackageNotFoundError`. If `~/.local/bin` isn't on `PATH`, run
`python -m autor` everywhere `autor` appears below.

---

## Quickstart

```bash
# 1. Stage a research question, generate spec.md, bootstrap papers + baseline.
#    Bootstrap does a lot of work in one session (≥3 web searches +
#    fetches + write 4 nodes + actually run the baseline). On the first
#    invocation, give it a generous timeout — 90 minutes is a safe
#    default; under 60 minutes risks timing out mid-run.
autor --timeout-sec 5400 new fp8_kv_disk_compress \
  "$(cat tasks/fp8_kv_disk_compress/_seed_description.md)"

# 2. Iterate. Each round adds exactly one node (paper or work).
autor run fp8_kv_disk_compress --rounds 10
```

After bootstrap finishes you have ≥ 3 paper nodes plus one baseline
work node, with a runnable `code/run.py` and real measured metrics.
Each iterate round adds one more node, then regenerates
`tasks/<name>/dashboard.md` so you can see the trade-off plane.

---

## Task directory layout

```
tasks/fp8_kv_disk_compress/
├── spec.md                    # authoritative research goal, with metric frontmatter
├── dashboard.md               # human-readable status (regenerated each round)
├── _bootstrap_log.md          # worker↔reviewer transcript for bootstrap
├── _iterate_logs/             # one file per round
│   └── round_000_*.md
├── _reservations.jsonl        # append-only ledger of node N allocations
├── nodes/
│   ├── p0_smoothquant/        # paper node
│   ├── p1_nf4_blockwise/
│   ├── p2_low_rank_kv/
│   ├── w3_baseline/           # work node — note version index continues across types
│   ├── w4_*/
│   └── …
└── _seed_description.md       # convenience: the natural-language seed (input to `autor new`)
```

---

## Command reference

### `autor new <task_name> [description]`

Create `tasks/<task_name>/`, run spec if `spec.md` is missing, then
run bootstrap if no work node is committed. Idempotent: re-run is safe.

Options:

- `--spec-timeout-sec <s>` — timeout for the spec call (default 1800).
- `--bootstrap-max-retries <k>` — worker↔reviewer retries (default 3).
- `--model <name>` — agent model override.
- `--timeout-sec <s>` — per-session timeout for bootstrap (default 3600).

### `autor run <task_name> --rounds N [--parallel K]`

Run N iterate rounds. Each round adds exactly one node.

Options:

- `--rounds N` — node-count budget for this invocation (total across
  all slots, not per slot).
- `--parallel K` — number of concurrent slot processes (default 5;
  recommended 1-5). Slots share `_reservations.jsonl` via fcntl so
  N allocation is collision-free; LLM calls and code execution
  overlap. Each slot is a fresh `ProcessPoolExecutor` worker. Pass
  `--parallel 1` for serial (useful for debugging or small budgets).
- `--max-retries K` — worker↔reviewer retries per round (default 10).
- `--model <name>` — agent model override.
- `--timeout-sec <s>` — per-session timeout (default 3600).

### `autor review <task_name> [--top N] [--json] [--stdout]`

After a long run, the graph is too big to read end-to-end. `autor review`
analyses it and writes `tasks/<name>/review_<ts>.md` with a curated pick
list across five orthogonal categories:

- 🏆 **pareto** — non-dominated points on the declared metric axes
- 🎯 **near_baseline** — closest non-baseline approach to the
  published-baseline envelope (proximity to external SOTA)
- 💡 **novelty** — first nodes introducing a technique combination
- 🔍 **outlier** — z-score blow-ups within their technique cluster
  (over- or under-performance worth explaining)
- 🌐 **lineage_hub** — ancestors with many descendants

Pure structural analysis — no LLM calls, instantaneous on any graph
size. Each node gets a one-line `why look at this` rationale drawn
from its own `meta.json` + the metric data. Categories are chosen so
that the same node never appears in two; priority order is the list
above.

```bash
# default — top 5 picks per category
autor review my_task

# also dump structured json + print to stdout
autor review my_task --top 8 --json --stdout
```

### `autor hint <task_name> ["<text>"] [--action set|show|clear] [--for N]`

Inject a TTL'd human-readable hint into the task. `set` (default) writes
`tasks/<name>/guidance.md` with frontmatter recording when it was
created and how many reservation-opens it lives for. The next iterate
round picks it up automatically — **no need to interrupt a running
`autor run`**: open another terminal and run e.g.

```bash
# while `autor run fp8_kv_disk_compress --rounds 20` is iterating in
# terminal A, in terminal B you can:
autor hint fp8_kv_disk_compress \
  "focus the next 5 rounds on the storage axis; mae < 0.02 is acceptable" \
  --for 5
```

The hint is rendered into the worker prompt under a heading that shows
the remaining TTL ("active for 4 more round(s) of 5"). When the TTL
expires, the file is automatically archived under
`tasks/<name>/_guidance_archive/`.

`--action show` prints the current hint plus its remaining TTL.
`--action clear` archives it immediately. With `--action set` and no
`<text>`, the body is read from stdin (handy for piping a long
prompt).

### Globals

- `--task-root <dir>` — where task directories live (default `./tasks`).
- `--log-level <level>` — `DEBUG` / `INFO` / `WARNING` (default `INFO`).

---

## What this is not

- **Not** a replacement for human-in-the-loop research. The metric
  rubric, scope, and acceptance criteria all come from `spec.md` —
  garbage in, garbage out.
- **Not** parallel yet. `autor run` is single-threaded in v1 (one
  round at a time). Reservations are recorded so a future parallel
  mode can be added without changing the on-disk shape.
- **Not** deterministic. The agent's outputs vary across invocations.
