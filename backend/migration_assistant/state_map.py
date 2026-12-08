"""Migration assistant phase 5.5: where ViewState, Session, Application and Cache are used, and what each key becomes.

Scans the chosen projects (Web Forms, MVC and classic ASP) for every key read or written, with its files, the kind of
value stored (from casts and assignments), whether it is set at start-up (Global.asax / global.asa) and whether it is
removed after it is read. Each key gets a target in ASP.NET Core and, where a person should decide, a review flag:

- ViewState -> the protected hidden field of 5.3 (`[ViewState]` / `__DEVATLASSTATE`); objects and tables are flagged.
- Session -> ASP.NET Core session (JSON); written, read once and removed -> TempData; who the user is -> claims in the
  sign-in cookie (flagged); objects -> flagged (the type must serialise to JSON).
- Application -> configuration when only set at start-up; written by requests -> a thread-safe singleton (or a
  distributed cache with more than one server), flagged.
- Cache -> IMemoryCache (IDistributedCache with more than one server).
"""
from __future__ import annotations

import posixpath
import re
from pathlib import Path

from . import net10

REPORT_FILE = "STATE-MAP.md"
SCOPES = ("ViewState", "Session", "Application", "Cache", "TempData")
CODE_EXT = (".cs", ".aspx", ".ascx", ".master", ".asax", ".cshtml", ".asp", ".inc", ".asa")
VB_EXT = (".asp", ".inc", ".asa")
_PREFIX = r"(?<![\w.])(?:(?:HttpContext\.Current|Context|Page|this)\.)?"
# the right-hand side sits in a lookahead so a read inside it (x["a"] = x["a"] + 1) is still found
CS_ACCESS = re.compile(_PREFIX + r"(ViewState|Session|Application|HttpRuntime\.Cache|Cache|TempData)\s*\[\s*\"([^\"]+)\"\s*\](?=(\s*=(?!=)\s*([^;]*))?)")
CS_CALL = re.compile(_PREFIX + r"(Session|Application|HttpRuntime\.Cache|Cache)\s*\.\s*(Add|Insert|Remove|Get)\s*\(\s*\"([^\"]+)\"(?=\s*(?:,\s*([^;]*))?\))")
VB_ACCESS = re.compile(r"(?<![\w.])(Session|Application)\s*\(\s*\"([^\"]+)\"\s*\)(?=(\s*=(?!=)\s*([^\n:']*))?)", re.I)
VB_REMOVE = re.compile(r"(?<![\w.])(Session|Application)\.Contents\.Remove\s*\(\s*\"([^\"]+)\"", re.I)
CAST_BEFORE = re.compile(r"\(\s*([\w.<>, \[\]]+?)\s*\)\s*\(?\s*$")
AS_AFTER = re.compile(r"^\s*as\s+([\w.<>,\[\]]+(?:\s*<[^>]*>)?)")
CS_METHOD = re.compile(r"\b[\w<>\[\],]+\s+(\w+)\s*\([^;{}()]*\)\s*\{")
VB_METHOD = re.compile(r"^[ \t]*(?:(?:Public|Private)\s+)?(?:Sub|Function)\s+(\w+)", re.I | re.M)
APP_START = {"application_start", "application_onstart"}
SESSION_START = {"session_start", "session_onstart"}
IDENTITY_RX = re.compile(r"(user|login|logon|auth|role|admin|account|member|customerid|uid)", re.I)
SIMPLE = {"string": "string", "int": "number", "long": "number", "short": "number", "double": "number", "decimal": "number", "float": "number",
          "int32": "number", "int64": "number", "bool": "bool", "boolean": "bool", "datetime": "date", "guid": "string"}
COLLECTION_RX = re.compile(r"(List|Dictionary|DataTable|DataSet|DataView|\[\]|Collection|Hashtable|ArrayList|HashSet)")


def _line(text: str, i: int) -> int:
    return text.count("\n", 0, i) + 1


