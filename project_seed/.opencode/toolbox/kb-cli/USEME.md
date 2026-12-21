---
tags: [kb, cli, shell, ci]
---
# When to use `kb-cli`

**Purpose:** Command-line access to the project knowledge base (search, add, get, list, similar, stats, rebuild, inbox, review) over the shared lexical engine. The full command surface where the ark_kb MCP server exposes only the agent-facing subset (search/add/get/similar).

Use when:
- MCP servers are unavailable or undesired: CI jobs, cron, shell scripts, other harnesses
- Debugging the knowledge base itself (index state, rebuild after corruption)
- Quick lookups by a human straight from the shell
- Triage and maintenance: review is the backlog check (overdue entries, lifecycle errors, the weekly consolidation marker); inbox list / inbox show read the proposals inbox before an intake
- Maintenance: inbox, review, list, stats, rebuild are CLI-only by design

Not for:
- Interactive agent sessions where the kb MCP tools exist — prefer `ark_kb_search` (and `ark_kb_add` where you may call it — it is restricted)
- Direct engine imports — use .opencode/engine.py instead of parsing CLI output
