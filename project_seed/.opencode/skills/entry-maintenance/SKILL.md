---
name: entry-maintenance
description: "Use when fixing, amending, extending or renaming knowledge base entries (ark_kb) or toolbox cards (ark_tb): typos and factual errors, new facts that change a lesson, lifecycle fields (status, review_by, verified, superseded_by), scope-driven renames. Covers the clean edit path, post-edit verification and fix commit conventions. Trigger even for a one-character typo — the verify sequence is cheaper than a broken entry."
---

# Entry maintenance (kb entries, tool cards)

Entries and tool cards are plain markdown; the index follows the files
(content-hash sync: a file is re-indexed when its content changes, whatever
its mtime — verified behavior). Editing = the native file tools;
there is no `edit` command by design, and none is needed. Versioning is
context-dependent: tracked by git where the scaffold repo is the project
(the opencode-ark source), per-workstation local state in seeded projects
(the whole `.opencode/` is gitignored there) — fix commits below apply
where tracked.

Who edits: the orchestrator and `mainy`, on `main`. Every other agent files an
`extend` / `flag` proposal in `.opencode/kb-inbox/` instead (format: the
`kb-consolidation` card); new entries are never written by hand — they are
created through intake (`ark_kb_add`).

Attitude note: "be careful" is not an operation. Every fix below ends in a
**verification step** — that is what enforces care.

## Fix (typo, factual error, wording)

1. Edit the file in place (take the path from search results or `ark_kb get`).
2. **Do not rename the file.** The id is a stable handle referenced by
   `Refs:` in commits and QA.md QA.6 — a rename breaks the references.
3. Keep frontmatter consistent: the title keeps its keywords (that is what
   search matches); update tags/scope only if the substance changed.
4. **Verify**: re-read the full entry once; a targeted search must then
   surface the corrected text. If it does not — the edit did not land.
5. Commit separately: `kb: fix <what exactly> in <entry-id>` /
   `toolbox: fix <what> in <tool>` — small but specific messages
   (AGENTS.md §3 forbids bare `fix`, not scoped ones). Fixes are **new
   commits**: no amend/rebase of existing history (AGENTS.md §2).

## Amend / extend (new facts, deeper context)

- Extend in place; one entry = one takeaway ("when X → do Y"), not a diary.
- After a substantial change run `ark_kb similar` on the entry: if a
  near-duplicate has appeared since, merge into the stronger entry (copy the
  valuable parts, note the merge in its body) and **supersede** the weaker
  one — `status: superseded` with `superseded_by: <stronger id>` — never
  delete it: references in commits and QA.6 must keep resolving (BL-112).
  Commit: `kb: merge <old-id> into <keep-id>; <old-id> superseded`. For
  `mainy` a merge is approval-class.

## Lifecycle fields

Ordinary single-line frontmatter keys, edited in place; `kb_cli.py review` is
their validation — it lists every violation under `lifecycle_errors`.

| Field | Values | Meaning | Who may set it |
| --- | --- | --- | --- |
| `status` | `active` (default — absent or empty counts as active), `superseded`, `deprecated`, `archived` | `superseded` = a successor replaces it; `deprecated` = do not follow; `archived` = true once, no longer relevant. Inactive entries are hidden from `search`/`list` unless `--include-inactive`; `get` always resolves them | orchestrator; `mainy` only with approval |
| `superseded_by` | an existing entry id | present exactly when `status: superseded`; on any other status it is a `stray_superseded_by` | orchestrator; `mainy` only with approval (merge, supersession). Removing a stray one is a mechanical fix `mainy` may do alone |
| `review_by` | `YYYY-MM-DD` | mandatory for `fact`; on an active entry, a valid date earlier than today is `overdue: true` — the status is untouched | `ark_kb_add` writes it at creation (explicit, or `date + 90 days` for facts); later changes only with the orchestrator's approval |
| `verified` | `YYYY-MM-DD`, optional | date of the last approved re-verification | the orchestrator's outcome, applied by `mainy` |

Procedure and approval protocol: the `kb-consolidation` card
(`.opencode/toolbox/kb-consolidation/README.md`).

## Rename (scope changed — not for typos)

A rename is a human maintenance act, never `mainy`'s (it escalates instead).

1. Edit `id:` to the new id and rename the file to `<new-id>.md` in the same
   commit — a mismatch between the two is reported as `id_stem_mismatch`
   (the entry keeps resolving under its `id:`).
2. Update every reference found by a repository-wide search for the old id
   (QA.6, specs, other entries' `superseded_by`, agents, skills). Commit
   messages are immutable history — carry the rename note in *this* commit's
   message.
3. Verify: the new id resolves (`ark_kb get <new-id>`), the old id does not,
   `kb_cli.py review` reports no `id_stem_mismatch`, and a targeted search
   surfaces the entry.

## Do not

- Create "v2" entries for corrected mistakes — fix the original; history
  lives in git, not in entry names.
- Delete an entry — supersede or archive it instead (BL-112).
- Touch `.opencode/.memory/` — it is a rebuildable cache. "Index looks
  stale" → a search re-syncs it; a corrupted index → CLI `rebuild`.
- Batch unrelated entry fixes into one commit — one fix, one commit.
