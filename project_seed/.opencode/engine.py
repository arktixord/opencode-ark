#!/usr/bin/env python3
"""engine.py — shared lexical engine for the knowledge base (ark_kb) and the toolbox
(ark_tb) of the opencode-ark scaffold. Everything lives under .opencode/.

Canonical stores are plain markdown (git-versioned); each SQLite database in
.opencode/.memory/ is a content-hash-synced, fully rebuildable cache. Stdlib only.

Two store adapters:
- KB: every .opencode/knowledge/<type>/*.md file is an entry (id = file stem).
- TB: every .opencode/toolbox/<name>/ directory is a tool entry; USEME.md (when
  to use) and README.md (how to use) are both indexed with per-file lines.
"""
import datetime
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import unicodedata
from pathlib import Path

KB_TYPES = ["lesson", "gotcha", "decision", "pattern", "fact"]
# unique id prefixes: naive kind[:2] collided between decision/debt ("de")
ID_PREFIXES = {"lesson": "le", "gotcha": "go", "decision": "dc",
               "pattern": "pa", "fact": "fa"}
SIM_THRESHOLD = 0.35   # one threshold for similar, dup_check and the inbox hints (BL-737)
TOP_DEFAULT = 5
STATUSES = ["active", "superseded", "deprecated", "archived"]        # AD-6
INACTIVE_STATUSES = ("superseded", "deprecated", "archived")          # hidden by default (BL-107)
INDEX_FORMAT = 5  # bump when the stored index layout changes (forces one re-index)
NEAR_DUP_CAP = 2000   # above this many active entries the pairwise check is skipped (C-2)
NEAR_DUP_TOP = 20
CONSOLIDATION_INTERVAL = datetime.timedelta(days=7)   # "weekly" = 7 x 24 h (A-7)
SENT_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")
WORD_RE = re.compile(r"[0-9a-zа-яё]+")
ITEM_RE = re.compile(r'''^[^\s,\[\]{}"':#&*!|>%@`]+$''')  # one tag/scope item (C-0)
INBOX_REL = ".opencode/kb-inbox"
PROPOSAL_NAME_RE = re.compile(r"^pr-\d{8}-[a-z0-9]+(?:-[a-z0-9]+)*\.md$")   # BL-202
PROPOSAL_ACTIONS = ("new", "extend", "flag")

RU_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu",
    "я": "ya",
}


class StoreConfig:
    """Where a store lives and how its entries are laid out."""

    def __init__(self, store_rel, db_name, kinds):
        self.store_rel = store_rel      # e.g. ".opencode/knowledge"
        self.db_name = db_name          # e.g. "kb.db"
        self.kinds = kinds              # valid entry kinds


KB = StoreConfig(".opencode/knowledge", "kb.db", KB_TYPES)
TB = StoreConfig(".opencode/toolbox", "tb.db", ["tool"])


# ---------- basic utilities ----------

def find_root(start: Path) -> Path:
    """Project root: $ARK_ROOT when it names an existing directory, else the
    nearest ancestor with .git or AGENTS.md, else cwd."""
    override = os.environ.get("ARK_ROOT")
    if override and Path(override).is_dir():
        return Path(override).resolve()
    p = start.resolve()
    for cand in [p, *p.parents]:
        if (cand / ".git").exists() or (cand / "AGENTS.md").exists():
            return cand
    return p


def tokenize(text: str):
    """Tokens + naive stem variants (for RU/EN morphology: words of 7+ chars)."""
    out = []
    for w in WORD_RE.findall(text.lower()):
        out.append(w)
        if len(w) >= 7:
            out.append(w[:-2])       # naive inflection stem
        if w.endswith("s") and len(w) >= 5 and not w.endswith("ss"):
            out.append(w[:-1])       # plural -s (both index and query sides)
    return out


def translit(s: str) -> str:
    s = s.lower()
    s = "".join(RU_MAP.get(ch, ch) for ch in s)
    s = unicodedata.normalize("NFKD", s)
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return re.sub(r"-{2,}", "-", s).strip("-")


def slugify(text: str, max_words: int = 6, maxlen: int = 48) -> str:
    words = [w for w in translit(text).split("-") if w][:max_words]
    return "-".join(words)[:maxlen].strip("-")


def _unquote(v: str) -> str:
    r"""One layer of matching quotes (BL-736): "…" turns \" into " and \\ into \;
    '…' loses the pair only. Anything else is returned stripped, brackets included."""
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == '"':
        inner, out, i = v[1:-1], [], 0
        while i < len(inner):
            if inner[i] == "\\" and i + 1 < len(inner) and inner[i + 1] in '"\\':
                out.append(inner[i + 1])
                i += 2
                continue
            out.append(inner[i])
            i += 1
        return "".join(out)
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1]
    return v


def _items(v: str):
    """tags/scope value: one surrounding [] pair, split on commas, per-item quotes."""
    v = v.strip()
    if v.startswith("[") and v.endswith("]"):
        v = v[1:-1]
    return [item for item in (_unquote(part) for part in v.split(",")) if item]


def parse_frontmatter(text: str):
    """→ (meta, body, head). head["lines"] = file lines before the body (the
    frontmatter block and blank separators): body line k is file line lines + k
    (BL-701). head["title_line"] = file line of the title: key, or None.
    head["ok"] = True only for a closed frontmatter block of key: value lines (C-1)."""
    lines = text.split("\n")
    meta, title_line, start, ok = {}, None, 0, False
    if lines and lines[0].rstrip() == "---":
        fence = next((j for j in range(1, len(lines)) if lines[j].rstrip() == "---"), None)
        if fence is not None:
            ok = True
            for idx in range(1, fence):
                raw = lines[idx].strip()
                if ":" in raw:
                    k, v = raw.split(":", 1)
                    k = k.strip()
                    meta[k] = ", ".join(_items(v)) if k in ("tags", "scope") else _unquote(v)
                    if k == "title" and title_line is None:
                        title_line = idx + 1
                elif raw:
                    ok = False
            start = fence + 1
    while start < len(lines) and not lines[start].strip():
        start += 1
    body = "\n".join(lines[start:]).rstrip()
    return meta, body, {"lines": start, "title_line": title_line, "ok": ok}


