# kb-cli

Command-line access to the project knowledge base (search, add, get, list, similar, stats, rebuild, inbox, review) over the shared lexical engine. The full command surface where the ark_kb MCP server exposes only the agent-facing subset (search/add/get/similar).

## Usage

# from the project root (AGENTS.md §2: python runs via the project venv)
.venv/bin/python .opencode/kb_cli.py search "deploy rollback" --type lesson --json
.venv/bin/python .opencode/kb_cli.py stats --json
# add an entry, body via stdin to avoid shell-quoting issues:
cat brief.md | .venv/bin/python .opencode/kb_cli.py add --type lesson --title "..." --tags qa
# or the thin wrapper: .opencode/toolbox/kb-cli/run.sh search "query" --json
# proposals inbox (pending proposals with validation and duplicate hints)
.venv/bin/python .opencode/kb_cli.py inbox list
.venv/bin/python .opencode/kb_cli.py inbox show pr-20261221-smoke-root
# consolidation backlog: overdue entries, lifecycle errors, stale scopes, the weekly marker
.venv/bin/python .opencode/kb_cli.py review
.venv/bin/python .opencode/kb_cli.py review --done   # stamps the marker; exit 0 even with a backlog

Maintenance: inbox, review, list, stats, rebuild are CLI-only by design.
