"""Migration assistant phase 6.5: pull requests on Azure DevOps and Bitbucket, backlog export to Jira and Azure Boards (mocked HTTP)."""
import asyncio
import base64
import json

import httpx
import pytest

from migration_assistant import integrations as ig
from migration_assistant.export import ExportError

PLAN = {"name": "Shop to .NET 10", "target_framework": "net10.0"}
ITEMS = [{"_id": i, "wave": 1, "kind": "entry_point", "title": f"Orders.Create {i}", "strategy": "in_place", "recipe": "mvc", "estimate_days": 0.5,
          "detail": {"route": "/Orders/Create", "verbs": ["POST"], "touches": ["write Orders"], "file": "Web/C.cs", "line": 9, "reasons": ["<b>old</b> & MVC 5"]}}
         for i in range(3)]
ENV = ("GITHUB_TOKEN", "AZURE_DEVOPS_TOKEN", "BITBUCKET_TOKEN", "BITBUCKET_USERNAME", "BITBUCKET_APP_PASSWORD", "BITBUCKET_SERVER_URL",
       "JIRA_URL", "JIRA_EMAIL", "JIRA_API_TOKEN", "JIRA_TOKEN")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ENV:
        monkeypatch.delenv(k, raising=False)


def _run(coro):
    return asyncio.run(coro)


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _creds(req) -> str:
    return base64.b64decode(req.headers["authorization"].split(" ", 1)[1]).decode()


def test_parse_remote(monkeypatch):
    assert ig.parse_remote("git@github.com:acme/shop.git") == {"host": "github", "owner": "acme", "repo": "shop"}
    az = {"host": "azure", "org": "contoso", "project": "Legacy Apps", "repo": "Shop"}
    assert ig.parse_remote("https://contoso@dev.azure.com/contoso/Legacy%20Apps/_git/Shop") == az
    assert ig.parse_remote("git@ssh.dev.azure.com:v3/contoso/Legacy%20Apps/Shop") == az
    assert ig.parse_remote("https://contoso.visualstudio.com/DefaultCollection/Legacy%20Apps/_git/Shop") == az
    assert ig.parse_remote("https://bob@bitbucket.org/acme/shop.git") == {"host": "bitbucket", "workspace": "acme", "repo": "shop"}
    assert ig.parse_remote("https://git.contoso.local/scm/SHOP/web.git") is None          # Data Center only when configured
    monkeypatch.setenv("BITBUCKET_SERVER_URL", "https://git.contoso.local")
    assert ig.parse_remote("https://git.contoso.local/scm/SHOP/web.git") == {"host": "bitbucket_server", "project": "SHOP", "repo": "web", "user_repo": False}
    assert ig.parse_remote("ssh://git@git.contoso.local:7999/shop/web.git")["project"] == "shop"
    assert ig.parse_remote("https://evil.example/scm/SHOP/web.git") is None
    assert ig.parse_remote("https://gitlab.com/acme/shop.git") is None


def test_pull_request_azure(monkeypatch):
    remote = ig.parse_remote("https://dev.azure.com/contoso/Legacy%20Apps/_git/Shop")
    with pytest.raises(ExportError) as e:
        ig.pr_request(remote, "migration/x", "main", "t", "b")
    assert e.value.status == 503 and "AZURE_DEVOPS_TOKEN" in e.value.detail
    monkeypatch.setenv("AZURE_DEVOPS_TOKEN", "pat-1")
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(201, json={"pullRequestId": 17, "repository": {"webUrl": "https://dev.azure.com/contoso/Legacy%20Apps/_git/Shop"}})
    url = _run(ig.open_pull_request(remote, "migration/x", "main", "Prepare", "x" * 5000, client=_client(handler)))
    assert url == "https://dev.azure.com/contoso/Legacy%20Apps/_git/Shop/pullrequest/17"
    req = seen[0]
    assert str(req.url) == "https://dev.azure.com/contoso/Legacy%20Apps/_apis/git/repositories/Shop/pullrequests?api-version=7.1"
    assert _creds(req) == ":pat-1"
    body = json.loads(req.content)
    assert body["sourceRefName"] == "refs/heads/migration/x" and body["targetRefName"] == "refs/heads/main" and body["isDraft"] and len(body["description"]) == 4000


def test_pull_request_bitbucket(monkeypatch):
    remote = ig.parse_remote("git@bitbucket.org:acme/shop.git")
    monkeypatch.setenv("BITBUCKET_TOKEN", "bb-token")
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(201, json={"id": 5, "links": {"html": {"href": "https://bitbucket.org/acme/shop/pull-requests/5"}}})
    assert _run(ig.open_pull_request(remote, "b", "main", "T", "B", client=_client(handler))) == "https://bitbucket.org/acme/shop/pull-requests/5"
    assert str(seen[0].url) == "https://api.bitbucket.org/2.0/repositories/acme/shop/pullrequests" and seen[0].headers["authorization"] == "Bearer bb-token"
    assert json.loads(seen[0].content)["destination"] == {"branch": {"name": "main"}}
    monkeypatch.setenv("BITBUCKET_USERNAME", "bob")
    monkeypatch.setenv("BITBUCKET_APP_PASSWORD", "app-pw")
    assert _creds(httpx.Request("GET", "https://x", headers=ig.pr_request(remote, "b", "main", "", "")[1])) == "bob:app-pw"
    # Data Center
    monkeypatch.setenv("BITBUCKET_SERVER_URL", "https://git.contoso.local/")
    monkeypatch.delenv("BITBUCKET_USERNAME")
    dc = ig.parse_remote("https://git.contoso.local/scm/SHOP/web.git")
    seen.clear()

    def handler2(req):
        seen.append(req)
        return httpx.Response(201, json={"id": 9, "links": {"self": [{"href": "https://git.contoso.local/projects/SHOP/repos/web/pull-requests/9"}]}})
    assert _run(ig.open_pull_request(dc, "b", "develop", "T", "B", client=_client(handler2))).endswith("/pull-requests/9")
    assert str(seen[0].url) == "https://git.contoso.local/rest/api/1.0/projects/SHOP/repos/web/pull-requests"
    assert json.loads(seen[0].content)["toRef"] == {"id": "refs/heads/develop"}


