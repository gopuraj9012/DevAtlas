"""Migration assistant phase 6.4: reporting inventory.

Finds the RDLC/RDL (Reporting Services, ReportViewer) and Crystal Reports (.rpt) files of the chosen projects, reads
their data sources, datasets, queries, fields, parameters, subreports and custom code, finds the code and pages that load
each one (ReportViewer and CrystalReportViewer controls, LocalReport/ServerReport, ReportDocument.Load, typed ReportClass
reports) with the data they are given, and recommends a target on .NET 10 with the reason and a rough size.
Nothing is converted: the write-up is `src.net10/REPORTS.md`.

Passwords in connection strings and in SetDatabaseLogon calls are masked.
"""
from __future__ import annotations

import os
import posixpath
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from . import net10

REPORT = "REPORTS.md"
EXTS = (".rdlc", ".rdl", ".rpt")
CODE_EXTS = (".cs", ".vb", ".aspx", ".ascx", ".master", ".cshtml", ".vbhtml")
MAX_RPT_BYTES = 20 * 1024 * 1024
ITEM_KINDS = ("Tablix", "Table", "Matrix", "List", "Chart", "Gauge", "Map", "Image", "Subreport", "Textbox")

TARGETS = {   # key -> (label, what it means)
    "ssrs": ("Reporting Services (paginated RDL)", "SQL Server Reporting Services, Power BI Report Server, or Power BI paginated reports in the cloud."),
    "rvcore": ("ReportViewerCore.NETCore", "A community port of the ReportViewer engine to .NET: the .rdlc stays as it is and the application keeps feeding the data. Check its license."),
    "razor": ("Razor page and a PDF library", "A Razor page for the screen and QuestPDF (or a similar library) for the PDF: for small lists that do not need a report engine."),
    "bridge": ("A .NET Framework 4.8 report service", "Keep the old reports running in a small .NET Framework 4.8 service called over HTTP while they are rebuilt."),
}


def _mask(text: str) -> str:
    return net10.SECRET_IN_CONN.sub(lambda m: m.group(1) + "***", text or "")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el, name):
    return next((c for c in el if _local(c.tag) == name), None)


def _kids(el, name) -> list:
    c = _child(el, name)
    return list(c) if c is not None else []


def _text(el, name, default=""):
    c = _child(el, name) if el is not None else None
    return (c.text or "").strip() if c is not None and c.text else default


def read_rdl(text: str) -> dict:
    """An .rdl/.rdlc definition -> data sources, datasets (query, fields), parameters, subreports, items, custom code."""
    root = ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    out = {"schema": root.tag.split("}")[0].strip("{").rsplit("/", 2)[-2] if "}" in root.tag else "", "data_sources": [], "datasets": [],
           "parameters": [], "subreports": [], "items": {}, "custom_code": False, "code_lines": 0, "embedded_images": 0, "expressions": 0}
    for el in root.iter():
        n = _local(el.tag)
        if n == "DataSource":
            cp = _child(el, "ConnectionProperties")
            ref = _text(el, "DataSourceReference")
            out["data_sources"].append({"name": el.get("Name", ""), "provider": _text(cp, "DataProvider"), "connect": _mask(_text(cp, "ConnectString")), "shared": ref})
        elif n == "DataSet" and el.get("Name"):
            q = _child(el, "Query")
            info = next((c for c in el if _local(c.tag) == "DataSetInfo"), None)
            fields = [f.get("Name", "") for f in _kids(el, "Fields") if _local(f.tag) == "Field"]
            qp = [p.get("Name", "") for p in _kids(q, "QueryParameters")] if q is not None else []
            out["datasets"].append({"name": el.get("Name"), "source": _text(q, "DataSourceName"), "command_type": _text(q, "CommandType", "Text"),
                                    "command": _mask(_text(q, "CommandText")), "fields": fields, "query_parameters": qp,
                                    "object_type": _text(info, "ObjectDataSourceType") if info is not None else "",
                                    "table": _text(info, "TableName") if info is not None else ""})
        elif n == "ReportParameter":
            out["parameters"].append({"name": el.get("Name", ""), "type": _text(el, "DataType", "String")})
        elif n == "Subreport":
            out["subreports"].append(_text(el, "ReportName"))
        elif n == "Code" and (el.text or "").strip():
            out["custom_code"] = True
            out["code_lines"] = len(el.text.strip().splitlines())
        elif n == "EmbeddedImage":
            out["embedded_images"] += 1
        if n in ITEM_KINDS and el.get("Name"):
            out["items"][n] = out["items"].get(n, 0) + 1
        if n == "Value" and (el.text or "").startswith("="):
            out["expressions"] += 1
    return out


