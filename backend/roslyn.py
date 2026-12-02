"""Runs tools/DevAtlas.Analyzer (Roslyn + MSBuild) on this machine and returns its code model.

The analyzer reads source on the machine running the API and writes a JSON model of names, signatures, locations, resolved
calls and DI registrations. Nothing is sent anywhere. When the analyzer or the .NET SDK is missing, callers fall back to the
tree-sitter parser in code_index.py, so DevAtlas keeps working without .NET installed.
"""
from __future__ import annotations

import json
import logging
import os
import posixpath
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from code_index import build_code_index

log = logging.getLogger("devatlas.roslyn")
ROOT = Path(__file__).resolve().parent.parent
TOOL_DIR = ROOT / "tools" / "DevAtlas.Analyzer"
SOURCE_EXT = (".cs", ".csproj", ".sln", ".slnx", ".props", ".targets")
SOURCE_NAMES = ("packages.config", "global.json", "nuget.config")
TIMEOUT = int(os.environ.get("ROSLYN_TIMEOUT", "600"))


class RoslynError(Exception):
    pass


def _runtimes() -> set[int]:
    dotnet = shutil.which("dotnet")
    if not dotnet:
        return set()
    try:
        out = subprocess.run([dotnet, "--list-runtimes"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    majors = set()
    for line in out.splitlines():
        if line.startswith("Microsoft.NETCore.App "):
            try:
                majors.add(int(line.split()[1].split(".")[0]))
            except (IndexError, ValueError):
                pass
    return majors


@lru_cache(maxsize=1)
def analyzer_command() -> tuple[str, ...] | None:
    """How to start the analyzer, or None when it can't run here. DEVATLAS_ANALYZER may point at a .dll or an .exe."""
    if os.environ.get("ROSLYN_DISABLED", "").lower() in ("1", "true", "yes"):
        return None
    custom = os.environ.get("DEVATLAS_ANALYZER")
    dotnet = shutil.which("dotnet")
    if custom:
        if custom.lower().endswith(".dll"):
            return (dotnet, custom) if dotnet and Path(custom).is_file() else None
        return (custom,) if Path(custom).is_file() else None
    if not dotnet:
        return None
    majors = _runtimes()
    # the net10 build uses a newer Roslyn that also loads projects for newer Visual Studio / MSBuild versions
    for tfm, need in (("net10.0", 10), ("net8.0", 8)):
        for config in ("Release", "Debug"):
            dll = TOOL_DIR / "bin" / config / tfm / "devatlas-analyzer.dll"
            if dll.is_file() and any(m >= need for m in majors):
                return (dotnet, str(dll))
    return None


def available() -> bool:
    return analyzer_command() is not None


def analyze_path(path: str | os.PathLike, restore: bool = False, timeout: int = TIMEOUT, source_only: bool = False) -> dict:
    """Run the analyzer on a .sln/.slnx/.csproj or folder. Raises RoslynError when it can't.
    Full mode lets MSBuild evaluate the project files, which can run build logic: only use it on trusted local code."""
    cmd = analyzer_command()
    if cmd is None:
        raise RoslynError("The Roslyn analyzer is not built or the .NET SDK is missing (see tools/DevAtlas.Analyzer/README.md).")
    with tempfile.TemporaryDirectory(prefix="devatlas-model-") as out_dir:
        out = Path(out_dir) / "model.json"
        args = [*cmd, str(path), "-o", str(out), "--quiet"] + (["--restore"] if restore and not source_only else []) + (["--source-only"] if source_only else [])
        try:
            proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            raise RoslynError(f"The Roslyn analyzer took longer than {timeout} seconds.")
        except OSError as e:
            raise RoslynError(f"The Roslyn analyzer could not start: {e}")
        if proc.returncode != 0 or not out.is_file():
            raise RoslynError((proc.stderr or proc.stdout or "The Roslyn analyzer failed.").strip()[-600:])
        model = json.loads(out.read_text(encoding="utf-8"))
    if not str(model.get("schema", "")).startswith("devatlas.codemodel/"):
        raise RoslynError("The analyzer wrote an unknown model format.")
    return model


def _safe_rel(path: str) -> str | None:
    p = posixpath.normpath(path.replace("\\", "/")).lstrip("/")
    if not p or p.startswith("../") or p == ".." or ":" in p.split("/")[0]:
        return None
    return p


def analyze_files(files: list[dict], timeout: int = TIMEOUT) -> dict:
    """Write the uploaded source files to a private temp folder (only C# and project files), analyse, delete.
    Uploaded and cloned code is untrusted, so it is always analysed source-only: Roslyn parses and binds it, MSBuild never runs."""
    picked = [f for f in files if f["path"].lower().endswith(SOURCE_EXT) or posixpath.basename(f["path"].lower()) in SOURCE_NAMES]
    if not any(f["path"].lower().endswith(".cs") for f in picked):
        raise RoslynError("No C# files to analyse.")
    with tempfile.TemporaryDirectory(prefix="devatlas-src-") as tmp:
        root = Path(tmp)
        for f in picked:
            rel = _safe_rel(f["path"])
            if rel is None:
                continue
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f["content"], encoding="utf-8")
        return analyze_path(root, timeout=timeout, source_only=True)


def code_index_for(files: list[dict], *, use_roslyn: bool = True, model: dict | None = None) -> dict:
    """The code map for these files: compiler-accurate when the analyzer is available, tree-sitter otherwise.
    The reason for any fallback is kept in stats['engine_note']."""
    note = None
    if model is None and use_roslyn and any(f["path"].lower().endswith(".cs") for f in files):
        if available():
            try:
                model = analyze_files(files)
            except RoslynError as e:
                note = f"Roslyn analysis failed, used the built-in parser instead: {e}"
                log.warning(note)
            except (json.JSONDecodeError, OSError) as e:  # pragma: no cover - defensive
                note = f"Roslyn analysis failed, used the built-in parser instead: {e}"
        else:
            note = "Roslyn analyzer not available on the server; used the built-in parser."
    code = build_code_index(files, roslyn=model)
    if note:
        code["stats"]["engine_note"] = note
    return code
