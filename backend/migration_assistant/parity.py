"""Phase 4.3: replay recorded requests against the old and the new app and compare the answers.

Both apps run in a test environment. Each distinct recorded old-app request is sent to both (or, without an old URL, compared
with the recorded old response). Responses are normalised before they are compared: volatile headers are ignored, GUIDs,
timestamps, anti-forgery tokens and cache-busting `?v=` hashes become placeholders, HTML is compared as a canonical token
stream (attribute order, quotes and whitespace do not matter), JSON structurally. The SQL check compares the tables and
procedures each side used for that entry point (from 4.2). A route's parity score is the share of its requests where
every check passed.
"""
from __future__ import annotations

import difflib
import hashlib
import ipaddress
import json
import os
import re
import time
from html.parser import HTMLParser
from urllib.parse import urlsplit

DEFAULT_RULES = {
    "compare_headers": ["Content-Type", "Location", "Content-Disposition", "WWW-Authenticate"],
    "body_patterns": [
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",                    # GUIDs
        r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?",                   # ISO timestamps
        r"/Date\(-?\d+(?:[+-]\d{4})?\)/",                                                                 # ASP.NET JSON dates
        r"\b\d{1,2}/\d{1,2}/\d{4}(?: \d{1,2}:\d{2}(?::\d{2})?(?: ?[AP]M)?)?\b",                           # local dates
        r"©\s*\d{4}",                                                                                      # copyright year in footers
    ],
    "ignore_json_paths": ["$.traceId", "$.requestId"],
    "threshold": 95,
}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
DROP_REQUEST_HEADERS = {"host", "content-length", "connection", "transfer-encoding", "accept-encoding", "cookie", "authorization", "x-forwarded-for",
                        "x-forwarded-host", "x-forwarded-proto", "traceparent", "request-id", "upgrade-insecure-requests", "x-original-for", "x-original-host"}
MAX_BODY = 2_000_000
TOKEN = "{…}"


def clean_rules(rules: dict | None) -> dict:
    r = rules or {}
    out = {}
    for k in ("compare_headers", "body_patterns", "ignore_json_paths"):
        v = r.get(k)
        out[k] = [str(x).strip() for x in (DEFAULT_RULES[k] if v is None else v) if str(x).strip()][:60]
    t = r.get("threshold")
    out["threshold"] = max(50, min(100, int(t))) if isinstance(t, (int, float)) else DEFAULT_RULES["threshold"]
    return out


# ------------------------------------------------------------------ where replays may go

def allowed_hosts() -> set[str]:
    return {h.strip().lower() for h in os.environ.get("PARITY_ALLOWED_HOSTS", "").split(",") if h.strip()}


def check_target(url: str | None) -> str | None:
    """A replay target must be http(s) on this machine (localhost, a loopback address) or a host in PARITY_ALLOWED_HOSTS.
    Returns an error message, or None when the URL is fine."""
    if not url:
        return None
    try:
        u = urlsplit(url)
    except ValueError:
        return "That is not a URL."
    if u.scheme not in ("http", "https") or not u.hostname:
        return "Use an http:// or https:// URL."
    if u.username or u.password:
        return "Leave credentials out of the URL."
    host = u.hostname.lower()
    if host == "localhost" or host.endswith(".localhost") or host in allowed_hosts():
        return None
    try:
        if ipaddress.ip_address(host).is_loopback:
            return None
    except ValueError:
        pass
    return (f"{host} is not allowed. Replays send recorded requests, so they only go to this machine or to test hosts an admin lists in "
            "PARITY_ALLOWED_HOSTS in backend/.env.")


# ------------------------------------------------------------------ normalisation

class _Tokens(HTMLParser):
    SKIP_ATTRS = {"nonce", "integrity"}

    def __init__(self, sub):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.sub = sub
        self._skip = 0

    def _attrs(self, tag, attrs):
        d = {}
        for k, v in attrs:
            k = k.lower()
            if k in self.SKIP_ATTRS:
                continue
            v = v or ""
            if k in ("href", "src", "action"):
                v = re.sub(r"([?&])v=[\w-]{6,}(&|$)", lambda m: m.group(1) if m.group(2) else "", v).rstrip("?&")
                if v.startswith(("/", "~/")) and not v.startswith("//"):   # IIS paths are case-insensitive: /Content/site.css == /Content/Site.css
                    path, sep, rest = v.partition("?")
                    v = path.lower() + sep + rest
            d[k] = self.sub(v)
        if tag == "input" and d.get("name") == "__RequestVerificationToken":
            d["value"] = TOKEN
        return " ".join(f'{k}="{v}"' for k, v in sorted(d.items()))

    def handle_starttag(self, tag, attrs):
        if tag == "script" and any(k == "id" and v and "browserlink" in v.lower() for k, v in attrs):
            self._skip += 1
            return
        self.out.append(f"<{tag} {self._attrs(tag, attrs)}>".replace(" >", ">"))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if self._skip and tag == "script":
            self._skip -= 1
            return
        if tag not in ("br", "img", "input", "link", "meta", "hr"):
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if self._skip:
            return
        t = re.sub(r"\s+", " ", data).strip()
        if t:
            self.out.append(self.sub(t))


