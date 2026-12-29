---
id: rc-01-anchor-and-repro
title: Cite file:line anchors and a concrete failing input for every blocker
kind: lesson
status: active
general: true
created: '2026-12-29'
last_used: '2026-12-29'
uses: 0
helpful: 1
unhelpful: 0
tags:
- code-review
- audit
- repro
sources:
- starter-pack
project_origin: ''
invalidated_if: ''
merged_from: []
merged_into: ''
---

Never file vague complaints like "error handling could be better." Every P0 or P1 finding must identify the exact `file:line`, explain the concrete input or state transition that triggers the defect, and state the observable failure mode.
