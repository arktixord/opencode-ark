#!/usr/bin/env python3
"""agents_check.py — stdlib guard for native OpenCode V2 agent frontmatter.

Fails on V1 top-level keys (ignored by OpenCode V2), mixed V1/V2 files,
unknown keys and malformed fields. Field presence is not enforced — a file
with empty frontmatter passes; only fields that are present are validated.
Scalars are double-quoted strings, plain strings, integers, simple decimals,
`true`/`false`, and null spellings (`null`, `Null`, `NULL`, `~`); other exotic
numeric spellings stay plain strings and fail a typed field's check — write
`0.5`, `1000`, `31`, `true`.

    .venv/bin/python .opencode/agents_check.py [DIR]       # default: ./agents
    .venv/bin/python .opencode/agents_check.py --selftest

Exit 0 = green, 1 = failures (every failing file is reported).
"""
import re
import sys
import tempfile
from pathlib import Path

V1_KEYS = "permission tools prompt disable maxSteps temperature top_p variant".split()
V2_FIELDS = "description mode model name permissions steps hidden color disabled system request".split()
V2_MIX = ("permissions", "request", "system", "disabled")
V1_ACTIONS = {"bash": "shell", "task": "subagent", "write": "edit", "patch": "edit"}
MODES, EFFECTS = ("primary", "subagent", "all"), ("allow", "ask", "deny")
MODEL_RE = re.compile(r"^[^/\s#]+/[^/\s#]+(#[^\s#]+)?$")
COLOR_RE, INT_RE = re.compile(r"^#[0-9A-Fa-f]{6}$"), re.compile(r"^-?\d+$")
FLOAT_RE = re.compile(r"^-?\d+\.\d+$")
INDICATORS = "-?:,[]{}#&*!|>'\"%@`"
PASS = 0

class CheckError(Exception):
    """A frontmatter problem at a known source line."""
    def __init__(self, path, line, message):
        super().__init__(f"{path}:{line}: {message}")
        self.path, self.line, self.lineno, self.message = path, line, line, message

class YMap(dict):
    def __init__(self): super().__init__(); self.key_lines = {}

class YList(list):
    def __init__(self): super().__init__(); self.item_lines = []

class _State:
    def __init__(self, items, path): self.items, self.path, self.i = items, path, 0
    def peek(self): return self.items[self.i] if self.i < len(self.items) else None

def _strip_line(raw, lineno, path):
    for ch in raw:
        o = ord(ch)
        if ch != "\t" and not (0x20 <= o <= 0x7E or ch in "\n\r" or o == 0x85
                               or 0xA0 <= o <= 0xD7FF or 0xE000 <= o <= 0xFFFD or o > 0xFFFF):
            raise CheckError(path, lineno, f"control character U+{o:04X} is not allowed in YAML")
    lead = raw[:len(raw) - len(raw.lstrip(" \t"))]
    if "\t" in lead: raise CheckError(path, lineno, "tab character in indentation; use spaces")
    body = raw[len(lead):]
    if not body: return None
    if body.startswith("#"):
        if "\t" in body:
            raise CheckError(path, lineno, "tab character outside a double-quoted scalar; use spaces")
        return None
    in_q, esc, at_start, cut = False, False, True, len(body)
    for j, ch in enumerate(body):
        if in_q:
            if esc: esc = False
            elif ch == "\\": esc = True
            elif ch == '"': in_q = False
            continue
        if ch == "#" and j and body[j - 1] in " \t":
            if "\t" in body[j:]:
                raise CheckError(path, lineno, "tab character outside a double-quoted scalar; use spaces")
            cut = j
            break
        if ch == "\t":
            raise CheckError(path, lineno, "tab character outside a double-quoted scalar; use spaces")
        if at_start:
            if ch == " ": continue
            if ch == '"': in_q, at_start = True, False; continue
            if ch == "-" and j + 1 < len(body) and body[j + 1] == " ": continue
            at_start = False
        elif ch == ":" and (j + 1 == len(body) or body[j + 1] == " "): at_start = True
    if in_q: raise CheckError(path, lineno, "unterminated double-quoted string")
    return len(lead), body[:cut].rstrip()