def _utf16_strings(data: bytes, min_len: int = 3) -> list[str]:
    out = [m.group(0).decode("utf-16-le") for m in re.finditer(rb"(?:[\x20-\x7e]\x00){%d,}" % min_len, data)]
    out += [m.group(0).decode("ascii") for m in re.finditer(rb"[\x20-\x7e]{%d,}" % (min_len + 3), data)]
    return out


def read_rpt(data: bytes) -> dict:
    """Best effort on a Crystal Reports file (an OLE compound document): tables and fields from {Table.Field} references,
    parameters, SQL commands and subreports found in its text. Crystal has no .NET Core runtime, so nothing more is needed here."""
    ole = data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    strings = _utf16_strings(data[:MAX_RPT_BYTES])
    fields, params, sql, subs = [], [], [], []
    for s in strings:
        for t, f in re.findall(r"\{(\w+)\.(\w+)\}", s):
            if (t, f) not in fields:
                fields.append((t, f))
        for p in re.findall(r"\{\?([\w ]+)\}", s):
            if p not in params:
                params.append(p)
        if re.match(r"\s*(SELECT|EXEC|WITH)\b", s, re.I) and s not in sql:
            sql.append(_mask(s.strip())[:500])
        if s.lower().endswith(".rpt") and s not in subs:
            subs.append(s)
    tables = list(dict.fromkeys(t for t, _ in fields))
    groups = sum(1 for s in strings if re.match(r"Group #\d+", s))
    formulas = sum(1 for s in strings if re.search(r"\b(Sum|Count|Average|Maximum|Minimum|If|Then|ToText)\s*\(", s))
    return {"ole": ole, "tables": tables, "fields": [f"{t}.{f}" for t, f in fields], "parameters": params, "sql": sql, "subreports": subs,
            "groups": groups, "formulas": formulas, "bytes": len(data)}


# ------------------------------------------------------------------ usage in code and pages

_ATTR = r'\s*=\s*"([^"]+)"'


