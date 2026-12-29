---
id: pp-02-leakage-and-baseline-audit
title: Flag held-out split contamination, weak baselines, and hidden limitations
kind: anti_pattern
status: active
general: true
created: '2026-12-29'
last_used: '2026-12-29'
uses: 0
helpful: 1
unhelpful: 0
tags:
- peer-review
- leakage
- reproducibility
sources:
- starter-pack
project_origin: ''
invalidated_if: ''
merged_from: []
merged_into: ''
---

Manuscripts often tune prompts or hyperparameters on test sets, omit strong recent baselines, or bury runtime/cost overheads. Explicitly audit split isolation, baseline parity, and negative results; reject submissions that hide known failure modes.
