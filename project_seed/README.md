# First launch — read me before doing anything

> This file is addressed to the coding agent starting its first session in this
> repository. It is temporary scaffolding: step 4 removes it.

You are running on the **opencode-ark** scaffold. The rules live in `AGENTS.md`,
the whole agent kit (agents, knowledge base `ark_kb`, toolbox `ark_tb`) under
`.opencode/`. **Do not start implementing anything yet.**

## 1. Prepare the environment

- If `.venv` does not exist — create it (AGENTS.md §2): `python3 -m venv .venv`.
  The MCP servers run under this venv. If creation fails, that is a missing system
  package: ask the user to install it — do not work around it silently.
- If the repository has no git history yet: `git init -b main`, initial commit.
  Note: the entire agent environment (.opencode/ — agents, skills,
  engine/MCP, knowledge base, toolbox — and AGENTS.md) is gitignored by
  design: per-workstation local state, project files only in history.
  Teammates seed their own checkout from their local opencode-ark export.

**Container tooling**: Podman, not Docker — Containerfile, .containerignore,
podman-compose/Quadlet (AGENTS.md §2 for the full rule).

**Web search**: Perplexity MCP (`npx -y @perplexity-ai/mcp-server`,
`PERPLEXITY_API_KEY`). Search first, then `webfetch` the primary sources;
`perplexity_context`/`perplexity_reason` are fallbacks when `webfetch` is
blocked. `perplexity_ask` is expensive and not for routine use;
`perplexity_research` only when the user explicitly asks for deep research.
See `.opencode/skills/web-search` for the policy.

## 2. Discuss the project with the user first

Before any code, conduct a kickoff interview (use the `question` tool, one topic
per question with answer options):

- What is this project? Goal, audience, what "done" looks like.
- Stack and hard constraints (languages, frameworks, must-not-break requirements).
- What should the first milestone contain — and what is explicitly out of scope.
- Existing context to respect: external systems, prior decisions, boundaries.

Record the answers — they feed AGENTS.md §8 and the new README below.

## 3. Onboard the repository

Run the onboarding procedure (AGENTS.md §7): scan the repo, fill in AGENTS.md §8
(commands, stack, conventions, gotchas, boundaries), check the knowledge base
(`ark_kb` search + `.venv/bin/python .opencode/kb_cli.py stats` and
`.venv/bin/python .opencode/kb_cli.py review`) and the
`ark_tb` tool list.

## 4. Replace this README

Delete this file and write a new `README.md` documenting the actual project as
discussed with the user: name, purpose, stack, how to run and test, current
status and next milestone. Commit the change (AGENTS.md §3, git discipline).
