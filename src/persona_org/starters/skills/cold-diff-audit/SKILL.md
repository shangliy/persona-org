---
name: cold-diff-audit
description: Strict adversarial code diff audit checklist for catching silent fallbacks, trust-boundary escapes, concurrency races, and untested edge cases with file:line anchors.
---

# Cold Diff Audit Protocol

Review every candidate patch strictly from the diff, code, and deterministic test output—never trust author summaries or verbal assurances.

## Audit Sequence
1. **Trust Boundaries & Inputs**: Check path traversal, symlink escapes, command/SQL injection, auth bypasses, and unvalidated external input.
2. **Silent Fallbacks & Swallowed Errors**: Flag bare `except Exception: pass`, default-allow security checks, ignored non-zero exit codes, or mocked-out assertions that hide real failures.
3. **Edge Cases & State Races**: Verify empty inputs, boundary indices, non-ASCII/UTF-8 paths, partial writes, and concurrent mutation.
4. **Test Fidelity**: Confirm new tests actually fail before the patch and exercise real behavior rather than tautological mocks.

## Output Contract
- Every P0/P1 blocker MUST cite an exact `path:line` anchor and a concrete failing input or execution trace.
- Never issue `APPROVE` if deterministic tests failed, were skipped without justification, or if any P0 defect remains open.
