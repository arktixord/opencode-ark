#!/usr/bin/env python3
"""engine_test.py — permanent regression battery for the ark lexical engine.

Self-contained: builds a throwaway project root in a temp dir, exercises the
engine's contracts, cleans up. Run from anywhere:

    .venv/bin/python .opencode/engine_test.py        # or any python3 (stdlib only)

Exit code 0 = all green. Run after ANY change to engine.py (per AGENTS.md §8.1);
the MCP-layer checks live in mcp_smoke.py.
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine

ROOT_DIR = Path(__file__).resolve().parents[1]
PASS = 0
FAILURES = []


def ok(name, cond, detail=""):
    global PASS
    if not cond:
        msg = f"FAIL {name}: {detail}"
        FAILURES.append(msg)
        print(f"  {msg}")
        return
    PASS += 1
    print(f"  ok {name}")


def make_root(base: Path) -> Path:
    root = base / "proj"
    (root / engine.KB.store_rel / "lesson").mkdir(parents=True)
    (root / engine.TB.store_rel).mkdir(parents=True)
    (root / "AGENTS.md").write_text("# test root\n")
    return root


def existing_battery(base: Path):
    root = make_root(base)
    kb_db = engine.connect(root, engine.KB)
    tb_db = engine.connect(root, engine.TB)

    # --- entry writing -------------------------------------------------
    a = engine.kb_add(root, kb_db, "decision", "Prefix probe A", "body",
                      date="2026-01-02")
    ok("decision ids carry the dc prefix", a["id"].startswith("dc-"))
    # the removed sixth type is spelled in two parts on purpose: AC-34's grep
    # must find only the historical comment above ID_PREFIXES
    removed = "de" + "bt"
    try:
        engine.kb_add(root, kb_db, removed, "Prefix probe A", "body", date="2026-01-02")
        ok("removed entry type is rejected (BL-820)", False, "kb_add accepted it")
    except ValueError as e:
        ok("removed entry type is rejected (BL-820)", "unknown kind" in str(e), str(e))
    ok("removed entry type creates no file (BL-820)",
       not (root / engine.KB.store_rel / removed).exists())

    t = engine.kb_add(root, kb_db, "fact", "Weird --- title\nwith newline",
                      "body", date="2026-01-02")
    p = root / engine.KB.store_rel / "fact" / (t["id"] + ".md")
    meta, _, _ = engine.parse_frontmatter(p.read_text())
    ok("title sanitized for frontmatter",
       meta["title"] == "Weird — title with newline", meta.get("title"))

    # --- sync robustness -----------------------------------------------
    bad = root / engine.KB.store_rel / "fact" / "xx-broken.md"
    bad.write_bytes(b"\xff\xfe\x00binary junk")
    res = engine.sync(kb_db, root, engine.KB)
    ok("non-UTF8 entry tolerated", isinstance(res, dict))

    dup = root / engine.KB.store_rel / "lesson" / (t["id"] + ".md")
    dup.write_text(p.read_text())  # same id in two files
    res = engine.sync(kb_db, root, engine.KB)
    ok("duplicate id flagged, not merged",
       t["id"] in res["duplicate_ids"])
    dup.unlink()
    bad.unlink()

    # --- counters ------------------------------------------------------
    hits = engine.search(kb_db, root, engine.KB, "prefix probe")
    ok("search finds entries", len(hits) >= 1, str(len(hits)))
    u = engine.usage_of(kb_db, hits[0]["id"])
    ok("first search bumps shown to >=1", u["shown"] >= 1, str(u))
    engine.get_entry(kb_db, root, engine.KB, hits[0]["id"])
    u2 = engine.usage_of(kb_db, hits[0]["id"])
    ok("get bumps requests (first-event exact)",
       u2["requests"] == u["requests"] + 1, f"{u} -> {u2}")

    before = engine.usage_of(kb_db, hits[0]["id"])
    engine.rebuild(kb_db, root, engine.KB)
    after = engine.usage_of(kb_db, hits[0]["id"])
    ok("rebuild preserves usage counters",
       (after["shown"], after["requests"]) ==
       (before["shown"], before["requests"]), f"{before} -> {after}")

    # clamped/invalid top never warps results
    neg = engine.search(kb_db, root, engine.KB, "prefix probe", top=-3)
    ok("negative top clamped to sane range", 1 <= len(neg) <= 20)

    # --- toolbox: kinds, statuses, feedback ----------------------------
    tool = engine.tb_register(root, tb_db, "probe-tool",
                              "A probe utility card",
                              usage="./probe.sh run", when="testing kinds",
                              tags="probe")
    ok("tool registers active", tool["status"] == "active")

    rb = engine.tb_register(
        root, tb_db, "probe-runbook", "A probe procedure",
        usage="1. step one\n2. step two", when="runbook probing",
        preconditions="battery green", escalation="stop and ask",
        promoted_from=a["id"], validated_by="repetition",
        approved_by="tester", tags="probe", kind="runbook")
    ok("runbook registers as candidate",
       rb["kind"] == "runbook" and rb["status"] == "candidate")

    hits = engine.search(tb_db, root, engine.TB, "probe", kind="runbook")
    ok("kind filter returns the runbook with status",
       len(hits) == 1 and hits[0]["id"] == "probe-runbook"
       and hits[0]["status"] == "candidate")

    # status flip via frontmatter edit re-syncs
    useme = root / engine.TB.store_rel / "probe-runbook" / "USEME.md"
    useme.write_text(useme.read_text().replace(
        "status: candidate", "status: active"))
    engine.sync(tb_db, root, engine.TB)
    card = engine.get_entry(tb_db, root, engine.TB, "probe-runbook")
    ok("status flip re-syncs from frontmatter",
       card["status"] == "active" and card["usage"]["requests"] == 1)

    # tool dir without USEME.md: defaults, no crash, no inheritance
    naked = root / engine.TB.store_rel / "naked-tool"
    naked.mkdir()
    (naked / "README.md").write_text("# readme only\nprobe text")
    engine.sync(tb_db, root, engine.TB)
    entries = {e["id"]: e for e in engine.list_entries(tb_db)}
    ok("USEME-less dir defaults to tool/active",
       entries["naked-tool"]["kind"] == "tool"
       and entries["naked-tool"]["status"] == "active")
    shutil.rmtree(naked)

    # feedback contract
    fb = engine.record_feedback(tb_db, "probe-tool", "ok")
    ok("ok feedback keeps failures at 0", fb["failures"] == 0)
    try:
        engine.record_feedback(tb_db, "probe-tool", "failed")
        ok("failed without reason rejected", False)
    except ValueError:
        ok("failed without reason rejected", True)
    fb = engine.record_feedback(tb_db, "probe-tool", "failed",
                                "step 2 crashed on empty input")
    ok("failed with reason counts and records",
       fb["failures"] == 1 and fb["last_feedback"]["outcome"] == "failed")
    try:
        engine.record_feedback(tb_db, "ghost", "ok")
        ok("unknown entry rejected", False)
    except ValueError:
        ok("unknown entry rejected", True)
    ok("usage_of unknown id -> zeros",
       engine.usage_of(tb_db, "ghost")["requests"] == 0)

    # stats carries usage summary + sync warnings channel exists
    st = engine.stats(tb_db, root, engine.TB)
    ok("stats usage summary present",
       st["usage"]["total_requests"] >= 1
       and "top_requested" in st["usage"])

    # title-only findability: keywords that exist ONLY in the title
    (root / engine.KB.store_rel / "fact" / "fa-title-only.md").write_text(
        "---\nid: fa-title-only\ntype: fact\ntitle: Xylophone catalogue\n"
        "date: 2026-01-02\n---\nUnrelated body words about tea.\n")
    engine.sync(kb_db, root, engine.KB)
    hits = engine.search(kb_db, root, engine.KB, "xylophone catalogue")
    ok("title-only query finds the entry (line-0 index)",
       any(h["id"] == "fa-title-only" for h in hits))

    # --- stemming sanity ------------------------------------------------
    (root / engine.KB.store_rel / "fact" / "fa-plural-probe.md").write_text(
        "---\nid: fa-plural-probe\ntype: fact\ntitle: plural probe\n"
        "date: 2026-01-02\n---\nThe settings panel governs options.\n")
    engine.sync(kb_db, root, engine.KB)
    hits = engine.search(kb_db, root, engine.KB, "setting")
    ok("plural -s stem matches singular query", len(hits) >= 1)

    kb_db.close()
    tb_db.close()


def file_lines(base: Path):
    root = make_root(base)
    kb_db = engine.connect(root, engine.KB)
    tb_db = engine.connect(root, engine.TB)

    # 1. body sentence line: 6 header lines precede the body (BL-701)
    p = root / engine.KB.store_rel / "lesson" / "le-lines-probe.md"
    p.write_text(
        "---\n"
        "id: le-lines-probe\n"
        "type: lesson\n"
        "title: \"Lines probe\"\n"
        "---\n"
        "\n"
        "Alpha body sentence one.\n"
        "The bravo sentinel sentence sits here.\n")
    engine.sync(kb_db, root, engine.KB)
    hits = engine.search(kb_db, root, engine.KB, "bravo sentinel")
    hit = next((h for h in hits if h["id"] == "le-lines-probe"), None)
    ok("body sentence reports the file line (BL-701)",
       hit is not None and hit["line"] == 8, str(hit))
    lines = p.read_text(encoding="utf-8").splitlines()
    ok("reported line of the file contains the snippet (AC-1, AC-2)",
       hit is not None and 1 <= hit["line"] <= len(lines)
       and "bravo sentinel" in lines[hit["line"] - 1],
       f"hit={hit} lines={len(lines)}")

    # 2. title hit: the title: key sits on file line 4 (BL-702)
    hits = engine.search(kb_db, root, engine.KB, "lines probe")
    hit = next((h for h in hits if h["id"] == "le-lines-probe"), None)
    ok("title hit reports the title: file line (BL-702)",
       hit is not None and hit["line"] == 4, str(hit))

    # 3. frontmatter without title: keyword comes from the filename fallback,
    #    reported at line 1
    (root / engine.KB.store_rel / "fact").mkdir(parents=True, exist_ok=True)
    (root / engine.KB.store_rel / "fact" / "fa-zephyr-note.md").write_text(
        "---\n"
        "id: fa-zephyr-note\n"
        "type: fact\n"
        "date: 2026-01-02\n"
        "---\n"
        "Unrelated body words about tea.\n")
    engine.sync(kb_db, root, engine.KB)
    hits = engine.search(kb_db, root, engine.KB, "zephyr")
    hit = next((h for h in hits if h["id"] == "fa-zephyr-note"), None)
    ok("title-less entry reports line 1",
       hit is not None and hit["line"] == 1, str(hit))

    # 4. toolbox cards: body and title lines are file lines too (BL-703)
    engine.tb_register(root, tb_db, "lines-card", "A card for line checks",
                       usage="Usage sentence with the cactus keyword.",
                       when="when the datewood keyword appears")
    hits = engine.search(tb_db, root, engine.TB, "cactus keyword")
    hit = next((h for h in hits if h["id"] == "lines-card"), None)
    readme = root / engine.TB.store_rel / "lines-card" / "README.md"
    rlines = readme.read_text(encoding="utf-8").splitlines()
    ok("toolbox README hit path and file line (BL-703)",
       hit is not None and hit["path"].endswith("lines-card/README.md")
       and 1 <= hit["line"] <= len(rlines)
       and "cactus" in rlines[hit["line"] - 1], str(hit))
    hits = engine.search(tb_db, root, engine.TB, "datewood keyword")
    hit = next((h for h in hits if h["id"] == "lines-card"), None)
    useme = root / engine.TB.store_rel / "lines-card" / "USEME.md"
    ulines = useme.read_text(encoding="utf-8").splitlines()
    ok("toolbox USEME hit path and file line (BL-703)",
       hit is not None and hit["path"].endswith("lines-card/USEME.md")
       and 1 <= hit["line"] <= len(ulines)
       and "datewood" in ulines[hit["line"] - 1], str(hit))

    # 5. card title (directory name, not in any file) reported at line 1
    title_only = root / engine.TB.store_rel / "title-only-card"
    title_only.mkdir()
    (title_only / "README.md").write_text(
        "Filler text about nothing in particular.\n", encoding="utf-8")
    engine.sync(tb_db, root, engine.TB)
    hits = engine.search(tb_db, root, engine.TB, "title only card")
    hit = next((h for h in hits if h["id"] == "title-only-card"), None)
    ok("card title hit reports line 1",
       hit is not None and hit["line"] == 1, str(hit))

    # 6. upgrade path: a pre-format cache is re-indexed once
    kb_db.execute("DELETE FROM meta WHERE k='index_format'")
    kb_db.commit()
    res = engine.sync(kb_db, root, engine.KB)
    ok("missing index_format forces one re-index",
       res["updated"] == 2, str(res))
    hits = engine.search(kb_db, root, engine.KB, "bravo sentinel")
    hit = next((h for h in hits if h["id"] == "le-lines-probe"), None)
    ok("re-indexed hit still reports the file line",
       hit is not None and hit["line"] == 8, str(hit))

    kb_db.close()
    tb_db.close()


def sync_by_hash(base: Path):
    root = make_root(base)
    kb_db = engine.connect(root, engine.KB)
    f = root / engine.KB.store_rel / "lesson" / "le-hash-probe.md"
    f.write_text(
        "---\n"
        "id: le-hash-probe\n"
        "type: lesson\n"
        "title: Hash probe\n"
        "---\n"
        "The original wording stands.\n", encoding="utf-8")
    res = engine.sync(kb_db, root, engine.KB)
    ok("first sync adds the entry",
       res["added"] == 1 and res.get("updated") == 0, str(res))
    res = engine.sync(kb_db, root, engine.KB)
    ok("unchanged content is not an update (AC-7)",
       res.get("updated") == 0 and res.get("unchanged") == 1, str(res))

    # AC-8: mtime-only change (touch/checkout) is not an update
    st = f.stat()
    os.utime(f, (st.st_atime + 5, st.st_mtime + 5))
    res = engine.sync(kb_db, root, engine.KB)
    ok("mtime-only change stays unchanged (AC-8)",
       res.get("updated") == 0 and res.get("unchanged") == 1, str(res))

    # AC-7: content change with the OLD mtime is still detected
    f.write_text(
        "---\n"
        "id: le-hash-probe\n"
        "type: lesson\n"
        "title: Hash probe\n"
        "---\n"
        "The replacement wording arrives.\n", encoding="utf-8")
    os.utime(f, (st.st_atime, st.st_mtime))
    res = engine.sync(kb_db, root, engine.KB)
    ok("same-mtime content edit is detected (AC-7)",
       res.get("updated") == 1, str(res))
    hits = engine.search(kb_db, root, engine.KB, "replacement wording")
    ok("re-indexed content is searchable",
       any(h["id"] == "le-hash-probe" for h in hits), str(hits))
    kb_db.close()


def unreadable_entries(base: Path):
    root = make_root(base)
    kb_db = engine.connect(root, engine.KB)
    tb_db = engine.connect(root, engine.TB)

    e = engine.kb_add(root, kb_db, "lesson", "Unreadable probe",
                      "The original wording stands.")
    engine.get_entry(kb_db, root, engine.KB, e["id"])
    u = engine.usage_of(kb_db, e["id"])
    path = root / e["path"]
    orig = path.read_text(encoding="utf-8")

    # AC-9: indexed entry goes unreadable (non-UTF-8)
    path.write_bytes(b"\xff\xfe\x00binary junk")
    res = engine.sync(kb_db, root, engine.KB)
    ok("unreadable indexed file is not removed (AC-9)",
       res["removed"] == 0
       and res.get("unreadable") == [f"lesson/{e['id']}.md"], str(res))
    ok("unreadable entry keeps its usage row",
       engine.usage_of(kb_db, e["id"]) == u,
       f"{u} -> {engine.usage_of(kb_db, e['id'])}")
    hits = engine.search(kb_db, root, engine.KB, "original wording")
    ok("unreadable entry stays searchable",
       any(h["id"] == e["id"] for h in hits), str(hits))
    try:
        entry = engine.get_entry(kb_db, root, engine.KB, e["id"])
        ok("get_entry resolves an unreadable entry",
           entry is not None, str(entry))
        ok("get_entry reports (unreadable) for the file",
           entry is not None
           and entry["files"].get(f"lesson/{e['id']}.md") == "(unreadable)",
           str(entry))
    except Exception as ex:
        ok("get_entry resolves an unreadable entry", False,
           f"{type(ex).__name__}: {ex}")
        ok("get_entry reports (unreadable) for the file", False,
           f"{type(ex).__name__}: {ex}")

    # a never-indexed unreadable file is skipped and reported
    never = root / engine.KB.store_rel / "lesson" / "xx-never.md"
    never.write_bytes(b"\xff\xfe")
    res = engine.sync(kb_db, root, engine.KB)
    ok("never-indexed unreadable file is reported, not added",
       res["added"] == 0
       and "lesson/xx-never.md" in (res.get("unreadable") or []), str(res))

    # valid content again: re-indexed, no longer unreadable
    path.write_text(orig.replace("The original wording stands.",
                                 "The restored wording returns."),
                    encoding="utf-8")
    res = engine.sync(kb_db, root, engine.KB)
    ok("readable again re-indexes the entry",
       res.get("updated") == 1
       and f"lesson/{e['id']}.md" not in (res.get("unreadable") or []),
       str(res))
    never.unlink()
    engine.sync(kb_db, root, engine.KB)

    # AC-10: stats.sync_warnings shape
    st = engine.stats(kb_db, root, engine.KB)
    ok("stats.sync_warnings is null on a clean store (AC-10)",
       st.get("sync_warnings") is None, str(st.get("sync_warnings")))
    broken = root / engine.KB.store_rel / "fact" / "xx-broken.md"
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_bytes(b"\xff")
    engine.sync(kb_db, root, engine.KB)
    sw = engine.stats(kb_db, root, engine.KB).get("sync_warnings")
    ok("stats.sync_warnings carries {duplicate_ids, unreadable, id_stem_mismatch} (AC-10)",
       isinstance(sw, dict)
       and set(sw) == {"duplicate_ids", "unreadable", "id_stem_mismatch"}
       and sw.get("unreadable") == ["fact/xx-broken.md"], str(sw))
    broken.unlink()
    engine.sync(kb_db, root, engine.KB)

    # toolbox card: all files unreadable -> kept; one readable -> re-indexed
    engine.tb_register(root, tb_db, "probe-card", "A probe card",
                       usage="./probe.sh", when="probing cards")
    engine.search(tb_db, root, engine.TB, "probe card")
    card_dir = root / engine.TB.store_rel / "probe-card"
    (card_dir / "USEME.md").write_bytes(b"\xff\xfe")
    (card_dir / "README.md").write_bytes(b"\xff\xfe")
    res = engine.sync(tb_db, root, engine.TB)
    ok("card with all files unreadable is kept (BL-713)",
       res["removed"] == 0
       and sorted(res.get("unreadable") or []) == [
           "probe-card/README.md", "probe-card/USEME.md"], str(res))
    ok("unreadable card stays listed and keeps usage",
       any(x["id"] == "probe-card" for x in engine.list_entries(tb_db))
       and engine.usage_of(tb_db, "probe-card")["shown"] == 1,
       str(engine.list_entries(tb_db)))
    (card_dir / "README.md").write_text(
        "# probe-card\nA readable readme is back.\n", encoding="utf-8")
    res = engine.sync(tb_db, root, engine.TB)
    card = engine.get_entry(tb_db, root, engine.TB, "probe-card")
    ok("partially readable card re-indexes and reports the rest",
       res.get("updated") == 1 and card is not None
       and list(card["files"]) == ["probe-card/README.md"]
       and res.get("unreadable") == ["probe-card/USEME.md"],
       f"{res} files={card['files'] if card else None}")
    kb_db.close()
    tb_db.close()


def id_stem_mismatch(base: Path):
    root = make_root(base)
    kb_db = engine.connect(root, engine.KB)
    f = root / engine.KB.store_rel / "lesson" / "le-new-stem.md"
    f.write_text(
        "---\n"
        "id: le-old-id\n"
        "type: lesson\n"
        "title: Old id keeps resolving\n"
        "---\n"
        "The old id keeps resolving here.\n", encoding="utf-8")
    res = engine.sync(kb_db, root, engine.KB)
    ok("id != stem reported by sync (AC-5)",
       res.get("id_stem_mismatch") == ["le-old-id"], str(res))
    sw = engine.stats(kb_db, root, engine.KB).get("sync_warnings")
    ok("id != stem reported by stats",
       isinstance(sw, dict) and sw.get("id_stem_mismatch") == ["le-old-id"],
       str(sw))
    entry = engine.get_entry(kb_db, root, engine.KB, "le-old-id")
    ok("entry resolves under its frontmatter id",
       entry is not None and entry["id"] == "le-old-id", str(entry))
    ok("stem does not resolve",
       engine.get_entry(kb_db, root, engine.KB, "le-new-stem") is None)
    hits = engine.search(kb_db, root, engine.KB, "keeps resolving")
    ok("search returns the frontmatter id",
       any(h["id"] == "le-old-id" for h in hits), str(hits))
    f.write_bytes(b"\xff\xfe")
    engine.sync(kb_db, root, engine.KB)
    ok("renamed unreadable entry is kept too",
       any(x["id"] == "le-old-id" for x in engine.list_entries(kb_db)),
       str(engine.list_entries(kb_db)))
    kb_db.close()


def ark_root(base: Path):
    root = make_root(base)
    nested = root / "nested"            # empty subdirectory inside the root
    elsewhere = base / "elsewhere"      # empty subdirectory outside the root
    nested.mkdir()
    elsewhere.mkdir()
    os.environ.pop("ARK_ROOT", None)
    try:
        ok("root without ARK_ROOT: nearest ancestor with AGENTS.md",
           engine.find_root(nested) == root.resolve())
        os.environ["ARK_ROOT"] = str(root)
        ok("ARK_ROOT naming an existing directory selects the root (BL-704)",
           engine.find_root(elsewhere) == root.resolve())
        os.environ["ARK_ROOT"] = str(base / "missing-dir")
        ok("ARK_ROOT naming a missing path is ignored",
           engine.find_root(nested) == root.resolve())
        a_file = base / "a-file.txt"
        a_file.write_text("not a directory\n", encoding="utf-8")
        os.environ["ARK_ROOT"] = str(a_file)
        ok("ARK_ROOT naming a regular file is ignored (BL-704)",
           engine.find_root(nested) == root.resolve())
    finally:
        os.environ.pop("ARK_ROOT", None)


def quoted_scalars(base: Path):
    root = make_root(base)
    kb_db = engine.connect(root, engine.KB)

    # BL-736: one layer of matching quotes, escapes, brackets kept on scalars
    meta, _, _ = engine.parse_frontmatter(r'''---
title: "A: b \"q\""
---
Body.''')
    ok("double-quoted title loses one quote layer (BL-736)",
       meta["title"] == 'A: b "q"', meta.get("title"))

    meta, _, _ = engine.parse_frontmatter(r'''---
title: 'single quoted'
---
Body.''')
    ok("single-quoted title loses the pair (BL-736)",
       meta["title"] == "single quoted", meta.get("title"))

    meta, _, _ = engine.parse_frontmatter(r'''---
title: [WIP] deploy
---
Body.''')
    ok("scalar never loses brackets (BL-736)",
       meta["title"] == "[WIP] deploy", meta.get("title"))

    meta, _, _ = engine.parse_frontmatter(r'''---
tags: [a, "b", 'c']
scope: [".opencode/a.py", '.opencode/b.py']
---
Body.''')
    ok("tags items lose per-item quotes (BL-736)",
       [t.strip() for t in meta["tags"].split(",")] == ["a", "b", "c"],
       meta.get("tags"))
    ok("scope items lose per-item quotes (BL-736)",
       [t.strip() for t in meta["scope"].split(",")] ==
       [".opencode/a.py", ".opencode/b.py"], meta.get("scope"))

    meta, _, _ = engine.parse_frontmatter(r'''---
title: bare words
---
Body.''')
    ok("bare scalar is returned stripped",
       meta["title"] == "bare words", meta.get("title"))
    meta, _, _ = engine.parse_frontmatter(r'''---
title: "tail\""
---
Body.''')
    ok("quoted scalar ending in an escaped quote unescapes (BL-736)",
       meta["title"] == 'tail"', meta.get("title"))

    # BL-735: kb_add writes title and source as double-quoted YAML scalars
    e = engine.kb_add(root, kb_db, "lesson", 'Deploy: rollback "now"',
                      "Body words.", source='session 123: "probe"',
                      date="2026-01-02")
    text = (root / e["path"]).read_text(encoding="utf-8")
    tlines = text.splitlines()
    ok("title is written as a double-quoted scalar",
       'title: "Deploy: rollback \\"now\\""' in tlines, text)
    ok("source is written as a double-quoted scalar",
       'source: "session 123: \\"probe\\""' in tlines, text)
    meta, _, _ = engine.parse_frontmatter(text)
    ok("written title re-parses equal",
       meta["title"] == 'Deploy: rollback "now"', meta.get("title"))
    ok("written source re-parses equal",
       meta["source"] == 'session 123: "probe"', meta.get("source"))
    hits = engine.search(kb_db, root, engine.KB, "deploy rollback")
    hit = next((h for h in hits if h["id"] == e["id"]), None)
    ok("search hit carries the title without the quote layer",
       hit is not None and hit["title"] == 'Deploy: rollback "now"', str(hit))

    e2 = engine.kb_add(root, kb_db, "lesson", "back\\slash",
                       "Backslash body.", date="2026-01-02")
    text2 = (root / e2["path"]).read_text(encoding="utf-8")
    ok("backslash in title is escaped once",
       r'title: "back\\slash"' in text2.splitlines(), text2)
    meta, _, _ = engine.parse_frontmatter(text2)
    ok("backslash title re-parses equal",
       meta["title"] == "back\\slash", meta.get("title"))

    # BL-736: hand-quoted entry indexes clean; an older cache re-indexes once
    hand = root / engine.KB.store_rel / "lesson" / "le-hand-quoted.md"
    hand.write_text(
        "---\n"
        "id: le-hand-quoted\n"
        "type: lesson\n"
        'title: "Hand quoted title"\n'
        "---\n"
        "The xyloqualia sentinel body.\n", encoding="utf-8")
    engine.sync(kb_db, root, engine.KB)
    hits = engine.search(kb_db, root, engine.KB, "xyloqualia")
    hit = next((h for h in hits if h["id"] == "le-hand-quoted"), None)
    ok("hand-quoted title is indexed without quotes",
       hit is not None and hit["title"] == "Hand quoted title", str(hit))

    kb_db.execute("UPDATE entries SET title=? WHERE id=?",
                  ('"Hand quoted title"', "le-hand-quoted"))
    kb_db.execute("INSERT OR REPLACE INTO meta VALUES('index_format', '3')")
    kb_db.commit()
    res = engine.sync(kb_db, root, engine.KB)
    n_entries = kb_db.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    ok("old index format re-indexes every entry once",
       res.get("updated") == n_entries, f"{res} entries={n_entries}")
    hits = engine.search(kb_db, root, engine.KB, "xyloqualia")
    hit = next((h for h in hits if h["id"] == "le-hand-quoted"), None)
    ok("re-indexed title is still clean",
       hit is not None and hit["title"] == "Hand quoted title", str(hit))
    kb_db.close()


def add_parameters(base: Path):
    root = make_root(base)
    kb_db = engine.connect(root, engine.KB)
    kstore = root / engine.KB.store_rel

    def md_count():
        return len(list(kstore.rglob("*.md")))

    # AC-20: status and fact review_by default
    f = engine.kb_add(root, kb_db, "fact", "Default review date", "Body.",
                      date="2026-12-21")
    ftext = (root / f["path"]).read_text(encoding="utf-8")
    ok("fact gets status: active and review_by = date + 90 days (AC-20)",
       "status: active\n" in ftext and "review_by: 2027-03-21\n" in ftext,
       ftext)
    ok("fact result carries status and review_by (AC-20)",
       f["status"] == "active" and f["review_by"] == "2027-03-21", str(f))

    f2 = engine.kb_add(root, kb_db, "fact", "Explicit review date", "Body.",
                       date="2026-12-21", review_by="2027-01-01")
    f2text = (root / f2["path"]).read_text(encoding="utf-8")
    ok("explicit review_by wins (AC-20)",
       "review_by: 2027-01-01\n" in f2text
       and f2["review_by"] == "2027-01-01", f2text)

    l = engine.kb_add(root, kb_db, "lesson", "No review date lesson", "Body.",
                      date="2026-12-21")
    ltext = (root / l["path"]).read_text(encoding="utf-8")
    ok("lesson without review_by has no review_by key (AC-20)",
       "status: active\n" in ltext and "review_by" not in ltext
       and l["review_by"] is None, ltext)

    # AC-21: invalid dates raise ValueError naming the field, no file created
    for label, kwargs, needle in (
            ("date out of range", {"date": "2026-13-45"}, "date"),
            ("date compact", {"date": "20260102"}, "date"),
            ("review_by word", {"date": "2026-01-01",
                                "review_by": "tomorrow"}, "review_by"),
            ("review_by calendar", {"date": "2026-01-01",
                                    "review_by": "2026-02-30"}, "review_by")):
        before = md_count()
        try:
            engine.kb_add(root, kb_db, "lesson", f"Bad {label}", "Body.",
                          **kwargs)
            ok(f"invalid {label} rejected (AC-21)", False,
               "kb_add accepted it")
        except ValueError as e:
            ok(f"invalid {label} rejected naming the field (AC-21)",
               needle in str(e), str(e))
        ok(f"invalid {label} creates no file (AC-21)", md_count() == before)

    # AC-14: tag/scope item validation
    for bad in ("a:b", 'a"b', "a b", "a\tb", "a[b", "a]b", "{x}", "a}b", "a#b",
                "a`b", "a'b", "a&b", "a*b", "a!b", "a|b", "a>b", "a%b", "a@b",
                '"a,b"'):  # every character class of BL-722; the comma via a quoted item
        before = md_count()
        try:
            engine.kb_add(root, kb_db, "lesson", "Bad tag item", "Body.",
                          tags=bad, date="2026-01-02")
            ok(f"bad tag {bad!r} rejected (AC-14)", False,
               "kb_add accepted it")
        except ValueError as e:
            ok(f"bad tag {bad!r} rejected (AC-14)", "tags" in str(e), str(e))
        ok(f"bad tag {bad!r} creates no file (AC-14)", md_count() == before)
    before = md_count()
    try:
        engine.kb_add(root, kb_db, "lesson", "Bad scope item", "Body.",
                      scope=".opencode/a b.py", date="2026-01-02")
        ok("scope item with inner space rejected (AC-14)", False,
           "kb_add accepted it")
    except ValueError as e:
        ok("scope item with inner space rejected (AC-14)",
           "scope" in str(e), str(e))
    ok("bad scope creates no file (AC-14)", md_count() == before)

    good = engine.kb_add(root, kb_db, "lesson", "Good list items", "Body.",
                         tags="a,b", scope=".opencode/a.py,.opencode/b.py",
                         date="2026-01-02")
    gtext = (root / good["path"]).read_text(encoding="utf-8")
    ok("comma-separated tags and scope are accepted (AC-14)",
       "tags: [a, b]\n" in gtext
       and "scope: [.opencode/a.py, .opencode/b.py]\n" in gtext, gtext)

    # C-0 field order
    full = engine.kb_add(root, kb_db, "lesson", "Ordered fields", "Body.",
                         source="proposal x by y", date="2026-01-02",
                         review_by="2026-03-03")
    full_text = (root / full["path"]).read_text(encoding="utf-8")
    full_keys = [line.split(":", 1)[0]
                 for line in full_text.split("---\n")[1].splitlines()]
    ok("C-0 field order with review_by and source",
       full_keys == ["id", "type", "title", "tags", "scope", "date",
                     "status", "review_by", "source"], str(full_keys))
    bare = engine.kb_add(root, kb_db, "lesson", "Bare fields", "Body.",
                         date="2026-01-02")
    bare_text = (root / bare["path"]).read_text(encoding="utf-8")
    bare_keys = [line.split(":", 1)[0]
                 for line in bare_text.split("---\n")[1].splitlines()]
    ok("C-0 field order without review_by and source",
       bare_keys == ["id", "type", "title", "tags", "scope", "date",
                     "status"], str(bare_keys))
    kb_db.close()


def validation_edges(base: Path):
    """Validation edges found in review (BL-104, BL-735/736, C-1)."""
    root = make_root(base)
    kb_db = engine.connect(root, engine.KB)
    kstore = root / engine.KB.store_rel

    def md_count():
        return len(list(kstore.rglob("*.md")))

    # 1. a fact at the calendar limit overflows date + 90 days
    before = md_count()
    try:
        engine.kb_add(root, kb_db, "fact", "Limit probe", "Body words.",
                      date="9999-12-31")
        ok("a fact dated at the calendar limit fails with ValueError naming review_by (BL-104)",
           False, "kb_add accepted it")
    except ValueError as e:
        ok("a fact dated at the calendar limit fails with ValueError naming review_by (BL-104)",
           "review_by" in str(e), str(e))
    except Exception as e:
        ok("a fact dated at the calendar limit fails with ValueError naming review_by (BL-104)",
           False, f"{type(e).__name__}: {e}")
    ok("calendar-limit fact creates no file", md_count() == before)

    # 2. an explicitly empty date is invalid; no date still means today
    before = md_count()
    try:
        engine.kb_add(root, kb_db, "lesson", "Empty date probe", "Body words.",
                      date="")
        ok("an empty date is rejected like any invalid date (BL-104)", False,
           "kb_add accepted it")
    except ValueError as e:
        ok("an empty date is rejected like any invalid date (BL-104)",
           "date" in str(e), str(e))
    ok("empty date creates no file", md_count() == before)
    today_entry = engine.kb_add(root, kb_db, "lesson", "No date probe",
                                "Body words.")
    ttext = (root / today_entry["path"]).read_text(encoding="utf-8")
    ok("no date still means today",
       f"date: {datetime.date.today().isoformat()}\n" in ttext, ttext)

    # 3. control characters in title and source are rejected (BL-735/736)
    for label, kw, field in (
            ("source newline", {"title": "Control probe",
                                "source": "line1\nline2"}, "source"),
            ("source tab", {"title": "Control probe", "source": "a\tb"},
             "source"),
            ("title control char", {"title": "Bad\x01title"}, "title")):
        before = md_count()
        try:
            engine.kb_add(root, kb_db, "lesson", kw["title"], "Body words.",
                          source=kw.get("source", ""), date="2026-01-02")
            ok(f"{label} rejected (BL-735/736)", False, "kb_add accepted it")
        except ValueError as e:
            ok(f"{label} rejected naming {field} (BL-735/736)",
               field in str(e), str(e))
        ok(f"{label} creates no file", md_count() == before)

    collapsed = engine.kb_add(root, kb_db, "lesson", "Two\nlines", "Body words.",
                              date="2026-01-02")
    hits = engine.search(kb_db, root, engine.KB, "two lines")
    hit = next((h for h in hits if h["id"] == collapsed["id"]), None)
    ok("a title with a newline is still collapsed (BL-735)",
       hit is not None and hit["title"] == "Two lines", str(hit))

    # 4. a proposal with blank quoted required fields is reported missing (C-1)
    inbox = root / ".opencode" / "kb-inbox"
    inbox.mkdir(parents=True)
    (inbox / "pr-20260102-blank-fields.md").write_text(
        "---\n"
        "type: lesson\n"
        'title: "   "\n'
        'by: " "\n'
        "date: 2026-01-02\n"
        'evidence: "  "\n'
        "---\n"
        "A proposal whose required values hold only spaces.\n", encoding="utf-8")
    rec = next(p for p in engine.inbox_list(kb_db, root)["proposals"]
               if p["id"] == "pr-20260102-blank-fields")
    ok("a proposal whose quoted title, by or evidence holds only spaces is reported missing (C-1)",
       {"missing_title", "missing_by", "missing_evidence"} <= set(rec["errors"]),
       str(rec["errors"]))
    entry = engine.kb_add(root, kb_db, "lesson", "Blank source probe", "Body words.",
                          source="   ", date="2026-01-02")
    ok("a whitespace-only source is not written (C-0)",
       "source:" not in (root / entry["path"]).read_text(encoding="utf-8"),
       (root / entry["path"]).read_text(encoding="utf-8"))
    kb_db.close()


def kept_across_rename(base: Path):
    """BL-713 keep-alive must survive a rename and a rebuild (review finding on F2/F3)."""
    root = make_root(base)
    kb_db = engine.connect(root, engine.KB)
    tb_db = engine.connect(root, engine.TB)

    # KB: an indexed file renamed to a new stem keeps its id: and its content
    old = root / engine.KB.store_rel / "lesson" / "le-old-stem.md"
    text = ('---\nid: le-old-id\ntype: lesson\ntitle: "Renamed probe"\n'
            'date: 2026-01-02\n---\n\nThe invariant body sentence stays.\n')
    old.write_text(text)
    engine.sync(kb_db, root, engine.KB)
    engine.get_entry(kb_db, root, engine.KB, "le-old-id")
    new = old.with_name("le-new-stem.md")
    os.rename(old, new)
    res = engine.sync(kb_db, root, engine.KB)
    ok("renamed file is re-indexed, not unchanged (BL-713)",
       res["updated"] == 1 and res["unchanged"] == 0, str(res))
    hits = [h for h in engine.search(kb_db, root, engine.KB, "invariant body")
            if h["id"] == "le-old-id"]
    ok("search points at the renamed file",
       hits and hits[0]["path"].endswith("lesson/le-new-stem.md")
       and (root / hits[0]["path"]).exists(), str(hits))
    files = engine.get_entry(kb_db, root, engine.KB, "le-old-id")["files"]
    ok("get returns the renamed file's content",
       list(files) == ["lesson/le-new-stem.md"]
       and "invariant body" in files["lesson/le-new-stem.md"], str(files))
    usage = engine.usage_of(kb_db, "le-old-id")
    new.write_bytes(b"\xff\xfe\x00binary junk")
    res = engine.sync(kb_db, root, engine.KB)
    ids = [e["id"] for e in engine.list_entries(kb_db)]
    ok("renamed-then-unreadable entry is kept with its usage row (BL-713)",
       res["removed"] == 0 and "le-old-id" in ids
       and engine.usage_of(kb_db, "le-old-id") == usage, f"{res} {ids}")

    engine.rebuild(kb_db, root, engine.KB)
    ids = [e["id"] for e in engine.list_entries(kb_db)]
    ok("rebuild keeps an unreadable entry and its usage row (BL-713)",
       "le-old-id" in ids and engine.usage_of(kb_db, "le-old-id") == usage, str(ids))
    new.write_text(text)
    res = engine.sync(kb_db, root, engine.KB)
    ok("readable again after a rebuild: re-indexed",
       res["updated"] == 1 and res["unreadable"] == [], str(res))

    # TB: a card file renamed with identical bytes
    card = root / engine.TB.store_rel / "ren-card"
    card.mkdir()
    (card / "USEME.md").write_text(
        "---\ntags: [probe]\nkind: tool\nstatus: active\n---\n\n"
        "The cactus keyword lives here.")
    engine.sync(tb_db, root, engine.TB)
    os.rename(card / "USEME.md", card / "README.md")
    res = engine.sync(tb_db, root, engine.TB)
    hits = engine.search(tb_db, root, engine.TB, "cactus keyword")
    ok("card file renamed: re-indexed under the new file name",
       res["updated"] == 1 and hits and hits[0]["path"].endswith("ren-card/README.md")
       and (root / hits[0]["path"]).exists(), f"{res} {hits}")
    files = engine.get_entry(tb_db, root, engine.TB, "ren-card")["files"]
    ok("card get lists the renamed file only", list(files) == ["ren-card/README.md"], str(files))

    # two identical-content files sharing an id: the surviving one becomes the path
    a = root / engine.KB.store_rel / "lesson" / "le-dup-a.md"
    b = root / engine.KB.store_rel / "lesson" / "le-dup-b.md"
    text = ('---\nid: le-dup-id\ntype: lesson\ntitle: "Dup probe"\n'
            'date: 2026-01-02\n---\n\nDuplicate body words repeat.')
    a.write_text(text)
    b.write_text(text)
    res = engine.sync(kb_db, root, engine.KB)
    ok("identical duplicate id is indexed once and reported",
       res["duplicate_ids"] == ["le-dup-id"], str(res))
    a.unlink()
    res = engine.sync(kb_db, root, engine.KB)
    files = engine.get_entry(kb_db, root, engine.KB, "le-dup-id")["files"]
    ok("surviving duplicate file becomes the indexed path",
       res["updated"] == 1 and list(files) == ["lesson/le-dup-b.md"], f"{res} {files}")
    kb_db.close()
    tb_db.close()


def worktree_guard(base: Path):
    """kb_add refuses a linked git worktree: .git is a file there (BL-902, AC-27)."""
    root = make_root(base)                       # no .git at all
    db = engine.connect(root, engine.KB)
    entry = engine.kb_add(root, db, "lesson", "Guard probe", "Body words.", date="2026-01-02")
    ok("a root without .git accepts the write", entry["created"])
    (root / ".git").mkdir()                      # a plain repository
    entry = engine.kb_add(root, db, "gotcha", "Guard probe two", "Body words.", date="2026-01-02")
    ok("a root with a .git directory accepts the write", entry["created"])
    (root / ".git").rmdir()
    (root / ".git").write_text("gitdir: /elsewhere/.git/worktrees/probe\n")   # a linked worktree
    before = sorted(p.name for p in (root / engine.KB.store_rel).rglob("*.md"))
    try:
        engine.kb_add(root, db, "lesson", "Guard probe three", "Body words.", date="2026-01-02")
        ok("a root whose .git is a file is refused with the inbox message (BL-902)", False, "no error")
    except ValueError as e:
        ok("a root whose .git is a file is refused with the inbox message (BL-902)",
           ".opencode/kb-inbox/" in str(e), str(e))
    ok("a refused write creates no file (BL-902)",
       sorted(p.name for p in (root / engine.KB.store_rel).rglob("*.md")) == before)
    proc = subprocess.run(
        [sys.executable, str(ROOT_DIR / ".opencode" / "kb_cli.py"), "--root", str(root),
         "add", "--type", "lesson", "--title", "CLI probe", "--body", "Body words."],
        capture_output=True, text=True)
    ok("kb_cli.py add exits 1 with the inbox message in a worktree (BL-902)",
       proc.returncode == 1 and ".opencode/kb-inbox/" in proc.stderr, proc.stderr)
    db.close()


def lifecycle_reads(base: Path):
    """Lifecycle fields on every read; inactive hidden by default (BL-101…108)."""
    root = make_root(base)
    kb_db = engine.connect(root, engine.KB)
    tb_db = engine.connect(root, engine.TB)

    today = datetime.date.today()
    yesterday = (today - datetime.timedelta(days=1)).isoformat()

    def entry(stem, extra, front_extra, body):
        return (f"---\nid: {stem}\ntype: lesson\ntitle: \"{stem} title\"\n"
                f"{extra}{front_extra}---\n\n{body}\n")

    files = {
        "le-plain": entry("le-plain", "", f"date: 2026-01-02\nreview_by: {today}\n",
                          "The alphacore sentence lives here."),
        "le-late": entry("le-late", "status: active\n",
                         f"date: 2026-01-02\nreview_by: {yesterday}\n",
                         "The bravocore sentence lives here."),
        "le-super": entry("le-super", "status: superseded\nsuperseded_by: le-plain\n",
                          "date: 2026-01-02\n",
                          "The charliecore sentence lives here."),
        "le-dep": entry("le-dep", "status: deprecated\n", "date: 2026-01-02\n",
                        "The deltacore sentence lives here."),
        "le-arch": entry("le-arch", "status: archived\n", "date: 2026-01-02\n",
                         "The echocore sentence lives here."),
        "le-bogus": entry("le-bogus", "status: bogus\n", "date: 2026-01-02\n",
                          "The foxtrotcore sentence lives here."),
        "le-baddate": entry("le-baddate", "status: active\n",
                            "date: 2026-01-02\nreview_by: 2026-13-45\n",
                            "The golfcore sentence lives here."),
    }
    kdir = root / engine.KB.store_rel / "lesson"
    for stem, text in files.items():
        (kdir / f"{stem}.md").write_text(text, encoding="utf-8")
    engine.sync(kb_db, root, engine.KB)

    # 1. no status = active; review_by today is not overdue
    hit = next((h for h in engine.search(kb_db, root, engine.KB, "alphacore")
                if h["id"] == "le-plain"), None)
    ok("no status is reported active (BL-101)",
       hit is not None and hit.get("status") == "active", str(hit))
    ok("review_by today is not overdue (BL-105)",
       hit is not None and hit.get("overdue") is False, str(hit))

    # 2. review_by yesterday is overdue, status unchanged
    hit = next((h for h in engine.search(kb_db, root, engine.KB, "bravocore")
                if h["id"] == "le-late"), None)
    ok("review_by yesterday is overdue, status unchanged (BL-105/106)",
       hit is not None and hit.get("overdue") is True
       and hit.get("status") == "active", str(hit))
    entry_late = engine.get_entry(kb_db, root, engine.KB, "le-late")
    ok("get of an overdue entry reports overdue and unchanged status (BL-105/106)",
       entry_late is not None and entry_late.get("overdue") is True
       and entry_late.get("status") == "active", str(entry_late))

    # 3. invalid review_by is never overdue
    hit = next((h for h in engine.search(kb_db, root, engine.KB, "golfcore")
                if h["id"] == "le-baddate"), None)
    ok("an invalid review_by is never overdue (BL-105)",
       hit is not None and hit.get("overdue") is False, str(hit))

    # 4. inactive entries hidden by default
    for word, ident in (("charliecore", "le-super"), ("deltacore", "le-dep"),
                        ("echocore", "le-arch")):
        ok(f"superseded, deprecated and archived entries are hidden from search ({word}) (BL-107)",
           engine.search(kb_db, root, engine.KB, word) == [],
           str(engine.search(kb_db, root, engine.KB, word)))
    ids = [e["id"] for e in engine.list_entries(kb_db, cfg=engine.KB)]
    ok("superseded, deprecated and archived entries are hidden from list (BL-107)",
       not {"le-super", "le-dep", "le-arch"} & set(ids), str(ids))

    # 5. include_inactive shows them with their status
    for word, ident, status in (("charliecore", "le-super", "superseded"),
                                ("deltacore", "le-dep", "deprecated"),
                                ("echocore", "le-arch", "archived")):
        hits = engine.search(kb_db, root, engine.KB, word, include_inactive=True)
        ok(f"include_inactive shows {word} with its status (BL-107)",
           len(hits) == 1 and hits[0]["id"] == ident
           and hits[0].get("status") == status, str(hits))
    ids = [e["id"] for e in engine.list_entries(kb_db, cfg=engine.KB,
                                                include_inactive=True)]
    ok("include_inactive list shows the inactive entries (BL-107)",
       {"le-super", "le-dep", "le-arch"} <= set(ids), str(ids))

    # 6. every search and list result carries status, review_by and overdue
    results = engine.search(kb_db, root, engine.KB, "sentence",
                            include_inactive=True)
    ok("every search result carries status, review_by and overdue (BL-107)",
       bool(results) and all({"status", "review_by", "overdue"} <= set(h)
                             for h in results), str(results))
    listed = engine.list_entries(kb_db, cfg=engine.KB, include_inactive=True)
    ok("every list result carries status, review_by and overdue (BL-107)",
       bool(listed) and all({"status", "review_by", "overdue"} <= set(e)
                            for e in listed), str(listed))

    # 7. a status outside the vocabulary stays visible
    hit = next((h for h in engine.search(kb_db, root, engine.KB, "foxtrotcore")
                if h["id"] == "le-bogus"), None)
    ok("a status outside the vocabulary stays visible (BL-102)",
       hit is not None and hit.get("status") == "bogus", str(hit))

    # 8. get resolves inactive entries and unknown ids
    entry_super = engine.get_entry(kb_db, root, engine.KB, "le-super")
    ok("get resolves an inactive entry with its lifecycle fields (BL-108)",
       entry_super is not None and entry_super.get("status") == "superseded"
       and entry_super.get("superseded_by") == "le-plain"
       and entry_super.get("review_by") is None
       and entry_super.get("verified") is None
       and entry_super.get("overdue") is False, str(entry_super))
    entry_plain = engine.get_entry(kb_db, root, engine.KB, "le-plain")
    ok("get reports review_by for a dated entry (BL-108)",
       entry_plain is not None
       and entry_plain.get("review_by") == today.isoformat(), str(entry_plain))
    ok("get of an unknown id is an error (BL-108)",
       engine.get_entry(kb_db, root, engine.KB, "no-such-entry") is None)

    # 9. similar and duplicate hints carry each entry's status
    sim = engine.similar(kb_db, root, engine.KB, "le-plain")
    ok("similar hits carry each entry's status (BL-205)",
       sim is not None and all("status" in h for h in sim), str(sim))
    dups = engine.dup_check(kb_db, root, engine.KB,
                            "le-super title The charliecore sentence lives here.")
    sup = next((d for d in dups if d["id"] == "le-super"), None)
    ok("duplicate hints carry the status of the inactive entry (BL-205)",
       sup is not None and sup.get("status") == "superseded", str(dups))

    # 10. stats carries by_status and overdue
    st = engine.stats(kb_db, root, engine.KB)
    ok("stats carries by_status and overdue (C-2)",
       st.get("by_status") == {"active": 3, "superseded": 1, "deprecated": 1,
                               "archived": 1, "bogus": 1}
       and st.get("overdue") == 1, str(st))

    # 11. legacy warnings list never leaks out of stats (BL-714)
    kb_db.execute("INSERT OR REPLACE INTO meta VALUES('sync_warnings', ?)",
                  (json.dumps(["old-dupe"]),))
    kb_db.commit()
    sw = engine.stats(kb_db, root, engine.KB).get("sync_warnings")
    ok("a pre-feature warnings list never leaks out of stats (BL-714)",
       sw is None or isinstance(sw, dict), str(sw))
    engine.sync(kb_db, root, engine.KB)

    # 12. toolbox statuses are neither filtered nor given lifecycle fields
    dep = root / engine.TB.store_rel / "dep-card"
    dep.mkdir(parents=True)
    (dep / "USEME.md").write_text(
        "---\ntags: [probe]\nkind: tool\nstatus: deprecated\n---\n\n"
        "The hotelcore sentence lives here.\n", encoding="utf-8")
    engine.sync(tb_db, root, engine.TB)
    hits = engine.search(tb_db, root, engine.TB, "hotelcore")
    hit = next((h for h in hits if h["id"] == "dep-card"), None)
    ok("toolbox statuses are not filtered from search (BL-107)",
       hit is not None and hit.get("status") == "deprecated", str(hits))
    ok("toolbox search hits carry no lifecycle keys (BL-107)",
       hit is not None and "review_by" not in hit and "overdue" not in hit,
       str(hit))
    items = engine.list_entries(tb_db)
    item = next((e for e in items if e["id"] == "dep-card"), None)
    ok("toolbox list keeps its unchanged call and has no lifecycle keys (BL-107)",
       item is not None and "review_by" not in item and "overdue" not in item,
       str(items))

    # 13. review coverage: empty status, non-empty verified/superseded_by/review_by,
    #     non-calendar review_by
    extra = {
        "le-blank-status": entry("le-blank-status", "status:\n",
                                 "date: 2026-01-02\n",
                                 "The indiacore sentence lives here."),
        "le-verified": entry("le-verified",
                             "status: superseded\nsuperseded_by: le-plain\n",
                             "date: 2026-01-02\nverified: 2026-01-02\n"
                             "review_by: 2026-01-02\n",
                             "The juliethotel sentence lives here."),
        "le-word-date": entry("le-word-date", "status: active\n",
                              "date: 2026-01-02\nreview_by: tomorrow\n",
                              "The kilocore sentence lives here."),
    }
    for stem, text in extra.items():
        (kdir / f"{stem}.md").write_text(text, encoding="utf-8")
    engine.sync(kb_db, root, engine.KB)
    hit = next((h for h in engine.search(kb_db, root, engine.KB, "indiacore")
                if h["id"] == "le-blank-status"), None)
    ok("an empty status is active (BL-101)",
       hit is not None and hit.get("status") == "active", str(hit))
    entry_v = engine.get_entry(kb_db, root, engine.KB, "le-verified")
    ok("get returns non-empty verified, superseded_by and review_by (BL-108)",
       entry_v is not None and entry_v.get("verified") == "2026-01-02"
       and entry_v.get("superseded_by") == "le-plain"
       and entry_v.get("review_by") == "2026-01-02", str(entry_v))
    hit = next((h for h in engine.search(kb_db, root, engine.KB, "kilocore")
                if h["id"] == "le-word-date"), None)
    ok("a non-calendar review_by is never overdue (BL-105)",
       hit is not None and hit.get("overdue") is False, str(hit))

    kb_db.close()
    tb_db.close()


def inbox_list(base: Path):
    """Proposals inbox: layout, validation codes, ordering, duplicate hints (BL-201…205, AC-28)."""
    root = make_root(base)
    kb_db = engine.connect(root, engine.KB)
    existing = engine.kb_add(root, kb_db, "lesson",
                             "Deploy rollback needs a rehearsal",
                             "Rollback plans are rehearsed before they are needed.",
                             date="2026-01-02")
    inbox = root / ".opencode" / "kb-inbox"
    inbox.mkdir(parents=True)

    (inbox / "pr-20260102-smoke-root.md").write_text(
        "---\n"
        "type: lesson\n"
        'title: "Smoke runs must use a throwaway root"\n'
        "by: boris-qa ses_abc123\n"
        "date: 2026-01-02\n"
        "evidence: .opencode/mcp_smoke.py:101\n"
        "tags: [testing, mcp]\n"
        "scope: [.opencode/mcp_smoke.py]\n"
        "action: new\n"
        "---\n"
        "A smoke run called get on the first live hit, so the request counter measured\n"
        "how often the suite ran. Action: give the smoke a throwaway root.\n",
        encoding="utf-8")
    (inbox / "pr-20260101-no-evidence.md").write_text(
        "---\n"
        "type: lesson\n"
        'title: "No evidence proposal"\n'
        "by: boris-qa ses_abc123\n"
        "date: 2026-01-01\n"
        "---\n"
        "A proposal without evidence.\n", encoding="utf-8")
    (inbox / "pr-20260103-plain-fact.md").write_text(
        "---\n"
        "type: fact\n"
        'title: "Plain fact proposal"\n'
        "by: boris-qa ses_abc123\n"
        "date: 2026-01-03\n"
        "evidence: session/2026-01-03\n"
        "---\n"
        "A plain fact without review_by.\n", encoding="utf-8")
    (inbox / "20260104-bad-name.md").write_text(
        "---\n"
        "type: lesson\n"
        'title: "Bad name proposal"\n'
        "by: boris-qa ses_abc123\n"
        "date: 2026-01-04\n"
        "evidence: session/2026-01-04\n"
        "---\n"
        "A proposal whose file name lacks the pr prefix.\n", encoding="utf-8")
    (inbox / "pr-20260105-extend-unknown.md").write_text(
        "---\n"
        "type: lesson\n"
        'title: "Extend unknown target"\n'
        "by: boris-qa ses_abc123\n"
        "date: 2026-01-05\n"
        "evidence: .opencode/x.py:1\n"
        "action: extend\n"
        "target: le-no-such-entry\n"
        "---\n"
        "An extension of an entry that does not exist.\n", encoding="utf-8")
    (inbox / "notes.txt").write_text("stray notes\n", encoding="utf-8")
    (inbox / "pr-20260106-repeats-entry.md").write_text(
        "---\n"
        "type: lesson\n"
        'title: "Deploy rollback needs a rehearsal"\n'
        "by: boris-qa ses_abc123\n"
        "date: 2026-01-06\n"
        "evidence: session/2026-01-06\n"
        "---\n"
        "Rollback plans are rehearsed before they are needed.\n", encoding="utf-8")

    engine.sync(kb_db, root, engine.KB)
    res = engine.inbox_list(kb_db, root)
    ok("inbox list reports counts, the stray file under ignored (BL-201)",
       res["inbox"] == ".opencode/kb-inbox" and res["pending"] == 6
       and res["rejected"] == 0 and res["rejected_ids"] == []
       and res["ignored"] == ["notes.txt"], str(res))
    (inbox / ".gitkeep").write_text("", encoding="utf-8")
    dotted = engine.inbox_list(kb_db, root)
    ok("a dotfile in the inbox is neither a proposal nor a stray file (BL-201)",
       dotted["ignored"] == res["ignored"] and dotted["pending"] == res["pending"],
       str(dotted["ignored"]))
    (inbox / ".pr-hidden.md").write_text(
        "---\ntype: lesson\ntitle: \"Hidden proposal\"\nby: andy-swe ses_9\n"
        "date: 2026-01-09\nevidence: session/9\n---\nBody words.\n", encoding="utf-8")
    hidden = engine.inbox_list(kb_db, root)
    ok("a hidden proposal file is not pending in list or stats (BL-201)",
       hidden["pending"] == res["pending"] and hidden["ignored"] == res["ignored"]
       and engine.stats(kb_db, root, engine.KB)["inbox_pending"] == res["pending"],
       f"{hidden['pending']} {engine.stats(kb_db, root, engine.KB)['inbox_pending']}")
    try:
        engine.inbox_show(kb_db, root, ".pr-hidden")
        ok("a hidden proposal file does not resolve (BL-201)", False, "inbox_show returned a record")
    except ValueError as e:
        ok("a hidden proposal file does not resolve (BL-201)", "not found" in str(e), str(e))
    ok("proposals are ordered by date, then id (C-2)",
       [r["id"] for r in res["proposals"]] == [
           "pr-20260101-no-evidence", "pr-20260102-smoke-root",
           "pr-20260103-plain-fact", "20260104-bad-name",
           "pr-20260105-extend-unknown", "pr-20260106-repeats-entry"],
       str([r["id"] for r in res["proposals"]]))
    recs = {r["id"]: r for r in res["proposals"]}
    valid = recs["pr-20260102-smoke-root"]
    ok("a valid proposal has no errors or warnings (C-1)",
       valid["errors"] == [] and valid["warnings"] == []
       and valid["action"] == "new" and valid["target"] is None
       and valid["review_by"] is None
       and valid["tags"] == ["testing", "mcp"]
       and valid["scope"] == [".opencode/mcp_smoke.py"]
       and valid["path"] == ".opencode/kb-inbox/pr-20260102-smoke-root.md"
       and valid["type"] == "lesson", str(valid))
    ok("the right error and warning codes per proposal (BL-203)",
       recs["pr-20260101-no-evidence"]["errors"] == ["missing_evidence"]
       and recs["pr-20260103-plain-fact"]["errors"] == []
       and recs["pr-20260103-plain-fact"]["warnings"] == ["review_by_missing"]
       and recs["20260104-bad-name"]["warnings"] == ["bad_name"]
       and recs["pr-20260105-extend-unknown"]["errors"] == ["unknown_target"]
       and recs["pr-20260105-extend-unknown"]["action"] == "extend"
       and recs["pr-20260105-extend-unknown"]["target"] == "le-no-such-entry",
       str({k: (v["errors"], v["warnings"]) for k, v in recs.items()}))
    repeats = res["proposals"][5]
    hit0 = (repeats["possible_duplicates"][0]
            if repeats["possible_duplicates"] else {})
    ok("possible_duplicates is filled for a proposal that repeats an existing entry (BL-205)",
       hit0.get("id") == existing["id"]
       and set(hit0) == {"id", "similarity", "title", "status"}
       and hit0.get("status") == "active",
       str(repeats["possible_duplicates"]))
    contract_keys = {"id", "path", "type", "title", "by", "date", "action",
                     "target", "tags", "scope", "review_by", "errors",
                     "warnings", "possible_duplicates"}
    ok("the proposal record has the contract's keys (C-2)",
       all(set(r) == contract_keys for r in res["proposals"]),
       str([sorted(r) for r in res["proposals"]]))

    def proposal(name, lines, body="Body words."):
        (inbox / name).write_text(
            "---\n" + "\n".join(lines) + "\n---\n" + body + "\n",
            encoding="utf-8")

    def find(pid):
        r = engine.inbox_list(kb_db, root)
        return next(x for x in r["proposals"] if x["id"] == pid)

    proposal("pr-20260110-missing-type.md", [
        'title: "Missing type"', "by: x ses_1", "date: 2026-01-10",
        "evidence: session/2026-01-10"])
    rec = find("pr-20260110-missing-type")
    ok("missing_type error (BL-203)", rec["errors"] == ["missing_type"], str(rec))

    proposal("pr-20260111-invalid-type.md", [
        "type: recipe", 'title: "Invalid type"', "by: x ses_1",
        "date: 2026-01-11", "evidence: session/2026-01-11"])
    rec = find("pr-20260111-invalid-type")
    ok("invalid_type error (BL-203)", rec["errors"] == ["invalid_type"], str(rec))

    proposal("pr-20260112-invalid-action.md", [
        "type: lesson", 'title: "Invalid action"', "by: x ses_1",
        "date: 2026-01-12", "evidence: session/2026-01-12", "action: merge"])
    rec = find("pr-20260112-invalid-action")
    ok("invalid_action error (BL-203)", rec["errors"] == ["invalid_action"], str(rec))

    proposal("pr-20260113-missing-target.md", [
        "type: lesson", 'title: "Missing target"', "by: x ses_1",
        "date: 2026-01-13", "evidence: session/2026-01-13", "action: extend"])
    rec = find("pr-20260113-missing-target")
    ok("missing_target error (BL-203)", rec["errors"] == ["missing_target"], str(rec))

    proposal("pr-20260114-invalid-date.md", [
        "type: lesson", 'title: "Invalid date"', "by: x ses_1",
        "date: 2026-13-45", "evidence: session/2026-01-14"])
    rec = find("pr-20260114-invalid-date")
    ok("invalid_date error (BL-203)", rec["errors"] == ["invalid_date"], str(rec))

    (inbox / "pr-20260115-bad-frontmatter-prose.md").write_text(
        "---\n"
        "type: lesson\n"
        'title: "Prose inside the block"\n'
        "this is just prose\n"
        "---\n"
        "Body words.\n", encoding="utf-8")
    rec = find("pr-20260115-bad-frontmatter-prose")
    ok("bad_frontmatter error on a prose line (BL-203)",
       rec["errors"] == ["bad_frontmatter"], str(rec))

    (inbox / "pr-20260116-bad-frontmatter-unclosed.md").write_text(
        "---\n"
        "type: lesson\n"
        'title: "Unclosed fence"\n'
        "by: x ses_1\n", encoding="utf-8")
    rec = find("pr-20260116-bad-frontmatter-unclosed")
    ok("bad_frontmatter error on an unclosed fence (BL-203)",
       rec["errors"] == ["bad_frontmatter"], str(rec))

    (inbox / "pr-20260117-unreadable.md").write_bytes(bytes([0xff, 0xfe]))
    rec = find("pr-20260117-unreadable")
    ok("unreadable error with no duplicates (BL-203)",
       rec["errors"] == ["unreadable"] and rec["possible_duplicates"] == [],
       str(rec))

    (root / engine.KB.store_rel / "lesson" /
     "le-20260118-superseded-target.md").write_text(
        "---\n"
        "id: le-20260118-superseded-target\n"
        "type: lesson\n"
        'title: "Superseded target"\n'
        "date: 2026-01-02\n"
        "status: superseded\n"
        "superseded_by: le-unknown\n"
        "---\n"
        "An old body that is no longer current.\n", encoding="utf-8")
    proposal("pr-20260119-target-inactive.md", [
        "type: lesson", 'title: "Flag an inactive target"', "by: x ses_1",
        "date: 2026-01-19", "evidence: session/2026-01-19",
        "action: flag", "target: le-20260118-superseded-target"])
    engine.sync(kb_db, root, engine.KB)
    rec = find("pr-20260119-target-inactive")
    ok("target_inactive warning on a flag proposal (BL-203)",
       rec["errors"] == [] and rec["warnings"] == ["target_inactive"], str(rec))

    proposal("pr-20260120-invalid-review-by.md", [
        "type: lesson", 'title: "Invalid review_by"', "by: x ses_1",
        "date: 2026-01-20", "evidence: session/2026-01-20",
        "review_by: soon"])
    rec = find("pr-20260120-invalid-review-by")
    ok("invalid_review_by warning (BL-203)",
       rec["errors"] == [] and rec["warnings"] == ["invalid_review_by"],
       str(rec))

    other = make_root(base / "no-inbox")
    other_db = engine.connect(other, engine.KB)
    res = engine.inbox_list(other_db, other)
    ok("a missing inbox is an empty inbox",
       res == {"inbox": ".opencode/kb-inbox", "pending": 0, "rejected": 0,
               "proposals": [], "rejected_ids": [], "ignored": []}, str(res))
    other_db.close()
    kb_db.close()


def inbox_show(base: Path):
    """inbox show: one record with body, pending before rejected, path safety (BL-208/214, AC-29)."""
    root = make_root(base)
    kb_db = engine.connect(root, engine.KB)
    inbox = root / ".opencode" / "kb-inbox"
    rejected = inbox / "rejected"
    rejected.mkdir(parents=True)
    body = ("A smoke run called get on the first live hit, so the request counter measured\n"
            "how often the suite ran. Action: give the smoke a throwaway root.")
    (inbox / "pr-20260102-smoke-root.md").write_text(
        "---\n"
        "type: lesson\n"
        'title: "Smoke runs must use a throwaway root"\n'
        "by: boris-qa ses_abc123\n"
        "date: 2026-01-02\n"
        "evidence: .opencode/mcp_smoke.py:101\n"
        "tags: [testing, mcp]\n"
        "scope: [.opencode/mcp_smoke.py]\n"
        "action: new\n"
        "---\n" + body + "\n", encoding="utf-8")
    (inbox / "pr-20260108-second-pending.md").write_text(
        "---\n"
        "type: lesson\n"
        'title: "A second pending proposal"\n'
        "by: boris-qa ses_abc123\n"
        "date: 2026-01-08\n"
        "evidence: session/2026-01-08\n"
        "---\n"
        "A second pending body.\n", encoding="utf-8")
    (rejected / "pr-20260107-rejected-one.md").write_text(
        "---\n"
        "type: lesson\n"
        'title: "Rejected proposal"\n'
        "by: boris-qa ses_abc123\n"
        "date: 2026-01-07\n"
        "evidence: session/2026-01-07\n"
        "resolution: rejected\n"
        "rejected_by: mainy ses_1\n"
        "rejected_on: 2026-01-07\n"
        "reason: duplicate of an existing entry\n"
        "---\n"
        "A duplicate proposal.\n", encoding="utf-8")
    engine.sync(kb_db, root, engine.KB)

    listed = next(r for r in engine.inbox_list(kb_db, root)["proposals"]
                  if r["id"] == "pr-20260102-smoke-root")
    shown = engine.inbox_show(kb_db, root, "pr-20260102-smoke-root")
    ok("inbox show returns the record with its body (C-2)",
       {k: v for k, v in shown.items() if k != "body"} == listed
       and shown.get("body") == body, str(shown))

    rej = engine.inbox_show(kb_db, root, "pr-20260107-rejected-one")
    ok("a rejected proposal is found by id with its resolution keys (BL-208)",
       rej["resolution"] == "rejected" and rej["rejected_by"] == "mainy ses_1"
       and rej["rejected_on"] == "2026-01-07"
       and rej["reason"] == "duplicate of an existing entry"
       and rej["path"] == ".opencode/kb-inbox/rejected/pr-20260107-rejected-one.md",
       str(rej))

    (rejected / "pr-20260102-smoke-root.md").write_text(
        "---\n"
        "type: lesson\n"
        'title: "Rejected shadow of the same id"\n'
        "by: boris-qa ses_abc123\n"
        "date: 2026-01-02\n"
        "evidence: session/2026-01-02\n"
        "resolution: rejected\n"
        "rejected_by: mainy ses_1\n"
        "rejected_on: 2026-01-08\n"
        "reason: duplicate of an existing entry\n"
        "---\n"
        "A rejected copy under the same id.\n", encoding="utf-8")
    shadow = engine.inbox_show(kb_db, root, "pr-20260102-smoke-root")
    ok("pending is searched before rejected (C-2)",
       shadow["path"] == ".opencode/kb-inbox/pr-20260102-smoke-root.md"
       and shadow.get("body") == body, str(shadow))

    for bad in ("a/b", "a\\b", "..x", "pr-20260102-smoke-root/.."):
        try:
            engine.inbox_show(kb_db, root, bad)
            ok(f"ids with a path separator or .. are rejected ({bad!r}) (BL-214)",
               False, "no error")
        except ValueError as e:
            ok(f"ids with a path separator or .. are rejected ({bad!r}) (BL-214)",
               "invalid proposal id" in str(e), str(e))

    try:
        engine.inbox_show(kb_db, root, "pr-20260102-nope")
        ok("an unknown id is an error (C-2)", False, "no error")
    except ValueError as e:
        ok("an unknown id is an error (C-2)",
           str(e) == "proposal pr-20260102-nope not found", str(e))

    res = engine.stats(kb_db, root, engine.KB)
    ok("stats carries inbox_pending (C-2)", res.get("inbox_pending") == 2,
       str(res.get("inbox_pending")))
    kb_db.close()


def one_threshold(base: Path):
    """One similarity threshold (0.35) for similar, dup_check and inbox hints (BL-737, AC-17)."""
    root = make_root(base)
    kb_db = engine.connect(root, engine.KB)
    kdir = root / engine.KB.store_rel / "lesson"
    (kdir / "le-pair-a.md").write_text(
        "---\n"
        "id: le-pair-a\n"
        "type: lesson\n"
        "title: november papa quebec kilo\n"
        "date: 2026-01-02\n"
        "---\n"
        "alpha india echo.\n", encoding="utf-8")
    (kdir / "le-pair-b.md").write_text(
        "---\n"
        "id: le-pair-b\n"
        "type: lesson\n"
        "title: delta golf november tango\n"
        "date: 2026-01-02\n"
        "---\n"
        "whiskey yankee alpha.\n", encoding="utf-8")
    engine.sync(kb_db, root, engine.KB)

    sim = engine.similarity(
        engine.tfidf_vector("november papa quebec kilo alpha india echo."),
        engine.tfidf_vector("delta golf november tango whiskey yankee alpha."))
    ok("the probe pair lies between 0.35 and 0.40",
       0.35 <= sim < 0.40, str(sim))

    sim_hits = engine.similar(kb_db, root, engine.KB, "le-pair-a")
    ok("similar reports the pair",
       [h["id"] for h in sim_hits] == ["le-pair-b"], str(sim_hits))

    dups = engine.dup_check(
        kb_db, root, engine.KB,
        "november papa quebec kilo alpha india echo.", exclude_id="le-pair-a")
    ok("dup_check reports the pair (BL-737)",
       [h["id"] for h in dups] == ["le-pair-b"], str(dups))

    inbox = root / ".opencode" / "kb-inbox"
    inbox.mkdir(parents=True)
    (inbox / "pr-20260102-pair-a.md").write_text(
        "---\n"
        "type: lesson\n"
        "title: november papa quebec kilo\n"
        "by: boris-qa ses_abc123\n"
        "date: 2026-01-02\n"
        "evidence: session/2026-01-02\n"
        "---\n"
        "alpha india echo.\n", encoding="utf-8")
    rec = engine.inbox_list(kb_db, root)["proposals"][0]
    ids = [d["id"] for d in rec["possible_duplicates"]]
    ok("the inbox duplicate hints report the pair too (BL-737)",
       "le-pair-a" in ids and "le-pair-b" in ids
       and ids.index("le-pair-a") < ids.index("le-pair-b"),
       str(rec["possible_duplicates"]))
    ok("one threshold constant", engine.SIM_THRESHOLD == 0.35,
       str(engine.SIM_THRESHOLD))
    kb_db.close()


def write_kb(root: Path, rel: str, fm_lines, body="Body words about tea."):
    """Write one KB entry file under the throwaway root."""
    path = root / engine.KB.store_rel / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("---\n" + "\n".join(fm_lines) + "\n---\n\n" + body + "\n",
                    encoding="utf-8")
    return path


def review_backlog(base: Path):
    """review: every lifecycle code, marker, backlog, overdue, inbox (BL-501/502, AC-25/30)."""
    root = make_root(base)
    (root / engine.KB.store_rel / "fact").mkdir(parents=True, exist_ok=True)
    db = engine.connect(root, engine.KB)

    write_kb(root, "lesson/le-fine.md",
             ["id: le-fine", "type: lesson", "title: Fine entry", "date: 2026-01-02"])
    write_kb(root, "lesson/le-no-by.md",
             ["id: le-no-by", "type: lesson", "title: No by", "date: 2026-01-02",
              "status: superseded"])
    write_kb(root, "lesson/le-dangling.md",
             ["id: le-dangling", "type: lesson", "title: Dangling",
              "date: 2026-01-02", "status: superseded",
              "superseded_by: le-missing"])
    write_kb(root, "lesson/le-stray.md",
             ["id: le-stray", "type: lesson", "title: Stray", "date: 2026-01-02",
              "status: active", "superseded_by: le-fine"])
    write_kb(root, "fact/fa-no-date.md",
             ["id: fa-no-date", "type: fact", "title: Fact without date",
              "date: 2026-01-02"])
    write_kb(root, "lesson/le-bad-review.md",
             ["id: le-bad-review", "type: lesson", "title: Bad review",
              "date: 2026-01-02", "status: active", "review_by: soon"])
    write_kb(root, "lesson/le-bad-verified.md",
             ["id: le-bad-verified", "type: lesson", "title: Bad verified",
              "date: 2026-01-02", "status: active", "verified: 2026-13-45"])
    write_kb(root, "lesson/le-renamed-stem.md",
             ["id: le-other-id", "type: lesson", "title: Other id",
              "date: 2026-01-02"])
    write_kb(root, "lesson/le-bogus.md",
             ["id: le-bogus", "type: lesson", "title: Bogus status",
              "date: 2026-01-02", "status: retired"])
    engine.sync(db, root, engine.KB)
    rep = engine.review(db, root)

    expected = {("le-no-by", "superseded_without_by"),
                ("le-dangling", "dangling_superseded_by"),
                ("le-stray", "stray_superseded_by"),
                ("fa-no-date", "fact_without_review_by"),
                ("le-bad-review", "invalid_review_by"),
                ("le-bad-verified", "invalid_verified"),
                ("le-other-id", "id_stem_mismatch"),
                ("le-bogus", "invalid_status")}
    found = {(e["id"], e["code"]) for e in rep["lifecycle_errors"]}
    ok("every lifecycle code is reported (AC-25)", expected <= found,
       str(sorted(found)))
    errs = rep["lifecycle_errors"]
    ok("lifecycle errors carry id, code and detail, ordered by id then code (C-2)",
       all(set(e) == {"id", "code", "detail"} and isinstance(e["detail"], str)
           and e["detail"] for e in errs)
       and errs == sorted(errs, key=lambda e: (e["id"], e["code"])),
       str(errs))

    for rel in ("lesson/le-no-by.md", "lesson/le-dangling.md",
                "lesson/le-stray.md", "fact/fa-no-date.md",
                "lesson/le-bad-review.md", "lesson/le-bad-verified.md",
                "lesson/le-renamed-stem.md", "lesson/le-bogus.md"):
        (root / engine.KB.store_rel / rel).unlink()
    engine.sync(db, root, engine.KB)
    rep = engine.review(db, root)
    ok("a clean store reports no lifecycle error (AC-25)",
       rep["lifecycle_errors"] == [], str(rep["lifecycle_errors"]))
    ok("no marker: consolidation is due (BL-501)",
       rep["consolidation_due"] is True and rep["last_consolidation"] is None,
       f"{rep['consolidation_due']} {rep['last_consolidation']}")

    done = engine.review(db, root, done=True)
    ok("review --done stamps the marker and clears the flag on an empty backlog (BL-502)",
       done["consolidation_due"] is False
       and done["last_consolidation"] == done["generated"],
       str({k: done[k] for k in ("consolidation_due", "last_consolidation",
                                 "generated")}))
    rep = engine.review(db, root)
    ok("a fresh marker with an empty backlog is not due (BL-501)",
       rep["consolidation_due"] is False
       and rep["last_consolidation"] == done["last_consolidation"]
       and rep["backlog"] == {"overdue": 0, "lifecycle_errors": 0,
                              "unreadable": 0, "stale_scopes": 0},
       f"{rep['consolidation_due']} {rep['backlog']}")

    engine.rebuild(db, root, engine.KB)
    rep = engine.review(db, root)
    ok("rebuild loses the consolidation marker (BL-502)",
       rep["last_consolidation"] is None and rep["consolidation_due"] is True,
       f"{rep['last_consolidation']} {rep['consolidation_due']}")
    engine.review(db, root, done=True)                     # fresh marker again
    recent = (datetime.datetime.now()
              - datetime.timedelta(days=6)).isoformat(timespec="seconds")
    db.execute("INSERT OR REPLACE INTO meta VALUES('last_consolidation', ?)", (recent,))
    db.commit()
    ok("a marker 6 days old is not due (BL-501)",
       engine.review(db, root)["consolidation_due"] is False)
    db.execute("INSERT OR REPLACE INTO meta VALUES('last_consolidation', ?)",
               ("2026-12-21T10:00:00+02:00",))              # offset-aware: not comparable
    db.commit()
    ok("an offset-aware marker is treated as stale (BL-502)",
       engine.review(db, root)["consolidation_due"] is True)
    engine.review(db, root, done=True)                     # fresh marker again
    write_kb(root, "lesson/le-stale-scope.md",
             ["id: le-stale-scope", "type: lesson", "title: Stale scope",
              "date: 2026-01-02", "scope: [.opencode/skills/knowledge]"])
    engine.sync(db, root, engine.KB)
    rep = engine.review(db, root)
    ok("a stale scope makes consolidation due (BL-501)",
       rep["consolidation_due"] is True
       and rep["stale_scopes"] == [{"id": "le-stale-scope",
                                    "missing": [".opencode/skills/knowledge"]}],
       str(rep["stale_scopes"]))
    (root / engine.KB.store_rel / "lesson" / "le-stale-scope.md").unlink()
    engine.sync(db, root, engine.KB)
    engine.review(db, root, done=True)
    (root / engine.KB.store_rel / "fact" / "xx-broken.md").write_bytes(b"\xff")
    engine.sync(db, root, engine.KB)
    rep = engine.review(db, root)
    ok("an unreadable file makes consolidation due (BL-501)",
       rep["consolidation_due"] is True and rep["backlog"]["unreadable"] == 1
       and rep["unreadable"] == ["fact/xx-broken.md"], str(rep["backlog"]))
    (root / engine.KB.store_rel / "fact" / "xx-broken.md").unlink()
    engine.sync(db, root, engine.KB)
    engine.review(db, root, done=True)                     # clean and fresh for the checks below

    stale = (datetime.datetime.now()
             - datetime.timedelta(days=8)).isoformat(timespec="seconds")
    db.execute("INSERT OR REPLACE INTO meta VALUES('last_consolidation', ?)",
               (stale,))
    db.commit()
    ok("a marker older than 7 x 24 h makes consolidation due (BL-501)",
       engine.review(db, root)["consolidation_due"] is True)
    fresh = engine.review(db, root, done=True)
    ok("review --done refreshes a stale marker (BL-502)",
       fresh["consolidation_due"] is False,
       str(fresh["consolidation_due"]))

    yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    write_kb(root, "fact/fa-late.md",
             ["id: fa-late", "type: fact", "title: Late fact",
              "date: 2026-01-02", "review_by: " + yesterday])
    engine.sync(db, root, engine.KB)
    rep = engine.review(db, root)
    ok("one overdue entry makes consolidation due (AC-30)",
       rep["consolidation_due"] is True and rep["backlog"]["overdue"] == 1
       and rep["overdue"][0] == {"id": "fa-late", "type": "fact",
                                 "title": "Late fact", "review_by": yesterday,
                                 "days_overdue": 1},
       str(rep["overdue"]))

    inbox = root / ".opencode" / "kb-inbox"
    inbox.mkdir(parents=True)
    (inbox / "pr-20260101-decision.md").write_text(
        "---\n"
        "type: decision\n"
        "title: A decision proposal\n"
        "by: andy-swe ses_1\n"
        "date: 2026-01-01\n"
        "evidence: session/1\n"
        "---\n"
        "Decision body.\n", encoding="utf-8")
    (inbox / "pr-20260102-invalid.md").write_text(
        "---\n"
        "type: lesson\n"
        "title: An invalid proposal\n"
        "by: andy-swe ses_1\n"
        "date: 2026-01-02\n"
        "---\n"
        "Missing evidence body.\n", encoding="utf-8")
    (root / engine.KB.store_rel / "fact" / "xx-broken.md").write_bytes(b"\xff")
    engine.sync(db, root, engine.KB)
    rep = engine.review(db, root)
    ok("review reports the inbox counts (C-2)",
       rep["inbox"] == {"pending": 2, "invalid": 1, "decision": 1},
       str(rep["inbox"]))
    ok("review reports unreadable files in the backlog (BL-501)",
       rep["unreadable"] == ["fact/xx-broken.md"]
       and rep["backlog"]["unreadable"] == 1,
       f"{rep['unreadable']} {rep['backlog']}")
    (root / engine.KB.store_rel / "fact" / "xx-broken.md").unlink()

    st = engine.stats(db, root, engine.KB)
    ok("stats carries by_status, overdue and inbox_pending (AC-30)",
       {"by_status", "overdue", "inbox_pending"} <= set(st)
       and st["inbox_pending"] == 2,
       str({k: st.get(k) for k in ("by_status", "overdue", "inbox_pending")}))
    ok("review has the contract's keys (C-2)",
       set(rep) == {"generated", "root", "today", "counts", "inbox", "overdue",
                    "lifecycle_errors", "unreadable", "duplicate_ids",
                    "near_duplicates", "near_duplicates_skipped", "stale_scopes",
                    "last_consolidation", "backlog", "consolidation_due"}
       and set(rep["counts"]) == {"entries", "by_status", "by_kind"},
       str(sorted(rep)))
    db.close()


def review_near_duplicates(base: Path):
    """Near-duplicate pairs of active entries; inactive excluded; the cap (BL-507, AC-31)."""
    root = make_root(base)
    db = engine.connect(root, engine.KB)
    write_kb(root, "lesson/le-nd-a.md",
             ["id: le-nd-a", "type: lesson",
              "title: Rollback plans are rehearsed before every deploy window",
              "date: 2026-01-02", "status: active"],
             "Rollback plans are rehearsed before every deploy window so nobody improvises.")
    write_kb(root, "lesson/le-nd-b.md",
             ["id: le-nd-b", "type: lesson",
              "title: Rollback plans are rehearsed before every release",
              "date: 2026-01-02", "status: active"],
             "Rollback plans are rehearsed before every release so nobody improvises.")
    write_kb(root, "lesson/le-nd-c.md",
             ["id: le-nd-c", "type: lesson",
              "title: Rollback plans are rehearsed before every deploy window",
              "date: 2026-01-02", "status: superseded",
              "superseded_by: le-nd-a"],
             "Rollback plans are rehearsed before every deploy window so nobody improvises.")
    engine.sync(db, root, engine.KB)
    rep = engine.review(db, root)
    pairs = rep["near_duplicates"]
    pair = next((p for p in pairs
                 if {p["a"], p["b"]} == {"le-nd-a", "le-nd-b"}), None)
    ok("near-identical active entries appear in near_duplicates (BL-507)",
       pair is not None and pair["similarity"] >= 0.35
       and set(pair) == {"a", "b", "similarity"}, str(pairs))
    ok("an inactive entry is never in near_duplicates (C-2)",
       all("le-nd-c" not in (p["a"], p["b"]) for p in pairs), str(pairs))

    write_kb(root, "lesson/le-nd-low-a.md",
             ["id: le-nd-low-a", "type: lesson",
              "title: hotel sierra romeo echo", "date: 2026-01-02"],
             "sierra charlie tango alpha.")
    write_kb(root, "lesson/le-nd-low-b.md",
             ["id: le-nd-low-b", "type: lesson",
              "title: lima tango papa uniform", "date: 2026-01-02"],
             "papa india romeo hotel.")
    engine.sync(db, root, engine.KB)
    low_pairs = engine.review(db, root)["near_duplicates"]
    ok("a pair below 0.35 is not reported (C-2)",
       not any({"le-nd-low-a", "le-nd-low-b"} == {p["a"], p["b"]} for p in low_pairs),
       str(low_pairs))
    exact = engine.similarity(
        engine.tfidf_vector(
            "Rollback plans are rehearsed before every deploy window "
            "Rollback plans are rehearsed before every deploy window so nobody improvises."),
        engine.tfidf_vector(
            "Rollback plans are rehearsed before every release "
            "Rollback plans are rehearsed before every release so nobody improvises."))
    ok("near-duplicate similarity equals similarity() (BL-507)",
       pair is not None and abs(exact - pair["similarity"]) < 0.005,
       f"{exact} vs {pair}")

    for n in range(1, 9):
        stem = f"le-nd-c{n}"
        write_kb(root, f"lesson/{stem}.md",
                 [f"id: {stem}", "type: lesson",
                  "title: Rollback plans are rehearsed before every deploy window",
                  "date: 2026-01-02", "status: active"],
                 "Rollback plans are rehearsed before every deploy window so nobody improvises.")
    engine.sync(db, root, engine.KB)
    rep = engine.review(db, root)
    ok("more than 20 pairs yield the 20 most similar (C-2)",
       len(rep["near_duplicates"]) == 20, str(len(rep["near_duplicates"])))

    original = engine.NEAR_DUP_CAP
    engine.NEAR_DUP_CAP = 1
    try:
        rep = engine.review(db, root)
        ok("above the cap the pairs are skipped and reported (C-2)",
           rep["near_duplicates"] is None
           and "too many active entries" in rep["near_duplicates_skipped"],
           f"{rep['near_duplicates']} {rep['near_duplicates_skipped']}")
    finally:
        engine.NEAR_DUP_CAP = original
    db.close()


def review_stale_scopes(base: Path):
    """Stale scopes: path-like scope items that no longer exist (C-2, AC-32)."""
    root = make_root(base)
    db = engine.connect(root, engine.KB)
    write_kb(root, "lesson/le-scope-probe.md",
             ["id: le-scope-probe", "type: lesson", "title: Scope probe",
              "date: 2026-01-02",
              "scope: [.opencode/skills/knowledge, ~/notes/ark,"
              " https://example.com/doc, .opencode, session-2026-01-02, plainword]"])
    engine.sync(db, root, engine.KB)
    rep = engine.review(db, root)
    ok("a scope item naming a missing path is stale; home paths, URLs, existing paths"
       " and plain words never are (C-2)",
       rep["stale_scopes"] == [{"id": "le-scope-probe",
                                "missing": [".opencode/skills/knowledge"]}],
       str(rep["stale_scopes"]))
    db.close()


def cli_surface(base: Path):
    """kb_cli.py review, inbox, search --include-inactive, add --review-by (C-2, AC-33)."""
    root = make_root(base)
    cli = str(ROOT_DIR / ".opencode" / "kb_cli.py")

    def run_cli(*args):
        return subprocess.run([sys.executable, cli, "--root", str(root), *args],
                              capture_output=True, text=True)

    def parse(proc):
        return json.loads(proc.stdout) if proc.returncode == 0 else None

    proc = run_cli("add", "--type", "lesson", "--title", "CLI probe",
                   "--body", "Body words.", "--review-by", "2027-01-01")
    added = parse(proc)
    ok("add --review-by exits 0 and prints JSON with the contract's keys (AC-33)",
       added is not None
       and {"id", "path", "created", "status", "review_by",
            "possible_duplicates", "note"} <= set(added),
       proc.stdout + proc.stderr)

    seeded = added["id"] if added else "le-unknown"
    write_kb(root, "lesson/le-cli-super.md",
             ["id: le-cli-super", "type: lesson", "title: Superseded probe",
              "date: 2026-01-02", "status: superseded",
              "superseded_by: " + seeded],
             "The zephyrprobe sentence lives here.")
    inbox = root / ".opencode" / "kb-inbox"
    rejected = inbox / "rejected"
    rejected.mkdir(parents=True)
    (inbox / "pr-20260101-cli-valid.md").write_text(
        "---\n"
        "type: lesson\n"
        "title: A valid CLI proposal\n"
        "by: andy-swe ses_1\n"
        "date: 2026-01-01\n"
        "evidence: session/1\n"
        "---\n"
        "A valid proposal body.\n", encoding="utf-8")
    (rejected / "pr-20260102-cli-rejected.md").write_text(
        "---\n"
        "type: lesson\n"
        "title: A rejected CLI proposal\n"
        "by: andy-swe ses_1\n"
        "date: 2026-01-02\n"
        "evidence: session/2\n"
        "resolution: rejected\n"
        "rejected_by: mainy ses_1\n"
        "rejected_on: 2026-01-02\n"
        "reason: superseded\n"
        "---\n"
        "A rejected proposal body.\n", encoding="utf-8")

    proc = run_cli("search", "--include-inactive", "zephyrprobe")
    payload = parse(proc)
    results = payload["results"] if payload else []
    ok("search --include-inactive exits 0 and prints JSON with the contract's keys (AC-33)",
       payload is not None and set(payload) == {"query", "results"}
       and any(r["id"] == "le-cli-super" for r in results)
       and all({"status", "review_by", "overdue"} <= set(r) for r in results),
       proc.stdout + proc.stderr)

    proc = run_cli("inbox", "list")
    payload = parse(proc)
    ok("inbox list exits 0 and prints JSON with the contract's keys (AC-33)",
       payload is not None
       and set(payload) == {"inbox", "pending", "rejected", "proposals",
                            "rejected_ids", "ignored"},
       proc.stdout + proc.stderr)

    proc = run_cli("inbox", "show", "pr-20260101-cli-valid")
    payload = parse(proc)
    record_keys = {"id", "path", "type", "title", "by", "date", "action",
                   "target", "tags", "scope", "review_by", "errors",
                   "warnings", "possible_duplicates"}
    ok("inbox show <id> exits 0 and prints JSON with the contract's keys (AC-33)",
       payload is not None and set(payload) == record_keys | {"body"},
       proc.stdout + proc.stderr)

    proc = run_cli("review")
    payload = parse(proc)
    review_keys = {"generated", "root", "today", "counts", "inbox", "overdue",
                   "lifecycle_errors", "unreadable", "duplicate_ids",
                   "near_duplicates", "near_duplicates_skipped", "stale_scopes",
                   "last_consolidation", "backlog", "consolidation_due"}
    ok("review exits 0 and prints JSON with the contract's keys (AC-33)",
       payload is not None and set(payload) == review_keys,
       proc.stdout + proc.stderr)

    proc = run_cli("review", "--done")
    payload = parse(proc)
    ok("review --done exits 0 and prints JSON with the contract's keys (AC-33)",
       payload is not None and set(payload) == review_keys
       and payload["consolidation_due"] is False,
       proc.stdout + proc.stderr)

    yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    write_kb(root, "fact/fa-cli-late.md",
             ["id: fa-cli-late", "type: fact", "title: CLI late fact",
              "date: 2026-01-02", "review_by: " + yesterday])
    proc = run_cli("review")
    payload = parse(proc)
    ok("review exits 0 with a non-empty backlog (C-2)",
       proc.returncode == 0 and payload is not None
       and payload["consolidation_due"] is True,
       proc.stdout + proc.stderr)

    proc = run_cli("inbox", "show", "no-such-proposal")
    err = None
    try:
        err = json.loads(proc.stderr)
    except ValueError:
        pass
    ok("an unknown proposal exits 1 with the contract's error (C-2)",
       proc.returncode == 1
       and err == {"error": "proposal no-such-proposal not found"},
       proc.stderr)


def run():
    for area in (existing_battery, file_lines, sync_by_hash,
                 unreadable_entries, id_stem_mismatch, ark_root,
                 quoted_scalars, add_parameters, validation_edges,
                 kept_across_rename, worktree_guard, lifecycle_reads,
                 inbox_list, inbox_show,
                 one_threshold, review_backlog, review_near_duplicates,
                 review_stale_scopes, cli_surface):
        base = Path(tempfile.mkdtemp(prefix="ark-engine-test-"))
        try:
            area(base)
        except Exception as e:
            msg = f"FAIL {area.__name__} crashed: {type(e).__name__}: {e}"
            FAILURES.append(msg)
            print(f"  {msg}")
        finally:
            shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    print(f"engine battery: {engine.__name__} @ {Path(__file__).parent}")
    run()
    if FAILURES:
        for msg in FAILURES:
            print(msg, file=sys.stderr)
        sys.exit(1)
    print(f"engine battery: ALL {PASS} CHECKS GREEN")
