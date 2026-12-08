"""Step 2.1: the runner. Applies preparation steps on a migration branch, builds, and records what happened.

Your working copy is never edited:
  - source in a git repository: a git worktree under MIGRATION_WORKSPACE on a new branch `migration/<plan>/<run>`
  - source not in git: a one-time snapshot copy under MIGRATION_WORKSPACE becomes a local git repository (baseline commit),
    and each run gets a worktree branch of that snapshot; the result can be downloaded as a patch

Steps: sdk_style (2.2), retarget (2.3), multitarget (2.4), code_fixes (2.5, via the Roslyn analyzer's fix command), then
commit, `dotnet build` and optionally `dotnet test`. Every command's output goes to the run's log.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import adapters, characterize, classic, codebehind, convert, corewcf, remoting, reporting, service_api, gateway, net10, razor, recorder, state_map, workspace

GIT_ID = ["-c", "user.name=DevAtlas Migration Assistant", "-c", "user.email=migration@devatlas.local", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]
SNAPSHOT_SKIP = {"bin", "obj", "packages", ".vs", ".git", "node_modules", "testresults"}
STEPS = ["sdk_style", "retarget", "multitarget", "code_fixes", "scaffold", "razor_pages", "codebehind", "classic_asp", "corewcf", "rest_api", "grpc_api", "remoting", "reports", "state_map", "rewrite", "recorder", "adapters", "characterize", "gateway", "build_fix"]
NET10_STEPS = {"scaffold", "razor_pages", "codebehind", "classic_asp", "corewcf", "rest_api", "grpc_api", "remoting", "reports", "state_map", "rewrite", "recorder", "adapters", "characterize", "gateway", "build_fix"}
CONVERT_RULES = "mvc,webapi,config,httpcontext"
MAX_FIX_ROUNDS = 3
FIX_RULES = ["httpcontext", "appsettings", "binaryformatter"]
MAX_LOG = 400_000
MAX_DIFF = 400_000
LIVE: dict[str, list[str]] = {}           # run id -> log lines while it runs
_LOCK = threading.Lock()


class RunError(Exception):
    pass


def _log(run_id: str, line: str) -> None:
    with _LOCK:
        buf = LIVE.setdefault(run_id, [])
        if sum(len(x) for x in buf[-2000:]) < MAX_LOG:
            buf.append(line.rstrip()[:2000])


def _cmd(run_id: str, args: list[str], cwd: Path, timeout: int = 900, check: bool = True) -> subprocess.CompletedProcess:
    shown = " ".join(a for a in args if not a.startswith(("user.", "commit.", "core.")) and a != "-c")
    _log(run_id, f"$ {shown}")
    try:
        p = subprocess.run(args, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RunError(f"Timed out after {timeout}s: {shown}")
    except OSError as e:
        raise RunError(f"Could not start {args[0]}: {e}")
    for line in (p.stdout + ("\n" + p.stderr if p.stderr.strip() else "")).splitlines()[-400:]:
        if line.strip():
            _log(run_id, "  " + line)
    if check and p.returncode != 0:
        raise RunError(f"{shown} failed with exit code {p.returncode}")
    return p


def _git(run_id: str, args: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
    return _cmd(run_id, ["git", *GIT_ID, *args], cwd, timeout=600, check=check)


def git_top(path: Path) -> Path | None:
    try:
        p = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=str(path), capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return Path(p.stdout.strip()) if p.returncode == 0 and p.stdout.strip() else None


def _copy_snapshot(src: Path, dest: Path) -> None:
    def ignore(d, names):
        return [n for n in names if n.lower() in SNAPSHOT_SKIP or n.lower().endswith((".user", ".suo")) or os.path.islink(os.path.join(d, n))]   # links could point outside
    shutil.copytree(src, dest, ignore=ignore, symlinks=False)


def prepare(run_id: str, plan_key: str, source: Path, branch: str, start: str | None = None) -> dict:
    """Create the run's worktree (from HEAD, or from branch `start`). Returns {mode, repo, worktree, prefix, base}."""
    ws = workspace.workspace_path() / plan_key
    ws.mkdir(parents=True, exist_ok=True)
    top = git_top(source)
    if top is not None:
        mode, repo = "worktree", top
        dirty = _git(run_id, ["status", "--porcelain"], repo, check=False).stdout.strip()
        if dirty:
            _log(run_id, "Note: the repository has uncommitted changes; the run starts from the last commit (HEAD) and leaves them alone.")
        prefix = os.path.relpath(source, top).replace("\\", "/")
        prefix = "" if prefix == "." else prefix
    else:
        mode, repo, prefix = "snapshot", ws / "baseline", ""
        if not (repo / ".git").exists():
            _log(run_id, f"{source} is not in git: making a snapshot copy at {repo} (your folder is not changed).")
            if repo.exists():
                shutil.rmtree(repo)
            _copy_snapshot(source, repo)
            _git(run_id, ["init", "-q"], repo)
            (repo / ".gitattributes").write_text("* -text\n", encoding="utf-8")
            _git(run_id, ["add", "-A"], repo)
            _git(run_id, ["commit", "-q", "-m", f"Baseline snapshot of {source.name}"], repo)
    base = _git(run_id, ["rev-parse", start or "HEAD"], repo).stdout.strip()
    wt = ws / run_id
    _git(run_id, ["worktree", "add", "-b", branch, str(wt), start or "HEAD"], repo)
    return {"mode": mode, "repo": str(repo), "worktree": str(wt), "prefix": prefix, "base": base}


