"""Migration assistant phase 5.6: screenshots of a page in the old and the new app, and a pixel diff of the two.

Pages are captured with Playwright when it is installed (full page), otherwise with a Chromium-family browser already on
the machine (Edge or Chrome, or PARITY_BROWSER) in headless mode (the first `height` pixels). Nothing is downloaded.
Only URLs that parity.check_target allows are captured. The diff marks in red every pixel whose colour moved by more than
a small amount, over a faded copy of the old page, and reports the share of pixels that changed.
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageChops

WIDTH, HEIGHT = 1280, 1800
MAX_SIDE = 1000           # stored images are scaled to this width
PIXEL_DELTA = 40          # a channel difference above this counts as a changed pixel (anti-aliasing stays below it)
CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome", "/usr/bin/microsoft-edge",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
]


def _playwright():
    try:
        from playwright.sync_api import sync_playwright  # noqa: PLC0415 - optional
        return sync_playwright
    except Exception:  # noqa: BLE001
        return None


def browser_path() -> str | None:
    env = os.environ.get("PARITY_BROWSER", "").strip()
    if env:
        return env if Path(env).is_file() else None
    for c in CANDIDATES:
        if Path(c).is_file():
            return c
    for name in ("msedge", "chrome", "chromium", "google-chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


def available() -> str | None:
    """'playwright', 'browser' or None."""
    if _playwright():
        return "playwright"
    return "browser" if browser_path() else None


def capture(url: str, width: int = WIDTH, height: int = HEIGHT, timeout: int = 60) -> tuple[bytes | None, str | None]:
    """-> (png bytes, error)."""
    pw = _playwright()
    if pw:
        try:
            with pw() as p:
                exe = None if os.environ.get("PARITY_PLAYWRIGHT_BUNDLED") else browser_path()
                b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
                try:
                    page = b.new_page(viewport={"width": width, "height": 900}, ignore_https_errors=True)
                    page.goto(url, wait_until="networkidle", timeout=timeout * 1000)
                    return page.screenshot(full_page=True, animations="disabled"), None
                finally:
                    b.close()
        except Exception as e:  # noqa: BLE001 - fall back to the browser's own headless mode
            err = f"Playwright: {type(e).__name__}: {str(e)[:200]}"
            if not browser_path():
                return None, err
    exe = browser_path()
    if not exe:
        return None, "No browser for screenshots: install Playwright or Edge/Chrome, or set PARITY_BROWSER."
    with tempfile.TemporaryDirectory(prefix="devatlas-shot-") as tmp:
        out = Path(tmp) / "page.png"
        cmd = [exe, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
               "--ignore-certificate-errors", "--mute-audio", f"--user-data-dir={Path(tmp) / 'profile'}", f"--window-size={width},{height}",
               "--virtual-time-budget=4000", f"--screenshot={out}", url]
        try:
            subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            return None, f"The browser did not finish within {timeout} s."
        if not out.is_file() or out.stat().st_size == 0:
            return None, "The browser wrote no screenshot."
        return out.read_bytes(), None


def _fit(img: Image.Image) -> Image.Image:
    if img.width <= MAX_SIDE:
        return img
    return img.resize((MAX_SIDE, round(img.height * MAX_SIDE / img.width)), Image.LANCZOS)


def _jpeg(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    _fit(img).convert("RGB").save(buf, "JPEG", quality=80, optimize=True)
    return buf.getvalue()


def compare(old_png: bytes, new_png: bytes) -> dict:
    """-> {changed_pct, box: [x0, y0, x1, y1] | None, size: [w, h], old, new, diff (JPEG bytes)}."""
    a = Image.open(io.BytesIO(old_png)).convert("RGB")
    b = Image.open(io.BytesIO(new_png)).convert("RGB")
    w, h = max(a.width, b.width), max(a.height, b.height)
    pa, pb = Image.new("RGB", (w, h), "white"), Image.new("RGB", (w, h), "white")
    pa.paste(a, (0, 0))
    pb.paste(b, (0, 0))
    mask = ImageChops.difference(pa, pb).convert("L").point(lambda v: 255 if v > PIXEL_DELTA else 0)
    changed = mask.histogram()[255]
    faded = Image.blend(pa.convert("L").convert("RGB"), Image.new("RGB", (w, h), "white"), 0.65)
    marked = Image.composite(Image.new("RGB", (w, h), (220, 30, 30)), faded, mask)
    box = mask.getbbox()
    return {"changed_pct": round(100 * changed / (w * h), 3), "box": list(box) if box else None, "size": [w, h],
            "old": _jpeg(pa), "new": _jpeg(pb), "diff": _jpeg(marked)}