def value_kind(expr: str | None, cast: str | None) -> str | None:
    """string, number, bool, date, collection or object; 'cleared' for null/Nothing/""; None when unknown."""
    t = (cast or "").strip()
    if t:
        base = t.split(".")[-1].rstrip("?").lower()
        if base in SIMPLE:
            return SIMPLE[base]
        return "collection" if COLLECTION_RX.search(t) else "object"
    e = (expr or "").strip()
    if not e:
        return None
    if re.fullmatch(r"null|Nothing|Empty|Null|\"\"|String\.Empty|string\.Empty", e):
        return "cleared"
    if re.fullmatch(r"true|false", e, re.I):
        return "bool"
    if re.fullmatch(r"-?\d+(\.\d+)?[mMdDfFlL]?", e) or re.match(r"^\(int\)|^\(long\)|^\(decimal\)|^\(double\)|^C(Int|Lng|Dbl)\(", e):
        return "number"
    if re.search(r"new\s+(?:[\w.]+\.)?(List|Dictionary|DataTable|DataSet|Hashtable|ArrayList|HashSet)|new\s+[\w.<>]+\[\]|\.ToList\(\)|\.ToArray\(\)|CreateObject\(|^Array\(", e, re.I):
        return "collection"
    if re.search(r"^[\"']|^\$\"|\.Text\b|\.SelectedValue\b|ToString\(|^Request|Trim\(|^string\.|^String\.|Format\(", e, re.I):
        return "string"
    if re.search(r"\bnew\s+\w", e):
        return "object"
    if re.search(r"\+\s*1\b|Count\b|Length\b", e):
        return "number"
    return None


def _methods(text: str, vb: bool) -> list[tuple[int, str]]:
    rx = VB_METHOD if vb else CS_METHOD
    return [(m.start(), m.group(1).lower()) for m in rx.finditer(text) if m.group(1).lower() not in ("if", "for", "foreach", "while", "switch", "catch", "using", "lock")]


def _method_at(methods: list[tuple[int, str]], i: int) -> str | None:
    name = None
    for pos, n in methods:
        if pos > i:
            break
        name = n
    return name


def _vb_statement_start(text: str, i: int) -> bool:
    """A VB `x = y` is an assignment only at the start of a statement; elsewhere `=` compares."""
    before = text[text.rfind("\n", 0, i) + 1:i]
    before = before.split("<%")[-1].strip()
    return before == "" or before.endswith(":") or bool(re.search(r"\b(Then|Else)$", before, re.I))


def scan_text(rel: str, text: str) -> list[dict]:
    """Every state access in one file: {scope, key, file, line, access: read|write|remove, kind, method}."""
    vb = rel.lower().endswith(VB_EXT)
    methods = _methods(text, vb)
    out: list[dict] = []

    def add(scope: str, key: str, i: int, access: str, kind: str | None) -> None:
        method = _method_at(methods, i)
        if kind == "cleared":
            # clearing a key in Session_Start / Application_Start sets its first value; elsewhere it removes it
            access, kind = ("write", None) if method in APP_START | SESSION_START else ("remove", None)
        out.append({"scope": scope, "key": key, "file": rel, "line": _line(text, i), "access": access, "kind": kind, "method": method})

    if not vb:
        for m in CS_ACCESS.finditer(text):
            scope = "Cache" if m.group(1).endswith("Cache") else m.group(1)
            if m.group(3) is not None:
                add(scope, m.group(2), m.start(), "write", value_kind(m.group(4), None))
                continue
            cm = CAST_BEFORE.search(text[max(0, m.start() - 80):m.start()])
            am = AS_AFTER.match(text[m.end():m.end() + 120])
            add(scope, m.group(2), m.start(), "read", value_kind(None, (cm.group(1) if cm else None) or (am.group(1) if am else None)))
        for m in CS_CALL.finditer(text):
            scope = "Cache" if m.group(1).endswith("Cache") else m.group(1)
            op = m.group(2).lower()
            add(scope, m.group(3), m.start(), {"remove": "remove", "get": "read"}.get(op, "write"),
                value_kind(m.group(4), None) if op in ("add", "insert") else None)
    else:
        for m in VB_ACCESS.finditer(text):
            scope = m.group(1).title()
            if m.group(3) is not None and _vb_statement_start(text, m.start()):
                add(scope, m.group(2), m.start(), "write", value_kind(m.group(4), None))
            else:
                add(scope, m.group(2), m.start(), "read", None)
        for m in VB_REMOVE.finditer(text):
            add(m.group(1).title(), m.group(2), m.start(), "remove", None)
    return out