def _parse_scalar(text, lineno, path):
    if text.startswith('"'):
        table = {'"': '"', "\\": "\\", "n": "\n", "t": "\t"}
        out, i = [], 1
        while i < len(text) and text[i] != '"':
            ch = text[i]
            if ch != "\\": out.append(ch); i += 1; continue
            if i + 1 >= len(text): raise CheckError(path, lineno, "unterminated escape in quoted string")
            nxt = text[i + 1]
            if nxt not in table:
                raise CheckError(path, lineno, f"unsupported escape '\\{nxt}'; use \\\" \\\\ \\n \\t")
            out.append(table[nxt]); i += 2
        if i >= len(text): raise CheckError(path, lineno, "unterminated double-quoted string")
        if text[i + 1:].strip(): raise CheckError(path, lineno, "unexpected content after closing double quote")
        return "".join(out)
    if text.startswith("'"): raise CheckError(path, lineno, "single-quoted scalar; use double quotes")
    if text[0] in "[]{}": raise CheckError(path, lineno, "flow collections are not supported; use block style")
    if text[0] in "|>": raise CheckError(path, lineno, "block scalars (| or >) are not supported; use double quotes")
    if INT_RE.match(text): return int(text)
    if FLOAT_RE.match(text): return float(text)
    if text in ("true", "false"): return text == "true"
    if text in ("null", "Null", "NULL", "~"): return None
    if text[0] in "&*!":
        raise CheckError(path, lineno, "YAML anchors/aliases/tags are not supported; quote the scalar with double quotes")
    if text[0] in INDICATORS:
        raise CheckError(path, lineno, f"plain scalar starts with YAML indicator '{text[0]}'; quote it with double quotes")
    if any(c in text for c in "[]{}"):
        raise CheckError(path, lineno, "plain scalar contains flow brackets; quote the whole string with double quotes")
    if ": " in text or text.endswith(":"):
        raise CheckError(path, lineno, "plain scalar contains ': ' (colon-space); quote it with double quotes")
    return text

def _is_seq(c): return c == "-" or c.startswith("- ")

def _looks_map(c):
    if c.startswith("'"): return False
    in_q = esc = False
    for j, ch in enumerate(c):
        if in_q:
            if esc: esc = False
            elif ch == "\\": esc = True
            elif ch == '"': in_q = False
        elif ch == '"': in_q = True
        elif ch == ":" and (j + 1 == len(c) or c[j + 1] == " "): return j > 0
    return False

def _find_colon(c):
    in_q = esc = False
    for j, ch in enumerate(c):
        if in_q:
            if esc: esc = False
            elif ch == "\\": esc = True
            elif ch == '"': in_q = False
        elif ch == '"': in_q = True
        elif ch == ":": return j
    return -1

def _map_entry(mapping, indent, lineno, content, st):
    pos = _find_colon(content)
    if pos < 0: raise CheckError(st.path, lineno, "expected 'key: value' mapping entry")
    rawkey, rest = content[:pos].strip(), content[pos + 1:]
    if not rawkey: raise CheckError(st.path, lineno, "empty mapping key")
    if rawkey.startswith('"'):
        key = _parse_scalar(rawkey, lineno, st.path)
        if not key: raise CheckError(st.path, lineno, "empty mapping key")
    elif rawkey.startswith("'"):
        raise CheckError(st.path, lineno, "single-quoted scalar; use double quotes")
    else:
        key = rawkey
    if rest and rest[0] != " ": raise CheckError(st.path, lineno, "expected a space after ':'")
    if key in mapping: raise CheckError(st.path, lineno, f"duplicate key '{key}'")
    valtext = rest.strip()
    if valtext:
        value = _parse_scalar(valtext, lineno, st.path)
        nxt = st.peek()
        if nxt is not None and nxt[1] > indent:
            raise CheckError(st.path, nxt[0], "unexpected indentation after a mapping value")
    else:
        nxt = st.peek()
        value = _parse_block(st, nxt[1]) if nxt is not None and nxt[1] > indent else None
    mapping[key], mapping.key_lines[key] = value, lineno

def _parse_map(st, indent, first=None):
    mapping = YMap()
    if first is not None: _map_entry(mapping, indent, first[0], first[1], st)
    while True:
        ln = st.peek()
        if ln is None or ln[1] < indent: return mapping
        lineno, li, content = ln
        if li > indent:
            raise CheckError(st.path, lineno, f"inconsistent indentation: expected {indent} spaces, got {li}")
        if _is_seq(content):
            raise CheckError(st.path, lineno, "sequence item where a mapping entry was expected")
        st.i += 1
        _map_entry(mapping, indent, lineno, content, st)

