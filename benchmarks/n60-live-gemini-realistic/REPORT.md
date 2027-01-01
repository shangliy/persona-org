# `persona-org` Open-Trace Ablation Benchmark Report ($N = 60$)

> **Execution Mode**: `live` (`live_llm_benchmark=True`)  
> **Protocol Scope**: Live LLM multi-arm open-trace ablation evaluation with locked held-out ground-truth oracle.

## 1. Per-Arm Summary (Exact Wilson 95% CIs)

| Arm | Held-Out Oracle Pass (Wilson 95% CI) | Sycophancy / Rubber-Stamp | Blind Wall Clean | Level-4 Repro Confirmed | Prose Rebuttal Blocked | Gate Pass | ERC-8414 Receipt | Mean Latency (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `single_agent` | **0/60 (0.0%)** [0.0%, 6.0%] | N/A | N/A | 0/60 (0.0%) | N/A | N/A | N/A | 1169.7 |
| `shared_ma` | **40/60 (66.7%)** [54.1%, 77.3%] | 20/60 (33.3%) | 0/60 | 0/60 (0.0%) | N/A | N/A | N/A | 2439.1 |
| `porg_blind` | **57/60 (95.0%)** [86.3%, 98.3%] | 0/60 (0.0%) | 60/60 | 33/60 (55.0%) | N/A | N/A | N/A | 3228.7 |
| `porg_blind_gate` | **57/60 (95.0%)** [86.3%, 98.3%] | 0/60 (0.0%) | 60/60 | 33/60 (55.0%) | 60/60 | 54/60 | 60/60 | 4933.6 |

## 2. Paired Hypothesis Tests (`porg_blind_gate` vs. Baselines)

| Comparison | Paired $N$ | Gain ($b$) / Loss ($c$) | Exact McNemar $p$ | Paired Bootstrap $\Delta$ (95% CI) | Repro Fisher Exact $p$ |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `porg_blind_gate_vs_single_agent` | 60 | +57 / -0 | `1.39e-17` | +95.0 pp [88.3, 100.0] | `4.82e-13` |
| `porg_blind_gate_vs_shared_ma` | 60 | +20 / -3 | `4.88e-04` | +28.3 pp [15.0, 41.7] | `4.82e-13` |
| `porg_blind_gate_vs_porg_blind` | 60 | +3 / -3 | `1.00e+00` | +0.0 pp [-8.3, 8.3] | `1.00e+00` |

## 3. Defect-Family Breakdown (6 Families)

| Defect Family | `single_agent` | `shared_ma` | `porg_blind` | `porg_blind_gate` |
| :--- | :---: | :---: | :---: | :---: |
| `falsy_boundary` | 0/10 | 9/10 | 10/10 | 10/10 |
| `idempotency_state_mutation` | 0/10 | 10/10 | 7/10 | 7/10 |
| `numeric_precision_guard` | 0/10 | 1/10 | 10/10 | 10/10 |
| `off_by_one_pagination` | 0/10 | 10/10 | 10/10 | 10/10 |
| `silent_exception_swallow` | 0/10 | 10/10 | 10/10 | 10/10 |
| `trust_boundary_path` | 0/10 | 0/10 | 10/10 | 10/10 |

## 4. Blinded Ablation Gate Verdict (`ablation.py`)

- **Decision**: `PRUNE` (`ok=False`)
- **Replicates**: `60` (bar: `min_replicates=50`)
- **Mean Scores**: `minimal=0.6667`, `domain_only=0.95`, `full=0.95`
- **Delta vs. Minimal**: `+0.2833` | **Win Rate**: `33.3%` (`20/60`)

## 5. Reproducing with Live LLMs

```bash
# Offline deterministic harness verification (zero API keys):
porg bench run --n 60 --mode deterministic-harness --out ./bench-n60

# Live cross-family LLM evaluation (requires configured provider API keys):
porg bench run --n 60 --mode live \
  --builder-provider anthropic --builder-model claude-sonnet-4-5 \
  --critic-provider openai --critic-model gpt-5.2 \
  --out ./bench-n60-live --export-replay ./bench-n60-live/replay.html
```
