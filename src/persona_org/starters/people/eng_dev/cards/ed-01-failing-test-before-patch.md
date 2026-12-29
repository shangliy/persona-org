---
id: ed-01-failing-test-before-patch
title: Lock the root cause with a failing test before editing production code
kind: lesson
status: active
general: true
created: '2026-12-29'
last_used: '2026-12-29'
uses: 0
helpful: 1
unhelpful: 0
tags:
- tdd
- debugging
- verification
sources:
- starter-pack
project_origin: ''
invalidated_if: ''
merged_from: []
merged_into: ''
---

Before editing implementation code, add a minimal deterministic test that reproduces the bug or edge case and fails for the expected reason. Only consider the fix complete when that test and the full regression suite pass cleanly.
