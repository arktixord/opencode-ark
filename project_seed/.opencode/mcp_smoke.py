#!/usr/bin/env python3
"""mcp_smoke.py — boot-and-behaviour check for the ark MCP servers.

Spawns each server over stdio with ARK_ROOT pointing at a THROWAWAY project
root, seeded here with the fixtures of specs/kb-living-memory/contracts.md
(C-11), performs the MCP handshake and calls EVERY registered tool on every
run (no "if hits:" shortcuts). The live stores (.opencode/knowledge,
.opencode/toolbox) and their caches are never read or written: a server
resolves its root through ARK_ROOT (engine.find_root), so a smoke run can
neither bump live usage counters nor leave probe files behind (BL-704, BL-603).

Asserted invariants: expected tool sets, explicit annotations, serverInfo,
and structuredContent as a RECORD (a bare array/list is rejected by
spec-validating clients — the class of issue 00001).

Run from anywhere in the project:

    .venv/bin/python .opencode/mcp_smoke.py        # or any python3 (stdlib only)

Exit code 0 = both servers healthy. Run after any change to mcp_server.py /
mcp_ark_*.py / engine.py (AGENTS.md §8.1).
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent

EXPECTED_TOOLS = {
    "ark_kb": {"search", "add", "get", "similar"},
    "ark_tb": {"search", "register", "feedback", "get", "list", "rebuild"},
}
KB_TYPES = ["lesson", "gotcha", "decision", "pattern", "fact"]

# contracts.md C-4: (readOnlyHint, destructiveHint, idempotentHint). Every
# handler syncs the index first and may write the cache, so no tool is
# read-only; tools that bump counters or write entries and cards are not
# idempotent; openWorldHint is false for all.
ANNOTATIONS = {
    "ark_kb": {"search": (False, False, False), "add": (False, False, False),
               "get": (False, False, False), "similar": (False, False, True)},
    "ark_tb": {"search": (False, False, False), "register": (False, False, False),
               "feedback": (False, False, False), "get": (False, False, False),
               "list": (False, False, True), "rebuild": (False, False, True)},
}
SERVER_VERSIONS = {"ark_kb": "1.1.0", "ark_tb": "1.0.0"}  # contracts.md C-3

# --- C-11 fixtures (they live in the throwaway root only) ------------------
# Ten lines precede the body (nine frontmatter lines and the blank line): the
# zebraquill sentence, body line 2, is file line 12; title: is on file line 4.
KB_FIXTURE_ID = "le-20260101-smoke-fixture-entry"
KB_FIXTURE = """---
id: le-20260101-smoke-fixture-entry
type: lesson
title: "Smoke fixture entry"
tags: [smoke]
scope: []
date: 2026-01-01
status: active
---

Body line one is filler.
The zebraquill sentinel sits on body line two.
"""
KB_OLD_ID = "le-20260101-smoke-old-entry"
KB_OLD_FIXTURE = f"""---
id: {KB_OLD_ID}
type: lesson
title: "Smoke superseded entry"
tags: [smoke]
scope: []
date: 2026-01-01
status: superseded
superseded_by: {KB_FIXTURE_ID}
---

The wumblecrow relic sleeps on this line.
"""
# The quokkafence sentence, body line 3, is file line 9 of USEME.md.
TB_USEME = """---
tags: [smoke]
kind: tool
status: active
---

# When to use `smoke-card`

Use when a quokkafence probe is needed.
"""
TB_README = "# smoke-card\n\nA filler sentence for the readme.\n"


def make_root(base: Path) -> Path:
    """Throwaway project root holding one KB entry and one toolbox card."""
    root = base / "proj"
    root.mkdir(parents=True)
    (root / "AGENTS.md").write_text("# smoke root\n", encoding="utf-8")
    lesson = root / ".opencode" / "knowledge" / "lesson"
    lesson.mkdir(parents=True)
    (lesson / f"{KB_FIXTURE_ID}.md").write_text(KB_FIXTURE, encoding="utf-8")
    (lesson / f"{KB_OLD_ID}.md").write_text(KB_OLD_FIXTURE, encoding="utf-8")
    card = root / ".opencode" / "toolbox" / "smoke-card"
    card.mkdir(parents=True)
    (card / "USEME.md").write_text(TB_USEME, encoding="utf-8")
    (card / "README.md").write_text(TB_README, encoding="utf-8")
    return root


def file_line(root: Path, hit) -> str:
    """Text of the hit's file at its reported (1-based) line; '' when out of range."""
    lines = (root / hit["path"]).read_text(encoding="utf-8").split("\n")
    return lines[hit["line"] - 1] if 0 < hit["line"] <= len(lines) else ""


