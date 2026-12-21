# opencode-ark

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](./LICENSE)

[На русском](./README.ru.md)

A scaffolding kit for [OpenCode](https://opencode.ai): an agent fleet with fixed
roles, a markdown knowledge base with lexical search, a toolbox of tools and
runbooks, and a verification standard. Standard-library Python only — no packages
to install.

## Agent hierarchy

```mermaid
flowchart TB
    U(["User"]) --> ORC

    subgraph J["Judgment tier · zai-coding-plan/glm-5.4"]
        ORC["orchestrator<br/>triage · decomposition · merges"]
        TL["techlead<br/>one task end-to-end<br/>implement → review loop"]
        ALX["alex<br/>specifications"]
        MIKE["mike<br/>root-cause debugging"]
    end

    subgraph R["Routine tier · deepseek/deepseek-flash"]
        ANDY["andy-swe<br/>implementation"]
        BORIS["boris-qa<br/>independent review"]
        LILY["lily-research<br/>read-only research"]
        MAINY["mainy<br/>knowledge-base maintenance"]
    end

    ORC -->|"spec request"| ALX
    ALX -.->|"spec"| ORC
    ORC -->|"charter + worktree"| TL
    TL --> ANDY
    TL --> MIKE
    TL --> LILY
    TL --> BORIS
    ANDY -->|"direct review path"| BORIS
    BORIS -.->|"PASS / FAIL"| TL
    TL -.->|"DONE + verdict"| ORC
    ORC --> MAINY

    classDef judgment fill:#eaf4ff,stroke:#1f6feb,color:#111
    classDef routine fill:#f1fff3,stroke:#2e7d32,color:#111
    classDef user fill:#f6f8fa,stroke:#57606a,color:#111
    class ORC,TL,ALX,MIKE judgment
    class ANDY,BORIS,LILY,MAINY routine
    class U user
```

The orchestrator talks to the user and merges task branches; each techlead owns one
task in its own git worktree and runs the implement → review loop, where the author
never reviews their own work. All agents share the knowledge base (`ark_kb`) and the
toolbox (`ark_tb`).

## Layout

| Path | What it is |
| --- | --- |
| `project_seed/` | The seed: everything a new project needs. This directory is what the scaffold builds and is kept verbatim. |
| `project_seed/AGENTS.md` | The rules every agent reads at session start — work cycle, hard constraints, git discipline, roles, definition of done, onboarding, and the per-project section §8 the agent fills in. |
| `project_seed/.opencode/agents/` | The fleet: orchestrator → techlead → `andy-swe` (implementation), `boris-qa` (independent review), `lily-research` (read-only research), `mike` (debugging); `alex` writes specifications, `mainy` maintains the knowledge base. |
| `project_seed/.opencode/skills/` | Skills: systematic-debugging, git-worktrees, skill-curation, entry-maintenance, web-search. |
| `project_seed/.opencode/engine.py`, `kb_cli.py`, `mcp_*.py` | The knowledge-base engine (BM25 search, entry lifecycle, proposals inbox), its CLI and two MCP servers, `ark_kb` and `ark_tb`. |
| `project_seed/.opencode/toolbox/` | Tool and runbook cards (`kb-cli`, `kb-consolidation`). |
| `project_seed/.opencode/QA.md` | The verification standard reviewers work against. |
| `project_seed/.opencode/LICENSE` | The kit's license — it travels with the kit so every copy carries the notice. |
| `project_seed/README.md` | First-launch instructions the agent follows in a new project. |

The knowledge base (`project_seed/.opencode/knowledge/`) and the proposals inbox ship
empty on purpose: they hold per-project, per-workstation state and are not part of the
scaffold.

## Quick start

1. Seed a **new** project from a clone of this repository:

   ```sh
   rsync -a project_seed/ /path/to/new-project/
   ```

   For an **existing** project keep its own README: `rsync -a --exclude README.md
   project_seed/ /path/to/project/` and point the agent at the first-launch steps in
   `project_seed/README.md`.

2. Create the project's virtual environment (the MCP servers run on it):

   ```sh
   cd /path/to/new-project && python3 -m venv .venv
   ```

3. Start OpenCode in the project. The agent reads `AGENTS.md`, follows `README.md`
   (first launch), interviews you about the project and fills in `AGENTS.md` §8.

In a seeded project the kit is per-workstation local state: the seed's `.gitignore`
keeps `.opencode/` and `AGENTS.md` out of that project's history.

## Before the first run

- **Models.** Agents pin two providers: `zai-coding-plan/glm-5.4` for the judgment
  roles (orchestrator, techlead, alex, mike) and `deepseek/deepseek-flash` for the
  routine roles. Change the `model:` lines in `project_seed/.opencode/agents/*.md` to
  the providers you have.
- **Web search.** The `web-search` skill expects the Perplexity MCP server; adjust the
  skill if you use another search backend.
- **Issue tracker.** `AGENTS.md` §8.5 refers to an external tracker directory; adapt
  §8 to your setup during onboarding.

## Checks

```sh
.venv/bin/python .opencode/engine_test.py && .venv/bin/python .opencode/mcp_smoke.py
```

Both run in seconds and need only the standard library; see `AGENTS.md` §8.1.

## Refreshing the seed

`project_seed/` mirrors the scaffold's `export/` directory. To refresh it, copy the
new build over it and force-add the kit — the seed's own `.gitignore` ignores
`.opencode/` and `AGENTS.md`, so a plain `git add -A` does not see them:

```sh
rsync -a export/ project_seed/
git add -f project_seed/.opencode project_seed/AGENTS.md
git add -A
```
