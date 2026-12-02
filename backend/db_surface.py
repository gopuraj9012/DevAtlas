"""Database surface, extracted from the code: which tables, views, procedures and functions exist, and which code uses them.

Schema side
  - .sql scripts (a .sqlproj's files, or any migration / schema script): CREATE/ALTER TABLE, VIEW, PROCEDURE, FUNCTION,
    TRIGGER, TYPE. Tables get columns, keys and foreign keys; procedures, functions, views and triggers get their parameters
    and the tables they read and write and the procedures they EXEC.
  - .edmx (Entity Framework 6 designer models): store tables and views, mapped stored procedures (function imports), and which
    context set maps to which table.
  - DbContext classes (EF6 and EF Core): DbSet<T> properties, [Table] attributes, ToTable(...) in OnModelCreating or
    IEntityTypeConfiguration<T>, and the entity's properties as columns when no script defines the table.

Code side (per method, from the code map plus a scan of the method's own source lines)
  - ADO.NET: new SqlCommand("...") / CommandText = ... with CommandType.StoredProcedure, constants resolved in the same file.
  - Dapper: Query/Execute(...) with SQL text or a procedure name (commandType: CommandType.StoredProcedure).
  - Microsoft Data Access Application Block: SqlHelper.ExecuteX(conn, CommandType.StoredProcedure, "Proc", ...).
  - EF: DbSet reads and writes, SqlQuery/FromSqlRaw/ExecuteSqlRaw text, EDMX function imports called on the context.

Only names, signatures, columns, parameters and links are kept. Procedure and method bodies are read at import and dropped.
"""
from __future__ import annotations

import posixpath
import re
from collections import defaultdict

MAX_OBJECTS = 5000
MAX_USAGES = 400

SQL_COMMENT_RX = re.compile(r"--[^\n]*|/\*.*?\*/", re.S)
CREATE_RX = re.compile(
    r"\b(?:CREATE|ALTER)\s+(?:OR\s+ALTER\s+)?(TABLE|VIEW|PROC|PROCEDURE|FUNCTION|TRIGGER|TYPE)\s+((?:\[[^\]]+\]|\w+)(?:\s*\.\s*(?:\[[^\]]+\]|\w+))?)", re.I)
GO_RX = re.compile(r"^\s*GO\s*$", re.I | re.M)
CTE_RX = re.compile(r"(?:\bWITH|,)\s*(\[?\w+\]?)\s*(?:\([^)]*\))?\s+AS\s*\(", re.I)
PARAM_RX = re.compile(r"(@\w+)\s+([\w.\[\]]+(?:\s*\([^)]*\))?)(?:\s*=\s*[^,]+?)?(\s+(?:OUTPUT|OUT))?(\s+READONLY)?\s*(?:,|$)", re.I)
TRIGGER_ON_RX = re.compile(r"\bON\s+((?:\[[^\]]+\]|\w+)(?:\s*\.\s*(?:\[[^\]]+\]|\w+))?)", re.I)
FK_RX = re.compile(r"FOREIGN\s+KEY\s*\(([^)]*)\)\s*REFERENCES\s+((?:\[[^\]]+\]|\w+)(?:\s*\.\s*(?:\[[^\]]+\]|\w+))?)\s*(?:\(([^)]*)\))?", re.I)
INLINE_REF_RX = re.compile(r"\bREFERENCES\s+((?:\[[^\]]+\]|\w+)(?:\s*\.\s*(?:\[[^\]]+\]|\w+))?)\s*(?:\(([^)]*)\))?", re.I)
PK_RX = re.compile(r"PRIMARY\s+KEY\s*(?:CLUSTERED|NONCLUSTERED)?\s*\(([^)]*)\)", re.I)