def _read(path: Path) -> tuple[str, dict]:
    """The text exactly as stored (line ends untouched), plus how to write new text back the same way (BOM, CRLF)."""
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig", errors="replace")
    return text, {"bom": bom, "crlf": "\r\n" in text}


def _write(path: Path, text: str, fmt: dict) -> None:
    if fmt.get("crlf") and "\r\n" not in text:   # freshly generated text (the SDK-style project) follows the old file's line ends
        text = text.replace("\n", "\r\n")
    path.write_bytes((b"\xef\xbb\xbf" if fmt.get("bom") else b"") + text.encode("utf-8"))


def _files(root: Path) -> list[str]:
    out = []
    for dirpath, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d.lower() not in SNAPSHOT_SKIP]
        for n in names:
            out.append(os.path.relpath(os.path.join(dirpath, n), root).replace("\\", "/"))
    return out


def inside(base: Path, rel: str) -> bool:
    """A relative path that stays under `base` (no absolute paths, drive letters or `..`, even through links)."""
    if not rel or rel.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", rel) or ".." in re.split(r"[\\/]", rel):
        return False
    try:
        (base / rel).resolve().relative_to(base.resolve())
    except (ValueError, OSError):
        return False
    return True


def apply_steps(run_id: str, wt: Path, prefix: str, projects: list[dict], steps: list[str], rules: list[str], analyzer: tuple | None,
                state: dict | None = None) -> list[dict]:
    """projects: [{path (relative to the import root), kind, framework, family, library_ok}].
    `state` collects what later stages need: net10 build targets, the build-fix result, leftover errors, the smoke test."""
    state = state if state is not None else {}
    results = []
    base = wt / prefix if prefix else wt
    bad = [p["path"] for p in projects if not inside(base, p["path"])]
    if bad:
        _log(run_id, f"Skipped work items whose path leaves the solution folder: {', '.join(bad[:5])}")
        projects = [p for p in projects if p["path"] not in bad]
    all_files = _files(base)
    for step in steps:
        notes, changed = [], []
        _log(run_id, f"== {step}")
        if step in ("sdk_style", "retarget", "multitarget"):
            for p in projects:
                if p.get("kind") == "Classic ASP site":
                    continue
                csproj = base / p["path"]
                if not csproj.is_file():
                    notes.append(f"{p['path']}: not found in the branch")
                    continue
                text, fmt = _read(csproj)
                if step == "sdk_style":
                    if convert.is_sdk_style(text):
                        continue
                    pc = csproj.parent / "packages.config"
                    new, n = convert.to_sdk_style(text, p["path"], convert.project_dir_files("", p["path"], all_files),
                                                  _read(pc)[0] if pc.is_file() else None)
                    _write(csproj, new, fmt)
                    if pc.is_file():
                        pc.unlink()
                    wc = next((csproj.parent / n for n in ("Web.config", "web.config") if (csproj.parent / n).is_file()), None)
                    if wc and convert.SYSTEMWEB_SDK in new:
                        t, wfmt = _read(wc)
                        nt, d = convert.codedom_config(t)
                        if d:
                            _write(wc, nt, wfmt)
                            changed.append(f"{os.path.dirname(p['path'])}/{wc.name}".lstrip("/"))
                    notes += [f"{p['path']}: {x}" for x in n]
                    changed.append(p["path"])
                elif step == "retarget":
                    new, did = convert.retarget(text)
                    if did:
                        _write(csproj, new, fmt)
                        changed.append(p["path"])
                    for cfg in ("app.config", "web.config", "App.config", "Web.config", "packages.config"):
                        f = csproj.parent / cfg
                        if f.is_file():
                            t, ffmt = _read(f)
                            fn = convert.retarget_packages_config if cfg == "packages.config" else convert.retarget_config
                            nt, d = fn(t)
                            if d:
                                _write(f, nt, ffmt)
                                changed.append(f"{os.path.dirname(p['path'])}/{cfg}".lstrip("/"))
                else:
                    if not p.get("library_ok"):
                        continue
                    new, did = convert.multitarget(text)
                    if did:
                        _write(csproj, new, fmt)
                        changed.append(p["path"])
                        notes.append(f"{p['path']}: now builds for net48 and netstandard2.0")
        elif step == "code_fixes":
            if analyzer is None:
                notes.append("Roslyn analyzer is not built; code fixes skipped.")
            else:
                with tempfile.TemporaryDirectory() as td:
                    out = Path(td) / "fix.json"
                    _cmd(run_id, [*analyzer, "fix", str(base), "--rules", ",".join(rules), "-o", str(out)], wt, timeout=900)
                    rep = json.loads(out.read_text(encoding="utf-8"))
                for c in rep.get("changes", [])[:500]:
                    changed.append(c["file"])
                notes.append(f"{len(rep.get('changes', []))} code changes; generated {', '.join(rep.get('generated', [])) or 'nothing'}")
                for rule in rules:
                    n = sum(1 for c in rep.get("changes", []) if c["rule"] == rule)
                    if n:
                        notes.append(f"{rule}: {n}")
        elif step == "scaffold":
            made = net10.scaffold(base, projects)
            (base / net10.OUT_DIR).mkdir(exist_ok=True)
            (base / net10.OUT_DIR / ".gitignore").write_text("bin/\nobj/\n", encoding="utf-8")
            for r in made:
                changed += r["files"]
                notes += [f"{r['project']}: {n}" for n in r["notes"]]
                r["_base"] = str(base)
            state["net10_targets"] = net10.build_targets(made)
            for r in made:
                r.pop("_base", None)
            state["net10_projects"] = [{k: r.get(k) for k in ("project", "new_project", "shape", "sdk", "lines", "skipped")} for r in made]
            webapi = next((f for f in all_files if f.lower().endswith("app_start/webapiconfig.cs")), None)
            state["api_route"] = net10.parse_api_route((base / webapi).read_text(encoding="utf-8-sig", errors="replace")) if webapi else None
            notes.insert(0, f"{sum(1 for r in made if not r['skipped'])} .NET 10 project(s) created in {net10.OUT_DIR}/ next to the old ones.")
        elif step == "rewrite":
            target = base / net10.OUT_DIR
            if analyzer is None:
                notes.append("Roslyn analyzer is not built; MVC and Web API rewrites skipped.")
            elif not target.is_dir():
                notes.append(f"No {net10.OUT_DIR}/ folder: run the scaffold step first.")
            else:
                api_route = state.get("api_route")
                if api_route is None:
                    webapi = next((f for f in all_files if f.lower().endswith("app_start/webapiconfig.cs")), None)
                    api_route = net10.parse_api_route((base / webapi).read_text(encoding="utf-8-sig", errors="replace")) if webapi else None
                with tempfile.TemporaryDirectory() as td:
                    out = Path(td) / "convert.json"
                    _cmd(run_id, [*analyzer, "convert", str(target), "--rules", CONVERT_RULES, *(["--api-route", api_route] if api_route else []), "-o", str(out)], wt, timeout=900)
                    rep = json.loads(out.read_text(encoding="utf-8"))
                changed += [f"{net10.OUT_DIR}/{c['file']}" for c in rep.get("changes", [])]
                by_rule: dict[str, int] = {}
                for c in rep.get("changes", []):
                    by_rule[c["rule"]] = by_rule.get(c["rule"], 0) + 1
                notes.append(f"{len(rep.get('changes', []))} rewrites in {rep.get('files_changed', 0)} of {rep.get('files', 0)} files: "
                             + ", ".join(f"{k} {v}" for k, v in sorted(by_rule.items())))
                todos = rep.get("todos", [])
                if todos:
                    notes.append(f"{len(todos)} TODO(DevAtlas) comments where a safe rewrite was not possible.")
                state["todos"] = [{"file": f"{net10.OUT_DIR}/{t['file']}", "line": t["line"], "text": t["after"]} for t in todos[:300]]
                state["rewrite_stats"] = {"files": rep.get("files", 0), "files_changed": rep.get("files_changed", 0), "lines": rep.get("lines", 0),
                                          "rewrites": len(rep.get("changes", [])), "todos": len(todos)}
        elif step == "recorder":
            ch, nt, targets = recorder.add_recorder(base, projects, state.get("recorder_rules"))
            changed += ch
            notes += nt
            if targets:
                known = state.get("net10_targets") or [t for t in targets if not t.endswith(recorder.RECORDER_DIR + ".csproj")]
                state["net10_targets"] = list(dict.fromkeys(known + [t for t in targets if t.endswith(recorder.RECORDER_DIR + ".csproj")]))
                state["recorder"] = {"proxy": f"{net10.OUT_DIR}/{recorder.RECORDER_DIR}", "old_url": recorder.old_app_url(base, projects),
                                     "web_projects": [t for t in targets if not t.endswith(recorder.RECORDER_DIR + ".csproj")]}
        elif step == "razor_pages":
            ch, nt, pages = razor.add_razor_pages(base, projects)
            changed += ch
            notes += nt or ["No Web Forms project with a src.net10 copy: run the scaffold step first, on a Web Forms project."]
            state["razor_pages"] = {"pages": pages, "notes": nt[:40]}
        elif step == "codebehind":
            _log(run_id, "Translating Web Forms code-behind" + (" (AI on for this codebase)" if state.get("ai") else " (rules only)"))
            ch, nt, rep = codebehind.translate_projects(base, projects, state.get("ai"))
            changed += ch
            notes += nt or ["No Web Forms project with a src.net10 copy: run the scaffold step first, on a Web Forms project."]
            state["codebehind"] = {**rep, "notes": nt[:60], "ai": bool(state.get("ai"))}
        elif step == "classic_asp":
            _log(run_id, "Translating classic ASP" + (" (AI on for this codebase)" if state.get("ai") else " (rules only)"))
            ch, nt, rep = classic.translate_sites(base, projects, state.get("ai"))
            changed += ch
            notes += nt or ["No classic ASP site among the chosen work items."]
            state["classic_asp"] = {**rep, "notes": nt[:60], "ai": bool(state.get("ai"))}
            made = [s["project"] for s in rep["sites"]]
            if made:
                known = state.get("net10_targets") or []
                state["net10_targets"] = list(dict.fromkeys(known + made))
        elif step == "corewcf":
            _log(run_id, "Moving WCF services to CoreWCF")
            ch, nt, rep = corewcf.convert_services(base, projects)
            changed += ch
            notes += nt or ["No WCF service project among the chosen work items."]
            state["corewcf"] = {**rep, "notes": nt[:40]}
            made = [s["new_project"] for s in rep["services"]]
            if made:
                state["net10_targets"] = list(dict.fromkeys((state.get("net10_targets") or []) + made))
        elif step in ("rest_api", "grpc_api"):
            kind = "rest" if step == "rest_api" else "grpc"
            _log(run_id, f"Adding {'REST' if kind == 'rest' else 'gRPC'} for WCF and ASMX services")
            ch, nt, rep = service_api.add_apis(base, projects, kind)
            changed += ch
            notes += nt or ["No WCF or ASMX service among the chosen work items."]
            state[step] = {**rep, "notes": nt[:40]}
        elif step == "remoting":
            _log(run_id, "Documenting Remoting and COM+ and starting gRPC services")
            ch, nt, rep = remoting.document_projects(base, projects)
            changed += ch
            notes += nt or ["No Remoting or COM+ type among the chosen work items."]
            state["remoting"] = {**rep, "notes": nt[:40]}
        elif step == "reports":
            _log(run_id, "Listing reports and their data sources")
            ch, nt, rep = reporting.inventory_projects(base, projects)
            changed += ch
            notes += nt or ["No .rdlc, .rdl or .rpt report among the chosen work items."]
            state["reports"] = {**rep, "notes": nt[:40]}
        elif step == "state_map":
            ch, nt, rep = state_map.map_projects(base, projects)
            changed += ch
            notes += nt
            state["state_map"] = {**rep, "rows": rep["rows"][:300], "notes": nt}
        elif step == "adapters":
            ch, nt = adapters.add_adapters(base, projects)
            changed += ch
            notes += nt
            state["adapters"] = {"changed": ch, "notes": nt}
        elif step == "characterize":
            c = state.get("characterize") or {}
            ch, nt, targets = characterize.add_characterization(base, c.get("recordings") or [], c.get("entries") or [], c.get("parity_rules"), state.get("recorder_rules"))
            changed += ch
            notes += nt
            if targets:
                known = state.get("net10_targets") or ([str(p.relative_to(base)).replace("\\", "/") for p in sorted((base / net10.OUT_DIR).rglob("*.csproj"))
                                                        if not p.parent.name.endswith(characterize.SUFFIX) and "/bin/" not in p.as_posix() and "/obj/" not in p.as_posix()])
                state["net10_targets"] = list(dict.fromkeys(known + targets))
                state["characterization"] = {"projects": targets, "cases": c.get("count"), "notes": nt}
        elif step == "gateway":
            g = state.get("gateway") or {}
            ch, nt, targets = gateway.add_gateway(base, projects, g.get("entries") or [], g.get("learned"), g.get("plan_id"), g.get("devatlas_url"))
            changed += ch
            notes += nt
            if targets:
                known = state.get("net10_targets") or ([str(p.relative_to(base)).replace("\\", "/") for p in sorted((base / net10.OUT_DIR).rglob("*.csproj"))
                                                        if p.parent.name != gateway.GATEWAY_DIR and "/bin/" not in p.as_posix() and "/obj/" not in p.as_posix()])
                state["net10_targets"] = list(dict.fromkeys(known + targets))
                state["gateway"] = {**g, "project": f"{net10.OUT_DIR}/{gateway.GATEWAY_DIR}"}
                state["gateway_out"] = {"project": f"{net10.OUT_DIR}/{gateway.GATEWAY_DIR}", "notes": nt}
        elif step == "build_fix":
            targets = state.get("net10_targets") or [str(p.relative_to(base)).replace("\\", "/") for p in sorted((base / net10.OUT_DIR).rglob("*.csproj"))] if (base / net10.OUT_DIR).is_dir() else []
            if not targets:
                notes.append(f"No {net10.OUT_DIR}/ projects to build: run the scaffold step first.")
            else:
                res = build_fix_loop(run_id, wt, base, targets)
                changed += res["fixed_files"]
                notes += res["notes"]
                state["build"] = res["build"]
                state["leftovers"] = res["leftovers"]
                if res["build"]["ok"]:
                    web = [t for t in targets if any(pp.get("new_project") == t and pp.get("shape") == "web" for pp in state.get("net10_projects", []))]
                    if web:
                        state["smoke"] = smoke_test(run_id, wt, base / web[0])
                        s = state["smoke"]
                        notes.append(f"Started {web[0]} on .NET 10: GET / answered {s.get('status') or 'nothing'}" + (f" ({s['title']})" if s.get("title") else "") + ".")
        results.append({"step": step, "changed": sorted(set(changed))[:300], "notes": notes[:100]})
        _log(run_id, f"   {len(set(changed))} file(s) changed")
    return results