class Normaliser:
    def __init__(self, rules: dict | None):
        r = clean_rules(rules)
        self.rules = r
        self.patterns = []
        for p in r["body_patterns"]:
            try:
                self.patterns.append(re.compile(p))
            except re.error:
                pass
        self.headers = [h.lower() for h in r["compare_headers"]]
        self.json_ignore = set(r["ignore_json_paths"])

    def sub(self, s: str) -> str:
        for p in self.patterns:
            s = p.sub(TOKEN, s)
        return s

    def html(self, text: str) -> list[str]:
        t = _Tokens(self.sub)
        try:
            t.feed(text)
            t.close()
        except Exception:  # pragma: no cover - html.parser is lenient
            return self.text(text)
        return t.out

    def text(self, text: str) -> list[str]:
        return [ln for ln in (re.sub(r"\s+", " ", self.sub(x)).strip() for x in text.splitlines()) if ln]

    def json(self, node, path="$"):
        if path in self.json_ignore:
            return TOKEN
        if isinstance(node, dict):
            return {k: self.json(v, f"{path}.{k}") for k, v in sorted(node.items())}
        if isinstance(node, list):
            return [self.json(v, f"{path}[]") for v in node]
        if isinstance(node, str):
            return self.sub(node)
        return node

    def body(self, body: str | None, content_type: str | None) -> tuple[str, object]:
        """-> (kind, normalised) with kind json | html | text | empty."""
        if not body:
            return "empty", None
        ct = (content_type or "").lower()
        if "json" in ct:
            try:
                return "json", self.json(json.loads(body))
            except ValueError:
                pass
        if "html" in ct or body.lstrip().lower().startswith(("<!doctype", "<html")):
            return "html", self.html(body)
        return "text", self.text(body)

    def header(self, headers: dict, name: str) -> str | None:
        for k, v in (headers or {}).items():
            if k.lower() == name:
                if name == "content-type":
                    return v.split(";")[0].strip().lower()
                if name == "location":
                    return re.sub(r"^https?://[^/]+", "", v)   # the host differs between old and new
                return self.sub(v)
        return None


def _json_diffs(a, b, path="$", out=None, limit=20):
    out = [] if out is None else out
    if len(out) >= limit:
        return out
    if type(a) is not type(b):
        out.append(f"{path}: {json.dumps(a)[:80]} → {json.dumps(b)[:80]}")
    elif isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a:
                out.append(f"{path}.{k}: only in new")
            elif k not in b:
                out.append(f"{path}.{k}: only in old")
            else:
                _json_diffs(a[k], b[k], f"{path}.{k}", out, limit)
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append(f"{path}: {len(a)} items → {len(b)}")
        for i, (x, y) in enumerate(zip(a, b)):
            _json_diffs(x, y, f"{path}[{i}]", out, limit)
    elif a != b:
        out.append(f"{path}: {json.dumps(a)[:80]} → {json.dumps(b)[:80]}")
    return out


