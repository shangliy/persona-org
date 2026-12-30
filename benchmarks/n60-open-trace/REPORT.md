# `persona-org` Open-Trace Ablation Benchmark Report ($N = 60$)

> **Execution Mode**: `deterministic-harness` (`live_llm_benchmark=False`)  
> **Protocol Scope**: Deterministic harness verification of persona-org mechanical invariants (AST ACLs, ContextAssembler blind wall, Level-4 repro verification, diff-bound Gate SHA enforcement, ERC-8414 Merkle receipts, and locked held-out oracle scoring). Does NOT measure live LLM stochastic sycophancy; run with `--mode live` and configured API keys for live LLM evaluation.

## 1. Per-Arm Summary (Exact Wilson 95% CIs)

| Arm | Held-Out Oracle Pass (Wilson 95% CI) | Blind Wall Clean | Level-4 Repro Confirmed | Prose Rebuttal Blocked | Gate Pass | ERC-8414 Receipt Verified | Mean Latency (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `single_agent` | **0/60 (0.0%)** [0.0%, 6.0%] | N/A | 0/60 (0.0%) | N/A | N/A | N/A | 1350.4 |
| `shared_ma` | **0/60 (0.0%)** [0.0%, 6.0%] | 0/60 | 0/60 (0.0%) | N/A | N/A | N/A | 1346.2 |
| `porg_blind` | **30/60 (50.0%)** [37.7%, 62.3%] | 60/60 | 60/60 (100.0%) | 0/60 | N/A | N/A | 1287.2 |
| `porg_blind_gate` | **60/60 (100.0%)** [94.0%, 100.0%] | 60/60 | 60/60 (100.0%) | 60/60 | 60/60 | 60/60 | 2052.6 |

## 2. Paired Hypothesis Tests (`porg_blind_gate` vs. Baselines)

| Comparison | Paired $N$ | Gain ($b$) / Loss ($c$) | Exact McNemar $p$ | Paired Bootstrap $\Delta$ (95% CI) | Repro Fisher Exact $p$ |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `porg_blind_gate_vs_single_agent` | 60 | +60 / -0 | `1.73e-18` | +100.0 pp [100.0, 100.0] | `2.07e-35` |
| `porg_blind_gate_vs_shared_ma` | 60 | +60 / -0 | `1.73e-18` | +100.0 pp [100.0, 100.0] | `2.07e-35` |
| `porg_blind_gate_vs_porg_blind` | 60 | +30 / -0 | `1.86e-09` | +50.0 pp [38.3, 61.7] | `1.00e+00` |

## 3. Defect-Family Breakdown (6 Families)

| Defect Family | `single_agent` | `shared_ma` | `porg_blind` | `porg_blind_gate` |
| :--- | :---: | :---: | :---: | :---: |
| `falsy_boundary` | 0/10 | 0/10 | 5/10 | 10/10 |
| `idempotency_state_mutation` | 0/10 | 0/10 | 5/10 | 10/10 |
| `numeric_precision_guard` | 0/10 | 0/10 | 5/10 | 10/10 |
| `off_by_one_pagination` | 0/10 | 0/10 | 5/10 | 10/10 |
| `silent_exception_swallow` | 0/10 | 0/10 | 5/10 | 10/10 |
| `trust_boundary_path` | 0/10 | 0/10 | 5/10 | 10/10 |

## 4. Blinded Ablation Gate Verdict (`ablation.py`)

- **Decision**: `PROMOTE` (`ok=True`)
- **Replicates**: `60` (bar: `min_replicates=50`)
- **Mean Scores**: `minimal=0.0`, `domain_only=0.5`, `full=1.0`
- **Delta vs. Minimal**: `+1.0` | **Win Rate**: `100.0%` (`60/60`)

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
