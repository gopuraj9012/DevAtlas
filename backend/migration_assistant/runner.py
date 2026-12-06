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

from . import convert, workspace

GIT_ID = ["-c", "user.name=DevAtlas Migration Assistant", "-c", "user.email=migration@devatlas.local", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]
SNAPSHOT_SKIP = {"bin", "obj", "packages", ".vs", ".git", "node_modules", "testresults"}
STEPS = ["sdk_style", "retarget", "multitarget", "code_fixes"]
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
        return [n for n in names if n.lower() in SNAPSHOT_SKIP or n.lower().endswith((".user", ".suo"))]
    shutil.copytree(src, dest, ignore=ignore, symlinks=False)


def prepare(run_id: str, plan_key: str, source: Path, branch: str) -> dict:
    """Create the run's worktree. Returns {mode, repo, worktree, prefix, base}."""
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
    base = _git(run_id, ["rev-parse", "HEAD"], repo).stdout.strip()
    wt = ws / run_id
    _git(run_id, ["worktree", "add", "-b", branch, str(wt), "HEAD"], repo)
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


def apply_steps(run_id: str, wt: Path, prefix: str, projects: list[dict], steps: list[str], rules: list[str], analyzer: tuple | None) -> list[dict]:
    """projects: [{path (relative to the import root), kind, framework, family, library_ok}]"""
    results = []
    base = wt / prefix if prefix else wt
    all_files = _files(base)
    for step in steps:
        notes, changed = [], []
        _log(run_id, f"== {step}")
        if step in ("sdk_style", "retarget", "multitarget"):
            for p in projects:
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
        results.append({"step": step, "changed": sorted(set(changed))[:300], "notes": notes[:100]})
        _log(run_id, f"   {len(set(changed))} file(s) changed")
    return results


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


def remote_github(repo: str) -> tuple[str, str] | None:
    p = subprocess.run(["git", "remote", "get-url", "origin"], cwd=repo, capture_output=True, text=True)
    m = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?$", p.stdout.strip())
    return (m.group(1), m.group(2)) if m else None


def default_branch(repo: str) -> str:
    p = subprocess.run(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], cwd=repo, capture_output=True, text=True)
    return p.stdout.strip().split("/", 1)[-1] if p.returncode == 0 and p.stdout.strip() else "main"
