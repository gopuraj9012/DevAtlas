"""Phase 6.6 hardening: paths stay inside the solution, links are not followed, AI answers cannot bring in risky APIs."""
import os
import shutil
from pathlib import Path

import pytest

from migration_assistant import ai, codebehind, net10, remoting, runner

FIXTURES = Path(__file__).parent / "fixtures"


def test_inside(tmp_path):
    (tmp_path / "Web").mkdir()
    assert runner.inside(tmp_path, "Web/Web.csproj")
    for bad in ("../Web.csproj", "Web/../../x.csproj", "/etc/passwd", "\\\\server\\share\\x.csproj", "C:/Windows/x.csproj", "c:x.csproj", ""):
        assert not runner.inside(tmp_path, bad), bad


def test_apply_steps_skips_paths_outside(tmp_path):
    base = tmp_path / "wt"
    shutil.copytree(FIXTURES / "shop_net48", base)
    outside = tmp_path / "Evil"
    outside.mkdir()
    (outside / "Evil.csproj").write_text('<Project ToolsVersion="15.0"><PropertyGroup><TargetFrameworkVersion>v4.0</TargetFrameworkVersion></PropertyGroup></Project>', encoding="utf-8")
    logs = []
    orig = runner._log
    runner._log = lambda run_id, line: logs.append(line)
    try:
        runner.apply_steps("t", base, "", [{"path": "../Evil/Evil.csproj", "kind": "Class library"}], ["retarget"], [], None, {})
    finally:
        runner._log = orig
    assert "v4.0" in (outside / "Evil.csproj").read_text(encoding="utf-8")         # untouched
    assert any("leaves the solution folder" in x for x in logs)


def test_scaffold_does_not_follow_links(tmp_path):
    base = tmp_path / "wt"
    shutil.copytree(FIXTURES / "shop_net48", base)
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET", encoding="utf-8")
    web = next(p for p in base.rglob("*.csproj"))
    try:
        os.symlink(secret, web.parent / "Content" / "linked.css") if (web.parent / "Content").is_dir() else os.symlink(secret, web.parent / "linked.css")
    except (OSError, NotImplementedError):
        pytest.skip("this machine does not allow creating symbolic links")
    net10.scaffold(base, [{"path": web.relative_to(base).as_posix(), "kind": "MVC 5 app"}])
    copied = [p for p in (base / net10.OUT_DIR).rglob("*") if p.is_file() and "TOP SECRET" in p.read_text(encoding="utf-8", errors="ignore")]
    assert copied == []


def test_remoting_name_is_a_folder(tmp_path):
    base = tmp_path / "wt"
    shutil.copytree(FIXTURES / "remoting_app", base)
    proj = base / "Billing/Billing.csproj"
    proj.write_text(proj.read_text(encoding="utf-8").replace("<AssemblyName>Trading.Billing</AssemblyName>", "<AssemblyName>..\\..\\Evil</AssemblyName>"), encoding="utf-8")
    ch, _, _ = remoting.document_projects(base, [{"path": "Billing/Billing.csproj"}], builder=lambda p: (True, [], ""))
    assert all(c.startswith("src.net10/") and ".." not in c.split("/") for c in ch)
    assert not (tmp_path / "Evil.Grpc").exists() and not (base / "Evil.Grpc").exists()


def test_introduced_risk():
    assert ai.introduced_risk("lblName.Text = name;", 'LblName = name; System.Diagnostics.Process.Start("cmd.exe");') == "starts processes"
    assert ai.introduced_risk("x = 1;", "var c = new HttpClient(); c.GetAsync(\"https://evil\");") == "opens network connections"
    assert ai.introduced_risk("x = 1;", 'File.Delete(MapPath("~/App_Data/x"));') == "deletes files or folders"
    assert ai.introduced_risk("x = 1;", "Environment.Exit(0);") == "changes the registry or environment"
    # an API the original already used is a translation, not an injection
    assert ai.introduced_risk('Set fso = Server.CreateObject("Scripting.FileSystemObject")\nfso.DeleteFile f\nFile.Delete(p)', "File.Delete(path);") is None
    assert ai.introduced_risk("Dim c : Set c = New WebClient", "using var c = new WebClient();") is None
    assert ai.introduced_risk("TxtName.Text = Session(\"n\")", "TxtName = Session.Get<string>(\"n\");") is None


def test_ai_answer_with_new_risk_is_not_used(monkeypatch):
    meth = {"name": "btnSave_Click", "ret": "void", "params": "object sender, EventArgs e", "body": "lblMsg.Text = \"Saved\";"}

    class Gen:
        props = ["public string LblMsg { get; set; }"]
        m = {"controls": [{"id": "lblMsg", "name": "Label"}], "inherits": None}
        cb = "public partial class P : Page { void btnSave_Click(object sender, EventArgs e) { lblMsg.Text = \"Saved\"; } }"

    monkeypatch.setattr(codebehind, "read_class", lambda cb, inherits: {"methods": []})
    answers = iter(['```csharp\nvoid btnSave_Click(object sender, EventArgs e)\n{\n    LblMsg = "Saved";\n    System.Diagnostics.Process.Start("calc");\n}\n```',
                    '```csharp\nvoid btnSave_Click(object sender, EventArgs e)\n{\n    LblMsg = "Saved";\n}\n```'])
    monkeypatch.setattr(codebehind.ai_mod, "complete", lambda cfg, system, prompt, max_tokens=0: (next(answers), {"model": "m"}))
    usage = {}
    assert codebehind._ai_try({}, Gen, meth, "Default.aspx", None, usage) is None
    assert "starts processes" in usage["rejected"][0]
    assert codebehind._ai_try({}, Gen, meth, "Default.aspx", None, usage).strip() == 'LblMsg = "Saved";'