def find_usage(files: list[dict]) -> list[dict]:
    """Where reports are loaded: {report (as written), file, line, how, data[], server?}."""
    out = []

    def add(report, f, idx, how, data=None, **kw):
        out.append({"report": report.replace("\\", "/"), "file": f["path"], "line": f["content"].count("\n", 0, idx) + 1, "how": how, "data": data or [], **kw})
    for f in files:
        t = f["content"]
        low = f["path"].lower()
        if low.endswith((".aspx", ".ascx", ".master", ".cshtml", ".vbhtml")):
            for m in re.finditer(r"<\w+:ReportViewer\b.*?</\w+:ReportViewer>", t, re.S | re.I):
                block = m.group(0)
                rp = re.search(r"<LocalReport\b[^>]*ReportPath" + _ATTR, block, re.I)
                sp = re.search(r"<ServerReport\b[^>]*ReportPath" + _ATTR, block, re.I)
                ds = []
                for d in re.finditer(r"<\w+:ReportDataSource\b([^>]*)>", block, re.I):
                    a = dict(re.findall(r'(\w+)\s*=\s*"([^"]*)"', d.group(1)))
                    src = a.get("DataSourceId", "")
                    ods = re.search(r'<asp:ObjectDataSource\b[^>]*ID="' + re.escape(src) + r'"[^>]*>', t, re.I) if src else None
                    tn = re.search(r'TypeName="([^"]+)"', ods.group(0)) if ods else None
                    sm = re.search(r'SelectMethod="([^"]+)"', ods.group(0)) if ods else None
                    ds.append(f"{a.get('Name', '?')} <- {src}" + (f" ({tn.group(1)}.{sm.group(1)})" if tn and sm else ""))
                if rp:
                    add(rp.group(1), f, m.start(), "ReportViewer control (LocalReport)", ds)
                if sp:
                    srv = re.search(r"ReportServerUrl" + _ATTR, block, re.I)
                    add(sp.group(1), f, m.start(), "ReportViewer control (ServerReport)", ds, server=srv.group(1) if srv else "")
            for m in re.finditer(r"<\w+:CrystalReportSource\b.*?</\w+:CrystalReportSource>", t, re.S | re.I):
                fn = re.search(r"<Report\b[^>]*FileName" + _ATTR, m.group(0), re.I)
                if fn:
                    add(fn.group(1), f, m.start(), "CrystalReportSource control")
            continue
        if not low.endswith((".cs", ".vb")):
            continue
        for m in re.finditer(r"\.ReportPath\s*=\s*(?:Server\.MapPath\(\s*)?@?\"([^\"]+\.rdlc?)\"", t, re.I):
            win = t[m.end():m.end() + 1500]
            ds = [f"{d.group(1)} <- {d.group(2).strip()}" for d in re.finditer(r"new\s+ReportDataSource\s*\(\s*\"([^\"]+)\"\s*,\s*([^;]+?)\)\s*\)?\s*;", win)]
            how = "ServerReport.ReportPath" if "ServerReport" in t[max(0, m.start() - 80):m.start()] else "LocalReport.ReportPath"
            add(m.group(1), f, m.start(), how, ds)
        for m in re.finditer(r"ReportEmbeddedResource\s*=\s*\"([^\"]+)\"", t):
            add(m.group(1).rsplit(".", 2)[-2] + "." + m.group(1).rsplit(".", 1)[-1], f, m.start(), "LocalReport.ReportEmbeddedResource")
        for m in re.finditer(r"\.Load\s*\(\s*(?:Server\.MapPath\(\s*)?@?\"([^\"]+\.rpt)\"", t, re.I):
            win = t[m.end():m.end() + 1500]
            ds = [f"SetDataSource({d.group(1).strip()})" for d in re.finditer(r"\.SetDataSource\s*\(([^;]+?)\)\s*;", win)]
            logon = re.search(r"\.SetDatabaseLogon\s*\(([^;]*)\)\s*;", win)
            if logon:
                args = [a.strip() for a in logon.group(1).split(",")]
                if len(args) >= 2:
                    args[1] = '"***"'
                ds.append("SetDatabaseLogon(" + ", ".join(args) + ")")
            add(m.group(1), f, m.start(), "ReportDocument.Load", ds)
        for m in re.finditer(r"class\s+(\w+)\s*:\s*(?:CrystalDecisions\.CrystalReports\.Engine\.)?ReportClass\b", t):
            add(m.group(1) + ".rpt", f, m.start(), "typed report class")
    return out


# ------------------------------------------------------------------ recommendation

def recommend(r: dict) -> tuple[str, str, str]:
    """-> (target key, why, size S/M/L)."""
    if r["kind"] == "Crystal":
        d = r["detail"]
        size = "L" if len(d["subreports"]) > 1 or d["groups"] > 3 or d["formulas"] > 10 else "M" if d["subreports"] or d["groups"] or d["formulas"] > 2 or len(d["tables"]) > 2 else "S"
        if size == "S" and not d["subreports"]:
            return "razor", "Crystal Reports has no .NET Core runtime. A simple list like this one is quicker to rebuild as a page and a PDF than to move to another report engine.", size
        return "ssrs", (f"Crystal Reports has no .NET Core runtime. Rebuild it as an RDL paginated report ({len(d['tables'])} table(s), {d['groups']} group(s), "
                        f"{len(d['subreports'])} subreport(s)); until then a .NET Framework 4.8 report service can keep it running."), size
    d = r["detail"]
    items = d["items"]
    visual = sum(items.get(k, 0) for k in ("Chart", "Gauge", "Map"))
    size = "L" if d["subreports"] and (d["custom_code"] or visual) else "M" if d["subreports"] or d["custom_code"] or visual or len(d["datasets"]) > 2 else "S"
    server_data = [s for s in d["data_sources"] if s["shared"] or (s["provider"] and s["provider"] != "System.Data.DataSet")]
    if r["kind"] == "RDL" or any(u.get("server") is not None and "ServerReport" in u["how"] for u in r["used_by"]):
        return "ssrs", "A server report: keep it on Reporting Services or Power BI Report Server and link to it, or call the URL access or REST API, instead of the ReportViewer control.", size
    if server_data:
        return "ssrs", "The report queries the database itself, so it can move to Reporting Services or Power BI paginated reports with few changes (rename .rdlc to .rdl, add the data source).", size
    if size == "S" and not visual:
        return "razor", "One small table fed by the application: a Razor page plus a PDF library is simpler than keeping a report engine for it.", size
    return "rvcore", ("The application feeds the data, so the .rdlc can stay as it is with the community ReportViewer port on .NET 10"
                      + (", which also runs the custom code" if d["custom_code"] else "") + f"; or move it to Reporting Services and give it its own query."), size