ERROR_RX = re.compile(r"^\s*(?P<file>[^\r\n(]+?)\((?P<line>\d+),(?P<col>\d+)\):\s*error\s+(?P<code>[A-Z]+\d+):\s*(?P<msg>.*?)(?:\s+\[[^\]]+\])?\s*$", re.M)


def parse_errors(output: str, base: Path) -> list[dict]:
    seen, out = set(), []
    for m in ERROR_RX.finditer(output):
        f = m.group("file").strip()
        try:
            rel = os.path.relpath(f, base).replace("\\", "/")
        except ValueError:
            rel = f
        key = (rel, m.group("line"), m.group("code"), m.group("msg"))
        if key in seen:
            continue
        seen.add(key)
        out.append({"file": rel, "line": int(m.group("line")), "code": m.group("code"), "message": m.group("msg")[:300]})
    return out


def _fix_error(base: Path, err: dict) -> bool:
    """Rule fixes for errors the rewriters leave behind. Returns True when a file changed."""
    path = base / err["file"]
    if not path.is_file() or not err["file"].startswith(net10.OUT_DIR + "/"):
        return False
    text, fmt = _read(path)
    lines = text.split("\n")
    i = err["line"] - 1
    if not 0 <= i < len(lines):
        return False
    line = lines[i]
    # a using of a namespace that does not exist on .NET 10 (System.Web.*, an old package): drop it
    if err["code"] in ("CS0234", "CS0246") and re.match(r"^\s*using\s+[\w.]+\s*;\s*$", line.rstrip("\r")):
        del lines[i]
        _write(path, "\n".join(lines), fmt)
        return True
    # `using static` / alias of a missing namespace
    if err["code"] in ("CS0234", "CS0246") and re.match(r"^\s*using\s+(static\s+)?[\w.]+\s*=?.*;\s*$", line.rstrip("\r")) and "System.Web" in line:
        del lines[i]
        _write(path, "\n".join(lines), fmt)
        return True
    return False