def split_sentences(body: str):
    """[(1-based line no, sentence)]; headings/blank lines are skipped."""
    result = []
    for i, line in enumerate(body.splitlines(), start=1):
        stripped = line.strip().lstrip("#").strip()
        if not stripped:
            continue
        for sent in SENT_SPLIT_RE.split(stripped):
            sent = sent.strip()
            if len(sent) >= 3:
                result.append((i, sent))
    return result


def tfidf_vector(text: str):
    vec = {}
    for t in tokenize(text):
        if len(t) <= 2:  # noisy short tokens
            continue
        vec[t] = vec.get(t, 0) + 1
    return vec


def similarity(v1, v2):
    """0.5*cosine + 0.5*containment — more robust than pure cosine on short texts."""
    common = set(v1) & set(v2)
    if not common:
        return 0.0
    num = sum(v1[t] * v2[t] for t in common)
    d1 = math.sqrt(sum(x * x for x in v1.values()))
    d2 = math.sqrt(sum(x * x for x in v2.values()))
    cos = num / (d1 * d2) if d1 and d2 else 0.0
    containment = len(common) / min(len(v1), len(v2))
    return 0.5 * cos + 0.5 * containment


def _entry_text(c):
    """Title plus all indexed sentences of a corpus entry — the text vectors compare."""
    return c["title"] + " " + " ".join(s for lst in c["sents"].values() for _, s in lst)


# ---------- entry adapters ----------

def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def iter_kb_entries(root: Path, unreadable=None):
    """KB: one entry per *.md file under .opencode/knowledge."""
    kdir = root / KB.store_rel
    if not kdir.is_dir():
        return
    for f in sorted(kdir.rglob("*.md")):
        try:
            text = f.read_text(encoding="utf-8")
        except FileNotFoundError:  # vanished between listing and reading
            continue
        except (OSError, ValueError):  # incl. UnicodeDecodeError
            if unreadable is not None:
                unreadable.append(f.relative_to(kdir).as_posix())
            continue
        meta, body, head = parse_frontmatter(text)
        kind = meta.get("type") or (f.parent.name if f.parent.name in KB_TYPES else "")
        rel = f.relative_to(kdir).as_posix()
        yield {
            "id": meta.get("id") or f.stem,
            "kind": kind if kind in KB_TYPES else "fact",
            "title": meta.get("title") or f.stem.replace("-", " "),
            "date": meta.get("date", ""),
            "tags": [t.strip() for t in meta.get("tags", "").split(",") if t.strip()],
            "scope": [t.strip() for t in meta.get("scope", "").split(",") if t.strip()],
            "source": meta.get("source", ""),
            "status": meta.get("status", "").strip() or "active",
            "review_by": meta.get("review_by", ""),
            "verified": meta.get("verified", ""),
            "superseded_by": meta.get("superseded_by", ""),
            "sources": [(rel, body, head["lines"])],
            "title_line": head["title_line"] or 1,
            "path": rel,
            "hash": _hash(text),
        }


def iter_tb_entries(root: Path, unreadable=None):
    """TB: one entry per tool directory; USEME.md + README.md are indexed."""
    tdir = root / TB.store_rel
    if not tdir.is_dir():
        return
    for d in sorted(p for p in tdir.iterdir() if p.is_dir()):
        sources, texts, tags = [], [], []
        kind, status = "tool", "active"  # per-directory defaults (F3)
        for fname in ("USEME.md", "README.md"):
            f = d / fname
            if not f.exists():
                continue
            try:
                text = f.read_text(encoding="utf-8")
            except FileNotFoundError:  # vanished between listing and reading
                continue
            except (OSError, ValueError):
                if unreadable is not None:
                    unreadable.append(f"{d.name}/{fname}")
                continue
            # the card hash covers the file name too, so a renamed card file
            # (USEME.md -> README.md, identical bytes) is a change, not unchanged
            texts.append(f"{d.name}/{fname}\n{text}")
            meta, body, head = parse_frontmatter(text)
            if fname == "USEME.md":
                tags = [t.strip() for t in meta.get("tags", "").split(",") if t.strip()]
                kind = meta.get("kind") or "tool"
                if kind not in ("tool", "runbook"):
                    kind = "tool"
                status = meta.get("status") or (
                    "candidate" if kind == "runbook" else "active")
            sources.append((f"{d.name}/{fname}", body, head["lines"]))
        if not sources:
            continue
        yield {
            "id": d.name,
            "kind": kind,
            "status": status,
            "title": d.name,
            "date": "",
            "tags": tags,
            "scope": [],
            "source": "",
            "sources": sources,
            "title_line": 1,
            "path": d.name,
            "hash": _hash("\n".join(texts)),
        }


# ---------- database layer ----------

