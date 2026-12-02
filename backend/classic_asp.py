"""Classic ASP scanner: what a VBScript/JScript site is made of, read from .asp, .inc and .asa files.

Per file: the server-side script (<% %> blocks and <script runat="server">), the #include graph, Functions, Subs and Classes
(and which of them call each other), COM objects created with Server.CreateObject, SQL in string literals and ADO stored
procedure calls, Session and Application keys read and written, Request fields, links, forms, redirects and transfers to
other pages, login guards (a Session check that redirects), Windows authentication, and risk signals (dynamic Execute/Eval,
SQL built from Request values, On Error Resume Next).

Per site (a folder with global.asa, or the top folder of the .asp files): includes resolved file= relative to the page and
virtual= relative to the site root, guards inherited through includes, and the reverse include graph.

Names, locations and links only are kept; the script text is read at import and dropped.
"""
from __future__ import annotations

import posixpath
import re
from collections import defaultdict

ASP_EXT = (".asp", ".inc", ".asa")
INCLUDE_RX = re.compile(r"<!--\s*#include\s+(file|virtual)\s*=\s*\"([^\"]+)\"\s*-->", re.I)
LANG_RX = re.compile(r"<%@[^%]*\bLanguage\s*=\s*\"?(\w+)", re.I)
BLOCK_RX = re.compile(r"<%(?!@)(.*?)%>|<script\b[^>]*\brunat\s*=\s*\"?server\"?[^>]*>(.*?)</script>", re.S | re.I)
FUNC_RX = re.compile(r"^[ \t]*(?:(?:Public|Private)[ \t]+)?(?:Default[ \t]+)?(Function|Sub|Property[ \t]+(?:Get|Let|Set))[ \t]+(\w+)[ \t]*(?:\(([^)\n]*)\))?", re.I | re.M)
END_FUNC_RX = re.compile(r"^[ \t]*End[ \t]+(Function|Sub|Property)\b", re.I | re.M)
CLASS_RX = re.compile(r"^[ \t]*Class[ \t]+(\w+)", re.I | re.M)
JS_FUNC_RX = re.compile(r"\bfunction\s+(\w+)\s*\(([^)]*)\)")
COM_RX = re.compile(r"(?:Set[ \t]+(\w+)[ \t]*=[ \t]*)?(?:Server\.)?CreateObject[ \t]*\([ \t]*\"([^\"]+)\"[ \t]*\)", re.I)
STRING_RX = re.compile(r"\"((?:[^\"\n]|\"\")*)\"")
PROC_TEXT_RX = re.compile(r"\.CommandText[ \t]*=[ \t]*\"([\w.\[\]]+)\"", re.I)
PROC_TYPE_RX = re.compile(r"\.CommandType[ \t]*=[ \t]*(?:4|adCmdStoredProc)\b", re.I)
SESSION_RX = re.compile(r"\b(Session|Application)[ \t]*\([ \t]*\"(\w+)\"[ \t]*\)([ \t]*=(?!=))?", re.I)
REQUEST_RX = re.compile(r"\bRequest(?:\.(Form|QueryString|Cookies))?[ \t]*\([ \t]*\"(\w+)\"[ \t]*\)", re.I)
REDIRECT_RX = re.compile(r"\b(Response\.Redirect|Server\.Transfer|Server\.Execute)[ \t]*\(?[ \t]*\"([^\"]+)\"", re.I)
HREF_RX = re.compile(r"<(a|form|frame|iframe)\b[^>]*?\b(href|action|src)\s*=\s*\"([^\"<>]+?\.asp)(?:\?[^\"]*)?\"([^>]*)>", re.I)
DYNAMIC_RX = re.compile(r"(?<![.\w])(Execute|ExecuteGlobal|Eval)[ \t]*[\( ]", re.I)
DYN_NAV_RX = re.compile(r"\bServer\.(Execute|Transfer)[ \t]*\(?[ \t]*(?=[A-Za-z_])", re.I)
ON_ERROR_RX = re.compile(r"\bOn[ \t]+Error[ \t]+Resume[ \t]+Next\b", re.I)
SQL_START_RX = re.compile(r"^\s*(SELECT|INSERT|UPDATE|DELETE|EXEC|MERGE)\b", re.I)
GUARD_RX = re.compile(r"\bIf\b[^\n]*?\bSession[ \t]*\([ \t]*\"(\w+)\"[ \t]*\)[^\n]*?\bThen\b(?:[^\n]*|(?:[ \t]*\n[^\n]*){1,2}?)\bResponse\.Redirect\b", re.I)
WINAUTH_RX = re.compile(r"Request\.ServerVariables[ \t]*\([ \t]*\"(AUTH_USER|LOGON_USER|REMOTE_USER)\"", re.I)
POST_RX = re.compile(r"\bRequest\.Form\b|Request\.ServerVariables\s*\(\s*\"REQUEST_METHOD\"\s*\)", re.I)


