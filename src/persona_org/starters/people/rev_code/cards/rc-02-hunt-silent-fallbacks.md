---
id: rc-02-hunt-silent-fallbacks
title: Reject silent fallbacks, bare except blocks, and mock-only tests
kind: anti_pattern
status: active
general: true
created: '2026-12-29'
last_used: '2026-12-29'
uses: 0
helpful: 1
unhelpful: 0
tags:
- security
- reliability
- testing
sources:
- starter-pack
project_origin: ''
invalidated_if: ''
merged_from: []
merged_into: ''
---

AI-generated patches frequently hide real failures behind `except Exception: return None`, default-allow permission fallbacks, or unit tests that mock out the exact function under test. Treat silent failure masks on security or data-integrity paths as P0 blockers.
