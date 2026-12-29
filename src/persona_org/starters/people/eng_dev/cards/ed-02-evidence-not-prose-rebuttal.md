---
id: ed-02-evidence-not-prose-rebuttal
title: Answer review blockers with diff changes and test logs, never prose alone
kind: anti_pattern
status: active
general: true
created: '2026-12-29'
last_used: '2026-12-29'
uses: 0
helpful: 1
unhelpful: 0
tags:
- rebuttal
- review
- engineering
sources:
- starter-pack
project_origin: ''
invalidated_if: ''
merged_from: []
merged_into: ''
---

Arguing in prose that a blind reviewer misunderstood a defect without updating code, tests, or reproducible evidence wastes loop rounds. Every rebuttal must pair concrete diff modifications with fresh command output from the deterministic gate.
