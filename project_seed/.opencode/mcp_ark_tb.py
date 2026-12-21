#!/usr/bin/env python3
"""mcp_ark_tb.py — project MCP server "ark_tb": the shared project tools registry.

A tool is a directory under .opencode/toolbox/<name>/ in any form (bash, python,
configs) with README.md (how to use) and USEME.md (when to use / what it
fixes) — both indexed for search. Tools (OpenCode prefixes with the server
name): ark_tb_search/register/feedback/get/list/rebuild (OpenCode prefixes).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine
from mcp_server import serve

ROOT = engine.find_root(Path(__file__).resolve().parent)


def _db():
    return engine.connect(ROOT, engine.TB)


def h_search(args):
    db = _db()
    try:
        engine.sync(db, ROOT, engine.TB)
        return {"query": args["query"], "results": engine.search(
            db, ROOT, engine.TB, args["query"], args.get("kind"), args.get("tag"),
            int(args.get("top", engine.TOP_DEFAULT)))}
    finally:
        db.close()


def h_register(args):
    db = _db()
    try:
        return engine.tb_register(
            ROOT, db, args["name"], args["purpose"],
            args.get("usage", ""), args.get("when", ""), args.get("tags", ""),
            kind=args.get("kind", "tool"), status=args.get("status"),
            preconditions=args.get("preconditions", ""),
            escalation=args.get("escalation", ""),
            promoted_from=args.get("promoted_from", ""),
            validated_by=args.get("validated_by", ""),
            approved_by=args.get("approved_by", ""))
    finally:
        db.close()


def h_feedback(args):
    db = _db()
    try:
        engine.sync(db, ROOT, engine.TB)
        return engine.record_feedback(db, args["name"], args["outcome"],
                                      args.get("reason", ""))
    finally:
        db.close()


def h_get(args):
    db = _db()
    try:
        engine.sync(db, ROOT, engine.TB)
        entry = engine.get_entry(db, ROOT, engine.TB, args["name"])
        if entry is None:
            raise ValueError(f"tool not found: {args['name']}")
        return entry
    finally:
        db.close()


def h_list(args):
    db = _db()
    try:
        engine.sync(db, ROOT, engine.TB)
        # structuredContent must be a record (MCP spec): wrap the entries list.
        return {"tools": engine.list_entries(db, None, args.get("tag"))}
    finally:
        db.close()


def h_rebuild(_args):
    db = _db()
    try:
        return engine.rebuild(db, ROOT, engine.TB)
    finally:
        db.close()


TOOLS = {
    "search": {
        "description": (
            "Search project tools and runbooks by task or problem. Indexes every "
            "card's USEME.md ('when to use', problem cases) and README.md ('how to "
            "use') under .opencode/toolbox/. Use BEFORE writing a new utility or "
            "procedure — it may already exist. kind=runbook filters validated "
            "procedures. Returns name, kind, status, path:line."),
        "schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string",
                          "description": "task or problem description, free text"},
                "kind": {"type": "string", "enum": ["tool", "runbook"]},
                "tag": {"type": "string"},
                "top": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["query"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
        "handler": h_search,
    },
    "register": {
        "description": (
            "Register a reusable tool or runbook in the project toolbox: creates "
            ".opencode/toolbox/<name>/ with README.md (how to use) and USEME.md (when "
            "to use / what it fixes; this is what search indexes). kind=tool for "
            "utilities (status starts active); kind=runbook for validated procedures "
            "(status starts candidate; the lead flips it to active after the promotion "
            "gate — see the skill-curation Promotion ladder). If an existing tool "
            "helped but needs changes — do NOT fork it silently: report to the "
            "orchestrator, who decides extend vs register-new (AGENTS.md §5)."),
        "schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "short slug, lowercase-hyphen"},
                "kind": {"type": "string", "enum": ["tool", "runbook"]},
                "purpose": {"type": "string", "description": "what it does, one-two sentences"},
                "usage": {"type": "string", "description": "exact commands (tool) or ordered steps (runbook); goes to README"},
                "when": {"type": "string",
                         "description": "use-when cases / applies-to symptoms, one per line (goes to USEME)"},
                "preconditions": {"type": "string", "description": "runbook: must-hold-before-start, one per line"},
                "escalation": {"type": "string", "description": "runbook: when to stop and escalate"},
                "promoted_from": {"type": "string", "description": "runbook: kb entry ids that motivated it"},
                "validated_by": {"type": "string", "description": "repetition | replay | review | pending"},
                "approved_by": {"type": "string", "description": "who approved the promotion"},
                "tags": {"type": "string", "description": "comma-separated"},
                "status": {"type": "string", "enum": ["candidate", "active", "deprecated"]},
            },
            "required": ["name", "purpose"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
        "handler": h_register,
    },
    "feedback": {
        "description": (
            "Report a usage outcome for a tool/runbook: outcome=ok or failed. A "
            "failed report MUST include the reason (which step, what happened). "
            "Requests are counted automatically when a card is fetched; failures "
            "come only through this channel — they drive the improvement/demotion "
            "ladder (any failure → improve first; 2+ → status review by the lead)."),
        "schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "outcome": {"type": "string", "enum": ["ok", "failed"]},
                "reason": {"type": "string",
                           "description": "required for failed: which step, what happened"},
            },
            "required": ["name", "outcome"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
        "handler": h_feedback,
    },
    "get": {
        "description": "Full tool card by name: README.md + USEME.md contents.",
        "schema": {"type": "object",
                   "properties": {"name": {"type": "string"}},
                   "required": ["name"]},
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
        "handler": h_get,
    },
    "list": {
        "description": "All registered tools (name, tags).",
        "schema": {"type": "object",
                   "properties": {"tag": {"type": "string"}}},
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        "handler": h_list,
    },
    "rebuild": {
        "description": "Full toolbox index rebuild from .opencode/toolbox/ (maintenance).",
        "schema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        "handler": h_rebuild,
    },
}

if __name__ == "__main__":
    serve("ark_tb", "1.0.0", TOOLS)