def _strip_vb_comments(code: str) -> str:
    """Drop ' and Rem comments outside strings, keeping line count."""
    out = []
    for line in code.split("\n"):
        in_str, cut = False, None
        i = 0
        while i < len(line):
            c = line[i]
            if c == '"':
                in_str = not in_str
            elif not in_str and (c == "'" or (line[i:i + 4].lower() == "rem " and (i == 0 or line[i - 1] in " \t:"))):
                cut = i
                break
            i += 1
        out.append(line[:cut] if cut is not None else line)
    return "\n".join(out)


def _server_code(text: str) -> str:
    """The script only, at its original line positions (HTML blanked, newlines kept)."""
    buf = [re.sub(r"[^\n]", " ", text)]
    chars = list(buf[0])
    for m in BLOCK_RX.finditer(text):
        g = 1 if m.group(1) is not None else 2
        s, e = m.start(g), m.end(g)
        chars[s:e] = list(text[s:e])
    return _strip_vb_comments("".join(chars))


def _line(text: str, idx: int) -> int:
    return text.count("\n", 0, idx) + 1


def _norm(path: str) -> str:
    return posixpath.normpath(path.replace("\\", "/")).lstrip("./") if path else path


def parse_asp(path: str, text: str) -> dict:
    from code_index import PROC_NAME_RX, _sql_facts

    text = text.replace("﻿", "")
    low = path.lower()
    kind = "global_asa" if low.endswith(".asa") else "asp_include" if low.endswith(".inc") else "asp_page"
    lang = LANG_RX.search(text)
    code = _server_code(text)
    out: dict = {"path": path, "name": posixpath.basename(path), "kind": kind, "language": (lang.group(1) if lang else "VBScript"),
                 "lines": text.count("\n") + 1, "includes": [], "functions": [], "classes": [], "com": [], "data": [], "session": [],
                 "request": [], "links": [], "guards": [], "windows_auth": False, "dynamic": [], "sql_injection": [], "on_error_resume_next": 0,
                 "posts": bool(POST_RX.search(code))}
    for m in INCLUDE_RX.finditer(text):
        out["includes"].append({"type": m.group(1).lower(), "target": m.group(2), "line": _line(text, m.start())})
    # functions and subs, with their extent
    ends = [(_line(code, e.start()), e.group(1).lower()) for e in END_FUNC_RX.finditer(code)]
    for m in FUNC_RX.finditer(code):
        start = _line(code, m.start())
        end = next((ln for ln, _ in ends if ln > start), start)
        params = [p.strip().split()[-1] for p in (m.group(3) or "").split(",") if p.strip()]
        out["functions"].append({"name": m.group(2), "kind": m.group(1).split()[0].title(), "params": params, "line": start, "end_line": end})
    for m in JS_FUNC_RX.finditer(code):
        out["functions"].append({"name": m.group(1), "kind": "function", "params": [p.strip() for p in m.group(2).split(",") if p.strip()],
                                 "line": _line(code, m.start()), "end_line": _line(code, m.start())})
    out["classes"] = [{"name": m.group(1), "line": _line(code, m.start())} for m in CLASS_RX.finditer(code)]
    seen_com = set()
    for m in COM_RX.finditer(code):
        progid = m.group(2)
        if progid.lower() not in seen_com:
            seen_com.add(progid.lower())
            out["com"].append({"progid": progid, "var": m.group(1), "line": _line(code, m.start())})
    # data access: SQL literals, ADO stored procedures
    is_proc = bool(PROC_TYPE_RX.search(code))
    seen_data = set()

    def data(d: dict) -> None:
        key = (d["kind"], d["target"].lower())
        if key not in seen_data and len(out["data"]) < 60:
            seen_data.add(key)
            out["data"].append(d)

    for m in PROC_TEXT_RX.finditer(code):
        if is_proc or PROC_NAME_RX.match(m.group(1)):
            data({"kind": "proc", "target": m.group(1).split(".")[-1].strip("[]"), "via": "ado", "line": _line(code, m.start())})
    for lineno, line in enumerate(code.split("\n"), start=1):
        for sm in STRING_RX.finditer(line):
            s = sm.group(1).replace('""', '"')
            if len(s) < 6:
                continue
            for d in _sql_facts(s, lineno):
                data({**d, "via": "ado"})
            if SQL_START_RX.match(s) and re.search(r"&[ \t_]*(?:Request\b|Request\.)", line[sm.end():], re.I) and len(out["sql_injection"]) < 20:
                out["sql_injection"].append({"line": lineno, "text": line.strip()[:160]})
    # state, inputs, navigation
    seen_state = set()
    for m in SESSION_RX.finditer(code):
        key = (m.group(1).title(), m.group(2), "write" if m.group(3) else "read")
        if key not in seen_state:
            seen_state.add(key)
            out["session"].append({"scope": key[0], "key": key[1], "access": key[2], "line": _line(code, m.start())})
    seen_req = set()
    for m in REQUEST_RX.finditer(code):
        key = ((m.group(1) or "Any").title(), m.group(2))
        if key not in seen_req:
            seen_req.add(key)
            out["request"].append({"source": key[0], "name": key[1], "line": _line(code, m.start())})
    for m in REDIRECT_RX.finditer(code):
        kind_ = {"response.redirect": "redirect", "server.transfer": "transfer", "server.execute": "execute"}[m.group(1).lower()]
        out["links"].append({"kind": kind_, "url": m.group(2), "line": _line(code, m.start())})
    for m in HREF_RX.finditer(text):
        tag = m.group(1).lower()
        method = re.search(r"\bmethod\s*=\s*\"?(\w+)", m.group(0), re.I)
        out["links"].append({"kind": "form" if tag == "form" else "href", "url": m.group(3), "line": _line(text, m.start()),
                             **({"method": method.group(1).upper()} if method else {})})
    out["guards"] = sorted({m.group(1) for m in GUARD_RX.finditer(code)})
    out["windows_auth"] = bool(WINAUTH_RX.search(code))
    out["dynamic"] = [{"call": m.group(1), "line": _line(code, m.start())} for m in DYNAMIC_RX.finditer(code)][:20]
    out["dynamic_nav"] = [{"call": m.group(1), "line": _line(code, m.start()), "text": code.split("\n")[_line(code, m.start()) - 1].strip()[:160]}
                          for m in DYN_NAV_RX.finditer(code)][:20]
    out["on_error_resume_next"] = len(ON_ERROR_RX.findall(code))
    # which of this file's own functions call which (names resolved across includes later)
    out["_words"] = {f["name"]: set(re.findall(r"\b(\w+)\b", "\n".join(code.split("\n")[f["line"]:f["end_line"]]))) for f in out["functions"]}
    out["_page_words"] = set(re.findall(r"\b(\w+)\b", code))
    return out