def compare(old: dict, new: dict, norm: Normaliser, sql: dict | None = None) -> dict:
    """old/new: {status, headers, content_type, body, error}. Returns {equal, checks{status, headers, body, sql}, diffs[]}."""
    diffs: list[dict] = []
    checks: dict = {}
    if old.get("error") or new.get("error"):
        for side in ("old", "new"):
            if (old if side == "old" else new).get("error"):
                diffs.append({"check": "status", "detail": f"{side} app did not answer: {(old if side == 'old' else new)['error']}"})
        return {"equal": False, "checks": {"status": False}, "diffs": diffs}
    checks["status"] = old.get("status") == new.get("status")
    if not checks["status"]:
        diffs.append({"check": "status", "detail": f"{old.get('status')} → {new.get('status')}"})
    hd = []
    for h in norm.headers:
        a, b = norm.header(old.get("headers") or {}, h), norm.header(new.get("headers") or {}, h)
        if a != b:
            hd.append(f"{h}: {a!r} → {b!r}")
    checks["headers"] = not hd
    diffs += [{"check": "headers", "detail": d} for d in hd]
    ka, na = norm.body(old.get("body"), old.get("content_type"))
    kb, nb = norm.body(new.get("body"), new.get("content_type"))
    if old.get("hash") or new.get("hash"):
        checks["body"] = old.get("hash") == new.get("hash")
        if not checks["body"]:
            diffs.append({"check": "body", "detail": "binary bodies differ"})
    elif old.get("truncated") or new.get("truncated"):
        checks["body"] = None   # cannot tell
        diffs.append({"check": "body", "detail": "A body was cut at the recorder's limit; not compared."})
    elif ka == "json" and kb == "json":
        jd = _json_diffs(na, nb)
        checks["body"] = not jd
        diffs += [{"check": "body", "detail": d} for d in jd]
    else:
        la = na if isinstance(na, list) else ([] if na is None else [json.dumps(na)])
        lb = nb if isinstance(nb, list) else ([] if nb is None else [json.dumps(nb)])
        checks["body"] = la == lb
        if not checks["body"]:
            ud = list(difflib.unified_diff(la, lb, "old", "new", n=1, lineterm=""))[2:62]
            diffs.append({"check": "body", "detail": f"{ka} body differs", "diff": "\n".join(x[:300] for x in ud)})
    if sql and (sql.get("old") or sql.get("new")):
        checks["sql"] = sql.get("old") == sql.get("new")
        if not checks["sql"]:
            only_old = sorted(set(sql.get("old") or []) - set(sql.get("new") or []))
            only_new = sorted(set(sql.get("new") or []) - set(sql.get("old") or []))
            diffs.append({"check": "sql", "detail": "; ".join(x for x in [f"old only: {', '.join(only_old)}" if only_old else "",
                                                                         f"new only: {', '.join(only_new)}" if only_new else ""] if x)})
    equal = all(v is not False for v in checks.values()) and checks.get("body") is not None
    return {"equal": equal, "checks": checks, "diffs": diffs[:40]}


# ------------------------------------------------------------------ requests to replay

def request_key(r: dict) -> str:
    body = ((r.get("request") or {}).get("body") or "")
    return hashlib.sha1(f"{r.get('method')} {r.get('path')}{r.get('query') or ''}\n{body}".encode("utf-8", "replace")).hexdigest()


def replay_headers(rec: dict) -> dict:
    out = {}
    for k, v in ((rec.get("request") or {}).get("headers") or {}).items():
        if k.lower() in DROP_REQUEST_HEADERS or v == "***" or k.startswith(":"):
            continue
        out[k] = v
    return out


def send(client, base: str, rec: dict) -> dict:
    """One replayed request. Masked values (***) are sent as they are: replays run against test data."""
    url = base.rstrip("/") + rec["path"] + (rec.get("query") or "")
    body = (rec.get("request") or {}).get("body")
    t0 = time.perf_counter()
    try:
        resp = client.request(rec["method"], url, headers=replay_headers(rec), content=body.encode("utf-8") if body else None)
    except Exception as e:  # noqa: BLE001 - any transport failure is a result
        return {"error": f"{type(e).__name__}: {str(e)[:200]}", "ms": round((time.perf_counter() - t0) * 1000, 1)}
    text = resp.content[:MAX_BODY].decode(resp.encoding or "utf-8", "replace") if resp.content else ""
    ct = resp.headers.get("content-type")
    textual = ct is None or any(x in ct.lower() for x in ("text", "json", "xml", "javascript", "x-www-form-urlencoded"))
    return {"status": resp.status_code, "headers": {k: v for k, v in resp.headers.items()}, "content_type": ct,
            "body": text if textual else None, "size": len(resp.content), "ms": round((time.perf_counter() - t0) * 1000, 1),
            "hash": None if textual else hashlib.sha1(resp.content).hexdigest()}


def excerpt(side: dict) -> dict:
    return {k: side.get(k) for k in ("status", "content_type", "size", "ms", "error")} | {
        "headers": {k: v for k, v in (side.get("headers") or {}).items() if k.lower() in ("content-type", "location", "content-disposition", "www-authenticate", "cache-control")},
        "body": (side.get("body") or "")[:60_000] or None}