def page_of(rel: str) -> str:
    """The page a file belongs to (Contact.aspx.cs -> Contact.aspx)."""
    low = rel.lower()
    for ext in (".designer.cs", ".cs", ".vb"):
        if low.endswith(ext) and low[: -len(ext)].endswith((".aspx", ".ascx", ".master", ".asax")):
            return rel[: -len(ext)]
    return rel


def _is_global(rel: str) -> bool:
    return page_of(rel).lower().rsplit("/", 1)[-1] in ("global.asax", "global.asa")


def map_keys(accesses: list[dict]) -> list[dict]:
    """One row per (app, scope, key), and per page for ViewState (each page has its own), with target and review flag."""
    rows: dict[tuple, dict] = {}
    for a in accesses:
        key = a["key"] if a["scope"] == "Cache" else a["key"].lower()
        k = (a.get("app", ""), a["scope"], key, page_of(a["file"]) if a["scope"] == "ViewState" else "")
        r = rows.setdefault(k, {"app": a.get("app", ""), "scope": a["scope"], "key": a["key"], "reads": [], "writes": [], "removes": [],
                                "kinds": set(), "start_writes": 0, "session_start_writes": 0})
        r[a["access"] + "s"].append(f"{a['file']}:{a['line']}")
        if a["kind"]:
            r["kinds"].add(a["kind"])
        if a["access"] == "write" and a["method"] in APP_START:
            r["start_writes"] += 1
        if a["access"] == "write" and a["method"] in SESSION_START:
            r["session_start_writes"] += 1
    out = []
    for k in sorted(rows, key=lambda k: (k[0], SCOPES.index(k[1]), k[2], k[3])):
        r = rows[k]
        scope, kinds = r["scope"], r["kinds"]
        pages = sorted({page_of(x.rsplit(":", 1)[0]) for x in r["reads"] + r["writes"] + r["removes"]})
        heavy = bool(kinds & {"object", "collection"})
        why: list[str] = []
        if scope == "ViewState":
            target = "Hidden field: a [ViewState] property kept in the protected __DEVATLASSTATE field (5.3)"
            if heavy:
                why.append("An object or collection in ViewState travels to the browser and back on every post; keep it on the server (cache per user) or load it again.")
        elif scope == "Session":
            page_reads = {page_of(x.rsplit(":", 1)[0]) for x in r["reads"]}
            if IDENTITY_RX.search(r["key"]):
                target = "Claims in the sign-in cookie (ASP.NET Core authentication)"
                why.append("Looks like who the user is: sign-in state belongs in the authentication cookie's claims, not in session.")
            elif r["removes"] and r["reads"] and r["writes"] and len(page_reads) == 1:
                target = "TempData (written, read once on the next page, then removed)"
            else:
                target = "Session (ASP.NET Core session, values stored as JSON)"
                if heavy:
                    why.append("Stores an object or collection: ASP.NET Core session keeps strings and bytes, so the type must serialise to JSON (and stay small).")
            if not r["writes"]:
                why.append("Read but never written in these projects: something else sets it, so share session state while the old and new apps both run.")
        elif scope == "Application":
            runtime = r["session_start_writes"] > 0 or any(not _is_global(w.rsplit(":", 1)[0]) for w in r["writes"])
            if r["writes"] and not runtime:
                target = "Configuration (appsettings.json) or a singleton set at start-up"
            else:
                target = "Singleton service with locking; a distributed cache or the database when there is more than one server"
                why.append("Changed while the site runs (per request or per session): Application state lived in one server's memory and was lost on restart; decide where it lives now.")
        elif scope == "Cache":
            target = "IMemoryCache (IDistributedCache when there is more than one server)"
        else:
            target = "TempData (unchanged)"
        out.append({"app": r["app"], "scope": scope, "key": r["key"], "target": target, "review": bool(why), "why": " ".join(why),
                    "kinds": sorted(kinds), "reads": r["reads"][:20], "writes": r["writes"][:20], "removes": r["removes"][:20],
                    "at_start": r["start_writes"] > 0, "pages": pages[:20]})
    return out