DBSET_RX = re.compile(r"^(?:[\w.]+\.)?(?:I?DbSet|ObjectSet|IObjectSet|DbQuery|Table)<\s*([\w.]+)\s*>$")
CONTEXT_BASES = {"DbContext", "IdentityDbContext", "ObjectContext", "IdentityUserContext", "ApiAuthorizationDbContext", "DataContext"}
TOTABLE_ENTITY_RX = re.compile(r"Entity<\s*([\w.]+)\s*>\s*\(\s*\)[^;]{0,600}?\.\s*ToTable\s*\(\s*\"([^\"]+)\"(?:\s*,\s*\"([^\"]+)\")?", re.S)
TOTABLE_CONFIG_RX = re.compile(r"IEntityTypeConfiguration<\s*([\w.]+)\s*>")
TOTABLE_ANY_RX = re.compile(r"\.\s*ToTable\s*\(\s*\"([^\"]+)\"(?:\s*,\s*\"([^\"]+)\")?")
TOTABLE_EF6_RX = re.compile(r"EntityTypeConfiguration<\s*([\w.]+)\s*>")

CS_STRING = r"(@?\"(?:[^\"\\]|\\.|\"\")*\"|[A-Za-z_][\w.]*)"
COMMAND_RXS = [
    ("ado", re.compile(r"new\s+(?:Sql|OleDb|Odbc|Oracle|MySql|Npgsql|SQLite|Sqlite|Db)?Command\s*\(\s*" + CS_STRING)),
    ("ado", re.compile(r"\bCommandText\s*=\s*" + CS_STRING)),
    ("dapper", re.compile(r"\.\s*(?:Query|QueryAsync|QueryFirst\w*|QuerySingle\w*|QueryMultiple\w*|Execute|ExecuteAsync|ExecuteScalar\w*|ExecuteReader\w*)"
                          r"\s*(?:<[^>()]*>)?\s*\(\s*(?:sql\s*:\s*)?" + CS_STRING)),
    ("sqlhelper", re.compile(r"\bSqlHelper\s*\.\s*\w+\s*\([^;]*?CommandType\s*\.\s*StoredProcedure\s*,\s*" + CS_STRING, re.S)),
    ("ef-sql", re.compile(r"\.\s*(?:SqlQuery|ExecuteSqlCommand\w*|FromSqlRaw|FromSqlInterpolated|FromSql|ExecuteSqlRaw\w*|ExecuteSqlInterpolated\w*|SqlQueryRaw)"
                          r"\s*(?:<[^>()]*>)?\s*\(\s*" + CS_STRING)),
]
CONST_RX = re.compile(r"\b(?:const\s+string|static\s+readonly\s+string)\s+(\w+)\s*=\s*(@?\"(?:[^\"\\]|\\.|\"\")*\")")
IDENT_SQL_RX = re.compile(r"^\[?[\w]+\]?(?:\.\[?[\w]+\]?)?$")


def _clean(name: str) -> tuple[str, str]:
    """'[dbo].[Orders]' -> ('dbo', 'Orders'); 'Orders' -> ('dbo', 'Orders')."""
    parts = [p.strip().strip("[]\"` ") for p in re.split(r"\s*\.\s*", name.strip()) if p.strip()]
    if not parts:
        return "dbo", ""
    return (parts[-2] if len(parts) >= 2 else "dbo"), parts[-1]


def _is_navigation(type_text: str, by_name: dict) -> bool:
    """A reference to another entity class (Company Company) is a navigation, not a column; enums and value types stay."""
    base = re.sub(r"[?\s]|^virtual", "", type_text).rsplit(".", 1)[-1]
    return any(t["kind"] in ("class", "record") for t in by_name.get(base, []))


def _key(name: str) -> str:
    return _clean(name)[1].lower()


def _line(text: str, idx: int) -> int:
    return text.count("\n", 0, idx) + 1


def _blank_comments(text: str) -> str:
    return SQL_COMMENT_RX.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)


def _split_top(text: str) -> list[str]:
    out, depth, cur = [], 0, []
    for c in text:
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        if c == "," and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
    if "".join(cur).strip():
        out.append("".join(cur))
    return out


