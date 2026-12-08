"""Migration assistant phase 6.5: more places for pull requests and the backlog.

Pull requests (the run's "Open pull request"), picked from the repository's origin:
- GitHub (GITHUB_TOKEN), Azure DevOps Repos (AZURE_DEVOPS_TOKEN, a PAT with Code: read & write),
  Bitbucket Cloud (BITBUCKET_TOKEN, a repository or workspace access token with Pull requests: write; or
  BITBUCKET_USERNAME plus BITBUCKET_APP_PASSWORD, as the Bitbucket import uses), Bitbucket Data Center
  (BITBUCKET_SERVER_URL plus BITBUCKET_TOKEN, an HTTP access token).
Backlog (one issue or work item per plan item, like the GitHub export):
- Jira Cloud or Data Center (JIRA_URL, plus JIRA_EMAIL and JIRA_API_TOKEN for Cloud or JIRA_TOKEN for a Data Center PAT),
- Azure Boards (AZURE_DEVOPS_TOKEN with Work Items: read & write).

Tokens are read from backend/.env only and never written anywhere. Every call happens when a maintainer presses the
button; URLs are built from validated names and the configured base URLs, never from user-supplied hosts.
"""
from __future__ import annotations

import base64
import html
import os
import re
from urllib.parse import quote, urlparse

import httpx

from .export import ExportError, issue_body

NAME = re.compile(r"^[A-Za-z0-9_.\- ]{1,128}$")
JIRA_KEY = re.compile(r"^[A-Z][A-Z0-9_]{0,19}$")
UA = {"User-Agent": "DevAtlas"}


# ------------------------------------------------------------------ remotes

def parse_remote(url: str) -> dict | None:
    """A git origin URL -> {host: github|azure|bitbucket|bitbucket_server, ...names} or None."""
    u = (url or "").strip()
    m = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", u)
    if m:
        return {"host": "github", "owner": m.group(1), "repo": m.group(2)}
    m = re.match(r"^https://(?:[^@/]+@)?dev\.azure\.com/([^/]+)/([^/]+)/_git/([^/?#]+?)(?:\.git)?/?$", u) or \
        re.match(r"^(?:ssh://)?git@ssh\.dev\.azure\.com:(?:22/)?v3/([^/]+)/([^/]+)/([^/?#]+?)(?:\.git)?/?$", u)
    if m:
        return {"host": "azure", "org": _unq(m.group(1)), "project": _unq(m.group(2)), "repo": _unq(m.group(3))}
    m = re.match(r"^https://(?:[^@/]+@)?([\w-]+)\.visualstudio\.com/(?:DefaultCollection/)?([^/]+)/_git/([^/?#]+?)(?:\.git)?/?$", u)
    if m:
        return {"host": "azure", "org": m.group(1), "project": _unq(m.group(2)), "repo": _unq(m.group(3))}
    m = re.search(r"bitbucket\.org[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", u)
    if m:
        return {"host": "bitbucket", "workspace": m.group(1), "repo": m.group(2)}
    server = os.environ.get("BITBUCKET_SERVER_URL", "").rstrip("/")
    if server:
        sh = urlparse(server).hostname
        m = re.match(r"^(?:https?|ssh)://(?:[^@/]+@)?([^:/]+)(?::\d+)?/(?:scm/)?([\w.~-]+)/([\w.-]+?)(?:\.git)?/?$", u)
        if m and m.group(1).lower() == (sh or "").lower():
            return {"host": "bitbucket_server", "project": m.group(2).lstrip("~"), "repo": m.group(3), "user_repo": m.group(2).startswith("~")}
    return None


def _unq(s: str) -> str:
    from urllib.parse import unquote
    return unquote(s)


def host_label(remote: dict | None) -> str:
    return {"github": "GitHub", "azure": "Azure DevOps", "bitbucket": "Bitbucket", "bitbucket_server": "Bitbucket Data Center"}.get((remote or {}).get("host"), "")