def scan_dirs(base: Path, dirs: list[str]) -> list[dict]:
    acc: list[dict] = []
    seen: set[str] = set()
    for d in dirs:
        root = base / d if d else base
        if not root.is_dir():
            continue
        for f in sorted(root.rglob("*")):
            rel = f.relative_to(base).as_posix()
            if (not f.is_file() or rel in seen or not rel.lower().endswith(CODE_EXT) or rel.startswith(net10.OUT_DIR + "/")
                    or any(p in ("bin", "obj", "node_modules", ".git", net10.OUT_DIR) for p in f.relative_to(base).parts)):
                continue
            seen.add(rel)
            try:
                text = f.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            if any(s in text for s in ("Session", "Application", "ViewState", "Cache", "TempData")):
                acc += [a | {"app": d} for a in scan_text(rel, text)]
    return acc


def _cell(s: str) -> str:
    return s.replace("|", "\\|")


def report_md(rows: list[dict]) -> str:
    L = ["# State map", "",
         "Generated by DevAtlas Migration Assistant (phase 5.5): every ViewState, Session, Application and Cache key the old code uses, "
         "and what it becomes on .NET 10. Rows marked **review** need a person's decision before the pages move.", ""]
    if not rows:
        return "\n".join(L + ["No ViewState, Session, Application or Cache use found."]) + "\n"
    for app in sorted({r["app"] for r in rows}):
        L += [f"## {app or 'Site'}", ""]
        for scope in SCOPES:
            part = [r for r in rows if r["app"] == app and r["scope"] == scope]
            if not part:
                continue
            L += [f"### {scope}", "", "| Key | Becomes | Value | Written | Read | Review |", "|---|---|---|---|---|---|"]
            for r in part:
                key = f"`{_cell(r['key'])}`" + (f" ({_cell(r['pages'][0])})" if scope == "ViewState" and r["pages"] else "")
                L.append(f"| {key} | {r['target']} | {', '.join(r['kinds']) or 'not known'} | {len(r['writes'])}{' (at start-up)' if r['at_start'] else ''} | "
                         f"{len(r['reads'])} | {'**review**: ' + _cell(r['why']) if r['review'] else ''} |")
            L.append("")
    L += ["## Where each key is used", ""]
    for r in rows:
        L.append(f"- {r['scope']} `{r['key']}`: written {', '.join(r['writes']) or 'nowhere here'}; read {', '.join(r['reads']) or 'nowhere'}"
                 + (f"; removed {', '.join(r['removes'])}" if r["removes"] else ""))
    return "\n".join(L) + "\n"


def map_projects(base: Path, projects: list[dict]) -> tuple[list[str], list[str], dict]:
    """Runner step `state_map`. Writes src.net10/STATE-MAP.md. Returns (changed, notes, {rows, counts, review})."""
    dirs = []
    for p in projects:
        path = p["path"].strip("/")
        dirs.append(path if p.get("kind") == "Classic ASP site" or not path.lower().endswith(("proj", ".sln")) else posixpath.dirname(path))
    rows = map_keys(scan_dirs(base, sorted(set(dirs))))
    counts = {s: sum(1 for r in rows if r["scope"] == s) for s in SCOPES}
    review = sum(1 for r in rows if r["review"])
    out = base / net10.OUT_DIR / REPORT_FILE
    out.parent.mkdir(parents=True, exist_ok=True)
    text = report_md(rows)
    changed = []
    if not out.is_file() or out.read_text(encoding="utf-8") != text:
        out.write_text(text, encoding="utf-8", newline="\n")
        changed.append(f"{net10.OUT_DIR}/{REPORT_FILE}")
    used = ", ".join(f"{k} {v}" for k, v in counts.items() if v) or "none"
    notes = [f"{len(rows)} state key(s) ({used}); {review} to review. See {net10.OUT_DIR}/{REPORT_FILE}."]
    return changed, notes, {"rows": rows, "counts": counts, "review": review}