def build_fix_loop(run_id: str, wt: Path, base: Path, targets: list[str]) -> dict:
    """3.9: build, fix what the rules know, build again (up to MAX_FIX_ROUNDS); what is left is reported for work items."""
    fixed_files: set[str] = set()
    notes: list[str] = []
    errors: list[dict] = []
    result: dict = {}
    for round_no in range(1, MAX_FIX_ROUNDS + 1):
        _log(run_id, f"-- build round {round_no}")
        t0 = time.time()
        outs, ok = [], True
        for t in targets:
            p = _cmd(run_id, ["dotnet", "build", str(base / t), "-nologo", "-v", "q", "-clp:NoSummary;ErrorsOnly", "-p:RunAnalyzers=false"], wt, timeout=1500, check=False)
            outs.append(p.stdout + p.stderr)
            ok = ok and p.returncode == 0
        errors = parse_errors("\n".join(outs), base)
        result = {"ok": ok, "errors": [f"{e['file']}({e['line']}): {e['code']}: {e['message']}" for e in errors][:60], "error_count": len(errors),
                  "seconds": round(time.time() - t0, 1), "targets": targets, "rounds": round_no}
        if ok or not errors:
            break
        changed_now = {e["file"] for e in sorted(errors, key=lambda e: -e["line"]) if _fix_error(base, e)}
        if not changed_now:
            break
        fixed_files |= changed_now
        notes.append(f"Round {round_no}: rule fixes in {len(changed_now)} file(s) ({len(errors)} errors before).")
    if result.get("ok"):
        notes.append(f"Builds on .NET 10 after {result['rounds']} round(s).")
    else:
        notes.append(f"{len(errors)} build error(s) left after {result.get('rounds', 0)} round(s): they become work items.")
    leftovers: dict[str, dict] = {}
    for e in errors:
        g = leftovers.setdefault(e["file"], {"file": e["file"], "errors": []})
        if len(g["errors"]) < 25:
            g["errors"].append({"line": e["line"], "code": e["code"], "message": e["message"]})
        g["count"] = g.get("count", 0) + 1
    return {"build": result, "leftovers": list(leftovers.values())[:200], "fixed_files": sorted(fixed_files), "notes": notes}