def _basic(user: str, secret: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{secret}".encode()).decode()


def _azure_auth() -> str:
    token = os.environ.get("AZURE_DEVOPS_TOKEN")
    if not token:
        raise ExportError(503, "Set AZURE_DEVOPS_TOKEN in backend/.env (a personal access token) and restart the API.")
    return _basic("", token)


def _bitbucket_auth() -> str:
    user, app_pw, token = os.environ.get("BITBUCKET_USERNAME"), os.environ.get("BITBUCKET_APP_PASSWORD"), os.environ.get("BITBUCKET_TOKEN")
    if user and app_pw:
        return _basic(user, app_pw)
    if token:
        return f"Bearer {token}"
    raise ExportError(503, "Set BITBUCKET_TOKEN (an access token with Pull requests: write), or BITBUCKET_USERNAME and BITBUCKET_APP_PASSWORD, "
                           "in backend/.env and restart the API.")


# ------------------------------------------------------------------ pull requests

def pr_request(remote: dict, head: str, base: str, title: str, body: str) -> tuple[str, dict, dict]:
    """-> (url, headers, json) for a draft pull request. Raises ExportError when the token is missing."""
    h = remote["host"]
    if h == "github":
        token = os.environ.get("GITHUB_TOKEN")
        if not token:
            raise ExportError(503, "Set GITHUB_TOKEN in backend/.env (Contents: write and Pull requests: write) and restart the API.")
        return (f"https://api.github.com/repos/{remote['owner']}/{remote['repo']}/pulls",
                {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", **UA},
                {"title": title, "head": head, "base": base, "body": body, "draft": True})
    if h == "azure":
        auth = _azure_auth()
        return (f"https://dev.azure.com/{quote(remote['org'])}/{quote(remote['project'])}/_apis/git/repositories/{quote(remote['repo'])}/pullrequests?api-version=7.1",
                {"Authorization": auth, "Content-Type": "application/json", **UA},
                {"sourceRefName": f"refs/heads/{head}", "targetRefName": f"refs/heads/{base}", "title": title, "description": body[:4000], "isDraft": True})
    if h == "bitbucket":
        auth = _bitbucket_auth()
        return (f"https://api.bitbucket.org/2.0/repositories/{remote['workspace']}/{remote['repo']}/pullrequests",
                {"Authorization": auth, "Content-Type": "application/json", **UA},
                {"title": title, "description": body, "source": {"branch": {"name": head}}, "destination": {"branch": {"name": base}}, "draft": True})
    if h == "bitbucket_server":
        auth = _bitbucket_auth()
        server = os.environ["BITBUCKET_SERVER_URL"].rstrip("/")
        scope = f"users/{remote['project']}" if remote.get("user_repo") else f"projects/{remote['project']}"
        return (f"{server}/rest/api/1.0/{scope}/repos/{remote['repo']}/pull-requests",
                {"Authorization": auth, "Content-Type": "application/json", **UA},
                {"title": title, "description": body, "fromRef": {"id": f"refs/heads/{head}"}, "toRef": {"id": f"refs/heads/{base}"}, "draft": True})
    raise ExportError(409, "The repository's origin is not on GitHub, Azure DevOps or Bitbucket. Push the branch yourself, or download the patch.")


def pr_url(remote: dict, data: dict) -> str:
    h = remote["host"]
    if h == "github":
        return data.get("html_url", "")
    if h == "azure":
        web = (data.get("repository") or {}).get("webUrl") or f"https://dev.azure.com/{quote(remote['org'])}/{quote(remote['project'])}/_git/{quote(remote['repo'])}"
        return f"{web}/pullrequest/{data.get('pullRequestId')}"
    if h == "bitbucket":
        return ((data.get("links") or {}).get("html") or {}).get("href", "")
    links = (data.get("links") or {}).get("self") or [{}]
    return links[0].get("href", "")


async def open_pull_request(remote: dict, head: str, base: str, title: str, body: str, client: httpx.AsyncClient | None = None) -> str:
    url, headers, payload = pr_request(remote, head, base, title, body)
    own = client is None
    client = client or httpx.AsyncClient(timeout=30)
    try:
        r = await client.post(url, headers=headers, json=payload)
    except httpx.HTTPError:
        raise ExportError(502, f"Could not reach {host_label(remote)}. The branch {head} was pushed; open the pull request there.")
    finally:
        if own:
            await client.aclose()
    if r.status_code in (401, 403):
        raise ExportError(403, f"{host_label(remote)} refused the token. The branch {head} was pushed; open the pull request there.")
    if r.status_code >= 400:
        raise ExportError(502, f"{host_label(remote)} refused the pull request ({r.status_code}). The branch {head} was pushed; open it there.")
    return pr_url(remote, r.json())


# ------------------------------------------------------------------ backlog: shared

def jira_text(md: str) -> str:
    """The GitHub issue body (markdown) as Jira wiki markup."""
    out = []
    for line in md.splitlines():
        line = re.sub(r"\*\*(.+?)\*\*", r"*\1*", line)
        line = re.sub(r"`([^`]+)`", r"{{\1}}", line)
        line = re.sub(r"^_(.+)_$", r"_\1_", line)
        out.append(re.sub(r"^- ", "* ", line))
    return "\n".join(out)


def boards_html(md: str) -> str:
    """The GitHub issue body as the HTML Azure Boards shows in Description."""
    out, in_list = [], False
    for line in md.splitlines():
        esc = html.escape(line)
        esc = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc)
        esc = re.sub(r"`([^`]+)`", r"<code>\1</code>", esc)
        if esc.startswith("- "):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{esc[2:]}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if esc.strip():
            out.append("<div>" + re.sub(r"^_(.+)_$", r"<i>\1</i>", esc) + "</div>")
    if in_list:
        out.append("</ul>")
    return "".join(out)


async def _post_each(items, make, parse, label: str, client: httpx.AsyncClient | None):
    own = client is None
    client = client or httpx.AsyncClient(timeout=30)
    created: list[tuple[dict, str]] = []
    try:
        for item in items:
            url, kw = make(item)
            r = await client.post(url, **kw)
            if r.status_code in (401, 403):
                raise ExportError(403, f"{label} refused the token (it needs permission to create items in that project).")
            if r.status_code == 404:
                raise ExportError(404, f"{label} has no such project, or the token cannot see it.")
            if r.status_code >= 400:
                detail = ""
                try:
                    j = r.json()
                    detail = "; ".join((j.get("errorMessages") or []) + [f"{k}: {v}" for k, v in (j.get("errors") or {}).items()]) or j.get("message", "")
                except ValueError:
                    pass
                raise ExportError(502, f"{label} error {r.status_code} after {len(created)} item(s) were created" + (f": {detail[:300]}" if detail else "."))
            created.append((item, parse(r.json())))
    except ExportError as e:
        return created, e
    except httpx.HTTPError:
        return created, ExportError(502, f"Could not reach {label} after {len(created)} item(s) were created.")
    finally:
        if own:
            await client.aclose()
    return created, None


# ------------------------------------------------------------------ Jira

def jira_config() -> tuple[str, str]:
    url = os.environ.get("JIRA_URL", "").rstrip("/")
    if not url:
        raise ExportError(503, "Set JIRA_URL in backend/.env (for example https://contoso.atlassian.net) and restart the API.")
    if not url.startswith("https://"):
        raise ExportError(503, "JIRA_URL must start with https://.")
    email, api_token, pat = os.environ.get("JIRA_EMAIL"), os.environ.get("JIRA_API_TOKEN"), os.environ.get("JIRA_TOKEN")
    if email and api_token:
        return url, _basic(email, api_token)
    if pat:
        return url, f"Bearer {pat}"
    raise ExportError(503, "Set JIRA_EMAIL and JIRA_API_TOKEN (Jira Cloud) or JIRA_TOKEN (a Data Center personal access token) in backend/.env and restart the API.")


async def create_jira_issues(project_key: str, issue_type: str, plan: dict, items: list[dict], labels: list[str],
                             client: httpx.AsyncClient | None = None) -> tuple[list[tuple[dict, str]], ExportError | None]:
    if not JIRA_KEY.match(project_key):
        raise ExportError(400, "Give the Jira project key, for example SHOP.")
    if not NAME.match(issue_type):
        raise ExportError(400, "Give the issue type by name, for example Task or Story.")
    url, auth = jira_config()
    labels = [re.sub(r"\s+", "-", x) for x in labels if x.strip()]
    headers = {"Authorization": auth, "Accept": "application/json", "Content-Type": "application/json", **UA}

    def make(item):
        return f"{url}/rest/api/2/issue", {"headers": headers, "json": {"fields": {
            "project": {"key": project_key}, "summary": item["title"][:250], "issuetype": {"name": issue_type},
            "description": jira_text(issue_body(plan, item)), "labels": labels}}}
    return await _post_each(items, make, lambda j: f"{url}/browse/{j.get('key')}", "Jira", client)


# ------------------------------------------------------------------ Azure Boards

async def create_boards_items(org: str, project: str, work_item_type: str, plan: dict, items: list[dict], tags: list[str],
                              area_path: str | None = None, iteration_path: str | None = None,
                              client: httpx.AsyncClient | None = None) -> tuple[list[tuple[dict, str]], ExportError | None]:
    for v, what in ((org, "organization"), (project, "project"), (work_item_type, "work item type")):
        if not NAME.match(v or ""):
            raise ExportError(400, f"Give the Azure DevOps {what} by name.")
    for v in (area_path, iteration_path):
        if v and not re.match(r"^[\w.\- \\]{1,256}$", v):
            raise ExportError(400, "Area and iteration paths use names separated by backslashes.")
    auth = _azure_auth()
    endpoint = f"https://dev.azure.com/{quote(org)}/{quote(project)}/_apis/wit/workitems/${quote(work_item_type)}?api-version=7.1"
    headers = {"Authorization": auth, "Content-Type": "application/json-patch+json", **UA}

    def make(item):
        ops = [{"op": "add", "path": "/fields/System.Title", "value": item["title"][:250]},
               {"op": "add", "path": "/fields/System.Description", "value": boards_html(issue_body(plan, item))}]
        if tags:
            ops.append({"op": "add", "path": "/fields/System.Tags", "value": "; ".join(tags)})
        if area_path:
            ops.append({"op": "add", "path": "/fields/System.AreaPath", "value": area_path})
        if iteration_path:
            ops.append({"op": "add", "path": "/fields/System.IterationPath", "value": iteration_path})
        return endpoint, {"headers": headers, "json": ops}

    def parse(j):
        return ((j.get("_links") or {}).get("html") or {}).get("href") or f"https://dev.azure.com/{quote(org)}/{quote(project)}/_workitems/edit/{j.get('id')}"
    return await _post_each(items, make, parse, "Azure Boards", client)
