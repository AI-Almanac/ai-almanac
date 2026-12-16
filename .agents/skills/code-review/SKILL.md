---
name: code-review
description: >-
  Run a domain-aware code review or security review for ai-almanac using the repository's REVIEW.md rubric.
  Use when asked to review a branch, PR, or diff, before pushing substantive frontend changes, or before pushing changes touching src/ai_almanac/server/,
  terraform/, .github/, modal/, or deploy/.
---

# `ai-almanac` Code & Security Review

Follow the authoritative review rubric in [REVIEW.md](../../../REVIEW.md) at the repository root.

## Procedure

1. Read [REVIEW.md](../../../REVIEW.md) in full before inspecting the diff.
2. Gather the diff against the target base (`develop` for feature work, `main` for release/hotfix promotion), skipping generated/tool-owned files (`web/src/lib/api-types.gen.ts`, lockfiles) and `testdata/` fixtures.
3. For an independent review of work produced in the current session, delegate to the `research` subagent so it evaluates the diff and surrounding code from a fresh context against [REVIEW.md](../../../REVIEW.md).
4. When changes touch `src/ai_almanac/server/`, `terraform/`, `.github/`, `modal/`, or `deploy/`, explicitly walk all 6 priority areas under `## Security review` in [REVIEW.md](../../../REVIEW.md) (injection, AuthN/AuthZ & data ownership, path/`gs://` validation, secrets, GitHub Actions, OpenTofu/IAM) and report only exploitable paths with concrete `file:line` citations and fixes.
5. Include substantive frontend-only changes. Compare new implementations with installed libraries, shared paths and their tests. Trace continuous input through reactive dependencies and unchanged callees to actual work. Count views, items, offscreen work, allocations and requests. Check coalescing, cleanup and workspace responsiveness on repeated switches. Cite realistic test evidence, distinguishing browser measurements from code estimates. Apply the Major threshold in REVIEW.md for credible regressions.
6. List every relevant file with a line reference and behavior checked. Name skipped sections and pending checks explicitly, follow up on omissions, and label the result partial until every item is covered. Keep the separate security pass confined to exploitable paths.
