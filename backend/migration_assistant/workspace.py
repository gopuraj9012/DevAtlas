"""Checks the machine is ready to run migrations: allowed source folders, a writable workspace for branches, git, the
.NET 10 SDK and the Roslyn analyzer. Read-only: it never creates branches or changes code."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

DEFAULT_WORKSPACE = Path.home() / ".devatlas" / "migrations"


def _run(args: list[str]) -> str | None:
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


@lru_cache(maxsize=1)
def tool_versions() -> dict:
    git = shutil.which("git")
    dotnet = shutil.which("dotnet")
    git_version = None
    if git and (out := _run([git, "--version"])):
        m = re.search(r"(\d+\.\d+[\w.]*)", out)
        git_version = m.group(1) if m else out.strip()
    sdks = []
    if dotnet and (out := _run([dotnet, "--list-sdks"])):
        sdks = [line.split()[0] for line in out.splitlines() if line.strip() and line.split()[0][0].isdigit()]
    return {"git": git_version, "dotnet_sdks": sdks, "net10_sdk": any(s.split(".")[0].isdigit() and int(s.split(".")[0]) >= 10 for s in sdks)}


def workspace_path() -> Path:
    raw = os.environ.get("MIGRATION_WORKSPACE", "").strip().strip('"')
    return Path(raw).expanduser() if raw else DEFAULT_WORKSPACE


def _writable(path: Path) -> bool:
    probe = path if path.exists() else next((p for p in path.parents if p.exists()), None)
    if probe is None or not probe.is_dir():
        return False
    try:
        with tempfile.NamedTemporaryFile(dir=probe, prefix=".devatlas-probe-", delete=True):
            return True
    except OSError:
        return False


def status(local_roots: list[Path], analyzer_ready: bool) -> dict:
    """What the runner needs and whether this machine has it. `issues` says what to fix, in plain words."""
    ws = workspace_path()
    tools = tool_versions()
    issues = []
    if not local_roots:
        issues.append("Set LOCAL_IMPORT_ROOTS in backend/.env to the folders that hold your solutions.")
    if not _writable(ws):
        issues.append(f"The migration workspace {ws} is not writable. Set MIGRATION_WORKSPACE in backend/.env to a writable folder.")
    if not tools["git"]:
        issues.append("Install git: every migration step runs on its own branch.")
    if not tools["net10_sdk"]:
        issues.append("Install the .NET 10 SDK: converted projects are built and tested with it.")
    if not analyzer_ready:
        issues.append("Build the Roslyn analyzer: dotnet build -c Release tools/DevAtlas.Analyzer")
    return {
        "workspace": {"path": str(ws), "exists": ws.exists(), "writable": _writable(ws), "configured": bool(os.environ.get("MIGRATION_WORKSPACE"))},
        "local_roots": [str(r) for r in local_roots],
        "tools": {**tools, "analyzer": analyzer_ready},
        "ready": not issues,
        "issues": issues,
    }