def _paren_block(text: str, start: int) -> tuple[str, int]:
    i = text.find("(", start)
    if i < 0:
        return "", start
    depth = 0
    for j in range(i, len(text)):
        if text[j] == "(":
            depth += 1
        elif text[j] == ")":
            depth -= 1
            if depth == 0:
                return text[i + 1:j], j + 1
    return text[i + 1:], len(text)


def _sql_body_facts(body: str) -> dict:
    """Tables read and written, procedures executed, inside one SQL module."""
    from code_index import _sql_facts  # the same rules the C# side uses for SQL strings

    ctes = {m.group(1).strip("[]").lower() for m in CTE_RX.finditer(body)}
    reads, writes, execs = set(), set(), set()
    for stmt in re.split(r";|\n\s*\n|\bGO\b", body):
        for d in _sql_facts(stmt, 0):
            name = d["target"]
            if name.lower() in ctes or name.lower() in ("sysobjects", "objects", "tables", "columns", "inserted", "deleted"):
                continue
            {"read": reads, "write": writes, "proc": execs}[d["kind"]].add(name)
    return {"reads": sorted(reads - writes) + sorted(reads & writes), "writes": sorted(writes), "execs": sorted(execs)}


def parse_sql(path: str, content: str, database: str) -> list[dict]:
    text = _blank_comments(content.replace("﻿", ""))
    out = []
    matches = list(CREATE_RX.finditer(text))
    for i, m in enumerate(matches):
        kind = m.group(1).upper()
        kind = {"PROC": "procedure", "PROCEDURE": "procedure"}.get(kind, kind.lower())
        schema, name = _clean(m.group(2))
        if not name or name.startswith("#"):
            continue
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        go = GO_RX.search(text, m.end(), end)
        if go:
            end = go.start()
        chunk = text[m.end():end]
        obj = {"kind": kind, "schema": schema, "name": name, "database": database, "file": path, "line": _line(text, m.start()), "sources": ["sql"]}
        if kind == "table":
            block, _ = _paren_block(chunk, 0)
            cols, fks, pk = [], [], []
            for part in _split_top(block):
                p = part.strip()
                if not p:
                    continue
                if re.match(r"(CONSTRAINT\b|PRIMARY\s+KEY|FOREIGN\s+KEY|UNIQUE|CHECK|INDEX)", p, re.I):
                    if (pm := PK_RX.search(p)):
                        pk += [c.split()[0].strip("[]") for c in pm.group(1).split(",") if c.strip()]
                    if (fm := FK_RX.search(p)):
                        fks.append({"columns": [c.strip().strip("[]") for c in fm.group(1).split(",")], "table": _clean(fm.group(2))[1],
                                    "ref_columns": [c.strip().strip("[]") for c in (fm.group(3) or "").split(",") if c.strip()]})
                    continue
                cm = re.match(r"(\[[^\]]+\]|\w+)\s+(\[?[\w]+\]?(?:\s*\([^)]*\))?)(.*)", p, re.S)
                if not cm:
                    continue
                rest = cm.group(3)
                col = {"name": cm.group(1).strip("[]"), "type": cm.group(2).replace("[", "").replace("]", "").replace(" ", ""),
                       "nullable": not re.search(r"\bNOT\s+NULL\b", rest, re.I) and not re.search(r"PRIMARY\s+KEY", rest, re.I)}
                if re.search(r"\bIDENTITY\b", rest, re.I):
                    col["identity"] = True
                if re.search(r"PRIMARY\s+KEY", rest, re.I):
                    pk.append(col["name"])
                if (rm := INLINE_REF_RX.search(rest)):
                    fks.append({"columns": [col["name"]], "table": _clean(rm.group(1))[1], "ref_columns": [c.strip().strip("[]") for c in (rm.group(2) or "").split(",") if c.strip()]})
                cols.append(col)
            for c in cols:
                if c["name"] in pk:
                    c["pk"] = True
            obj.update({"columns": cols[:300], "foreign_keys": fks[:100]})
        elif kind in ("procedure", "function"):
            head_end = re.search(r"\bAS\b", chunk, re.I)
            head = chunk[: head_end.start()] if head_end else ""
            if kind == "function":
                head, _ = _paren_block(chunk, 0)
                rm = re.search(r"\bRETURNS\s+(?:(@\w+)\s+)?(\w+(?:\s*\([^)]*\))?)", chunk, re.I)
                obj["returns"] = rm.group(2) if rm else None
            params = []
            for pm in PARAM_RX.finditer(head.strip().strip("()")):
                params.append({"name": pm.group(1), "type": re.sub(r"\s+", "", pm.group(2)).replace("[", "").replace("]", ""),
                               "direction": "out" if pm.group(3) else "in", **({"readonly": True} if pm.group(4) else {})})
            obj["parameters"] = params[:100]
            obj.update(_sql_body_facts(chunk[head_end.end():] if head_end else chunk))
        elif kind in ("view", "trigger"):
            if kind == "trigger" and (on := TRIGGER_ON_RX.search(chunk)):
                obj["on_table"] = _clean(on.group(1))[1]
            body = chunk[re.search(r"\bAS\b", chunk, re.I).end():] if re.search(r"\bAS\b", chunk, re.I) else chunk
            obj.update(_sql_body_facts(body))
        elif kind == "type":
            if re.search(r"\bAS\s+TABLE\b", chunk, re.I):
                block, _ = _paren_block(chunk, re.search(r"\bAS\s+TABLE\b", chunk, re.I).end())
                obj["columns"] = [{"name": cm.group(1).strip("[]"), "type": cm.group(2)} for part in _split_top(block)
                                  if (cm := re.match(r"\s*(\[[^\]]+\]|\w+)\s+(\[?\w+\]?(?:\s*\([^)]*\))?)", part))][:100]
                obj["kind"] = "table_type"
        out.append(obj)
    return out