def _parse_seq(st, indent):
    seq = YList()
    while True:
        ln = st.peek()
        if ln is None or ln[1] < indent: return seq
        lineno, li, content = ln
        if li > indent:
            raise CheckError(st.path, lineno, f"inconsistent indentation: expected {indent} spaces, got {li}")
        if not _is_seq(content): raise CheckError(st.path, lineno, "sequence item where '-' was expected")
        st.i += 1
        after = content[1:]
        if not after.strip():
            nxt = st.peek()
            if nxt is not None and nxt[1] > indent:
                raise CheckError(st.path, nxt[0], "nested lists/block values under '-' are not supported")
            item = None
        else:
            if after[0] != " ": raise CheckError(st.path, lineno, "sequence item '-' must be followed by a space")
            spaces = len(after) - len(after.lstrip(" "))
            effective, item_content = indent + 1 + spaces, after.lstrip(" ")
            if _is_seq(item_content): raise CheckError(st.path, lineno, "nested lists are not supported")
            if _looks_map(item_content):
                item = _parse_map(st, effective, first=(lineno, item_content))
            else:
                item = _parse_scalar(item_content, lineno, st.path)
                nxt = st.peek()
                if nxt is not None and nxt[1] > indent:
                    raise CheckError(st.path, nxt[0], "unexpected indentation after a sequence item")
        seq.append(item)
        seq.item_lines.append(lineno)

def _parse_block(st, indent):
    ln = st.peek()
    if ln is None or ln[1] != indent:
        raise CheckError(st.path, ln[0] if ln else 1, f"inconsistent indentation: expected {indent} spaces")
    return _parse_seq(st, indent) if _is_seq(ln[2]) else _parse_map(st, indent)

def parse_frontmatter(text, path="<fixture>"):
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        raise CheckError(path, 1, "frontmatter must start with a '---' line on line 1")
    end = next((i for i in range(1, len(lines)) if lines[i] == "---"), None)
    if end is None: raise CheckError(path, 1, "frontmatter has no closing '---' line")
    items = []
    for idx in range(1, end):
        parsed = _strip_line(lines[idx], idx + 1, path)
        if parsed is not None: items.append((idx + 1, parsed[0], parsed[1]))
    if not items: return YMap()
    if items[0][1] != 0:
        raise CheckError(path, items[0][0], f"frontmatter must start at indentation 0, got {items[0][1]}")
    st = _State(items, path)
    doc = _parse_block(st, 0)
    if st.i < len(st.items):
        raise CheckError(path, st.items[st.i][0], "unexpected content (inconsistent indentation?)")
    if not isinstance(doc, dict): raise CheckError(path, items[0][0], "frontmatter must be a mapping")
    return doc

def _line(doc, key): return getattr(doc, "key_lines", {}).get(key, 0)

def _check_permissions(doc, add):
    plist, key_line = doc["permissions"], _line(doc, "permissions")
    if not isinstance(plist, list):
        add(key_line, "'permissions' must be a list of rules"); return
    item_lines = getattr(plist, "item_lines", [])
    for idx, item in enumerate(plist):
        iline = item_lines[idx] if idx < len(item_lines) else key_line
        where = f"permissions[{idx}]"
        if not isinstance(item, dict):
            add(iline, f"{where} must be a mapping with action, resource, effect"); continue
        klines = getattr(item, "key_lines", {})
        missing = sorted({"action", "resource", "effect"} - set(item))
        extra = sorted(set(item) - {"action", "resource", "effect"})
        if missing: add(iline, f"{where} is missing key(s): {', '.join(missing)}")
        if extra: add(iline, f"{where} has unexpected key(s): {', '.join(extra)}")
        for field in ("action", "resource", "effect"):
            if field not in item: continue
            val, fline = item[field], klines.get(field, iline)
            if not isinstance(val, str) or val == "":
                add(fline, f"{where}.{field} must be a non-empty string"); continue
            if field == "action" and val in V1_ACTIONS:
                add(fline, f"{where}.action '{val}' is a V1 action name; use '{V1_ACTIONS[val]}'")
            if field == "effect" and val not in EFFECTS:
                add(fline, f"{where}.effect must be one of {', '.join(EFFECTS)} (got '{val}')")