def _free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def smoke_test(run_id: str, wt: Path, project: Path, timeout: int = 60) -> dict:
    """Start the converted web app (Development, a free localhost port), GET /, stop it. Proves it runs, not that it behaves the same."""
    import urllib.error
    import urllib.request
    port = _free_port()
    url = f"http://127.0.0.1:{port}/"
    env = {**os.environ, "ASPNETCORE_ENVIRONMENT": "Development", "DOTNET_NOLOGO": "1"}
    _log(run_id, f"$ dotnet run --no-build --project {project.name} --urls {url}")
    try:
        proc = subprocess.Popen(["dotnet", "run", "--no-build", "--project", str(project), "--urls", url], cwd=str(project.parent), env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    except OSError as e:
        return {"ok": False, "url": url, "error": str(e)}
    result: dict = {"ok": False, "url": url, "status": None}
    deadline = time.time() + timeout
    try:
        while time.time() < deadline and proc.poll() is None:
            try:
                with urllib.request.urlopen(url, timeout=5) as r:
                    body = r.read(20000).decode("utf-8", "replace")
                    result.update(status=r.status, ok=200 <= r.status < 400)
            except urllib.error.HTTPError as e:
                body = e.read(20000).decode("utf-8", "replace")
                result.update(status=e.code, ok=False)
            except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
                time.sleep(1)
                continue
            m = re.search(r"<title>(.*?)</title>", body, re.S | re.I)
            result["title"] = re.sub(r"\s+", " ", m.group(1)).strip()[:120] if m else None
            break
        if result["status"] is None:
            result["error"] = "the app exited early" if proc.poll() is not None else f"no answer within {timeout}s"
    finally:
        if proc.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
            else:
                proc.kill()
        try:
            out, _ = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            out = ""
        for line in (out or "").splitlines()[-30:]:
            if line.strip():
                _log(run_id, "  " + line)
    _log(run_id, f"   GET / -> {result.get('status')}")
    return result


def build(run_id: str, wt: Path, prefix: str, target: str | None, tests: bool) -> dict:
    base = wt / prefix if prefix else wt
    target_path = base / target if target else base
    t0 = time.time()
    p = _cmd(run_id, ["dotnet", "build", str(target_path), "-nologo", "-v", "q", "-clp:NoSummary;ErrorsOnly", "-p:RunAnalyzers=false"], wt, timeout=1500, check=False)
    out = p.stdout + p.stderr
    errors = sorted({m.group(0).strip()[:300] for m in re.finditer(r"[^\r\n]*\berror\s+[A-Z]+\d+:[^\r\n]*", out)})[:60]
    result = {"ok": p.returncode == 0, "exit_code": p.returncode, "errors": errors, "error_count": len(errors), "seconds": round(time.time() - t0, 1)}
    if tests and p.returncode == 0:
        tp = _cmd(run_id, ["dotnet", "test", str(target_path), "--no-build", "-nologo", "-v", "q"], wt, timeout=1800, check=False)
        summary = re.search(r"(Passed|Failed)!\s*-\s*Failed:\s*(\d+),\s*Passed:\s*(\d+)", tp.stdout + tp.stderr)
        result["tests"] = {"ok": tp.returncode == 0, "failed": int(summary.group(2)) if summary else None, "passed": int(summary.group(3)) if summary else None}
    return result


def commit(run_id: str, wt: Path, message: str) -> dict:
    _git(run_id, ["add", "-A"], wt)
    if not _git(run_id, ["status", "--porcelain"], wt).stdout.strip():
        return {"commit": None, "stat": "", "diff": "", "files": 0}
    _git(run_id, ["commit", "-q", "-m", message], wt)
    sha = _git(run_id, ["rev-parse", "HEAD"], wt).stdout.strip()
    stat = _git(run_id, ["diff", "--stat", "HEAD~1", "HEAD"], wt).stdout
    diff = subprocess.run(["git", "diff", "HEAD~1", "HEAD"], cwd=str(wt), capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    files = len(subprocess.run(["git", "diff", "--name-only", "HEAD~1", "HEAD"], cwd=str(wt), capture_output=True, text=True).stdout.split())
    return {"commit": sha, "stat": stat[-20000:], "diff": diff[:MAX_DIFF], "diff_truncated": len(diff) > MAX_DIFF, "files": files}


def discard(info: dict, branch: str) -> list[str]:
    """Remove the worktree and delete the branch. Returns the log lines."""
    log = []
    repo, wt = Path(info["repo"]), Path(info["worktree"])
    for args in (["worktree", "remove", "--force", str(wt)], ["branch", "-D", branch], ["worktree", "prune"]):
        p = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True)
        log.append(f"$ git {' '.join(args)} -> {p.returncode} {p.stderr.strip()[:200]}")
    if wt.exists():
        shutil.rmtree(wt, ignore_errors=True)
    return log


def patch(info: dict) -> str:
    p = subprocess.run(["git", "format-patch", "--stdout", f"{info['base']}..HEAD"], cwd=info["worktree"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.stdout


def remote_url(repo: str) -> str:
    p = subprocess.run(["git", "remote", "get-url", "origin"], cwd=repo, capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else ""


def remote_github(repo: str) -> tuple[str, str] | None:
    p = subprocess.run(["git", "remote", "get-url", "origin"], cwd=repo, capture_output=True, text=True)
    m = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?$", p.stdout.strip())
    return (m.group(1), m.group(2)) if m else None


def default_branch(repo: str) -> str:
    p = subprocess.run(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], cwd=repo, capture_output=True, text=True)
    return p.stdout.strip().split("/", 1)[-1] if p.returncode == 0 and p.stdout.strip() else "main"