def parse_edmx(path: str, content: str) -> tuple[list[dict], dict[str, str], dict[str, str]]:
    """EF6 designer model -> (store objects, context set -> store table, function import -> procedure)."""
    objs: list[dict] = []
    storage = re.search(r"<edmx:StorageModels>(.*?)</edmx:StorageModels>", content, re.S)
    mapping = re.search(r"<edmx:Mappings>(.*?)</edmx:Mappings>", content, re.S)
    ssdl = storage.group(1) if storage else ""
    db = posixpath.splitext(posixpath.basename(path))[0]
    attrs = lambda s: dict(re.findall(r"([\w:]+)\s*=\s*\"([^\"]*)\"", s))  # noqa: E731
    for m in re.finditer(r"<EntitySet\b([^>]*?)/?>", ssdl):
        a = attrs(m.group(1))
        kind = "view" if a.get("store:Type") == "Views" else "table"
        objs.append({"kind": kind, "schema": a.get("Schema") or "dbo", "name": a.get("Table") or a.get("Name"), "database": db, "file": path,
                     "line": _line(content, (storage.start(1) if storage else 0) + m.start()), "sources": ["edmx"], "store_set": a.get("Name")})
    for m in re.finditer(r"<EntityType\s+Name=\"(\w+)\"\s*>(.*?)</EntityType>", ssdl, re.S):
        cols = [{"name": pa.get("Name"), "type": pa.get("Type", "") + (f"({pa['MaxLength']})" if pa.get("MaxLength") else ""), "nullable": pa.get("Nullable", "true") != "false"}
                for pa in (attrs(x) for x in re.findall(r"<Property\b([^>]*?)/?>", m.group(2)))]
        keys = re.findall(r"<PropertyRef\s+Name=\"(\w+)\"", m.group(2))
        for c in cols:
            if c["name"] in keys:
                c["pk"] = True
        for o in objs:
            if o.get("store_set") == m.group(1) or (o["name"] == m.group(1) and "columns" not in o):
                o["columns"] = cols
    for m in re.finditer(r"<Function\b([^>]*?)(?:/>|>(.*?)</Function>)", ssdl, re.S):
        a = attrs(m.group(1))
        kind = "procedure" if a.get("IsComposable", "true").lower() == "false" else "function"
        params = [{"name": "@" + pa.get("Name", ""), "type": pa.get("Type", ""), "direction": "out" if pa.get("Mode", "In") != "In" else "in"}
                  for pa in (attrs(x) for x in re.findall(r"<Parameter\b([^>]*?)/?>", m.group(2) or ""))]
        objs.append({"kind": kind, "schema": a.get("Schema") or "dbo", "name": a.get("StoreFunctionName") or a.get("Name"), "database": db, "file": path,
                     "line": _line(content, (storage.start(1) if storage else 0) + m.start()), "sources": ["edmx"], "parameters": params})
    set_to_table: dict[str, str] = {}
    imports: dict[str, str] = {}
    msl = mapping.group(1) if mapping else ""
    store_names = {o.get("store_set"): o["name"] for o in objs if o.get("store_set")}
    for m in re.finditer(r"<EntitySetMapping\s+Name=\"(\w+)\"\s*>(.*?)</EntitySetMapping>", msl, re.S):
        frag = re.search(r"StoreEntitySet=\"(\w+)\"", m.group(2))
        if frag:
            set_to_table[m.group(1).lower()] = store_names.get(frag.group(1), frag.group(1))
    for m in re.finditer(r"<FunctionImportMapping\s+([^>]*?)/?>", msl):
        a = attrs(m.group(1))
        if a.get("FunctionImportName") and a.get("FunctionName"):
            imports[a["FunctionImportName"]] = a["FunctionName"].rsplit(".", 1)[-1]
    return objs, set_to_table, imports