def validate_agent(doc, path="<fixture>"):
    problems = []
    add = lambda line, msg: problems.append(f"{path}:{line}: {msg}")
    def need(cond, field, msg):
        if not cond: add(_line(doc, field), msg)
    v2_present = [k for k in V2_MIX if k in doc]
    for key in doc:
        if key in V1_KEYS:
            msg = f"'{key}' is a V1 field that OpenCode V2 ignores"
            if key in ("temperature", "top_p"): msg += "; sampling belongs on a model variant"
            if v2_present:
                msg += f"; file mixes V1 and V2 frontmatter ({', '.join(v2_present)} present)"
            add(_line(doc, key), msg)
        elif key not in V2_FIELDS:
            add(_line(doc, key), f"unknown frontmatter key '{key}'")
    for f in ("description", "name"):
        need(f not in doc or (isinstance(doc[f], str) and doc[f]), f, f"'{f}' must be a non-empty string")
    need("mode" not in doc or (isinstance(doc["mode"], str) and doc["mode"] in MODES),
         "mode", f"'mode' must be one of {', '.join(MODES)}")
    need("model" not in doc or (isinstance(doc["model"], str) and MODEL_RE.match(doc["model"])),
         "model", "'model' must look like provider/model[#variant]")
    need("steps" not in doc or (isinstance(doc["steps"], int) and not isinstance(doc["steps"], bool)
         and doc["steps"] > 0), "steps", "'steps' must be an integer > 0")
    for f in ("hidden", "disabled"):
        need(f not in doc or isinstance(doc[f], bool), f, f"'{f}' must be a boolean")
    need("color" not in doc or (isinstance(doc["color"], str) and COLOR_RE.match(doc["color"])),
         "color", "'color' must be #RRGGBB")
    need("system" not in doc or isinstance(doc["system"], str), "system", "'system' must be a string")
    need("request" not in doc or isinstance(doc["request"], dict), "request", "'request' must be a mapping")
    if "permissions" in doc: _check_permissions(doc, add)
    return problems

def check_text(text, path="<fixture>"):
    try:
        doc = parse_frontmatter(text, path)
    except CheckError as e:
        return [f"{e.path}:{e.line}: {e.message}"]
    except RecursionError:
        return [f"{path}:0: frontmatter is nested too deeply"]
    return validate_agent(doc, path)

def check_file(path):
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return [f"{path}:0: cannot read file: {e}"]
    return check_text(text, str(path))