def check_annotations(name, listed):
    """tools/list must equal the C-4 matrix, tool by tool."""
    got = {t["name"]: t.get("annotations", {}) for t in listed}
    assert set(got) == set(ANNOTATIONS[name]), f"{name}: tools {sorted(got)}"
    for tool, (read_only, destructive, idempotent) in ANNOTATIONS[name].items():
        a = got[tool]
        assert (a.get("readOnlyHint"), a.get("destructiveHint"),
                a.get("idempotentHint"), a.get("openWorldHint")) == (
                    read_only, destructive, idempotent, False), f"{name}/{tool}: {a}"


class Client:
    def __init__(self, script, root: Path):
        self.proc = subprocess.Popen(
            [sys.executable, str(HERE / script)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            env={**os.environ, "ARK_ROOT": str(root)})
        self._id = 0

    def rpc(self, method, params=None):
        self._id += 1
        payload = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            payload["params"] = params
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("server closed stdin")
            msg = json.loads(line)
            if msg.get("id") == self._id:
                return msg

    def call(self, name, args):
        """tools/call; returns structuredContent, asserting the record shape."""
        msg = self.rpc("tools/call", {"name": name, "arguments": args})
        result = msg["result"]
        assert not result.get("isError"), f"{name} isError: {result}"
        assert "structuredContent" in result, f"{name}: no structuredContent"
        sc = result["structuredContent"]
        assert isinstance(sc, dict), (
            f"{name}: structuredContent must be a record, got {type(sc).__name__}")
        return sc

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)