def connect(root: Path, cfg: StoreConfig):
    dbdir = root / ".opencode" / ".memory"
    dbdir.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(dbdir / cfg.db_name, timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS entries(
            id TEXT PRIMARY KEY, kind TEXT, title TEXT, date TEXT,
            tags TEXT, scope TEXT, source TEXT, mtime REAL);
        CREATE TABLE IF NOT EXISTS sentences(
            no INTEGER PRIMARY KEY, id TEXT, src TEXT, line INTEGER, text TEXT);
        CREATE INDEX IF NOT EXISTS idx_sent_id ON sentences(id);
        CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS usage(
            id TEXT PRIMARY KEY, shown INTEGER DEFAULT 0, requests INTEGER DEFAULT 0,
            failures INTEGER DEFAULT 0, last_used TEXT, last_feedback TEXT);
        """
    )
    try:  # migrate pre-usage databases
        db.execute("ALTER TABLE entries ADD COLUMN status TEXT NOT NULL DEFAULT ''")
    except sqlite3.OperationalError:
        pass
    try:  # migrate pre-hash databases (content-hash sync, BL-711)
        db.execute("ALTER TABLE entries ADD COLUMN path TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        db.execute("ALTER TABLE entries ADD COLUMN hash TEXT")
    except sqlite3.OperationalError:
        pass
    try:  # migrate pre-lifecycle databases (BL-101…108)
        db.execute("ALTER TABLE entries ADD COLUMN review_by TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        db.execute("ALTER TABLE entries ADD COLUMN verified TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        db.execute("ALTER TABLE entries ADD COLUMN superseded_by TEXT")
    except sqlite3.OperationalError:
        pass
    return db


def _kept_unreadable(path, id_, unreadable, cfg):
    """True when an indexed entry not yielded this sync has an unreadable file.

    Known limit of BL-713: the match is by the stored path, so a file that is
    renamed WHILE it is unreadable is not recognised — its id cannot be read —
    and the entry is removed with its usage row. A rename before the file turns
    unreadable, and an unreadable entry across a rebuild, are covered."""
    if cfg is KB:
        if path:
            return path in unreadable
        # legacy row indexed before path was stored: fall back to the file stem
        return any(Path(u).stem == id_ for u in unreadable)
    dir_name = path or id_
    return any(u.split("/")[0] == dir_name for u in unreadable)


def sync(db, root: Path, cfg: StoreConfig, force=False):
    """Incremental index sync with the canonical store. Returns the counters and
    warnings of C-2: {added, updated, removed, unchanged, duplicate_ids,
    unreadable, id_stem_mismatch}."""
    unreadable = []
    entries = list(iter_kb_entries(root, unreadable) if cfg is KB
                   else iter_tb_entries(root, unreadable))
    indexed = {row[0]: (row[1], row[2]) for row in
               db.execute("SELECT id, path, hash FROM entries")}
    fmt = db.execute("SELECT v FROM meta WHERE k='index_format'").fetchone()
    if not fmt or fmt[0] != str(INDEX_FORMAT):
        force = True
    added = updated = removed = unchanged = 0
    seen, dupes, mismatches = set(), [], []
    for e in entries:
        if e["id"] in seen:
            dupes.append(e["id"])  # same id twice (e.g. hand-copied file): index once
            continue
        seen.add(e["id"])
        if cfg is KB and Path(e["path"]).stem != e["id"]:
            mismatches.append(e["id"])  # id: beats the file stem; reported, never fixed (BL-114)
        prev = indexed.get(e["id"])
        if prev and not force and prev[0] == e["path"] and prev[1] == e["hash"]:
            unchanged += 1          # same file, same content: a checkout or touch is not an update (BL-712)
            continue
        if prev:
            updated += 1            # content changed (even with an identical mtime), the file moved or was renamed, or a pre-hash cache row
        else:
            added += 1
        db.execute("DELETE FROM sentences WHERE id=?", (e["id"],))
        db.execute(
            "INSERT OR REPLACE INTO entries"
            "(id, kind, title, date, tags, scope, source, status,"
            " review_by, verified, superseded_by, path, hash)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (e["id"], e["kind"], e["title"], e["date"], ",".join(e["tags"]),
             ",".join(e["scope"]), e["source"], e.get("status", ""),
             e.get("review_by", ""), e.get("verified", ""),
             e.get("superseded_by", ""), e["path"], e["hash"]),
        )
        rows = []
        if e["sources"]:
            # title row: title-only queries must find the entry even when the
            # keywords never appear in the body; line = title: file line (BL-702)
            rows.append((e["id"], e["sources"][0][0], e["title_line"], e["title"]))
        for src, body, offset in e["sources"]:
            for ln, sent in split_sentences(body):
                rows.append((e["id"], src, offset + ln, sent))  # file line (BL-701)
        db.executemany("INSERT INTO sentences(id, src, line, text) VALUES(?,?,?,?)", rows)
    for id_, (path, _h) in indexed.items():
        if id_ in seen:
            continue
        if _kept_unreadable(path, id_, unreadable, cfg):
            # the file could not be verified: drop the hash so the entry is
            # re-indexed when it becomes readable again (BL-713)
            db.execute("UPDATE entries SET hash=NULL WHERE id=?", (id_,))
            continue  # stays searchable with its usage row until the file is readable again (BL-713)
        db.execute("DELETE FROM sentences WHERE id=?", (id_,))
        db.execute("DELETE FROM entries WHERE id=?", (id_,))
        db.execute("DELETE FROM usage WHERE id=?", (id_,))
        removed += 1
    warnings = {"duplicate_ids": dupes, "unreadable": unreadable,
                "id_stem_mismatch": mismatches}
    db.execute("INSERT OR REPLACE INTO meta VALUES('index_format', ?)",
               (str(INDEX_FORMAT),))
    db.execute("INSERT OR REPLACE INTO meta VALUES('last_sync', ?)",
               (datetime.datetime.now().isoformat(timespec="seconds"),))
    db.execute("INSERT OR REPLACE INTO meta VALUES('sync_warnings', ?)",
               (json.dumps(warnings) if any(warnings.values()) else "",))
    db.commit()
    return {"added": added, "updated": updated, "removed": removed,
            "unchanged": unchanged, **warnings}


def rebuild(db, root: Path, cfg: StoreConfig):
    # usage counters are not derivable from the canonical MD — preserve them
    db.execute("CREATE TEMP TABLE IF NOT EXISTS usage_backup AS SELECT * FROM usage")
    db.execute("DELETE FROM usage_backup")
    db.execute("INSERT INTO usage_backup SELECT * FROM usage")
    # an entry whose file is unreadable cannot be re-derived from markdown:
    # keep its row (and usage) exactly as sync does (BL-713)
    unreadable = []
    list(iter_kb_entries(root, unreadable) if cfg is KB
         else iter_tb_entries(root, unreadable))
    keep = [id_ for id_, path in db.execute("SELECT id, path FROM entries")
            if _kept_unreadable(path, id_, unreadable, cfg)]
    if keep:
        marks = ",".join("?" * len(keep))
        db.execute(f"DELETE FROM sentences WHERE id NOT IN ({marks})", keep)
        db.execute(f"DELETE FROM entries WHERE id NOT IN ({marks})", keep)
        # kept rows were not verified against markdown: re-index them once readable
        db.execute(f"UPDATE entries SET hash=NULL WHERE id IN ({marks})", keep)
    else:
        db.execute("DELETE FROM sentences")
        db.execute("DELETE FROM entries")
    db.commit()
    # BL-502: a rebuilt cache has no consolidation marker; consolidation is due again
    db.execute("DELETE FROM meta WHERE k='last_consolidation'")
    res = sync(db, root, cfg, force=True)
    db.execute(
        "INSERT INTO usage(id, shown, requests, failures, last_used, last_feedback)"
        " SELECT id, shown, requests, failures, last_used, last_feedback"
        " FROM usage_backup WHERE true"
        " ON CONFLICT(id) DO UPDATE SET"
        " shown = MAX(usage.shown, excluded.shown),"
        " requests = MAX(usage.requests, excluded.requests),"
        " failures = MAX(usage.failures, excluded.failures),"
        " last_used = MAX(usage.last_used, excluded.last_used)")
    db.execute("DELETE FROM usage WHERE id NOT IN (SELECT id FROM entries)")
    db.execute("DROP TABLE usage_backup")
    db.commit()
    return res


# ---------- lexical engine ----------

def _load_corpus(db, cfg=None, kind=None, tag=None, include_inactive=False):
    corpus = []
    for (id_, k, title, tags, status, review_by, verified,
         superseded_by) in db.execute(
            "SELECT id, kind, title, tags, status, review_by, verified,"
            " superseded_by FROM entries"):
        if kind and k != kind:
            continue
        if tag and tag not in [t.strip() for t in tags.split(",") if t.strip()]:
            continue
        if cfg is KB and not include_inactive and is_inactive(status):
            continue
        sents = {}
        for src, line, text in db.execute(
                "SELECT src, line, text FROM sentences WHERE id=?", (id_,)):
            sents.setdefault(src, []).append((line, text))
        corpus.append({"id": id_, "kind": k, "title": title, "tags": tags,
                       "status": status or "", "review_by": review_by or "",
                       "verified": verified or "",
                       "superseded_by": superseded_by or "", "sents": sents})
    return corpus


def bump_usage(db, ids, field):
    """Increment a usage counter (shown|requests) for the given entry ids."""
    if field not in ("shown", "requests") or not ids:
        return
    now = datetime.datetime.now().isoformat(timespec="seconds")
    col = field  # whitelisted above
    init_shown = 1 if col == "shown" else 0
    init_req = 1 if col == "requests" else 0
    for id_ in ids:
        db.execute(
            "INSERT INTO usage(id, shown, requests, failures, last_used)"
            f" VALUES(?, {init_shown}, {init_req}, 0, ?)"
            " ON CONFLICT(id) DO UPDATE SET "
            f"{col} = usage.{col} + 1, last_used = excluded.last_used",
            (id_, now))
    db.commit()


def record_feedback(db, id_, outcome, reason=""):
    """Record a usage outcome report: ok | failed (a failure must say why)."""
    if outcome not in ("ok", "failed"):
        raise ValueError("outcome must be 'ok' or 'failed'")
    if outcome == "failed" and not reason.strip():
        raise ValueError("a failure report must include the reason "
                         "(which step failed, what happened)")
    if not db.execute("SELECT 1 FROM entries WHERE id=?", (id_,)).fetchone():
        raise ValueError(f"unknown entry: {id_}")
    now = datetime.datetime.now().isoformat(timespec="seconds")
    fb = json.dumps({"ts": now, "outcome": outcome, "reason": reason.strip()},
                    ensure_ascii=False)
    db.execute(
        "INSERT INTO usage(id, shown, requests, failures, last_used, last_feedback)"
        " VALUES(?, 0, 0, 0, ?, ?)"
        " ON CONFLICT(id) DO UPDATE SET"
        " failures = usage.failures + (1 = ?), last_used = excluded.last_used,"
        " last_feedback = excluded.last_feedback",
        (id_, now, fb, 1 if outcome == "failed" else 0))
    db.commit()
    return usage_of(db, id_)


def usage_of(db, id_):
    row = db.execute("SELECT shown, requests, failures, last_used, last_feedback"
                     " FROM usage WHERE id=?", (id_,)).fetchone()
    if row is None:
        return {"id": id_, "shown": 0, "requests": 0, "failures": 0,
                "last_used": None, "last_feedback": None}
    return {"id": id_, "shown": row[0], "requests": row[1], "failures": row[2],
            "last_used": row[3],
            "last_feedback": json.loads(row[4]) if row[4] else None}


def search(db, root: Path, cfg: StoreConfig, query, kind=None, tag=None,
           top=TOP_DEFAULT, include_inactive=False):
    """BM25 over sentences (k1=1.5, b=0.75) + title/tags boost."""
    try:
        top = max(1, min(int(top), 20))
    except (TypeError, ValueError):
        top = TOP_DEFAULT
    qterms = set(tokenize(query))
    if not qterms:
        return []
    corpus = _load_corpus(db, cfg, kind, tag, include_inactive)
    flat = [(c["id"], src, ln, s) for c in corpus for src, lst in c["sents"].items()
            for ln, s in lst]
    if not flat:
        return []
    N = len(flat)
    df, tf_maps = {}, []
    for id_, src, ln, s in flat:
        tf = {}
        for t in tokenize(s):
            tf[t] = tf.get(t, 0) + 1
        tf_maps.append((id_, src, ln, len(tf), tf))
        for t in tf:
            df[t] = df.get(t, 0) + 1
    avglen = sum(m[3] for m in tf_maps) / N
    k1, b = 1.5, 0.75

    def idf(t):
        return math.log(1 + (N - df.get(t, 0) + 0.5) / (df.get(t, 0) + 0.5))

    best = {}
    for (id_, src, ln, slen, tf), (_, _, _, sent) in zip(tf_maps, flat):
        sc = 0.0
        for t in qterms:
            if t in tf:
                denom = tf[t] + k1 * (1 - b + b * slen / avglen)
                sc += (tf[t] * (k1 + 1)) / denom * idf(t)
        if sc > 0 and (id_ not in best or sc > best[id_][0]):
            best[id_] = (sc, src, ln, sent)
    results = []
    for c in corpus:
        if c["id"] not in best:
            continue
        s_score, src, line, sent = best[c["id"]]
        title_terms = set(tokenize(c["title"]))
        tag_terms = set(tokenize(c["tags"]))
        total = s_score * (1 + 0.3 * len(qterms & title_terms)
                           + 0.5 * len(qterms & tag_terms))
        hit = {
            "id": c["id"], "kind": c["kind"], "title": c["title"],
            "status": c.get("status", ""),
            "path": f"{cfg.store_rel}/{src}", "line": line,
            "score": round(total, 4), "snippet": sent[:240],
        }
        if cfg is KB:
            hit["review_by"] = c["review_by"] or None
            hit["overdue"] = is_overdue(c["status"], c["review_by"])
        results.append(hit)
    results.sort(key=lambda r: -r["score"])
    top_results = results[:top]
    bump_usage(db, [r["id"] for r in top_results], "shown")
    return top_results


def get_entry(db, root: Path, cfg: StoreConfig, id_):
    row = db.execute("SELECT kind, status, review_by, verified, superseded_by"
                     " FROM entries WHERE id=?", (id_,)).fetchone()
    if not row:
        return None
    files = {}
    for src in [r[0] for r in db.execute(
            "SELECT DISTINCT src FROM sentences WHERE id=?", (id_,))]:
        f = root / cfg.store_rel / src
        try:
            files[src] = f.read_text(encoding="utf-8")
        except FileNotFoundError:
            files[src] = "(missing)"
        except (OSError, ValueError):
            files[src] = "(unreadable)"
    bump_usage(db, [id_], "requests")
    entry = {"id": id_, "kind": row[0], "status": row[1] or "",
             "usage": usage_of(db, id_), "files": files}
    if cfg is KB:
        entry["review_by"] = row[2] or None
        entry["verified"] = row[3] or None
        entry["superseded_by"] = row[4] or None
        entry["overdue"] = is_overdue(row[1] or "", row[2] or "")
    return entry


def list_entries(db, kind=None, tag=None, include_inactive=False, cfg=None):
    rows = _load_corpus(db, cfg, kind, tag, include_inactive)
    out = []
    for r in sorted(rows, key=lambda r: (r["kind"], r["id"])):
        u = usage_of(db, r["id"])
        item = {"id": r["id"], "kind": r["kind"], "status": r.get("status", ""),
                "title": r["title"], "requests": u["requests"],
                "failures": u["failures"]}
        if cfg is KB:
            item["review_by"] = r.get("review_by") or None
            item["overdue"] = is_overdue(r.get("status", ""),
                                         r.get("review_by", ""))
        out.append(item)
    return out


def similar(db, root: Path, cfg: StoreConfig, id_, threshold=SIM_THRESHOLD):
    corpus = _load_corpus(db, cfg, include_inactive=True)
    target = next((c for c in corpus if c["id"] == id_), None)
    if target is None:
        return None
    tvec = tfidf_vector(_entry_text(target))
    scored = []
    for c in corpus:
        if c["id"] == id_:
            continue
        sim = similarity(tvec, tfidf_vector(_entry_text(c)))
        if sim >= threshold:
            scored.append({"id": c["id"], "similarity": round(sim, 2),
                           "title": c["title"], "status": c["status"]})
    scored.sort(key=lambda x: -x["similarity"])
    return scored[:10]


def dup_check(db, root: Path, cfg: StoreConfig, new_text, exclude_id=None):
    vec = tfidf_vector(new_text)
    hits = []
    for c in _load_corpus(db, cfg, include_inactive=True):
        if c["id"] == exclude_id:
            continue
        sim = similarity(vec, tfidf_vector(_entry_text(c)))
        if sim >= SIM_THRESHOLD:
            hits.append({"id": c["id"], "similarity": round(sim, 2),
                         "title": c["title"], "status": c["status"]})
    hits.sort(key=lambda w: -w["similarity"])
    return hits[:3]


def stats(db, root: Path, cfg: StoreConfig):
    by_kind, tag_counts, by_status = {}, {}, {}
    overdue = 0
    n_sent = db.execute("SELECT COUNT(*) FROM sentences").fetchone()[0]
    for id_, kind, tags, status, review_by in db.execute(
            "SELECT id, kind, tags, status, review_by FROM entries"):
        by_kind[kind] = by_kind.get(kind, 0) + 1
        for t in [x.strip() for x in tags.split(",") if x.strip()]:
            tag_counts[t] = tag_counts.get(t, 0) + 1
        if cfg is KB:
            st = (status or "").strip() or "active"
            by_status[st] = by_status.get(st, 0) + 1
            if is_overdue(st, review_by or ""):
                overdue += 1
    last = db.execute("SELECT v FROM meta WHERE k='last_sync'").fetchone()
    sw = db.execute("SELECT v FROM meta WHERE k='sync_warnings'").fetchone()
    sync_warnings = None
    if sw and sw[0]:
        try:
            parsed = json.loads(sw[0])
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            sync_warnings = parsed
    total_requests = db.execute(
        "SELECT COALESCE(SUM(requests), 0) FROM usage").fetchone()[0]
    flagged = db.execute(
        "SELECT COUNT(*) FROM usage WHERE failures > 0").fetchone()[0]
    top_requested = [{"id": r[0], "requests": r[1], "failures": r[2]} for r in
                     db.execute("SELECT id, requests, failures FROM usage"
                                " ORDER BY requests DESC LIMIT 5")]
    result = {
        "root": str(root), "store": cfg.store_rel,
        "entries": sum(by_kind.values()), "sentences": n_sent,
        "by_kind": by_kind,
        "top_tags": dict(sorted(tag_counts.items(), key=lambda kv: -kv[1])[:10]),
        "usage": {"total_requests": total_requests,
                  "entries_with_failures": flagged,
                  "top_requested": top_requested},
        "last_sync": last[0] if last else None,
        "sync_warnings": sync_warnings,
        "db": str(root / ".opencode" / ".memory" / cfg.db_name),
    }
    if cfg is KB:
        result["by_status"] = by_status
        result["overdue"] = overdue
        inbox = root / INBOX_REL
        result["inbox_pending"] = sum(
            1 for p in inbox.iterdir() if _is_proposal(p)
        ) if inbox.is_dir() else 0
    return result


# ---------- proposals inbox ----------

def _proposal_record(root: Path, db, path: Path):
    """One proposal file → (record, body, meta). Problems are data in the record (C-2)."""
    rec = {"id": path.stem, "path": path.relative_to(root).as_posix(), "type": None,
           "title": None, "by": None, "date": None, "action": None, "target": None,
           "tags": [], "scope": [], "review_by": None, "errors": [], "warnings": [],
           "possible_duplicates": []}
    errors, warnings = rec["errors"], rec["warnings"]
    if not PROPOSAL_NAME_RE.match(path.name):
        warnings.append("bad_name")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        errors.append("unreadable")
        return rec, "", {}
    meta, body, head = parse_frontmatter(text)
    if not head["ok"]:
        errors.append("bad_frontmatter")
        return rec, body, meta
    kind = meta.get("type", "")
    if not kind:
        errors.append("missing_type")
    elif kind not in KB_TYPES:
        errors.append("invalid_type")
    rec["type"] = kind or None
    title = meta.get("title", "")
    if not title.strip():
        errors.append("missing_title")
    rec["title"] = title or None
    by = meta.get("by", "")
    if not by.strip():
        errors.append("missing_by")
    rec["by"] = by or None
    date = meta.get("date", "")
    if not date:
        errors.append("missing_date")
    elif _parse_date(date) is None:
        errors.append("invalid_date")
    rec["date"] = date or None
    if not meta.get("evidence", "").strip():
        errors.append("missing_evidence")
    action = meta.get("action") or "new"
    if action not in PROPOSAL_ACTIONS:
        errors.append("invalid_action")
    rec["action"] = action
    target = meta.get("target", "")
    if action in ("extend", "flag"):
        if not target:
            errors.append("missing_target")
        else:
            row = db.execute("SELECT status FROM entries WHERE id=?", (target,)).fetchone()
            if row is None:
                errors.append("unknown_target")
            elif is_inactive(row[0]):
                warnings.append("target_inactive")
    rec["target"] = target or None
    rec["tags"] = [t.strip() for t in meta.get("tags", "").split(",") if t.strip()]
    rec["scope"] = [t.strip() for t in meta.get("scope", "").split(",") if t.strip()]
    review_by = meta.get("review_by", "")
    if review_by and _parse_date(review_by) is None:
        warnings.append("invalid_review_by")
    elif kind == "fact" and not review_by:
        warnings.append("review_by_missing")
    rec["review_by"] = review_by or None
    rec["possible_duplicates"] = dup_check(db, root, KB, f"{title} {body}".strip())
    return rec, body, meta


def _is_proposal(path: Path):
    """A pending proposal file: a non-hidden *.md file directly in the inbox
    (BL-201). One definition for inbox list, inbox show and stats.inbox_pending."""
    return path.is_file() and path.suffix == ".md" and not path.name.startswith(".")


def inbox_list(db, root: Path):
    """Pending proposals, oldest first, with validation and duplicate hints (C-2)."""
    inbox = root / INBOX_REL
    proposals, ignored, rejected_ids = [], [], []
    if inbox.is_dir():
        for p in sorted(inbox.iterdir(), key=lambda q: q.name):
            if p.name.startswith("."):
                continue  # .gitkeep and friends are infrastructure, not proposals or strays
            if p.is_dir():
                if p.name == "rejected":
                    rejected_ids = sorted(q.stem for q in p.iterdir()
                                          if q.is_file() and q.suffix == ".md")
                else:
                    ignored.append(p.name)
            elif _is_proposal(p):
                proposals.append(_proposal_record(root, db, p)[0])
            else:
                ignored.append(p.name)
    proposals.sort(key=lambda r: (r["date"] or "", r["id"]))
    return {"inbox": INBOX_REL, "pending": len(proposals), "rejected": len(rejected_ids),
            "proposals": proposals, "rejected_ids": rejected_ids, "ignored": ignored}


def inbox_show(db, root: Path, id_):
    """One proposal by id, pending before rejected/, with its body (C-2)."""
    if not id_ or "/" in id_ or "\\" in id_ or ".." in id_:
        raise ValueError(f"invalid proposal id: {id_!r}")
    inbox = root / INBOX_REL
    pending = inbox / f"{id_}.md"
    rejected = inbox / "rejected" / f"{id_}.md"
    if _is_proposal(pending):
        path, in_rejected = pending, False
    elif rejected.is_file():
        path, in_rejected = rejected, True
    else:
        raise ValueError(f"proposal {id_} not found")
    rec, body, meta = _proposal_record(root, db, path)
    rec["body"] = body
    if in_rejected:
        rec["resolution"] = meta.get("resolution") or None
        rec["rejected_by"] = meta.get("rejected_by") or None
        rec["rejected_on"] = meta.get("rejected_on") or None
        rec["reason"] = meta.get("reason") or None
    return rec


# ---------- consolidation ----------

def _looks_like_path(item):
    """A scope item naming a repository path (C-2): starts with '.' or a letter and
    contains '/' or '.'; home paths and URLs never are."""
    if item.startswith("~") or "://" in item:
        return False
    return (item[0] == "." or item[0].isalpha()) and ("/" in item or "." in item)


def _lifecycle_errors(rows):
    """[{id, code, detail}] for every lifecycle rule, ordered by id then code (C-2)."""
    ids = {r[0] for r in rows}
    out = []
    for id_, kind, status, review_by, verified, superseded_by, path in rows:
        found = []
        if status not in STATUSES:
            found.append(("invalid_status", f"status: {status}"))                     # BL-102
        if status == "superseded" and not superseded_by:
            found.append(("superseded_without_by", "status: superseded without superseded_by"))
        if superseded_by and superseded_by not in ids:
            found.append(("dangling_superseded_by", f"superseded_by: {superseded_by}"))
        if superseded_by and status != "superseded":
            found.append(("stray_superseded_by", f"superseded_by: {superseded_by} on status: {status}"))
        if kind == "fact" and not review_by:
            found.append(("fact_without_review_by", "type: fact without review_by"))  # BL-110
        if review_by and _parse_date(review_by) is None:
            found.append(("invalid_review_by", f"review_by: {review_by}"))
        if verified and _parse_date(verified) is None:
            found.append(("invalid_verified", f"verified: {verified}"))
        if path and Path(path).stem != id_:
            found.append(("id_stem_mismatch", f"id: {id_} in {path}"))                # BL-114
        out.extend({"id": id_, "code": code, "detail": detail} for code, detail in found)
    out.sort(key=lambda e: (e["id"], e["code"]))
    return out


def _near_duplicates(db, active_ids):
    """The 20 most similar pairs of active entries at or above SIM_THRESHOLD, or
    (None, reason) above the cap (BL-507, C-2). Vectors, key sets and norms are
    built once per run; the pair pass is quadratic, which the cap bounds."""
    if len(active_ids) > NEAR_DUP_CAP:
        return None, f"too many active entries (> {NEAR_DUP_CAP})"
    wanted = set(active_ids)
    prepared = {}
    for c in _load_corpus(db, KB, include_inactive=True):
        if c["id"] in wanted:
            vec = tfidf_vector(_entry_text(c))
            prepared[c["id"]] = (vec, vec.keys(), math.sqrt(sum(x * x for x in vec.values())))
    ids = sorted(prepared)
    pairs = []
    for i, a in enumerate(ids):
        va, keys_a, norm_a = prepared[a]
        for b in ids[i + 1:]:
            vb, keys_b, norm_b = prepared[b]
            common = keys_a & keys_b
            if not common:
                continue
            num = sum(va[t] * vb[t] for t in common)
            sim = 0.5 * num / (norm_a * norm_b) + 0.5 * len(common) / min(len(va), len(vb))
            if sim >= SIM_THRESHOLD:
                pairs.append({"a": a, "b": b, "similarity": round(sim, 2)})
    pairs.sort(key=lambda p: (-p["similarity"], p["a"], p["b"]))
    return pairs[:NEAR_DUP_TOP], None


def _stale_scopes(root, rows):
    """Path-like scope items that do not exist under the root (C-2)."""
    out = []
    for id_, scope in sorted((r[0], r[8] or "") for r in rows):
        missing = [item for item in (x.strip() for x in scope.split(",")) if item
                   and _looks_like_path(item) and not (root / item).exists()]
        if missing:
            out.append({"id": id_, "missing": missing})
    return out


def _marker_stale(last, now):
    """True when the marker is absent, unreadable, not comparable or older than 7 x 24 h (BL-501)."""
    try:
        return now - datetime.datetime.fromisoformat(last) > CONSOLIDATION_INTERVAL
    except (TypeError, ValueError):
        return True


def review(db, root: Path, done=False):
    """The consolidation backlog report (C-2, BL-501); done=True stamps the marker (BL-502)."""
    now = datetime.datetime.now()
    today = datetime.date.today()
    rows = db.execute("SELECT id, kind, title, status, review_by, verified, superseded_by,"
                      " path, scope FROM entries").fetchall()
    by_status, by_kind, overdue = {}, {}, []
    for id_, kind, title, status, review_by, *_ in rows:
        by_status[status or "active"] = by_status.get(status or "active", 0) + 1
        by_kind[kind] = by_kind.get(kind, 0) + 1
        if is_overdue(status, review_by, today):
            overdue.append({"id": id_, "type": kind, "title": title, "review_by": review_by,
                            "days_overdue": (today - _parse_date(review_by)).days})
    overdue.sort(key=lambda e: (e["review_by"], e["id"]))
    inbox = inbox_list(db, root)
    stored = db.execute("SELECT v FROM meta WHERE k='sync_warnings'").fetchone()
    try:
        warnings = json.loads(stored[0]) if stored and stored[0] else {}
    except (TypeError, ValueError):
        warnings = {}
    if not isinstance(warnings, dict):
        warnings = {}
    near, skipped = _near_duplicates(db, {r[0] for r in rows if not is_inactive(r[3])})
    stale = _stale_scopes(root, rows)
    lifecycle = _lifecycle_errors(
        [(r[0], r[1], r[3], r[4], r[5], r[6], r[7]) for r in rows])
    last = (db.execute("SELECT v FROM meta WHERE k='last_consolidation'").fetchone() or [None])[0]
    backlog = {"overdue": len(overdue),
               "lifecycle_errors": len(lifecycle),
               "unreadable": len(warnings.get("unreadable", [])),
               "stale_scopes": len(stale)}
    due = any(backlog.values()) or _marker_stale(last, now)
    if done:
        stamp = now.isoformat(timespec="seconds")
        db.execute("INSERT OR REPLACE INTO meta VALUES('last_consolidation', ?)", (stamp,))
        db.commit()
        last = stamp
        due = any(backlog.values())
    return {
        "generated": now.isoformat(timespec="seconds"), "root": str(root),
        "today": today.isoformat(),
        "counts": {"entries": len(rows), "by_status": by_status, "by_kind": by_kind},
        "inbox": {"pending": inbox["pending"],
                  "invalid": sum(1 for p in inbox["proposals"] if p["errors"]),
                  "decision": sum(1 for p in inbox["proposals"] if p["type"] == "decision")},
        "overdue": overdue, "lifecycle_errors": lifecycle,
        "unreadable": warnings.get("unreadable", []),
        "duplicate_ids": warnings.get("duplicate_ids", []),
        "near_duplicates": near, "near_duplicates_skipped": skipped,
        "stale_scopes": stale, "last_consolidation": last, "backlog": backlog,
        "consolidation_due": due,
    }


# ---------- writers ----------

def _parse_date(value):
    """datetime.date for a strict YYYY-MM-DD calendar date, else None (I-5)."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        return None


def _check_date(field, value):
    """A valid YYYY-MM-DD calendar date, or ValueError naming the field (BL-104)."""
    if _parse_date(value) is None:
        raise ValueError(f"{field} must be a valid YYYY-MM-DD calendar date, got: {value!r}")
    return value


def _check_line(field, value):
    r"""title and source are written as one-line scalars whose reader decodes only
    \" and \\ (BL-735/736): a control character could not round-trip."""
    if any(ord(ch) < 32 for ch in value):
        raise ValueError(f"{field} must not contain control characters (tab, newline, …)")
    return value


def is_inactive(status):
    """superseded / deprecated / archived; any other value, known or not, is visible (BL-102)."""
    return status in INACTIVE_STATUSES


def is_overdue(status, review_by, today=None):
    """A visible entry whose valid review_by is earlier than today (BL-105). Derived, never stored."""
    day = _parse_date(review_by)
    if day is None or is_inactive(status):
        return False
    return day < (today or datetime.date.today())


def kb_add(root: Path, db, kind, title, body, tags="", scope="", source="",
           date=None, review_by=None):
    if (root / ".git").is_file():   # a linked git worktree; entries are created on main only (BL-902)
        raise ValueError("entry creation is disabled inside a linked worktree — "
                         "file a proposal in .opencode/kb-inbox/ and intake it on main")
    if kind not in KB_TYPES:
        raise ValueError(f"unknown kind: {kind}; valid: {', '.join(KB_TYPES)}")
    if not title.strip() or not body.strip():
        raise ValueError("title and body must be non-empty")
    title = re.sub(r"\s+", " ", title.strip()).replace("---", "—")  # keep frontmatter intact
    _check_line("title", title)
    source = (source or "").strip()   # written only when present (C-0); blank is absent
    if source:
        _check_line("source", source)
    date = _check_date("date", datetime.date.today().isoformat()
                       if date is None else date)
    tag_list = [t.strip() for t in tags.split(",") if t.strip()]
    scope_list = [t.strip() for t in scope.split(",") if t.strip()]
    for field, items in (("tags", tag_list), ("scope", scope_list)):
        for item in items:
            if not ITEM_RE.match(item):
                raise ValueError(f"{field} item {item!r} contains YAML-significant "
                                 "characters or inner whitespace")
    if review_by is None and kind == "fact":
        try:
            review_by = (datetime.date.fromisoformat(date)
                         + datetime.timedelta(days=90)).isoformat()  # BL-103
        except OverflowError:
            raise ValueError("review_by would fall beyond the calendar: a fact needs "
                             "date + 90 days") from None
    if review_by is not None:
        review_by = _check_date("review_by", review_by)
    slug = slugify(title) or "entry"
    stem = f"{ID_PREFIXES[kind]}-{date.replace('-', '')}-{slug}"
    kdir = root / KB.store_rel / kind
    kdir.mkdir(parents=True, exist_ok=True)
    path = kdir / f"{stem}.md"
    n = 1
    while path.exists():
        n += 1
        path = kdir / f"{stem}-{n}.md"
    fm = ["---",
          f"id: {path.stem}",
          f"type: {kind}",
          f"title: {json.dumps(title, ensure_ascii=False)}",
          f"tags: [{', '.join(tag_list)}]",
          f"scope: [{', '.join(scope_list)}]",
          f"date: {date}",
          "status: active"]
    if review_by is not None:
        fm.append(f"review_by: {review_by}")
    if source:
        fm.append(f"source: {json.dumps(source, ensure_ascii=False)}")
    fm.append("---")
    path.write_text("\n".join(fm) + "\n\n" + body.strip() + "\n", encoding="utf-8")
    sync(db, root, KB)
    dups = dup_check(db, root, KB, title + " " + body, exclude_id=path.stem)
    return {
        "id": path.stem, "path": path.relative_to(root).as_posix(), "kind": kind,
        "created": True, "status": "active", "review_by": review_by,
        "possible_duplicates": dups,
        "note": "check possible_duplicates: extending an existing entry may be "
                "better than a new one — edit its file directly; the index re-syncs",
    }


def tb_register(root: Path, db, name, purpose, usage="", when="", tags="",
                kind="tool", status=None, preconditions="", escalation="",
                promoted_from="", validated_by="", approved_by=""):
    name = slugify(name, max_words=4, maxlen=32)
    if not name:
        raise ValueError("tool name must be non-empty")
    if kind not in ("tool", "runbook"):
        raise ValueError("kind must be 'tool' or 'runbook'")
    if status and status not in ("candidate", "active", "deprecated"):
        raise ValueError("status must be candidate | active | deprecated")
    status = status or ("candidate" if kind == "runbook" else "active")
    tdir = root / TB.store_rel / name
    if tdir.exists():
        raise ValueError(f"tool already exists: {name}; edit "
                         f".opencode/toolbox/{name}/README.md and USEME.md directly "
                         f"— the index re-syncs automatically")
    tag_list = [t.strip() for t in tags.split(",") if t.strip()]
    fm = ["---",
          f"tags: [{', '.join(tag_list)}]",
          f"kind: {kind}",
          f"status: {status}"]
    if kind == "runbook":
        if promoted_from:
            fm.append(f"promoted_from: {promoted_from.strip()}")
        fm.append(f"validated_by: {(validated_by or 'pending').strip()}")
        if approved_by:
            fm.append(f"approved_by: {approved_by.strip()}")
    fm.append("---")
    useme = fm + ["", f"# When to use `{name}`", "",
                  f"**Purpose:** {purpose.strip()}", "", "Use when:"]
    for line in (when.strip().splitlines() if when and when.strip() else
                 ["(fill in: situations and problems this solves)"]):
        useme.append(f"- {line.strip()}")
    useme += ["", "Not for:", "- (fill in: cases where another tool fits better)", ""]
    readme = [f"# {name}", "", f"`{kind}` (status: {status})", "",
              purpose.strip(), ""]
    if kind == "runbook" and preconditions.strip():
        readme += ["## Preconditions", ""]
        readme += [l.strip() for l in preconditions.strip().splitlines()] + [""]
    readme += ["## " + ("Steps" if kind == "runbook" else "Usage"), ""]
    for line in (usage.strip().splitlines() if usage and usage.strip() else
                 ["(fill in: exact commands / ordered steps)"]):
        readme.append(line)
    if kind == "runbook" and escalation.strip():
        readme += ["", "## Escalation", ""]
        readme += [l.strip() for l in escalation.strip().splitlines()]
    readme.append("")
    tdir.mkdir(parents=True, exist_ok=True)
    (tdir / "USEME.md").write_text("\n".join(useme), encoding="utf-8")
    (tdir / "README.md").write_text("\n".join(readme), encoding="utf-8")
    sync(db, root, TB)
    dups = dup_check(db, root, TB, purpose + " " + when, exclude_id=name)
    return {
        "name": name, "kind": kind, "status": status,
        "path": tdir.relative_to(root).as_posix(),
        "registered": True, "possible_duplicates": dups,
        "note": "fill in the '(fill in…)' placeholders; for runbooks the lead "
                "flips status to active after the promotion gate "
                "(skill-curation, Promotion ladder)",
    }


def out(data):
    print(json.dumps(data, ensure_ascii=False, indent=2))


def err(msg):
    print(json.dumps({"error": msg}, ensure_ascii=False), file=sys.stderr)