# ------------------------------------------------------------------ step

def _walk(base: Path, dirs: list[str]):
    for d in dirs:
        root = base / d if d else base
        for r, sub, names in os.walk(root):
            sub[:] = [x for x in sub if x.lower() not in net10.SKIP_DIRS]
            for n in names:
                yield Path(r) / n


def inventory(base: Path, dirs: list[str]) -> list[dict]:
    paths = list(dict.fromkeys(_walk(base, dirs)))
    code = [{"path": p.relative_to(base).as_posix(), "content": p.read_text(encoding="utf-8-sig", errors="replace")} for p in paths if p.suffix.lower() in CODE_EXTS]
    usage = find_usage(code)
    reports = []
    for p in sorted(x for x in paths if x.suffix.lower() in EXTS):
        rel = p.relative_to(base).as_posix()
        ext = p.suffix.lower()
        r = {"file": rel, "kind": "Crystal" if ext == ".rpt" else "RDL" if ext == ".rdl" else "RDLC", "error": None}
        try:
            r["detail"] = read_rpt(p.read_bytes()) if ext == ".rpt" else read_rdl(p.read_text(encoding="utf-8-sig", errors="replace"))
        except ET.ParseError as e:
            r["detail"], r["error"] = None, f"could not read the XML: {e}"
        name = p.name.lower()
        r["used_by"] = [u for u in usage if posixpath.basename(u["report"]).lower() == name or u["report"].lower().endswith("/" + rel.lower())]
        r["target"], r["why"], r["size"] = recommend(r) if r["detail"] is not None else ("ssrs", "Unreadable definition: open it in the report designer first.", "M")
        reports.append(r)
    for r in reports:   # RDL subreports are named without extension, relative to the parent
        if r["kind"] != "Crystal" and r["detail"] is not None:
            stem = posixpath.splitext(posixpath.basename(r["file"]))[0]
            parents = [o for o in reports if o is not r and o.get("detail") and o["kind"] != "Crystal" and stem in o["detail"]["subreports"]]
            r["used_by"] += [{"report": stem, "file": o["file"], "line": 0, "how": f"subreport of {posixpath.basename(o['file'])}", "data": []} for o in parents]
    loaded = {posixpath.basename(u["report"]).lower() for u in usage}
    missing = sorted(u["report"] for u in usage if posixpath.basename(u["report"]).lower() not in {posixpath.basename(r["file"]).lower() for r in reports})
    for m in dict.fromkeys(missing):
        reports.append({"file": m, "kind": "Crystal" if m.lower().endswith(".rpt") else "RDLC", "detail": None, "error": "loaded by the code but the file is not in the project",
                        "used_by": [u for u in usage if u["report"] == m], "target": "ssrs", "why": "Find the file first.", "size": "M"})
    for r in reports:
        r["unused"] = not r["used_by"] and posixpath.basename(r["file"]).lower() not in loaded
    return reports