def site_roots(paths: list[str]) -> list[str]:
    """A site is a folder with global.asa; .asp files elsewhere are grouped under their top folder."""
    asa = sorted({posixpath.dirname(p) for p in paths if p.lower().endswith(".asa")}, key=len, reverse=True)
    roots = set(asa)
    for p in paths:
        if not p.lower().endswith(".asp"):
            continue
        if any(not r or p.startswith(r + "/") for r in asa):
            continue
        parts = p.split("/")
        roots.add(parts[0] if len(parts) > 1 else "")
    return sorted(roots, key=len, reverse=True)


def scan_classic_asp(files: list[dict]) -> dict | None:
    asp = [f for f in files if f["path"].lower().endswith(ASP_EXT)]
    if not any(f["path"].lower().endswith(".asp") for f in asp):
        return None
    parsed = {f["path"]: parse_asp(f["path"], f["content"]) for f in asp}
    by_lower = {p.lower(): p for p in parsed}
    roots = site_roots(list(parsed))

    def root_of(path: str) -> str:
        return next((r for r in roots if not r or path.startswith(r + "/")), "")

    def resolve(src: str, inc: dict) -> str | None:
        target = inc["target"].replace("\\", "/")
        base = root_of(src) if inc["type"] == "virtual" else posixpath.dirname(src)
        cand = _norm(posixpath.join(base, target.lstrip("/"))) if inc["type"] == "virtual" else _norm(posixpath.join(base, target))
        if cand.lower() in by_lower:
            return by_lower[cand.lower()]
        # virtual paths often include the application name: try every suffix of the path
        parts = target.lstrip("/").split("/")
        for i in range(len(parts)):
            tail = "/".join(parts[i:]).lower()
            hit = next((p for lp, p in by_lower.items() if lp.endswith("/" + tail) or lp == tail), None)
            if hit:
                return hit
        return None

    for p in parsed.values():
        for inc in p["includes"]:
            inc["resolved"] = resolve(p["path"], inc)
    included_by: dict[str, list[dict]] = defaultdict(list)
    for p in parsed.values():
        for inc in p["includes"]:
            if inc["resolved"]:
                included_by[inc["resolved"]].append({"path": p["path"], "line": inc["line"]})

    def closure(path: str, seen: set | None = None) -> list[str]:
        seen = seen if seen is not None else set()
        for inc in parsed[path]["includes"]:
            r = inc.get("resolved")
            if r and r not in seen:
                seen.add(r)
                closure(r, seen)
        return sorted(seen)

    for p in parsed.values():
        p["site"] = root_of(p["path"])
        p["all_includes"] = closure(p["path"])
        scope = [p] + [parsed[i] for i in p["all_includes"]]
        p["guarded_by"] = [{"key": g, "in": s} for g, s in sorted({(g, s["path"]) for s in scope for g in s["guards"]})]
        p["windows_auth_any"] = any(s["windows_auth"] for s in scope)
        p["included_by"] = included_by.get(p["path"], [])
        # links resolved to other pages
        for ln in p["links"]:
            url = ln["url"].split("?")[0].replace("\\", "/")
            base = p["site"] if url.startswith("/") else posixpath.dirname(p["path"])
            cand = _norm(posixpath.join(base, url.lstrip("/")))
            ln["view_target"] = by_lower.get(cand.lower())
        # calls between functions available to this file (own + includes)
        known = {f["name"].lower(): (s["path"], f["name"]) for s in scope for f in s["functions"]}
        for f in p["functions"]:
            words = {w.lower() for w in p["_words"].get(f["name"], set())}
            f["calls"] = sorted({f"{known[w][1]}" for w in words if w in known and w != f["name"].lower()})[:40]
        p["uses_functions"] = sorted({known[w.lower()][1] for w in p["_page_words"] if w.lower() in known and known[w.lower()][0] != p["path"]})[:80]
    for p in parsed.values():
        p.pop("_words", None)
        p.pop("_page_words", None)

    sites = []
    for r in roots:
        members = [p for p in parsed.values() if p["site"] == r]
        if not members:
            continue
        pages = [p for p in members if p["kind"] == "asp_page"]
        sites.append({
            "root": r, "name": posixpath.basename(r) or "(site root)", "pages": len(pages), "includes": sum(1 for p in members if p["kind"] == "asp_include"),
            "global_asa": any(p["kind"] == "global_asa" for p in members), "lines": sum(p["lines"] for p in members),
            "com": sorted({c["progid"] for p in members for c in p["com"]}, key=str.lower),
            "functions": sum(len(p["functions"]) for p in members), "guarded_pages": sum(1 for p in pages if p["guarded_by"] or p["windows_auth_any"]),
            "dynamic": sum(len(p["dynamic"]) for p in members), "sql_injection": sum(len(p["sql_injection"]) for p in members),
            "on_error_resume_next": sum(p["on_error_resume_next"] for p in members),
            "session_keys": sorted({s["key"] for p in members for s in p["session"] if s["scope"] == "Session"}),
            "languages": sorted({p["language"] for p in members}),
            "unresolved_includes": [{"path": p["path"], "target": i["target"], "line": i["line"]} for p in members for i in p["includes"] if not i.get("resolved")][:50],
        })
    return {"files": list(parsed.values()), "sites": sites,
            "summary": {"sites": len(sites), "pages": sum(s["pages"] for s in sites), "includes": sum(s["includes"] for s in sites),
                        "com_objects": len({c for s in sites for c in s["com"]}), "functions": sum(s["functions"] for s in sites)}}


