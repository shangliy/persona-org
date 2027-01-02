# Can we trust the reviewer?

A reviewer can return valid JSON, change its mind when the answers swap places, or consistently defend an incorrect answer. This benchmark measures those behaviors separately.

## Replay the archived reviews

From the repository root, run the offline check with Python 3.12.

```bash
python3.12 benchmarks/architecture/calibration.py history
```

The [replay](history.json) uses the public [paired-b records](../../docs/architecture-v1/cohorts.json). With the private archive available, append `--archive ../trajectory` to verify each raw response against its digest and rederive the public verdict and reason fields.

| Archived round | Two Boolean verdicts | Pairs changing after a swap | Stable pairs with reasons |
| --- | ---: | ---: | ---: |
| Initial | 0/10 | No comparable pairs | 0/5 |
| Follow-up with constrained output | 10/10 | 4/5 | 0/5 |

In the follow-up, all seven judgments that accepted only one answer favored the first. The reviewer changed its verdict on at least one answer in each of porg, README, AutoResearch and GTM. The paper pair stayed consistent but lacked reasons. These are repeated observations on five pairs. The original examples have no reference labels, so accuracy is unknown.

## Score a controlled test

The [20 hand-labeled cases](calibration.json) cover the same five families. Seven answers meet their requirement, eight contradict it and five lack enough evidence. Each appears on both sides of a pair. Ten pairs produce 20 prompts and 40 individual votes.

```bash
run_dir="$(mktemp -d)/review"
python3.12 benchmarks/architecture/calibration.py prepare "$run_dir"
python3.12 benchmarks/architecture/calibration.py score "$run_dir"
```

An empty run should show 20 missing responses, zero coverage and undefined accuracy. To collect reviews, give the reviewer each file in `prompts/` independently with `schema.json`. Keep the answer key and previous reviews hidden. Save one JSON reply per prompt as `responses/<prompt hash>.json`, then repeat the score command. The scorer checks the registered cases, code, schema and prompts.

* `raw_order_conflicts` counts changed verdicts among answers with two structurally valid votes. `order_conflicts` counts changes when both votes also cite the registered line and pass the reason check.
* `coverage` counts answers with two matching, supported verdicts divided by all 20. A consistent but wrong verdict counts against accuracy. An appropriate abstention can be correct.
* Read `correct_per_registered` alongside `accuracy_on_resolved`. Missing, malformed and disputed reviews stay in the registered denominator. Both rates are undefined when nothing resolves.
* Inspect the quoted line and reasoning before trusting an apparent success. String checks cannot establish that an explanation is sound. Use fresh cases for independent evaluation after tuning.

## Optional local trial

Only run this command under a separate authorization for 20 local calls. It prepares its own fresh directory, checks the original Llama 3.1 8B model digest on local Ollama and records attempts without retries. Preserve the directory for audit.

```bash
python3.12 benchmarks/architecture/run_calibration.py "$(mktemp -d)/trial"
```

This diagnostic grants no acceptance authority and does not extend the main project's execution budget.
