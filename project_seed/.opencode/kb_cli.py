#!/usr/bin/env python3
"""kb_cli.py — command-line interface to the knowledge base (over .opencode/engine.py).

The full surface: add, search, get, list, similar, stats, rebuild,
inbox list, inbox show, review [--done]. The MCP server (.opencode/mcp_ark_kb.py) exposes
the agent-facing subset: search, add, get, similar. Usage per AGENTS.md §2:
run via .venv/bin/python.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine


def main():
    ap = argparse.ArgumentParser(prog="kb",
                                 description="knowledge base CLI (canonical MD + SQLite index)")
    ap.add_argument("--root", default=None, help="project root (default: auto-detect)")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="accepted for compatibility; JSON is the default output")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("add", help="add an entry (creates MD + indexes it)", parents=[common])
    p.add_argument("--type", required=True, choices=engine.KB_TYPES)
    p.add_argument("--title", required=True)
    p.add_argument("--body", default=None, help="entry text (or stdin)")
    p.add_argument("--tags", default="", help="comma-separated")
    p.add_argument("--scope", default="", help="code paths, comma-separated")
    p.add_argument("--source", default="", help="origin: session, incident, PR...")
    p.add_argument("--date", default=None)
    p.add_argument("--review-by", default=None, help="YYYY-MM-DD; a fact defaults to date + 90 days")

    p = sub.add_parser("search", help="search (BM25 over sentences)", parents=[common])
    p.add_argument("query")
    p.add_argument("--type", choices=engine.KB_TYPES)
    p.add_argument("--tag")
    p.add_argument("--top", type=int, default=engine.TOP_DEFAULT)
    p.add_argument("--include-inactive", action="store_true",
                   help="include superseded, deprecated and archived entries")

    p = sub.add_parser("get", help="full entry by id", parents=[common])
    p.add_argument("id")

    p = sub.add_parser("list", help="list entries", parents=[common])
    p.add_argument("--type", choices=engine.KB_TYPES)
    p.add_argument("--tag")
    p.add_argument("--include-inactive", action="store_true",
                   help="include superseded, deprecated and archived entries")

    p = sub.add_parser("similar", help="similar entries (deduplication)", parents=[common])
    p.add_argument("id")
    p.add_argument("--threshold", type=float, default=engine.SIM_THRESHOLD)

    p = sub.add_parser("stats", help="database statistics", parents=[common])
    p = sub.add_parser("rebuild", help="full index rebuild from .opencode/knowledge/", parents=[common])

    p = sub.add_parser("review", help="consolidation backlog: overdue, lifecycle errors, marker",
                       parents=[common])
    p.add_argument("--done", action="store_true", help="stamp the consolidation marker")

    p = sub.add_parser("inbox", help="proposals inbox: list | show <id>", parents=[common])
    inbox_sub = p.add_subparsers(dest="inbox_cmd", required=True)
    inbox_sub.add_parser("list", help="pending proposals with validation and duplicates",
                         parents=[common])
    s = inbox_sub.add_parser("show", help="one proposal by id, with its body", parents=[common])
    s.add_argument("id")

    args = ap.parse_args()
    root = Path(args.root) if args.root else engine.find_root(Path.cwd())
    db = engine.connect(root, engine.KB)
    try:
        if args.cmd == "add":
            body = args.body if args.body is not None else sys.stdin.read()
            engine.out(engine.kb_add(root, db, args.type, args.title, body,
                                     args.tags, args.scope, args.source,
                                     date=args.date, review_by=args.review_by))
        elif args.cmd == "search":
            engine.sync(db, root, engine.KB)
            engine.out({"query": args.query, "results": engine.search(
                db, root, engine.KB, args.query, args.type, args.tag, args.top,
                include_inactive=args.include_inactive)})
        elif args.cmd == "get":
            engine.sync(db, root, engine.KB)
            entry = engine.get_entry(db, root, engine.KB, args.id)
            if entry is None:
                engine.err(f"entry {args.id} not found")
                sys.exit(1)
            engine.out(entry)
        elif args.cmd == "list":
            engine.sync(db, root, engine.KB)
            engine.out(engine.list_entries(db, args.type, args.tag,
                                           include_inactive=args.include_inactive,
                                           cfg=engine.KB))
        elif args.cmd == "similar":
            engine.sync(db, root, engine.KB)
            res = engine.similar(db, root, engine.KB, args.id, args.threshold)
            if res is None:
                engine.err(f"entry {args.id} not found")
                sys.exit(1)
            engine.out({"id": args.id, "similar": res})
        elif args.cmd == "stats":
            engine.sync(db, root, engine.KB)
            engine.out(engine.stats(db, root, engine.KB))
        elif args.cmd == "rebuild":
            engine.out(engine.rebuild(db, root, engine.KB))
        elif args.cmd == "review":
            engine.sync(db, root, engine.KB)
            engine.out(engine.review(db, root, done=args.done))
        elif args.cmd == "inbox":
            engine.sync(db, root, engine.KB)
            if args.inbox_cmd == "list":
                engine.out(engine.inbox_list(db, root))
            else:
                engine.out(engine.inbox_show(db, root, args.id))
    except ValueError as e:
        engine.err(str(e))
        sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    main()