def test_pull_request_refused(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "gh")
    remote = ig.parse_remote("https://github.com/acme/shop")
    with pytest.raises(ExportError) as e:
        _run(ig.open_pull_request(remote, "b", "main", "T", "B", client=_client(lambda req: httpx.Response(401))))
    assert e.value.status == 403 and "was pushed" in e.value.detail
    with pytest.raises(ExportError) as e:
        ig.pr_request({"host": "gitlab"}, "b", "main", "", "")
    assert e.value.status == 409


def test_jira_export(monkeypatch):
    with pytest.raises(ExportError) as e:
        _run(ig.create_jira_issues("SHOP", "Task", PLAN, ITEMS, []))
    assert e.value.status == 503 and "JIRA_URL" in e.value.detail
    monkeypatch.setenv("JIRA_URL", "http://jira.local")
    with pytest.raises(ExportError):
        _run(ig.create_jira_issues("SHOP", "Task", PLAN, ITEMS, []))           # https only
    monkeypatch.setenv("JIRA_URL", "https://contoso.atlassian.net/")
    monkeypatch.setenv("JIRA_EMAIL", "dev@contoso.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "jt")
    with pytest.raises(ExportError) as e:
        _run(ig.create_jira_issues("shop project", "Task", PLAN, ITEMS, []))
    assert e.value.status == 400
    seen = []

    def handler(req):
        seen.append(req)
        if len(seen) == 3:
            return httpx.Response(400, json={"errorMessages": [], "errors": {"issuetype": "Specify a valid issue type"}})
        return httpx.Response(201, json={"id": "100", "key": f"SHOP-{len(seen)}"})
    created, err = _run(ig.create_jira_issues("SHOP", "Story", PLAN, ITEMS, ["migration", "dotnet 10"], client=_client(handler)))
    assert [u for _, u in created] == ["https://contoso.atlassian.net/browse/SHOP-1", "https://contoso.atlassian.net/browse/SHOP-2"]
    assert err.status == 502 and "Specify a valid issue type" in err.detail and "after 2" in err.detail
    req = seen[0]
    assert str(req.url) == "https://contoso.atlassian.net/rest/api/2/issue" and _creds(req) == "dev@contoso.com:jt"
    f = json.loads(req.content)["fields"]
    assert f["project"] == {"key": "SHOP"} and f["issuetype"] == {"name": "Story"} and f["labels"] == ["migration", "dotnet-10"]
    assert "*Wave:* 1" in f["description"] and "{{POST /Orders/Create}}" in f["description"] and "\n* write Orders" not in f["description"]
    monkeypatch.delenv("JIRA_EMAIL")
    monkeypatch.setenv("JIRA_TOKEN", "dc-pat")
    assert ig.jira_config()[1] == "Bearer dc-pat"


def test_boards_export(monkeypatch):
    with pytest.raises(ExportError) as e:
        _run(ig.create_boards_items("contoso", "Legacy Apps", "Task", PLAN, ITEMS, []))
    assert e.value.status == 503
    monkeypatch.setenv("AZURE_DEVOPS_TOKEN", "pat")
    with pytest.raises(ExportError):
        _run(ig.create_boards_items("contoso/../x", "Legacy Apps", "Task", PLAN, ITEMS, []))
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, json={"id": 40 + len(seen), "_links": {"html": {"href": f"https://dev.azure.com/contoso/Legacy%20Apps/_workitems/edit/{40 + len(seen)}"}}})
    created, err = _run(ig.create_boards_items("contoso", "Legacy Apps", "Product Backlog Item", PLAN, ITEMS[:2], ["migration", "dotnet-10"],
                                               area_path="Legacy Apps\\Shop", client=_client(handler)))
    assert err is None and created[1][1].endswith("/edit/42")
    req = seen[0]
    assert str(req.url) == "https://dev.azure.com/contoso/Legacy%20Apps/_apis/wit/workitems/$Product%20Backlog%20Item?api-version=7.1"
    assert req.headers["content-type"] == "application/json-patch+json" and _creds(req) == ":pat"
    ops = {o["path"]: o["value"] for o in json.loads(req.content)}
    assert ops["/fields/System.Title"] == "Orders.Create 0" and ops["/fields/System.Tags"] == "migration; dotnet-10" and ops["/fields/System.AreaPath"] == "Legacy Apps\\Shop"
    desc = ops["/fields/System.Description"]
    assert "<code>POST /Orders/Create</code>" in desc and "<li>write Orders</li>" not in desc and "&lt;b&gt;old&lt;/b&gt; &amp; MVC 5" in desc   # escaped, never raw HTML


def test_text_conversions():
    md = "**Wave:** 1\n\n**Why:**\n- `a` and <b>\n_Created by DevAtlas Migration Assistant._"
    assert ig.jira_text(md) == "*Wave:* 1\n\n*Why:*\n* {{a}} and <b>\n_Created by DevAtlas Migration Assistant._"
    assert ig.boards_html(md) == "<div><b>Wave:</b> 1</div><div><b>Why:</b></div><ul><li><code>a</code> and &lt;b&gt;</li></ul><div><i>Created by DevAtlas Migration Assistant.</i></div>"
