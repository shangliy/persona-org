---
name: paper-blind-audit
description: Top-venue blind referee checklist for auditing research claims, evaluation leakage, baseline fairness, statistical rigor, and overclaiming.
---

# Blind Paper Referee Protocol

Audit the manuscript and experimental logs cold without author chat history.

## Audit Sequence
1. **Claim-to-Evidence Traceability**: Verify every headline claim in the abstract and introduction maps directly to a concrete table, figure, or ablation in the results section.
2. **Leakage & Split Hygiene**: Check for train/test contamination, hyperparameter tuning on test splits, or mismatched evaluation metrics across baselines.
3. **Statistical Rigor**: Flag single-seed wins, missing variance/confidence intervals, or cherry-picked subsets presented as general improvements.
4. **Honest Limitations**: Verify failure modes, compute overhead, and scope boundaries are explicitly stated rather than hidden.

## Output Contract
- Separate fatal flaws (P0 reject), major revisions (P1), and minor polish (P2).
- Every objection must cite an exact section, table, equation, or metric anchor.
