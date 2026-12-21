---
tags: [kb, maintenance, intake, consolidation, proposals, mainy]
kind: runbook
status: candidate
promoted_from: fa-20261221-agent-harness-landscape-2026-12-ten, specs/kb-living-memory/SPEC.md
validated_by: pending
---

# When to use `kb-consolidation`

**Purpose:** The written procedure for knowledge-base maintenance — intake of
proposals from `.opencode/kb-inbox/` and consolidation (overdue entries, lifecycle
errors, near-duplicates, stale scopes, pruning) — run on `main` by the orchestrator
or by the maintenance subagent `mainy`.

Use when:
- before context clean-up, when the inbox is non-empty
- after a task merge whose branch carried proposals (before the worktree is removed)
- when `.venv/bin/python .opencode/kb_cli.py review` shows a backlog —
  `inbox.pending`, `overdue`, `lifecycle_errors`, `consolidation_due: true`
- an agent needs the proposal format (`pr-<YYYYMMDD>-<slug>.md` — README.md,
  "Proposal format")

Not for:
- creating entries directly — `ark_kb_add` is the intake tool of the orchestrator
  and `mainy`; every other agent files a proposal
- editing `QA.md`, agent definitions or config — `mainy` proposes lines in its
  report, the orchestrator applies them