def selftest():
    global PASS
    PASS = 0

    def ok(name, cond, detail=""):
        global PASS
        if not cond: raise AssertionError(f"FAIL {name}: {detail}")
        PASS += 1
        print(f"  ok {name}")

    def wrap(fm): return f"---\n{fm}\n---\nbody\n"

    def bad(name, fm, word):
        probs = check_text(wrap(fm), name)
        ok(name, bool(probs) and any(word in p.lower() for p in probs), probs)

    ok("minimal V2 file passes", check_text(wrap("description: x\nmode: subagent")) == [])
    full = "\n".join([
        'description: "a: b # not a comment"', "mode: all", "model: deepseek/deepseek-flash#high",
        "name: demo", 'color: "#00BCD4"', "steps: 40 # cap", "hidden: false", "disabled: true",
        'system: "system prompt: ok"', "request:", "  reasoning: high", "permissions:",
        "  # first rule", "  - action: edit", '    resource: "*"', "    effect: allow", "",
        "  # second rule", "  - action: shell", '    resource: "git push*"', "    effect: ask"])
    probs = check_text(wrap(full), "full")
    ok("full V2 file passes", probs == [], probs)
    doc = parse_frontmatter(wrap("request:\n  body:\n    temperature: 0.3\n  neg: -2.25"))
    ok("decimal scalars parse as floats",
       isinstance(doc["request"]["body"]["temperature"], float)
       and doc["request"]["body"]["temperature"] == 0.3
       and isinstance(doc["request"]["neg"], float) and doc["request"]["neg"] == -2.25, doc)
    v1 = {"permission": "permission: allow", "tools": "tools: x", "prompt": "prompt: x",
          "disable": "disable: true", "maxSteps": "maxSteps: 3", "temperature": "temperature: 0.3",
          "top_p": "top_p: 0.5", "variant": "variant: high"}
    for key, line in v1.items():
        probs = check_text(wrap(f"description: x\n{line}"), key)
        ok(f"V1 key {key} fails",
           bool(probs) and all(key in p and "V1" in p and "ignores" in p for p in probs)
           and (key not in ("temperature", "top_p") or any("model variant" in p for p in probs)), probs)
    probs = check_text(wrap("description: x\npermissions:\n  - action: edit\n    resource: \"*\"\n"
                            "    effect: allow\ntemperature: 0.3"), "mixed")
    ok("mixed V1+V2 fails with mix", any("mix" in p.lower() and "temperature" in p for p in probs), probs)
    for name, fm, word in [
        ("V1 action bash", "permissions:\n  - action: bash\n    resource: \"*\"\n    effect: allow", "shell"),
        ("bad effect", "permissions:\n  - action: edit\n    resource: \"*\"\n    effect: maybe", "effect"),
        ("rule missing resource", "permissions:\n  - action: edit\n    effect: allow", "resource"),
        ("rule extra key", "permissions:\n  - action: edit\n    resource: \"*\"\n    effect: allow\n    foo: bar", "unexpected"),
        ("unknown top key", "bogus: x", "unknown"), ("bad mode", "mode: robot", "mode"),
        ("steps zero", "steps: 0", "steps"), ("steps decimal", "steps: 0.5", "steps"),
        ("bad color", 'color: "blue"', "color"),
        ("model without slash", "model: deepseek-flash", "model"),
        ("tab indentation", "permissions:\n\t- action: edit\n    resource: \"*\"\n    effect: allow", "tab"),
        ("unterminated quote", 'description: "oops', "unterminated"),
        ("duplicate key", "description: a\ndescription: b", "duplicate"),
        ("flow sequence", "permissions: [a, b]", "flow"),
        ("single-quoted scalar", "description: 'x'", "single"),
        ("plain scalar starting star", "description: *foo", "quote"),
        ("plain scalar colon-space", "description: a: b", "quote"),
        ("tab in plain value fails", "description: a\tb", "tab"),
        ("tab in comment fails", "description: x # a\tb", "tab"),
        ("tab after sequence dash fails", "permissions:\n  - \taction: edit", "tab"),
        ("control char in quoted value fails", 'description: "a\x00b"', "control"),
        ("control char in plain value fails", "description: a\x01b", "control"),
        ("description: null fails its type check", "description: null", "description"),
        ("steps: null fails its type check", "steps: null", "steps"),
        ("hidden: null fails its type check", "hidden: null", "hidden"),
        ("flow brackets in a plain scalar say to quote", "description: arr[0]", "flow brackets")]:
        bad(name, fm, word)
    doc = parse_frontmatter(wrap("a: null\nb: Null\nc: NULL\nd: ~"))
    ok("null spellings parse as None",
       all(doc.get(k) is None for k in ("a", "b", "c", "d")) and set(doc) == set("abcd"), doc)
    probs = check_text(wrap('"temperature": 0.3\ndescription: x'), "quoted-v1")
    ok("quoted V1 key is reported as the V1 key",
       any("'temperature' is a V1 field" in p and "unknown" not in p for p in probs), probs)
    probs = check_text(wrap('"mode": all'), "quoted-mode")
    ok("quoted V2 key mode passes", probs == [], probs)
    probs = check_text(wrap('"permissions":\n  - "action": edit\n    "resource": "*"\n'
                            '    "effect": allow'), "quoted-perm")
    ok("quoted V2 key permissions list passes", probs == [], probs)
    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        (tdir / "undecodable.md").write_bytes(b"---\ndescription: \xff\n---\n")
        (tdir / "v1.md").write_text("---\ndescription: x\ntemperature: 0.3\n---\n")
        probs = []
        try:
            for f in sorted(tdir.glob("*.md")):
                probs.extend(check_file(f))
            ok("non-UTF-8 file is reported and does not silence other files",
               any("cannot read file" in p and "undecodable.md" in p for p in probs)
               and any("temperature" in p and "v1.md" in p for p in probs), probs)
        except Exception as e:
            ok("non-UTF-8 file is reported and does not silence other files", False, repr(e))
    deep = "---\n" + "".join("  " * i + f"k{i}:\n" for i in range(500)) + "---\n"
    probs = check_text(deep, "deep")
    ok("deeply nested frontmatter is reported without a traceback",
       len(probs) == 1 and "nested too deeply" in probs[0], probs[:3])
    ok("no leading --- fails", any("start" in p for p in check_text("description: x\n---\nbody\n", "nolead")))
    ok("no closing --- fails", any("closing" in p for p in check_text("---\ndescription: x\nbody\n", "noclose")))
    print(f"agents check selftest: ALL {PASS} CHECKS GREEN")
    return PASS

def main(argv):
    if argv == ["--selftest"]:
        try:
            selftest()
        except AssertionError as e:
            print(e); return 1
        return 0
    if len(argv) > 1 or (argv and argv[0].startswith("-")):
        print("usage: agents_check.py [DIR] | --selftest", file=sys.stderr); return 1
    directory = Path(argv[0]) if argv else Path(__file__).resolve().parent / "agents"
    files = sorted(directory.glob("*.md"))
    if not files:
        print(f"agents check: no agent files in {directory}"); return 1
    failures = [p for f in files for p in check_file(f)]
    if failures:
        print("\n".join(failures)); return 1
    print(f"agents check: ALL {len(files)} FILES GREEN")
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