def scan_member_sql(types: list[dict], files: list[dict]) -> None:
    """Add ADO.NET / Dapper / SqlHelper / raw EF SQL access to each method's data_access, from its own source lines."""
    from code_index import PROC_NAME_RX, _sql_facts

    by_path = {f["path"]: f["content"] for f in files if f["path"].lower().endswith(".cs")}
    lines_cache: dict[str, list[str]] = {}
    consts_cache: dict[str, dict[str, str]] = {}

    def literal(tok: str, consts: dict[str, str]) -> str | None:
        if tok.startswith("@\""):
            return tok[2:-1].replace('""', '"')
        if tok.startswith('"'):
            return tok[1:-1].replace('\\"', '"').replace("\\n", "\n").replace("\\r", " ").replace("\\t", " ")
        return consts.get(tok.rsplit(".", 1)[-1])

    for t in types:
        for m in t["members"]:
            if m["kind"] not in ("method", "constructor") or not m.get("end_line"):
                continue
            path = m.get("file") or t["file"]
            if path not in by_path:
                continue
            if path not in lines_cache:
                lines_cache[path] = by_path[path].split("\n")
                consts_cache[path] = {k: v[2:-1] if v.startswith("@") else v[1:-1] for k, v in CONST_RX.findall(by_path[path])}
            body = "\n".join(lines_cache[path][m["line"] - 1: m["end_line"]])
            if not re.search(r"Command|Query|Execute|SqlHelper|SqlQuery|FromSql", body):
                continue
            body = re.sub(r"//[^\n]*", "", body)
            is_proc = bool(re.search(r"CommandType\s*\.\s*StoredProcedure", body))
            found: list[dict] = []
            for via, rx in COMMAND_RXS:
                for cm in rx.finditer(body):
                    text = literal(cm.group(1), consts_cache[path])
                    if not text:
                        continue
                    line = m["line"] + body.count("\n", 0, cm.start())
                    stripped = text.strip()
                    if IDENT_SQL_RX.match(stripped) and (is_proc or via == "sqlhelper" or PROC_NAME_RX.match(stripped)):
                        found.append({"kind": "proc", "target": _clean(stripped)[1], "via": via, "line": line})
                    elif not IDENT_SQL_RX.match(stripped):
                        found += [{**d, "via": via, "line": line} for d in _sql_facts(text, line)]
            if not found:
                continue
            have = {(d["kind"], d["target"].lower()) for d in m.get("data_access", [])}
            for d in found:
                if (d["kind"], d["target"].lower()) not in have:
                    have.add((d["kind"], d["target"].lower()))
                    m.setdefault("data_access", []).append(d)


