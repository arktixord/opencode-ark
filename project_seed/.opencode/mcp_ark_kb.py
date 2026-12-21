#!/usr/bin/env python3
"""mcp_ark_kb.py — project MCP server "ark_kb": the agent-facing knowledge base.

Exposes (OpenCode prefixes with the server name): ark_kb_search/add/get/similar (OpenCode prefixes). Maintenance commands (list/stats/rebuild) stay in the CLI
(.opencode/kb_cli.py) — see .opencode/engine.py for the shared core.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine
from mcp_server import serve

ROOT = engine.find_root(Path(__file__).resolve().parent)


def _db():
    return engine.connect(ROOT, engine.KB)


def h_search(args):
    db = _db()
    try:
        engine.sync(db, ROOT, engine.KB)
        return {"query": args["query"], "results": engine.search(
            db, ROOT, engine.KB, args["query"],
            args.get("type"), args.get("tag"), int(args.get("top", engine.TOP_DEFAULT)),
            include_inactive=bool(args.get("include_inactive", False)))}
    finally:
        db.close()


def h_add(args):
    db = _db()
    try:
        return engine.kb_add(ROOT, db, args["type"], args["title"], args["body"],
                             args.get("tags", ""), args.get("scope", ""),
                             args.get("source", ""), date=args.get("date"),
                             review_by=args.get("review_by"))
    finally:
        db.close()


def h_get(args):
    db = _db()
    try:
        engine.sync(db, ROOT, engine.KB)
        entry = engine.get_entry(db, ROOT, engine.KB, args["id"])
        if entry is None:
            raise ValueError(f"entry not found: {args['id']}")
        return entry
    finally:
        db.close()


def h_similar(args):
    db = _db()
    try:
        engine.sync(db, ROOT, engine.KB)
        res = engine.similar(db, ROOT, engine.KB, args["id"],
                             float(args.get("threshold", engine.SIM_THRESHOLD)))
        if res is None:
            raise ValueError(f"entry not found: {args['id']}")
        return {"id": args["id"], "similar": res}
    finally:
        db.close()


TOOLS = {
    "search": {
        "description": (
            "Search the project knowledge base (lessons, gotchas, decisions, patterns, "
            "facts) with BM25 ranking and RU/EN morphology. Use BEFORE implementing "
            "in an unfamiliar area, for 'how do we do X / haven't we seen this' questions, "
            "and before review verdicts. Returns id, path:line (a file line), snippet — then read the "
            "file at that location for the full context."),
        "schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "free-text query"},
                "type": {"type": "string", "enum": engine.KB_TYPES},
                "tag": {"type": "string"},
                "top": {"type": "integer", "minimum": 1, "maximum": 20},
                "include_inactive": {"type": "boolean", "default": False,
                                     "description": "include superseded, deprecated and archived entries (hidden by default)"},
            },
            "required": ["query"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
        "handler": h_search,
    },
    "add": {
        "description": (
            "Record a lesson, gotcha, decision, pattern or fact in the knowledge base. "
            "Use after a confirmed incident, a resolved escalation, or an architectural "
            "decision. The body is plain markdown (multi-line is fine). The response "
            "includes possible_duplicates — prefer extending an existing entry over a "
            "new one: to extend, edit its markdown file directly (path in the results) "
            "— the index re-syncs automatically. Entry rule: a lesson = trigger + action ('when X → do Y'), "
            "not 'be careful'."),
        "schema": {
            "type": "object",
            "properties": {
                "type": {"type": "string", "enum": engine.KB_TYPES},
                "title": {"type": "string", "description": "concise, keyword-rich takeaway"},
                "body": {"type": "string", "description": "markdown: what happened, why, what to do now"},
                "tags": {"type": "string", "description": "comma-separated"},
                "scope": {"type": "string", "description": "related code paths, comma-separated"},
                "source": {"type": "string", "description": "origin: session id, incident, PR"},
                "date": {"type": "string", "description": "YYYY-MM-DD (default: today)"},
                "review_by": {"type": "string", "description": "YYYY-MM-DD; a fact defaults to date + 90 days"},
            },
            "required": ["type", "title", "body"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
        "handler": h_add,
    },
    "get": {
        "description": (
            "Full knowledge entry by id: returns every file of the entry "
            "(frontmatter + body), its usage counters and kind. Each fetch bumps "
            "a local request counter (cache telemetry, not evidence). "
            "Prefer reading the file directly when a search already gave you "
            "path:line."),
        "schema": {"type": "object",
                   "properties": {"id": {"type": "string"}},
                   "required": ["id"]},
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
        "handler": h_get,
    },
    "similar": {
        "description": (
            "Knowledge entries similar to the given id (cosine+containment). "
            "Use as a manual dedup/orientation check before writing."),
        "schema": {"type": "object",
                   "properties": {"id": {"type": "string"},
                                  "threshold": {"type": "number", "minimum": 0, "maximum": 1}},
                   "required": ["id"]},
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        "handler": h_similar,
    },
}

if __name__ == "__main__":
    serve("ark_kb", "1.1.0", TOOLS)
