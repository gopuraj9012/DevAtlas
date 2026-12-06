"""Step 1.7: the plan's backlog as CSV, and as GitHub issues (one per work item) through the GitHub REST API.

GitHub needs GITHUB_TOKEN in backend/.env with permission to create issues in the target repository. Issues are only
created when a maintainer presses the button, never in the background, and each created issue's link is stored on its
work item so a second export skips it.
"""
from __future__ import annotations

import csv
import io
import os
import re

import httpx

REPO_RX = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
COLUMNS = ["wave", "kind", "title", "project", "strategy", "recipe", "estimate_days", "status", "owner", "route", "auth", "touches", "issue_url", "pr_url"]


def to_csv(plan: dict, items: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(COLUMNS)
    for i in items:
        d = i.get("detail") or {}
        w.writerow([i.get("wave"), i.get("kind"), i.get("title"), i.get("project"), i.get("strategy"), i.get("recipe"), i.get("estimate_days"), i.get("status"),
                    i.get("owner") or "", d.get("route") or "", d.get("auth") or "", "; ".join(d.get("touches") or []), i.get("issue_url") or "", i.get("pr_url") or ""])
    return buf.getvalue()


def issue_body(plan: dict, item: dict) -> str:
    d = item.get("detail") or {}
    lines = [f"**Migration plan:** {plan['name']} (target {plan['target_framework']})", f"**Wave:** {item.get('wave')}  ·  **Strategy:** {item.get('strategy')}  ·  "
             f"**Recipe:** {item.get('recipe') or '-'}  ·  **Estimate:** {item.get('estimate_days') or '?'} days", ""]
    if d.get("route"):
        lines.append(f"**Route:** `{' '.join(d.get('verbs') or [])} {d['route']}`")
    if d.get("auth"):
        lines.append(f"**Auth today:** {d['auth']}" + (f" ({d['auth_source']})" if d.get("auth_source") else ""))
    if d.get("file"):
        lines.append(f"**Where:** `{d['file']}{':' + str(d['line']) if d.get('line') else ''}`")
    if d.get("touches"):
        lines.append("**Database:** " + ", ".join(d["touches"]))
    for key, label in (("prerequisites", "Prerequisites"), ("reasons", "Why this strategy")):
        if d.get(key):
            lines += ["", f"**{label}:**"] + [f"- {x}" for x in d[key]]
    lines += ["", "_Created by DevAtlas Migration Assistant._"]
    return "\n".join(lines)


class ExportError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


async def create_github_issues(repo: str, plan: dict, items: list[dict], labels: list[str],
                               client: httpx.AsyncClient | None = None) -> tuple[list[tuple[dict, str]], ExportError | None]:
    """Create one issue per item. Returns the (item, issue url) pairs created and, if GitHub refused part-way, the error.
    Bad input or a missing token raises before anything is created."""
    if not REPO_RX.match(repo):
        raise ExportError(400, "Give the repository as owner/name, for example contoso/legacy-portal.")
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise ExportError(503, "Set GITHUB_TOKEN in backend/.env (with permission to create issues in that repository) and restart the API.")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "DevAtlas"}
    own = client is None
    client = client or httpx.AsyncClient(timeout=30)
    created: list[tuple[dict, str]] = []
    try:
        for item in items:
            r = await client.post(f"https://api.github.com/repos/{repo}/issues", headers=headers,
                                  json={"title": item["title"][:250], "body": issue_body(plan, item), "labels": labels})
            if r.status_code in (401, 403):
                raise ExportError(403, "GitHub refused the token in GITHUB_TOKEN for that repository (it needs Issues: write).")
            if r.status_code == 404:
                raise ExportError(404, f"GitHub has no repository {repo}, or the token cannot see it.")
            if r.status_code == 410:
                raise ExportError(400, f"Issues are turned off in {repo}.")
            if r.status_code >= 400:
                raise ExportError(502, f"GitHub error {r.status_code} after {len(created)} issues were created.")
            created.append((item, r.json().get("html_url", "")))
    except ExportError as e:
        return created, e
    except httpx.HTTPError:
        return created, ExportError(502, f"Could not reach GitHub after {len(created)} issues were created.")
    finally:
        if own:
            await client.aclose()
    return created, None