def as_views(model: dict) -> list[dict]:
    """Classic ASP files shaped like the code map's views, so the Code map lists and opens them."""
    out = []
    for p in model["files"]:
        out.append({
            "path": p["path"], "name": p["name"], "kind": {"asp_page": "classic_asp", "asp_include": "asp_include", "global_asa": "global_asa"}[p["kind"]],
            "model": None, "layout": None, "layout_resolved": None, "layout_source": None, "route": None, "code_behind_type": None,
            "partials": [{"name": i["target"], "line": i["line"], "resolved": i.get("resolved")} for i in p["includes"]],
            "components": [], "controls": [], "events": [], "rendered_by": [], "used_as_layout_by": [], "used_as_partial_by": p["included_by"],
            "handled_by": [],
            "links": [{"kind": f"asp_{ln['kind']}", "url": ln["url"], "line": ln["line"], "targets": [], **({"view_target": ln["view_target"]} if ln.get("view_target") else {})}
                      for ln in p["links"]][:300],
            "asp": {k: p[k] for k in ("language", "lines", "functions", "classes", "com", "data", "session", "request", "guards", "guarded_by", "windows_auth_any",
                                      "dynamic", "dynamic_nav", "sql_injection", "on_error_resume_next", "all_includes", "uses_functions", "site", "posts")},
        })
    return out