def build_db_surface(types: list[dict], files: list[dict], views: list[dict] | None = None) -> dict:
    objects: dict[tuple[str, str], dict] = {}   # (kind-family, key) -> object

    def family(kind: str) -> str:
        return "routine" if kind in ("procedure", "function") else "relation" if kind in ("table", "view") else kind

    def put(o: dict) -> dict:
        k = (family(o["kind"]), o["name"].lower())
        cur = objects.get(k)
        if cur is None:
            if len(objects) >= MAX_OBJECTS:
                return o
            objects[k] = {**o, "used_by": [], "via_procedures": []}
            return objects[k]
        for src in o.get("sources", []):
            if src not in cur["sources"]:
                cur["sources"].append(src)
        for f in ("columns", "parameters", "foreign_keys", "reads", "writes", "execs", "returns", "on_table"):
            if o.get(f) and not cur.get(f):
                cur[f] = o[f]
        if "sql" in o.get("sources", []) and cur.get("file") != o["file"] and cur["sources"][0] != "sql":
            cur["file"], cur["line"] = o["file"], o["line"]
        return cur

    # ---- databases: a .sqlproj owns the scripts under its folder
    sqlprojs = sorted(((posixpath.dirname(f["path"]), posixpath.splitext(posixpath.basename(f["path"]))[0]) for f in files if f["path"].lower().endswith(".sqlproj")),
                      key=lambda x: len(x[0]), reverse=True)
    databases: dict[str, dict] = {}
    for d, name in sqlprojs:
        databases[name] = {"name": name, "source": "sqlproj", "path": d}

    def db_of(path: str) -> str:
        for d, name in sqlprojs:
            if not d or path.startswith(d + "/"):
                return name
        return "(scripts)"

    for f in files:
        if f["path"].lower().endswith(".sql"):
            db = db_of(f["path"])
            databases.setdefault(db, {"name": db, "source": "scripts", "path": None})
            for o in parse_sql(f["path"], f["content"], db):
                put(o)

    set_tables: dict[str, str] = {}
    func_imports: dict[str, str] = {}
    for f in files:
        if f["path"].lower().endswith(".edmx"):
            objs, sets, imports = parse_edmx(f["path"], f["content"])
            db = posixpath.splitext(posixpath.basename(f["path"]))[0]
            databases.setdefault(db, {"name": db, "source": "edmx", "path": f["path"]})
            for o in objs:
                put(o)
            set_tables.update(sets)
            func_imports.update(imports)

    # ---- EF contexts
    by_id = {t["id"]: t for t in types}
    by_name: dict[str, list[dict]] = defaultdict(list)
    for t in types:
        by_name[t["name"]].append(t)
    texts = {f["path"]: f["content"] for f in files if f["path"].lower().endswith(".cs")}

    def bases_of(t: dict, seen: set | None = None) -> set[str]:
        seen = seen or set()
        names = {re.sub(r"<.*$", "", b).rsplit(".", 1)[-1] for b in t.get("bases", [])} | set(t.get("all_bases") or [])
        for b in t.get("base_types", []):
            if b in by_id and b not in seen:
                seen.add(b)
                names |= bases_of(by_id[b], seen) | {by_id[b]["name"]}
        return names

    entity_tables: dict[str, tuple[str, str | None, str]] = {}    # entity name -> (table, schema, how)
    for path, text in texts.items():
        for m in TOTABLE_ENTITY_RX.finditer(text):
            entity_tables[m.group(1).rsplit(".", 1)[-1]] = (m.group(2), m.group(3), f"ToTable in {posixpath.basename(path)}")
        cfg = TOTABLE_CONFIG_RX.search(text) or TOTABLE_EF6_RX.search(text)
        if cfg and (tt := TOTABLE_ANY_RX.search(text)):
            entity_tables.setdefault(cfg.group(1).rsplit(".", 1)[-1], (tt.group(1), tt.group(2), f"ToTable in {posixpath.basename(path)}"))
    for t in types:
        ta = next((a for a in t.get("attributes", []) if a["name"] == "Table" and a.get("args")), None)
        if ta:
            schema = re.search(r"Schema\s*=\s*\"([^\"]+)\"", ta.get("text", ""))
            entity_tables.setdefault(t["name"], (ta["args"][0], schema.group(1) if schema else None, "[Table] attribute"))

    contexts = []
    for t in types:
        if t["kind"] != "class" or not (bases_of(t) & CONTEXT_BASES) or t["name"] in CONTEXT_BASES:
            continue
        sets = []
        for m in t["members"]:
            if m["kind"] != "property":
                continue
            dm = DBSET_RX.match((m.get("type") or "").strip())
            if not dm:
                continue
            entity = dm.group(1).rsplit(".", 1)[-1]
            mapped = entity_tables.get(entity)
            table = mapped[0] if mapped else set_tables.get(m["name"].lower()) or m["name"]
            how = mapped[2] if mapped else ("EDMX mapping" if m["name"].lower() in set_tables else "DbSet name (EF convention)")
            ent = (by_name.get(entity) or [None])[0]
            sets.append({"name": m["name"], "entity": entity, "entity_id": ent["id"] if ent else None, "table": table, "how": how, "line": m.get("line")})
            if not any(k == ("relation", table.lower()) for k in objects):
                cols = [{"name": p["name"], "type": p.get("type", "")} for p in (ent or {}).get("members", []) if p["kind"] == "property"
                        and not DBSET_RX.match(p.get("type") or "") and not re.match(r"^(?:virtual\s+)?(?:I?Collection|List|IList|IEnumerable|HashSet|ISet)<", p.get("type") or "")
                        and not _is_navigation(p.get("type") or "", by_name)]
                put({"kind": "table", "schema": (mapped[1] if mapped and mapped[1] else "dbo"), "name": table, "database": t["name"], "file": (ent or t)["file"],
                     "line": (ent or t).get("line"), "sources": ["ef"], "columns": cols[:200]})
            obj = objects.get(("relation", table.lower()))
            if obj is not None:
                obj.setdefault("entities", [])
                if entity not in [e["entity"] for e in obj["entities"]]:
                    obj["entities"].append({"entity": entity, "entity_id": ent["id"] if ent else None, "context": t["name"], "set": m["name"]})
                if "ef" not in obj["sources"]:
                    obj["sources"].append("ef")
        if sets:
            databases.setdefault(t["name"], {"name": t["name"], "source": "dbcontext", "path": t["file"]})
            contexts.append({"id": t["id"], "name": t["name"], "file": t["file"], "line": t.get("line"), "sets": sets, "project": t.get("project")})

    set_to_table = {s["name"].lower(): s["table"] for c in contexts for s in c["sets"]}
    set_to_table.update({k: v for k, v in set_tables.items() if k not in set_to_table})

    # ---- usages from code
    usages = 0
    for t in types:
        for m in t["members"]:
            acc = list(m.get("data_access", []))
            for c in m.get("calls", []):
                name = re.sub(r"\(\)$", "", c["label"]).rsplit(".", 1)[-1]
                if name in func_imports and not c.get("targets"):
                    acc.append({"kind": "proc", "target": func_imports[name], "via": "edmx", "line": c["line"]})
            for d in acc:
                kind = "exec" if d["kind"] == "proc" else d["kind"]
                target = d["target"]
                if d.get("via") == "ef":
                    target = set_to_table.get(target.lower(), target)
                fam = "routine" if kind == "exec" else "relation"
                obj = objects.get((fam, _key(target)))
                if obj is None and d.get("via") == "ef":
                    continue   # context.Database / httpContext.Response look like sets by name alone; only known sets count
                if obj is None:
                    if len(objects) >= MAX_OBJECTS:
                        continue
                    obj = put({"kind": "procedure" if kind == "exec" else "table", "schema": "dbo", "name": _clean(target)[1], "database": None, "file": None, "line": None,
                               "sources": [], "defined": False})
                if len(obj["used_by"]) < MAX_USAGES:
                    obj["used_by"].append({"member": m["id"], "type": t["id"], "label": f"{t['name']}.{m['name']}", "layer": t.get("layer"), "kind": kind,
                                           "via": d.get("via"), "file": m.get("file") or t["file"], "line": d.get("line"), "project": t.get("project")})
                    usages += 1

    # ---- classic ASP pages and includes (ADO from VBScript)
    for v in views or []:
        a = v.get("asp")
        if not a:
            continue
        for d in a.get("data", []):
            kind = "exec" if d["kind"] == "proc" else d["kind"]
            fam = "routine" if kind == "exec" else "relation"
            obj = objects.get((fam, _key(d["target"])))
            if obj is None:
                if len(objects) >= MAX_OBJECTS:
                    continue
                obj = put({"kind": "procedure" if kind == "exec" else "table", "schema": "dbo", "name": _clean(d["target"])[1], "database": None, "file": None,
                           "line": None, "sources": [], "defined": False})
            if len(obj["used_by"]) < MAX_USAGES:
                obj["used_by"].append({"member": None, "type": None, "view": v["path"], "label": v["name"], "layer": "Classic ASP", "kind": kind,
                                       "via": "ado", "file": v["path"], "line": d.get("line"), "project": a.get("site")})
                usages += 1

    # ---- procedures -> tables, and the reverse
    for o in list(objects.values()):
        for rel, kind in (("reads", "read"), ("writes", "write")):
            for tbl in o.get(rel, []):
                target = objects.get(("relation", tbl.lower()))
                if target is not None and o["kind"] in ("procedure", "function", "view", "trigger"):
                    target["via_procedures"].append({"name": o["name"], "kind": o["kind"], "access": kind})
        for p in o.get("execs", []):
            target = objects.get(("routine", p.lower()))
            if target is not None:
                target.setdefault("called_by_procedures", []).append(o["name"])

    out = []
    for o in objects.values():
        o.setdefault("defined", bool(o.get("file")) and bool(o.get("sources")))
        o["key"] = f"{o['kind']}:{o['schema']}.{o['name']}".lower()
        readers = {u["label"] for u in o["used_by"] if u["kind"] == "read"}
        writers = {u["label"] for u in o["used_by"] if u["kind"] == "write"}
        o["counts"] = {"code": len({u["member"] for u in o["used_by"]}), "readers": len(readers), "writers": len(writers), "procedures": len(o["via_procedures"])}
        out.append(o)
    out.sort(key=lambda o: ({"table": 0, "view": 1, "procedure": 2, "function": 3, "trigger": 4, "table_type": 5}.get(o["kind"], 9), o["name"].lower()))
    procs = [o for o in out if o["kind"] == "procedure"]
    tables = [o for o in out if o["kind"] in ("table", "view")]
    summary = {
        "databases": list(databases.values()),
        "tables": sum(1 for o in out if o["kind"] == "table"), "views": sum(1 for o in out if o["kind"] == "view"),
        "procedures": len(procs), "functions": sum(1 for o in out if o["kind"] == "function"), "triggers": sum(1 for o in out if o["kind"] == "trigger"),
        "contexts": len(contexts), "usages": usages,
        "procedures_called_from_code": sum(1 for p in procs if p["used_by"]),
        "procedures_unused": sum(1 for p in procs if p.get("defined") and not p["used_by"] and not p.get("called_by_procedures")),
        "called_not_defined": sum(1 for o in out if not o.get("defined") and o["used_by"]),
        "tables_written_by_code": sum(1 for o in tables if any(u["kind"] == "write" for u in o["used_by"]) or any(v["access"] == "write" for v in o["via_procedures"])),
    }
    return {"objects": out, "contexts": contexts, "summary": summary}
