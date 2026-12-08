"""Test helper: run a generated ASP.NET Core app on a free localhost port and talk to it with a cookie-keeping client."""
from __future__ import annotations

import contextlib
import os
import re
import socket
import subprocess
import time
from pathlib import Path

import httpx


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def serve(project: Path, timeout: int = 60, env: dict | None = None):
    """Yields an httpx.Client with base_url set, once the app answers; stops the app afterwards."""
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    env = {**os.environ, "ASPNETCORE_ENVIRONMENT": "Development", "DOTNET_NOLOGO": "1", **(env or {})}
    proc = subprocess.Popen(["dotnet", "run", "--no-build", "--project", str(project), "--urls", url], cwd=str(project.parent), env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    try:
        client = httpx.Client(base_url=url, follow_redirects=False, timeout=15)
        deadline = time.time() + timeout
        while True:
            try:
                client.get("/")
                break
            except httpx.TransportError:
                if time.time() > deadline or proc.poll() is not None:
                    raise RuntimeError("the app did not start: " + (proc.stdout.read() if proc.poll() is not None else "timeout"))
                time.sleep(0.5)
        yield client
    finally:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            proc.kill()
        proc.communicate(timeout=15)


def form_fields(html: str) -> dict[str, str]:
    """Hidden inputs of the first form (anti-forgery token, __DEVATLASSTATE)."""
    out = {}
    for m in re.finditer(r'<input[^>]*type="hidden"[^>]*>', html):
        tag = m.group(0)
        n = re.search(r'name="([^"]+)"', tag)
        v = re.search(r'value="([^"]*)"', tag)
        if n:
            out[n.group(1)] = (v.group(1) if v else "").replace("&#x2B;", "+").replace("&#x2F;", "/").replace("&#x3D;", "=").replace("&amp;", "&")
    return out