def check_kb(root: Path, failures):
    name = "ark_kb"
    c = None
    try:
        c = Client("mcp_ark_kb.py", root)
        init = c.rpc("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "smoke", "version": "0"}})
        assert init["result"]["protocolVersion"] == "2025-06-18", init
        assert init["result"]["serverInfo"] == {"name": name, "version": SERVER_VERSIONS[name]}, init
        listed = c.rpc("tools/list")["result"]["tools"]
        tools = {t["name"] for t in listed}
        assert tools == EXPECTED_TOOLS[name], f"{name}: {sorted(tools)}"
        for tool_name in ("search", "add"):
            schema = next(t for t in listed if t["name"] == tool_name)["inputSchema"]
            assert schema["properties"]["type"]["enum"] == KB_TYPES, (tool_name, schema)
        check_annotations(name, listed)

        # F1 (BL-701): a body sentence is reported at its file line, and that
        # very line of the file holds the snippet
        hits = c.call("search", {"query": "zebraquill sentinel"})["results"]
        assert [h["id"] for h in hits] == [KB_FIXTURE_ID], hits
        hit = hits[0]
        assert hit["path"] == f".opencode/knowledge/lesson/{KB_FIXTURE_ID}.md", hit
        assert hit["line"] == 12, hit
        assert {"status", "review_by", "overdue"} <= set(hit), hit   # BL-107
        assert hit["status"] == "active" and hit["overdue"] is False, hit
        assert hit["snippet"] in file_line(root, hit), (hit, file_line(root, hit))
        # F1 (BL-702): a title hit points at the title: line
        hits = c.call("search", {"query": "fixture entry"})["results"]
        assert [h["id"] for h in hits] == [KB_FIXTURE_ID], hits
        assert hits[0]["line"] == 4, hits
        # BL-107: inactive entries are hidden by default and shown on request
        assert c.call("search", {"query": "wumblecrow"})["results"] == [], "superseded entry is not hidden"
        hits = c.call("search", {"query": "wumblecrow", "include_inactive": True})["results"]
        assert [h["id"] for h in hits] == [KB_OLD_ID] and hits[0]["status"] == "superseded", hits
        # BL-108: get always resolves, with the lifecycle fields
        old = c.call("get", {"id": KB_OLD_ID})
        assert old["status"] == "superseded" and old["superseded_by"] == KB_FIXTURE_ID, old
        assert {"id", "kind", "status", "review_by", "verified", "superseded_by", "overdue",
                "usage", "files"} <= set(old), old

        entry = c.call("get", {"id": KB_FIXTURE_ID})
        assert entry["id"] == KB_FIXTURE_ID, entry
        assert {"id", "kind", "status", "review_by", "verified", "superseded_by", "overdue",
                "usage", "files"} <= set(entry), entry
        assert set(entry["files"]) == {f"lesson/{KB_FIXTURE_ID}.md"}, entry
        sim = c.call("similar", {"id": KB_FIXTURE_ID})
        assert sim["id"] == KB_FIXTURE_ID and isinstance(sim["similar"], list), sim
        assert all({"id", "similarity", "title", "status"} <= set(h)
                   for h in sim["similar"]), sim
        # BL-721/103: date and review_by are written; every entry carries status
        added = c.call("add", {"type": "lesson", "title": "smoke dated lesson",
                               "body": "Added with explicit dates.",
                               "date": "2026-02-03", "review_by": "2026-05-04"})
        assert added["created"] is True and added["id"], added
        assert all("status" in d for d in added["possible_duplicates"]), added
        fm = (root / added["path"]).read_text(encoding="utf-8")
        assert added["status"] == "active" and added["review_by"] == "2026-05-04", added
        assert "date: 2026-02-03\nstatus: active\nreview_by: 2026-05-04\n" in fm, fm
        fact = c.call("add", {"type": "fact", "title": "smoke default fact",
                              "body": "A fact gets its review date.", "date": "2026-12-21"})
        fm = (root / fact["path"]).read_text(encoding="utf-8")
        assert fact["status"] == "active" and fact["review_by"] == "2027-03-21", fact
        assert "date: 2026-12-21\nstatus: active\nreview_by: 2027-03-21\n" in fm, fm
        found = {h["id"] for h in c.call("search", {"query": "smoke dated lesson"})["results"]}
        assert added["id"] in found, (added, found)
        print(f"OK  {name}: handshake, {len(tools)} tools, annotations, record shapes, "
              f"all {len(tools)} tools exercised on the throwaway root")
    except Exception as e:
        failures.append(f"{name}: {type(e).__name__}: {e}")
        print(f"FAIL {name}: {e}")
    finally:
        if c is not None:
            c.close()


def check_tb(root: Path, failures):
    name = "ark_tb"
    c = None
    try:
        c = Client("mcp_ark_tb.py", root)
        init = c.rpc("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "smoke", "version": "0"}})
        assert init["result"]["protocolVersion"] == "2025-06-18", init
        assert init["result"]["serverInfo"] == {"name": name, "version": SERVER_VERSIONS[name]}, init
        listed = c.rpc("tools/list")["result"]["tools"]
        tools = {t["name"] for t in listed}
        assert tools == EXPECTED_TOOLS[name], f"{name}: {sorted(tools)}"
        check_annotations(name, listed)

        # F1 (BL-703): the card's USEME.md sentence is reported at its file line
        hits = c.call("search", {"query": "quokkafence"})["results"]
        assert [h["id"] for h in hits] == ["smoke-card"], hits
        hit = hits[0]
        assert hit["path"] == ".opencode/toolbox/smoke-card/USEME.md", hit
        assert hit["line"] == 9, hit
        assert hit["snippet"] in file_line(root, hit), (hit, file_line(root, hit))

        card = c.call("get", {"name": "smoke-card"})
        assert set(card["files"]) == {"smoke-card/USEME.md", "smoke-card/README.md"}, card
        fb = c.call("feedback", {"name": "smoke-card", "outcome": "ok"})
        assert fb["failures"] == 0, fb
        listing = c.call("list", {})
        assert "smoke-card" in {t["id"] for t in listing["tools"]}, listing
        reg = c.call("register", {"name": "smoke-probe", "purpose": "temporary smoke probe"})
        assert reg.get("registered") and reg.get("name") == "smoke-probe", reg
        hits = c.call("search", {"query": "temporary smoke probe"})["results"]
        assert "smoke-probe" in {h["id"] for h in hits}, hits
        rebuilt = c.call("rebuild", {})
        assert isinstance(rebuilt, dict) and "added" in rebuilt, rebuilt
        print(f"OK  {name}: handshake, {len(tools)} tools, annotations, record shapes, "
              f"all {len(tools)} tools exercised on the throwaway root")
    except Exception as e:
        failures.append(f"{name}: {type(e).__name__}: {e}")
        print(f"FAIL {name}: {e}")
    finally:
        if c is not None:
            c.close()


def main():
    failures = []
    with tempfile.TemporaryDirectory(prefix="ark-smoke-") as tmp:
        root = make_root(Path(tmp))
        check_kb(root, failures)
        check_tb(root, failures)
    if failures:
        print("\n".join(failures), file=sys.stderr)
        sys.exit(1)
    print("smoke: all green")


if __name__ == "__main__":
    main()