def report_md(reports: list[dict]) -> str:
    L = ["# Reports", "", "Generated by DevAtlas Migration Assistant (phase 6.4). An inventory only: no report is converted. Passwords are masked.", "",
         "| Report | Kind | Data | Used by | Recommended target | Size |", "|---|---|---|---|---|---|"]
    for r in reports:
        d = r["detail"] or {}
        data = (", ".join(ds["name"] for ds in d.get("datasets", [])) if r["kind"] != "Crystal" else ", ".join(d.get("tables", []))) or "-"
        L.append(f"| `{r['file']}` | {r['kind']} | {data} | {len(r['used_by'])}{' (unused?)' if r['unused'] else ''} | {TARGETS[r['target']][0]} | {r['size']} |")
    for r in reports:
        d = r["detail"]
        L += ["", f"## {r['file']}", "", f"**{r['kind']}.** Recommended: {TARGETS[r['target']][0]}. {r['why']} Size: {r['size']}."]
        if r["error"]:
            L.append(f"\n- {r['error']}")
        if d and r["kind"] != "Crystal":
            L += ["", "**Data sources**", ""]
            for s in d["data_sources"]:
                L.append(f"- `{s['name']}`: " + (f"shared data source `{s['shared']}`" if s["shared"] else
                         "the application supplies the data" if s["provider"] == "System.Data.DataSet" else f"{s['provider']} `{s['connect']}`"))
            L += ["", "**Datasets**", ""]
            for ds in d["datasets"]:
                q = "" if ds["command"].startswith("/*") else (f"; stored procedure `{ds['command']}`" if ds["command_type"] == "StoredProcedure" else f"; query `{ds['command'][:200]}`")
                obj = f"; object `{ds['object_type'].split(',')[0]}`" if ds["object_type"] else ""
                L.append(f"- `{ds['name']}` from `{ds['source']}`{q}{obj}; fields: {', '.join(ds['fields']) or '-'}"
                         + (f"; query parameters: {', '.join(ds['query_parameters'])}" if ds["query_parameters"] else ""))
            extra = []
            if d["parameters"]:
                extra.append("Parameters: " + ", ".join(f"{p['name']} ({p['type']})" for p in d["parameters"]))
            if d["subreports"]:
                extra.append("Subreports: " + ", ".join(d["subreports"]))
            if d["items"]:
                extra.append("Items: " + ", ".join(f"{v} {k}" for k, v in d["items"].items()))
            if d["custom_code"]:
                extra.append(f"Custom code: {d['code_lines']} line(s) of VB in <Code> (needs an engine that runs it, or rewriting the expressions)")
            if d["embedded_images"]:
                extra.append(f"Embedded images: {d['embedded_images']}")
            if extra:
                L += [""] + [f"- {x}" for x in extra]
        elif d:
            L += ["", f"- Tables: {', '.join(d['tables']) or 'none found'}", f"- Fields: {', '.join(d['fields'][:40]) or 'none found'}"]
            if d["parameters"]:
                L.append(f"- Parameters: {', '.join(d['parameters'])}")
            for s in d["sql"]:
                L.append(f"- Command: `{s[:200]}`")
            if d["subreports"]:
                L.append(f"- Subreports: {', '.join(d['subreports'])}")
            L.append(f"- Groups: {d['groups']}, formulas: {d['formulas']} (read from the file's text; open it in Crystal Reports for the full picture)")
        L += ["", "**Used by**", ""]
        L += [f"- {u['how']} in `{u['file']}`" + (f" line {u['line']}" if u["line"] else "") + (f"; data: {'; '.join(u['data'])}" if u["data"] else "")
              + (f"; server `{u['server']}`" if u.get("server") else "") for u in r["used_by"]] or ["- Nothing in the code loads it: check whether it is still used before moving it."]
    L += ["", "## Targets", "", "Size: S is about a day per report, M a few days, L a week or more."] + [f"- **{a}**: {b}" for a, b in TARGETS.values()]
    return "\n".join(L) + "\n"


def inventory_projects(base: Path, projects: list[dict]) -> tuple[list[str], list[str], dict]:
    """Runner step `reports`."""
    dirs = list(dict.fromkeys(posixpath.dirname(p["path"]) for p in projects if p["path"].lower().endswith("proj")))
    reports = inventory(base, dirs)
    if not reports:
        return [], [], {"reports": []}
    (base / net10.OUT_DIR).mkdir(parents=True, exist_ok=True)
    (base / net10.OUT_DIR / REPORT).write_text(report_md(reports), encoding="utf-8", newline="\n")
    counts: dict[str, int] = {}
    for r in reports:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    notes = [f"{len(reports)} report(s): " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) + f"; see {net10.OUT_DIR}/{REPORT}. Nothing was converted."]
    out = [{"file": r["file"], "kind": r["kind"], "target": r["target"], "target_label": TARGETS[r["target"]][0], "why": r["why"], "size": r["size"],
            "datasets": [ds["name"] for ds in (r["detail"] or {}).get("datasets", [])] if r["kind"] != "Crystal" else (r["detail"] or {}).get("tables", []),
            "used_by": [f"{u['file']}" + (f":{u['line']}" if u["line"] else "") for u in r["used_by"]], "unused": r["unused"], "error": r["error"]} for r in reports]
    return [f"{net10.OUT_DIR}/{REPORT}"], notes, {"reports": out}
