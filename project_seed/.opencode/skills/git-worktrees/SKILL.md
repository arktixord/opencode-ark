---
name: git-worktrees
description: "Use when a task needs isolation from the current checkout: parallel independent tasks, a risky experiment, or before executing a multi-file implementation charter. One worktree per unit of work, created via OpenCode's native worktree tools; never nests worktrees. Use it whenever two work streams might touch the same checkout — even if they look independent at first glance."
---

# Git worktrees — isolation per unit of work

The unit of isolation is a **task/feature**, not an agent or a session:
one worktree = one branch = one plan. Parallel independent tasks → parallel
worktrees. Never fight the harness: its tools own placement, branching
and cleanup.

## When

- The orchestrator runs independent tech-lead tasks in parallel.
- A charter is multi-file or risky (a throwaway experiment never touches the
  main checkout).
- The user asks to keep the current checkout untouched.

## How (OpenCode)

1. **Detect first — never nest.**
   ```bash
   GIT_DIR=$(git rev-parse --git-dir); GIT_COMMON=$(git rev-parse --git-common-dir)
   git rev-parse --show-superproject-working-tree 2>/dev/null   # submodule guard
   ```
   `GIT_DIR != GIT_COMMON` (and not a submodule) → you are already in a worktree:
   work here, do not create another.
2. **Create IN-PROJECT** — the config redirects the native tool's placement
   (`worktree.directory: ".worktrees"` in opencode.jsonc, verified live:
   `worktree_create` → `.worktrees/<name>` inside the project). Use either:
   - `worktree_create` with the task slug (native; placement is in-project);
   - `git worktree add .worktrees/<slug> -b <branch>` (equivalent).

   **If `worktree.directory` is NOT set** (an unseeded project, a foreign
   checkout), the native tool defaults to a **system directory**
   (`~/.local/share/opencode/worktree/…`) — which collides with system-dir
   guards, puts agents in system dirs, and pollutes audit logs (issue 00003).
   In that case: use plain `git worktree add .worktrees/<slug> -b <branch>` instead of
   the native tool, or set `worktree.directory` first. OpenCode V2 has **no**
   off-switch for `worktree_create` — a deny rule cannot gate it; only
   `worktree_remove` is governed, by `edit` — so the native tool stays enabled.

   **Migration** (an already-misplaced worktree): verify clean status →
   `worktree_remove` → `git worktree add .worktrees/<slug> <branch>` →
   recreate the environment (`.venv`, deps) → verify baseline → notify the
   lead with the new path. Branch commits are safe in the shared object store
   throughout.
3. **A fresh checkout is not a ready workspace.**
   - dependencies: install per stack (§8.1);
   - `.venv`: absent by design — create it in the worktree (AGENTS.md §2);
   - gitignored files (`.env*`): absent by design — copy what the task needs,
     never commit them.
   - knowledge base: the session's MCP namespaces may stay bound to the main
     checkout — read the KB through the worktree's own
     `.venv/bin/python .opencode/kb_cli.py`; never call a writing MCP tool
     from the jail (`ark_kb_add`, `ark_tb_register`); `kb_cli.py add` is
     refused in a linked worktree — knowledge is captured as a proposal file
     in the worktree's `.opencode/kb-inbox/`.
4. **Baseline before building.** Run the §8.1 checks on the fresh worktree.
   A red baseline makes every later failure ambiguous: report it upward instead
   of building on red.
5. **Scope the plan to the branch.** The task's plan/charter lives with its
   worktree; never runtime-filter a global plan into a branch.
6. **Finish**: on the lead's `DONE` report (final Boris PASS) the orchestrator
   merges the branch into `main` from the main checkout — the worktree jail
   forbids the lead to touch `main` (AGENTS.md §3, change classes) — or a PR
   when the user prefers. Before that report the lead commits the worktree's
   pending proposals in one commit (`kb: file <N> proposals from <task-slug>`)
   so no uncommitted or untracked proposals remain in the worktree inbox before
   removal; where `.opencode/` is
   untracked (seeded projects) the orchestrator moves the proposals into the
   main checkout's inbox instead. Intake runs on `main` after the merge.
   Clean up with `git worktree remove` (uncommitted changes — ask, don't force).

## Quick reference

| Situation | Action |
| --- | --- |
| Already in a linked worktree | Work here, no new worktree |
| In a submodule | Treat as a normal checkout |
| Seeded project (worktree.directory set) | `worktree_create` or `git worktree add .worktrees/<slug>` — same result |
| Unseeded / no worktree.directory | `git worktree add .worktrees/<slug> -b <branch>` (native tool → system dir!) |
| `.worktrees/` not ignored | Add to .gitignore, commit, proceed |
| Red baseline on fresh checkout | Report, wait for a decision |
| Knowledge base from the worktree | Read via the worktree's own `kb_cli.py`; capture only as a proposal in `.opencode/kb-inbox/`; never `ark_kb_add`/`ark_tb_register` from the jail |
| Task done | Lead reports DONE → orchestrator merges (or a PR) → intake on `main` → `git worktree remove` (or `worktree_remove`) |
